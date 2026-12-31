"""Data for the Multichart page — one symbol, four timeframes, live.

Sits on the broker adapter configured by MULTICHART_DATA_PROVIDER, falling
back to DATA_PROVIDER (see provider_logic.get_data_provider). The adapter must
speak Fyers-style symbols — Fyers or ICICI both do; Kite is refused because
none of the configured Kite apps carry the historical-data subscription.

Fyers is the intended provider: it serves 1/2/3/5/10/15/30/60-minute bars
natively, one request per (symbol, interval, window), through the app-wide
8 req/s pacer with single-flight and a short TTL cache. ICICI Breeze has to
resample 3-minute and 60-minute bars from smaller ones in 2-day chunks at
1.5 req/s, and its daily quota is shared with the live algos.

`source=future` charts the current-expiry FUTURE instead of the index or the
cash stock, for every read on the page — the candles, the daily rows the CPR
anchors on and the volume histogram, which then costs no extra request
because the chart's own bars already carry it.

Bars are on the 'Fake IST epoch' grid the rest of the app's charts use:
IST wall-clock values stored as UTC seconds (`time = epoch + 19800`), with
Lightweight Charts told `timezone: 'Etc/UTC'` so the axis reads 09:15 for the
open. Same convention as `_oip_format_candles` in routes/api.py.
"""

import re
import threading
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeout
import time as _time
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional

from trading_app.app.utils.helpers import is_market_hours, is_trading_day
from trading_app.app.utils.logger import logger

IST_OFFSET = 19800          # +05:30 in seconds

# Fyers spot symbols for the index roots the F&O dropdown offers. Mirrors the
# first five rows of FYERS_INDEX_SYMBOLS in routes/api.py — kept local so a
# service does not import a routes module.
INDEX_SYMBOLS = {
    'NIFTY':      'NSE:NIFTY50-INDEX',
    'BANKNIFTY':  'NSE:NIFTYBANK-INDEX',
    'FINNIFTY':   'NSE:FINNIFTY-INDEX',
    'MIDCPNIFTY': 'NSE:MIDCPNIFTY-INDEX',
    'SENSEX':     'BSE:SENSEX-INDEX',
}
INDICES = list(INDEX_SYMBOLS.keys())

# app interval name -> (lookback calendar days, seconds per bar).
#
# Lookbacks are sized for the indicators, not the screen: EMA 200 needs 200
# bars, weekly CPR on the 1h chart needs the previous full week, monthly CPR
# on the daily chart needs the previous month. 99 days is the Fyers intraday
# per-request cap; wider ranges would be chunked into several calls.
INTERVALS: Dict[str, tuple] = {
    'minute':   (5, 60),
    '2minute':  (7, 120),
    '3minute':  (10, 180),
    '5minute':  (15, 300),
    '10minute': (20, 600),
    '15minute': (30, 900),
    '30minute': (60, 1800),
    '60minute': (99, 3600),
    'day':      (400, 86400),
}

DAILY_LOOKBACK_DAYS = 120   # ~80 sessions of daily bars for CPR anchors and PDH/PDL
LIVE_CACHE_TTL = 2.0        # seconds — the page polls every 2s in market hours
HISTORY_CACHE_TTL = 15.0

_SYMBOL_RE = re.compile(r'^[A-Z0-9&-]{1,20}$')
_SESSION_OPEN_MIN = 9 * 60 + 15
_SESSION_CLOSE_MIN = 15 * 60 + 30


class ProviderUnavailable(Exception):
    """No symbol-speaking data provider is logged in for this user."""


class BadRequest(ValueError):
    """Caller error — the route turns it into a 400."""


# ── provider ─────────────────────────────────────────────────────────────

def provider() -> Any:
    """The adapter the page reads from, or raise ProviderUnavailable."""
    from trading_app.service.provider_logic import get_data_provider
    adapter = get_data_provider(context=_contexts(), exclude=('KITE',))
    if adapter is None or not hasattr(adapter, 'historical_data') or not _speaks_symbols(adapter):
        raise ProviderUnavailable('Fyers login required — no symbol-based data provider is available.')
    return adapter


