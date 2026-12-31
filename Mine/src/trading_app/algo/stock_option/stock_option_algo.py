"""Stock Option — the /backtest CPR Stack strategies of the 🚀 sent sets, run live on each stock's own option.

Each set is its own sub-tab with its own mode, accounts, lots, positions and history (env prefix ``SO`` for set 1, ``SO<id>`` for the
others: ``SO2_MODE``, ``BROKER_1_SO2_ACTIVE`` …). ONE thread runs them all, so a stock in three sets is read once.

The rule is ``Backtest/cpr_stack_engine.py`` read through ``service/cpr_stack_live_engine.py``; the strategies are
``service/stock_option_set.py``'s. One thread runs them all: whether a strategy can trade today (5 min = daily CPRs, 1 hour =
weekly CPRs) is known before the open, so only the few symbols whose CPRs are stacked, and the ones in a position, are read.

**Paper by default** (``SO_MODE``): fills at the option's real bid / offer, nothing is sent. Live needs ``SO_MODE=live`` AND an
account with ``BROKER_<i>_SO_ACTIVE=true`` (zerodha only) and ``BROKER_<i>_SO_LOTS``; with no such account it stays paper. Read at
each entry; a position keeps the mode it was entered in.

Load-bearing:

* **LIMIT orders off the live depth, never market.** Stock options are thin: a market order takes whatever is there. A buy is
  priced at the offer that covers the lot and re-priced at most _TRIES times, never over _CHASE above the first price; an entry whose
  bid–offer gap is above ``SO_MAX_GAP_PCT`` is skipped. A sell is priced at the bid and re-tried every poll until flat.
* **One order at a time per account, resolved before the next.** ``working`` is written to disk with its tag before the order
  goes out, and a new order is not sent until the last one is known to be finished, so a lost answer cannot double a position.
* **A sell is capped at the broker's net**, so a position closed by hand is never sold into a short.
* **The leg decides, not the flag.** Stop, the Paper toggle, a removed broker or a new set never orphan an open position.
* **Nothing rests at the broker.** Stop (a candle CLOSE beyond the SuperTrend) and target are read here: a position is managed
  only while the app runs and Kite is logged in.
* **Stock options settle by delivery.** A 1-hour position still on when its contract expires is sold that day at 15:16 and bought
  again on the next expiry, as the backtest rolls it (``SO_ROLL_BEFORE`` sessions earlier, if set).
"""
import json
import os
import threading
import time as _time
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from trading_app.app.utils.logger import logger
from trading_app.app.utils.trading_calendar import is_trading_day, previous_trading_day, trading_days_before
from trading_app.service import cpr_stack_live_engine as eng
from trading_app.service import stock_option_set as sos
from trading_app.algo.common import ist_now as _now, truthy as _truthy, user_var as _uvar

_DIR = os.path.dirname(__file__)
STATE_FILE = os.path.join(_DIR, 'stock_option_state.json')
HISTORY_FILE = os.path.join(_DIR, 'stock_option_trades_history.json')

_IST = timezone(timedelta(hours=5, minutes=30))
_START_MIN = 8 * 60 + 45               # the morning's candles are read from here
_OPEN, _CLOSE = (9, 15, 5), (15, 30)
_HARD_STOP_MIN = 15 * 60 + 31
_POLL_SECS = 5
_NEAR_POLL_SECS = 2                    # a position within _NEAR_PCT of its target
_NEAR_PCT = 0.3
_MINUTE_PCT = 0.5                      # …and within this, each closed 1-minute bar is read too: a touch between two polls
_FEED_SECS = 2                         # after a candle's close, before its minutes are asked for
_THIN_SECS = 12                        # a stock with no trade in the candle's last minute: taken as it is after this
# …but not at the 15:28 last look of the 1-hour 15:15 candle, which nothing reads again until the next morning: there the
# minutes are asked for again (every _RETRY_SECS) until the 15:27 minute is in, up to 15:29:30. On 2026-12-18 INDHOTEL's
# look went ahead 12 s in on a Fyers read a few minutes behind (no stop; on the complete minutes, a stop).
_LAST_LOOK_THIN_SECS = 90


def _thin_after(view: 'eng.View') -> int:
    return _LAST_LOOK_THIN_SECS if view.last_look else _THIN_SECS
_ENTRY_SECS = 120                      # an entry later than this after its candle is missed
_LAST_ENTRY = (15, 29, 30)
_WIDE_SECS = 10                        # a book too wide to buy is read again this often until _ENTRY_SECS is up
_RETRY_SECS = 3                        # between two reads of one symbol's minutes
_ROLL_AT = (15, 16)
_TRIES, _CHASE = 3, 0.03
_FILL_POLLS, _FILL_WAIT = 6, 0.5
_RECONCILE_SECS = 60
_REFUSED_SECS = 30                     # an exit the broker refused is tried again after this
_SVC_TTL_SECS = 300
_GAP_MOVE = 0.20                       # a stock opening this far from its last close has split / gone ex: not traded that day
_PREMIUM = {'NIFTY': 250.0, 'BANKNIFTY': 500.0, 'SENSEX': 500.0}       # api._tst_premium; a stock is at the money

DEFAULTS: Dict[str, Any] = {'mode': 'paper', 'enabled': True, 'lots': 1, 'max_gap_pct': 10.0, 'roll_before': 0, 'skip_held': False}
_VARS = {'mode': 'MODE', 'enabled': 'ENABLED', 'lots': 'LOTS', 'max_gap_pct': 'MAX_GAP_PCT', 'roll_before': 'ROLL_BEFORE', 'skip_held': 'SKIP_HELD'}

_instances: Dict[str, 'StockOptionAlgo'] = {}
_start_lock = threading.Lock()


def get_instance(username: str) -> Optional['StockOptionAlgo']:
    return _instances.get(username)


def _stamp(dt: datetime) -> str:
    return dt.strftime('%Y-%m-%d %H:%M:%S')


# ── settings (read where used, never cached) ──────────────────────────────


def prefix(sid: str) -> str:
    return 'SO' if str(sid) == '1' else f'SO{sid}'


def settings(username, sid: str = '1') -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for key, default in DEFAULTS.items():
        raw = _uvar(username, f'{prefix(sid)}_{_VARS[key]}', '')
        try:
            out[key] = default if raw == '' else _truthy(raw) if isinstance(default, bool) else \
                type(default)(float(raw)) if isinstance(default, (int, float)) else raw
        except (TypeError, ValueError):
            out[key] = default
    out['mode'] = 'live' if str(out['mode']).lower() == 'live' else 'paper'
    return out


def clean_settings(data: Dict[str, Any], sid: str = '1') -> Dict[str, str]:
    """The tab's boxes → {env var: value}, or ValueError naming the bad one. `broker` + `active` / `lots` = one account."""
    saves: Dict[str, str] = {}
    so = prefix(sid)
    if 'mode' in data:
        if data['mode'] not in ('paper', 'live'):
            raise ValueError("mode must be 'paper' or 'live'")
        saves[f'{so}_MODE'] = data['mode']

    def num(key, lo, hi, whole):
        try:
            v = float(data[key])
        except (TypeError, ValueError):
            raise ValueError(f'{key} must be a number')
        if not lo <= v <= hi or (whole and v != int(v)):
            raise ValueError(f'{key} must be {lo}-{hi}')
        return str(int(v) if whole else v)
    if 'broker' in data:
        i = int(num('broker', 1, 20, True))
        if 'lots' in data:
            saves[f'BROKER_{i}_{so}_LOTS'] = num('lots', 1, 10, True)
        if 'active' in data:
            saves[f'BROKER_{i}_{so}_ACTIVE'] = 'true' if _truthy(data['active']) else 'false'
    elif 'lots' in data:
        saves[f'{so}_LOTS'] = num('lots', 1, 10, True)
    if 'max_gap_pct' in data:
        saves[f'{so}_MAX_GAP_PCT'] = num('max_gap_pct', 0.5, 50, False)
    if 'roll_before' in data:
        saves[f'{so}_ROLL_BEFORE'] = num('roll_before', 0, 5, True)
    if 'skip_held' in data:
        saves[f'{so}_SKIP_HELD'] = 'true' if _truthy(data['skip_held']) else 'false'
    return saves


