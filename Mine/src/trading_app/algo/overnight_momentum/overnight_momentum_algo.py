"""🌙 Overnight Momentum live: the /backtest 🌙 Overnight Option Momentum rule on NIFTY and SENSEX (service/overnight_momentum_set.py).

09:20: mark the weekly CE and PE nearest the middle of the premium range. Buy one when it is up `rise_pct` % on its mark before
`buy_until`, unless an entry filter says no; stop `sl_pct` % under that buy price; sold at 15:25 that day if up `book_pct` %, else at
`sell_at` the next session. One buy a side a day. The rule functions (choose_strike, filtered, tick) are the backtest's own.

**Paper by default** (OVN_MODE): fills at the option's real bid / offer, nothing is sent. Live needs OVN_MODE=live AND an account with
BROKER_<i>_OVN_ACTIVE=true and BROKER_<i>_OVN_LOTS (zerodha only). Read at each entry; a position keeps the mode it was entered in.

The orders are Stock Option's (`StockOptionAlgo._trade`, `_resolve`, `_flatten`, `_reconcile`): LIMIT off the live book, one at a time per
account and saved before it is sent, a sale capped at the broker's net and retried until flat. Load-bearing here:

* **A touch between two polls counts.** Prices are read about once a second, and each closed 1-minute candle of a waiting or held option
  is read too: a high through the buy price buys, a low through the stop sells.
* **Late is missed, not chased**: a rise found more than _LATE_SECS after it happened (a restart), or a price _MAX_OVER past the buy price.
* **A filter that cannot be read blocks the buy.** The backtest lets a missing figure pass; live asks again, then gives the side up.
* **Nothing rests at the broker**: the stop is read here, so a position is managed only while the app runs and Kite is logged in.
  An overnight gap can pass the stop.
* Unlike its backtest it takes no buy inside a 📅 Events window (switch: 🌙 Overnight Momentum).
"""
import threading
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional

import json
import os

from trading_app.algo.common import truthy as _truthy, user_var as _uvar
from trading_app.algo.stock_option import stock_option_algo as so
from trading_app.app.utils.logger import logger
from trading_app.app.utils.trading_calendar import is_trading_day, previous_trading_day
from trading_app.Backtest import btst_momentum_engine as bme
from trading_app.service import btst_momentum_data as bmd
from trading_app.service import cpr_stack_live_engine as eng
from trading_app.service.overnight_momentum_set import NAME, ROWS

_DIR = os.path.dirname(__file__)
STATE_FILE = os.path.join(_DIR, 'overnight_momentum_state.json')
HISTORY_FILE = os.path.join(_DIR, 'overnight_momentum_trades_history.json')
PREFIX = 'OVN'

_MARK_SECS = 2                  # after 09:20:00, for the 09:19 candle to be served
_FEED_SECS = 2                  # after a minute's close, before its candle is asked for
_LATE_SECS = 120
_MAX_OVER = 0.30
_MAX_GAP_PCT = 10.0             # a wider bid-offer gap is asked again until _LATE_SECS is up
_POLLED_SECS = 15               # a price this fresh means nothing was missed since
_BOOK_LAST = 15 * 60 + 29

DEFAULTS: Dict[str, Any] = {'mode': 'paper', 'enabled': True, 'lots': 1}
_instances: Dict[str, 'OvernightMomentumAlgo'] = {}
_start_lock = threading.Lock()


def get_instance(username: str) -> Optional['OvernightMomentumAlgo']:
    return _instances.get(username)


def settings(username) -> Dict[str, Any]:
    try:
        lots = max(1, int(float(_uvar(username, f'{PREFIX}_LOTS', '1'))))
    except ValueError:
        lots = 1
    return {'mode': 'live' if _uvar(username, f'{PREFIX}_MODE', 'paper').lower() == 'live' else 'paper',
            'enabled': _truthy(_uvar(username, f'{PREFIX}_ENABLED', 'true')), 'lots': lots}