def _contexts() -> tuple:
    """Provider flags for this request, most specific first.

    The OI Profile page's indicator popups call these same endpoints, so a
    request from it reads OI_PROFILE_INDICATORS_DATA_PROVIDER, then the
    page-wide OI_PROFILE_DATA_PROVIDER, before MULTICHART_DATA_PROVIDER.
    Kite is skipped wherever it is named: these routes need a broker that
    takes symbol strings.
    """
    try:
        from flask import has_request_context, request
        if has_request_context():
            ref_path = (request.referrer or '').split('?', 1)[0].rstrip('/')
            if ref_path.endswith('/oi-profile'):
                return ('oi_profile_indicators', 'oi_profile', 'multichart')
    except Exception:
        pass
    return ('multichart',)


_KITE_INDEX_TOKENS = {
    'NSE:NIFTY50-INDEX': 256265,
    'NSE:NIFTYBANK-INDEX': 260105,
    'BSE:SENSEX-INDEX': 265,
}


class _NoFallback:
    """Stands in for the Fyers adapter when none is logged in."""

    def historical_data(self, *a, **kw):
        raise ProviderUnavailable('Fyers login required - no symbol-based data provider is available.')


class ZerodhaFirstHistory:
    """historical_data(fyers_symbol, ...) read from Zerodha, then from Fyers.

    The live CPR and ST+BB+RSI algos address the index by Fyers symbol. Kite
    wants a token, so the three indices are mapped here; anything Kite cannot
    answer (unmapped symbol, no history add-on, dead token, empty reply) goes
    to the Fyers adapter exactly as before.
    """

    def __init__(self, fyers_adapter: Any):
        self._fyers = fyers_adapter

    def __getattr__(self, name):
        return getattr(self._fyers, name)

    def historical_data(self, symbol, from_date, to_date, interval, **kw):
        rows = self._from_kite(symbol, from_date, to_date, interval)
        if rows:
            return rows
        try:
            rows = self._fyers.historical_data(symbol, from_date, to_date, interval, **kw)
        except Exception as exc:
            logger.warning(f'Fyers history failed for {symbol} {interval} - trying ICICI: {exc}')
            rows = None
        if rows:
            return rows
        try:
            from trading_app.service.provider_logic import get_icici_adapter
            icici = get_icici_adapter()
            if icici is not None:
                return icici.historical_data(symbol, from_date, to_date, interval, **kw)
        except Exception as exc:
            logger.warning(f'ICICI history failed for {symbol} {interval}: {exc}')
        return rows or []

    @staticmethod
    def _from_kite(symbol, from_date, to_date, interval):
        token = _KITE_INDEX_TOKENS.get(symbol)
        if token is None:
            return None
        try:
            from trading_app.service.provider_logic import get_kite, _kite_serves_history
            kite = get_kite(instance=1)
            if kite is None or not _kite_serves_history(kite):
                logger.warning(f'Zerodha history unavailable for {symbol} {interval} '
                               f"({'no BROKER_1 session' if kite is None else 'history probe refused'}) - using Fyers")
                return None
            # Kite refuses a minute request spanning more than ~60 days, so a deep
            # backfill (the backtest's head gap) is read a window at a time.
            rows = []
            if interval == 'minute':
                lo, hi = date.fromisoformat(str(from_date)[:10]), date.fromisoformat(str(to_date)[:10])
                while lo <= hi:
                    end = min(lo + timedelta(days=55), hi)
                    rows += kite.historical_data(token, f'{lo:%Y-%m-%d} 00:00:00',
                                                 f'{end:%Y-%m-%d} 23:59:59', interval) or []
                    lo = end + timedelta(days=1)
            else:
                rows = kite.historical_data(token, f'{from_date} 00:00:00', f'{to_date} 23:59:59', interval)
            out = []
            for r in rows or []:
                d = r.get('date')
                if getattr(d, 'tzinfo', None) is not None:
                    d = d.replace(tzinfo=None)
                out.append({**r, 'date': d})
            return out
        except Exception as exc:
            logger.warning(f'Zerodha history failed for {symbol} {interval} - using Fyers: {exc}')
            return None


_BROKER_ALIASES = {'ICICI': 'ICICI', 'BREEZE': 'ICICI', 'ICICIDIRECT': 'ICICI',
                   'FYERS': 'FYERS', 'KITE': 'KITE', 'ZERODHA': 'KITE'}