def paper_flags(username, sid: str) -> Dict[str, str]:
    """What a new or a removed set is saved with: on paper, at no account."""
    so = prefix(sid)
    return {f'{so}_MODE': 'paper', f'{so}_ENABLED': 'true', **{f"BROKER_{a['instance']}_{so}_ACTIVE": 'false' for a in accounts(username, sid)}}


def accounts(username, sid: str = '1') -> List[Dict[str, Any]]:
    """Every zerodha account, and whether this algo trades there (`active`); `why` = active but it cannot."""
    return accounts_under(username, prefix(sid))


def accounts_under(username, so: str) -> List[Dict[str, Any]]:
    """`accounts` for the flags BROKER_<i>_<so>_ACTIVE / _LOTS (algo/overnight_momentum has its own)."""
    from trading_app.app.routes.api import is_broker_active
    out = []
    for i in range(1, 21):
        b_type = _uvar(username, f'BROKER_{i}_TYPE').lower()
        on = _truthy(_uvar(username, f'BROKER_{i}_{so}_ACTIVE', 'false'))
        if not b_type or (b_type not in ('zerodha', 'kite') and not on):
            continue
        try:
            lots = int(_uvar(username, f'BROKER_{i}_{so}_LOTS')) or None
        except (TypeError, ValueError):
            lots = None
        why = None
        if b_type not in ('zerodha', 'kite'):
            why = f'{b_type} — not supported (zerodha only)'
        elif not is_broker_active(username, i):
            why = 'the account is switched off'
        elif on and not lots:
            why = f'no BROKER_{i}_{so}_LOTS'
        out.append({'instance': i, 'type': b_type, 'lots': lots, 'active': on, 'tradable': on and why is None, 'why': why,
                    'name': _uvar(username, f'BROKER_{i}_NAME', f'{b_type} {i}')})
    return out


def mode(username, sid: str = '1') -> str:
    """'live' only when the toggle says so and an account can take the orders."""
    return 'live' if settings(username, sid)['mode'] == 'live' and any(a['tradable'] for a in accounts(username, sid)) else 'paper'


# ── the record ────────────────────────────────────────────────────────────

def load_history() -> List[Dict[str, Any]]:
    try:
        with open(HISTORY_FILE) as f:
            rows = json.load(f)
        return rows if isinstance(rows, list) else []
    except FileNotFoundError:
        return []


def _write_json(path: str, data: Any) -> None:
    tmp = path + '.tmp'
    with open(tmp, 'w') as f:
        json.dump(data, f, indent=1, default=str)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def load_state() -> Dict[str, Any]:
    """The saved state. An unreadable file raises: starting empty would forget an open position."""
    try:
        with open(STATE_FILE) as f:
            st = json.load(f)
    except FileNotFoundError:
        return {}
    if not isinstance(st, dict):
        raise RuntimeError('stock_option_state.json is not a state file')
    return st


