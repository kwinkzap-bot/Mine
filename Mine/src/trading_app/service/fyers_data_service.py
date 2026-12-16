import os
import json
import logging
from datetime import date, datetime
from typing import List, Dict, Any, Optional, Union
import requests
import re

import time
import threading
from collections import deque
from concurrent.futures import ThreadPoolExecutor
import time
import threading

# Priority lanes for _rate_limiter.wait(). LOWER IS MORE IMPORTANT.
#
#   CRITICAL — orders, positions, an algo's own quote, and (since 2026-12-16) the
#              candles the Simple Trader algos decide on. Only ever waits behind
#              the per-second pace, and goes ahead of the other lanes in it.
#   CHART    — the pages' live polls: the history and quotes behind
#              /multichart/live and /oi-profile/round-strike.
#   BULK     — whole-universe background sweeps (the OI Crossover scan) and the
#              per-minute OI recorder. Yields first, and can be refused outright
#              rather than paced, because a sweep can always finish next time.
PRIORITY_CRITICAL = 0
PRIORITY_CHART    = 1
PRIORITY_BULK     = 2


class FyersRateLimiter:
    """Paces every Fyers call to the broker's PUBLISHED limits, not just one.

    Fyers meters three ways — ~10 req/s, 200 req/min and 100k/day — and until
    2026-09-30 only the per-second one was honoured here. 8 req/s is 480/min,
    so nothing in the app stopped it running at more than twice the minute cap
    and the broker did the rejecting instead: on 30 Sep the session sat at
    180-280 calls a minute from the open and took 5,227 × 429 before lunch, in
    bursts on a perfect 3-minute period — the OI Crossover sweep (214 chain
    calls at 2.5/s) landing on top of the chart polls. Each rejection then cost
    five retries with a 2/4/8 s backoff, so the charts went quiet exactly when
    the refusals started. The 'reaching limit' message and the slow charts were
    one event, not two.

    Demand is genuinely over the budget — on 30 Sep the charts wanted ~113
    calls/minute, the crossover sweep ~71 and the OI recorder ~12, against 178
    — so this cannot be solved by pacing alone. Something has to give, and the
    point of the lanes is to decide WHICH, rather than letting the broker
    decide by refusing whatever happens to be in flight.

    Each lane gets a guaranteed SHARE of the minute and may BORROW above it
    while the minute as a whole is still quiet:

        may go out  ⟺  total < PER_MIN_CAP
                       ∧ (own lane's last 60s < SHARE[lane]
                          ∨ total < BORROW_CEIL[lane])

    So a busy chart window can never squeeze the sweep to nothing (it keeps its
    share), and a quiet one lets the sweep run at full speed (it borrows). The
    sweep stretches from ~100 s to ~4 minutes under load and _SCAN_LOCK skips a
    run that would overlap the next — the scan goes from every 3 minutes to
    every 3-6, which is the trade being made deliberately here.

    Every count is of calls this process MADE, not of calls that succeeded: a
    429 is metered by the broker too, so a retry has to be charged like any
    other request or the window would drift under-count exactly when it matters.
    """

    # 200/min is the published cap. 178 leaves ~10% for the calls this pacer
    # cannot see: the SDK's own token refresh, and anything a library retries
    # internally.
    PER_MIN_CAP = 178

    # Each lane's guaranteed share of that minute — always available to it,
    # however busy the lanes above are. They sum to PER_MIN_CAP: CRITICAL's 20
    # is the headroom kept for orders and the algos, which never poll hard
    # enough to need more and must never wait behind a chart.
    SHARE = {
        PRIORITY_CRITICAL: 20,
        PRIORITY_CHART:    110,
        PRIORITY_BULK:     48,
    }
    # …and how deep into the whole minute a lane may go once its share is gone.
    # CRITICAL borrows to the cap; the others stop short so the lanes above
    # them always find room.
    BORROW_CEIL = {
        PRIORITY_CRITICAL: PER_MIN_CAP,
        PRIORITY_CHART:    158,
        PRIORITY_BULK:     120,
    }

    def __init__(self, requests_per_second: float = 8.0):
        self.delay = 1.0 / requests_per_second
        self.next_call = 0.0
        self.lock = threading.Lock()
        self._window = deque()          # (timestamp, lane) for the last 60 s
        self._lane_counts = {p: 0 for p in (PRIORITY_CRITICAL, PRIORITY_CHART, PRIORITY_BULK)}
        self._deferred = 0              # lane-throttled waits, for stats()
        self._refused = 0               # max_wait give-ups, for stats()
        self._last_warn = 0.0

    def _prune(self, now: float):
        cutoff = now - 60.0
        while self._window and self._window[0][0] <= cutoff:
            _, lane = self._window.popleft()
            self._lane_counts[lane] = max(0, self._lane_counts[lane] - 1)

    def _may_go(self, lane: int) -> bool:
        total = len(self._window)
        if total >= self.PER_MIN_CAP:
            return False
        return (self._lane_counts.get(lane, 0) < self.SHARE.get(lane, 0)
                or total < self.BORROW_CEIL.get(lane, self.PER_MIN_CAP))

    def wait(self, priority: int = PRIORITY_CRITICAL,
             max_wait: Optional[float] = None) -> bool:
        """Block until this call may go out. True when it may, False when it
        gave up because `max_wait` would be exceeded (nothing is charged)."""
        lane = priority if priority in self._lane_counts else PRIORITY_CRITICAL
        deadline = None if max_wait is None else time.time() + max_wait

        while True:
            with self.lock:
                now = time.time()
                self._prune(now)

                turn_in = self.next_call - now
                if self._may_go(lane) and lane != PRIORITY_CRITICAL and turn_in > 0:
                    # Not this second's turn yet. A chart or a sweep waits WITHOUT booking its
                    # place, so a CRITICAL call arriving meanwhile goes next instead of behind
                    # everything already queued. Pacing, not a refusal: max_wait does not apply.
                    wait_for = None
                elif self._may_go(lane):
                    # A slot in the minute: take it, then smooth to the
                    # per-second pace exactly as this class always did.
                    if now < self.next_call:
                        sleep_time = self.next_call - now
                        self.next_call += self.delay
                    else:
                        sleep_time = 0.0
                        self.next_call = now + self.delay
                    self._window.append((now + sleep_time, lane))
                    self._lane_counts[lane] += 1
                    break

                else:
                    # Nothing available for this lane. The oldest call aging out of
                    # the window is the earliest moment that can change.
                    wait_for = max(0.01, (self._window[0][0] + 60.0) - now)
                    self._deferred += 1
                    if now - self._last_warn > 10.0:
                        self._last_warn = now
                        logger.warning(
                            "[FyersLimiter] lane %d held: %d calls in the last 60s "
                            "(lane %d/%d, borrow ceiling %d, broker cap %d) — waiting %.1fs",
                            lane, len(self._window), self._lane_counts.get(lane, 0),
                            self.SHARE.get(lane, 0), self.BORROW_CEIL.get(lane, 0),
                            self.PER_MIN_CAP, wait_for)

            if wait_for is None:
                time.sleep(turn_in)
                continue
            if deadline is not None and time.time() + wait_for > deadline:
                with self.lock:
                    self._refused += 1
                return False
            time.sleep(min(wait_for, 1.0))

        if sleep_time > 0:
            time.sleep(sleep_time)
        return True

    def stats(self) -> Dict[str, Any]:
        """What the last minute cost, by lane — for working out which lane is
        doing the spending when the charts start lagging."""
        with self.lock:
            self._prune(time.time())
            return {
                'last_60s': len(self._window),
                'by_lane': dict(self._lane_counts),
                'per_min_cap': self.PER_MIN_CAP,
                'share': dict(self.SHARE),
                'borrow_ceiling': dict(self.BORROW_CEIL),
                'deferred': self._deferred,
                'refused': self._refused,
            }


_rate_limiter = FyersRateLimiter(8.0) # Per-second smoothing under the 200/min cap above
logger = logging.getLogger(__name__)

# Global Static Caches to survive transient Adapter regenerations from api.py routes
_GLOBAL_INSTRUMENTS_CACHE: Dict[str, List[Dict[str, Any]]] = {}
_GLOBAL_INSTRUMENTS_TIMESTAMP: Dict[str, datetime] = {}
_csv_fetch_lock = threading.Lock()

_GLOBAL_OI_CHAIN_CACHE: Dict[str, Dict[str, Dict[str, float]]] = {}
_GLOBAL_OI_CHAIN_TIMESTAMP: Dict[str, datetime] = {}

# Underlyings whose FUTURES live on BFO (BSE), not NFO — and the alias names
# their contracts may be filed under in the symbol master. Used by
# find_future_symbol to pick the right master to search.
_BSE_FUTURE_ROOTS: Dict[str, List[str]] = {
    'SENSEX': ['SENSEX', 'BSESENSEX'],
    'BANKEX': ['BANKEX', 'BSEBANKEX'],
}

