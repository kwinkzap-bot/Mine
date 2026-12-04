"""
2nd 30-Sec Candle Live Algo — paper by default, live under SC_MODE=live.

Background thread that detects the signal on live NIFTY 30-second candles and
books the option trade in state/history JSON. Paper (the default, and the only
mode from 2026-09-15 to 2026-12-02) simulates the fill at the option's LTP and
never talks to a broker. SC_MODE=live — the tab's Live/Paper toggle, read at
each ENTRY — buys the strike at every account with BROKER_N_SC_ACTIVE through
sc_live.py, the only module here that reaches a broker. The signal is the 2nd
30-Sec Candle breakout strategy (see Backtest/second_candle_engine.py).

Logic (NIFTY 30-second candles, ONE trade per day):
  • Read the Nth 30-sec candle of the day (default N=2) → its High/Low = the range.
  • First breakout above range High → BUY → paper-buy CE (delta ~0.90).
  • First breakout below range Low  → SELL → paper-buy PE (delta ~0.90).
  • SL = opposite end of the range candle; Target = entry ± rr × risk.
  • Exit on SL / Target / cut-off time / EOD. No re-entry after the first trade.

Params are editable from the UI and stored in sc_state.json['params'].

Env vars read from Mine.env:
  SC_ALGO_ACTIVE=true             (kill-switch: gates new entries, never an exit)
  SC_STRIKE_MODE                  (strike selection, see _strike_mode)
  SC_MODE=paper|live              (read at each entry; a live trade is exited
                                   at its brokers whatever it says later)
  SC_BACKSTOP_X=1.5, and per account BROKER_N_SC_ACTIVE / BROKER_N_SC_LOTS —
  read by sc_live.py, only on a live entry or a live trade's exit.
"""
import json
import logging
import math
import os
import threading
import time
from datetime import datetime, date, timedelta, time as dt_time
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd

logger = logging.getLogger(__name__)

# Dedicated file sink for every [SC] line, as tmf_algo.log does for TMF. Since
# early Nov 2026 the root logger drops INFO, so the range lock, the breakout,
# the strike pick and the exit went nowhere: on 2026-11-11 there was no line to
# say why the 09:16 breakout was missed and 09:19 was taken instead. Guarded so
# a re-import does not stack handlers.
_LOG_FILE = os.path.join(os.path.dirname(__file__), 'sc_algo.log')
if not any(getattr(h, '_sc_sink', False) for h in logger.handlers):
    try:
        from logging.handlers import RotatingFileHandler
        _fh = RotatingFileHandler(_LOG_FILE, maxBytes=5 * 1024 * 1024, backupCount=3)
        _fh.setFormatter(logging.Formatter('%(asctime)s - %(levelname)s - %(message)s'))
        _fh._sc_sink = True
        logger.addHandler(_fh)
        logger.setLevel(logging.INFO)
    except OSError:
        pass

_STATE_FILE       = os.path.join(os.path.dirname(__file__), 'sc_state.json')
_HISTORY_FILE     = os.path.join(os.path.dirname(__file__), 'sc_trades_history.json')
_ALL_HISTORY_FILE = os.path.join(os.path.dirname(__file__), 'sc_trades_all_history.json')


def _atomic_write_json(path: str, obj: Any) -> None:
    """Write JSON via a temp file + os.replace so a concurrent reader never sees
    a half-written file. Non-atomic writes let _load_state() hit a JSON parse
    error and fall back to a fresh default (traded_today=False), which silently
    unblocks the one-trade-per-day guard and causes a phantom re-entry."""
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, 'w') as f:
        json.dump(obj, f, indent=2, default=str)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)

_SINGLE_LOT_QTY = 65     # NIFTY single lot — used for Opt P&L display
_DELTA_TARGET   = 0.90
_MAX_PREMIUM    = 500.0  # cap on option premium — if the ±0.90Δ strike costs more, shift to the strike priced nearest below this
# 'premium' strike mode: pick the strike priced inside ₹300–350, nearest ₹300
_PREM_TARGET    = 300.0
# 'premium250' strike mode (default): strike whose premium is nearest ₹250
_PREM250_TARGET = 250.0
_PREM_BAND_HIGH = 350.0
_STRIKE_STEP    = 50.0
_NIFTY_FYERS    = 'NSE:NIFTY50-INDEX'
_MAX_SPOT_FAILS = 60   # consecutive None returns before CRITICAL log (~1 minute of data gap)
_FALLBACK_IV    = 0.15  # assumed annual IV when ATM IV cannot be computed (NIFTY typical 13–18%)
_BREAKOUT_SCAN_SECS = 15  # cadence of the authoritative completed-candle first-breakout scan
_MAX_QUOTE_AGE_SECS = 30  # a spot quote older than this is stale — never enter or exit on it
_UNVERIFIED_RETRY_SECS = 3  # wait before re-fetching bars when they cannot vouch for a late live trigger
_EXIT_RETRY_SECS  = 5    # a live exit the broker refused is retried this often until flat
_BACKSTOP_SYNC_SECS = 15  # how often a live trade's backstop SL-M is read back from the order book
_EXIT_GIVE_UP_MIN = 15 * 60 + 40  # past 15:40 a still-refused live exit stops retrying (and says so)

# One exit at a time: the monitor thread and the Force Exit route both call
# _exit_trade, and a live leg sold twice is a fresh short.
_exit_lock = threading.RLock()

# Live defaults: 2nd 30-Sec candle range, SL:Target 1:3, cut-off 3:25 PM, Buy-only.
DEFAULT_PARAMS: Dict[str, Any] = {
    'candle_index': 2,
    'rr_ratio':     3.0,
    'exit_hour':    15,
    'exit_minute':  25,
    'enable_long':  True,
    'enable_short': False,
}


def _norm_cdf(x: float) -> float:
    """Standard-normal CDF via math.erf — no scipy dependency."""
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def _bs_delta(flag: str, S: float, K: float, t: float, r: float, sigma: float) -> float:
    """Black-Scholes delta. flag='c' → call; flag='p' → put.
    Returns 0.0 on bad inputs instead of raising."""
    if t <= 0 or sigma <= 0 or S <= 0 or K <= 0:
        return 0.0
    d1 = (math.log(S / K) + (r + 0.5 * sigma ** 2) * t) / (sigma * math.sqrt(t))
    nd1 = _norm_cdf(d1)
    return nd1 if flag == 'c' else nd1 - 1.0


def _time_to_expiry_years(expiry: Any) -> float:
    """Actual time remaining until 15:30 on expiry day, in years.

    GreeksCalculator.calculate_time_to_expiry floors T at 0.001y (~8.8h),
    which overstates T for the whole of expiry day and skews 0DTE deltas;
    floor at 2 minutes instead so delta stays honest up to the EOD cutoff."""
    if isinstance(expiry, datetime):
        expiry = expiry.date()
    exp_dt = datetime.combine(expiry, dt_time(15, 30))
    secs = (exp_dt - datetime.now()).total_seconds()
    return max(secs, 120.0) / (365.0 * 24.0 * 3600.0)