_DEFAULT_ALGO_CHAIN = ('FYERS', 'KITE', 'ICICI')


def algo_chain(user: str, context: str) -> List[str]:
    """The brokers ``{CONTEXT}_DATA_PROVIDER`` names, in order, then DATA_PROVIDER's.

    Read on every call, so a flag edit needs no restart. Fyers → Kite → ICICI
    when neither flag names anything usable.
    """
    from trading_app.app.utils.user_env import UserEnvManager
    chain: List[str] = []
    for name in (f'{context.upper()}_DATA_PROVIDER', 'DATA_PROVIDER'):
        raw = UserEnvManager.get_user_var(user, name, '') or ''
        for tok in raw.split('#', 1)[0].replace(',', ' ').split():
            b = _BROKER_ALIASES.get(tok.upper())
            if b and b not in chain:
                chain.append(b)
    return chain or list(_DEFAULT_ALGO_CHAIN)


class FlagChainHistory:
    """historical_data(fyers_symbol, ...) read broker by broker, in the algo's flag order.

    The live algo's own ``ALGO_<NAME>_DATA_PROVIDER`` decides the order; a broker
    that is not logged in, refuses, or answers empty hands the call to the next
    one. Kite serves only the three mapped indices (it needs a token); anything
    else falls through it. Every other attribute (future_symbol lookups and the
    like) goes to the first symbol-speaking broker in the chain.
    """

    def __init__(self, user: str, context: str):
        self.user, self.context = user, context

    def _adapter(self, broker: str) -> Any:
        from trading_app.service import provider_logic as pl
        if broker == 'FYERS':
            return pl._get_fyers_adapter(self.user)
        if broker == 'ICICI':
            return pl._get_icici_adapter(self.user)
        return None

    def __getattr__(self, name):
        if name.startswith('__'):
            raise AttributeError(name)
        for b in algo_chain(self.user, self.context):
            ad = self._adapter(b)
            if ad is not None:
                return getattr(ad, name)
        raise ProviderUnavailable('Fyers or ICICI login required - no symbol-based data provider is available.')

    def _fyers_lane(self) -> int:
        """The Fyers queue this algo's candles wait in. The Simple Trader chassis (ST1-7 and the portfolio
        tabs, 'algo_st<n>'), Overnight Momentum ('algo_ovn') and 1-Min Scalping ('algo_scp') go first. Until
        2026-12-16 it shared the charts' lane: on 8 Dec, with that lane full at 10:18, Simple Trader 1 bought at 10:19:03 what Simple Trader 3 had bought at 10:18:02.
        Stock Option ('algo_so') stays with the charts: one read per stock could use up the algos' share."""
        from trading_app.service.fyers_data_service import PRIORITY_CHART, PRIORITY_CRITICAL
        return PRIORITY_CRITICAL if str(self.context).startswith(('algo_st', 'algo_ovn', 'algo_scp')) else PRIORITY_CHART

    def historical_data(self, symbol, from_date, to_date, interval, priority=None, **kw):
        """`priority` overrides the Fyers lane: a page replaying an algo's feed must not queue as the algo."""
        lane = self._fyers_lane() if priority is None else priority
        tried = []
        for b in algo_chain(self.user, self.context):
            try:
                if b == 'KITE':
                    rows = ZerodhaFirstHistory._from_kite(symbol, from_date, to_date, interval)
                else:
                    ad = self._adapter(b)
                    extra = dict(kw, priority=lane) if b == 'FYERS' else kw
                    rows = ad.historical_data(symbol, from_date, to_date, interval, **extra) if ad else None
            except Exception as exc:
                logger.warning(f'[{self.context}] {b} history failed for {symbol} {interval}: {exc}')
                rows = None
            if rows:
                if tried:
                    logger.info(f'[{self.context}] {symbol} {interval} served by {b} '
                                f'({", ".join(tried)} had nothing)')
                return rows
            tried.append(b)
        return []