# Global Token Mapping (Root:Strike:Type -> FyersSymbol) for high-speed resolution
_FYERS_OPTION_TOKEN_CACHE: Dict[str, str] = {}
_FYERS_OPTION_TOKEN_LOCK = threading.Lock()

# Historical Data Cache for Fyers
_FYERS_HIST_CACHE: Dict[str, tuple] = {}
_FYERS_HIST_LOCK = threading.Lock()

# Quotes Cache (Symbol -> (QuoteDict, Timestamp))
_FYERS_SYMBOL_CACHE: Dict[str, tuple] = {}
_FYERS_SYMBOL_LOCK = threading.Lock()
_PERSISTENT_QUOTES_FILE = os.path.join(os.path.dirname(__file__), "..", ".cache", "persistent_quotes.json")

def _load_persistent_quotes():
    """Rehydrate the quote cache from disk, keeping each quote's REAL fetch time.

    Stamping the loaded quotes with datetime.now() made a previous session's
    price look freshly fetched, so the first quote() call after a restart was
    answered entirely from disk — no API call at all — for the whole cache TTL.
    On 2026-08-10 the 2nd-candle algo armed at 09:18 right after a restart, read
    a stale 24644.85 as the live NIFTY spot (the day's actual high was 24620.95),
    entered on it and fired a bogus 'TARGET' exit 1.4s later.

    Keeping the persisted timestamp means a stale quote is only ever served by
    the explicit stale-cache fallback at the end of quote(), never as fresh data.
    """
    try:
        if os.path.exists(_PERSISTENT_QUOTES_FILE):
            with open(_PERSISTENT_QUOTES_FILE, 'r') as f:
                data = json.load(f)
            stale = datetime.min          # unparseable timestamp → treat as ancient
            loaded = {}
            for sym, q in data.items():
                ts = q.get('timestamp')
                if isinstance(ts, str):
                    try:
                        ts = datetime.fromisoformat(ts)
                    except ValueError:
                        ts = stale
                elif not isinstance(ts, datetime):
                    ts = stale
                loaded[sym] = (q, ts)
            logger.info(f"[FyersAdapter] Loaded {len(loaded)} persistent quotes from disk (as stale).")
            return loaded
    except Exception as e:
        logger.warning(f"[FyersAdapter] Failed to load persistent quotes: {e}")
    return {}

def _save_persistent_quotes(cache_dict):
    try:
        os.makedirs(os.path.dirname(_PERSISTENT_QUOTES_FILE), exist_ok=True)
        serializable = {}
        for sym, (q, ts) in cache_dict.items():
            # Only save quotes that are valid (non-zero price and close)
            if q.get('last_price', 0.0) > 0.0 and q.get('ohlc', {}).get('close', 0.0) > 0.0:
                serializable[sym] = q
        if serializable:
            with open(_PERSISTENT_QUOTES_FILE, 'w') as f:
                json.dump(serializable, f, indent=4, default=str)
    except Exception as e:
        logger.warning(f"[FyersAdapter] Failed to save persistent quotes: {e}")

# Global API Locks to prevent parallel requests per endpoint (Serialization)
_GLOBAL_FYERS_QUOTE_LOCK = threading.Lock()
# History was a full Lock (hard one-at-a-time), which meant a full-universe
# scan's ThreadPoolExecutor sat mostly idle waiting on this instead of
# _rate_limiter's paced 8 req/s — each locked call only starts once the
# previous one's full network round-trip finishes, so real throughput was
# ~1/latency instead of the intended 8/s. A small semaphore still bounds
# concurrent in-flight requests (avoids hammering the API) while letting
# several round-trips overlap so _rate_limiter's pacing is what actually
# governs throughput.
_GLOBAL_FYERS_HIST_LOCK = threading.Semaphore(4)
# ...and the algos' own places, so four slow chart or backtest reads cannot hold up a live candle.
_ALGO_FYERS_HIST_LOCK = threading.Semaphore(4)

# Single-flight for identical concurrent history calls: request signature -> Lock.
#
# The OI Profile charts poll on a timer and fetch every leg on a thread pool, so
# two browser tabs (or a chart racing another endpoint) routinely ask for the
# exact same symbol/range/resolution at the same instant. Both used to queue
# their own 5-attempt request behind _rate_limiter, doubling the load on the
# Fyers history cap to produce one answer. Now the second caller waits for the
# first, then walks straight into the cache the first just populated.
#
# Keyed on the caller's arguments rather than the internal cache key, which is
# only computed after symbol translation deeper in — identical calls still
# produce identical signatures, which is all the collapsing needs.
_FYERS_HIST_INFLIGHT: Dict[str, threading.Lock] = {}
_FYERS_HIST_INFLIGHT_LOCK = threading.Lock()
# Ceiling on how long a waiter blocks before giving up and fetching itself, so a
# wedged fetch can never stall a chart indefinitely.
_HIST_SINGLEFLIGHT_TIMEOUT = 20.0

# historical_data() never raises — every failure path returns [] — so callers
# could not tell a rate-limited/errored fetch apart from a symbol that genuinely
# has no candles, and guessed ("likely rate-limited") in the UI. Each call
# records why it came back empty here; the caller reads it back via
# last_history_error() right after. Thread-local because history fetches run
# concurrently on a shared executor, and cleared at the top of every call so a
# reused worker thread can never report a previous fetch's error.
_FYERS_HIST_ERROR = threading.local()

# Kite instrument tokens / Kite index names -> Fyers index symbols. Module level
# so historical_data() can resolve the symbol before its cache lookup (the
# synthetic today-fill needs the real Fyers symbol, not the alias the caller
# happened to pass).
_KITE_TO_FYERS_INDICES = {
    '256265': 'NSE:NIFTY50-INDEX',
    '260105': 'NSE:NIFTYBANK-INDEX',
    '257801': 'NSE:FINNIFTY-INDEX',
    '288009': 'NSE:MIDCPNIFTY-INDEX',
    '264969': 'NSE:INDIAVIX-INDEX',
    'NSE:NIFTY 50': 'NSE:NIFTY50-INDEX',
    'NSE:NIFTY BANK': 'NSE:NIFTYBANK-INDEX',
    'NSE:NIFTY FIN SERVICE': 'NSE:FINNIFTY-INDEX',
    'NSE:NIFTY MID SELECT': 'NSE:MIDCPNIFTY-INDEX',
    '266249': 'NSE:NIFTYMIDCAP150-INDEX',
    '263433': 'NSE:NIFTYAUTO-INDEX',
    '267017': 'NSE:NIFTYSMLCAP100-INDEX',
    '261897': 'NSE:NIFTYFMCG-INDEX',
    '263689': 'NSE:NIFTYMETAL-INDEX',
    '262409': 'NSE:NIFTYPHARMA-INDEX',
    '262921': 'NSE:NIFTYPSUBANK-INDEX',
    '259849': 'NSE:NIFTYIT-INDEX',
    'NSE:NIFTY MIDCAP 150': 'NSE:NIFTYMIDCAP150-INDEX',
    'NSE:NIFTY AUTO':      'NSE:NIFTYAUTO-INDEX',
    'NSE:NIFTY SMALLCAP 100': 'NSE:NIFTYSMLCAP100-INDEX',
    'NSE:NIFTY SMLCAP 100': 'NSE:NIFTYSMLCAP100-INDEX',
    'NSE:NIFTY FMCG':      'NSE:NIFTYFMCG-INDEX',
    'NSE:NIFTY METAL':     'NSE:NIFTYMETAL-INDEX',
    'NSE:NIFTY PHARMA':    'NSE:NIFTYPHARMA-INDEX',
    'NSE:NIFTY PHARAMA':   'NSE:NIFTYPHARMA-INDEX',
    'NSE:NIFTY PSU BANK':  'NSE:NIFTYPSUBANK-INDEX',
    'NSE:NIFTY IT':        'NSE:NIFTYIT-INDEX',
}

# "symbol:interval" -> monotonic time of the last synthetic-fill log line.
_SYNTHETIC_LOG_AT: Dict[str, float] = {}

# Monkeypatch Fyers V3 SDK - Disabled as api-t1 is currently active and working
# try:
#     from fyers_apiv3.fyersModel import Config
#     if "api-t1" in Config.API:
#         logger.info(f"Monkeypatching Fyers API URL from {Config.API} to https://api.fyers.in/api/v3")
#         Config.API = 'https://api.fyers.in/api/v3'
#     if "api-t1" in Config.DATA_API:
#         logger.info(f"Monkeypatching Fyers DATA_API URL from {Config.DATA_API} to https://api.fyers.in/data")
#         Config.DATA_API = 'https://api.fyers.in/data'
# except Exception as e:
#     logger.warning(f"Could not monkeypatch Fyers Config: {e}")