def normalise_params(raw: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Coerce/validate a params dict into the canonical shape, filling defaults."""
    raw = raw or {}
    p = dict(DEFAULT_PARAMS)
    try:
        if 'candle_index' in raw:
            p['candle_index'] = max(1, int(raw['candle_index']))
        if 'rr_ratio' in raw:
            p['rr_ratio'] = max(0.1, float(raw['rr_ratio']))
        if 'exit_hour' in raw:
            p['exit_hour'] = min(23, max(0, int(raw['exit_hour'])))
        if 'exit_minute' in raw:
            p['exit_minute'] = min(59, max(0, int(raw['exit_minute'])))
        if 'enable_long' in raw:
            p['enable_long'] = bool(raw['enable_long'])
        if 'enable_short' in raw:
            p['enable_short'] = bool(raw['enable_short'])
    except (TypeError, ValueError):
        pass
    # At least one direction must stay enabled
    if not p['enable_long'] and not p['enable_short']:
        p['enable_long'] = True
        p['enable_short'] = True
    return p


# Module-level registry so the API can reach the running instance
_instances: Dict[str, 'SecondCandleAlgo'] = {}


def get_instance(username: str) -> Optional['SecondCandleAlgo']:
    return _instances.get(username)


class SecondCandleAlgo:
    """Live 2nd 30-Sec Candle breakout detector — paper option trades only."""

    def __init__(self, username: str):
        self.username = username
        self._stop_event   = threading.Event()
        self._state_lock   = threading.Lock()
        self._thread: Optional[threading.Thread] = None
        # Populated once at monitor-loop start; reused all day
        self._instruments: List[Dict] = []
        self._expiry: Optional[date] = None
        self._lot_size: int = 75
        self._spot_fail_count: int = 0
        # Range candle (2nd 30-sec candle) High/Low, cached once per day so that
        # live entries can react to the spot tick-by-tick instead of waiting for
        # the next watch bar to close.
        self._range_high: Optional[float] = None
        self._range_low:  Optional[float] = None
        self._range_date: Optional[str]   = None
        # Throttle for the authoritative completed-candle breakout scan
        self._last_breakout_scan: Optional[pd.Timestamp] = None
        # Day on which the first breakout was found already resolved (armed too
        # late to take it) — blocks chasing it for the rest of that day.
        self._stale_signal_date: Optional[str] = None
        # Day on which the data provider refused 30-second bars outright (Fyers
        # serves seconds resolution on the Prime plan only) — ICICI is asked
        # directly for the rest of that day instead of burning a refused call.
        self._30s_refused_date: Optional[str] = None
        # Earliest moment _ensure_range may fetch again after an empty answer.
        self._range_retry_at: float = 0.0
        # Earliest moment the breakout scan may fetch again after bars that
        # could not vouch for a live-spot trigger (see _bars_cover).
        self._scan_retry_at: float = 0.0
        self._unverified_logged_at: float = 0.0

    # ── Lifecycle ─────────────────────────────────────────────────────────────

    def start(self) -> None:
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._monitor_loop,
            daemon=True,
            name='second-candle-algo-monitor',
        )
        self._thread.start()
        _instances[self.username] = self
        logger.info("[SC] Monitoring thread started")

    def stop(self) -> None:
        self._stop_event.set()
        _instances.pop(self.username, None)
        logger.info("[SC] Stop requested")

    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    # ── State ─────────────────────────────────────────────────────────────────

    def _default_state(self) -> Dict[str, Any]:
        return {
            'active_trade': None,
            'traded_today': False,
            'trade_date':   date.today().isoformat(),
            'params':       dict(DEFAULT_PARAMS),
        }

    def _load_state(self) -> Dict[str, Any]:
        # Retry once on a read/parse error before giving up: a transient partial
        # read (mid-write) must NOT silently become a fresh default state, which
        # would reset traded_today=False and unblock a second entry for the day.
        for attempt in range(2):
            try:
                with open(_STATE_FILE, 'r') as f:
                    state = json.load(f)
                if not isinstance(state, dict):
                    return self._default_state()
                state.setdefault('active_trade', None)
                state.setdefault('traded_today', False)
                state.setdefault('trade_date', date.today().isoformat())
                state['params'] = normalise_params(state.get('params'))
                return state
            except FileNotFoundError:
                return self._default_state()
            except Exception as e:
                if attempt == 0:
                    time.sleep(0.05)
                    continue
                logger.error(f"[SC] State read failed ({e}) — using default")
                return self._default_state()

    def _save_state(self, state: Dict[str, Any]) -> None:
        with self._state_lock:
            try:
                _atomic_write_json(_STATE_FILE, state)
            except Exception as e:
                logger.error(f"[SC] State save failed: {e}")

    def _has_traded_today(self) -> bool:
        """Durable one-trade-per-day check, independent of the mutable
        traded_today flag in sc_state.json. Reads today's rotated history file
        (a separate file), so it still blocks re-entry even if the state flag
        was lost to a mid-day restart or a partial state write."""
        try:
            with open(_HISTORY_FILE, 'r') as f:
                history = json.load(f)
            if isinstance(history, list):
                today = date.today().isoformat()
                return any(isinstance(r, dict) and r.get('date') == today
                           for r in history)
        except Exception:
            pass
        return False

    def _params(self) -> Dict[str, Any]:
        return normalise_params(self._load_state().get('params'))

    def _append_history(self, trade: Dict[str, Any], exit_spot: float, reason: str,
                        opt_exit_price: Optional[float] = None) -> None:
        """Append a completed trade record to sc_trades_history.json (today only, latest-first)."""
        try:
            today = date.today().isoformat()
            try:
                with open(_HISTORY_FILE, 'r') as f:
                    history: list = json.load(f)
                if not isinstance(history, list):
                    history = []
            except Exception:
                history = []

            # Day rotation — discard yesterday's records when a new day starts
            if history and history[0].get('date') != today:
                history = []

            direction   = trade.get('direction', 'BUY')
            entry_spot  = float(trade.get('entry_spot', 0))
            pnl_pts     = round(exit_spot - entry_spot, 2) if direction == 'BUY' \
                          else round(entry_spot - exit_spot, 2)

            opt_entry_price = trade.get('opt_entry_price')
            opt_pnl_pts: Optional[float] = None
            opt_pnl_inr: Optional[float] = None
            lot_size = trade.get('lot_size', 75)
            live = trade.get('mode') == 'live'
            legs = trade.get('legs') or {}
            held = [l for l in legs.values() if l.get('qty')]
            if live:
                # The books are the broker's: each account's real fills at its
                # own qty. lot_size carries the total qty so the page's
                # pts × lot_size and its charges are on what was really traded.
                opt_entry_price = opt_exit_price = None
                if held and all(l.get('entry') is not None and l.get('exit') is not None for l in held):
                    q = sum(int(l['qty']) for l in held)
                    opt_entry_price = round(sum(l['entry'] * l['qty'] for l in held) / q, 2)
                    opt_exit_price = round(sum(l['exit'] * l['qty'] for l in held) / q, 2)
                    opt_pnl_inr = round(sum((l['exit'] - l['entry']) * l['qty'] for l in held), 2)
                    opt_pnl_pts = round(opt_exit_price - opt_entry_price, 2)
                    lot_size = q
            elif opt_entry_price is not None and opt_exit_price is not None:
                opt_pnl_pts = round(opt_exit_price - opt_entry_price, 2)
                opt_pnl_inr = round(opt_pnl_pts * _SINGLE_LOT_QTY, 2)

            record = {
                'date':             today,
                'direction':        direction,
                'entry_spot':       entry_spot,
                'exit_spot':        exit_spot,
                'pnl_pts':          pnl_pts,
                'reason':           reason,
                'entry_time':       trade.get('entry_time', ''),
                'entry_spot_live':  trade.get('entry_spot_live'),
                'exit_time':        datetime.now().isoformat(),
                'strike':           trade.get('strike'),
                'option_type':      trade.get('option_type', ''),
                'lot_size':         lot_size,
                'sl_level':         trade.get('sl_level'),
                'target_level':     trade.get('target_level'),
                'opt_entry_price':  opt_entry_price,
                'opt_exit_price':   opt_exit_price,
                'opt_pnl_pts':      opt_pnl_pts,
                'opt_pnl_inr':      opt_pnl_inr,
                'broker_entries':   [],
                'paper':            not live,
                'mode':             'live' if live else 'paper',
            }
            if live:
                record['legs'] = {k: {x: v.get(x) for x in
                                      ('name', 'lots', 'qty', 'entry', 'exit', 'exit_reason', 'error',
                                       'entry_confirmed', 'exit_confirmed')}
                                  for k, v in legs.items()}
                record['unconfirmed'] = any(not (l.get('entry_confirmed') and l.get('exit_confirmed'))
                                            for l in held) or None
                record['live_error'] = trade.get('live_error')
                # What paper would have booked, for the record beside the real fills.
                record['quoted_entry'] = trade.get('opt_entry_price')
                record['quoted_exit'] = trade.get('quoted_exit')
            history.insert(0, record)  # latest-first

            _atomic_write_json(_HISTORY_FILE, history)

            # Append to permanent all-time history (no day rotation)
            try:
                try:
                    with open(_ALL_HISTORY_FILE, 'r') as f:
                        all_history: list = json.load(f)
                    if not isinstance(all_history, list):
                        all_history = []
                except Exception:
                    all_history = []
                all_history.insert(0, record)
                _atomic_write_json(_ALL_HISTORY_FILE, all_history)
            except Exception as _ae:
                logger.error(f"[SC] All-history append failed: {_ae}")
        except Exception as e:
            logger.error(f"[SC] History append failed: {e}")

    # ── Env helpers ───────────────────────────────────────────────────────────

    def _uvar(self, key: str, default: str = '') -> str:
        from trading_app.app.utils.user_env import UserEnvManager
        return (UserEnvManager.get_user_var(self.username, key) or default).strip()

    # ── Data ──────────────────────────────────────────────────────────────────

    def _get_provider(self) -> Any:
        from trading_app.service.provider_logic import get_data_provider
        return get_data_provider(user=self.username, context='algo_sc')

    @staticmethod
    def _quote_age_secs(ts: Any) -> Optional[float]:
        """Age of a quote's fetch timestamp in seconds, or None if unreadable."""
        if isinstance(ts, str):
            try:
                ts = datetime.fromisoformat(ts)
            except ValueError:
                return None
        if not isinstance(ts, datetime):
            return None
        if ts.tzinfo is not None:
            ts = ts.astimezone().replace(tzinfo=None)
        return (datetime.now() - ts).total_seconds()

    def _get_nifty_spot(self, provider: Any) -> Optional[float]:
        """Live NIFTY spot, with stale quotes rejected.

        The Fyers adapter falls back to its on-disk quote cache whenever the API
        fails, and a previous session's price passes every level check silently:
        on 2026-08-10 a stale 24644.85 (day's actual high 24620.95) triggered the
        entry and then an instant 'TARGET' exit 1.4s later. quote() carries the
        fetch timestamp, so prefer it over ltp() and drop anything older than
        _MAX_QUOTE_AGE_SECS — a missing spot is handled (retries, _spot_fail_count),
        a wrong one is not.
        """
        try:
            qfn = getattr(provider, 'quote', None)
            if qfn is not None:
                try:
                    quotes = qfn([_NIFTY_FYERS], priority=1)
                except TypeError:        # Kite's quote() takes no priority kwarg
                    quotes = qfn([_NIFTY_FYERS])
                q   = (quotes or {}).get(_NIFTY_FYERS) or {}
                ltp = q.get('last_price') or 0
                if not ltp:
                    return None
                age = self._quote_age_secs(q.get('timestamp'))
                if age is not None and age > _MAX_QUOTE_AGE_SECS:
                    logger.warning(
                        f"[SC] Ignoring stale spot {ltp} — quote is {age:.0f}s old"
                    )
                    return None
                return float(ltp)

            data = provider.ltp([_NIFTY_FYERS])
            ltp = data.get(_NIFTY_FYERS, {}).get('last_price', 0)
            return float(ltp) if ltp else None
        except Exception as e:
            logger.warning(f"[SC] Spot fetch failed: {e}")
            return None

    def _30s_sources(self, provider: Any) -> List[Any]:
        """Who to ask for 30-second bars, in order: the ALGO_SC_DATA_PROVIDER
        broker, then ICICI (Breeze builds them from 1-second bars). Kite has no
        sub-minute candles, so it is never one of them."""
        today = date.today().isoformat()
        sources = [] if self._30s_refused_date == today else [provider]
        try:
            from trading_app.service.provider_logic import get_icici_adapter
            icici = get_icici_adapter(self.username)
        except Exception as e:
            logger.debug(f"[SC] ICICI adapter unavailable: {e}")
            icici = None
        if icici is not None and icici is not provider:
            sources.append(icici)
        return sources or [provider]

    def _fetch_today_30s_candles(self, provider: Any) -> Optional[pd.DataFrame]:
        """Fetch today's 30-second candles — used for both breakout entry and H/L exit checks.

        Fyers dropped to the Standard plan on 2026-10-21 and refuses seconds
        resolution there; with no fallback the range candle never locked and the
        algo sat out every day after. A source that answers empty hands over to
        the next one, and a plan refusal stops asking that source for the day.
        """
        try:
            today = date.today().strftime('%Y-%m-%d')
            candles = None
            for src in self._30s_sources(provider):
                candles = src.historical_data(
                    instrument_token=_NIFTY_FYERS,
                    from_date=today,
                    to_date=today,
                    interval='30second',
                    use_cache=False,
                )
                if candles:
                    break
                why = getattr(src, 'last_history_error', lambda: None)() or ''
                if src is provider and 'prime' in why.lower():
                    if self._30s_refused_date != today:
                        logger.warning(f"[SC] {type(src).__name__} refuses 30-second bars "
                                       f"({why}) — reading them from ICICI today")
                    self._30s_refused_date = today
            if not candles:
                return None
            df = pd.DataFrame(candles).reset_index(drop=True)
            if df.empty:
                return None
            if 'date' in df.columns:
                df['datetime'] = pd.to_datetime(df['date'])
            else:
                df['datetime'] = pd.to_datetime(df.index)
            if df['datetime'].dt.tz is None:
                df['datetime'] = df['datetime'].dt.tz_localize(
                    'Asia/Kolkata', ambiguous='infer', nonexistent='shift_forward'
                )
            else:
                df['datetime'] = df['datetime'].dt.tz_convert('Asia/Kolkata')
            df = df.sort_values('datetime').reset_index(drop=True)
            return df
        except Exception as e:
            logger.warning(f"[SC] 30s candle fetch failed: {e}")
            return None

    # ── Signal detection (2nd 30-Sec Candle breakout) ─────────────────────────

    def _check_breakout(
        self, df: pd.DataFrame, params: Dict[str, Any],
        now_ist: Optional[pd.Timestamp] = None,
    ) -> Optional[Dict[str, Any]]:
        """Find the first breakout of the range candle among today's COMPLETED 30-sec bars.

        Mirrors Backtest/second_candle_engine._run_day level math:
          BUY:  entry = open if open > range_high else range_high; SL = range_low
          SELL: entry = open if open < range_low  else range_low;  SL = range_high
          Target = entry ± rr × risk
        Returns {direction, entry_ref, sl_level, target_level, entry_bar} or None.
        """
        if df is None or df.empty:
            return None

        candle_index = int(params['candle_index'])
        rr           = float(params['rr_ratio'])
        enable_long  = bool(params['enable_long'])
        enable_short = bool(params['enable_short'])
        cutoff       = int(params['exit_hour']) * 60 + int(params['exit_minute'])

        # Only act on completed 30-sec candles (a bar closes 30s after its start)
        if now_ist is None:
            now_ist = pd.Timestamp.now(tz='Asia/Kolkata')
        completed = df[df['datetime'] <= (now_ist - pd.Timedelta(seconds=30))].reset_index(drop=True)
        if len(completed) <= candle_index:   # need the range candle + ≥1 watch bar
            return None

        rc = completed.iloc[candle_index - 1]  # 1-based range candle
        range_high = float(rc['high'])
        range_low  = float(rc['low'])
        if not (range_high > range_low):
            return None

        # Scan the bars AFTER the range candle for the first breakout
        for k in range(candle_index, len(completed)):
            bar = completed.iloc[k]
            tmin = int(bar['datetime'].hour) * 60 + int(bar['datetime'].minute)
            if tmin >= cutoff:          # no new entries at/after the cut-off
                break

            o, h, l = float(bar['open']), float(bar['high']), float(bar['low'])
            long_break  = enable_long  and h >= range_high
            short_break = enable_short and l <= range_low
            if not long_break and not short_break:
                continue

            # Resolve direction when one bar breaches both sides
            go_long = long_break
            if long_break and short_break:
                if o >= range_high:
                    go_long = True
                elif o <= range_low:
                    go_long = False
                else:
                    go_long = (range_high - o) <= (o - range_low)

            if go_long:
                entry = o if o > range_high else range_high
                sl_level = range_low
                risk = entry - sl_level
                tgt_level = entry + rr * risk
                direction = 'BUY'
            else:
                entry = o if o < range_low else range_low
                sl_level = range_high
                risk = sl_level - entry
                tgt_level = entry - rr * risk
                direction = 'SELL'

            return {
                'direction':    direction,
                'entry_ref':    round(entry, 2),
                'sl_level':     round(sl_level, 2),
                'target_level': round(tgt_level, 2),
                'entry_bar':    str(bar['datetime']),
                'entry_bar_ts': bar['datetime'],
                'range_high':   round(range_high, 2),
                'range_low':    round(range_low, 2),
            }

        return None

    def _signal_already_resolved(
        self, df: Optional[pd.DataFrame], sig: Dict[str, Any],
        now_ist: pd.Timestamp,
    ) -> Optional[str]:
        """Has the backtest's trade for this breakout already finished?

        _check_breakout returns the first breakout of the *day*, however old it
        is. When the algo arms late — an app restart mid-session is the usual
        cause — that signal can belong to a trade the backtest has already closed.
        Entering then is not the backtest's trade: it fills at a completely
        different price and, if SL/Target is already behind us, squares off on the
        very next tick (2026-08-10: armed 09:18, took the 09:16:30 breakout,
        exited 1.4s later for a broking-cost-only loss).

        Scans completed bars from the breakout bar onward with the backtest's own
        precedence (SL before Target within a bar). Returns 'SL'/'TARGET' when the
        trade is already over, else None.
        """
        bar_ts = sig.get('entry_bar_ts')
        if df is None or df.empty or bar_ts is None:
            return None

        completed = df[(df['datetime'] >= bar_ts) &
                       (df['datetime'] <= (now_ist - pd.Timedelta(seconds=30)))]
        is_long = sig['direction'] == 'BUY'
        sl, tgt = float(sig['sl_level']), float(sig['target_level'])

        for _, c in completed.iterrows():
            if is_long:
                if float(c['low'])  <= sl:
                    return 'SL'
                if float(c['high']) >= tgt:
                    return 'TARGET'
            else:
                if float(c['high']) >= sl:
                    return 'SL'
                if float(c['low'])  <= tgt:
                    return 'TARGET'
        return None

    @staticmethod
    def _bars_cover(df: Optional[pd.DataFrame], params: Dict[str, Any],
                    now_ist: pd.Timestamp) -> bool:
        """Can the bars say whether an EARLIER watch bar already broke out?

        A live-spot trigger is only the day's first breakout if no completed
        watch bar broke out before it. Inside the first watch bar none has
        completed, so that is always true. After it, it is true only if every
        watch bar up to the one before the last closed is in `df` (the bar
        that has just closed may still be on its way from the provider; the
        live poll was watching it).

        2026-11-11: the 09:16:00 bar opened above the range (entry 25337.15)
        and hit the stop at 09:16:22; the backtest books that loss. Live saw
        neither, and at 09:19:19 the live spot crossed the range high while the
        bars were unavailable — _check_breakout found nothing, the stale-signal
        check had no bars to read, and it bought a trade that was already over.
        """
        step = pd.Timedelta(seconds=30)
        first_watch = (now_ist.normalize() + pd.Timedelta(hours=9, minutes=15)
                       + step * int(params['candle_index']))
        need_last = now_ist.floor('30s') - 2 * step
        if need_last < first_watch:
            return True
        if df is None or df.empty:
            return False
        have = {pd.Timestamp(ts).value for ts in df['datetime']}
        t = first_watch
        while t <= need_last:
            if t.value not in have:
                return False
            t += step
        return True

    @staticmethod
    def _apply_gap_open(sig: Dict[str, Any], df: Optional[pd.DataFrame],
                        params: Dict[str, Any], now_ist: pd.Timestamp) -> Dict[str, Any]:
        """The backtest fills a bar that OPENS beyond the range at its open,
        not at the range level ("gap-up fills at open"). A live-spot trigger
        is in the bar now forming; if the bars carry that bar and its open is
        past the level, enter at the open and re-place the target the same way.
        2026-11-11: open 25337.15 over a 25336.85 high — the backtest's entry."""
        if df is None or df.empty:
            return sig
        row = df[df['datetime'] == now_ist.floor('30s')]
        if row.empty:
            return sig
        o = float(row.iloc[0]['open'])
        rr = float(params['rr_ratio'])
        if sig['direction'] == 'BUY' and o > sig['range_high']:
            entry = o
            tgt = entry + rr * (entry - sig['sl_level'])
        elif sig['direction'] == 'SELL' and o < sig['range_low']:
            entry = o
            tgt = entry - rr * (sig['sl_level'] - entry)
        else:
            return sig
        return dict(sig, entry_ref=round(entry, 2), target_level=round(tgt, 2))

    # ── Live breakout (tick-by-tick against the range candle) ──────────────────

    def _ensure_range(
        self, provider: Any, params: Dict[str, Any], now_ist: pd.Timestamp,
    ) -> bool:
        """Lock in the range candle's High/Low once it has closed.

        Unlike _check_breakout (which waits for a *watch* bar to close), this only
        needs the range candle itself to be complete. The range candle is the
        candle_index-th 30-sec candle of the session, which closes at
        09:15:00 + candle_index × 30s (09:16:00 for the default 2nd candle).
        Cached for the rest of the day so entries can run off the live spot.
        """
        today = now_ist.date().isoformat()
        if self._range_date != today:        # new day → reset
            self._range_high = None
            self._range_low  = None
            self._range_date = today

        if self._range_high is not None:      # already locked in
            return True

        candle_index = int(params['candle_index'])

        # Don't even fetch until the range candle could have closed
        session_start = now_ist.normalize() + pd.Timedelta(hours=9, minutes=15)
        range_ready   = session_start + pd.Timedelta(seconds=30 * candle_index)
        if now_ist < range_ready:
            return False

        # The loop calls this every second until the range locks. A failed fetch
        # waits 5 s before the next one — every one may be a Breeze request.
        if time.monotonic() < self._range_retry_at:
            return False
        df = self._fetch_today_30s_candles(provider)
        if df is None or df.empty:
            self._range_retry_at = time.monotonic() + 5
            return False

        completed = df[df['datetime'] <= (now_ist - pd.Timedelta(seconds=30))].reset_index(drop=True)
        if len(completed) < candle_index:     # range candle not closed yet
            self._range_retry_at = time.monotonic() + 2
            return False

        rc = completed.iloc[candle_index - 1]  # 1-based range candle
        rh, rl = float(rc['high']), float(rc['low'])
        if rh <= rl:
            return False

        self._range_high = rh
        self._range_low  = rl
        logger.info(f"[SC] Range candle locked: high={rh} low={rl} bar={rc['datetime']}")
        return True

    def _eval_live_breakout(
        self, spot: float, params: Dict[str, Any],
    ) -> Optional[Dict[str, Any]]:
        """Detect a breakout of the cached range using the live spot price.

        Level math mirrors Backtest/second_candle_engine._run_day:
          BUY  (spot crosses above range High): entry = range_high, SL = range_low
          SELL (spot crosses below range Low):  entry = range_low,  SL = range_high
          Target = entry ± rr × risk
        """
        if self._range_high is None or self._range_low is None:
            return None

        rr           = float(params['rr_ratio'])
        enable_long  = bool(params['enable_long'])
        enable_short = bool(params['enable_short'])
        rh, rl       = self._range_high, self._range_low

        long_break  = enable_long  and spot >= rh
        short_break = enable_short and spot <= rl
        if not long_break and not short_break:
            return None

        go_long = long_break
        if long_break and short_break:        # spot beyond both (rare) → nearer side
            go_long = (rh - spot) <= (spot - rl)

        if go_long:
            entry = rh
            sl_level = rl
            risk = entry - sl_level
            tgt_level = entry + rr * risk
            direction = 'BUY'
        else:
            entry = rl
            sl_level = rh
            risk = sl_level - entry
            tgt_level = entry - rr * risk
            direction = 'SELL'

        return {
            'direction':    direction,
            'entry_ref':    round(entry, 2),
            'sl_level':     round(sl_level, 2),
            'target_level': round(tgt_level, 2),
            'range_high':   round(rh, 2),
            'range_low':    round(rl, 2),
        }

    # ── Instruments ───────────────────────────────────────────────────────────

    def _get_instruments_and_expiry(
        self, provider: Any
    ) -> Tuple[List[Dict], date, int]:
        """Fetch NFO instruments, resolve nearest usable weekly expiry and lot size."""
        today = date.today()
        instruments: List[Dict] = provider.instruments('NFO')
        expiry_dates = sorted({
            inst['expiry'] for inst in instruments
            if (inst.get('name') or '').upper() == 'NIFTY'
            and inst.get('instrument_type') in ('CE', 'PE')
            and inst.get('expiry') is not None
            and inst['expiry'] >= today
        })
        if not expiry_dates:
            raise ValueError("[SC] No NIFTY expiry dates found in instruments")
        # Keep the nearest expiry even on expiry day: the Fyers option chain
        # used for delta selection and order symbols always trades the nearest
        # expiry, so T must be computed against that same expiry. (Bumping to
        # next week here made T≈7d while trading 0DTE options — on expiry-day
        # afternoons that mispriced delta and selected ~700-pt ITM strikes.)
        expiry = expiry_dates[0]
        lot_size = 75
        for inst in instruments:
            if (inst.get('name') or '').upper() == 'NIFTY' and inst.get('expiry') == expiry:
                lot_size = int(inst.get('lot_size') or 75)
                break
        return instruments, expiry, lot_size

    def _fetch_fyers_chain_deltas(
        self, provider: Any, spot: float, t: float
    ) -> Dict:
        """Fetch Fyers option chain and compute delta for every strike using Fyers' own IV."""
        fn = getattr(provider, 'get_option_chain_raw', None)
        if fn is None:
            logger.warning("[SC] Provider has no get_option_chain_raw — cannot use Fyers chain")
            return {}

        try:
            raw_chain = fn(symbol=_NIFTY_FYERS, strikecount=50) or {}
        except Exception as e:
            logger.error(f"[SC] Fyers option chain fetch failed: {e}")
            return {}

        if not raw_chain:
            logger.warning("[SC] Fyers chain returned 0 rows")
            return {}

        # ── ATM IV from chain ─────────────────────────────────────────────
        atm = round(spot / _STRIKE_STEP) * _STRIKE_STEP
        atm_sigma: float = _FALLBACK_IV
        atm_found = False

        for ot_try in ('CE', 'PE'):
            entry = raw_chain.get((int(atm), ot_try))
            if not entry:
                continue
            iv = entry.get('iv')
            if iv and 0 < iv <= 5.0:
                atm_sigma = iv
                atm_found = True
                logger.info(f"[SC] ATM IV from Fyers chain: {atm_sigma:.4f} ({int(atm)}{ot_try})")
                break

        if not atm_found:
            atm_entry = raw_chain.get((int(atm), 'CE')) or raw_chain.get((int(atm), 'PE'))
            if atm_entry:
                atm_ltp = atm_entry.get('ltp') or 0
                atm_ot  = 'CE' if (int(atm), 'CE') in raw_chain else 'PE'
                atm_flag = 'c' if atm_ot == 'CE' else 'p'
                if atm_ltp and atm_ltp > 0.5:
                    try:
                        from py_vollib.black_scholes.implied_volatility import implied_volatility as _iv_fn
                        _iv = _iv_fn(atm_ltp, spot, float(atm), t, 0.07, atm_flag)
                        if _iv and 0 < _iv <= 5.0:
                            atm_sigma = _iv
                            logger.info(f"[SC] ATM IV from LTP: {atm_sigma:.4f} (ltp={atm_ltp})")
                    except Exception:
                        pass
                    if atm_sigma == _FALLBACK_IV and t > 0:
                        # py_vollib rejects prices at/below the carry floor (common
                        # on 0DTE); Brenner–Subrahmanyam ATM approximation still
                        # yields a usable vol from the same LTP.
                        _approx = atm_ltp / (0.4 * spot * math.sqrt(t))
                        if 0 < _approx <= 5.0:
                            atm_sigma = _approx
                            logger.info(f"[SC] ATM IV approx from LTP: {atm_sigma:.4f} (ltp={atm_ltp})")

        if atm_sigma == _FALLBACK_IV:
            logger.warning(f"[SC] Using fallback IV {atm_sigma:.2f}")

        # ── Compute delta for all chain strikes ───────────────────────────
        result: Dict = {}
        for (strike, ot), entry in raw_chain.items():
            flag  = 'c' if ot == 'CE' else 'p'
            delta = _bs_delta(flag, spot, float(strike), t, 0.07, atm_sigma)
            result[(strike, ot)] = {
                'delta':  delta,
                'ltp':    entry.get('ltp'),
                'symbol': entry.get('symbol', ''),
            }

        logger.info(
            f"[SC] Chain deltas computed: {len(result)} strikes, "
            f"atm={int(atm)} atm_sigma={atm_sigma:.4f}"
        )
        return result

    def _select_delta_strike(
        self,
        opt_type: str,
        spot: float,
        provider: Any,
        chain_deltas: Optional[Dict] = None,
    ) -> Tuple[float, Optional[Dict]]:
        """Return the strike from the Fyers option chain whose delta is closest to ±0.90,
        subject to the premium cap: if that strike's LTP exceeds _MAX_PREMIUM, the
        same-type strike priced nearest below the cap is chosen instead."""
        atm           = round(spot / _STRIKE_STEP) * _STRIKE_STEP
        signed_target = _DELTA_TARGET if opt_type.upper() == 'CE' else -_DELTA_TARGET

        if self._expiry is None:
            logger.error("[SC] Expiry not set — cannot select strike")
            return atm, None

        t = _time_to_expiry_years(self._expiry)

        if chain_deltas is None:
            chain_deltas = self._fetch_fyers_chain_deltas(provider, spot, t)

        if not chain_deltas:
            logger.error("[SC] Fyers option chain empty — cannot select delta strike")
            return atm, None

        best_strike    = atm
        best_delta_val = 0.0
        best_diff      = float('inf')
        best_symbol    = ''
        best_ltp: Optional[float] = None

        for (strike, ot), entry in chain_deltas.items():
            if ot != opt_type.upper():
                continue
            d    = entry['delta']
            diff = abs(d - signed_target)
            if diff < best_diff:
                best_diff      = diff
                best_strike    = float(strike)
                best_delta_val = d
                best_symbol    = entry.get('symbol', '')
                best_ltp       = entry.get('ltp')

        if not best_symbol:
            logger.error(f"[SC] No {opt_type} strikes found in chain for target={signed_target:+.2f}")
            return best_strike, None

        # ── Premium cap: if the delta strike costs more than _MAX_PREMIUM, shift to the
        # same-type strike whose LTP is nearest to the cap from below (keeps the highest
        # delta still affordable) ──────────────────────────────────────────────────────
        if best_ltp is not None and best_ltp > _MAX_PREMIUM:
            cap_gap = float('inf')
            capped: Optional[Tuple[float, float, str, float]] = None  # strike, delta, symbol, ltp
            for (strike, ot), entry in chain_deltas.items():
                if ot != opt_type.upper():
                    continue
                ltp = entry.get('ltp')
                if ltp is None or ltp <= 0 or ltp > _MAX_PREMIUM:
                    continue
                gap = _MAX_PREMIUM - ltp
                if gap < cap_gap:
                    cap_gap = gap
                    capped  = (float(strike), entry['delta'], entry.get('symbol', ''), ltp)
            if capped and capped[2]:
                logger.info(
                    f"[SC] Premium cap: {opt_type} {int(best_strike)} ltp={best_ltp} > {_MAX_PREMIUM:.0f} "
                    f"→ shifting to {int(capped[0])} ltp={capped[3]} delta={capped[1]:+.4f}"
                )
                best_strike, best_delta_val, best_symbol, best_ltp = capped
            else:
                logger.warning(
                    f"[SC] Premium cap: no {opt_type} strike with LTP ≤ {_MAX_PREMIUM:.0f} in chain — "
                    f"keeping delta strike {int(best_strike)} ltp={best_ltp}"
                )

        inst: Dict = {
            'instrument_token': best_symbol,
            'tradingsymbol':    '',
            'name':             'NIFTY',
            'expiry':           self._expiry,
            'strike':           int(best_strike),
            'instrument_type':  opt_type.upper(),
        }

        logger.info(
            f"[SC] Delta strike: {opt_type} {int(best_strike)} "
            f"delta={best_delta_val:+.4f} ltp={best_ltp} sym={best_symbol} "
            f"(target={signed_target:+.2f} diff={best_diff:.4f})"
        )
        return best_strike, inst

    def _select_premium_strike(
        self,
        opt_type: str,
        spot: float,
        provider: Any,
        chain_deltas: Optional[Dict] = None,
        target: float = _PREM_TARGET,
        band_high: Optional[float] = _PREM_BAND_HIGH,
        level: Optional[float] = None,
    ) -> Tuple[float, Optional[Dict]]:
        """Return the strike priced nearest `target`. When `band_high` is set,
        prefer strikes inside the [target, band_high] band (nearest target);
        fall back to the overall nearest-target strike otherwise. band_high=None
        means pure nearest-target (the 'premium250' mode).

        `level`: the breakout level the trade is booked at. Each strike's LTP is
        then moved by its delta × (level − spot) — the premium it had with NIFTY
        at the level, which is what the backtest picks on (the option read where
        the index crossed). 2026-12-01: the candle breakout through 25,972.6 was
        seen at 09:16:32 with NIFTY back at 25,955.95; at that spot 25700 CE
        (273.5) was nearest ₹250 and live bought it, while at the level 25750 CE
        was (250.65) and the backtest bought that.
        """
        atm = round(spot / _STRIKE_STEP) * _STRIKE_STEP

        if self._expiry is None:
            logger.error("[SC] Expiry not set — cannot select strike")
            return atm, None

        t = _time_to_expiry_years(self._expiry)
        if chain_deltas is None:
            chain_deltas = self._fetch_fyers_chain_deltas(provider, spot, t)
        if not chain_deltas:
            logger.error("[SC] Fyers option chain empty — cannot select premium strike")
            return atm, None

        in_band = None   # (|ltp-target|, strike, delta, symbol, ltp)
        overall = None
        for (strike, ot), entry in chain_deltas.items():
            if ot != opt_type.upper():
                continue
            ltp = entry.get('ltp')
            if ltp is None or ltp <= 0 or not entry.get('symbol'):
                continue
            at = ltp
            if level is not None and entry.get('delta') is not None:
                at = ltp + float(entry['delta']) * (float(level) - float(spot))
            cand = (abs(at - target), float(strike),
                    entry.get('delta'), entry.get('symbol', ''), ltp)
            if overall is None or cand[0] < overall[0]:
                overall = cand
            if band_high is not None and target <= at <= band_high and \
                    (in_band is None or cand[0] < in_band[0]):
                in_band = cand

        best = in_band or overall
        if best is None:
            logger.error(f"[SC] No {opt_type} strike with a valid premium in chain")
            return atm, None

        _, best_strike, best_delta, best_symbol, best_ltp = best
        inst: Dict = {
            'instrument_token': best_symbol,
            'tradingsymbol':    '',
            'name':             'NIFTY',
            'expiry':           self._expiry,
            'strike':           int(best_strike),
            'instrument_type':  opt_type.upper(),
        }
        band_txt = (f"band ₹{target:.0f}–{band_high:.0f}"
                    f"{'' if in_band else f' — no strike in band, nearest ₹{target:.0f} used'}"
                    if band_high is not None else f"nearest ₹{target:.0f}")
        logger.info(
            f"[SC] Premium strike: {opt_type} {int(best_strike)} ltp={best_ltp} "
            f"delta={best_delta:+.4f} ({band_txt})"
        )
        return best_strike, inst

    def _strike_mode(self) -> str:
        """Per-user strike selection mode from SC_STRIKE_MODE:
        'premium250' (default) → strike whose premium is nearest ₹250;
        'premium' → strike priced inside ₹300–350, nearest ₹300;
        'delta' → classic ±0.90-delta strike with the ₹500 premium cap."""
        mode = self._uvar('SC_STRIKE_MODE', 'premium250').lower()
        return mode if mode in ('delta', 'premium', 'premium250') else 'premium250'

    def _select_strike(
        self,
        opt_type: str,
        spot: float,
        provider: Any,
        chain_deltas: Optional[Dict] = None,
        level: Optional[float] = None,
    ) -> Tuple[float, Optional[Dict]]:
        """Dispatch strike selection according to the user's strike-mode setting.
        `level` (premium modes): price each strike as at the breakout level."""
        mode = self._strike_mode()
        if mode == 'delta':
            return self._select_delta_strike(opt_type, spot, provider, chain_deltas)
        if mode == 'premium':
            return self._select_premium_strike(opt_type, spot, provider, chain_deltas, level=level)
        return self._select_premium_strike(opt_type, spot, provider, chain_deltas,
                                           target=_PREM250_TARGET, band_high=None, level=level)

    # ── Delta-strike query (used by the UI "Δ Strikes" button) ───────────────

    def get_delta_strikes(self, provider: Any) -> Dict[str, Any]:
        """Return the CE and PE strikes closest to ±0.90 delta using Fyers option chain."""
        spot: Optional[float] = None
        try:
            data = provider.ltp([_NIFTY_FYERS])
            raw  = data.get(_NIFTY_FYERS, {}).get('last_price', 0)
            spot = float(raw) if raw else None
        except Exception as _e:
            logger.warning(f"[SC] get_delta_strikes spot fetch: {_e}")

        if not spot:
            return {'success': False, 'error': 'Cannot fetch NIFTY spot price'}

        if self._expiry is None:
            try:
                self._instruments, self._expiry, self._lot_size = \
                    self._get_instruments_and_expiry(provider)
            except Exception as _e:
                return {'success': False, 'error': f'Cannot determine expiry: {_e}'}

        t = _time_to_expiry_years(self._expiry)

        chain_deltas = self._fetch_fyers_chain_deltas(provider, spot, t)
        if not chain_deltas:
            return {'success': False, 'error': 'Fyers option chain unavailable'}

        result: Dict[str, Any] = {
            'success': True,
            'spot':    round(spot, 2),
            'expiry':  str(self._expiry),
            'mode':    self._strike_mode(),
        }

        for opt_type in ('CE', 'PE'):
            strike, inst = self._select_strike(opt_type, spot, provider, chain_deltas)
            key = (int(strike), opt_type)
            entry     = chain_deltas.get(key) or {}
            result[opt_type] = {
                'strike': int(strike),
                'delta':  round(entry['delta'], 3) if entry.get('delta') is not None else None,
                'ltp':    entry.get('ltp'),
            }

        return result

    # ── Trade lifecycle ───────────────────────────────────────────────────────

    def _enter_trade(
        self, direction: str, entry_ref: float, sl_level: float,
        target_level: float, provider: Any, spot: Optional[float] = None,
    ) -> None:
        """Select the strike and book a PAPER entry in state — no broker order.
        SL/Target are computed by the caller from the 2nd-candle range."""
        opt_type = 'CE' if direction == 'BUY' else 'PE'
        # Strike/IV selection keys off where NIFTY actually is now, not off the
        # breakout level — those differ whenever the entry lands late in the bar.
        ref_spot = float(spot) if spot else entry_ref
        t = _time_to_expiry_years(self._expiry) if self._expiry else 0.01
        chain_deltas = self._fetch_fyers_chain_deltas(provider, ref_spot, t)
        strike_mode  = self._strike_mode()
        # …but the strike is the one nearest the premium AT the breakout level, as the backtest
        # picks it (_select_premium_strike's `level`).
        strike, inst = self._select_strike(opt_type, ref_spot, provider, chain_deltas,
                                           level=entry_ref if ref_spot != entry_ref else None)

        if inst is None:
            logger.error(
                f"[SC] No strike found for {opt_type} near spot={ref_spot}"
                f" (mode={strike_mode})"
            )
            return

        fyers_sym = inst.get('instrument_token', '')
        kite_ts   = inst.get('tradingsymbol', '')

        # Option LTP at the signal stands in for the paper fill price
        opt_entry_price: Optional[float] = None
        try:
            ltp_data = provider.ltp([fyers_sym])
            raw = ltp_data.get(fyers_sym, {}).get('last_price', 0)
            opt_entry_price = round(float(raw), 2) if raw else None
        except Exception as _e:
            logger.warning(f"[SC] Could not fetch option entry LTP: {_e}")

        trade_mode = self._mode()               # the toggle as it stands at this entry
        state = self._load_state()
        state['active_trade'] = {
            'mode':            trade_mode,
            'direction':       direction,
            'entry_spot':      entry_ref,
            # Where NIFTY actually was at the fill. entry_spot stays on the
            # breakout level so points match the backtest; this makes the
            # entry slippage visible instead of silently absorbing it.
            'entry_spot_live': round(ref_spot, 2),
            'entry_time':      datetime.now().isoformat(),
            'sl_level':        sl_level,
            'target_level':    target_level,
            'strike':          int(strike),
            'option_type':     opt_type,
            'lot_size':        self._lot_size,
            'expiry':          str(self._expiry),
            # Paper trade: nothing rests at any broker. broker_entries stays
            # for readers that iterate it (status route, Active tab) — always
            # empty here; the symbol and size live on the trade itself.
            'broker_entries':  [],
            'fyers_sym':       fyers_sym,
            'tradingsymbol':   kite_ts,
            'total_quantity':  int(self._lot_size),
            'opt_entry_price': opt_entry_price,
            'strike_mode':     strike_mode,
            'paper':           trade_mode == 'paper',
        }
        state['traded_today'] = True            # one trade per day
        state['trade_date']   = date.today().isoformat()
        # Saved BEFORE any order goes out: a crash mid-dispatch must leave the
        # day marked traded, never free to send the entry a second time.
        self._save_state(state)
        if trade_mode == 'live':
            self._enter_live(state)
        logger.info(
            f"[SC] ENTERED {direction}: entry={entry_ref} {int(strike)}{opt_type}"
            f" opt_ltp={opt_entry_price} mode={strike_mode}"
            f" sl={sl_level} tgt={target_level} expiry={self._expiry} ({trade_mode})"
        )

    def _mode(self) -> str:
        """SC_MODE, read at each entry: 'live' sends orders, anything else is paper."""
        return 'live' if self._uvar('SC_MODE', 'paper').lower() == 'live' else 'paper'

    def _enter_live(self, state: Dict[str, Any]) -> None:
        """Buy the trade's option at every SC account (sc_live.enter) and keep
        the legs on the trade. The index trade is followed either way; with no
        leg filled it books nothing in ₹."""
        from trading_app.algo.second_candle import sc_live
        trade = state['active_trade']
        try:
            legs = sc_live.enter(self.username, trade)
        except Exception as e:
            logger.error(f"[SC] live entry failed: {e}", exc_info=True)
            trade['live_error'] = str(e)
            legs = {}
        trade['legs'] = legs
        held = [l for l in legs.values() if l.get('qty')]
        if held:
            q = sum(int(l['qty']) for l in held)
            trade['total_quantity'] = q
            trade['live_entry'] = round(sum((l.get('entry') or 0) * l['qty'] for l in held) / q, 2)
        self._save_state(state)
        what = (', '.join(f"{l['name']} {l['qty']} @ {l.get('entry')}" for l in held)
                or 'NOTHING FILLED')
        errs = '; '.join(f"{l['name']}: {l['error']}" for l in legs.values() if l.get('error'))
        logger.warning(f"[SC] LIVE entry NIFTY {trade['strike']} {trade['option_type']}: {what}"
                       + (f" — refused: {errs}" if errs else '')
                       + (f" — {trade['live_error']}" if trade.get('live_error') else ''))
        sc_live.alert(
            self.username, 'sc_fill' if held else 'sc_order_failed',
            f"2nd Candle {'entry' if held else 'entry FAILED'} — NIFTY {trade['strike']} {trade['option_type']}",
            f"{trade['direction']} · index {trade['entry_spot']} · SL {trade['sl_level']} · "
            f"target {trade['target_level']} · {what}"
            + (f" · {trade['live_error']}" if trade.get('live_error') else '')
            + (f" · {errs}" if errs else ''), trade)

    def _exit_reference_spot(self, provider: Any, trade: Dict[str, Any]) -> float:
        """Spot to book a forced (cut-off / EOD) exit at.

        Retries the live quote, then falls back to the last completed 30-sec
        close. Booking 0.0 when no quote comes back writes a fantasy −24,000
        point loss into the history and the P&L chart.
        """
        for attempt in range(5):
            spot = self._get_nifty_spot(provider)
            if spot:
                return spot
            if attempt < 4:
                time.sleep(0.5)
        try:
            df = self._fetch_today_30s_candles(provider)
            if df is not None and not df.empty:
                close = float(df.iloc[-1]['close'])
                logger.warning(
                    f"[SC] No live spot for forced exit — booking at last 30s close {close}"
                )
                return close
        except Exception as e:
            logger.warning(f"[SC] Forced-exit close fallback failed: {e}")
        entry = float(trade.get('entry_spot') or 0.0)
        logger.error(
            f"[SC] No spot and no candles for forced exit — booking at entry {entry} (0 pts)"
        )
        return entry

    def _log_tick_exit(self, reason: str, spot: float, level: float) -> None:
        """Record the tick that crossed the level, since the trade books at the level."""
        logger.info(f"[SC] Live-spot {reason}: spot={spot} → booking at level {level}")

    def _exit_trade(self, reason: str, spot: float) -> bool:
        """Close the active trade: sell every live leg at its broker (if it has
        any), then book it and clear it. True when the trade is closed.

        A live leg the broker refused to sell keeps the trade open with
        ``exit_pending`` set — the monitor loop retries it every
        _EXIT_RETRY_SECS, whatever the spot does meanwhile, and books only
        once every leg is flat (an exit, once decided, is finished)."""
        with _exit_lock:
            return self._exit_trade_locked(reason, spot)

    def _exit_trade_locked(self, reason: str, spot: float) -> bool:
        state = self._load_state()
        trade = state.get('active_trade')
        if not trade:
            return True
        pending = trade.get('exit_pending')
        if pending:
            # The decision already made stands: its reason and level, not this call's.
            reason, spot = pending['reason'], pending['spot']

        # Option LTP at the exit signal stands in for the paper fill price
        opt_exit_price: Optional[float] = None
        try:
            provider = getattr(self, '_provider', None)
            if provider:
                # Older state files (pre-paper) carried the symbol only on
                # their broker_entries.
                fyers_sym = trade.get('fyers_sym') or next(
                    (e.get('fyers_sym') for e in (trade.get('broker_entries') or [])
                     if e.get('fyers_sym')), ''
                )
                if fyers_sym:
                    ltp_data = provider.ltp([fyers_sym])
                    raw = ltp_data.get(fyers_sym, {}).get('last_price', 0)
                    opt_exit_price = round(float(raw), 2) if raw else None
        except Exception as _e:
            logger.warning(f"[SC] Could not fetch option exit LTP: {_e}")

        legs = trade.get('legs') or {}
        if any(l.get('open') for l in legs.values()):
            # The leg decides, not the flag: a position at a broker is sold
            # there even if the tab has gone back to Paper since the entry.
            from trading_app.algo.second_candle import sc_live
            first_try = not pending
            for leg in legs.values():
                if leg.get('open'):
                    leg.update(sc_live.exit_leg(self.username, trade, leg, opt_exit_price))
                    if not leg.get('open'):
                        leg['exit_time'] = datetime.now().isoformat()
            still = [l for l in legs.values() if l.get('open')]
            if still:
                trade['exit_pending'] = {'reason': reason, 'spot': spot,
                                         'since': pending['since'] if pending else datetime.now().isoformat()}
                state['active_trade'] = trade
                self._save_state(state)
                errs = '; '.join(f"{l['name']}: {l.get('exit_error')}" for l in still)
                logger.error(f"[SC] LIVE EXIT ({reason}) REFUSED — retrying every "
                             f"{_EXIT_RETRY_SECS}s until flat: {errs}")
                if first_try:
                    sc_live.alert(self.username, 'sc_order_failed',
                                  f"2nd Candle — EXIT REFUSED ({reason})",
                                  f"{errs} — retrying until flat; square it off by hand if it persists", trade)
                return False
            trade.pop('exit_pending', None)
            trade['quoted_exit'] = opt_exit_price
            sc_live.settle(self.username, legs)
            held = [l for l in legs.values() if l.get('qty')]
            pnl = sum(((l.get('exit') or 0) - (l.get('entry') or 0)) * l['qty'] for l in held
                      if l.get('exit') is not None and l.get('entry') is not None)
            sc_live.alert(self.username, 'sc_exit',
                          f"2nd Candle exit — {reason} NIFTY {trade['strike']} {trade['option_type']}",
                          f"index {spot} · " + ', '.join(f"{l['name']} {l.get('entry')} → {l.get('exit')}"
                                                         for l in held) + f" · ₹{pnl:,.0f}", trade)
        elif trade.get('mode') == 'live':
            trade['quoted_exit'] = opt_exit_price
            trade.pop('exit_pending', None)
            if any(l.get('qty') for l in legs.values()):
                # Every leg already closed at the broker (the backstop): read the fills.
                from trading_app.algo.second_candle import sc_live
                sc_live.settle(self.username, legs)

        state['active_trade'] = None
        state['last_exit'] = {
            'reason': reason,
            'spot':   spot,
            'time':   datetime.now().isoformat(),
        }
        self._append_history(trade, spot, reason, opt_exit_price=opt_exit_price)
        self._save_state(state)
        self._spot_fail_count = 0
        logger.info(f"[SC] EXITED ({reason}): spot={spot} opt_exit_ltp={opt_exit_price}"
                    + (' (live)' if trade.get('mode') == 'live' else ''))
        return True

    def _sync_backstops(self) -> None:
        """Notice a live leg whose backstop SL-M filled at the broker: that
        account is flat at its fill. When every held leg is flat the trade is
        booked (reason BACKSTOP) — the index trade has nothing left to exit."""
        with _exit_lock:
            self._sync_backstops_locked()

    def _sync_backstops_locked(self) -> None:
        state = self._load_state()
        trade = state.get('active_trade')
        legs = (trade or {}).get('legs') or {}
        if not any(l.get('open') and l.get('sl_record') for l in legs.values()):
            return
        from trading_app.algo.second_candle import sc_live
        changed = False
        for leg in legs.values():
            px = sc_live.backstop_filled(self.username, leg)
            if px is not None:
                leg.update(open=False, exit=px, exit_confirmed=True, exit_time=datetime.now().isoformat(),
                           exit_reason='backstop SL-M filled at the broker')
                changed = True
                logger.warning(f"[SC] backstop SL-M at {leg.get('backstop')} FILLED at {leg['name']} ({px})")
                sc_live.alert(self.username, 'sc_exit', f"2nd Candle — backstop filled at {leg['name']}",
                              f"sold at {px}", trade)
        if not changed:
            return
        self._save_state(state)
        if not any(l.get('open') for l in legs.values()):
            self._exit_trade('BACKSTOP', self._exit_reference_spot(self._provider, trade))

    # ── Main loop ─────────────────────────────────────────────────────────────

    def _monitor_loop(self) -> None:
        logger.info("[SC] Monitor loop started — waiting for data provider")

        # ── Wait for provider (token may not be available immediately after restart) ──
        provider = None
        while not self._stop_event.is_set():
            try:
                provider = self._get_provider()
                if provider:
                    break
            except Exception as _e:
                logger.warning(f"[SC] Provider init error: {_e}")
            logger.info("[SC] Data provider not ready — retrying in 30s")
            self._stop_event.wait(30)

        if self._stop_event.is_set() or provider is None:
            logger.info("[SC] Monitor loop stopped before provider became available")
            return

        self._provider = provider  # stored so _exit_trade can fetch option LTP
        logger.info("[SC] Data provider ready")

        # ── Day-start / mid-day-restart initialisation ────────────────────────
        state = self._load_state()
        _today_str = date.today().isoformat()

        # Discard any active trade left over from a previous trading day
        _stale = state.get('active_trade')
        if _stale and not str(_stale.get('entry_time', '')).startswith(_today_str):
            logger.warning("[SC] Stale active trade from previous day — clearing")
            if any(l.get('open') for l in (_stale.get('legs') or {}).values()):
                from trading_app.algo.second_candle import sc_live
                logger.critical("[SC] yesterday's LIVE trade was never exited here — check the broker")
                sc_live.alert(self.username, 'sc_order_failed', '2nd Candle — yesterday\'s live trade still open?',
                              f"NIFTY {_stale.get('strike')} {_stale.get('option_type')} was not sold by the app "
                              "— check the position at the broker and square it off by hand", _stale)
            state['active_trade'] = None

        # Reset the one-trade-a-day flag at the start of a new trading day
        if state.get('trade_date') != _today_str:
            state['trade_date']   = _today_str
            state['traded_today'] = False
            logger.info("[SC] New trading day — traded_today reset")
        self._save_state(state)

        logger.info(f"[SC] Mode {self._mode().upper()} — read again at each entry (SC_MODE)")

        # ── Wait for NFO instruments (may need a live market session) ─────────
        logger.info("[SC] Fetching NFO instruments...")
        while not self._stop_event.is_set():
            try:
                self._instruments, self._expiry, self._lot_size = \
                    self._get_instruments_and_expiry(provider)
                logger.info(
                    f"[SC] Instruments ready — expiry={self._expiry}"
                    f" lot_size={self._lot_size} count={len(self._instruments)}"
                )
                break
            except Exception as e:
                logger.warning(f"[SC] Instrument fetch failed: {e} — retrying in 60s")
                self._stop_event.wait(60)

        if self._stop_event.is_set():
            logger.info("[SC] Monitor loop stopped during instrument fetch")
            return

        last_signal_minute:      Optional[int] = None
        last_exit_candle_minute: int = -1
        last_exit_retry:   float = 0.0
        last_backstop_sync: float = 0.0

        while not self._stop_event.is_set():
            try:
                now = datetime.now()
                h, m = now.hour, now.minute

                # ── Before trading session: wait
                if (h < 9) or (h == 9 and m < 15):
                    time.sleep(1)
                    continue

                # ── Past EOD cutoff: exit any open trade and stop
                if (h > 15) or (h == 15 and m >= 28):
                    state = self._load_state()
                    if state.get('active_trade'):
                        closed = self._exit_trade(
                            'EOD',
                            self._exit_reference_spot(provider, state['active_trade']),
                        )
                        if not closed:
                            # A live leg the broker refused: keep trying until
                            # 15:40, then stop and say so — never walk away silently.
                            if h * 60 + m < _EXIT_GIVE_UP_MIN:
                                time.sleep(_EXIT_RETRY_SECS)
                                continue
                            from trading_app.algo.second_candle import sc_live
                            logger.critical("[SC] live exit still refused at 15:40 — LEFT OPEN at the broker")
                            sc_live.alert(self.username, 'sc_order_failed',
                                          '2nd Candle — LIVE POSITION LEFT OPEN',
                                          'the exit was refused until 15:40 — square it off by hand now',
                                          state['active_trade'])
                    logger.info("[SC] EOD cutoff reached — monitor loop ending")
                    break

                state  = self._load_state()
                params = state.get('params') or dict(DEFAULT_PARAMS)
                _p     = normalise_params(params)
                cutoff = int(_p['exit_hour']) * 60 + int(_p['exit_minute'])

                # ── In trade → check SL / Target every second (kill-switch never blocks exits)
                if state.get('active_trade'):
                    _at0 = state['active_trade']
                    # A live exit the broker refused: finish it before anything else.
                    if _at0.get('exit_pending'):
                        if time.monotonic() - last_exit_retry >= _EXIT_RETRY_SECS:
                            last_exit_retry = time.monotonic()
                            self._exit_trade(_at0['exit_pending']['reason'], _at0['exit_pending']['spot'])
                        time.sleep(1)
                        continue
                    if _at0.get('legs') and time.monotonic() - last_backstop_sync >= _BACKSTOP_SYNC_SECS:
                        last_backstop_sync = time.monotonic()
                        self._sync_backstops()
                        if not self._load_state().get('active_trade'):
                            time.sleep(1)
                            continue
                    # Cut-off square-off (backtest's "Time Exit"). Without this the
                    # position ran on to the 15:28 EOD sweep — three minutes the
                    # backtest never holds.
                    if (h * 60 + m) >= cutoff:
                        self._exit_trade(
                            'TIME_EXIT',
                            self._exit_reference_spot(provider, state['active_trade']),
                        )
                        time.sleep(1)
                        continue

                    spot = self._get_nifty_spot(provider)
                    if spot:
                        self._spot_fail_count = 0
                        trade     = state['active_trade']
                        direction = trade['direction']
                        sl_level  = trade['sl_level']
                        tgt_level = trade['target_level']

                        # Book at the level, not at the tick that crossed it — the
                        # backtest fills SL/Target exactly at the level, so booking
                        # the raw spot overstated the points (2026-08-10 recorded
                        # +72.0 pts on a trade whose target was +44.7).
                        if direction == 'BUY':
                            if spot <= sl_level:
                                self._log_tick_exit('SL', spot, sl_level)
                                self._exit_trade('SL', sl_level)
                            elif spot >= tgt_level:
                                self._log_tick_exit('TARGET', spot, tgt_level)
                                self._exit_trade('TARGET', tgt_level)
                        else:  # SELL → PE bought
                            if spot >= sl_level:
                                self._log_tick_exit('SL', spot, sl_level)
                                self._exit_trade('SL', sl_level)
                            elif spot <= tgt_level:
                                self._log_tick_exit('TARGET', spot, tgt_level)
                                self._exit_trade('TARGET', tgt_level)
                    else:
                        self._spot_fail_count += 1
                        if self._spot_fail_count >= _MAX_SPOT_FAILS:
                            logger.critical(
                                f"[SC] Spot fetch failed {self._spot_fail_count} consecutive times"
                                " — open trade UNMONITORED. Check provider connection."
                            )

                    # ── Per-minute candle H/L exit check (mirrors backtest H/L touch) ──
                    if m != last_exit_candle_minute:
                        last_exit_candle_minute = m
                        _cs = self._load_state()
                        if _cs.get('active_trade'):
                            try:
                                _tdf = self._fetch_today_30s_candles(provider)
                                if _tdf is not None and not _tdf.empty:
                                    _now_ist   = pd.Timestamp.now(tz='Asia/Kolkata')
                                    _completed = _tdf[_tdf['datetime'] <= (_now_ist - pd.Timedelta(seconds=30))]
                                    _at  = _cs['active_trade']
                                    _ets = pd.Timestamp(_at.get('entry_time'))
                                    if _ets.tzinfo is None:
                                        _ets = _ets.tz_localize('Asia/Kolkata')
                                    else:
                                        _ets = _ets.tz_convert('Asia/Kolkata')
                                    # Only bars that STARTED at/after the entry can
                                    # exit the position. floor('min') reached up to
                                    # 59s before the fill, so a pre-entry bar's H/L
                                    # could square off a trade that was not open
                                    # when that bar printed. The tick check above
                                    # covers the rest of the entry bar.
                                    _to_check = _completed[_completed['datetime'] >= _ets]
                                    _dir = _at['direction']
                                    _sl  = float(_at['sl_level'])
                                    _tgt = float(_at['target_level'])
                                    for _, _c in _to_check.iterrows():
                                        if not self._load_state().get('active_trade'):
                                            break
                                        if _dir == 'BUY':
                                            if _c['low'] <= _sl:
                                                logger.info(f"[SC] Candle exit BUY SL: {_c['datetime']} low={_c['low']} <= {_sl}")
                                                self._exit_trade('SL', _sl)
                                                break
                                            if _c['high'] >= _tgt:
                                                logger.info(f"[SC] Candle exit BUY TARGET: {_c['datetime']} high={_c['high']} >= {_tgt}")
                                                self._exit_trade('TARGET', _tgt)
                                                break
                                        else:
                                            if _c['high'] >= _sl:
                                                logger.info(f"[SC] Candle exit SELL SL: {_c['datetime']} high={_c['high']} >= {_sl}")
                                                self._exit_trade('SL', _sl)
                                                break
                                            if _c['low'] <= _tgt:
                                                logger.info(f"[SC] Candle exit SELL TARGET: {_c['datetime']} low={_c['low']} <= {_tgt}")
                                                self._exit_trade('TARGET', _tgt)
                                                break
                            except Exception as _ce:
                                logger.warning(f"[SC] Candle exit check error: {_ce}")

                else:
                    # ── Runtime kill-switch — only blocks new entries
                    if self._uvar('SC_ALGO_ACTIVE', 'false').lower() != 'true':
                        time.sleep(5)
                        continue

                    # ── One trade per day: stop scanning once we've traded.
                    # The traded_today flag lives in the mutable state file; back
                    # it with the durable per-day history so a state reset or a
                    # mid-day restart can never unblock a phantom second entry
                    # (which re-used the morning range and exited the same second).
                    if state.get('traded_today') or self._has_traded_today():
                        if not state.get('traded_today'):
                            logger.warning(
                                "[SC] traded_today was False but today's history "
                                "already has a trade — repairing flag, blocking re-entry"
                            )
                            state['traded_today'] = True
                            state['trade_date']   = date.today().isoformat()
                            self._save_state(state)
                        time.sleep(5)
                        continue

                    # ── The day's breakout already played out before we armed
                    if self._stale_signal_date == date.today().isoformat():
                        time.sleep(5)
                        continue

                    # ── No trade → detect the FIRST breakout of the range candle.
                    #
                    # A breakout on a COMPLETED 30-sec candle is authoritative: it
                    # mirrors the backtest's first-breakout scan (_check_breakout)
                    # and uses candle High/Low, so it catches fast wicks and any
                    # breakout that closed *before* the algo finished arming. The
                    # live-spot check (_eval_live_breakout) only reacts to the
                    # currently forming candle, so on its own it can miss the true
                    # first breakout and take the opposite side (see the 01-Jul case
                    # where the backtest went SHORT at 09:17 but live went LONG at 09:19).
                    #
                    # Strategy: keep the tick-fast live-spot trigger for latency, but
                    # confirm/override direction with the completed-candle scan whenever
                    # we're about to enter, plus a throttled periodic scan so a missed
                    # earlier breakout is caught even before the spot moves again.
                    now_ist  = pd.Timestamp.now(tz='Asia/Kolkata')
                    if (now_ist.hour * 60 + now_ist.minute) < cutoff and \
                            self._ensure_range(provider, _p, now_ist):
                        spot     = self._get_nifty_spot(provider)
                        live_sig = self._eval_live_breakout(spot, _p) if spot else None

                        # Run the authoritative completed-candle scan when a live
                        # trigger wants to enter (to confirm direction) or when the
                        # periodic catch-up interval is due.
                        _due = (self._last_breakout_scan is None or
                                (now_ist - self._last_breakout_scan).total_seconds()
                                    >= _BREAKOUT_SCAN_SECS)
                        sig  = None
                        _bdf = None
                        if (live_sig is not None or _due) and \
                                time.monotonic() >= self._scan_retry_at:
                            self._last_breakout_scan = now_ist
                            _bdf       = self._fetch_today_30s_candles(provider)
                            candle_sig = self._check_breakout(_bdf, _p, now_ist)
                            # Completed candle wins → matches the backtest direction
                            sig = candle_sig or live_sig
                            if candle_sig is None and live_sig is not None:
                                if not self._bars_cover(_bdf, _p, now_ist):
                                    # Never enter blind on a late trigger — see _bars_cover.
                                    sig = None
                                    self._scan_retry_at = time.monotonic() + _UNVERIFIED_RETRY_SECS
                                    if time.monotonic() - self._unverified_logged_at >= 30:
                                        self._unverified_logged_at = time.monotonic()
                                        logger.warning(
                                            f"[SC] Live spot {spot} broke the range but the 30s"
                                            f" bars do not reach back to the first watch bar"
                                            f" ({0 if _bdf is None else len(_bdf)} bars) — not"
                                            f" entering until they show no earlier breakout")
                                else:
                                    sig = self._apply_gap_open(live_sig, _bdf, _p, now_ist)
                            if (candle_sig is not None and live_sig is not None and
                                    candle_sig['direction'] != live_sig['direction']):
                                logger.info(
                                    f"[SC] Direction override: live spot said "
                                    f"{live_sig['direction']} but first completed "
                                    f"breakout was {candle_sig['direction']} — taking "
                                    f"the completed-candle breakout"
                                )

                        if sig:
                            # Never chase a breakout whose trade is already over —
                            # see _signal_already_resolved.
                            _resolved = self._signal_already_resolved(_bdf, sig, now_ist)
                            if _resolved is None and spot:
                                _is_long = sig['direction'] == 'BUY'
                                _sl, _tg = float(sig['sl_level']), float(sig['target_level'])
                                if _is_long:
                                    _resolved = ('SL'     if spot <= _sl else
                                                 'TARGET' if spot >= _tg else None)
                                else:
                                    _resolved = ('SL'     if spot >= _sl else
                                                 'TARGET' if spot <= _tg else None)
                            if _resolved:
                                self._stale_signal_date = date.today().isoformat()
                                logger.warning(
                                    f"[SC] Skipping today's trade — the first breakout"
                                    f" ({sig['direction']} @ {sig['entry_ref']},"
                                    f" bar {sig.get('entry_bar', 'live-spot')}) already hit"
                                    f" {_resolved} before the algo could enter (spot={spot})."
                                    f" The backtest books this trade; live must not chase it."
                                )
                                time.sleep(5)
                                continue

                            from trading_app.app.utils.event_blackout import blocked as _blackout
                            _why = _blackout(None, 'SC')
                            if _why:
                                # The day's one trade is the first breakout; one inside an event
                                # window is not taken, and not chased once the window ends.
                                self._stale_signal_date = date.today().isoformat()
                                logger.warning(f"[SC] Skipping today's trade — breakout {sig['direction']}"
                                               f" @ {sig['entry_ref']}: {_why}")
                                time.sleep(5)
                                continue

                            _src = 'candle' if sig.get('entry_bar') else 'live-spot'
                            logger.info(
                                f"[SC] Breakout {sig['direction']} ({_src}) spot={spot}"
                                f" entry_ref={sig['entry_ref']} sl={sig['sl_level']}"
                                f" tgt={sig['target_level']}"
                                f" range=[{sig['range_low']}, {sig['range_high']}]"
                            )
                            self._enter_trade(
                                sig['direction'], sig['entry_ref'],
                                sig['sl_level'], sig['target_level'], provider,
                                spot=spot,
                            )

            except Exception as e:
                logger.error(f"[SC] Monitor error: {e}", exc_info=True)

            time.sleep(1)

        logger.info("[SC] Monitor loop ended")
