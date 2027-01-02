"""ST + BB + RSI + R1/S1 — the base thread of the live index-options algos.

The ST + BB + RSI tabs (NIFTY, BANKNIFTY, SENSEX) were removed on 2026-10-25; what is left
is the machinery ``algo/simple_trader`` subclasses. ``NIFTY`` is only the default Profile
of these helpers — nothing starts it, routes to it or schedules it.

The rule is ``Backtest/st_bb_rsi_engine.py`` (its ``signals`` is called as-is),
decided one closed 3-minute candle at a time by ``service/st_bb_rsi_live_engine.py``.
This module is the thread around it: the clock, the candles, the option leg, the
orders and the record. Its rules about real money:

**The brokers decide paper or live** (since 2026-12-08; ``STBB_MODE`` is no longer read).
With no account assigned every entry and exit is recorded at the option's real premium
and no order is sent. With one or more accounts carrying ``BROKER_N_STBB_ACTIVE=true``
(zerodha/fyers, active; read at EACH ENTRY, never cached) it buys and sells at market
at each of them. An account without ``BROKER_N_STBB_LOTS`` is refused, never
guessed. A position already open keeps the mode it was entered with.

**The trade is on the index; the order is an option.** Long (RSI above the level,
close above the upper Bollinger band and R1, SuperTrend up) buys the ≈``STBB_PREMIUM``
(250) CALL of the front weekly expiry; short (the mirror, through S1) buys the PUT.
There is no target and no stop: the trade ends when a later candle's close puts
SuperTrend against it, or at the 15:14 square-off. Live, an optional SL-M may rest
at the broker as a floor in case THIS APP is down when the market runs —
``STBB_BACKSTOP_PCT`` (percent of the entry premium; **0 = none, the default**).

**Candles** — today's and the previous sessions' 1-minute bars from Fyers, resampled
to 3 minutes anchored on 09:15 with the same closing-minute junk filter as the
backtest, so the live decision reads the numbers the backtest read.

**The books are the broker's.** A live leg's entry and exit are its real average
fills, read back from the order book. A trade is written to history once every
leg's fills are in (or two minutes after its exit, flagged).

**Sizing** is the flag, nothing else: a live order is ``BROKER_N_STBB_LOTS`` lots at each
account carrying ``BROKER_N_STBB_ACTIVE=true`` (an account without it is refused);
a paper trade takes the first flagged account's lots, or 1. There is no compounding.

State is ``st_bb_rsi_state.json`` (today; rebuilt after a restart) and every closed
trade is a row in ``st_bb_rsi_trades_history.json``.
"""

import json
import os
import threading
import time as _time
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

import pandas as pd

from trading_app.app.utils.logger import logger
from trading_app.service import st_bb_rsi_live_engine as eng
from trading_app.algo.common import ist_now as _now, user_var as _uvar

_DIR = os.path.dirname(__file__)
STATE_FILE = os.path.join(_DIR, 'st_bb_rsi_state.json')
HISTORY_FILE = os.path.join(_DIR, 'st_bb_rsi_trades_history.json')

_IST = timezone(timedelta(hours=5, minutes=30))
SYMBOL = 'NIFTY'


class Profile:
    """What differs between the three algos: the index, the env-variable prefix, the
    premium default, the files, the exchange the options trade on."""

    def __init__(self, symbol, key, pfx, premium, instrument, tag, label):
        self.symbol, self.key, self.pfx = symbol, key, pfx
        self.bpfx = pfx                                    # the broker flags' key (a Simple Trader tab's set, 2026-12-08)
        self.premium, self.instrument = premium, instrument
        self.tag, self.label = tag, label                  # log tag, human title

    def state_file(self) -> str:
        return STATE_FILE if self.key == 'stbb' else os.path.join(_DIR, f'st_bb_rsi_{self.symbol.lower()}_state.json')

    def history_file(self) -> str:
        return HISTORY_FILE if self.key == 'stbb' else os.path.join(_DIR, f'st_bb_rsi_{self.symbol.lower()}_trades_history.json')


NIFTY = Profile('NIFTY', 'stbb', 'STBB', 250, 'NFO', 'STBB', 'ST+BB+RSI NIFTY')
_POLL_SECS = 5
# A candle is read 1 s after it closes, and re-tried every second until the feed has its last minute.
# It was 5 s on a 5 s poll: orders went out 7-12 s after the close, and on 2 Nov 2026 (ST6, SENSEX
# 75300 CE) the premium had run 474.05 → 481.9 by the 09:20:07 entry and 525.40 → 518.6 by the
# 11:35:11 exit — 14.65 pts against the backtest, which fills at the close of the minute before.
_FEED_SECS = 1
_FAST_POLL_SECS = 1
_FAST_WINDOW_SECS = 20
_BAR_LAG = timedelta(minutes=eng.BAR_MINUTES, seconds=_FEED_SECS)
_OPEN_MIN = 9 * 60 + 15
_HARD_STOP_MIN = 15 * 60 + 30
_PRIOR_DAYS = 14                      # calendar days of 1-minute history: indicators' run-in + yesterday's pivots
_STOPPABLE = ('zerodha', 'kite', 'fyers')
_SYNC_SECS = 15
_BOOK_WAIT_SECS = 120
_EXIT_TRIES = 40                      # a Fyers sale that was refused is sent again every _SYNC_SECS, this many times
_STALE_SECS = 150                     # an entry candle older than this at the moment of reading is a LATE entry
_ENTRY_TRIES = 6                      # a refused / unpriced entry is retried this many times (every _RETRY_SECS)
_RETRY_SECS = 10

_instances: Dict[str, 'StBbRsiAlgo'] = {}


def get_instance(username: str, p: Profile = NIFTY) -> Optional['StBbRsiAlgo']:
    return _instances.get(f'{p.key}:{username}')


def _hhmm(dt: datetime) -> str:
    return dt.strftime('%H:%M')


def _hhmmss(dt: datetime) -> str:
    """A leg's own clock: each account's order goes out on its own, seconds apart."""
    return dt.strftime('%H:%M:%S')


# ── settings (read where used, never cached) ──────────────────────────────


def _flag(username, name, default='false') -> bool:
    return _uvar(username, name, default).lower() in ('true', '1', 'yes')


def _num(username, name, default: float) -> float:
    try:
        return float(_uvar(username, name, str(default)))
    except (TypeError, ValueError):
        return float(default)


def switch(username, p: Profile = NIFTY) -> str:
    """The tab's Live / Paper toggle (2026-12-08 night): ``ALGO_<set>_SWITCH`` = live | paper for a Simple Trader
    set (SIMPLE / AR1 / BS1), live when unset — so the brokers alone decide, as before the toggle. Only a set has
    one; the base profile (``bpfx == pfx``) is always 'live' here."""
    if p.bpfx == p.pfx:
        return 'live'
    return 'paper' if _uvar(username, f'ALGO_{p.bpfx}_SWITCH', 'live').strip().lower() == 'paper' else 'live'