def clean_settings(data: Dict[str, Any]) -> Dict[str, str]:
    """The tab's boxes → {env var: value}, or ValueError naming the bad one. `broker` + `active` / `lots` = one account."""
    saves: Dict[str, str] = {}

    def whole(key, lo, hi):
        try:
            v = float(data[key])
        except (TypeError, ValueError):
            raise ValueError(f'{key} must be a number')
        if v != v or not lo <= v <= hi or v != int(v):
            raise ValueError(f'{key} must be {lo}-{hi}')
        return str(int(v))
    if 'mode' in data:
        if data['mode'] not in ('paper', 'live'):
            raise ValueError("mode must be 'paper' or 'live'")
        saves[f'{PREFIX}_MODE'] = data['mode']
    if 'broker' in data:
        i = whole('broker', 1, 20)
        if 'lots' in data:
            saves[f'BROKER_{i}_{PREFIX}_LOTS'] = whole('lots', 1, 10)
        if 'active' in data:
            saves[f'BROKER_{i}_{PREFIX}_ACTIVE'] = 'true' if _truthy(data['active']) else 'false'
    elif 'lots' in data:
        saves[f'{PREFIX}_LOTS'] = whole('lots', 1, 10)
    return saves


def accounts(username) -> List[Dict[str, Any]]:
    return so.accounts_under(username, PREFIX)


def mode(username) -> str:
    return 'live' if settings(username)['mode'] == 'live' and any(a['tradable'] for a in accounts(username)) else 'paper'


def load_history() -> List[Dict[str, Any]]:
    try:
        with open(HISTORY_FILE) as f:
            rows = json.load(f)
        return rows if isinstance(rows, list) else []
    except FileNotFoundError:
        return []


def load_state() -> Dict[str, Any]:
    """The saved state. An unreadable file raises: starting empty would forget an open position."""
    try:
        with open(STATE_FILE) as f:
            st = json.load(f)
    except FileNotFoundError:
        return {}
    if not isinstance(st, dict):
        raise RuntimeError('overnight_momentum_state.json is not a state file')
    return st


def _minute(now: datetime) -> int:
    return now.hour * 60 + now.minute


class NotReady(Exception):
    """Something the rule needs could not be read yet: asked again."""


