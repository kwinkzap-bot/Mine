"""⚡ 1-Min Scalping live: options SOLD on NIFTY and SENSEX by the /backtest rule of that name (service/one_min_scalp_set.py).

Each closed 1-minute index candle is read once. When it signals, the weekly option 100 points (SENSEX 300) in the money is sold at once: a PE
above the SMA 200, a CE below it. Bought back at the stop, at cost / the trailing stop once `lock_pct` % is made, at the target, or at
15:24. One position at a time on each index. The signal, contract and levels are the backtest's own (one_min_scalp_engine).

**Paper by default** (SCP_MODE): fills at the option's real bid / offer, nothing is sent. Live needs SCP_MODE=live AND an account with
BROKER_<i>_SCP_ACTIVE=true and BROKER_<i>_SCP_LOTS (zerodha only). Read at each entry; a position keeps the mode it was entered in.

The orders are Stock Option's (`StockOptionAlgo._trade`, `_resolve`, `_flatten`, `_reconcile`), here selling first. Load-bearing:

* **MIS, not NRML.** The Simple Trader algos buy ≈₹250 NIFTY options as NRML: the same contract as NRML would net to zero at the broker and
  each algo would think the other's position closed. MIS is counted apart. Zerodha also closes MIS itself at about 15:25, app or no app, so this leaves at 15:24.
* **A naked short, and nothing rests at the broker.** Until that 15:25 the stop exists only while the app runs and Kite is logged in.
* **A buy-back is never held to a price**: the LIMIT is set 1 % past the offer and tried every second until flat.
* **Stops are read on the price each second and again on the option's own closed minutes**: a touch between two polls buys back late.
  Percentages are of the price really sold at.
* **Late is missed, not chased**: a candle read more than _LATE_SECS after its close sells nothing.
* Takes no entry inside a 📅 Events window (switch: ⚡ 1-Min Scalping), as its backtest.
"""
import json
import os
import threading
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional

import pandas as pd

from trading_app.algo.common import truthy as _truthy, user_var as _uvar
from trading_app.algo.stock_option import stock_option_algo as so
from trading_app.app.utils.logger import logger
from trading_app.app.utils.trading_calendar import is_trading_day, previous_trading_day
from trading_app.Backtest import one_min_scalp_engine as ose
from trading_app.service import cpr_stack_live_engine as eng
from trading_app.service.one_min_scalp_set import NAME, ROWS

_DIR = os.path.dirname(__file__)
STATE_FILE = os.path.join(_DIR, 'one_min_scalp_state.json')
HISTORY_FILE = os.path.join(_DIR, 'one_min_scalp_trades_history.json')
PREFIX = 'SCP'

_FEED_SECS = 1                  # after a minute's close, before its candle is asked for
_LATE_SECS = 50                 # the backtest sells at the open of the next minute
_MAX_GAP_PCT = 5.0
_SEED_DAYS = 40                 # calendar days of candles before today, as the backtest's lines start
_OPEN_MIN = ose.OPEN_MIN

DEFAULTS: Dict[str, Any] = {'mode': 'paper', 'enabled': True, 'lots': 1}
_instances: Dict[str, 'OneMinScalpAlgo'] = {}
_start_lock = threading.Lock()


def get_instance(username: str) -> Optional['OneMinScalpAlgo']:
    return _instances.get(username)


def settings(username) -> Dict[str, Any]:
    try:
        lots = max(1, int(float(_uvar(username, f'{PREFIX}_LOTS', '1'))))
    except ValueError:
        lots = 1
    return {'mode': 'live' if _uvar(username, f'{PREFIX}_MODE', 'paper').lower() == 'live' else 'paper',
            'enabled': _truthy(_uvar(username, f'{PREFIX}_ENABLED', 'true')), 'lots': lots}


def clean_settings(data: Dict[str, Any]) -> Dict[str, str]:
    """The tab's boxes → {env var: value}, or ValueError naming the bad one. Overnight Momentum's boxes under this algo's flags."""
    from trading_app.algo.overnight_momentum import overnight_momentum_algo as ov
    return {k.replace(f'{ov.PREFIX}_', f'{PREFIX}_'): v for k, v in ov.clean_settings(data).items()}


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
        raise RuntimeError('one_min_scalp_state.json is not a state file')
    return st