def mode(username, p: Profile = NIFTY) -> str:
    """LIVE when the tab's toggle is Live AND at least one active zerodha / fyers account carries
    ``BROKER_N_<set>_ACTIVE=true``; PAPER otherwise (toggle on Paper, or no broker). ``<prefix>_MODE`` is
    not read. Read at each entry; a position already open keeps the legs it was entered with and is
    still sold at those accounts (the leg decides, not the toggle)."""
    if switch(username, p) == 'paper':
        return 'paper'
    return 'live' if any(a.get('stoppable') for a in _accts(username, p)) else 'paper'


def direction(username, p: Profile = NIFTY) -> str:
    v = _uvar(username, f'{p.pfx}_DIRECTION', 'both').lower()
    return v if v in ('long', 'short', 'both') else 'both'


def settings(username, p: Profile = NIFTY) -> Dict[str, Any]:
    return {
        'mode': mode(username, p),
        'premium': _num(username, f'{p.pfx}_PREMIUM', p.premium),
        'direction': direction(username, p),
        'max_trades': max(1, int(_num(username, f'{p.pfx}_MAX_TRADES', 2))),
        'rsi_level': _num(username, f'{p.pfx}_RSI_LEVEL', 70),
        'rsi_len': int(_num(username, f'{p.pfx}_RSI_LEN', 14)),
        'st_len': int(_num(username, f'{p.pfx}_ST_LEN', 10)),
        'st_mult': _num(username, f'{p.pfx}_ST_MULT', 2),
        'bb_len': int(_num(username, f'{p.pfx}_BB_LEN', 20)),
        'bb_mult': _num(username, f'{p.pfx}_BB_MULT', 2),
        'require_green': _flag(username, f'{p.pfx}_REQUIRE_GREEN', 'false'),
        'backstop_pct': _num(username, f'{p.pfx}_BACKSTOP_PCT', 0),
        'enabled': _uvar(username, f'{p.pfx}_ENABLED', 'true').lower() != 'false',
    }


def accounts(username, p: Profile = NIFTY) -> List[Dict[str, Any]]:
    """The accounts a live entry reaches: typed, active, BROKER_N_STBB_ACTIVE, and a
    broker this app can hold a stop at. ``lots`` is BROKER_N_STBB_LOTS (None when
    unset — such an account is refused, never guessed)."""
    from trading_app.app.routes.api import is_broker_active
    out = []
    for i in range(1, 21):
        b_type = _uvar(username, f'BROKER_{i}_TYPE').lower()
        if not b_type or not is_broker_active(username, i):
            continue
        if not _flag(username, f'BROKER_{i}_{p.bpfx}_ACTIVE'):
            continue
        try:
            lots = int(_uvar(username, f'BROKER_{i}_{p.bpfx}_LOTS')) or None
        except (TypeError, ValueError):
            lots = None
        out.append({'instance': i, 'type': b_type, 'lots': lots,
                    'name': _uvar(username, f'BROKER_{i}_NAME', f'{b_type} {i}'),
                    'stoppable': b_type in _STOPPABLE})
    return out


# ── the record ────────────────────────────────────────────────────────────

def load_history(p: Profile = NIFTY) -> List[Dict[str, Any]]:
    try:
        with open(p.history_file()) as f:
            rows = json.load(f)
        return rows if isinstance(rows, list) else []
    except Exception:
        return []


def _append_history(row: Dict[str, Any], p: Profile = NIFTY) -> None:
    rows = load_history(p)
    rows.append(row)
    hf = p.history_file()
    tmp = hf + '.tmp'
    with open(tmp, 'w') as f:
        json.dump(rows, f, indent=2, default=str)
    os.replace(tmp, hf)


def _accts(username, p: Profile = NIFTY) -> List[Dict[str, Any]]:
    return accounts(username) if p is NIFTY else accounts(username, p)


def paper_lots(username, p: Profile = NIFTY) -> int:
    """A paper trade's size: the lots flag (BROKER_N_STBB_LOTS) of the first account
    flagged for this algo, so a paper day is sized like the live one would be — and
    1 lot when no account is flagged. Paper has no sizing settings of its own."""
    for a in _accts(username, p):
        if a.get('lots'):
            return int(a['lots'])
    return 1