class FyersDataServiceAdapter:
    """
    Adapter to make Fyers API v3 look like KiteConnect for data fetching.
    Maps Kite-style methods (ltp, quote, historical_data, instruments) to Fyers V3 API.

    Fyers NSE_FO.csv column mapping (0-indexed, NO header row):
      0:  fyToken
      1:  Full Name (e.g., "TATA MOTORS 23 Nov 30 370 CE")
      2:  Instrument Type (e.g., "OPTIDX", "OPTSTK")
      3:  Lot Size
      4:  Tick Size
      5:  Reserved/Empty
      6:  Trading Session
      7:  Last Update Date
      8:  Expiry Date (Unix Timestamp in seconds)
      9:  Symbol (e.g., NSE:NIFTY26APR24450CE)
     10:  Exchange (NSE/BSE)
     11:  Segment (NSE_FO)
     12:  Script Code
     13:  Short Symbol
     14:  Root / Underlying Symbol (e.g., NIFTY, BANKNIFTY) ← key for name filter
     15:  Strike Price
     16:  Option Type (CE / PE)
     17:  Underlying fyToken
    """

    def __init__(self, fyers_instance_or_app_id, access_token=None, secret=None):
        """
        Args:
            fyers_instance_or_app_id: FyersModel instance OR app_id
            access_token: Fyers access token (if first arg is app_id)
            secret: Fyers secret key (if first arg is app_id)
        """
        if access_token and secret:
            from fyers_apiv3 import fyersModel
            log_dir = os.path.join(os.getcwd(), "logs")
            if not os.path.exists(log_dir):
                try:
                    os.makedirs(log_dir)
                except Exception:
                    pass
            
            # Use the provided app_id as client_id (Fyers V3 expects full APP_ID, e.g., APP_ID-100)
            client_id = str(fyers_instance_or_app_id)
            
            # The Fyers V3 SDK expects ONLY the JWT part in the token parameter, 
            # because it automatically prepends the client_id to the Authorization header.
            # If we pass "APP_ID:JWT", it becomes "APP_ID:APP_ID:JWT" which fails.
            final_token = str(access_token)
            if ":" in final_token:
                logger.info(f"[FyersAdapter] Token contains App ID prefix. Stripping prefix for SDK initialization.")
                final_token = final_token.split(":")[-1]
            
            # Diagnostic: Show format (obfuscated)
            t_len = len(final_token)
            t_head = final_token[:15]
            logger.info(f"[FyersAdapter] Initializing FyersModel. client_id={client_id}, token_len={t_len}, head={t_head}...")
            
            self.fyers = fyersModel.FyersModel(
                client_id=client_id,
                token=final_token,
                is_async=False,
                log_path=log_dir
            )
        else:
            self.fyers = fyers_instance_or_app_id
        
        self.app_id = fyers_instance_or_app_id if isinstance(fyers_instance_or_app_id, str) else None

    @property
    def access_token(self) -> Optional[str]:
        """Expose token to mimic KiteConnect's access verification natively."""
        return getattr(self.fyers, 'token', None)

    # ──────────────────────────────────────────────────────────────────────
    # Quote / LTP
    # ──────────────────────────────────────────────────────────────────────

    def _get_fyers_oi(self, root_name: str) -> Dict[str, Dict[str, float]]:
        now = datetime.now()
        
        if root_name in _GLOBAL_OI_CHAIN_CACHE:
            if (now - _GLOBAL_OI_CHAIN_TIMESTAMP[root_name]).total_seconds() < 10:
                return _GLOBAL_OI_CHAIN_CACHE[root_name]
        
        UNDERLYING = {
            'NIFTY':       'NSE:NIFTY50-INDEX',
            'BANKNIFTY':   'NSE:NIFTYBANK-INDEX',
            'FINNIFTY':    'NSE:FINNIFTY-INDEX',
            'MIDCPNIFTY':  'NSE:MIDCPNIFTY-INDEX',
            'SENSEX':      'BSE:SENSEX-INDEX',
            'NIFTY MIDCAP 150': 'NSE:NIFTYMIDCAP150-INDEX',
            'NIFTY AUTO':      'NSE:NIFTYAUTO-INDEX',
            'NIFTY Smallcap 100': 'NSE:NIFTYSMLCAP100-INDEX',
            'NIFTY SMLCAP 100': 'NSE:NIFTYSMLCAP100-INDEX',
            'NIFTY FMCG':      'NSE:NIFTYFMCG-INDEX',
            'NIFTY METAL':     'NSE:NIFTYMETAL-INDEX',
            'NIFTY PHARAMA':   'NSE:NIFTYPHARMA-INDEX',
            'NIFTY PHARMA':    'NSE:NIFTYPHARMA-INDEX',
            'NIFTY PSU BANK':  'NSE:NIFTYPSUBANK-INDEX',
            'NIFTY IT':        'NSE:NIFTYIT-INDEX',
        }
        
        symbol = UNDERLYING.get(root_name, f"NSE:{root_name}-EQ")
        max_retries = 3
        backoff = 2.0
        
        for attempt in range(max_retries):
            _rate_limiter.wait()
            try:
                logger.info(f"[FyersAdapter] Fetching option chain for {symbol} (root={root_name}) [Attempt {attempt+1}]")
                data = {'symbol': symbol, 'strikecount': 50}
                resp = self.fyers.optionchain(data=data)
                
                if resp.get('s') == 'ok':
                    oi_map = {}
                    options = resp.get('data', {}).get('optionsChain', [])
                    for row in options:
                        sym = row.get('symbol')
                        if sym:
                            oi_map[sym] = {
                                'oi': row.get('oi', row.get('open_interest', 0)),
                                'oich': row.get('oich', 0)
                            }
                    _GLOBAL_OI_CHAIN_CACHE[root_name] = oi_map
                    _GLOBAL_OI_CHAIN_TIMESTAMP[root_name] = now
                    return oi_map
                
                code = resp.get('code')
                if code == 429 or 'limit' in str(resp.get('message', '')).lower():
                    logger.warning(f"[FyersAdapter] Rate limit in optionchain({symbol}). Sleeping {backoff}s...")
                    time.sleep(backoff)
                    backoff *= 2
                    continue
                else:
                    logger.error(f"[FyersAdapter] optionchain failed for {symbol}: {resp}")
                    break
            except Exception as e:
                logger.error(f"[FyersAdapter] _get_fyers_oi error for {symbol}: {e}")
                time.sleep(backoff)
                backoff *= 2
        
        return {}

    def set_access_token(self, token: str):
        pass

    def get_option_chain_raw(
        self,
        symbol: str = 'NSE:NIFTY50-INDEX',
        strikecount: int = 50,
    ) -> Dict[tuple, Dict]:
        """Fetch Fyers option chain; return raw market data per (strike, type).

        Returns:
            {
              (23650, 'CE'): {'ltp': 420.0, 'iv': 0.12, 'delta': None, 'symbol': 'NSE:NIFTY...CE'},
              (24600, 'PE'): {'ltp': 538.0, 'iv': 0.11, 'delta': None, 'symbol': 'NSE:NIFTY...PE'},
              ...
            }

        'iv' is the per-option implied vol from Fyers, normalised to annual decimal (e.g. 0.12).
        'delta' is populated when Fyers returns it directly in the response; otherwise None.
        Callers should compute delta from iv using Black-Scholes if delta is None.

        strikecount=50: 50 strikes each side of ATM → 100 strikes × 50pt step = ±2500pt range,
        enough to reach deep-ITM 0.90-delta options even when ATM is ~24000.
        """
        _rate_limiter.wait()
        try:
            resp = self.fyers.optionchain(data={'symbol': symbol, 'strikecount': strikecount})
        except Exception as e:
            logger.error(f"[FyersAdapter] get_option_chain_raw error: {e}")
            return {}

        if resp.get('s') != 'ok':
            logger.warning(f"[FyersAdapter] optionchain non-ok for {symbol}: {resp.get('message', resp)}")
            return {}

        rows = resp.get('data', {}).get('optionsChain', [])
        if not rows:
            logger.warning(f"[FyersAdapter] optionchain returned 0 rows for {symbol}")
            return {}

        # ── Debug dump on first call (written once per process start) ─────
        _debug_file = '/tmp/fyers_chain_debug.json'
        if not getattr(self, '_chain_debug_dumped', False):
            try:
                import json as _json
                sample = rows[:3] if len(rows) >= 3 else rows
                with open(_debug_file, 'w') as _f:
                    _json.dump({'total_rows': len(rows), 'sample': sample}, _f, indent=2, default=str)
                self._chain_debug_dumped = True
                logger.info(f"[FyersAdapter] chain debug dump → {_debug_file} (first 3 of {len(rows)} rows)")
            except Exception:
                pass

        def _parse_ot(sym: str) -> str:
            if sym.endswith('CE'):
                return 'CE'
            if sym.endswith('PE'):
                return 'PE'
            return ''

        def _parse_iv(d: dict) -> Optional[float]:
            """Extract per-option IV from whatever field Fyers uses; normalise to decimal."""
            raw = None
            # Try greeks sub-dict first
            g = d.get('greeks') or {}
            if isinstance(g, dict):
                raw = g.get('iv') or g.get('impliedVolatility') or g.get('implied_volatility')
            # Flat top-level fields
            if raw is None:
                raw = (d.get('iv') or d.get('impliedVol') or d.get('implied_volatility')
                       or d.get('impliedVolatility'))
            if raw is None:
                return None
            try:
                v = float(raw)
                if v <= 0:
                    return None
                # Fyers may return iv as percentage (e.g. 12.5) or decimal (0.125)
                return v / 100.0 if v > 5.0 else v
            except (TypeError, ValueError):
                return None

        def _parse_delta(d: dict) -> Optional[float]:
            g = d.get('greeks') or {}
            if isinstance(g, dict):
                val = g.get('delta')
                if val is not None:
                    return float(val)
            val = d.get('delta')
            return float(val) if val is not None else None

        def _parse_vega(d: dict) -> Optional[float]:
            g = d.get('greeks') or {}
            if isinstance(g, dict):
                val = g.get('vega')
                if val is not None:
                    return float(val)
            val = d.get('vega')
            return float(val) if val is not None else None

        result: Dict = {}

        for row in rows:
            sym = (row.get('symbol') or '').strip()
            ot = _parse_ot(sym)

            if ot in ('CE', 'PE'):
                # ── Shape A: flat list, each element is one option ─────────
                strike_raw = (row.get('strike_price') or row.get('strikePrice')
                              or row.get('strike') or 0)
                if not strike_raw:
                    continue
                ltp_raw = row.get('ltp') or row.get('last_price') or 0
                result[(int(strike_raw), ot)] = {
                    'ltp':    round(float(ltp_raw), 2) if ltp_raw else None,
                    'iv':     _parse_iv(row),
                    'delta':  _parse_delta(row),
                    'vega':   _parse_vega(row),
                    'symbol': sym,
                }
            else:
                # ── Shape B: grouped row — call:{} and put:{} sub-dicts ────
                strike_raw = (row.get('strike_price') or row.get('strikePrice')
                              or row.get('strike') or 0)
                for sub_key, sub_ot in [('call', 'CE'), ('put', 'PE')]:
                    sub = row.get(sub_key) or {}
                    if not sub:
                        continue
                    # Inherit strike from parent row if missing in sub-dict
                    s_strike = (sub.get('strike_price') or sub.get('strikePrice')
                                or sub.get('strike') or strike_raw)
                    if not s_strike:
                        continue
                    s_sym = (sub.get('symbol') or '').strip()
                    s_ltp = sub.get('ltp') or sub.get('last_price') or 0
                    result[(int(s_strike), sub_ot)] = {
                        'ltp':    round(float(s_ltp), 2) if s_ltp else None,
                        'iv':     _parse_iv(sub),
                        'delta':  _parse_delta(sub),
                        'vega':   _parse_vega(sub),
                        'symbol': s_sym,
                    }

        logger.info(
            f"[FyersAdapter] option chain raw: {len(result)} entries for {symbol} "
            f"(strikecount={strikecount})"
        )
        return result

    def quote(self, symbols: List[str], priority: int = 0) -> Dict[str, Any]:
        max_retries = 2
        backoff = 2.0
        
        # Lazy load cache from disk on first use
        global _FYERS_SYMBOL_CACHE
        with _FYERS_SYMBOL_LOCK:
            if not _FYERS_SYMBOL_CACHE:
                _FYERS_SYMBOL_CACHE = _load_persistent_quotes()

        kite_quotes: Dict[str, Any] = {}
        missing_symbols = []
        now = datetime.now()
        
        # Determine quote cache TTL: 3s during live market hours, 5 mins (300s) after hours/weekends
        import pytz
        ist = pytz.timezone('Asia/Kolkata')
        now_ist = datetime.now(ist)
        is_weekend = now_ist.weekday() >= 5
        is_market_hours = not is_weekend and (
            (now_ist.hour > 9 or (now_ist.hour == 9 and now_ist.minute >= 15)) and
            (now_ist.hour < 15 or (now_ist.hour == 15 and now_ist.minute <= 30))
        )
        cache_ttl = 3.0 if is_market_hours else 300.0

        with _FYERS_SYMBOL_LOCK:
            for s in symbols:
                if s in _FYERS_SYMBOL_CACHE:
                    cached_q, ts = _FYERS_SYMBOL_CACHE[s]
                    if (now - ts).total_seconds() < cache_ttl:
                        kite_quotes[s] = cached_q
                        continue
                missing_symbols.append(s)
        
        if not missing_symbols:
            return kite_quotes
            
        logger.info(f"[FyersAdapter] Fetching {len(missing_symbols)} missing symbols from API (already had {len(kite_quotes)})")
        
        KITE_TO_FYERS_MAP = {
            'NSE:NIFTY 50': 'NSE:NIFTY50-INDEX',
            'NSE:NIFTY BANK': 'NSE:NIFTYBANK-INDEX',
            'NSE:NIFTY FIN SERVICE': 'NSE:FINNIFTY-INDEX',
            'NSE:NIFTY MID SELECT': 'NSE:MIDCPNIFTY-INDEX',
            'NSE:INDIA VIX': 'NSE:INDIAVIX-INDEX',
            'BSE:SENSEX': 'BSE:SENSEX-INDEX',
            'NSE:NIFTY MIDCAP 150': 'NSE:NIFTYMIDCAP150-INDEX',
            'NSE:NIFTY AUTO':      'NSE:NIFTYAUTO-INDEX',
            'NSE:NIFTY SMALLCAP 100': 'NSE:NIFTYSMLCAP100-INDEX',
            'NSE:NIFTY SMLCAP 100': 'NSE:NIFTYSMLCAP100-INDEX',
            'NSE:NIFTY FMCG':      'NSE:NIFTYFMCG-INDEX',
            'NSE:NIFTY METAL':     'NSE:NIFTYMETAL-INDEX',
            'NSE:NIFTY PHARMA':    'NSE:NIFTYPHARMA-INDEX',
            'NSE:NIFTY PHARAMA':   'NSE:NIFTYPHARMA-INDEX',
            'NSE:NIFTY PSU BANK':  'NSE:NIFTYPSUBANK-INDEX',
            'NSE:NIFTY IT':        'NSE:NIFTYIT-INDEX',
        }
        
        fyers_symbols = []
        f_to_k = {}
        for s in missing_symbols:
            fsym = KITE_TO_FYERS_MAP.get(s, s)
            # '-BE' / '-BZ' / '-SM' / '-ST' are NSE series like '-EQ' — already a full
            # Fyers symbol (Swing Momentum asks for STLTECH-BE; it used to go out as
            # 'NSE:STLTECH-BE-EQ').
            if fsym.startswith('NSE:') and not any(fsym.endswith(x) for x in ['-EQ', '-BE', '-BZ', '-SM', '-ST', '-INDEX', 'CE', 'PE', 'FUT']):
                fsym = f"{fsym}-EQ"
            elif fsym.startswith('BSE:') and not any(fsym.endswith(x) for x in ['-EQ', '-INDEX', 'CE', 'PE', 'FUT']):
                fsym = f"{fsym}-EQ"
            else:
                fsym = fsym.replace('NFO:', 'NSE:') if fsym.startswith('NFO:') else fsym
            fyers_symbols.append(fsym)
            f_to_k[fsym] = s

        # Prepare batches of 50 symbols
        batch_size = 50
        batches = []
        for i in range(0, len(fyers_symbols), batch_size):
            batches.append(fyers_symbols[i:i+batch_size])

        def fetch_batch(batch):
            batch_str = ",".join(batch)
            for attempt in range(max_retries):
                _rate_limiter.wait(priority=priority)
                
                resp = None
                with _GLOBAL_FYERS_QUOTE_LOCK:
                    try:
                        resp = self.fyers.quotes(data={"symbols": batch_str})
                    except Exception as e:
                        if "json" in str(e).lower() or "expecting value" in str(e).lower():
                            resp = {'s': 'error', 'code': 429, 'message': 'Malformed JSON'}
                        else:
                            raise e
                
                if resp and resp.get('s') == 'ok':
                    return resp.get('d', [])
                
                if resp and resp.get('code') == 429:
                    time.sleep(backoff * (attempt + 1))
                elif resp and 'malformed' in str(resp.get('message', '')).lower():
                    time.sleep(8.0)
                else:
                    break
            return []

        # Execute batches in parallel
        from concurrent.futures import ThreadPoolExecutor
        d_list = []
        with ThreadPoolExecutor(max_workers=max(1, len(batches))) as executor:
            results = executor.map(fetch_batch, batches)
            for res in results:
                if res:
                    d_list.extend(res)

        if d_list:
            oi_caches = {}
            for item in d_list:
                fsym = item.get('n', '')
                if fsym.endswith('CE') or fsym.endswith('PE'):
                    m = re.match(r'^([A-Z&]+)', fsym.split(':')[-1])
                    if m and m.group(1) not in oi_caches:
                        oi_caches[m.group(1)] = self._get_fyers_oi(m.group(1))
            
            batch_quotes = {}
            save_now = datetime.now()
            for item in d_list:
                fsym = item.get('n', '')
                sym = f_to_k.get(fsym, fsym)
                v = item.get('v', {})
                if not v: continue
                
                lp = v.get('lp', 0.0)
                prev_close = v.get('prev_close_price', 0.0)
                
                # Check if this new quote is actually zero, invalid, or a morning reset quote (market not open yet)
                import pytz
                ist = pytz.timezone('Asia/Kolkata')
                now_ist = datetime.now(ist)
                is_weekend = now_ist.weekday() >= 5
                is_before_market = now_ist.hour < 9 or (now_ist.hour == 9 and now_ist.minute < 15)
                
                high_price = v.get('high_price', 0.0)
                low_price = v.get('low_price', 0.0)
                open_price = v.get('open_price', 0.0)
                
                # A quote is a flat range if open/high/low/close are all equal to lp (no trading activity yet today)
                is_flat_range = (high_price > 0.0 and 
                                 abs(high_price - lp) < 0.001 and 
                                 abs(low_price - lp) < 0.001 and 
                                 abs(open_price - lp) < 0.001)
                
                is_reset_quote = False
                if (is_before_market or is_weekend or is_flat_range) and abs(lp - prev_close) < 0.001:
                    is_reset_quote = True

                if lp <= 0.0 or prev_close <= 0.0 or is_reset_quote:
                    # Fall back to existing cached valid quote if possible
                    with _FYERS_SYMBOL_LOCK:
                        if sym in _FYERS_SYMBOL_CACHE:
                            cached_q, _ = _FYERS_SYMBOL_CACHE[sym]
                            cached_lp = cached_q.get('last_price', 0.0)
                            cached_close = cached_q.get('ohlc', {}).get('close', 0.0)
                            if cached_lp > 0.0 and cached_close > 0.0:
                                # Use cached quote if it represents a real non-zero change
                                if not is_reset_quote or abs(cached_lp - cached_close) >= 0.001:
                                    batch_quotes[sym] = cached_q
                                    kite_quotes[sym] = cached_q
                                    continue

                op_oi = 0; op_oich = 0
                if fsym.endswith('CE') or fsym.endswith('PE'):
                    m = re.match(r'^([A-Z&]+)', fsym.split(':')[-1])
                    if m and m.group(1) in oi_caches and fsym in oi_caches[m.group(1)]:
                        op_oi = oi_caches[m.group(1)][fsym].get('oi', 0)
                        op_oich = oi_caches[m.group(1)][fsym].get('oich', 0)
                
                q = {
                    'last_price': lp,
                    'ohlc': {'open': v.get('open_price', 0.0), 'high': v.get('high_price', 0.0), 'low': v.get('low_price', 0.0), 'close': prev_close},
                    # Cumulative traded volume for the day. Carried through
                    # because live_candle_fallback.record_quote() reads it to
                    # give its rebuilt bars a real volume — without it every
                    # synthetic bar was volume 0 and the volume overlay drew
                    # nothing at all whenever Fyers' intraday history went out.
                    # Indices legitimately report 0 here.
                    'volume': v.get('volume', 0) or 0,
                    'oi': op_oi or v.get('oi', 0),
                    'change_in_oi': op_oich,
                    'timestamp': datetime.now(),
                    # Fyers' 'tt' is the session's date (00:00 UTC, epoch seconds):
                    # Swing Momentum stamps a live price on that day, not on the
                    # calendar date, so a weekend/holiday read adds no fake session.
                    'trade_date': (datetime.utcfromtimestamp(int(v['tt'])).date().isoformat()
                                   if str(v.get('tt') or '').isdigit() else None),
                }
                batch_quotes[sym] = q
                kite_quotes[sym] = q
            
            with _FYERS_SYMBOL_LOCK:
                for s, q in batch_quotes.items():
                    _FYERS_SYMBOL_CACHE[s] = (q, save_now)
                _save_persistent_quotes(_FYERS_SYMBOL_CACHE)

        # Fall back to stale memory/persistent cache for any symbols that failed to fetch or returned empty
        with _FYERS_SYMBOL_LOCK:
            for s in symbols:
                if s not in kite_quotes and s in _FYERS_SYMBOL_CACHE:
                    kite_quotes[s] = _FYERS_SYMBOL_CACHE[s][0]

        return kite_quotes
    def ltp(self, symbols: List[str]) -> Dict[str, Dict[str, Any]]:
        # PRIORITY_CHART, and it should stay there even though the live algos
        # also call ltp(): the Round Strike price pill calls it once a SECOND
        # (routes/api.py `_live_ltp`), which is up to 60/min, and CRITICAL's
        # share exists so an order never queues behind exactly that. The algos
        # configured on ICICI reach Fyers through _fyers_quotes' quote() on the
        # failover path instead, which is CRITICAL as it should be.
        quotes = self.quote(symbols, priority=PRIORITY_CHART)
        return {k: {'last_price': v['last_price']} for k, v in quotes.items()}

    def historical_data(
        self,
        instrument_token: Union[int, str],
        from_date: str,
        to_date: str,
        interval: str,
        oi: bool = False,
        use_cache: bool = True,
        allow_synthetic: bool = False,
        cache_ttl: Optional[float] = None,
        priority: int = PRIORITY_CHART
    ) -> List[Dict[str, Any]]:
        """Fetch history, collapsing identical concurrent calls into one.

        See _historical_data_impl for the actual fetch; this wrapper only holds
        the single-flight lock (_FYERS_HIST_INFLIGHT) so two callers asking for
        the same symbol/range/resolution at the same moment cost one request
        instead of two. The waiter's own call then hits the cache the winner
        just filled.

        priority: the limiter lane. CRITICAL is for a live algo's candles
        (FlagChainHistory asks for it); a page or a backtest keeps CHART.
        """
        if priority == PRIORITY_CRITICAL and not use_cache:
            # It will not read the cache the winner fills, so waiting would only put its own
            # request behind someone else's: two algos on one index went out one after the other.
            return self._historical_data_impl(
                instrument_token, from_date, to_date, interval, oi=oi, use_cache=False,
                allow_synthetic=allow_synthetic, cache_ttl=cache_ttl, priority=priority)
        sig = f"{instrument_token}|{from_date}|{to_date}|{interval}|{oi}|{priority}"
        with _FYERS_HIST_INFLIGHT_LOCK:
            gate = _FYERS_HIST_INFLIGHT.get(sig)
            if gate is None:
                gate = threading.Lock()
                _FYERS_HIST_INFLIGHT[sig] = gate
            # Unbounded growth would leak a lock per strike per range across a
            # session; the map only needs the keys currently contended.
            if len(_FYERS_HIST_INFLIGHT) > 500:
                for stale in [k for k, lk in list(_FYERS_HIST_INFLIGHT.items())
                              if k != sig and not lk.locked()]:
                    _FYERS_HIST_INFLIGHT.pop(stale, None)

        acquired = gate.acquire(timeout=_HIST_SINGLEFLIGHT_TIMEOUT)
        try:
            return self._historical_data_impl(
                instrument_token, from_date, to_date, interval,
                oi=oi, use_cache=use_cache, allow_synthetic=allow_synthetic,
                cache_ttl=cache_ttl, priority=priority)
        finally:
            if acquired:
                gate.release()

    def _historical_data_impl(
        self,
        instrument_token: Union[int, str],
        from_date: str,
        to_date: str,
        interval: str,
        oi: bool = False,
        use_cache: bool = True,
        allow_synthetic: bool = False,
        cache_ttl: Optional[float] = None,
        priority: int = PRIORITY_CHART
    ) -> List[Dict[str, Any]]:
        """
        allow_synthetic: when Fyers' history API holds no candles for *today*
        (their intraday store went empty on 2026-08-03 while quotes and daily
        bars stayed live), rebuild today's bars locally from the OI snapshots
        and the quote feed instead of returning a range that stops at the last
        session. Those bars carry 'synthetic': True.

        Defaults to False so this only reaches callers that opted in — the
        chart/display endpoints. The live algos keep the default: they place
        real orders, and must never do so off reconstructed prices.

        cache_ttl: override the built-in cache lifetime (15s intraday / 300s
        daily) for this call. A chart polling faster than 15s used to pass
        use_cache=False to stay live, which also switched off the stale-cache
        rescue below — so a rate-limited fetch returned [] and blanked the
        chart. Passing a short TTL instead keeps the data fresh *and* keeps the
        rescue armed. None means the built-in TTL.
        """
        _FYERS_HIST_ERROR.msg = None
        try:
            _kite_to_fyers = {
                '30second':  '30S',
                'minute':    '1',
                '2minute':   '2',
                '3minute':   '3',
                '5minute':   '5',
                '10minute':  '10',
                '15minute':  '15',
                '30minute':  '30',
                '60minute':  '60',
                '2hour':    '120',
                '4hour':    '240',
                'day':       'D',
                'week':      'W',
                'month':     'M',
            }
            f_res = _kite_to_fyers.get(interval, interval.replace('minute', '') if 'minute' in interval else 'D')

            from datetime import timedelta
            from datetime import date as dt_date
            if isinstance(from_date, (datetime, dt_date)):
                fd = from_date
                from_date_str = fd.strftime('%Y-%m-%d')
            else:
                from_date_str = str(from_date)[:10]
                try:
                    fd = datetime.strptime(from_date_str, '%Y-%m-%d')
                except ValueError:
                    fd = None

            if isinstance(to_date, (datetime, dt_date)):
                td = to_date
                to_date_str = td.strftime('%Y-%m-%d')
            else:
                to_date_str = str(to_date)[:10]
                try:
                    td = datetime.strptime(to_date_str, '%Y-%m-%d')
                except ValueError:
                    td = None
                
            # Resolved before the cache lookup (it used to sit just above the
            # fetch loop) so the cache key and the synthetic-tail fill below
            # both see the real Fyers symbol rather than a Kite token alias.
            str_token = str(instrument_token)
            if str_token in _KITE_TO_FYERS_INDICES:
                instrument_token = _KITE_TO_FYERS_INDICES[str_token]
                logger.debug(f"[FyersAdapter] Translated Kite token {str_token} to {instrument_token}")

            def _with_live_tail(candles: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
                """Append today's locally rebuilt bars when Fyers returned none.

                Fyers' intraday history has been answering 'no_data' for the
                current day while quotes and daily bars stay live, which leaves
                every intraday chart stopping at the previous session's close.
                """
                if not allow_synthetic:
                    return candles
                try:
                    from trading_app.service import live_candle_fallback as _lcf
                except Exception:
                    return candles
                if not _lcf.is_intraday(interval):
                    return candles
                today = datetime.now(_lcf.IST).date()
                # Only fill when the caller actually asked for today.
                req_to = td.date() if isinstance(td, datetime) else td
                if req_to is not None and req_to < today:
                    return candles
                last_real = None
                for bar in reversed(candles):
                    stamp = bar.get('date')
                    if isinstance(stamp, datetime):
                        last_real = stamp
                        break

                # Fill only the stretch Fyers is actually missing.
                #
                # Three cases. Nothing for today at all (the 2026-08-03 outage)
                # -> rebuild the whole session. Fyers current -> append nothing,
                # which is how this switches itself off the moment their feed
                # recovers. Fyers serving today but stalled -> top up just the
                # tail past its last real bar, so a lagging feed still shows
                # current price action instead of flatlining.
                #
                # The staleness threshold has to clear normal operation: the
                # newest bar is always one interval old (it is still forming),
                # and Fyers itself runs a minute or two behind. STALE_AFTER is
                # generous enough that a healthy feed never trips it.
                after = None
                if last_real is not None and last_real.date() >= today:
                    STALE_AFTER = max(300.0, _lcf.INTERVAL_SECONDS.get(interval, 60) * 3)
                    age = (datetime.now(_lcf.IST) - last_real).total_seconds()
                    if age < STALE_AFTER:
                        return candles  # Fyers is current — leave it alone.
                    after = last_real
                try:
                    extra = _lcf.fill_today(self, str(instrument_token), interval, after=after)
                except Exception as e:
                    logger.debug(f"[FyersAdapter] synthetic fill failed for {instrument_token}: {e}")
                    return candles
                if not extra:
                    return candles
                # Every open chart re-polls each leg every ~4s, so logging each
                # fill would put ~90 identical lines a minute into the live log.
                # One line per symbol per 5 minutes is enough to see it running.
                now_mono = time.monotonic()
                key = f"{instrument_token}:{interval}"
                if now_mono - _SYNTHETIC_LOG_AT.get(key, 0.0) >= 300:
                    _SYNTHETIC_LOG_AT[key] = now_mono
                    logger.info(f"[FyersAdapter] Fyers has no {interval} candles for {instrument_token} "
                                f"today — appended {len(extra)} locally rebuilt bars (synthetic)")
                return list(candles) + extra

            cache_key = f"{instrument_token}:{from_date_str}:{to_date_str}:{f_res}"
            if use_cache:
                with _FYERS_HIST_LOCK:
                    if cache_key in _FYERS_HIST_CACHE:
                        data, ts = _FYERS_HIST_CACHE[cache_key]
                        default_ttl = 300 if f_res in ['D', 'W', 'M'] else 15.0
                        effective_ttl = default_ttl if cache_ttl is None else float(cache_ttl)
                        if (datetime.now() - ts).total_seconds() < effective_ttl:
                            logger.debug(f"[FyersAdapter] Returning cached historical data for {cache_key}")
                            return _with_live_tail(data)

            max_days = 364 if f_res in ['D', '1D', 'W', 'M'] else 99
            
            chunks = []
            if fd and td and (td - fd).days > max_days:
                cur_from = fd
                while cur_from <= td:
                    cur_to = min(cur_from + timedelta(days=max_days), td)
                    chunks.append((cur_from.strftime('%Y-%m-%d'), cur_to.strftime('%Y-%m-%d')))
                    cur_from = cur_to + timedelta(days=1)
            else:
                chunks = [(from_date_str, to_date_str)]

            all_candles = []
            import random
            for c_from, c_to in chunks:
                response = {}
                logger.info(f"[FyersAdapter] Fetching history for {instrument_token} ({c_from} to {c_to}, resolution={f_res})")

                # Single wait per attempt (covers the first try and every retry) —
                # previously an extra wait() fired here too, silently halving
                # real throughput to ~4 req/s against the configured 8 req/s cap.
                for attempt in range(5):
                    _rate_limiter.wait(priority=priority)
                    
                    response = None
                    with (_ALGO_FYERS_HIST_LOCK if priority == PRIORITY_CRITICAL else _GLOBAL_FYERS_HIST_LOCK):
                        try:
                            if attempt > 0:
                                time.sleep(0.2)
                            
                            # oi_flag is sent UNCONDITIONALLY, not gated on the
                            # `oi` argument. Fyers answers it with a 7th column
                            # (open interest) on derivatives and with the plain
                            # 6-column row everywhere else, so it costs nothing
                            # on an index/equity and — crucially — keeps ONE
                            # cache entry per symbol/range/resolution. Gating it
                            # would split the cache in two (an OI-less copy and
                            # an OI copy of the same bars), which on a 1-second
                            # poll means twice the history calls against the
                            # app-wide 8 req/s Fyers cap.
                            response = self.fyers.history(data={
                                "symbol":     str(instrument_token),
                                "resolution": f_res,
                                "date_format": "1",
                                "range_from": c_from,
                                "range_to":   c_to,
                                "cont_flag":  "1",
                                "oi_flag":    "1",
                            })
                        except Exception as e:
                            if "json" in str(e).lower() or "expecting value" in str(e).lower():
                                response = {'s': 'error', 'code': 429, 'message': 'Malformed JSON'}
                            else:
                                raise e

                    if response.get('s') == 'ok':
                        break
                    
                    err_msg = str(response.get('message', '')).lower()
                    if response.get('code') == -99 and 'limit' not in err_msg and attempt == 0:
                        # -99 is the SDK's "no answer at all": a dropped connection, not a refusal. One quick
                        # try (after the limiter) before the rate-limit waits below; a live algo may be waiting.
                        logger.warning(f"[FyersAdapter] Connection lost for {instrument_token}. Trying again at once...")
                    elif 'limit' in err_msg or response.get('code') in (429, -99):
                        retry_wait = 1.0 * (attempt + 1) + random.uniform(0.5, 1.5)
                        logger.warning(f"[FyersAdapter] Rate limit hit for {instrument_token}. Retrying in {retry_wait:.2f}s...")
                        time.sleep(retry_wait)
                    elif 'malformed' in err_msg:
                        logger.warning(f"[FyersAdapter] Malformed history response. Sleeping 8s...")
                        time.sleep(8.0)
                    else:
                        break

                # 's': 'no_data' is Fyers answering successfully (HTTP 200, empty
                # message) that the window simply holds no candles — a stale
                # intraday feed, a holiday, or a range that lands on non-trading
                # days. It is not a failure, but it fell into the branch below and
                # surfaced as ERROR "unknown error" (the empty message hitting the
                # `or 'unknown error'` fallback), which buried real errors in noise.
                if response.get('s') == 'no_data':
                    logger.info(f"[FyersAdapter] No candles available for {instrument_token} "
                                f"[{c_from}-{c_to}] at resolution {f_res}")
                    _FYERS_HIST_ERROR.msg = (f"Fyers has no {f_res} candles for {instrument_token} "
                                             f"between {c_from} and {c_to}")
                    continue

                if response.get('s') != 'ok':
                    api_msg = str(response.get('message') or 'unknown error')
                    # The reason often sits in `data`, not `message`: a seconds
                    # resolution on the Standard plan is "Invalid input" with
                    # data={'resolution': 'seconds resolution is available only
                    # on the Prime plan'}. Keep it, or the caller cannot tell a
                    # plan refusal from a bad symbol.
                    if isinstance(response.get('data'), dict) and response['data']:
                        api_msg += ' — ' + '; '.join(f'{k}: {v}' for k, v in response['data'].items())
                    logger.error(f"[FyersAdapter] history() failed for {instrument_token} [{c_from}-{c_to}]: {api_msg}")
                    # Retries are exhausted only for the rate-limit/malformed
                    # branches above; every other code breaks out on attempt 0,
                    # so name the two apart rather than blaming rate limits for
                    # e.g. an invalid symbol or an expired access token.
                    #
                    # The retry branch above lumps -99 in with 429, but they are
                    # not the same failure. A real throttle comes back as an
                    # HTTP error whose body fyersModel returns verbatim ("request
                    # limit reached"). -99 is fyersModel's own code, set in
                    # post_call/get_call only when the request raised before any
                    # response existed — connection reset, timeout, DNS/SSL —
                    # leaving its default "Bad request" message untouched. Both
                    # are worth retrying; only one is a rate limit, and calling
                    # a dead connection a rate limit sends you tuning throughput
                    # when the network is the problem.
                    api_code = response.get('code')
                    if 'limit' in api_msg.lower() or api_code == 429:
                        _FYERS_HIST_ERROR.msg = f"Fyers rate limit — 5 attempts exhausted ({api_msg})"
                    elif api_code == -99:
                        _FYERS_HIST_ERROR.msg = ("Fyers API unreachable — no response after 5 attempts "
                                                 f"(SDK code -99: connection/timeout, message '{api_msg}')")
                    else:
                        _FYERS_HIST_ERROR.msg = f"Fyers history error (code {api_code}): {api_msg}"
                    continue

                for candle in response.get('candles', []):
                    from datetime import timezone, timedelta
                    IST = timezone(timedelta(hours=5, minutes=30))
                    
                    entry: Dict[str, Any] = {
                        'date':   datetime.fromtimestamp(candle[0], tz=IST),
                        'open':   candle[1],
                        'high':   candle[2],
                        'low':    candle[3],
                        'close':  candle[4],
                        'volume': candle[5],
                    }
                    # Present on derivatives only (see oi_flag above). Left
                    # ABSENT rather than zero-filled when Fyers omits it, so a
                    # caller can tell "this instrument carries no OI" from "OI
                    # was genuinely zero" — the Change-in-OI histogram on the
                    # Round Strike chart draws nothing for the former and a real
                    # bar for the latter. `oi=True` still forces the key so the
                    # older callers that expect it always keep working.
                    if len(candle) > 6:
                        entry['oi'] = candle[6]
                    elif oi:
                        entry['oi'] = 0
                    all_candles.append(entry)
                
                logger.debug(f"[FyersAdapter] Successfully parsed {len(response.get('candles', []))} candles for {instrument_token}")
            
            # Fyers sometimes returns the current day's candles twice in one
            # response — dedupe by timestamp (keep the last occurrence, the
            # freshest for an in-progress bar) and keep chronological order.
            if all_candles:
                deduped: Dict[Any, Dict[str, Any]] = {}
                for entry in all_candles:
                    deduped[entry['date']] = entry
                all_candles = [deduped[k] for k in sorted(deduped.keys())]

            # Save to cache
            if all_candles:
                with _FYERS_HIST_LOCK:
                    _FYERS_HIST_CACHE[cache_key] = (all_candles, datetime.now())
                    # Limit cache size
                    if len(_FYERS_HIST_CACHE) > 500:
                        _FYERS_HIST_CACHE.pop(next(iter(_FYERS_HIST_CACHE)))
                # Cache the real candles only, then append the synthetic tail on
                # the way out — so a cache hit within the TTL still picks up bars
                # recorded since, instead of freezing today's tail for 15s.
                return _with_live_tail(all_candles)

            # Nothing came back — every chunk exhausted its retries. Returning []
            # here caches nothing, so the caller's next poll (~4s for the OI
            # Profile charts) refetches from scratch, burns another 5 attempts
            # with 1-6s rate-limit sleeps, and keeps the limiter saturated: once
            # you fall behind the Fyers history cap you never catch up, and the
            # charts blank out on every failed tick.
            #
            # Serve the last good candles for this exact key instead, ignoring
            # the TTL. Same stale-cache fallback the quote path already uses; the
            # key pins symbol/range/resolution, so this is the identical query,
            # only older. last_history_error() still reports why it went stale.
            if use_cache:
                with _FYERS_HIST_LOCK:
                    cached = _FYERS_HIST_CACHE.get(cache_key)
                if cached:
                    data, ts = cached
                    age = (datetime.now() - ts).total_seconds()
                    logger.warning(
                        f"[FyersAdapter] history() came back empty for {instrument_token} — "
                        f"serving {len(data)} cached candles ({age:.0f}s stale)")
                    return _with_live_tail(data)

            return _with_live_tail(all_candles)

        except Exception as e:
            logger.error(f"[FyersAdapter] historical_data() error for {instrument_token}: {e}")
            _FYERS_HIST_ERROR.msg = f"{type(e).__name__}: {e}"
            return []

    @staticmethod
    def last_history_error() -> Optional[str]:
        """Why the calling thread's most recent historical_data() came back empty.

        None means no error was recorded — an empty candle list then really is
        an empty response from Fyers (unknown/expired symbol, or a strike with
        no trades in the window), not a failed fetch.
        """
        return getattr(_FYERS_HIST_ERROR, 'msg', None)

    # ──────────────────────────────────────────────────────────────────────
    # Instruments (Symbol Master)
    # ──────────────────────────────────────────────────────────────────────

    def instruments(self, exchange: Optional[str] = None) -> List[Dict[str, Any]]:
        """
        Fetch and parse the Fyers Symbol Master CSV.
        """
        import csv
        import io
        now = datetime.now()
        
        with _csv_fetch_lock:
            # Recheck: Verify cache wasn't silently constructed by a preceding thread while bottlenecked in queue
            if (exchange in _GLOBAL_INSTRUMENTS_CACHE
                    and exchange in _GLOBAL_INSTRUMENTS_TIMESTAMP
                    and (datetime.now() - _GLOBAL_INSTRUMENTS_TIMESTAMP[exchange]).total_seconds() < 3600):
                logger.debug(f"[FyersAdapter] Returning {exchange} instruments from global cache")
                return _GLOBAL_INSTRUMENTS_CACHE[exchange]

            URLS = {
                'NSE': "https://public.fyers.in/sym_details/NSE_CM.csv",
                'NFO': "https://public.fyers.in/sym_details/NSE_FO.csv",
                'BSE': "https://public.fyers.in/sym_details/BSE_CM.csv",
                'BFO': "https://public.fyers.in/sym_details/BSE_FO.csv",
            }
            all_inst: List[Dict[str, Any]] = []
            target_urls = [(exchange, URLS[exchange])] if exchange in URLS else []
            for exch_key, url in target_urls:
                try:
                    logger.info(f"[FyersAdapter][CSV] Downloading {url}...")
                    resp = requests.get(url, timeout=30, stream=True)
                    if resp.status_code != 200:
                        continue
                    
                    # Use streaming reader to avoid massive string splits in memory
                    lines = (line.decode('utf-8') for line in resp.iter_lines())
                    reader = csv.reader(lines)
                    
                    count = 0
                    for parts in reader:
                        if len(parts) < 17:
                            continue
                        
                        raw_sym = parts[9].strip()
                        if not raw_sym:
                            continue
                        
                        # Pre-filter for performance: Only keep relevant instruments (Type 10-15 cover EQ/FUT/OPT)
                        inst_type_code = parts[2].strip()
                        if exch_key in ('NFO', 'BFO') and inst_type_code not in ('10', '11', '12', '13', '14', '15'):
                            continue

                        fyers_symbol = parts[9].strip()
                        if not fyers_symbol:
                            continue
                        
                        # Map Fyers columns to Kite-like dictionary for OpenInterestService compatibility
                        expiry_dt = None
                        try:
                            expiry_ts = int(float(parts[8].strip()))
                            expiry_dt = datetime.fromtimestamp(expiry_ts).date()
                        except:
                            pass

                        # Determine Kite-compatible instrument type
                        fyers_type = parts[16].strip()
                        kite_type = fyers_type
                        if fyers_type == 'XX':
                            if exch_key in ('NSE', 'BSE'):
                                kite_type = 'EQ'
                            else:
                                kite_type = 'FUT'
                        elif not fyers_type and exch_key in ('NFO', 'BFO') \
                                and fyers_symbol.upper().endswith('FUT'):
                            # BSE_FO leaves the option-type column blank on its
                            # futures rows (NSE_FO writes 'XX' there), so those
                            # contracts would otherwise carry no instrument_type
                            # at all and stay invisible to find_future_symbol.
                            kite_type = 'FUT'

                        all_inst.append({
                            'instrument_token': fyers_symbol, # e.g. NSE:NIFTY26MAY24000CE
                            'tradingsymbol':    fyers_symbol.split(':')[-1], # e.g. NIFTY26MAY24000CE
                            'name':             parts[13].strip(), # e.g. NIFTY
                            'instrument_type':  kite_type, # Map XX to EQ/FUT
                            'strike':           float(parts[15].strip()) if parts[15].strip() else 0.0,
                            'expiry':           expiry_dt,
                            'lot_size':         int(float(parts[3].strip())) if parts[3].strip() else 1,
                        })
                        count += 1
                        
                    logger.info(f"[FyersAdapter][CSV] Parsed {count} instruments from {exch_key}")
                except Exception as e:
                    logger.warning(f"[FyersAdapter][CSV] Failed to fetch/parse {url}: {e}")

            if all_inst:
                _GLOBAL_INSTRUMENTS_CACHE[exchange] = all_inst
                _GLOBAL_INSTRUMENTS_TIMESTAMP[exchange] = datetime.now()
            
            return all_inst


    def find_option_symbol(self, root: str, strike: float, option_type: str, expiry_type: str = 'nearest') -> Optional[str]:
        """
        Find the Fyers instrument_token (symbol string) for a given option.
        Searches the high-speed memory cache first, then the CSV master.

        expiry_type: 'nearest' (default, unchanged behaviour for all existing
        callers) or 'monthly' — the last expiry within the nearest calendar
        month that still has an unexpired contract. The fast cache (populated
        by OpenInterestService) always holds nearest-expiry tokens, so
        'monthly' requests skip it and go straight to the CSV master.
        """
        root_upper = root.strip().upper()
        opt_upper = option_type.strip().upper()
        cache_key = f"{root_upper}:{int(strike)}:{opt_upper}"

        # 1. Try high-speed token cache (populated by OpenInterestService) —
        #    nearest-expiry only.
        if expiry_type == 'nearest':
            from trading_app.service.fyers_data_service import _FYERS_OPTION_TOKEN_CACHE, _FYERS_OPTION_TOKEN_LOCK
            with _FYERS_OPTION_TOKEN_LOCK:
                if cache_key in _FYERS_OPTION_TOKEN_CACHE:
                    sym = _FYERS_OPTION_TOKEN_CACHE[cache_key]
                    logger.debug(f"[FyersAdapter] Resolved option from FAST CACHE: {cache_key} -> {sym}")
                    return sym

        # 2. Fallback to CSV Master. SENSEX/BANKEX options live on BFO, not
        #    NFO — searching NFO alone answered "no option found" for every
        #    SENSEX strike, and a Telegram call on SENSEX 74200PE ran with no
        #    quote behind its target watch (2026-09-16).
        from datetime import date as _date
        exchange = 'BFO' if root_upper in _BSE_FUTURE_ROOTS else 'NFO'
        instruments = self.instruments(exchange)  # Uses 1-hour cache
        today = _date.today()

        matches = []
        for inst in instruments:
            inst_name = (inst.get('name', '') or '').strip().upper()
            inst_ts   = (inst.get('tradingsymbol', '') or '').strip().upper()
            inst_type = (inst.get('instrument_type', '') or '').strip().upper()
            inst_exp  = inst.get('expiry')
            inst_strk = inst.get('strike', -1)

            if inst_type != opt_upper:
                continue
            if inst_exp is None or inst_exp < today:
                continue
            if abs(inst_strk - strike) >= 0.5:
                continue

            # Match by name OR tradingsymbol prefix (handles Fyers CSV column shifts)
            name_ok = (inst_name == root_upper)
            ts_ok   = (inst_ts.startswith(root_upper) and
                       len(inst_ts) > len(root_upper) and
                       not inst_ts[len(root_upper)].isalpha())
            if name_ok or ts_ok:
                matches.append(inst)

        if not matches:
            logger.warning(f"[FyersAdapter] No option found for {root} {strike}{opt_upper}")
            return None

        matches.sort(key=lambda x: x['expiry'])

        if expiry_type == 'monthly':
            by_month = {}
            for m in matches:
                exp = m['expiry']
                by_month.setdefault((exp.year, exp.month), []).append(m)
            nearest_month = min(by_month.keys())
            chosen = max(by_month[nearest_month], key=lambda x: x['expiry'])
        else:
            chosen = matches[0]

        sym = chosen['instrument_token']
        logger.info(f"[FyersAdapter] Resolved option: {root} {strike} {opt_upper} -> {sym} ({expiry_type} expiry={chosen['expiry']})")
        return sym

    def list_future_contracts(self, root: str, exchange: Optional[str] = None) -> List[Dict[str, Any]]:
        """
        Every still-listed FUTURES contract for an underlying, nearest expiry
        first:

            [{'symbol': 'NSE:NHPC26AUGFUT', 'expiry': date(2026, 8, 25),
              'lot_size': 5400}, ...]

        find_future_symbol is the [0] of this — the list form exists for
        callers that must roll from one contract month to the next (the EMA
        Confluence live algo) and therefore need the real expiry dates the
        instrument master already carries. Reads the same 1-hour instrument
        cache, so enumerating costs no extra request.

        Contracts with an unparseable expiry are dropped rather than sorted to
        one end: a caller counting days to expiry must never be handed a
        contract whose expiry we don't actually know.

        (OICrossoverService._live_futures builds a similar map, but multi-root
        and cross-exchange for its OI backfill — deliberately left separate.)
        """
        root_upper = root.strip().upper()
        if exchange is None:
            exchange = 'BFO' if root_upper in _BSE_FUTURE_ROOTS else 'NFO'
        # SENSEX is listed as BSESENSEX in some masters — accept either.
        roots = _BSE_FUTURE_ROOTS.get(root_upper, [root_upper])
        instruments = self.instruments(exchange)  # Uses 1-hour cache
        today = date.today()

        matches = []
        for inst in instruments:
            inst_name = (inst.get('name', '') or '').strip().upper()
            inst_ts   = (inst.get('tradingsymbol', '') or '').strip().upper()
            inst_type = (inst.get('instrument_type', '') or '').strip().upper()
            inst_exp  = inst.get('expiry')

            if inst_type != 'FUT':
                continue
            if inst_exp is None or inst_exp < today:
                continue

            name_ok = any(inst_name == r for r in roots)
            ts_ok   = any(inst_ts.startswith(r) and
                          len(inst_ts) > len(r) and
                          not inst_ts[len(r)].isalpha()
                          for r in roots)
            if name_ok or ts_ok:
                matches.append(inst)

        matches.sort(key=lambda x: x['expiry'])
        return [{
            'symbol':   m['instrument_token'],
            'expiry':   m['expiry'],
            'lot_size': int(m.get('lot_size') or 1),
        } for m in matches]

    def find_future_symbol(self, root: str, exchange: Optional[str] = None) -> Optional[str]:
        """
        Find the Fyers instrument_token (symbol string) for the nearest-
        expiry FUTURES contract of a given underlying. Mirrors
        find_option_symbol above, minus the strike/option-type match.

        exchange defaults to NFO, or BFO for the BSE-listed roots (SENSEX /
        BANKEX have no NFO contract at all — same BSE vs NSE split
        get_lot_size already handles).
        """
        contracts = self.list_future_contracts(root, exchange)
        if not contracts:
            logger.warning(f"[FyersAdapter] No futures contract found for {root}")
            return None

        sym = contracts[0]['symbol']
        logger.info(f"[FyersAdapter] Resolved future: {root} -> {sym} (expiry={contracts[0]['expiry']})")
        return sym

    def get_lot_size(self, symbol: str) -> int:
        """
        Get the lot size for a symbol (Underlying or Trading Symbol).
        """
        # 1. Check NFO and BFO caches
        nfo = self.instruments('NFO')
        bfo = self.instruments('BFO')
        all_derivs = nfo + bfo
        
        symbol_upper = symbol.upper()
        # Common mapping for Sensex
        search_names = [symbol_upper]
        if symbol_upper == 'SENSEX':
            search_names.append('BSESENSEX')
        elif symbol_upper == 'BSESENSEX':
            search_names.append('SENSEX')
            
        # Check if it matches an underlying name (e.g. NIFTY)
        for inst in all_derivs:
            if inst.get('name') in search_names:
                return int(inst.get('lot_size', 1))
        
        # Check if it matches a trading symbol (e.g. NIFTY26MAYFUT)
        for inst in all_derivs:
            if inst.get('tradingsymbol') == symbol_upper or inst.get('instrument_token') == symbol_upper:
                return int(inst.get('lot_size', 1))
        
        return 1
                
        # 2. Check NSE cache
        nse = self.instruments('NSE')
        for inst in nse:
            if inst.get('tradingsymbol') == symbol_upper or inst.get('name') == symbol_upper:
                return int(inst.get('lot_size', 1))
                
        return 1

    def clear_instruments_cache(self):
        """Clear the global instrument caches to force re-download."""
        global _GLOBAL_INSTRUMENTS_CACHE, _GLOBAL_INSTRUMENTS_TIMESTAMP
        with _csv_fetch_lock:
            _GLOBAL_INSTRUMENTS_CACHE.clear()
            _GLOBAL_INSTRUMENTS_TIMESTAMP.clear()
        logger.info("[FyersAdapter] Global instrument cache cleared")