def _minute(now: datetime) -> int:
    """Minutes since 09:15: the candle now forming."""
    return now.hour * 60 + now.minute - _OPEN_MIN


def _hhmm(i: int) -> str:
    return f'{(i + _OPEN_MIN) // 60:02d}:{(i + _OPEN_MIN) % 60:02d}'


class NotReady(Exception):
    """Something the rule needs could not be read yet: asked again."""


class OneMinScalpAlgo(so.StockOptionAlgo):
    OPENS, CLOSES, CLOSED = 'SELL', 'BUY', 'BOUGHT BACK'
    PRODUCT = 'MIS'
    CLOSE_CUSHION = 0.01

    def __init__(self, username: str):
        super().__init__(username)
        self._seed: Dict[str, pd.DataFrame] = {}           # index → its minutes before today
        self._ask_at: Dict[str, float] = {}

    # ── its own books, name and feed over the shared order code ─────────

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
        self._thread = threading.Thread(target=self._loop, daemon=True, name='OneMinScalpThread')
        self._thread.start()
        logger.info('[Scalp] thread started')

    def _loop(self) -> None:
        try:
            super()._loop()
        finally:
            if _instances.get(self.username) is self:
                _instances.pop(self.username, None)

    def _note(self, text: str, now: Optional[datetime] = None) -> None:
        logger.info(f'[Scalp] {text}')
        log = self.state.setdefault('log', [])
        log.append({'t': (now or self._clock()).strftime('%d-%b %H:%M:%S'), 'text': text})
        self.state['log'] = log[-300:]

    def _alert(self, category: str, title: str, summary: str = '', once: Optional[str] = None) -> None:
        super()._alert(category.replace('stock_option', 'scalp'), title.replace('Stock Option', NAME),
                       summary.replace('A stock option in the money is settled by DELIVERY: CHECK', 'An index option is settled in cash: CHECK'), once)

    def _minutes_today(self, symbol: str, day: date) -> List[Dict[str, Any]]:
        """The Simple Trader algos ask the same range of the same feed: one read serves all."""
        from trading_app.service import multichart_service as mc
        from trading_app.service.shared_market_reads import SharedHistory
        return SharedHistory(mc.algo_provider('algo_scp', self.username)).historical_data(
            mc.resolve_symbol(symbol), day.isoformat(), day.isoformat(), 'minute', use_cache=False) or []

    def _opt_minutes(self, symbol: str, token: int, day: date) -> List[Dict[str, Any]]:
        """One option's 1-minute bars of today from Zerodha ('time' HH:MM). Raises when they cannot be read."""
        from trading_app.service.oi_momentum_data import _clean
        from trading_app.service.price_kite import PriceKite
        svc = self._quote_svc()
        if svc is None:
            raise NotReady('Kite is not logged in')
        return _clean(PriceKite.of(svc.kite).historical_data(token, f'{day} 09:15:00', f'{day} 15:30:00', 'minute'), day)

    def _before(self, symbol: str, day: date) -> pd.DataFrame:
        """The minutes before today, from the store the backtest reads. Raises unless yesterday is complete there."""
        from trading_app.Backtest.index_contrib_engine import read_store
        from trading_app.service.oi_momentum_data import _top_up
        want = previous_trading_day(day)
        _top_up(symbol, want)
        df = read_store(symbol, (day - timedelta(days=_SEED_DAYS)).isoformat(), want.isoformat())
        if df is None or df.empty or df.index[-1].date() != want or df.index[-1].strftime('%H:%M') < '15:25':
            raise NotReady(f'{symbol} candles of {want} are not complete')
        return df[['open', 'high', 'low', 'close']]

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

    def _open_on(self, symbol: str) -> bool:
        return any(p['symbol'] == symbol for p in self.state['positions'].values())

    # ── the loop ────────────────────────────────────────────────────────

    def tick(self, now: datetime) -> float:
        if not is_trading_day(now.date()):
            return 60.0
        today, m = now.date().isoformat(), _minute(now)
        if (self.state.get('day') or {}).get('date') != today:
            self.state['day'] = {'date': today, 'looked': {}, 'free': {}, 'now': {}, 'signals': [], 'notes': {}}
            self._seed.clear(); self._ask_at.clear()
        on = settings(self.username)['enabled']
        if on and m < ose._hm('14:45'):
            for r in self.rows():
                if r['symbol'] not in self._seed and self._due('seed' + r['symbol'], 30):
                    with self._guard(f"earlier candles of {r['symbol']}"):
                        self._learn(r['symbol'], now)
        if self._stop_event.is_set() or not so._OPEN <= (now.hour, now.minute, now.second) or (now.hour, now.minute) >= so._CLOSE:
            return so._POLL_SECS
        with self._guard('watching prices'):
            self._watch(now)
        waiting = False
        if on:
            for r in self.rows():
                with self._guard(f"reading {r['symbol']}"):
                    waiting = not self._look(r, self._clock()) or waiting
        with self._guard('checking the broker'):
            self._reconcile()
        self.state['updated'] = now.strftime('%H:%M:%S')
        if self.state['positions'] or waiting:
            return 1.0
        n = self._clock()
        return min(so._POLL_SECS, max(0.5, 60 + _FEED_SECS - n.second - n.microsecond / 1e6))          # be there when the candle closes

    def _learn(self, symbol: str, now: datetime) -> None:
        try:
            self._seed[symbol] = self._before(symbol, now.date())
        except NotReady as e:
            self._note(f'{symbol}: {e}', now)
            if _minute(now) >= 0:
                self._alert('scalp_failed', f'{NAME}: no earlier candles for {symbol}', f'{e}. It cannot sell until they are read', once=f'seed-{symbol}')

    # ── entering: the candle that just closed ───────────────────────────

    def _look(self, r: Dict[str, Any], now: datetime) -> bool:
        """Read the last closed candle once. False: not read yet, ask again soon."""
        symbol, p, k, day = r['symbol'], r['params'], _minute(now) - 1, self.state['day']
        if self._open_on(symbol) or day['looked'].get(symbol, -1) >= k:
            return True
        if not ose._hm(p['entry_from']) - 1 <= k < ose._hm(p['entry_until']) or k < day['free'].get(symbol, 0):
            day['looked'][symbol] = k
            return True
        if now.second > _LATE_SECS:
            day['looked'][symbol] = k
            self._note(f'{symbol}: the {_hhmm(k)} candle could not be read in time', now)
            self._alert('scalp_failed', f'{NAME}: {symbol} candles are late', 'a signal on them would be missed. Is the data feed logged in?', once=f'late-{symbol}')
            return True
        if now.second < _FEED_SECS or symbol not in self._seed or not self._due('look' + symbol, 1):
            return False
        d = self._day(symbol, p, k, now.date())
        if d is None:
            return False
        val = lambda line, n: None if line is None or line[k] != line[k] else round(float(line[k]), n)
        day['now'][symbol] = {'at': _hhmm(k), 'close': val(d.close, 2), 'sma': val(d.sma, 2), 'rsi': val(d.rsi, 1), 'adx': val(d.adx, 1), 'moved': val(d.moved, 2)}
        sig = int(ose.signals(d, p)[k])
        if sig and self._sell(r, d, k, sig, now) is False:
            return False                                           # its option had no usable quote: asked again until _LATE_SECS
        day['looked'][symbol] = k
        return True

    def _day(self, symbol: str, p: Dict[str, Any], k: int, today: date) -> Optional[ose.Day]:
        """Today's candles up to `k` with the backtest's lines; None while candle `k` is not there."""
        rows = {}
        for x in self._minutes_today(symbol, today):
            at = x['date'] if isinstance(x['date'], datetime) else datetime.fromisoformat(str(x['date']))
            at = at.replace(tzinfo=None)
            if at.date() == today and 0 <= _minute(at) <= k:
                rows[pd.Timestamp(at)] = [float(x[c]) for c in ('open', 'high', 'low', 'close')]
        if not rows or _minute(max(rows)) < k:
            return None
        mine = pd.DataFrame.from_dict(rows, orient='index', columns=['open', 'high', 'low', 'close']).sort_index()
        days = ose.index_days(pd.concat([self._seed[symbol], mine]), p, today, today)
        if not days:
            return None
        days[0].symbol = symbol
        return days[0]

    def _expiries(self, symbol: str, day: date, contracts: List[Dict[str, Any]]) -> Dict[str, date]:
        """The expiry each side sells, off the contracts Zerodha lists; the backtest's rule."""
        listed = sorted({e for e in (eng._exp(o) for o in contracts) if e and e >= day})
        if len(listed) < 2:
            raise NotReady(f'no {symbol} options listed')
        ahead = [day + timedelta(days=n) for n in range(0, 22)]
        sessions = [d for d in ahead if is_trading_day(d)]
        return {s: listed[1] if ose.uses_next('video', s, day, listed[0], sessions) else listed[0] for s in ('PE', 'CE')}

    def _signal(self, r: Dict[str, Any], k: int, side: str, strike: Optional[int], status: str, why: str, now: datetime) -> None:
        log = self.state['day']['signals']
        log[:] = [x for x in log if not (x['symbol'] == r['symbol'] and x['candle'] == _hhmm(k))]
        log.append({'symbol': r['symbol'], 'candle': _hhmm(k), 'side': side, 'strike': strike, 'status': status, 'why': why})
        self._note(f"{r['symbol']} {strike or ''} {side}: {why}", now)
        self._save_state()

    def _sell(self, r: Dict[str, Any], d: ose.Day, k: int, sig: int, now: datetime) -> Optional[bool]:
        from trading_app.app.utils.event_blackout import blocked
        symbol, p, side = r['symbol'], r['params'], ose.option_of(sig, 'sell')
        why = blocked(now, 'Scalp')
        if why:
            return self._signal(r, k, side, None, 'none', why, now)
        contracts = [o for o in self._contracts(symbol) if o.get('instrument_type') in ('CE', 'PE')]
        d.expiry = self._expiries(symbol, now.date(), contracts)
        expiry, strike = ose.contract_of(d, k, side, int(p['itm_pts']))[:2]
        con = next((o for o in contracts if o['instrument_type'] == side and int(round(o['strike'])) == strike and eng._exp(o) == expiry), None)
        if con is None:
            self._alert('scalp_failed', f'{NAME}: {symbol} {strike} {side} is not listed', f'expiry {expiry}', once=f'list-{symbol}')
            return self._signal(r, k, side, strike, 'missed', 'contract not listed', now)
        tsym, lot = con['tradingsymbol'], int(con.get('lot_size') or 0)
        row = lambda key, name, inst, lots: {'key': key, 'name': name, 'instance': inst, 'lots': lots, 'qty': lots * lot, 'held': {}, 'cash': 0.0, 'fills': []}
        m = mode(self.username)
        book = ({str(a['instance']): row(str(a['instance']), a['name'], a['instance'], a['lots']) for a in accounts(self.username) if a['tradable']}
                if m == 'live' else {'paper': row('paper', 'Paper', 0, settings(self.username)['lots'])})
        q = self._quote(self._opt_key(symbol, tsym))
        gap = eng.gap_pct(q, max(a['qty'] for a in book.values())) if lot else None
        if gap is None or gap > _MAX_GAP_PCT:
            if not any(x['symbol'] == symbol and x['candle'] == _hhmm(k) for x in self.state['day']['signals']):        # said once, asked every second
                self._signal(r, k, side, strike, 'missed', 'not sold: ' + ('not enough bids and offers for the lot' if gap is None else f'bid–offer gap {gap:.1f} %'), now)
            return False
        pid = f"{symbol}-{side}-{now.strftime('%Y%m%d%H%M%S')}"
        pos = {'id': pid, 'sid': symbol, 'set': '1', 'set_name': NAME, 'n': r['n'], 'symbol': symbol, 'timeframe': 'minute', 'label': symbol, 'mode': m,
               'positional': False, 'params': dict(p), 'side': 'SELL', 'right': side, 'strike': strike, 'expiry': expiry.isoformat(), 'tsym': tsym,
               'token': con['instrument_token'], 'lot_size': lot, 'px': round(float(d.close[k]), 2), 'sl': None, 'target': None, 'candle': k,
               'entry_candle': f'{now.date()} {_hhmm(k)}', 'entry_time': so._stamp(now), 'gap_pct': round(gap, 2), 'contracts': [tsym], 'rolls': 0,
               'accounts': book, 'entering': True, 'spot': round(float(d.close[k]), 2), 'mark': q.get('last_price'),
               'low': None, 'run': None, 'minute': _minute(now), 'read': _minute(now), 'stops': {}}
        self.state['positions'][pid] = pos
        self._save_state()                                         # before the first order
        for a in book.values():
            self._trade(pos, a, tsym, 'SELL', a['qty'])
        pos['entering'] = False
        self._filled(pos)
        if self._drop_empty(pid, pos, now):
            return None
        got = [a for a in book.values() if int(a['held'].get(tsym, 0)) < 0]
        self._signal(r, k, side, strike, 'sold', f"sold at {pos.get('entry_premium')}, {(self._clock() - now).total_seconds() + now.second:.0f} s after the {_hhmm(k)} close", now)
        self._alert('scalp_entry', f"{NAME} ({m}): SOLD {tsym} @ {pos.get('entry_premium')}",
                    f"{symbol} {'above' if sig > 0 else 'below'} its SMA · stop {pos['sl']} · " + ', '.join(f"{a['name']} {abs(int(a['held'][tsym]))}" for a in got))
        return None

    def _filled(self, pos: Dict[str, Any]) -> None:
        """What every account sold at on average; the minute it was sold in starts the watch."""
        px = self._avg(list(pos['accounts'].values()), 'SELL', pos['tsym'])
        if px:
            pos['entry_premium'] = px
            self._levels(pos)

    def _levels(self, p: Dict[str, Any]) -> None:
        """Stop and target of the minute now running."""
        cap = float(p['params']['max_loss_pts'] or 0) * ose.INDEX[p['symbol']]['points']
        stop, p['stop_name'], target = ose.level_now(p['entry_premium'], p['params'], cap, p['low'])
        p['sl'], p['target'] = round(stop, 2), round(target, 2) if target else None
        p['stops'][str(p['minute'])] = [p['sl'], p['stop_name']]

    def _drop_empty(self, pid: str, pos: Dict[str, Any], now: datetime) -> bool:
        if any(a.get('working') or any(int(h) for h in a['held'].values()) for a in pos['accounts'].values()):
            return False
        self.state['positions'].pop(pid, None)
        self._signal({'symbol': pos['symbol']}, pos['candle'], pos['right'], pos['strike'], 'missed', 'the order did not fill', now)
        self._alert('scalp_failed', f"{NAME}: {pos['tsym']} not sold", 'no account got a fill; the next signal may sell again')
        return True

    # ── holding ─────────────────────────────────────────────────────────

    def _watch(self, now: datetime) -> None:
        positions = self.state['positions']
        if not positions:
            return
        px = self._ltps(sorted({self._spot_key(p['symbol']) for p in positions.values()} | {self._opt_key(p['symbol'], p['tsym']) for p in positions.values()}))
        if not px:
            self._alert('scalp_failed', f'{NAME}: AN OPEN SHORT HAS NO PRICES', 'its stop is not being watched: is Kite logged in? Square off by hand if this lasts', once='no-prices')
        for pid, p in list(positions.items()):
            with self._guard(f"watching {p['tsym']}"):
                self._watch_one(pid, p, px, now)

    def _watch_one(self, pid: str, p: Dict[str, Any], px: Dict[str, float], now: datetime) -> None:
        m, fresh = _minute(now), px.get(self._opt_key(p['symbol'], p['tsym']))
        p['spot'], p['mark'] = px.get(self._spot_key(p['symbol']), p.get('spot')), fresh or p.get('mark')
        if p.get('entering'):
            p['entering'] = False
            self._alert('scalp_failed', f"{NAME}: restarted while selling {p['tsym']}", 'what the broker says was filled is managed. CHECK THE BROKER')
        if not p.get('exit') and any(a.get('working') for a in p['accounts'].values()):
            for a in p['accounts'].values():
                self._resolve(a)
        if not p.get('entry_premium'):
            self._filled(p)
        if not p.get('exit') and self._drop_empty(pid, p, now):
            return
        if p.get('exit'):
            self._finish_exit(pid, p, now)
            return
        if p['entry_time'][:10] < now.date().isoformat():          # MIS is closed by Zerodha the same day: what is left there is closed, the rest booked
            self._alert('scalp_failed', f"{NAME}: {p['tsym']} was still open from {p['entry_time'][:10]}", 'closing it now. CHECK THE BROKER')
            return self._begin_exit(pid, p, 'Not closed that day', now)
        if not p.get('entry_premium'):
            return
        if m > p['minute']:                                        # a minute ended: its lowest price now counts
            p['low'] = min((v for v in (p['low'], p['run']) if v is not None), default=None)
            p['minute'], p['run'] = m, None
        self._levels(p)
        reason, at = None, m
        if pid in self._manual:
            reason = 'Manual'
        elif m >= ose._hm(p['params']['square_off']):
            reason = 'Square-off'
        elif fresh and fresh >= p['sl']:
            reason = p['stop_name']
        elif fresh and p['target'] and fresh <= p['target']:
            reason = 'Target'
        if fresh:
            p['run'] = min(p['run'] or fresh, fresh)
        if not reason:
            reason, at = self._closed_minutes(p, now)
        if reason:
            self._begin_exit(pid, p, reason, now, at)

    def _closed_minutes(self, p: Dict[str, Any], now: datetime):
        """The option's own closed minutes after the one it was sold in: a touch between two polls, and each minute's true low."""
        last = _minute(now) - 1
        if now.second < _FEED_SECS or p['read'] >= last or not self._due('min' + p['id'], 2):
            return None, last
        try:
            rows = self._opt_minutes(p['symbol'], p['token'], now.date())
        except Exception as e:      # noqa: BLE001 — the price poll still watches it
            logger.warning(f"[Scalp] minutes of {p['tsym']} failed: {e}")
            return None, last
        for b in rows:
            at = ose._hm(b['time'])
            if not p['read'] < at <= last:
                continue
            p['read'] = at
            sl, name = p['stops'].get(str(at)) or [p['sl'], p['stop_name']]
            if b['high'] >= sl:
                return name, at
            if p['target'] and b['low'] <= p['target']:
                return 'Target', at
            p['low'] = min(b['low'], p['low'] if p['low'] is not None else b['low'])
            self._levels(p)
        if now.second >= 20:                                       # a minute without a trade has no candle
            p['read'] = last
        return None, last

    def _begin_exit(self, pid: str, p: Dict[str, Any], reason: str, now: datetime, at: Optional[int] = None) -> None:
        self._manual.discard(pid)
        p['exit'] = {'reason': reason, 'at': so._stamp(now), 'spot': p.get('spot'), 'minute': _minute(now) if at is None else at}
        self._note(f"{p['tsym']}: buying back, {reason}", now)
        self._save_state()
        self._finish_exit(pid, p, now)

    def _book(self, pid: str, p: Dict[str, Any], now: datetime) -> None:
        won = sum(float(a['cash']) for a in p['accounts'].values()) > 0
        self.state['day']['free'][p['symbol']] = p['exit'].get('minute', _minute(now)) + (0 if won else int(p['params'].get('cooldown') or 0))
        super()._book(pid, p, now)


def ensure_running(username: str, source: str = '') -> bool:
    """Start the thread for the session when it is enabled, or holds a position (managed whatever Stop says)."""
    now = so._now()
    if now.weekday() >= 5 or not (so._START_MIN <= now.hour * 60 + now.minute < so._HARD_STOP_MIN):
        return False
    with _start_lock:
        inst = get_instance(username)
        if inst and inst.is_running():
            return False
        if not load_state().get('positions') and not settings(username)['enabled']:
            return False
        logger.info(f'[Scalp {source}] starting thread for {username}')
        OneMinScalpAlgo(username).start()
    return True