class StBbRsiAlgo:
    """One thread per user per index; one day at a time."""

    def __init__(self, username: str, profile: Profile = NIFTY):
        self.username = username
        self.p = profile
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()
        self.state: Dict[str, Any] = {}

    # ── lifecycle ───────────────────────────────────────────────────────

    def start(self) -> None:
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True, name=f'StBbRsiAlgoThread-{self.p.symbol}')
        self._thread.start()
        _instances[f'{self.p.key}:{self.username}'] = self
        logger.info(f'[{self.p.tag}] thread started')

    def stop(self) -> None:
        self._stop_event.set()
        _instances.pop(f'{self.p.key}:{self.username}', None)
        logger.info(f'[{self.p.tag}] stop requested')

    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    # ── state ───────────────────────────────────────────────────────────

    _unread = False                    # today's state file is there but could not be read

    def _load_state(self, today: str) -> Dict[str, Any]:
        self._unread = False
        try:
            with open(self.p.state_file()) as f:
                st = json.load(f)
            if st.get('day', {}).get('date') == today:
                return st
        except FileNotFoundError:
            pass
        except Exception as e:
            self._unread = True
            logger.error(f'[{self.p.tag}] state file could not be read: {e}')
        return {'day': eng.new_day(today), 'log': []}

    def _save_state(self) -> None:
        with self._lock:
            sf = self.p.state_file()
            tmp = sf + '.tmp'
            try:
                with open(tmp, 'w') as f:
                    json.dump(self.state, f, indent=2, default=str)
                os.replace(tmp, sf)
            except Exception as e:
                logger.error(f'[{self.p.tag}] state save failed: {e}')

    def _note(self, text: str) -> None:
        logger.info(f'[{self.p.tag}] {text}')
        self.state.setdefault('log', []).append({'t': _hhmm(_now()), 'text': text})
        self.state['log'] = self.state['log'][-200:]

    # ── market data (overridable in tests) ──────────────────────────────

    def _bars(self, today: date, now: datetime) -> pd.DataFrame:
        """Closed 3-minute candles: the last _PRIOR_DAYS days of 1-minute Fyers bars,
        the junk-filtered and 09:15-anchored resample the backtest uses, with the
        candle still forming dropped."""
        from trading_app.service import multichart_service as mc
        # Each algo's own ALGO_<KEY>_DATA_PROVIDER (ALGO_ST1 … ALGO_ST7) orders the brokers.
        raw = self._history_rows(mc.algo_provider(f'algo_{self.p.key}', self.username), today)
        return self._candles(raw, now) if raw else pd.DataFrame()

    def _candles(self, raw: List[Dict[str, Any]], now: datetime) -> pd.DataFrame:
        """The closed candles of the 1-minute rows `raw` as of `now` (see `_bars`)."""
        m = pd.DataFrame(raw)
        m['date'] = pd.to_datetime(m['date'])
        m = m.set_index('date').sort_index()
        if getattr(m.index, 'tz', None) is not None:
            m.index = m.index.tz_localize(None)
        m = m[~m.index.duplicated(keep='last')]
        # Closing-minute junk Fyers sometimes serves for the newest sessions (see
        # api._sbr_load_bars): a bar after 15:15 spanning > 0.3 % is not real.
        late = (m.index.hour * 60 + m.index.minute) >= 15 * 60 + 15
        m = m[~(late & ((m['high'] - m['low']) > 0.003 * m['close']))]
        # Only the 09:15-15:29 session. Zerodha / Fyers serve the F&O closing session's minutes
        # (15:30-15:39) for a FUTURE; read into the last candle they moved the day's close, and
        # with it the next day's pivots — the backtest (ICICI's continuous future, Quantman's
        # candles) ends at 15:29. On 2026-11-17 the 15:39 close (25,321 vs 25,300) put R1 14 pts
        # higher, and Simple Trader 4 and 5 missed the 09:15 BUY their backtests took.
        mins = m.index.hour * 60 + m.index.minute
        m = m[(mins >= 9 * 60 + 15) & (mins < 15 * 60 + 30)]
        anchor = pd.Timedelta(hours=9, minutes=15)
        key = (m.index - anchor).floor(f'{self._bar_minutes()}min') + anchor
        bars = m.groupby(key).agg(open=('open', 'first'), high=('high', 'max'), low=('low', 'min'),
                                  close=('close', 'last'), volume=('volume', 'sum')).dropna(subset=['open', 'close'])
        bars.index.name = 'date'
        # A candle stamped s closes at s + bar; it is read _FEED_SECS after that.
        cutoff = pd.Timestamp(now.replace(tzinfo=None) - timedelta(minutes=self._bar_minutes(), seconds=_FEED_SECS))
        bars = bars[bars.index <= cutoff]
        # ...and only once the feed has its LAST minute (or a later one): read a second after the close,
        # a candle built without it would be decided on a close it never had. The tick tries again.
        if len(bars) and len(m):
            last_min = bars.index[-1] + pd.Timedelta(minutes=self._bar_minutes() - 1)
            if m.index[-1] < last_min:
                bars = bars.iloc[:-1]
        return bars

    # ── hooks the Simple Trader algos override (defaults: this algo's own) ──

    def _history_rows(self, adapter, today: date) -> List[Dict[str, Any]]:
        from trading_app.service import multichart_service as mc
        return adapter.historical_data(mc.resolve_symbol(self.p.symbol),
                                       (today - timedelta(days=_PRIOR_DAYS)).isoformat(),
                                       today.isoformat(), 'minute', use_cache=False) or []

    def _bar_minutes(self) -> int:
        return eng.BAR_MINUTES

    def _settings(self) -> Dict[str, Any]:
        return settings(self.username, self.p)

    def _decide(self, day, bars, s) -> List[Dict[str, Any]]:
        return eng.on_bar(day, bars, s)

    def _clock_exits(self, day, hhmm: str, cutoff: str) -> List[Dict[str, Any]]:
        return eng.time_exits(day, hhmm, cutoff)

    def _kite(self):
        """The Kite session prices are read from: the first flagged account's, else instance 1, else any other
        Kite login — the first one Kite gives prices to (broker 2 takes orders but may not read them, 31 Dec 2026).
        A Fyers account is not a Kite login. Pricing off the broker that fills the order keeps the strike picked
        and the premium booked on one contract and one feed: DATA_PROVIDER=FYERS served
        stale spot and option quotes once its 5,000/day cap was hit (2026-10-21: NIFTY spot
        22,971 against a real ~22,750, a 23200 PE quoted 263 that filled at 503; SENSEX
        got no quote at all)."""
        try:
            from trading_app.app.routes.api import get_kite
            from trading_app.service.price_kite import PriceKite, choose        # reads only; every order takes its own session
            ids = [a['instance'] for a in _accts(self.username, self.p) if a.get('stoppable') and a.get('type') != 'fyers'] + [1]

            def logins():
                for i in dict.fromkeys(ids):
                    yield get_kite(user=self.username, instance=i)
                for i in range(1, 21):
                    if i not in ids and _uvar(self.username, f'BROKER_{i}_TYPE').lower() in ('zerodha', 'kite'):
                        yield get_kite(user=self.username, instance=i)
            return PriceKite.of(choose(logins()))
        except Exception as e:
            logger.debug(f'[{self.p.tag}] no Kite session: {e}')
            return None

    def _spot(self) -> Optional[float]:
        from trading_app.service.strategy_signal_service import SYMBOL_CONFIG
        kite = self._kite()
        key = (SYMBOL_CONFIG.get(self.p.symbol) or {}).get('kite_key')
        if kite and key:
            try:
                v = float(((kite.ltp([key]) or {}).get(key) or {}).get('last_price') or 0)
                if v:
                    return v
            except Exception as e:
                logger.debug(f'[{self.p.tag}] Kite spot unavailable: {e}')
        from trading_app.app.routes.order_placement_api import _spot
        try:
            v = _spot(self.p.symbol)
            return float(v) if v else None
        except Exception as e:
            logger.debug(f'[{self.p.tag}] spot unavailable: {e}')
            return None

    def _kite_premiums(self, strikes: List[int], option_type: str) -> Dict[int, float]:
        """One Kite ltp call for a whole ladder of strikes: {strike: last price}.
        BFO for SENSEX, NFO otherwise. Empty when Kite cannot answer."""
        kite = self._kite()
        if not kite:
            return {}
        try:
            from trading_app.service.kite_order_services import KiteService
            svc = KiteService(kite_instance=kite)
            ex = 'BFO' if self.p.symbol == 'SENSEX' else 'NFO'
            keys = {}
            for k in strikes:
                sym = svc.get_option_symbol(self.p.symbol, k, option_type)
                if sym:
                    keys[f'{ex}:{sym}'] = k
            if not keys:
                return {}
            got = kite.ltp(list(keys)) or {}
            return {k: float(got[key]['last_price']) for key, k in keys.items()
                    if float((got.get(key) or {}).get('last_price') or 0) > 0}
        except Exception as e:
            logger.warning(f'[{self.p.tag}] Kite option quotes unavailable: {e}')
            return {}

    def _premium(self, strike: int, option_type: str) -> Optional[float]:
        got = self._kite_premiums([int(strike)], option_type)
        if got:
            return got[int(strike)]
        from trading_app.app.routes.order_placement_api import option_ltp
        try:
            v = option_ltp(self.p.symbol, int(strike), option_type)
            return float(v) if v else None
        except Exception:
            return None

    def _chain_step(self) -> int:
        from trading_app.app.routes.order_placement_api import _chain_meta
        try:
            return int((_chain_meta(self.p.symbol) or {}).get('step') or 50)
        except Exception:
            return 50

    # ── the loop ────────────────────────────────────────────────────────

    def _loop(self) -> None:
        try:
            while not self._stop_event.is_set():
                now = _now()
                mins = now.hour * 60 + now.minute
                if now.weekday() >= 5 or mins >= _HARD_STOP_MIN:
                    if self.state:
                        self._note('session over — thread exits')
                        self._save_state()
                    break
                if mins < _OPEN_MIN + self._bar_minutes():      # the 09:15 candle closes at 09:18
                    self._stop_event.wait(10)
                    continue
                try:
                    self.tick(now)
                except Exception as e:
                    logger.error(f'[{self.p.tag}] tick failed: {e}', exc_info=True)
                self._stop_event.wait(self._poll_wait(_now()))
        finally:
            _instances.pop(f'{self.p.key}:{self.username}', None)

    def tick(self, now: datetime) -> None:
        today = now.date()
        if not self.state or self.state['day']['date'] != today.isoformat():
            self.state = self._load_state(today.isoformat())
        day = self.state['day']
        if day.get('last_bar') is None and not day.get('watch_from'):
            # When this algo began watching today: ⚖ Compare does not call a trade from before it a mismatch. Saved at
            # once: a day without trades is not saved otherwise, and a restart then hid the morning as "Not running".
            day['watch_from'] = _hhmm(now)
            if not self._unread:                       # it may hold an open trade: never written over for this
                self._save_state()
        s = self._settings()
        events: List[Dict[str, Any]] = []

        # Closed candles: any that closed since the last look, oldest first, so a
        # restart catches the morning up. Only the newest can be traded; an older
        # entry signal is stale and is recorded, never traded.
        last = day.get('last_bar')
        due = last is None or now.strftime('%Y-%m-%d %H:%M:%S') >= self._next_bar_ready(last)
        if due:
            bars = self._bars(today, now)
            todays = [k for k, ts in enumerate(bars.index) if ts.date() == today]
            if todays:
                newest = todays[-1]
                for k in todays:
                    ts = str(bars.index[k])
                    if last is not None and ts <= last:
                        continue
                    # Tradeable only if this is the candle that JUST closed: an older one,
                    # or a feed that is minutes late, would buy the move late.
                    age = (now.replace(tzinfo=None) - (bars.index[k] + pd.Timedelta(minutes=self._bar_minutes()))).total_seconds()
                    stale = k < newest or age > _STALE_SECS
                    for ev in self._decide(day, bars.iloc[:k + 1], dict(s, **self._window())):
                        ev['stale'] = stale
                        events.append(ev)
                    # Settled candle by candle: the engines take one trade at a time, so a move that is already
                    # over must leave the day before the next candle is read, or it blocks every later setup.
                    # 2026-12-10, spec 161 (started 15:23): its 09:45 round trip stayed 'open' through the
                    # whole catch-up and the 12:24 touch the backtest trades at 12:30 was never seen.
                    events = self._drop_round_trips(events)
        events += self._clock_exits(day, _hhmm(now), self._window()['exit_cutoff'])
        # What the closed candle (or the clock) decided goes out BEFORE the next broker read. 16 Dec 2026, 14:10:
        # decided at 1.6 s, bought at 5.0 s, because the 1-minute read in _price_events lost its connection and
        # slept through its retry while the order waited. Saved at once: that read may raise.
        for ev in events:
            self._act(ev, now, s)
        if events:
            self._save_state()
        priced = self._price_events(day, now, dict(s, **self._window()))
        for ev in priced:
            self._act(ev, now, s)
        events += priced
        if self._retry_entries(now, s):
            events.append({'event': 'retry'})
        synced = self._sync_live_legs(now)
        if any(t['status'] == 'open' for t in day['trades']):
            self.state['spot'] = self._spot() or self.state.get('spot')     # a quote only while something is open
            marked = self._mark_open(day)
        else:
            marked = False
        if events or synced or marked:
            self._save_state()
        else:
            self.state['updated'] = _hhmm(now)

    def _mark_open(self, day: Dict[str, Any]) -> bool:
        """The running P&L of every open leg, so the Today table has a number before the
        exit: ``ltp`` is the premium now and ``mtm`` is (ltp − entry) × qty. True when a
        mark moved."""
        changed = False
        for t in day['trades']:
            opt = t.get('option')
            if t['status'] != 'open' or not opt:
                continue
            px = self._premium(opt['strike'], opt['type'])
            if not px:
                continue
            for leg in (t.get('legs') or {}).values():
                if leg.get('open') and leg.get('entry') is not None:
                    mtm = round((px - leg['entry']) * self._qty(leg), 2)
                    if leg.get('ltp') != px or leg.get('mtm') != mtm:
                        leg.update(ltp=px, mtm=mtm)
                        changed = True
            if self._after_mark(t, px):
                changed = True
        return changed

    def _after_mark(self, t: Dict[str, Any], px: float) -> bool:
        """Called with each open trade's fresh premium; the Simple Trader algos manage the
        option's own stop-loss here. True when it changed the trade."""
        return False

    @staticmethod
    def _drop_round_trips(events: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """A late entry is still taken — unless the very same catch-up also carries
        that trade's exit (SuperTrend already turned back): then the whole move is
        history, so it is recorded as missed and no order goes out."""
        out = list(events)
        for ev in events:
            if ev['event'] == 'entry' and ev.get('stale'):
                t = ev['trade']
                if any(x['event'] == 'exit' and x['trade'] is t for x in events):
                    t.update(status='missed', legs={},
                             error='entered and exited while the algo was not watching — not taken')
                    out = [x for x in out if x['trade'] is not t]
        return out

    def _retry_entries(self, now: datetime, s: Dict[str, Any]) -> bool:
        """An entry that was refused or could not be priced is not given up on: the
        trade stays 'open' without legs and the order is tried again, until it fills,
        the tries run out, or SuperTrend ends the trade (the normal exit)."""
        if _hhmm(now) >= self._window()['exit_cutoff']:
            return False
        did = False
        for t in self.state['day']['trades']:
            if t['status'] != 'open' or not t.get('pending_entry'):
                continue
            if _time.time() - t.get('last_try', 0) < _RETRY_SECS:
                continue
            self._enter(t, now, s)
            did = True
        return did

    def _window(self) -> Dict[str, str]:
        return {'entry_start': '09:15', 'entry_end': '15:14', 'exit_cutoff': '15:14'}

    def _price_events(self, day, now, s) -> List[Dict[str, Any]]:
        """Events read off the index price between candles. None for the candle-close algos; ST Touch
        Break (the Mine group) enters a setup the moment the price crosses its level."""
        return []

    def _signal_text(self, t) -> str:
        """What the entry line of the log says triggered the trade."""
        return f"RSI {t['signal'].get('rsi')}"

    def _next_bar_ready(self, last_ts: str) -> str:
        """Wall-clock time at which the candle after `last_ts` has closed and the feed has it."""
        t = datetime.strptime(last_ts[:19], '%Y-%m-%d %H:%M:%S') + timedelta(minutes=2 * self._bar_minutes(), seconds=_FEED_SECS)
        return t.strftime('%Y-%m-%d %H:%M:%S')

    def _poll_wait(self, now: datetime) -> float:
        """Seconds to the next tick: the ordinary poll, but woken AT each candle's read time (close +
        _FEED_SECS, on the 09:15-anchored grid) and every second after it until that candle has been
        read — for _FAST_WINDOW_SECS at most, so a feed that never delivers is not hammered."""
        n = now.replace(tzinfo=None)
        bar_s = self._bar_minutes() * 60
        open_ = n.replace(hour=_OPEN_MIN // 60, minute=_OPEN_MIN % 60, second=0, microsecond=0)
        since = (n - open_).total_seconds() - _FEED_SECS
        k = int(since // bar_s) if since >= 0 else 0          # candles closed (and readable) so far
        if k >= 1 and since - k * bar_s < _FAST_WINDOW_SECS:
            start = (open_ + timedelta(seconds=(k - 1) * bar_s)).strftime('%Y-%m-%d %H:%M:%S')
            last = ((self.state or {}).get('day') or {}).get('last_bar')
            if not last or last < start:
                return _FAST_POLL_SECS
        to_next = (k + 1) * bar_s - since if since >= 0 else -since
        return max(0.05, min(_POLL_SECS, to_next + 0.05))

    # ── the broker's side of a live leg ─────────────────────────────────

    def _fills(self, record_id) -> Optional[tuple]:
        """(status, avg, qty) of one stored order at its broker, or None."""
        if not record_id:
            return None
        from trading_app.app.routes.api import leg_fills
        from trading_app.app.order_placement.op_signal_engine import _session
        from trading_app.app.utils.mine_order_store import MineOrderStore
        rec = MineOrderStore.get_order(record_id)
        if not rec:
            return None
        try:
            rows = leg_fills(rec, self.username, _session(self.username))
        except Exception as e:
            logger.debug(f'[{self.p.tag}] fills of {record_id} unavailable: {e}')
            return None
        if not rows:
            return None
        status = 'OPEN' if any(r[0] == 'OPEN' for r in rows.values()) else next(iter(rows.values()))[0]
        qty = sum(int(r[2] or 0) for r in rows.values())
        px = [r[1] for r in rows.values() if r[1]]
        return status, (round(sum(px) / len(px), 2) if px else None), qty

    def _sync_live_legs(self, now: datetime) -> bool:
        """Read live legs' real fills back, notice a leg the broker closed on its
        own, and book a trade whose legs are all settled. True when anything changed."""
        if _time.time() - self.state.get('_synced_at', 0) < _SYNC_SECS:
            return False
        self.state['_synced_at'] = _time.time()
        changed = False
        for t in self.state['day']['trades']:
            for key, leg in (t.get('legs') or {}).items():
                if key == 'paper':
                    continue
                if self._retry_exit(t, leg):
                    changed = True
                if leg.get('entry_record') and not leg.get('entry_confirmed'):
                    f = self._fills(leg['entry_record'])
                    if f and f[0] == 'EXECUTED' and f[1]:
                        leg.update(entry=f[1], entry_confirmed=True)
                        changed = True
                if leg.get('open') and leg.get('sl_record'):
                    f = self._fills(leg['sl_record'])
                    if f and f[0] == 'EXECUTED' and f[2] > 0:
                        leg.update(open=False, exit=f[1], exit_confirmed=True, exit_time=_hhmmss(now),
                                   exit_reason='backstop SL-M filled at the broker')
                        self._note(f"#{t['n']} {leg['name']}: the backstop SL-M FILLED at the broker "
                                   f"({f[1]}) — the position is flat")
                        self._alert('stbb_exit', f"{self.p.label} — backstop filled at {leg['name']}",
                                    f'sold at {f[1]}', t)
                        changed = True
                if not leg.get('open') and leg.get('exit_record') and not leg.get('exit_confirmed'):
                    f = self._fills(leg['exit_record'])
                    if f and f[0] == 'EXECUTED' and f[1]:
                        leg.update(exit=f[1], exit_confirmed=True)
                        changed = True
                if leg.get('entry') is not None and leg.get('exit') is not None:
                    pnl = round((leg['exit'] - leg['entry']) * self._qty(leg), 2)
                    if pnl != leg.get('pnl'):
                        leg['pnl'] = pnl
                        changed = True
            if self._book_if_settled(t):
                changed = True
        return changed

    def _retry_exit(self, t, leg) -> bool:
        """A Fyers leg whose trade is over but whose sale was refused, or whose stop was left resting after the
        sale: tried again. The sale is capped at what Fyers says is held, so one that did go through, or a position
        closed by hand, is found flat and never sold twice. Zerodha legs are as before: an alert, then by hand."""
        if leg.get('broker') != 'fyers' or t.get('status') != 'closed':
            return False
        tries = int(leg.get('exit_tries') or 0)
        if not (leg.get('open') and leg.get('exit_error') or leg.get('stop_left')) or tries >= _EXIT_TRIES:
            return False
        leg['exit_tries'] = tries + 1
        if leg.get('stop_left'):
            from trading_app.app.order_placement.op_signal_engine import _cancel_leg, _session
            from trading_app.app.utils.mine_order_store import MineOrderStore
            rec = MineOrderStore.get_order(leg.get('sl_record'))
            if not rec or _cancel_leg(rec, self.username, _session(self.username)):
                leg.pop('stop_left')
                leg.pop('exit_error', None)
                self._note(f"#{t['n']} {leg['name']}: the stop left resting is now cancelled")
        else:
            got = self._exit_live(t, leg, None, quiet=True)
            if got.get('open') is False:
                leg.pop('exit_error', None)
                if got.get('exit') is None:
                    got['exit'] = self._premium(t['option']['strike'], t['option']['type'])
                leg.update(got, exit_time=_hhmmss(_now()))
                t['flat_at'] = _time.time()
                self._note(f"#{t['n']} {leg['name']}: sold on try {tries + 2}")
                self._alert('stbb_exit', f"{self.p.label} — sold at {leg['name']} after a refusal", f'try {tries + 2}', t)
            else:
                leg.update(got)
        if leg['exit_tries'] >= _EXIT_TRIES and (leg.get('open') or leg.get('stop_left')):
            self._alert('stbb_order_failed', f"{self.p.label} — STILL NOT OUT at {leg['name']}",
                        f"{leg.get('exit_error') or 'the stop could not be cancelled'} — square it off by hand", t)
        return True

    def _book_if_settled(self, t) -> bool:
        """Write the trade's history row once: when it is over (or every leg is flat
        at the broker) and every leg's fills are in (or _BOOK_WAIT_SECS have passed)."""
        if t.get('booked') or not t.get('option') or t['status'] == 'open' and not self._all_flat(t):
            return False
        legs = t.get('legs') or {}
        if any(l.get('open') for l in legs.values()):
            return False
        if not any(self._bought(l) for l in legs.values()):
            t['booked'] = True              # nothing was ever bought (refused / no quote): no P&L row
            return False
        flat_at = t.get('flat_at') or _time.time()
        t.setdefault('flat_at', flat_at)
        pending = [l for k, l in legs.items() if k != 'paper' and l.get('qty')
                   and not (l.get('entry_confirmed') and l.get('exit_confirmed'))]
        if pending and _time.time() - flat_at < _BOOK_WAIT_SECS:
            return False
        t['booked'] = True
        gross = sum(float(l.get('pnl') or 0) for l in legs.values())
        charges = sum(eng.brokerage_for(int(l.get('lots') or 1)) for l in legs.values() if self._bought(l))
        _append_history({
            'date': self.state['day']['date'], 'n': t['n'], 'mode': t.get('mode'),
            'side': t['type'], 'signal_bar': t['signal_bar'], 'signal': t.get('signal'),
            'index_entry': t.get('index_entry'), 'entry_time': t.get('entry_time'),
            'index_exit': t.get('index_exit'), 'exit_time': t.get('exit_time'),
            'result': t.get('result') or 'Backstop',
            'strike': t['option']['strike'], 'option_type': t['option']['type'],
            # A refused account bought nothing: no row, no brokerage (2026-12-03 Devanai, margin).
            'legs': {k: self._leg_row(v) for k, v in legs.items() if self._bought(v)},
            'pnl': round(gross, 2), 'charges': round(charges, 2), 'net': round(gross - charges, 2),
            'unconfirmed': bool(pending) or None,
        }, self.p)
        self._note(f"#{t['n']}: booked ₹{gross - charges:,.0f} net (₹{gross:,.0f} − ₹{charges:,.0f} charges)"
                   + (' (fills not all confirmed)' if pending else ''))
        return True

    @staticmethod
    def _bought(leg) -> bool:
        """Did this leg hold anything? A live leg the broker refused keeps the quote as its
        `entry` beside qty 0 (and an entry_record marked REJECTED); a paper leg has no qty."""
        if leg.get('entry') is None:
            return False
        return bool(leg.get('qty')) or not leg.get('entry_record')

    @staticmethod
    def _leg_row(leg) -> Dict[str, Any]:
        """One account's part of a history row: its own fill times, prices and charges —
        two accounts are two orders, filled apart and each paying its own brokerage."""
        row = {x: leg.get(x) for x in ('name', 'lots', 'qty', 'entry', 'exit', 'pnl', 'exit_reason',
                                       'entry_time', 'exit_time')}
        if StBbRsiAlgo._bought(leg):
            row['charges'] = round(eng.brokerage_for(int(leg.get('lots') or 1)), 2)
            row['net'] = round(float(leg.get('pnl') or 0) - row['charges'], 2)
        return row

    @staticmethod
    def _all_flat(t) -> bool:
        legs = t.get('legs') or {}
        return bool(legs) and not any(l.get('open') for l in legs.values())

    # ── acting on the engine ────────────────────────────────────────────

    def _act(self, ev: Dict[str, Any], now: datetime, s: Dict[str, Any]) -> None:
        t, kind = ev['trade'], ev['event']
        label = f"#{t['n']} {t['type']}"
        if kind == 'entry':
            if ev.get('stale'):
                # Found late (the thread was down, or a restart is catching up). The
                # strategy has no target or stop — it rides until SuperTrend turns — so
                # a signal whose trend is still intact is still the trade: taken now.
                t['late'] = True
                self._note(f"{label}: signal at {t['signal_bar'][11:16]} was found late — "
                           f"SuperTrend still with it, entering now")
            self._enter(t, now, s)
        elif kind == 'exit' and t['status'] == 'open':
            self._leave(t, ev, now)

    def _enter(self, t: Dict[str, Any], now: datetime, s: Dict[str, Any]) -> None:
        from trading_app.app.utils.event_blackout import blocked
        why = blocked(now, self.p.tag)
        if why:
            # An RBI-style event window: no new entry, paper or live. Recorded as missed so the
            # engine's next setup is free to trade once the window is over.
            t.update(status='missed', legs={}, pending_entry=False, error=why)
            self._note(f"#{t['n']} {t['type']}: {why} — not entered")
            return
        t['mode'] = self._mode_for(t)                            # the toggle as it stands at the entry
        opt_type = eng.option_type(t)
        spot = self._spot()
        t['index_entry'] = spot or t['signal']['close']
        t['entry_time'] = _hhmm(now)
        t['attempts'] = int(t.get('attempts') or 0) + 1
        t['last_try'] = _time.time()
        last_try = t['attempts'] >= _ENTRY_TRIES
        pick = self._pick_strike(t, opt_type, s)
        if not pick:
            t.update(legs={}, error='no option quote — the leg could not be priced')
            if last_try:
                t.update(status='failed', pending_entry=False)
                self._alert('stbb_order_failed', f'{self.p.label} — no option quote', t['error'], t)
            else:
                t['pending_entry'] = True
            self._note(f"#{t['n']}: {t['type']} signal but NO OPTION QUOTE — "
                       + ('gave up' if last_try else f"retrying (try {t['attempts']}/{_ENTRY_TRIES})"))
            return
        t['option'] = {'symbol': self.p.symbol, 'strike': pick['strike'], 'type': opt_type, 'quoted': pick['premium']}
        t['legs'] = self._enter_live(t, s) if t['mode'] == 'live' else self._enter_paper(t, s)
        filled = [l for l in t['legs'].values() if l.get('open')]
        if not filled:
            if last_try or any(l.get('qty') for l in t['legs'].values()):
                t.update(status='failed', pending_entry=False)
            else:
                t['pending_entry'] = True           # nothing reached a broker: try again next round
                self._note(f"#{t['n']}: entry not placed — retrying (try {t['attempts']}/{_ENTRY_TRIES})")
                return
        else:
            t['pending_entry'] = False
            t.pop('error', None)
        self._note(f"#{t['n']} {t['type']}: {self._signal_text(t)} → BUY {self.p.symbol} {pick['strike']} {opt_type} "
                   f"≈{pick['premium']} — "
                   + (', '.join(f"{l['name']} {l['lots']} lot(s) @ {l.get('entry')}" for l in filled)
                      or 'NOTHING FILLED'))
        self._alert('stbb_fill' if filled else 'stbb_order_failed',
                    f"{self.p.label} {'entry' if filled else 'entry FAILED'} — {self.p.symbol} {pick['strike']} {opt_type}",
                    f"{t['type']} · {t['mode']} · {self.p.symbol} {t['index_entry']:,.0f}", t)

    def _mode_for(self, t: Dict[str, Any]) -> str:
        """'live' | 'paper' for a trade about to be entered."""
        return mode(self.username, self.p)

    def _pick_strike(self, t: Dict[str, Any], opt_type: str, s: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """{'strike', 'premium'}: the strike whose live premium is nearest the setting, or None."""
        from trading_app.service.live_strike import ladder_width, pick_strike
        step = self._chain_step()
        atm = int(round(t['index_entry'] / step) * step)
        # Wide enough to reach the target premium: BANKNIFTY's ≈500 on a month-out contract sits
        # ~20 strikes (100 apart) from the money. Until 2026-12-01 the ladder was ±13 for every
        # index, so live bought BANKNIFTY at 65700 CE ₹702 (ATM + 13) where the ≈500 strike was
        # further out — and a different strike again from the backtest's.
        width = ladder_width(t['index_entry'], step)
        ladder = self._kite_premiums([atm + i * step for i in range(-width, width + 1)], opt_type)
        self._last_ladder = ladder              # the Simple Trader override settles a near-tie off it
        return pick_strike(lambda k: ladder.get(k) if ladder else self._premium(k, opt_type),
                           t['index_entry'], step, opt_type, s['premium'], max_steps=width)

    def _enter_paper(self, t, s) -> Dict[str, Any]:
        lots = paper_lots(self.username, self.p)
        px = self._premium(t['option']['strike'], t['option']['type']) or t['option']['quoted']
        return {'paper': {'name': 'Paper', 'instance': 0, 'lots': lots, 'entry': px, 'open': True,
                          'entry_time': _hhmmss(_now())}}

    def _enter_live(self, t, s) -> Dict[str, Any]:
        from trading_app.app.routes.api import _dispatch_order_to_brokers, resolve_standard_lot
        from trading_app.app.order_placement.op_signal_engine import _place_stop_leg, _session, lot_chunks
        from trading_app.app.routes.order_placement_api import OP_STRATEGY
        from trading_app.app.utils.mine_order_store import MineOrderStore

        legs: Dict[str, Any] = {}
        lot_size = resolve_standard_lot(self.p.symbol)
        if not lot_size:
            t['error'] = f'{self.p.symbol} lot size unavailable — no order sent'
            self._alert('stbb_order_failed', f'{self.p.label} — entry refused', t['error'], t)
            return legs
        opt = t['option']
        session_data = _session(self.username)
        accts = _accts(self.username, self.p)
        if not accts:
            t['error'] = f'no account has BROKER_N_{self.p.bpfx}_ACTIVE=true'
            self._alert('stbb_order_failed', f'{self.p.label} — no account to trade', t['error'], t)
        def buy_at(a) -> Dict[str, Any]:
            if not a['stoppable'] or not a['lots']:
                return {'name': a['name'], 'instance': a['instance'], 'open': False,
                        'error': 'not zerodha/fyers' if not a['stoppable'] else f'BROKER_N_{self.p.bpfx}_LOTS unset'}
            lots = a['lots']            # BROKER_N_STBB_LOTS — the account's own flag, nothing computed
            summary, qty, prices = [], 0, []
            for chunk in lot_chunks(lots):
                try:
                    res = _dispatch_order_to_brokers(
                        symbol=self.p.symbol, strike=opt['strike'], option_type=opt['type'], action='BUY',
                        strategy=self.p.key, username=self.username, session_data=session_data,
                        lots_for=lambda _i, _n=chunk: _n,
                        gate=lambda i, _b, _w=a['instance']: i == _w)
                except Exception as e:
                    logger.error(f"[{self.p.tag}] entry at {a['name']} failed: {e}", exc_info=True)
                    res = {'success': False, 'summary': [], 'error': str(e)}
                for b in res.get('summary') or []:
                    summary.append(b)
                    r = b.get('result') or {}
                    if r.get('success'):
                        qty += int(b.get('quantity') or 0)
                        if float(r.get('price') or 0) > 0:
                            prices.append(float(r['price']))
            entry = round(sum(prices) / len(prices), 2) if prices else self._premium(opt['strike'], opt['type'])
            rec = MineOrderStore.add_order({
                'mode': 'broker', 'symbol': self.p.symbol, 'strike': opt['strike'], 'option_type': opt['type'],
                'action': 'BUY', 'strategy': OP_STRATEGY, 'order_type': 'MARKET', 'type': 'MARKET',
                'instrument': self.p.instrument, 'price': 0.0, 'quantity': qty, 'entry_price': entry,
                'status': 'EXECUTED' if qty else 'REJECTED', 'username': self.username,
                'source': self.p.key, 'signal_id': self._signal_id(t), 'leg': 'ENTRY',
                'executed_at': int(_time.time() * 1000) if qty else None,
                'broker_order_ids': summary,
            })
            leg = {'name': a['name'], 'instance': a['instance'], 'broker': a.get('type'), 'lots': qty // lot_size if lot_size else lots,
                   'qty': qty, 'entry': entry, 'open': qty > 0, 'entry_record': rec['id'],
                   'entry_time': _hhmmss(_now())}          # this account's order, not the trade's minute
            if qty:
                # Optional floor in case THIS APP is down when the market runs: an SL-M
                # at `backstop_pct` % below the fill. Off (0) by default — the strategy
                # has no stop; its exit is the SuperTrend.
                trigger = self._backstop_trigger(t, entry, s)
                sl_id = None
                if trigger and trigger > 0.05:
                    signal = {'id': self._signal_id(t), 'symbol': self.p.symbol, 'strike': opt['strike'],
                              'option_type': opt['type'], 'action': 'BUY', 'lot_size': lot_size}
                    sl_id = _place_stop_leg(signal, a['instance'], qty // lot_size, trigger,
                                            self.username, session_data, source=self.p.key)
                leg.update(backstop=trigger, sl_record=sl_id)
                if trigger and trigger > 0.05 and not sl_id:
                    self._alert('stbb_order_failed', f"{self.p.label} — no backstop SL at {a['name']}",
                                f'the SL-M at {trigger} was refused; the SuperTrend exit still applies', t)
            else:
                leg['error'] = next(((b.get('result') or {}).get('error') for b in summary
                                     if not (b.get('result') or {}).get('success')), 'refused')
            return leg

        def guarded(a) -> Dict[str, Any]:
            """One account's failure must not lose the others' legs, nor be tried again: an order may have gone out."""
            try:
                return buy_at(a)
            except Exception as e:
                logger.error(f"[{self.p.tag}] entry at {a['name']} broke off: {e}", exc_info=True)
                self._alert('stbb_order_failed', f"{self.p.label} — CHECK {a['name']} BY HAND",
                            f'the entry broke off ({e}); an order may have reached the broker', t)
                return {'name': a['name'], 'instance': a['instance'], 'open': False, 'qty': 1, 'lots': 0,
                        'error': f'entry broke off: {e}'}

        # Every account at once (2026-12-16): one after the other, the second bought about a second after the first.
        if len(accts) > 1:
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(max_workers=len(accts), thread_name_prefix='StEntry') as pool:
                got = list(pool.map(guarded, accts))
        else:
            got = [buy_at(a) for a in accts]
        for a, leg in zip(accts, got):
            legs[str(a['instance'])] = leg
        return legs

    def _backstop_trigger(self, t, entry, s) -> Optional[float]:
        """Where the broker-side SL-M rests: `backstop_pct` % below the fill (None = no backstop)."""
        pct = float(s.get('backstop_pct') or 0)
        return round(entry * (1 - pct / 100.0), 1) if pct > 0 and entry else None

    def _leave(self, t: Dict[str, Any], ev: Dict[str, Any], now: datetime) -> None:
        opt = t.get('option')
        legs = t.get('legs') or {}
        # Real holdings are sold first, every account at once; the index and the premium are only for the record,
        # and until 2026-12-16 the sale waited for both reads (and the second account for the first).
        live = [(k, l) for k, l in legs.items() if l.get('open') and k != 'paper']
        pool, sold = None, {}
        if live:
            from concurrent.futures import ThreadPoolExecutor
            pool = ThreadPoolExecutor(max_workers=len(live), thread_name_prefix='StExit')
            sold = {k: pool.submit(lambda l=l: dict(self._exit_live(t, l, None), exit_time=_hhmmss(_now()))) for k, l in live}
        try:
            index_exit = self._spot() or ev.get('index_close')
            exit_px = self._premium(opt['strike'], opt['type']) if opt else None
        except Exception as e:
            if not live:
                raise
            logger.warning(f'[{self.p.tag}] exit prices unavailable: {e}')      # the sale is what matters
            index_exit, exit_px = ev.get('index_close'), None
        t.update(status='closed', result=ev['reason'], exit_time=_hhmm(now), index_exit=index_exit)
        if pool:
            pool.shutdown(wait=True)
        for key, leg in legs.items():
            if not leg.get('open'):
                continue
            if key == 'paper':
                leg.update(exit=exit_px, open=False, exit_time=_hhmmss(now))
            else:
                try:
                    got = sold[key].result()
                except Exception as e:
                    logger.error(f"[{self.p.tag}] exit at {leg['name']} broke off: {e}", exc_info=True)
                    self._alert('stbb_order_failed', f"{self.p.label} — EXIT FAILED at {leg['name']}",
                                f'{e} — square it off by hand', t)
                    got = {'exit_error': str(e), 'exit_time': _hhmmss(_now())}
                if got.get('open') is False and got.get('exit') is None:
                    got['exit'] = exit_px                # the price at the sale, until the fill is read back
                leg.update(got)
            leg['pnl'] = (round((leg['exit'] - leg['entry']) * self._qty(leg), 2)
                          if leg.get('exit') is not None and leg.get('entry') is not None else None)
        pnl = sum(float(l.get('pnl') or 0) for l in legs.values())
        self._note(f"#{t['n']} {t['type']}: {ev['reason']} at {t['exit_time']} — index "
                   f"{t.get('index_exit') or 0:,.0f}" + (f", premium {exit_px}" if exit_px else ''))
        if legs:
            self._alert('stbb_exit', f"{self.p.label} exit — {ev['reason']}",
                        f"{t['type']} · {self.p.symbol} {opt['strike'] if opt else '—'} {opt['type'] if opt else ''} · "
                        f"₹{pnl:,.0f}", t)
        t['pending_entry'] = False
        t['flat_at'] = _time.time()
        if 'paper' in legs:
            self._book_if_settled(t)

    def _qty(self, leg) -> int:
        if leg.get('qty'):
            return int(leg['qty'])
        from trading_app.app.routes.api import resolve_standard_lot
        return int(leg.get('lots') or 1) * int(resolve_standard_lot(self.p.symbol) or 65)

    def _exit_live(self, t, leg, exit_px, quiet: bool = False) -> Dict[str, Any]:
        """Cancel the backstop (if any) and sell what this account still holds, scoped
        to this trade's records at this account. Never raises."""
        from trading_app.app.routes.api import exit_selected_records
        from trading_app.app.order_placement.op_signal_engine import _session
        from trading_app.app.utils.mine_order_store import MineOrderStore
        ids = {leg.get('entry_record'), leg.get('sl_record')} - {None}
        try:
            res = exit_selected_records(
                self.username, _session(self.username),
                lambda: [o for o in MineOrderStore.get_today_orders() if o.get('id') in ids],
                log_tag=f"STBB {self._signal_id(t)} {leg['name']}", max_qty=int(leg.get('qty') or 0))
        except Exception as e:
            logger.error(f"[{self.p.tag}] exit at {leg['name']} failed: {e}", exc_info=True)
            if not quiet:
                self._alert('stbb_order_failed', f"{self.p.label} — EXIT FAILED at {leg['name']}",
                            f'{e} — square it off by hand', t)
            return {'exit_error': str(e)}
        errs = res.get('errors') or []
        exits = [ex for ex in (res.get('exits') or []) if int(ex.get('instance') or 0) == int(leg['instance'])]
        stop_left = bool(errs and exits and leg.get('broker') == 'fyers')      # sold, but a stop would not cancel
        if errs:
            if not quiet:
                self._alert('stbb_order_failed', f"{self.p.label} — " + ('SOLD, BUT A STOP IS STILL RESTING'
                            if stop_left else 'exit refused') + f" at {leg['name']}", str(errs[0]), t)
            if not stop_left:
                return {'exit_error': str(errs[0])}
        if not exits:
            f = self._fills(leg.get('sl_record'))
            if f and f[0] == 'EXECUTED' and f[2] > 0:
                return {'exit': f[1], 'open': False, 'exit_confirmed': True,
                        'exit_reason': 'backstop SL-M filled at the broker'}
            return {'exit': exit_px, 'open': False, 'exit_reason': 'already flat at the broker — fill unknown'}
        from trading_app.app.routes.order_placement_api import OP_STRATEGY
        ex = exits[0]
        rec = MineOrderStore.add_order({
            'mode': 'broker', 'symbol': self.p.symbol, 'strike': t['option']['strike'],
            'option_type': t['option']['type'], 'action': ex.get('side') or 'SELL',
            'strategy': OP_STRATEGY, 'order_type': 'MARKET', 'type': 'MARKET', 'instrument': self.p.instrument,
            'price': None, 'quantity': sum(int(e.get('quantity') or 0) for e in exits),
            'status': 'OPEN', 'username': self.username, 'source': self.p.key,
            'signal_id': self._signal_id(t), 'leg': 'EXIT',
            'broker_order_ids': [{'broker': e.get('broker'), 'instance': leg['instance'], 'order_id': oid,
                                  'success': True, 'quantity': int(e.get('quantity') or 0)}
                                 for e in exits for oid in (e.get('order_ids') or [])],
        })
        out = {'exit': exit_px, 'open': False, 'exit_record': rec['id']}
        return dict(out, stop_left=True, exit_error=str(errs[0])) if stop_left else out

    def _signal_id(self, t) -> str:
        return f"{self.p.key}-{self.state['day']['date']}-{t['n']}"

    def _alert(self, category, title, summary, t=None) -> None:
        if not _flag(self.username, 'STBB_NOTIFY', 'true'):
            return
        try:
            from trading_app.service.notification_service import create_notification
            data = json.loads(json.dumps({k: (t or {}).get(k) for k in ('n', 'type', 'signal', 'mode')},
                                         default=str))
            create_notification(category=category, title=title, summary=(summary or '')[:200], data=data)
        except Exception as e:
            logger.error(f'[{self.p.tag}] notification failed: {e}')
        if not _flag(self.username, 'STBB_TELEGRAM', 'true'):
            return
        token, chat = _uvar(self.username, 'TELEGRAM_BOT_TOKEN'), _uvar(self.username, 'TELEGRAM_CHAT_ID')
        if not (token and chat):
            return

        def _send():
            try:
                from trading_app.service.telegram_service import TelegramService
                TelegramService(token=token, chat_id=chat).send_text(f'{title}\n{summary}')
            except Exception as e:
                logger.error(f'[{self.p.tag}] Telegram alert failed: {e}')
        threading.Thread(target=_send, daemon=True, name='StBbRsiNotify').start()


def ensure_running(username: str, source: str = '', p: Profile = NIFTY) -> bool:
    """Start the thread for the session if it is enabled and not running."""
    if not (settings(username) if p is NIFTY else settings(username, p))['enabled']:
        return False
    now = _now()
    mins = now.hour * 60 + now.minute
    if now.weekday() >= 5 or not (9 * 60 <= mins < _HARD_STOP_MIN):
        return False
    inst = get_instance(username, p)
    if inst and inst.is_running():
        return False
    logger.info(f'[{p.tag} {source}] starting thread for {username}')
    StBbRsiAlgo(username, p).start()
    return True