def algo_provider(context: Optional[str] = None, user: Optional[str] = None) -> Any:
    """What the live Simple Trader algos read candles from.

    With a ``context`` (e.g. 'algo_st1', 'algo_st4') the order is that algo's own
    ``{CONTEXT}_DATA_PROVIDER`` flag — see FlagChainHistory. Without one (the
    /cpr-logic sheet, the option pricer) it is the old fixed order: Zerodha
    first, Fyers if that fails, then ICICI."""
    if context:
        return FlagChainHistory(user or 'Mine', context)
    try:
        fyers = provider()
    except ProviderUnavailable as exc:
        # No Fyers login must not take Zerodha down with it: Kite serves the
        # three indices on its own, so the algos keep their candles.
        logger.warning(f'[algo_provider] {exc} - reading Zerodha only')
        fyers = _NoFallback()
    return ZerodhaFirstHistory(fyers)


def _kite_first() -> bool:
    """MULTICHART_KITE_FIRST (default true): read the index bars from Zerodha first.

    Fyers' Standard plan is capped at 5,000 requests/day and a throttled call
    sleeps through up to five retries, so a Fyers-only feed goes quiet (or is
    rebuilt as flat synthetic bars) while the OI Profile's own history, which
    already comes from Kite, keeps going — the two disagree and the live chart
    stops following the tape. Kite-first keeps them on one tape; anything Kite
    cannot answer (a stock, the 2-minute bar, a refused probe) still goes to
    Fyers exactly as before.
    """
    try:
        from trading_app.app.utils.user_env import UserEnvManager
        v = (UserEnvManager.get_user_var('Mine', 'MULTICHART_KITE_FIRST', 'true') or 'true')
        return v.split('#')[0].strip().lower() not in ('0', 'false', 'no', 'off')
    except Exception:
        return True


def _history_adapter(adapter: Any) -> Any:
    """The adapter the SPOT bars are read through (see _kite_first)."""
    return ZerodhaFirstHistory(adapter) if _kite_first() else adapter


def _speaks_symbols(adapter: Any) -> bool:
    """Fyers and ICICI take 'NSE:SBIN-EQ'; Kite wants a numeric token."""
    name = adapter.__class__.__name__
    return 'Fyers' in name or 'Icici' in name or hasattr(adapter, 'fyers')


# ── symbols ──────────────────────────────────────────────────────────────

def resolve_symbol(symbol: str) -> str:
    """Display root ('NIFTY', 'RELIANCE') -> Fyers symbol string."""
    sym = (symbol or '').strip().upper()
    if not _SYMBOL_RE.match(sym):
        raise BadRequest(f'Invalid symbol: {symbol!r}')
    return INDEX_SYMBOLS.get(sym) or f'NSE:{sym}-EQ'


_symbols_cache: Dict[str, Any] = {'data': None, 'ts': 0.0}
_symbols_lock = threading.Lock()
_SYMBOLS_TTL = 3600.0


def symbols() -> List[Dict[str, str]]:
    """Indices first, then every NSE stock with a futures contract, sorted.

    The stock list comes from the 3-day file cache in stock_list_store (the
    Fyers NSE_FO symbol master behind it), so this costs one master download
    every few days and nothing per page load.
    """
    now = _time.time()
    with _symbols_lock:
        if _symbols_cache['data'] and now - _symbols_cache['ts'] < _SYMBOLS_TTL:
            return _symbols_cache['data']

    from trading_app.filters.stock_list_store import get_fo_stocks
    stocks = get_fo_stocks(provider())
    result = [{'symbol': s, 'kind': 'INDEX'} for s in INDICES] + \
             [{'symbol': s, 'kind': 'FUT'} for s in sorted(stocks)]
    if stocks:
        with _symbols_lock:
            _symbols_cache['data'] = result
            _symbols_cache['ts'] = now
    return result


# ── future volume ────────────────────────────────────────────────────────
# The index carries no traded volume, so the chart's volume histogram is the
# current-expiry FUTURE's — for a stock too, so every symbol reads the same
# way. The contract resolves once per root and holds until the close.

_future_cache: Dict[str, tuple] = {}
_future_lock = threading.Lock()