class StockOptionAlgo:
    # The order that opens a position and the one that closes it. algo/one_min_scalp sells first: `held` is then negative.
    OPENS, CLOSES, CLOSED = 'BUY', 'SELL', 'SOLD'
    PRODUCT = 'NRML'
    CLOSE_CUSHION = 0.0        # share of the price a closing LIMIT is set past the live book, so a running price still fills it

    @property
    def _sign(self) -> int:
        return 1 if self.OPENS == 'BUY' else -1

    def __init__(self, username: str):
        self.username = username
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()
        self._svcs: Dict[int, Tuple[float, Any]] = {}
        self._alerted: Dict[str, str] = {}
        self._manual: set = set()
        self._base: Dict[str, Any] = {}            # symbol → its minutes before today
        self._why: Dict[str, Optional[str]] = {}   # strategy → None (CPRs stacked today) or why not
        self._prepared: Dict[str, str] = {}        # symbol → the day + strategies it was prepared for
        self._prep_failed: Dict[str, Tuple[int, float]] = {}
        self._read_at: Dict[str, float] = {}
        self._reconciled_at = 0.0
        self.state: Dict[str, Any] = {}

    # ── lifecycle ───────────────────────────────────────────────────────

    def start(self) -> None:
        self.state = load_state()
        self.state.setdefault('positions', {})
        self._stop_event.clear()
        _instances[self.username] = self
        self._thread = threading.Thread(target=self._loop, daemon=True, name='StockOptionAlgoThread')
        self._thread.start()
        logger.info('[StockOption] thread started')

    def stop(self) -> None:
        self._stop_event.set()

    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def request_square_off(self, pid: Optional[str] = None, sid: Optional[str] = None) -> int:
        """The tab's Square off: the next poll closes position `pid`, or every one of set `sid`."""
        ids = [k for k, p in list((self.state.get('positions') or {}).items()) if (pid == k if pid else p['set'] == sid)]
        self._manual.update(ids)
        return len(ids)

    # Where this algo keeps its books: algo/overnight_momentum runs this order code on files of its own.
    def _state_file(self) -> str:
        return STATE_FILE

    def _add_history(self, row: Dict[str, Any]) -> None:
        hist = load_history()
        hist.append(row)
        _write_json(HISTORY_FILE, hist)

    def _save_state(self) -> None:
        with self._lock:
            try:
                _write_json(self._state_file(), self.state)
            except Exception as e:
                logger.error(f'[StockOption] state save failed: {e}')

    def _note(self, text: str, now: Optional[datetime] = None) -> None:
        logger.info(f'[StockOption] {text}')
        log = self.state.setdefault('log', [])
        log.append({'t': (now or self._clock()).strftime('%d-%b %H:%M:%S'), 'text': text})
        self.state['log'] = log[-300:]

    def _clock(self) -> datetime:
        return _now()

    def _alert(self, category: str, title: str, summary: str = '', once: Optional[str] = None) -> None:
        """`once` = at most one a day under that key."""
        if once:
            today = self._clock().date().isoformat()
            if self._alerted.get(once) == today:
                return
            self._alerted[once] = today
        self._note(f'{title}: {summary}' if summary else title)
        self._send_alert(category, title, summary)

    @contextmanager
    def _guard(self, what: str):
        """One strategy, position or step that breaks must not stop the ones after it. 2026-12-21: a crash on the first
        5-minute stock ended every pass there, all day, with only a log line to say so."""
        try:
            yield
        except Exception as e:
            self._failed(what, e)

    def _failed(self, what: str, e: Exception) -> None:
        logger.error(f'[StockOption] {what} failed: {e}', exc_info=True)
        self._alert('stock_option_failed', f'Stock Option: {what} failed', f'{e}. The others go on; check the log', once=f'fail-{what}')

    def _send_alert(self, category: str, title: str, summary: str) -> None:
        try:
            from trading_app.service.notification_service import create_notification
            create_notification(category=category, title=title, summary=(summary or '')[:200], data={})
        except Exception as e:
            logger.error(f'[StockOption] notification failed: {e}')
        token, chat = _uvar(self.username, 'TELEGRAM_BOT_TOKEN'), _uvar(self.username, 'TELEGRAM_CHAT_ID')
        if not (token and chat):
            return

        def _send():
            try:
                from trading_app.service.telegram_service import TelegramService
                TelegramService(token=token, chat_id=chat).send_text(f'{title}\n{summary}')
            except Exception as e:
                logger.error(f'[StockOption] Telegram alert failed: {e}')
        threading.Thread(target=_send, daemon=True, name='StockOptionNotify').start()

    # ── the broker and the feed (overridable in tests) ──────────────────

    def _svc(self, instance: int) -> Optional[Any]:
        """That account's KiteService, rebuilt every few minutes so the morning's token is picked up."""
        at, svc = self._svcs.get(instance, (0.0, None))
        if svc is not None and _time.time() - at < _SVC_TTL_SECS:
            return svc
        from trading_app.service.kite_order_services import KiteService, apply_kite_proxy
        from trading_app.service.provider_logic import get_kite
        try:
            kite = get_kite(user=self.username, instance=instance)
            if not kite:
                return None
            if os.getenv('STATIC_IP_KEY', '').strip():
                apply_kite_proxy(kite)
            svc = KiteService(kite_instance=kite)
        except Exception as e:
            logger.warning(f'[StockOption] no Kite session at broker {instance}: {e}')
            return None
        self._svcs[instance] = (_time.time(), svc)
        return svc

    def _quote_svc(self) -> Optional[Any]:
        """Prices and contracts, in paper too: a Kite login that may read prices, the trading accounts first."""
        from trading_app.service.price_kite import choose
        return choose((self._svc(a['instance']) for a in sorted(accounts(self.username), key=lambda a: not a['tradable'])
                       if a['type'] in ('zerodha', 'kite')), lambda svc: getattr(svc, 'kite', None))

    def _contracts(self, symbol: str) -> List[Dict[str, Any]]:
        svc = self._quote_svc()
        return (svc.get_nfo_instruments(symbol) or []) if svc else []

    def _ltps(self, keys: List[str]) -> Dict[str, float]:
        """{exchange key: last price}; shared with the other algos, so Kite is asked once a second for all of them."""
        svc = self._quote_svc()
        if svc is None or not keys:
            return {}
        from trading_app.service.price_kite import PriceKite
        from trading_app.service.shared_market_reads import SharedKite
        try:
            got = SharedKite.of(PriceKite.of(svc.kite)).ltp(keys) or {}
        except Exception as e:
            logger.warning(f'[StockOption] prices unavailable: {e}')
            return {}
        return {k: float(v['last_price']) for k, v in got.items() if float((v or {}).get('last_price') or 0) > 0}

    def _quote(self, key: str) -> Dict[str, Any]:
        """One contract's full quote with its depth, {} without one. Kite refuses a quote now and then: asked again."""
        from trading_app.service.price_kite import PriceKite
        svc = self._quote_svc()
        for attempt in range(3):
            if svc is None:
                return {}
            try:
                return (PriceKite.of(svc.kite).quote([key]) or {}).get(key) or {}
            except Exception as e:
                logger.warning(f'[StockOption] quote {key} failed ({attempt + 1}/3): {e}')
                self._wait(0.6)
        return {}

    def _minutes_today(self, symbol: str, day: date) -> List[Dict[str, Any]]:
        from trading_app.service import multichart_service as mc
        return mc.algo_provider('algo_so', self.username).historical_data(
            mc.resolve_symbol(symbol), day.isoformat(), day.isoformat(), 'minute', use_cache=False) or []

    def _load_base(self, symbol: str, day: date) -> Any:
        """The settled minutes before `day`, from the store the backtest reads."""
        from trading_app.app.routes import api
        fyers = api.get_fyers_adapter()
        if fyers is None:
            raise RuntimeError('Fyers is not logged in')
        last = previous_trading_day(day).isoformat()
        minutes, _junk = api._sbr_load_minutes(fyers, api._sp_instrument_token(fyers, symbol), symbol, day.isoformat(), last,
                                               eng.WARMUP_DAYS, False)
        if minutes is None or minutes.empty:
            raise RuntimeError('no candles stored')
        if minutes.index[-1].date().isoformat() < last:
            raise RuntimeError(f'candles end on {minutes.index[-1].date()}, not {last}')
        if minutes.index[-1].strftime('%H:%M') < '15:14':          # Zerodha's stock minutes end there, Fyers' later
            raise RuntimeError(f'candles of {last} stop at {minutes.index[-1]:%H:%M}')
        return eng.frame(minutes)

    def _send_order(self, instance: int, symbol: str, tsym: str, action: str, qty: int, price: float, tag: str) -> Dict[str, Any]:
        svc = self._svc(instance)
        if svc is None:
            return {'success': False, 'error': f'no Kite session at broker {instance}', 'sent': False}
        try:
            return svc.place_option_order(symbol=symbol, strike=0, option_type='', transaction_type=action, quantity=int(qty),
                                          product=self.PRODUCT, tradingsymbol=tsym, price=price, tag=tag)
        except Exception as e:
            return {'success': False, 'error': str(e)}

    def _find_order(self, instance: int, tag: str) -> Tuple[bool, Optional[str]]:
        """(the order book was read, the order carrying `tag`)."""
        svc = self._svc(instance)
        return svc._find_order_by_tag(tag) if svc is not None else (False, None)

    def _cancel(self, instance: int, oid: str) -> None:
        svc = self._svc(instance)
        if svc is not None:
            svc.cancel_order(oid)

    def _order_state(self, instance: int, oid: str) -> Tuple[str, int, float]:
        """('DONE' | 'REJECTED' | 'PENDING', filled quantity, average price)."""
        svc = self._svc(instance)
        st = svc.get_order_status(oid) if svc is not None else {'success': False}
        if not st.get('success'):
            return 'PENDING', 0, 0.0
        status = str(st.get('status') or '').upper()
        fq, ap = int(st.get('filled_quantity') or 0), float(st.get('average_price') or 0)
        return ('DONE' if status in ('COMPLETE', 'CANCELLED') else 'REJECTED' if status == 'REJECTED' else 'PENDING'), fq, ap

    def _broker_nets(self, instance: int) -> Dict[str, int]:
        """{tradingsymbol: signed quantity of this algo's product}. Raises when unreadable."""
        svc = self._svc(instance)
        if svc is None:
            raise RuntimeError(f'no Kite session at broker {instance}')
        rows = (svc.kite.positions() or {}).get('net')
        if rows is None:
            raise RuntimeError('positions unreadable')
        return {r['tradingsymbol']: int(r.get('quantity') or 0) for r in rows if r.get('product') == self.PRODUCT}

    def _wait(self, secs: float) -> None:
        _time.sleep(secs)

    # ── keys ────────────────────────────────────────────────────────────

    @staticmethod
    def _spot_key(symbol: str) -> str:
        return {'NIFTY': 'NSE:NIFTY 50', 'BANKNIFTY': 'NSE:NIFTY BANK', 'SENSEX': 'BSE:SENSEX'}.get(symbol, f'NSE:{symbol}')

    @staticmethod
    def _opt_key(symbol: str, tsym: str) -> str:
        return ('BFO:' if symbol == 'SENSEX' else 'NFO:') + tsym

    # ── one account's orders ────────────────────────────────────────────

    def _credit(self, acct: Dict[str, Any], tsym: str, action: str, filled: int, price: float) -> None:
        if filled <= 0:
            return
        sign = 1 if action == 'BUY' else -1
        acct['held'][tsym] = int(acct['held'].get(tsym, 0)) + sign * filled
        acct['cash'] = float(acct.get('cash') or 0) - sign * filled * price
        acct.setdefault('fills', []).append({'t': _stamp(self._clock()), 'tsym': tsym, 'action': action, 'qty': filled, 'price': round(price, 2)})

    def _resolve(self, acct: Dict[str, Any]) -> bool:
        """Finish the account's last order: what filled goes on the books, the rest is cancelled. False while its fate is
        unknown; no new order is sent until then."""
        w = acct.get('working')
        if not w:
            return True
        if w.get('day', '') < self._clock().date().isoformat():
            # Yesterday's order: the book no longer lists it, so what it filled is read off the position itself.
            try:
                net = self._broker_nets(acct['instance']).get(w['tsym'], 0)
                net -= sum(int(a['held'].get(w['tsym'], 0)) for p in self.state['positions'].values() for a in p['accounts'].values()
                           if a is not acct and a['instance'] == acct['instance'])          # another set's, same contract
            except Exception:
                return False
            moved = (net - int(acct['held'].get(w['tsym'], 0))) * (1 if w['action'] == 'BUY' else -1)
            self._credit(acct, w['tsym'], w['action'], max(0, min(int(w['qty']), moved)), w['price'])
            acct['unconfirmed'] = True
            acct.pop('working')
            self._save_state()
            return True
        if not w.get('oid'):
            read, oid = self._find_order(acct['instance'], w['tag'])
            if not read:
                return False
            if not oid:                                       # never reached the broker
                acct.pop('working')
                self._save_state()
                return True
            w['oid'] = oid
            self._save_state()
        state, fq, ap = self._order_state(acct['instance'], w['oid'])
        if state == 'PENDING':
            self._cancel(acct['instance'], w['oid'])
            for _ in range(_FILL_POLLS):
                state, fq, ap = self._order_state(acct['instance'], w['oid'])
                if state != 'PENDING':
                    break
                self._wait(_FILL_WAIT)
        if state == 'PENDING':
            return False
        self._credit(acct, w['tsym'], w['action'], fq, ap or w['price'])
        acct['last_order'] = 'REJECTED' if state == 'REJECTED' else 'DONE'
        acct.pop('working')
        self._save_state()
        return True

    def _trade(self, pos: Dict[str, Any], acct: Dict[str, Any], tsym: str, action: str, qty: int) -> int:
        """Buy or sell `qty` of one contract at one account with LIMIT orders at the live book. Returns what traded."""
        key, side = self._opt_key(pos['symbol'], tsym), 'sell' if action == 'BUY' else 'buy'
        before = int(acct['held'].get(tsym, 0))
        done = lambda: abs(int(acct['held'].get(tsym, 0)) - before)
        if acct['key'] == 'paper':
            q = self._quote(key)
            hit = eng.walk_book((q.get('depth') or {}).get(side), qty)
            price = hit[0] if hit else float(q.get('last_price') or 0) if action == self.CLOSES else 0.0
            if price > 0:
                self._credit(acct, tsym, action, qty, price)
                self._save_state()
            return done()
        first = None
        for _ in range(_TRIES):
            if not self._resolve(acct):
                self._alert('stock_option_failed', f"{pos['set_name']}: order unknown at {acct['name']}",
                            f"{action} {tsym}: the broker has not said what became of it. No new order until it does. CHECK THE BROKER",
                            once=f"unknown-{acct['key']}-{tsym}-{action}")
                break
            left = qty - done()
            if left <= 0:
                break
            levels = [lv for lv in (self._quote(key).get('depth') or {}).get(side) or []
                      if float(lv.get('price') or 0) > 0 and int(lv.get('quantity') or 0) > 0]
            if not levels:
                break
            hit = eng.walk_book(levels, left)
            if not hit and action == self.OPENS:
                break
            price = hit[1] if hit else float(levels[-1]['price'])          # a thin book: close what it takes, then again
            if first is None:
                first = price
            if action == self.OPENS and (price - first) * self._sign > first * _CHASE:
                break
            if action == self.CLOSES and self.CLOSE_CUSHION:
                price = round(round(price * (1 - self._sign * self.CLOSE_CUSHION) / 0.05) * 0.05, 2)
            tag = 'so' + uuid.uuid4().hex[:14]
            acct['working'] = {'tag': tag, 'oid': None, 'day': self._clock().date().isoformat(), 'tsym': tsym, 'action': action, 'qty': left, 'price': price}
            self._save_state()                                             # before the order
            r = self._send_order(acct['instance'], pos['symbol'], tsym, action, left, price, tag)
            if not r.get('success'):
                if r.get('sent') is False:
                    acct.pop('working')
                self._alert('stock_option_failed', f"{pos['set_name']}: {action} {tsym} refused at {acct['name']}", str(r.get('error')),
                            once=f"refused-{acct['key']}-{tsym}-{action}")
                acct['last_order'] = 'REFUSED'
                self._resolve(acct)
                break
            acct['working']['oid'] = str(r.get('order_id'))
            self._save_state()
            for _poll in range(_FILL_POLLS):
                if self._order_state(acct['instance'], acct['working']['oid'])[0] != 'PENDING':
                    break
                self._wait(_FILL_WAIT)
            if self._resolve(acct) and acct.get('last_order') == 'REJECTED':
                self._alert('stock_option_failed', f"{pos['set_name']}: {action} {tsym} rejected at {acct['name']}",
                            'the broker rejected the order (margin, or the contract is not allowed): see the order book',
                            once=f"rejected-{acct['key']}-{tsym}-{action}")
                break
        else:
            self._resolve(acct)
        return done()

    def _flatten(self, pos: Dict[str, Any], acct: Dict[str, Any], marks: Dict[str, float]) -> bool:
        """Close everything this account holds for the position, capped at the broker's net. True when flat."""
        if acct['key'] != 'paper' and (_time.time() < acct.get('hold_until', 0) or not self._resolve(acct)):
            return False
        held = {t: int(h) * self._sign for t, h in acct['held'].items() if int(h) * self._sign > 0}
        if not held:
            return True
        nets = None
        if acct['key'] != 'paper':
            try:
                nets = self._broker_nets(acct['instance'])
            except Exception as e:
                self._alert('stock_option_failed', f"Stock Option: cannot read positions at {acct['name']}",
                            f'{e}. The exit is retried; square off by hand if this continues', once=f"nets-{acct['key']}")
                return False
        for tsym, h in held.items():
            real = h if nets is None else min(h, max(0, nets.get(tsym, 0) * self._sign))
            if real < h:
                # Less at the broker than on our books. Believed only when a second read, seconds later, says the same.
                seen = acct.setdefault('short_seen', {}).get(tsym)
                if not seen or seen[0] != real or _time.time() - seen[1] < _POLL_SECS - 1:
                    if not seen or seen[0] != real:
                        acct['short_seen'][tsym] = [real, _time.time()]
                    continue
                self._alert('stock_option_failed', f"Stock Option: {tsym} differs at {acct['name']}",
                            f'ours {h * self._sign}, broker {nets.get(tsym, 0)}. Closed elsewhere? Only the overlap is closed',
                            once=f"diff-{acct['key']}-{tsym}")
                acct['unconfirmed'] = True
                self._credit(acct, tsym, self.CLOSES, h - real, float(marks.get(tsym) or 0))
            if real:
                acct.pop('last_order', None)
                if not self._trade(pos, acct, tsym, self.CLOSES, real) and acct.get('last_order') in ('REJECTED', 'REFUSED'):
                    acct['hold_until'] = _time.time() + _REFUSED_SECS       # not a rejected order every two seconds
        self._save_state()
        return not any(int(v) for v in acct['held'].values()) and not acct.get('working')

    # ── the loop ────────────────────────────────────────────────────────

    def _loop(self) -> None:
        try:
            while not self._stop_event.is_set():
                now = self._clock()
                if now.weekday() >= 5 or now.hour * 60 + now.minute >= _HARD_STOP_MIN:
                    self._save_state()
                    break
                wait = _POLL_SECS
                try:
                    wait = self.tick(now)
                except Exception as e:
                    self._failed('a pass', e)
                self._stop_event.wait(wait)
        finally:
            if _instances.get(self.username) is self:
                _instances.pop(self.username, None)

    def tick(self, now: datetime) -> float:
        """One pass; returns the seconds to wait before the next."""
        if not is_trading_day(now.date()):
            return 60.0
        today = now.date().isoformat()
        day = self.state.get('day') or {}
        if day.get('date') != today:
            self.state['day'] = day = {'date': today, 'taken': {}, 'seen': {}, 'busy': {}, 'notes': {}}
            self._base.clear(); self._why.clear(); self._prepared.clear(); self._prep_failed.clear()
        if not self._stop_event.is_set() and _OPEN <= (now.hour, now.minute, now.second) and (now.hour, now.minute) < _CLOSE:
            with self._guard('watching prices'):
                self._watch(now)
            with self._guard('reading candles'):
                self._at_candles(now)
            with self._guard('waiting for a better book'):
                self._retry_wide(self._clock())
            with self._guard('rolling expiries'):
                self._rolls(self._clock())
            with self._guard('checking the broker'):
                self._reconcile()
            self.state['updated'] = now.strftime('%H:%M:%S')
        if self._prepare_one(now):
            return 0.1
        return _NEAR_POLL_SECS if self._near() else _POLL_SECS

    def rows(self) -> List[Dict[str, Any]]:
        return sos.rows(self.username)

    def _enabled(self, rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        on = {s: settings(self.username, s)['enabled'] for s in {r['set'] for r in rows}}
        return [r for r in rows if on[r['set']]]

    # ── the morning: whose CPRs are stacked ─────────────────────────────

    def _prepare_one(self, now: datetime) -> bool:
        """Read one symbol's history and say which of its strategies can trade today. Positions' symbols first."""
        if (now.hour, now.minute) >= _CLOSE:
            return False
        today = now.date()
        want: Dict[str, List[Dict[str, Any]]] = {p['symbol']: [] for p in self.state['positions'].values()}
        for r in self._enabled(self.rows()):
            want.setdefault(r['symbol'], []).append(r)
        for symbol, rows in want.items():
            sig = today.isoformat() + '|' + ','.join(sorted(r['id'] for r in rows))
            if self._prepared.get(symbol) == sig:
                continue
            tries, at = self._prep_failed.get(symbol, (0, 0.0))
            if tries and _time.time() - at < min(300, 30 * tries):
                continue
            try:
                base = self._load_base(symbol, today)
                whys = {r['id']: eng.qualifies(base, today, r) for r in rows}
            except Exception as e:
                self._prep_failed[symbol] = (tries + 1, _time.time())
                for r in rows:
                    self._why[r['id']] = f'no candles: {e}'
                if tries == 2:
                    self._alert('stock_option_failed', f'Stock Option: no candles for {symbol}', f'{e}. Asked again every few minutes', once=f'base-{symbol}')
                return True
            self._why.update(whys)
            keep = any(self._why[r['id']] is None for r in rows) or any(p['symbol'] == symbol for p in self.state['positions'].values())
            if keep:
                self._base[symbol] = base
            else:
                self._base.pop(symbol, None)
            self._prepared[symbol] = sig
            self._prep_failed.pop(symbol, None)
            if all(self._prepared.get(x, '')[:10] == today.isoformat() for x in want):
                can = [r for r in self.rows() if self._why.get(r['id'], '') is None]
                self._note(f"ready: {len(can)} of {len(self.rows())} strategies can trade today"
                           + (': ' + ', '.join(f"{r['symbol']} {'5m' if r['timeframe'] == '5minute' else '1H'}" for r in can[:30]) if can else ''), now)
                self._save_state()
            return True
        return False

    # ── every poll: prices, target, square-off ──────────────────────────

    def _near(self) -> bool:
        return any(p.get('exit') or (p.get('target') and p.get('spot') and abs(p['spot'] / p['target'] - 1) * 100 < _NEAR_PCT)
                   for p in self.state['positions'].values())

    def _watch(self, now: datetime) -> None:
        positions = self.state['positions']
        if not positions:
            return
        keys = {self._spot_key(p['symbol']) for p in positions.values()} | {self._opt_key(p['symbol'], p['tsym']) for p in positions.values()}
        px = self._ltps(sorted(keys))
        if not px:
            self._alert('stock_option_failed', 'Stock Option: OPEN POSITIONS HAVE NO PRICES',
                        'targets are not being watched: is Kite logged in?', once='no-prices')
        hm = now.strftime('%H:%M')
        for pid, p in list(positions.items()):
            with self._guard(f"watching {p['symbol']} ({p['set_name']})"):
                p['spot'] = px.get(self._spot_key(p['symbol']), p.get('spot'))
                p['mark'] = px.get(self._opt_key(p['symbol'], p['tsym']), p.get('mark'))
                if p.get('entering'):
                    p['entering'] = False
                    self._alert('stock_option_failed', f"{p['set_name']}: restarted while entering {p['symbol']}",
                                'what the broker says was filled is managed. CHECK THE BROKER')
                    for a in p['accounts'].values():
                        self._resolve(a)
                    p['entry_premium'] = self._avg(list(p['accounts'].values()), 'BUY', p['tsym'])
                if not p.get('exit') and not p.get('rolling') and self._drop_empty(pid, p, now):
                    continue
                if p.get('exit'):
                    self._finish_exit(pid, p, now)
                    continue
                fresh = px.get(self._spot_key(p['symbol']))
                if p['target'] and fresh and abs(fresh / p['target'] - 1) * 100 < _MINUTE_PCT:
                    m0, was = _stamp(now)[:16], p.get('near')
                    p['near'] = [was[0] if was and was[0][:10] == m0[:10] else m0, m0]         # first and last minute not read yet
                reason = None
                if pid in self._manual:
                    reason = 'Manual'
                elif date.fromisoformat(p['expiry']) < now.date():
                    reason = 'Expired unattended'
                elif not p['positional'] and p['entry_time'][:10] < now.date().isoformat():
                    reason = 'Square-off (late)'
                elif p['target'] and fresh and (fresh >= p['target'] if p['side'] == 'BUY' else fresh <= p['target']):
                    reason = 'Target'
                elif not p['positional'] and hm >= p['params']['square_off']:
                    # the candle that closes at the square-off time is the last one the stop is read on, at the same price
                    reason = f"Square-off {p['params']['square_off']}"
                if reason:
                    self._begin_exit(pid, p, reason, now)

    # ── every closed candle: stops first, then entries ──────────────────

    def _newest_closed(self, timeframe: str, now: datetime) -> Tuple[Optional[datetime], int]:
        """(the start of today's newest closed candle, seconds since it closed); (None, 0) before the first one."""
        bar = eng.cse.INTERVALS[timeframe]
        secs = now.hour * 3600 + now.minute * 60 + now.second
        day0 = now.replace(tzinfo=None, hour=0, minute=0, second=0, microsecond=0)
        if timeframe == '60minute' and secs >= eng.LAST_LOOK * 60:
            return day0 + timedelta(minutes=15 * 60 + 15), secs - eng.LAST_LOOK * 60
        n = (secs - eng.SESSION[0] * 60) // (bar * 60)
        if n < 1:
            return None, 0
        start = eng.SESSION[0] + (n - 1) * bar
        return day0 + timedelta(minutes=start), secs - (start + bar) * 60

    def _at_candles(self, now: datetime) -> None:
        day = self.state['day']
        holding = {p['sid'] for p in self.state['positions'].values()}
        due_pos: List[Tuple[str, Dict[str, Any], str, bool]] = []
        due_rows: List[Tuple[Dict[str, Any], str, int]] = []
        for pid, p in self.state['positions'].items():
            if p.get('exit') or p['symbol'] not in self._base:
                continue
            k, age = self._newest_closed(p['timeframe'], now)
            if k is None:                                          # before the first candle: yesterday's final close
                last = self._base[p['symbol']].index[-1]
                bar = eng.cse.INTERVALS[p['timeframe']]
                n = min(last.hour * 60 + last.minute, eng.SESSION[1] - 1) - eng.SESSION[0]
                key, age = (last.normalize() + timedelta(minutes=eng.SESSION[0] + n // bar * bar)).strftime('%Y-%m-%d %H:%M'), 99
            else:
                key = k.strftime('%Y-%m-%d %H:%M')
            if age >= _FEED_SECS and p['checked'] < key and (k is None or p.get('looked') != key):   # the last look does not count the next morning
                due_pos.append((pid, p, key, k is not None))
        # A target touched and left between two polls (TATAPOWER 2026-12-24: 09:58 dipped 0.04 past it and closed back; sold at
        # 10:00): near it each closed minute is read. Away from it a 1-hour trade's minutes are read every 5 minutes.
        m1 = _stamp(now - timedelta(minutes=1))[:16]
        close_by = [(pid, p) for pid, p in self.state['positions'].items()
                    if p.get('near') and m1[:10] + ' 09:15' <= p['near'][0] <= m1 and now.second >= _FEED_SECS and p['target'] and not p.get('exit') and p['symbol'] in self._base]
        k5, age5 = self._newest_closed('5minute', now)
        sweep = [(pid, p, k5.strftime('%Y-%m-%d %H:%M')) for pid, p in self.state['positions'].items()
                 if k5 and age5 >= _FEED_SECS and p['target'] and p['positional'] and not p.get('exit')
                 and p['symbol'] in self._base and p.get('swept', '') < k5.strftime('%Y-%m-%d %H:%M')]
        for r in self._enabled(self.rows()):
            sid = r['id']
            if self._why.get(sid, '') is not None or sid in holding or r['symbol'] not in self._base:
                continue
            p = r['params']
            if int(day['taken'].get(sid, 0)) >= int(p['max_trades']):
                continue
            k, age = self._newest_closed(r['timeframe'], now)
            if k is None or age < _FEED_SECS:
                continue
            key = k.strftime('%Y-%m-%d %H:%M')
            if day['seen'].get(sid, '') >= key:
                continue
            if age > _ENTRY_SECS:
                day['seen'][sid] = key                             # too late to act on: never looked at
                continue
            due_rows.append((r, key, age))
        if not due_pos and not due_rows and not sweep and not close_by:
            return
        need = {p['symbol'] for _, p, _, live in due_pos if live} | {r['symbol'] for r, _, _ in due_rows} | {p['symbol'] for _, p, _ in sweep}
        need |= {p['symbol'] for _, p in close_by}
        need = {s for s in need if _time.time() - self._read_at.get(s, 0.0) >= _RETRY_SECS}
        got = self._read(sorted(need), now)
        views: Dict[Tuple[str, str], eng.View] = {}

        def view(symbol, timeframe):
            if (symbol, timeframe) not in views:
                views[(symbol, timeframe)] = eng.View(self._base[symbol], got.get(symbol, eng.frame([])), timeframe, now)
            return views[(symbol, timeframe)]

        for pid, p, key, live in due_pos:
            with self._guard(f"the stop of {p['symbol']} ({p['set_name']})"):
                if live and p['symbol'] not in got:
                    continue
                v = view(p['symbol'], p['timeframe'])
                k = v.closed - 1
                age = self._newest_closed(p['timeframe'], now)[1]
                if live and (v.newest() is None or v.start(k) != key or not (v.complete(k, got[p['symbol']]) or age >= _thin_after(v))):
                    if age > 90:
                        self._alert('stock_option_failed', f"Stock Option: no candles for {p['symbol']}", 'its stop is not being read; asked again', once=f"feed-{p['symbol']}")
                    continue
                hit = v.stop_candle(p['params'], p['side'], max(p['entry_candle'], p['checked']))
                at = v.target_minute(p['side'], p['target'], p['target_from'])
                p['line'] = v.line_now(p['params'])
                if v.last_look:
                    p['looked'] = key                                  # read again on its final close tomorrow
                else:
                    p['checked'] = key
                stop_at = v.start(hit) if hit is not None else None
                if at and (stop_at is None or at < (datetime.strptime(stop_at, '%Y-%m-%d %H:%M') + timedelta(minutes=v.bar)).strftime('%Y-%m-%d %H:%M')):
                    self._begin_exit(pid, p, 'Target', now, key)
                elif stop_at:
                    self._begin_exit(pid, p, 'ST stop', now, stop_at)
        for pid, p, key in sweep:
            with self._guard(f"the target of {p['symbol']} ({p['set_name']})"):
                if p['symbol'] not in got or p.get('exit') or pid not in self.state['positions']:
                    continue
                p['swept'] = key
                self._target_in(pid, p, got[p['symbol']], now)
        for pid, p in close_by:
            with self._guard(f"the target of {p['symbol']} ({p['set_name']})"):
                if p.get('exit') or pid not in self.state['positions']:
                    continue
                m = got.get(p['symbol'])
                if now.second >= _THIN_SECS or (m is not None and m.index[-1].strftime('%Y-%m-%d %H:%M') >= m1):   # else asked again
                    p['near'] = [p['near'][1]] * 2 if p['near'][1] > m1 else None
                if m is not None:
                    self._target_in(pid, p, m, now)
        for r, key, age in due_rows:
            with self._guard(f"{r['symbol']} {r['timeframe']} ({r['set_name']})"):
                if r['symbol'] not in got:
                    continue
                v = view(r['symbol'], r['timeframe'])
                k = v.newest()
                if k is None or v.start(k) != key or not (v.complete(k, got[r['symbol']]) or age >= _thin_after(v)):
                    continue
                day['seen'][r['id']] = key
                if day['busy'].get(r['id'], '') >= key:                # the candle its last trade ended on
                    continue
                sig = v.entry(eng.params_of(r), k)
                if sig:
                    self._enter(r, sig, self._clock(), age)
        self._save_state()

    def _target_in(self, pid: str, p: Dict[str, Any], m: Any, now: datetime) -> None:
        """Sell if a closed minute in `m` traded at the target; the trade ended on the candle that minute is in."""
        m = m[m.index >= p['target_from']]
        hit = m.index[m['high'] >= p['target'] if p['side'] == 'BUY' else m['low'] <= p['target']]
        if len(hit):
            bar, at = eng.cse.INTERVALS[p['timeframe']], hit[0].hour * 60 + hit[0].minute - eng.SESSION[0]
            start = hit[0].normalize() + timedelta(minutes=eng.SESSION[0] + at // bar * bar)
            self._begin_exit(pid, p, 'Target', now, start.strftime('%Y-%m-%d %H:%M'))

    def _read(self, symbols: List[str], now: datetime) -> Dict[str, Any]:
        """{symbol: today's closed minutes} for the ones that answered."""
        if not symbols:
            return {}

        def one(s):
            self._read_at[s] = _time.time()
            try:
                return s, eng.today_minutes(self._minutes_today(s, now.date()), now)
            except Exception as e:
                logger.warning(f'[StockOption] minutes for {s} failed: {e}')
                return s, None
        with ThreadPoolExecutor(max_workers=min(4, len(symbols))) as ex:
            return {s: m for s, m in ex.map(one, symbols) if m is not None and len(m)}

    # ── entering ────────────────────────────────────────────────────────

    def _skip(self, r: Dict[str, Any], sig: Dict[str, Any], why: str, now: datetime, count: bool = True) -> None:
        if count:
            taken = self.state['day']['taken']
            taken[r['id']] = int(taken.get(r['id'], 0)) + 1
        self.state['day']['notes'][r['id']] = f"{sig['candle'][11:]} {sig['side']} not taken: {why}"
        self._note(f"{r['set_name']}: {r['symbol']} {sig['side']} not taken: {why}", now)

    def _retry_wide(self, now: datetime) -> None:
        """Entries put aside because the bid-offer gap was too wide: asked again until their two minutes are up. The
        limit itself does not move. 2026-12-22: 4 of the day's 24 entries were given up on their first quote, taken
        seconds after a candle's close, when a stock option's book is often still filling."""
        waiting = self.state['day'].get('waiting') or {}
        if not waiting:
            return
        rows = {r['id']: r for r in self._enabled(self.rows())}
        holding = {p['sid'] for p in self.state['positions'].values()}
        for sid, w in list(waiting.items()):
            if _stamp(now) < min(w['next'], w['until']):
                continue
            if sid not in rows or sid in holding:              # stopped or removed meanwhile
                waiting.pop(sid)
                continue
            waiting.pop(sid)                                   # _enter puts it back while its time lasts
            with self._guard(f"{rows[sid]['symbol']} {rows[sid]['timeframe']} ({rows[sid]['set_name']})"):
                self._enter(rows[sid], w['sig'], now, until=w['until'])
        self._save_state()

    def _wait_wide(self, r: Dict[str, Any], sig: Dict[str, Any], why: str, now: datetime, age: int, until: Optional[str]) -> bool:
        """Put the entry aside for another look at its book; False when its time is up."""
        if until is None:
            last = now.replace(hour=_LAST_ENTRY[0], minute=_LAST_ENTRY[1], second=_LAST_ENTRY[2], microsecond=0)
            until = _stamp(min(now + timedelta(seconds=max(0, _ENTRY_SECS - age)), last))
            self._note(f"{r['set_name']}: {r['symbol']} {sig['side']} waits: {why}", now)
        if _stamp(now) >= until:
            return False
        self.state['day'].setdefault('waiting', {})[r['id']] = {'sig': sig, 'until': until, 'next': _stamp(now + timedelta(seconds=_WIDE_SECS))}
        self.state['day']['notes'][r['id']] = f"{sig['candle'][11:]} {sig['side']} waiting: {why}"
        return True

    def _enter(self, r: Dict[str, Any], sig: Dict[str, Any], now: datetime, age: int = 0, until: Optional[str] = None) -> None:
        from trading_app.app.utils.event_blackout import blocked
        why = blocked(now, 'StockOption')
        if why:
            self._skip(r, sig, why, now, count=False)
            return
        symbol, right, today = r['symbol'], 'CE' if sig['side'] == 'BUY' else 'PE', now.date()
        last = float(self._base[symbol]['close'].iloc[-1])
        if abs(sig['px'] / last - 1) > _GAP_MOVE:
            self._skip(r, sig, f"price {sig['px']} against {last} at the last close: a split or a bonus? Its CPRs cannot be trusted", now)
            return
        s = settings(self.username, r['set'])
        m = mode(self.username, r['set'])
        other = next((p for p in self.state['positions'].values() if p['symbol'] == symbol and p['set'] != r['set'] and p['mode'] == m), None)
        if s['skip_held'] and other:
            self._skip(r, sig, f"{other['set_name']} already holds {other['tsym']}", now)
            return
        positional = r['timeframe'] in eng.cse.POSITIONAL_TF
        rows = [o for o in self._contracts(symbol) if o.get('instrument_type') in ('CE', 'PE') and eng._exp(o)]
        expiry = eng.expiry_for(sorted({eng._exp(o) for o in rows}), today, positional, eng.sessions_ahead)
        if expiry is None:
            self._skip(r, sig, 'no option contract listed (is Kite logged in?)', now)
            return
        premium, marks = _PREMIUM.get(symbol), None
        if premium:
            near = [o for o in rows if o['instrument_type'] == right and eng._exp(o) == expiry and abs(o['strike'] / sig['px'] - 1) < 0.05]
            px = self._ltps([self._opt_key(symbol, o['tradingsymbol']) for o in near])
            marks = {o['tradingsymbol']: px[self._opt_key(symbol, o['tradingsymbol'])] for o in near if self._opt_key(symbol, o['tradingsymbol']) in px}
        con = eng.pick_contract(rows, expiry, right, sig['px'], premium, marks)
        if not con or not int(con.get('lot_size') or 0):
            self._skip(r, sig, 'no strike found', now)
            return
        lot, tsym = int(con['lot_size']), con['tradingsymbol']
        row = lambda key, name, inst, lots: {'key': key, 'name': name, 'instance': inst, 'lots': lots, 'qty': lots * lot, 'held': {}, 'cash': 0.0, 'fills': []}
        book = ({str(a['instance']): row(str(a['instance']), a['name'], a['instance'], a['lots']) for a in accounts(self.username, r['set']) if a['tradable']}
                if m == 'live' else {'paper': row('paper', 'Paper', 0, s['lots'])})
        q = self._quote(self._opt_key(symbol, tsym))
        gap = eng.gap_pct(q, max(a['qty'] for a in book.values()))
        if gap is None or gap > s['max_gap_pct']:
            why = f"{tsym}: " + ('not enough bids and offers for the lot' if gap is None
                                 else f"bid–offer gap {gap:.1f} % is above {s['max_gap_pct']:g} %")
            if not self._wait_wide(r, sig, why, now, age, until):
                self._skip(r, sig, why, now)
            return
        taken = self.state['day']['taken']
        taken[r['id']] = int(taken.get(r['id'], 0)) + 1
        pid = f"{r['id']}-{now.strftime('%Y%m%d%H%M%S')}"
        pos = {'id': pid, 'sid': r['id'], 'set': r['set'], 'set_name': r['set_name'], 'n': r.get('n'), 'symbol': symbol, 'timeframe': r['timeframe'], 'label': r['label'], 'mode': m,
               'positional': positional, 'params': eng.params_of(r), 'side': sig['side'], 'right': right, 'strike': con['strike'],
               'expiry': expiry.isoformat(), 'tsym': tsym, 'lot_size': lot, 'px': sig['px'], 'line': sig['line'], 'sl': sig['line'],
               'target': sig['target'], 'level': sig['level'], 'entry_candle': sig['candle'], 'checked': sig['candle'],
               'target_from': eng.candle_after(sig['candle'], r['timeframe']), 'entry_time': _stamp(now), 'gap_pct': round(gap, 2),
               'contracts': [tsym], 'rolls': 0, 'accounts': book, 'entering': True, 'spot': sig['px'], 'mark': q.get('last_price')}
        self.state['positions'][pid] = pos
        self._save_state()                                         # before the first order
        for a in book.values():
            self._trade(pos, a, tsym, 'BUY', a['qty'])
        pos['entering'] = False
        if self._drop_empty(pid, pos, now):
            return
        got = [a for a in book.values() if int(a['held'].get(tsym, 0)) > 0]
        pos['entry_premium'] = self._avg(got, 'BUY', tsym)
        self.state['day']['notes'][r['id']] = f"{sig['candle'][11:]} {sig['side']}: bought {tsym} @ {pos['entry_premium']}"
        self._alert('stock_option_entry', f"{r['set_name']} ({m}): BOUGHT {tsym} @ {pos['entry_premium']}",
                    f"{symbol} {sig['side']} at {sig['px']} · stop line {sig['line']}" + (f" · target {sig['target']}" if sig['target'] else '')
                    + ' · ' + ', '.join(f"{a['name']} {a['held'][tsym]}" for a in got))
        self._save_state()

    @staticmethod
    def _avg(accts: List[Dict[str, Any]], action: str, tsym: str) -> Optional[float]:
        f = [x for a in accts for x in a.get('fills', []) if x['action'] == action and x['tsym'] == tsym]
        q = sum(x['qty'] for x in f)
        return round(sum(x['qty'] * x['price'] for x in f) / q, 2) if q else None

    def _drop_empty(self, pid: str, pos: Dict[str, Any], now: datetime) -> bool:
        """After an entry: True when no account holds anything and no order is still open anywhere."""
        if any(a.get('working') or any(int(h) for h in a['held'].values()) for a in pos['accounts'].values()):
            return False
        self.state['positions'].pop(pid, None)
        self.state['day']['notes'][pos['sid']] = f"{pos['side']} {pos['tsym']}: the order did not fill"
        self._alert('stock_option_failed', f"{pos['set_name']}: {pos['tsym']} not bought", 'no account got a fill; not tried again on this candle')
        self._save_state()
        return True

    # ── leaving ─────────────────────────────────────────────────────────

    def _begin_exit(self, pid: str, p: Dict[str, Any], reason: str, now: datetime, candle: Optional[str] = None) -> None:
        """`candle` = the closed candle the trade ended on; without it, the one still forming. No new entry on that candle."""
        self._manual.discard(pid)
        p['exit'] = {'reason': reason, 'at': _stamp(now), 'spot': p.get('spot')}
        if not candle:
            k, _age = self._newest_closed(p['timeframe'], now)
            candle = eng.candle_after(k.strftime('%Y-%m-%d %H:%M'), p['timeframe']) if k else f'{now.date()} 09:15'
        self.state['day']['busy'][p['sid']] = candle
        self._note(f"{p['tsym']}: exit, {reason}", now)
        self._save_state()
        self._finish_exit(pid, p, now)

    def _finish_exit(self, pid: str, p: Dict[str, Any], now: datetime) -> None:
        """Tried every poll until every account is flat, then booked."""
        marks = {p['tsym']: p.get('mark') or 0}
        if p['exit']['reason'] == 'Expired unattended':             # settled by the exchange: nothing left to sell
            for a in p['accounts'].values():
                a.pop('working', None)
                for t, h in list(a['held'].items()):
                    self._credit(a, t, self.CLOSES, abs(int(h)), float(marks.get(t) or 0))
                a['unconfirmed'] = True
            self._alert('stock_option_failed', f"{p['set_name']}: {p['tsym']} expired while not watched",
                        'booked at the last price seen. A stock option in the money is settled by DELIVERY: CHECK THE BROKER')
            self._book(pid, p, now)
            return
        flat = True
        for a in p['accounts'].values():
            if not self._flatten(p, a, marks):
                flat = False
                if (now.replace(tzinfo=None) - datetime.strptime(p['exit']['at'], '%Y-%m-%d %H:%M:%S')).total_seconds() > 30:
                    self._alert('stock_option_failed', f"{p['set_name']}: EXIT NOT DONE at {a['name']}",
                                f"{p['tsym']}: tried every few seconds; square off by hand if this continues", once=f"exit-{pid}-{a['key']}")
        if flat:
            self._book(pid, p, now)

    def _rolls(self, now: datetime) -> None:
        """1 hour: the contract expires with the trade still on. Sell it, then buy the same strike on the next expiry."""
        if not _ROLL_AT <= (now.hour, now.minute) < _CLOSE:
            return
        for pid, p in list(self.state['positions'].items()):
            if not p['positional'] or p.get('exit') or p.get('entering'):
                continue
            exp = date.fromisoformat(p['expiry'])
            before = settings(self.username, p['set'])['roll_before']
            due = trading_days_before(exp, before) if before and p['symbol'] not in _PREMIUM else exp
            if now.date() < due and not p.get('rolling'):
                continue
            if p['symbol'] in self._base and p['checked'] < f'{now.date()} 14:15' and (now.hour, now.minute) < (15, 20):
                continue                                           # the 14:15 candle may still be the stop
            p['rolling'] = True
            if not all([self._flatten(p, a, {p['tsym']: p.get('mark') or 0}) for a in p['accounts'].values()]):
                continue
            rows = [o for o in self._contracts(p['symbol']) if o.get('instrument_type') == p['right'] and eng._exp(o) and eng._exp(o) > exp]
            con = eng.pick_contract(rows, min((eng._exp(o) for o in rows), default=exp), p['right'], p['strike']) if rows else None
            if not con:
                self._alert('stock_option_failed', f"{p['set_name']}: {p['tsym']} not rolled", 'no later contract listed; the trade ends here')
                p['exit'] = {'reason': 'Expiry (not rolled)', 'at': _stamp(now), 'spot': p.get('spot')}
                self._book(pid, p, now)
                continue
            old = p['tsym']
            p.update(tsym=con['tradingsymbol'], strike=con['strike'], expiry=eng._exp(con).isoformat(), rolls=p['rolls'] + 1, rolling=False)
            p['contracts'].append(p['tsym'])
            self._save_state()
            for a in p['accounts'].values():
                self._trade(p, a, p['tsym'], 'BUY', a['qty'])
            if not any(int(h) for a in p['accounts'].values() for h in a['held'].values()) and not any(a.get('working') for a in p['accounts'].values()):
                self._alert('stock_option_failed', f'Stock Option: {old} sold, {p["tsym"]} not bought', 'the trade ends here')
                p['exit'] = {'reason': 'Expiry (not rolled)', 'at': _stamp(now), 'spot': p.get('spot')}
                p['tsym'] = old
                self._book(pid, p, now)
                continue
            self._alert('stock_option_entry', f"{p['set_name']} ({p['mode']}): rolled {old} to {p['tsym']}", f"expires {p['expiry']}")
            self._save_state()

    def _reconcile(self) -> None:
        """Every minute, live: our books against the broker's, every position that holds a contract added up."""
        live = [p for p in self.state['positions'].values() if p['mode'] == 'live' and not p.get('exit')]
        if not live or _time.time() - self._reconciled_at < _RECONCILE_SECS:
            return
        self._reconciled_at = _time.time()
        ours: Dict[int, Dict[str, int]] = {}
        names: Dict[int, str] = {}
        for p in live:
            for a in p['accounts'].values():
                if a.get('working'):
                    self._resolve(a)
                names[a['instance']] = a['name']
                for t, h in a['held'].items():
                    ours.setdefault(a['instance'], {})[t] = ours.get(a['instance'], {}).get(t, 0) + int(h)
        for inst, held in ours.items():
            try:
                nets = self._broker_nets(inst)
            except Exception as e:
                self._alert('stock_option_failed', f'Stock Option: cannot read positions at {names[inst]}', str(e), once=f'nets-{inst}')
                continue
            for t, h in held.items():
                if h * self._sign > nets.get(t, 0) * self._sign:
                    self._alert('stock_option_failed', f'Stock Option: {t} differs at {names[inst]}', f'ours {h}, broker {nets.get(t, 0)}', once=f'diff-{inst}-{t}')

    def _book(self, pid: str, p: Dict[str, Any], now: datetime) -> None:
        from trading_app.Backtest.st_bb_rsi_engine import brokerage_for
        legs, gross, charges = {}, 0.0, 0.0
        for key, a in p['accounts'].items():
            bought = [f for f in a.get('fills', []) if f['action'] == self.OPENS]        # the opening fills: sales when it sells first
            if not bought:
                continue
            c = brokerage_for(a['lots']) * len({f['tsym'] for f in bought})
            first, sold = bought[0]['tsym'], [f for f in a['fills'] if f['action'] == self.CLOSES]
            legs[key] = {'name': a['name'], 'lots': a['lots'], 'qty': sum(f['qty'] for f in bought if f['tsym'] == first),
                         'entry': self._avg([a], self.OPENS, first), 'exit': self._avg([a], self.CLOSES, sold[-1]['tsym']) if sold else None,
                         'entry_time': bought[0]['t'], 'exit_time': sold[-1]['t'] if sold else _stamp(now),
                         'pnl': round(float(a['cash']), 2), 'charges': c, 'fills': a['fills'], 'unconfirmed': a.get('unconfirmed') or None}
            gross += float(a['cash'])
            charges += c
        self.state['positions'].pop(pid, None)
        if legs:
            one = next(iter(legs.values()))
            row = {'id': pid, 'sid': p['sid'], 'set': p['set'], 'set_name': p['set_name'], 'n': p['n'], 'date': now.date().isoformat(), 'mode': p['mode'], 'symbol': p['symbol'],
                   'timeframe': p['timeframe'], 'label': p['label'], 'side': p['side'], 'option_type': p['right'], 'strike': p['strike'],
                   'expiry': p['expiry'], 'tsym': p['tsym'], 'contracts': p['contracts'], 'rolls': p['rolls'], 'lot_size': p['lot_size'],
                   'signal_candle': p['entry_candle'], 'entry_time': p['entry_time'], 'exit_time': _stamp(now), 'result': p['exit']['reason'],
                   'index_entry': p['px'], 'index_exit': p['exit'].get('spot'), 'sl': p['sl'], 'target': p['target'],
                   'entry_premium': one['entry'], 'exit_premium': one['exit'], 'gap_pct': p.get('gap_pct'), 'legs': legs,
                   'pnl': round(gross, 2), 'charges': round(charges, 2), 'net': round(gross - charges, 2)}
            self._add_history(row)
            self._alert('stock_option_exit', f"{p['set_name']} ({p['mode']}): {self.CLOSED} {p['tsym']} @ {one['exit']}",
                        f"{p['exit']['reason']} · ₹{row['net']:,.0f} after charges")
        self._save_state()


def ensure_running(username: str, source: str = '') -> bool:
    """Start the thread for the session when it is enabled and has strategies, or holds a position (managed whatever Stop says)."""
    now = _now()
    if now.weekday() >= 5 or not (_START_MIN <= now.hour * 60 + now.minute < _HARD_STOP_MIN):
        return False
    with _start_lock:
        inst = get_instance(username)
        if inst and inst.is_running():
            return False
        if not load_state().get('positions') and not any(x['rows'] and settings(username, x['id'])['enabled'] for x in sos.sets(username)):
            return False
        logger.info(f'[StockOption {source}] starting thread for {username}')
        StockOptionAlgo(username).start()
    return True