class OvernightMomentumAlgo(so.StockOptionAlgo):
    def __init__(self, username: str):
        super().__init__(username)
        self._known: Dict[str, Dict[str, Any]] = {}        # symbol → yesterday's high / low, 5-day average, VIX average
        self._ask_at: Dict[str, float] = {}                # what failed → when it may be asked again
        self._polled: Dict[str, Any] = {}                  # option key → (when, its last price read)
        self._waited: Dict[str, str] = {}
        self._closes: Dict[str, Dict[int, float]] = {}     # index → its 5-minute closes today

    # ── its own books, name and flags over the shared order code ────────

    def _state_file(self) -> str:
        return STATE_FILE

    def _add_history(self, row: Dict[str, Any]) -> None:
        hist = load_history()
        hist.append(row)
        so._write_json(HISTORY_FILE, hist)

    def start(self) -> None:
        self.state = load_state()
        self.state.setdefault('positions', {})
        self._stop_event.clear()
        _instances[self.username] = self
        self._thread = threading.Thread(target=self._loop, daemon=True, name='OvernightMomentumThread')
        self._thread.start()
        logger.info('[Overnight] thread started')

    def _note(self, text: str, now: Optional[datetime] = None) -> None:
        logger.info(f'[Overnight] {text}')
        log = self.state.setdefault('log', [])
        log.append({'t': (now or self._clock()).strftime('%d-%b %H:%M:%S'), 'text': text})
        self.state['log'] = log[-300:]

    def _alert(self, category: str, title: str, summary: str = '', once: Optional[str] = None) -> None:
        super()._alert(category.replace('stock_option', 'overnight'), title.replace('Stock Option', NAME),
                       summary.replace('A stock option in the money is settled by DELIVERY: CHECK', 'An index option is settled in cash: CHECK'), once)

    def _minutes_today(self, symbol: str, day: date) -> List[Dict[str, Any]]:
        from trading_app.service import multichart_service as mc
        from trading_app.service.oi_momentum_data import _FYERS_SYMBOL
        return mc.algo_provider('algo_ovn', self.username).historical_data(
            _FYERS_SYMBOL[symbol], day.isoformat(), day.isoformat(), 'minute', use_cache=False) or []

    def _opt_minutes(self, symbol: str, token: int, day: date) -> List[Dict[str, Any]]:
        """One option's 1-minute bars of today from Zerodha ('time' HH:MM). Raises when they cannot be read."""
        from trading_app.service.oi_momentum_data import _clean
        from trading_app.service.price_kite import PriceKite
        svc = self._quote_svc()
        if svc is None:
            raise NotReady('Kite is not logged in')
        return _clean(PriceKite.of(svc.kite).historical_data(token, f'{day} 09:15:00', f'{day} 15:30:00', 'minute'), day)

    def _top_up(self, symbol: str, day: date) -> None:
        from trading_app.service.oi_momentum_data import _top_up
        _top_up(symbol, day)

    def _before(self, symbol: str, day: date) -> Dict[str, Any]:
        """Yesterday's figures for the filters, from the store the backtest reads. Raises unless yesterday is complete there."""
        want = previous_trading_day(day)
        for s in (symbol, 'INDIAVIX'):
            self._top_up(s, day)
            closes = bmd._index_closes(want, want, s).get(want) or {}
            if not closes or max(closes) < bme.CLOSE_MIN - bme.BAR:
                raise NotReady(f'{s} candles of {want} are not complete')
        d, high, low, avg5 = bmd.before(symbol, day)
        v, vix = bmd.vix_before(day)
        if d != want or v != want:
            raise NotReady(f'candles end on {min(d, v)}, not {want}')
        return {'day': day, 'prev_high': high, 'prev_low': low, 'avg5': avg5, 'vix_avg': vix}

    # ── small helpers ───────────────────────────────────────────────────

    def _due(self, what: str, secs: float) -> bool:
        """Ask at most every `secs` seconds."""
        t = self._clock().timestamp()
        if t < self._ask_at.get(what, 0.0):
            return False
        self._ask_at[what] = t + secs
        return True

    def rows(self) -> List[Dict[str, Any]]:
        return ROWS

    def _sides(self, symbol: str) -> Dict[str, Any]:
        return self.state['day'].setdefault('sides', {}).setdefault(symbol, {})

    def _five_closes(self, symbol: str, now: datetime) -> Dict[int, float]:
        """The index's closed 5-minute closes today."""
        out: Dict[int, float] = {}
        m1, newest = _minute(now), -1
        for r in self._minutes_today(symbol, now.date()):
            at = r['date']
            at = datetime.fromisoformat(at) if isinstance(at, str) else at
            m = at.hour * 60 + at.minute
            if bme.OPEN_MIN <= m < m1 and at.date() == now.date():
                b = m // bme.BAR * bme.BAR
                newest = max(newest, m)
                if b + bme.BAR <= m1:
                    out[b] = float(r['close'])
        if now.minute % bme.BAR == 0 and now.second < 20 and newest < m1 - 1:       # its last minute has not arrived
            out.pop(m1 - bme.BAR, None)
        return out

    def _closes_to(self, symbol: str, minute: int, now: datetime) -> Dict[int, float]:
        """The 5-minute closes up to `minute`, read again only while the last one is missing."""
        got = self._closes.get(symbol) or {}
        if minute - bme.BAR not in got:
            got = self._closes[symbol] = self._five_closes(symbol, now)
        return got

    # ── the loop ────────────────────────────────────────────────────────

    def tick(self, now: datetime) -> float:
        if not is_trading_day(now.date()):
            return 60.0
        today, m = now.date().isoformat(), _minute(now)
        if (self.state.get('day') or {}).get('date') != today:
            self.state['day'] = {'date': today, 'sides': {}, 'notes': {}}
            self._known.clear(); self._ask_at.clear(); self._polled.clear(); self._waited.clear(); self._closes.clear()
        on = settings(self.username)['enabled']
        if on and m < bme.mins('10:30'):
            for r in self.rows():
                if r['symbol'] not in self._known and self._due('before' + r['symbol'], 30):
                    with self._guard(f"yesterday's figures of {r['symbol']}"):
                        self._learn(r['symbol'], now)
        if self._stop_event.is_set() or not (9, 15, 5) <= (now.hour, now.minute, now.second) or m >= bme.CLOSE_MIN:
            return so._POLL_SECS
        with self._guard('watching prices'):
            self._watch(now)
        if on:
            for r in self.rows():
                with self._guard(f"marking {r['symbol']}"):
                    self._mark(r, self._clock())
        with self._guard('watching for a rise'):
            self._entries(self._clock(), on)
        with self._guard('checking the broker'):
            self._reconcile()
        self.state['updated'] = now.strftime('%H:%M:%S')
        waiting = any(s.get('status') == 'waiting' for x in self.state['day']['sides'].values() for s in x.values())
        soon = bme.mins('09:19') <= m <= bme.mins('09:22')
        return 1.0 if waiting or soon or self._near() else 2.0 if self.state['positions'] else so._POLL_SECS

    def _learn(self, symbol: str, now: datetime) -> None:
        try:
            self._known[symbol] = self._before(symbol, now.date())
        except (NotReady, LookupError) as e:
            self._note(f"{symbol}: yesterday's figures not ready: {e}", now)
            if _minute(now) >= bme.mins('09:15'):
                self._alert('overnight_failed', f'{NAME}: no figures for {symbol}', f'{e}. It cannot buy until they are read', once=f'before-{symbol}')

    def _near(self) -> bool:
        return any(p.get('exit') or not p.get('mark') or p['mark'] < p['sl'] * 1.15 for p in self.state['positions'].values())

    # ── 09:20: which options ────────────────────────────────────────────

    def _mark(self, r: Dict[str, Any], now: datetime) -> None:
        p, symbol, sides = r['params'], r['symbol'], self._sides(r['symbol'])
        at, until, m = bme.mins(p['mark_at']), bme.mins(p['buy_until']), _minute(now)
        if len(sides) == len(bme.SIDES) or m < at or (m == at and now.second < _MARK_SECS) or m >= until or not self._due('mark' + symbol, 2):
            return
        options = [o for o in self._contracts(symbol) if o.get('instrument_type') in bme.SIDES and eng._exp(o)]
        listed = sorted({eng._exp(o) for o in options if eng._exp(o) >= now.date()})
        if not listed or listed[-1] == now.date():
            self._alert('overnight_failed', f'{NAME}: no {symbol} options listed', 'is Kite logged in? Asked again', once=f'list-{symbol}')
            return
        if listed[0] == now.date() and p['expiry_day'] == 'skip':
            for s in bme.SIDES:
                sides[s] = {'status': 'none', 'why': 'expiry day: no trade'}
            self._note(f'{symbol}: expiry day, no trade', now)
            self._save_state()
            return
        expiry = next(e for e in listed if e > now.date())
        spot = self._ltps([self._spot_key(symbol)]).get(self._spot_key(symbol))
        if not spot:
            self._alert('overnight_failed', f'{NAME}: no {symbol} price', 'its options cannot be picked yet', once=f'spot-{symbol}')
            return
        near = {(o['instrument_type'], int(round(o['strike']))): o for o in options if eng._exp(o) == expiry and abs(o['strike'] / spot - 1) < 0.06}
        ltp = self._ltps([self._opt_key(symbol, o['tradingsymbol']) for o in near.values()])
        target, step = (p['premium_min'] + p['premium_max']) / 2, bme.INDEX[symbol]['step']
        for side in bme.SIDES:
            if side in sides:
                continue
            px = {k: ltp.get(self._opt_key(symbol, o['tradingsymbol'])) for (s, k), o in near.items() if s == side}
            px = {k: v for k, v in px.items() if v}
            if not px:
                continue
            fresh = m == at and now.second < 15

            def price(k: int) -> Optional[float]:
                o = near.get((side, k))
                if o is None:
                    return None
                bars = self._opt_minutes(symbol, o['instrument_token'], now.date())
                if fresh and k in px and not (bars and bars[-1]['time'] >= bme.hm(at - 1)):
                    raise NotReady(f'the {bme.hm(at - 1)} candle is not there yet')
                return bme.price_at(bmd._five(bars), at)
            try:
                got = bme.choose_strike(price, min(px, key=lambda k: abs(px[k] - target)), target, side, step=step)
            except Exception as e:      # noqa: BLE001 — asked again until buy_until
                if not fresh:
                    self._alert('overnight_failed', f'{NAME}: {symbol} {side} not picked yet', f'{e}. Asked again', once=f'mark-{symbol}-{side}')
                continue
            if got is None or not p['premium_min'] <= got[1] <= p['premium_max']:
                sides[side] = {'status': 'none', 'why': 'no option prices' if got is None else f'none at ₹{p["premium_min"]:g}-{p["premium_max"]:g}'}
            else:
                o = near[(side, got[0])]
                sides[side] = {'status': 'waiting', 'strike': got[0], 'price': got[1], 'trigger': bme.tick(got[1] * (1 + p['rise_pct'] / 100)),
                               'expiry': expiry.isoformat(), 'tsym': o['tradingsymbol'], 'token': o['instrument_token'], 'lot': int(o.get('lot_size') or 0),
                               'read': at - 1}                                   # the last closed minute looked at
            x = sides[side]
            self._note(f"{symbol} {side}: " + (f"{x['tsym']} was {x['price']} at {p['mark_at']}, buy at {x['trigger']}" if x['status'] == 'waiting' else x['why']), now)
            self._save_state()

    # ── up to buy_until: has one risen enough ───────────────────────────

    def _end(self, symbol: str, side: str, status: str, why: str, now: datetime) -> None:
        self._sides(symbol)[side].update(status=status, why=why)
        self._note(f'{symbol} {side}: {why}', now)
        self._save_state()

    def _entries(self, now: datetime, on: bool) -> None:
        wait = [(r, side, x) for r in self.rows() for side, x in self._sides(r['symbol']).items() if x['status'] == 'waiting']
        if not wait or not on:                                     # started again, a rise meanwhile is found in the candles and is late
            return
        px = self._ltps([self._opt_key(r['symbol'], x['tsym']) for r, _, x in wait])
        m = _minute(now)
        for r, side, x in wait:
            symbol, p, key = r['symbol'], r['params'], self._opt_key(r['symbol'], x['tsym'])
            until, last = bme.mins(p['buy_until']), min(m, bme.mins(p['buy_until'])) - 1          # the newest closed minute that counts
            with self._guard(f'{symbol} {side}'):
                x['now'] = px.get(key, x.get('now'))
                seen = self._polled.get(key)                       # crossing now, seen by us: true even while no candle can be read
                crossed = seen is not None and (now - seen[0]).total_seconds() <= _POLLED_SECS and seen[1] < x['trigger']
                if px.get(key):
                    self._polled[key] = (now, px[key])
                if not x.get('touched') and x['read'] < last and (now.second >= _FEED_SECS or m - 1 > last) and self._due('min' + key, 3):
                    self._read_touch(x, now, last)
                caught_up = x['read'] >= last - (now.second < 10)
                if not x.get('touched') and m < until and px.get(key, 0) >= x['trigger'] and (crossed or caught_up):
                    x['touched'] = so._stamp(now)
                if x.get('touched'):
                    self._try_enter(r, side, x, px.get(key), now)
                elif m >= until and (x['read'] >= last or m >= until + 5):
                    self._end(symbol, side, 'none', f"no rise to {x['trigger']} by {p['buy_until']}", now)

    def _read_touch(self, x: Dict[str, Any], now: datetime, last: int) -> None:
        """Closed minutes not looked at yet: a high at the buy price is a touch, stamped at that minute's end."""
        symbol = 'SENSEX' if x['tsym'].upper().startswith('SENSEX') else 'NIFTY'
        for b in self._opt_minutes(symbol, x['token'], now.date()):
            at = bme.mins(b['time'])
            if not x['read'] < at <= last:
                continue
            x['read'] = at
            if b['high'] >= x['trigger']:
                x['touched'] = f'{now.date()} {bme.hm(at)}:59'
                break
        else:
            if now.second >= 20 or _minute(now) - 1 > last:       # a minute without a trade has no candle: do not wait for it for ever
                x['read'] = max(x['read'], last)

    def _try_enter(self, r: Dict[str, Any], side: str, x: Dict[str, Any], price: Optional[float], now: datetime) -> None:
        symbol, p = r['symbol'], r['params']
        at = datetime.strptime(x['touched'], '%Y-%m-%d %H:%M:%S')
        late = (now.replace(tzinfo=None) - at).total_seconds()
        if late > _LATE_SECS:
            why = self._waited.pop(symbol + side, '')
            self._end(symbol, side, 'missed', f"rose to {x['trigger']} at {at:%H:%M}, not bought: {why or 'found too late'}", now)
            self._alert('overnight_failed', f"{NAME}: {x['tsym']} not bought", x['why'])
            return
        from trading_app.app.utils.event_blackout import blocked
        why = blocked(now, 'Overnight')
        if why:
            self._end(symbol, side, 'none', why, now)
            return

        def again(text: str) -> None:
            if self._waited.get(symbol + side) != text:
                self._waited[symbol + side] = text
                self._note(f'{symbol} {side}: at its buy price, waits: {text}', now)
        k = self._known.get(symbol)
        if not k:
            return again("yesterday's figures are not read")
        minute = (at.hour * 60 + at.minute) // bme.BAR * bme.BAR
        if not self._due('enter' + symbol + side, 2):
            return
        try:
            spot, vix = self._closes_to(symbol, minute, now), self._closes_to('INDIAVIX', minute, now) if p['vix_rise_pct'] else {}
        except Exception as e:      # noqa: BLE001
            return again(f'index candles: {e}')
        if minute - bme.BAR not in spot or (p['vix_rise_pct'] and minute - bme.BAR not in vix):
            return again('the last 5-minute candle of the index or VIX is not there')
        day = bme.DayData(day=now.date(), next_day=None, expiry=date.fromisoformat(x['expiry']), spot={now.date(): spot}, prev_high=k['prev_high'],
                          prev_low=k['prev_low'], avg5=k['avg5'], vix=vix, vix_avg=k['vix_avg'])
        room, lean = bme.index_at(day, side, minute)
        x['read_at_buy'] = {'to_yesterday': round(room, 2), 'to_avg5': round(lean, 2), 'vix': round(bme.vix_rise(day, minute), 1) if vix else None}
        if bme.filtered(day, side, minute, p):
            f = x['read_at_buy']
            self._end(symbol, side, 'filtered', f"rose to {x['trigger']} but a filter said no (yesterday's {'high' if side == 'CE' else 'low'} "
                      f"{f['to_yesterday']} %, 5-day average {f['to_avg5']} %, VIX {f['vix']} %)", now)
            return
        if price and price > x['trigger'] * (1 + _MAX_OVER):
            self._end(symbol, side, 'missed', f"already at {price}, over {_MAX_OVER * 100:.0f} % past its buy price {x['trigger']}", now)
            return
        self._buy(r, side, x, spot[max(spot)], now, again)

    def _buy(self, r: Dict[str, Any], side: str, x: Dict[str, Any], spot: float, now: datetime, again) -> None:
        symbol, p, lot, tsym = r['symbol'], r['params'], x['lot'], x['tsym']
        m = mode(self.username)
        row = lambda key, name, inst, lots: {'key': key, 'name': name, 'instance': inst, 'lots': lots, 'qty': lots * lot, 'held': {}, 'cash': 0.0, 'fills': []}
        book = ({str(a['instance']): row(str(a['instance']), a['name'], a['instance'], a['lots']) for a in accounts(self.username) if a['tradable']}
                if m == 'live' else {'paper': row('paper', 'Paper', 0, settings(self.username)['lots'])})
        q = self._quote(self._opt_key(symbol, tsym))
        gap = eng.gap_pct(q, max(a['qty'] for a in book.values())) if lot else None
        if gap is None or gap > _MAX_GAP_PCT:
            return again('not enough bids and offers for the lot' if gap is None else f'bid–offer gap {gap:.1f} %')
        pid = f"{symbol}-{side}-{now.strftime('%Y%m%d%H%M%S')}"
        pos = {'id': pid, 'sid': f'{symbol}-{side}', 'set': '1', 'set_name': NAME, 'n': r['n'], 'symbol': symbol, 'timeframe': 'overnight', 'label': symbol,
               'mode': m, 'positional': True, 'params': dict(p), 'side': 'BUY', 'right': side, 'strike': x['strike'], 'expiry': x['expiry'], 'tsym': tsym,
               'token': x['token'], 'lot_size': lot, 'px': spot, 'sl': 0.0, 'target': None, 'trigger': x['trigger'], 'mark_premium': x['price'],
               'entry_candle': x['touched'][:16], 'entry_time': so._stamp(now), 'read': _minute(now), 'read_day': now.date().isoformat(), 'gap_pct': round(gap, 2),
               'contracts': [tsym], 'rolls': 0, 'accounts': book, 'entering': True, 'spot': spot, 'mark': q.get('last_price')}
        self.state['positions'][pid] = pos
        x.update(status='bought', why='order sent')
        self._save_state()                                         # before the first order
        for a in book.values():
            self._trade(pos, a, tsym, 'BUY', a['qty'])
        pos['entering'] = False
        if self._drop_empty(pid, pos, now):
            return
        self._filled(pos)
        got = [a for a in book.values() if int(a['held'].get(tsym, 0)) > 0]
        x['why'] = f"bought at {pos['entry_premium']}" if pos['entry_premium'] else 'the broker has not said what filled'
        self._alert('overnight_entry', f"{NAME} ({m}): BOUGHT {tsym} @ {pos['entry_premium']}",
                    f"{symbol} {side} up {p['rise_pct']:g} % on {x['price']} · stop {pos['sl']} · sold {p['sell_at']} next session · " + ', '.join(f"{a['name']} {a['held'][tsym]}" for a in got))
        self._save_state()

    def _filled(self, pos: Dict[str, Any]) -> None:
        """What every account paid on average, and the stop. The stop is `sl_pct` under the price that says buy, as the backtest's, not under
        the fill: paying a little more must not lift it (replayed 2024-26: that sold a few trades the backtest kept)."""
        px = self._avg(list(pos['accounts'].values()), 'BUY', pos['tsym'])
        if px:
            pos['entry_premium'], pos['sl'] = px, bme.tick(pos['trigger'] * (1 - pos['params']['sl_pct'] / 100))

    def _drop_empty(self, pid: str, pos: Dict[str, Any], now: datetime) -> bool:
        if any(a.get('working') or any(int(h) for h in a['held'].values()) for a in pos['accounts'].values()):
            return False
        self.state['positions'].pop(pid, None)
        x = self._sides(pos['symbol']).get(pos['right'])
        if x:
            x.update(status='missed', why='the order did not fill')
        self._alert('overnight_failed', f"{NAME}: {pos['tsym']} not bought", 'no account got a fill; not tried again today')
        self._save_state()
        return True

    # ── holding: stop, 15:25, next session's sale ───────────────────────

    def _watch(self, now: datetime) -> None:
        positions = self.state['positions']
        if not positions:
            return
        today, m = now.date().isoformat(), _minute(now)
        px = self._ltps(sorted({self._spot_key(p['symbol']) for p in positions.values()} | {self._opt_key(p['symbol'], p['tsym']) for p in positions.values()}))
        if not px:
            self._alert('overnight_failed', f'{NAME}: OPEN POSITIONS HAVE NO PRICES', 'stops are not being watched: is Kite logged in?', once='no-prices')
        for pid, p in list(positions.items()):
            with self._guard(f"watching {p['tsym']}"):
                fresh = px.get(self._opt_key(p['symbol'], p['tsym']))
                p['spot'], p['mark'] = px.get(self._spot_key(p['symbol']), p.get('spot')), fresh or p.get('mark')
                if p.get('entering'):
                    p['entering'] = False
                    self._alert('overnight_failed', f"{NAME}: restarted while buying {p['tsym']}", 'what the broker says was filled is managed. CHECK THE BROKER')
                    for a in p['accounts'].values():
                        self._resolve(a)
                if not p.get('exit') and any(a.get('working') for a in p['accounts'].values()):
                    for a in p['accounts'].values():
                        self._resolve(a)
                if not p.get('entry_premium') or not p.get('sl'):
                    self._filled(p)
                if not p.get('exit') and self._drop_empty(pid, p, now):
                    continue
                if p.get('exit'):
                    self._finish_exit(pid, p, now)
                    continue
                carried, sell, reason = p['entry_time'][:10] < today, p['params']['sell_at'], None
                if pid in self._manual:
                    reason = 'Manual'
                elif date.fromisoformat(p['expiry']) < now.date():
                    reason = 'Expired unattended'
                elif p['sl'] and fresh and fresh <= p['sl']:
                    reason = 'Stop loss'
                elif carried and m >= bme.mins(sell):
                    reason = f'Sold {sell}' + (' (late)' if m >= bme.mins(sell) + 5 else '')
                elif not carried and p['params']['book_pct'] and not p.get('book_asked') and bme.BOOK_MIN <= m <= _BOOK_LAST and fresh and p.get('entry_premium'):
                    p['book_asked'] = True
                    if fresh >= p['entry_premium'] * (1 + p['params']['book_pct'] / 100):
                        reason = f'Booked {bme.hm(bme.BOOK_MIN)}'
                if not reason and p['sl'] and self._minute_stop(p, now):
                    reason = 'Stop loss'
                if reason:
                    self._begin_exit(pid, p, reason, now)

    def _minute_stop(self, p: Dict[str, Any], now: datetime) -> bool:
        """A closed minute after the buy minute that traded at the stop between two polls."""
        today, last = now.date().isoformat(), _minute(now) - 1
        if p['read_day'] != today:
            p['read_day'], p['read'] = today, bme.OPEN_MIN - 1
        if now.second < _FEED_SECS or p['read'] >= last or not self._due('stop' + p['id'], 5):
            return False
        try:
            rows = self._opt_minutes(p['symbol'], p['token'], now.date())
        except Exception as e:      # noqa: BLE001 — the price poll still watches it
            logger.warning(f"[Overnight] minutes of {p['tsym']} failed: {e}")
            return False
        for b in rows:
            at = bme.mins(b['time'])
            if p['read'] < at <= last:
                p['read'] = at
                if b['low'] <= p['sl']:
                    return True
        if now.second >= 20:
            p['read'] = last
        return False

    def _begin_exit(self, pid: str, p: Dict[str, Any], reason: str, now: datetime, candle: Optional[str] = None) -> None:
        self._manual.discard(pid)
        p['exit'] = {'reason': reason, 'at': so._stamp(now), 'spot': p.get('spot')}
        self._note(f"{p['tsym']}: exit, {reason}", now)
        self._save_state()
        self._finish_exit(pid, p, now)


def ensure_running(username: str, source: str = '') -> bool:
    """Start the thread for the session when it is enabled, or holds a position (managed whatever Stop says)."""
    now = so._now()
    if now.weekday() >= 5 or not (so._START_MIN <= _minute(now) < so._HARD_STOP_MIN):
        return False
    with _start_lock:
        inst = get_instance(username)
        if inst and inst.is_running():
            return False
        if not load_state().get('positions') and not settings(username)['enabled']:
            return False
        logger.info(f'[Overnight {source}] starting thread for {username}')
        OvernightMomentumAlgo(username).start()
    return True