def future_symbol(adapter: Any, root: str) -> Optional[str]:
    now = _time.time()
    with _future_lock:
        hit = _future_cache.get(root)
        if hit and hit[1] > now:
            return hit[0]
    try:
        sym = adapter.find_future_symbol(root)
    except Exception as e:                      # a root with no listed future, or a master hiccup
        logger.warning(f"[Multichart] future for {root} unresolved: {e}")
        sym = None
    close = datetime.now().replace(hour=15, minute=30, second=0, microsecond=0).timestamp()
    expires = close if now < close else now + 18 * 3600
    with _future_lock:
        _future_cache[root] = (sym, expires)
    return sym


def _volume_rows(bars: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [{'time': b['time'], 'volume': b['volume']} for b in bars]


def _future_volume(adapter: Any, root: str, start: str, end: str, interval: str,
                   cache_ttl: float) -> tuple:
    """(future_symbol, [{time, volume}]) — never raises; empty when unavailable."""
    sym = future_symbol(adapter, root)
    if not sym:
        return None, []
    try:
        raw = adapter.historical_data(sym, start, end, interval, use_cache=True,
                                      cache_ttl=cache_ttl, allow_synthetic=False)
    except Exception as e:
        logger.warning(f"[Multichart] future volume {sym} {interval} failed: {e}")
        return sym, []
    return sym, _volume_rows(_to_bars(raw, intraday=interval != 'day'))


# ── candles ──────────────────────────────────────────────────────────────

def _to_bars(raw: List[Dict[str, Any]], intraday: bool) -> List[Dict[str, Any]]:
    """Adapter rows -> chart bars on the fake-IST grid, session bars only."""
    bars = []
    for c in raw or []:
        if any(c.get(k) is None for k in ('open', 'high', 'low', 'close')):
            continue
        stamp = c['date']
        if intraday:
            mins = stamp.hour * 60 + stamp.minute
            if mins < _SESSION_OPEN_MIN or mins >= _SESSION_CLOSE_MIN:
                continue
        t = int(stamp.timestamp()) + IST_OFFSET
        # Fyers stamps a daily bar at midnight UTC — 05:30 on this grid. The
        # page builds today's daily bar from the minute feed at 00:00, and the
        # crosshair label drops the clock only for a bar exactly on midnight,
        # so daily bars are pinned there whichever broker served them.
        if not intraday:
            t -= t % 86400
        bar = {
            'time': t,
            'open': c['open'], 'high': c['high'], 'low': c['low'], 'close': c['close'],
            'volume': c.get('volume') or 0,
        }
        if c.get('synthetic'):
            bar['synthetic'] = True
        bars.append(bar)
    return bars


def _daily_rows(raw: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [
        {'date': c['date'].strftime('%Y-%m-%d'),
         'o': c['open'], 'h': c['high'], 'l': c['low'], 'c': c['close']}
        for c in raw or []
        if not any(c.get(k) is None for k in ('open', 'high', 'low', 'close'))
    ]


def _fetch_error(adapter: Any) -> Optional[str]:
    # Thread-local on the adapter: must be read on the thread that fetched.
    try:
        return adapter.last_history_error()
    except Exception:
        return None


SOURCES = ('spot', 'future')

# root -> (spot symbol, expiry timestamp). Same shape and lifetime as
# _future_cache: the symbol master only changes between sessions.
_spot_cache: Dict[str, tuple] = {}
_spot_lock = threading.Lock()


def spot_symbol(adapter: Any, root: str) -> str:
    """The cash symbol for a root, from the symbol master.

    `resolve_symbol` assumes every non-index root is an equity and builds
    'NSE:<ROOT>-EQ'. That is wrong for the index roots the F&O list carries:
    NIFTYFPI has futures and options but no '-EQ' row at all, and its cash
    symbol is 'NSE:NIFTYFPI150-INDEX' — the index's name is not its F&O root.
    Asking for 'NSE:NIFTYFPI-EQ' returns nothing, which is a blank chart with
    no error to explain it.

    So: an '-EQ' row wins, then an '-INDEX' row whose body is the root or
    uniquely starts with it, and only then the old guess. The five roots in
    INDEX_SYMBOLS never reach here.
    """
    root = (root or '').strip().upper()
    now = _time.time()
    with _spot_lock:
        hit = _spot_cache.get(root)
        if hit and hit[1] > now:
            return hit[0]

    guess = f'NSE:{root}-EQ'
    resolved = guess
    try:
        rows = adapter.instruments('NSE') or []
        equities, indices = set(), []
        for inst in rows:
            ts = (inst.get('tradingsymbol') or '').strip().upper()
            if ts == f'{root}-EQ':
                equities.add(ts)
            elif ts.endswith('-INDEX'):
                body = ts[:-len('-INDEX')]
                if body == root:
                    indices.insert(0, ts)          # exact: nothing beats it
                elif body.startswith(root):
                    indices.append(ts)
        if equities:
            resolved = guess
        elif indices and (indices[0][:-len('-INDEX')] == root or len(indices) == 1):
            # An exact body, or exactly one root-prefixed index. Two or more
            # prefix matches is a guess, and a chart on the wrong index is
            # worse than a chart on nothing.
            resolved = f'NSE:{indices[0]}'
    except Exception as e:                          # a master hiccup must not blank the page
        logger.warning(f"[Multichart] spot lookup for {root} failed: {e}")
        return guess

    if resolved != guess:
        logger.info(f"[Multichart] {root} resolved to {resolved} (not an equity)")
    close = datetime.now().replace(hour=15, minute=30, second=0, microsecond=0).timestamp()
    with _spot_lock:
        _spot_cache[root] = (resolved, close if now < close else now + 18 * 3600)
    return resolved


def chart_symbol(adapter: Any, symbol: str, source: str) -> tuple:
    """(symbol to chart, the source actually used).

    `source='future'` charts the CURRENT-EXPIRY future instead of the index or
    the cash stock — the contract the orders go to, so the levels a profile or
    a pivot puts on the screen are the ones being traded rather than the spot
    ones the basis sits above. A root with no listed future (or a symbol master
    that will not answer) falls back to spot and says so in the response; the
    page must not be left with an empty chart because a contract could not be
    resolved.
    """
    if source not in SOURCES:
        raise BadRequest(f'source must be one of {SOURCES}, got {source!r}')
    root = symbol.strip().upper()
    spot = resolve_symbol(symbol)
    if spot.endswith('-EQ'):
        spot = spot_symbol(adapter, root)      # an index root is not an equity
    if source != 'future':
        return spot, 'spot'
    fut = future_symbol(adapter, root)
    return (fut, 'future') if fut else (spot, 'spot')


# ── bounded, single-flight broker fetches ────────────────────────────────

CANDLES_DEADLINE = 20.0   # seconds a history read waits for the broker
LIVE_DEADLINE = 6.0       # the 2 s poll's wait before it serves the last good bars
CANDLES_TTL = 20.0        # a finished answer is reused this long (day bars: x15)

_live_pool = ThreadPoolExecutor(max_workers=6, thread_name_prefix='mc-live')
_aux_pool = ThreadPoolExecutor(max_workers=6, thread_name_prefix='mc-aux')
_flight_lock = threading.Lock()
_flight: Dict[tuple, Dict[str, Any]] = {}   # key -> {'resp', 'at', 'future'}


def _flight_done(key: tuple, fut: Any) -> None:
    try:
        resp = fut.result()
    except Exception:
        resp = None
    with _flight_lock:
        st = _flight.setdefault(key, {})
        if st.get('future') is fut:
            st['future'] = None
        if resp is not None:
            st['resp'] = resp
            st['at'] = _time.monotonic()


def _flight_last(key: tuple) -> Optional[Dict[str, Any]]:
    with _flight_lock:
        return (_flight.get(key) or {}).get('resp')


def _bounded(key: tuple, fn, deadline: float, ttl: float = 0.0):
    """Run ``fn`` on a worker with one fetch per ``key`` in flight.

    Returns ``(result, timed_out)``. ``ttl`` > 0 reuses a finished answer that
    young without a broker call. On timeout the fetch keeps running and files
    its answer for the next caller; ``result`` is None. Exceptions from ``fn``
    propagate to the caller.

    Fyers answers a rate-limited history call by sleeping 1-6 s and retrying up
    to five times per call, so an unbounded request could sit for a minute and
    a half — and a client that retried only added to the queue behind it.
    """
    now = _time.monotonic()
    with _flight_lock:
        st = _flight.setdefault(key, {})
        if ttl and st.get('resp') is not None and now - st.get('at', 0.0) < ttl:
            return st['resp'], False
        fut = st.get('future')
        started = fut is None or fut.done()
        if started:
            fut = _live_pool.submit(fn)
            st['future'] = fut
    if started:
        # Outside the lock: a future that is already done runs the callback
        # inline, and the callback takes the same (non-reentrant) lock.
        fut.add_done_callback(lambda f, k=key: _flight_done(k, f))
    try:
        return fut.result(timeout=deadline), False
    except FuturesTimeout:
        return None, True


def candles(symbol: str, interval: str, daily_from: Optional[str] = None,
            source: str = 'spot') -> Dict[str, Any]:
    """History for one pane plus the daily bars its CPR anchors on.

    `daily_from` (YYYY-MM-DD) widens the daily rows back to that date: the
    Replay page pivots on whatever day it is playing, so its previous day /
    week has to be inside the set for any as-of date it offers, not just
    the last DAILY_LOOKBACK_DAYS. Multichart and the OI Profile main chart
    leave it unset.

    The broker read is bounded (CANDLES_DEADLINE) and shared: a slow Fyers
    answers with the last good set marked ``stale`` — or, with nothing yet,
    an empty one carrying the reason — while the fetch finishes in the
    background and the next call is served from it.
    """
    if interval not in INTERVALS:
        raise BadRequest(f'Unsupported interval: {interval!r}')
    adapter = provider()      # resolved on the request thread, for its session
    key = ('candles', symbol.upper(), interval, daily_from, source)
    ttl = CANDLES_TTL * (15 if interval == 'day' else 1)
    try:
        resp, timed_out = _bounded(
            key, lambda: _candles_fetch(adapter, symbol, interval, daily_from, source),
            CANDLES_DEADLINE, ttl)
    except (BadRequest, ProviderUnavailable):
        raise
    except Exception as exc:
        last = _flight_last(key)
        if last and last.get('candles'):
            return dict(last, stale=True, fetch_error=f'fetch failed: {exc}')
        raise
    if not timed_out:
        return resp
    why = f'broker slow (>{CANDLES_DEADLINE:g}s) — retry in a moment'
    last = _flight_last(key)
    if last and last.get('candles'):
        return dict(last, stale=True, fetch_error=why)
    return {
        'success': True, 'symbol': symbol.upper(), 'source_requested': source,
        'interval': interval, 'seconds': INTERVALS[interval][1], 'candles': [],
        'daily': [], 'future_volume': [], 'fetch_error': why, 'stale': True,
    }


def _candles_fetch(adapter: Any, symbol: str, interval: str, daily_from: Optional[str],
                   source: str) -> Dict[str, Any]:
    """History for one pane plus the daily bars its CPR anchors on.

    `daily_from` (YYYY-MM-DD) widens the daily rows back to that date: the
    Replay page pivots on whatever day it is playing, so its previous day /
    week has to be inside the set for any as-of date it offers, not just
    the last DAILY_LOOKBACK_DAYS. Multichart and the OI Profile main chart
    leave it unset.
    """
    fy_symbol, used = chart_symbol(adapter, symbol, source)
    lookback, _secs = INTERVALS[interval]

    today = date.today()
    daily_start = today - timedelta(days=DAILY_LOOKBACK_DAYS)
    if daily_from:
        try:
            wanted = date.fromisoformat(daily_from)
        except ValueError:
            raise BadRequest(f'daily_from must be YYYY-MM-DD, got {daily_from!r}')
        if wanted < daily_start:
            daily_start = wanted
    start = today - timedelta(days=lookback)
    if interval == 'day' and daily_start < start:
        start = daily_start          # the daily pane's own bars are the daily rows
    # The future's volume is independent of the spot bars, so it goes out at
    # the same time instead of queueing behind them (two serial Fyers calls,
    # each able to wait out its own rate-limit retries, were most of a 90 s
    # response). When the chart IS the future it needs no second call at all.
    vol_future = None
    if used != 'future':
        vol_future = _aux_pool.submit(_future_volume, adapter, symbol.upper(), start.isoformat(),
                                      today.isoformat(), interval, HISTORY_CACHE_TTL)
    hist = _history_adapter(adapter)
    raw = hist.historical_data(
        fy_symbol, start.isoformat(), today.isoformat(), interval,
        use_cache=True, cache_ttl=HISTORY_CACHE_TTL, allow_synthetic=True,
    )
    fetch_error = _fetch_error(adapter) if not raw else None

    daily_raw = hist.historical_data(
        fy_symbol, daily_start.isoformat(),
        today.isoformat(), 'day', use_cache=True, cache_ttl=300.0,
    ) if interval != 'day' else raw

    bars = _to_bars(raw, intraday=interval != 'day')
    if used == 'future':
        fut_symbol, fut_volume = fy_symbol, _volume_rows(bars)
    else:
        fut_symbol, fut_volume = vol_future.result()

    return {
        'success': True,
        'symbol': symbol.upper(),
        'fy_symbol': fy_symbol,
        'source': used,
        'source_requested': source,
        'interval': interval,
        'seconds': INTERVALS[interval][1],
        'candles': bars,
        'daily': _daily_rows(daily_raw),
        'future_symbol': fut_symbol,
        'future_volume': fut_volume,
        'fetch_error': fetch_error,
    }


def _live_fetch(adapter: Any, symbol: str, source: str) -> Dict[str, Any]:
    """Today's 1-minute bars — the page's poll target.

    Every pane re-buckets these into its own timeframe client-side (all NSE
    intraday buckets anchor on 09:15, so the aggregation is exact), which is
    what keeps four live charts at two broker requests per tick — the spot
    bars and the future's, for the volume histogram.
    """
    fy_symbol, used = chart_symbol(adapter, symbol, source)
    today = date.today().isoformat()
    raw = _history_adapter(adapter).historical_data(
        fy_symbol, today, today, 'minute',
        use_cache=True, cache_ttl=LIVE_CACHE_TTL, allow_synthetic=True,
    )
    bars = _to_bars(raw, intraday=True)
    if used == 'future':
        fut_symbol, fut_volume = fy_symbol, _volume_rows(bars)
    else:
        fut_symbol, fut_volume = _future_volume(adapter, symbol.upper(), today, today, 'minute', LIVE_CACHE_TTL)
    return {
        'success': True,
        'symbol': symbol.upper(),
        'fy_symbol': fy_symbol,
        'source': used,
        'source_requested': source,
        'candles': bars,
        'future_symbol': fut_symbol,
        'future_volume': fut_volume,
        'ltp': bars[-1]['close'] if bars else None,
        'market_open': market_open(),
        'fetch_error': _fetch_error(adapter) if not raw else None,
        'ts': int(datetime.now().timestamp()),
    }


def live(symbol: str, source: str = 'spot') -> Dict[str, Any]:
    """Today's 1-minute bars — the page's poll target.

    The broker fetch is bounded (LIVE_DEADLINE) and single-flight per
    (symbol, source) — see ``_bounded``. A poll that cannot get a fresh answer
    in time serves the last good bars (``stale: true``).
    """
    adapter = provider()      # resolved on the request thread, for its session
    key = ('live', symbol.upper(), source)
    try:
        resp, timed_out = _bounded(key, lambda: _live_fetch(adapter, symbol, source), LIVE_DEADLINE)
    except (BadRequest, ProviderUnavailable):
        raise
    except Exception as exc:
        last = _flight_last(key)
        if last and last.get('candles'):
            return dict(last, stale=True, fetch_error=f'fetch failed: {exc}')
        raise
    if not timed_out:
        return resp
    why = f'broker slow (>{LIVE_DEADLINE:g}s) — showing the last bars'
    last = _flight_last(key)
    if last and last.get('candles'):
        return dict(last, stale=True, fetch_error=why)
    return {
        'success': True, 'symbol': symbol.upper(), 'source_requested': source,
        'candles': [], 'future_volume': [], 'ltp': None, 'market_open': market_open(),
        'fetch_error': why, 'stale': True, 'ts': int(datetime.now().timestamp()),
    }


_mh_cache: Dict[str, Any] = {'value': None, 'ts': 0.0}


def market_open() -> bool:
    """is_market_hours() & is_trading_day(), 60-second TTL."""
    now = _time.time()
    if _mh_cache['value'] is not None and now - _mh_cache['ts'] < 60:
        return _mh_cache['value']
    value = bool(is_market_hours() and is_trading_day())
    _mh_cache.update(value=value, ts=now)
    return value
