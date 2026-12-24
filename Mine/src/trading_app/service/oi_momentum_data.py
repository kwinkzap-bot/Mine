"""Data for the OI + Premium Momentum backtest (Backtest/oi_momentum_engine.py).

A session needs twelve option contract-days: the five strikes around ATM, both rights (the premium
and OI readings), plus the previous session of the two traded contracts (ATR / SuperTrend run-in and
the previous-day high/low). They come from Breeze's 1-minute option bars, which carry volume and
open interest, disk-cached per settled session (icici_data_service.historical_option_minutes).

A cold year is ~3,000 requests out of Breeze's shared ~5,000 a day, so one run spends at most
`request_budget()` of them, newest sessions first; a session still missing a contract is left out
and counted, and the next run carries on from the cache. NIFTY and India VIX minutes are read from
the local 1-minute store (`fyers_NIFTY`, `fyers_INDIAVIX`) — no request.

Breeze serves no contract that is still listed, so the sessions of the running weekly (today included)
are read from Kite's 1-minute bars with OI (`oi=1`), Fyers' (`oi_flag`) when Kite has none — memory-cached
for the process, re-read after `LISTED_TTL` while the session is still trading. Without either login they
are counted as `running`.
"""
from __future__ import annotations

import math
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from typing import Any, Callable, Dict, List, Optional, Tuple

from trading_app.app.utils.logger import logger
from trading_app.Backtest.oi_momentum_engine import DayData

STEP = 100
WIDTH = 2              # strikes each side of ATM
_WORKERS = 4


def in_market(now: Optional[datetime] = None) -> bool:
    from zoneinfo import ZoneInfo
    now = now or datetime.now(ZoneInfo('Asia/Kolkata'))
    hm = now.hour * 60 + now.minute
    return now.weekday() < 5 and 9 * 60 <= hm < 15 * 60 + 45


def request_budget() -> int:
    """Breeze requests one run may spend: the quota is shared with the live algos."""
    return 300 if in_market() else 2500


def _store_minutes(symbol: str, first: date, last: date) -> Dict[str, Dict[str, Dict[str, Any]]]:
    """`symbol`'s stored 1-minute bars by session → HH:MM → bar (09:15-15:29)."""
    import pandas as pd
    from trading_app.Backtest import minute_candle_store as store
    key = store._cache_key('fyers', symbol)
    entry = store._mem.get(key) or store._load_disk(key)
    out: Dict[str, Dict[str, Dict[str, Any]]] = {}
    if not entry or entry['df'].empty:
        return out
    m = entry['df']
    m = m[(m.index >= pd.Timestamp(first)) & (m.index < pd.Timestamp(last) + pd.Timedelta(days=1))]
    mins = m.index.hour * 60 + m.index.minute
    m = m[(mins >= 9 * 60 + 15) & (mins < 15 * 60 + 30)]
    for ts, o, h, l, c in zip(m.index, m['open'], m['high'], m['low'], m['close']):
        out.setdefault(ts.strftime('%Y-%m-%d'), {})[ts.strftime('%H:%M')] = {
            'time': ts.strftime('%H:%M'), 'open': float(o), 'high': float(h), 'low': float(l), 'close': float(c)}
    return out


_FYERS_SYMBOL = {'NIFTY': 'NSE:NIFTY50-INDEX', 'INDIAVIX': 'NSE:INDIAVIX-INDEX', 'SENSEX': 'BSE:SENSEX-INDEX'}


def _top_up(symbol: str, last: date) -> None:
    """Fetch `symbol`'s stored minutes up to `last` when the store stops short of it.

    The store is only extended by whoever reads it through `get_minute_history`; nothing else asks
    for INDIAVIX, so its file stopped at 27 Nov 12:17 and every later session read "no VIX" (the
    Option Chart popup's 404 for 1-3 Dec). Only the missing tail is requested."""
    from trading_app.Backtest import minute_candle_store as store
    key = store._cache_key('fyers', symbol)
    entry = store._mem.get(key) or store._load_disk(key)
    last = min(last, date.today())
    if entry is not None and not entry['df'].empty and entry['df'].index[-1].date() >= last:
        if last < date.today() or entry['df'].index[-1].hour * 60 + entry['df'].index[-1].minute >= 15 * 60 + 29:
            return
    try:
        from trading_app.service.multichart_service import ZerodhaFirstHistory
        from trading_app.service.provider_logic import get_fyers_adapter
        fyers = get_fyers_adapter()
        if fyers is None:
            return
        first = entry['df'].index[-1].date() if entry is not None and not entry['df'].empty else last - timedelta(days=10)
        chain = ZerodhaFirstHistory(fyers)

        class _Tail:            # the store asks by `instrument_token=`; the chain takes the symbol
            def historical_data(self, instrument_token, from_date, to_date, interval, **kw):
                return chain.historical_data(instrument_token, from_date, to_date, interval, **kw)

        store.get_minute_history(_Tail(), _FYERS_SYMBOL[symbol], symbol,
                                 first.isoformat(), last.isoformat(), provider_tag='fyers')
    except Exception as e:      # noqa: BLE001 — the run reads what the store has
        logger.warning('[OI MOM] %s minutes not topped up: %s', symbol, e)


def _vix_filled(raw: Dict[str, Dict[str, Any]]) -> Dict[str, float]:
    """HH:MM → VIX close, carried forward over minutes the store skipped."""
    out: Dict[str, float] = {}
    last = None
    for m in range(9 * 60 + 15, 15 * 60 + 30):
        k = f'{m // 60:02d}:{m % 60:02d}'
        if k in raw:
            last = raw[k]['close']
        if last is not None:
            out[k] = last
    return out


def _clean(raw: List[Dict[str, Any]], day: date) -> List[Dict[str, Any]]:
    """Breeze bars → the engine's 1-minute rows (session only, sorted, OI kept)."""
    rows = []
    for b in raw or []:
        stamp = b.get('date')
        if stamp is None or any(b.get(k) is None for k in ('open', 'high', 'low', 'close')):
            continue
        if hasattr(stamp, 'date') and stamp.date() != day:
            continue
        mins = stamp.hour * 60 + stamp.minute
        if mins < 9 * 60 + 15 or mins >= 15 * 60 + 30:
            continue
        rows.append({'time': f'{stamp.hour:02d}:{stamp.minute:02d}', 'open': float(b['open']),
                     'high': float(b['high']), 'low': float(b['low']), 'close': float(b['close']),
                     'volume': float(b.get('volume') or 0), 'oi': float(b.get('oi') or 0)})
    rows.sort(key=lambda r: r['time'])
    return rows


LISTED_TTL = 60.0
_listed_cache: Dict[Tuple, Tuple[float, List[Dict[str, Any]]]] = {}
_listed_lock = threading.Lock()
_kite_pace = threading.Lock()
_kite_last = [0.0]


def _listed_raw(expiry: date, strike: int, side: str, day: date, symbol: str = 'NIFTY', exchange: str = 'NFO') -> List[Dict[str, Any]]:
    """1-minute bars WITH OI of an index option still listed: Kite, then Fyers. [] when neither serves it."""
    import time as _t
    from trading_app.service import cpr_option_service as cos
    try:
        from trading_app.service.provider_logic import get_kite, _kite_serves_history
        kite = get_kite(instance=1)
        if kite is not None and _kite_serves_history(kite):
            hit = cos._kite_nfo.get(exchange)
            if not hit or _t.time() - hit[0] > 6 * 3600:
                hit = (_t.time(), kite.instruments(exchange))
                cos._kite_nfo[exchange] = hit
            token = next((i['instrument_token'] for i in hit[1]
                          if i.get('instrument_type') == side and i.get('expiry') == expiry
                          and str(i.get('name') or '').strip().upper() == symbol
                          and abs(float(i.get('strike', -1)) - strike) < 0.5), None)
            if token:
                with _kite_pace:               # Kite allows ~3 history requests a second; the loader runs 4 threads
                    wait = _kite_last[0] + 0.4 - _t.time()
                    if wait > 0:
                        _t.sleep(wait)
                    _kite_last[0] = _t.time()
                raw = kite.historical_data(token, f'{day.isoformat()} 09:00:00', f'{day.isoformat()} 15:35:00',
                                           'minute', oi=True)
                if raw:
                    return raw
    except Exception as e:      # noqa: BLE001 — try Fyers
        logger.warning('[OI MOM] Kite %s %s%s %s: %s', expiry, strike, side, day, e)
    try:
        from trading_app.service.provider_logic import get_fyers_adapter
        fy = get_fyers_adapter()
        if fy is None:
            return []
        token = None
        for inst in fy.instruments(exchange):
            if (str(inst.get('instrument_type') or '').upper() == side and inst.get('expiry') == expiry
                    and abs(float(inst.get('strike', -1)) - strike) < 0.5
                    and (str(inst.get('name') or '').strip().upper() == symbol
                         or (symbol != 'NIFTY' and re.match(symbol + r'\d', str(inst.get('tradingsymbol') or '').upper())))):
                token = inst.get('instrument_token')
                break
        if not token:
            return []
        raw = fy.historical_data(token, day.isoformat(), day.isoformat(), 'minute', oi=True, use_cache=False)
        out = []
        for b in raw or []:
            stamp = b.get('date')
            if isinstance(stamp, str):
                stamp = datetime.fromisoformat(stamp.replace('Z', ''))
            if getattr(stamp, 'tzinfo', None):
                stamp = stamp.replace(tzinfo=None)
            out.append({**b, 'date': stamp})
        return out
    except Exception as e:      # noqa: BLE001 — that contract-day is missing
        logger.warning('[OI MOM] Fyers %s %s%s %s: %s', expiry, strike, side, day, e)
        return []


def listed_minutes(expiry: date, strike: int, side: str, day: date, symbol: str = 'NIFTY', exchange: str = 'NFO') -> List[Dict[str, Any]]:
    """`_listed_raw`, memory-cached: a settled session for good, today's for `LISTED_TTL` seconds."""
    import time as _t
    key = (symbol, expiry, strike, side, day)
    settled = day < date.today() or datetime.now().hour * 60 + datetime.now().minute >= 15 * 60 + 35
    with _listed_lock:
        hit = _listed_cache.get(key)
    if hit and (hit[0] == 0 or _t.time() - hit[0] < LISTED_TTL):
        return hit[1]
    rows = _clean(_listed_raw(expiry, strike, side, day, *(() if symbol == 'NIFTY' else (symbol, exchange))), day)
    if rows:
        with _listed_lock:
            _listed_cache[key] = (0 if settled else _t.time(), rows)
    return rows


class _Fetcher:
    """Cache first; Breeze for the rest while the budget lasts."""
    symbol, exchange = 'NIFTY', 'NFO'

    def __init__(self, symbol: str, budget: int, cache_only: bool = False, exchange: str = 'NFO'):
        from trading_app.service.icici_data_service import cached_option_minutes
        self.symbol, self.exchange = symbol, exchange
        self.cached = cached_option_minutes
        self.adapter = None
        if not cache_only:
            try:
                from trading_app.service.provider_logic import get_icici_adapter
                self.adapter = get_icici_adapter()
            except Exception as e:      # noqa: BLE001 — cache only, then
                logger.warning('[OI MOM] no ICICI adapter: %s', e)
        self.cache_only = cache_only
        self.budget = budget
        self.spent = 0
        self.lock = threading.Lock()

    def _where(self) -> Tuple[str, ...]:
        return () if self.symbol == 'NIFTY' else (self.symbol, self.exchange)

    def is_cached(self, expiry: date, strike: int, side: str, day: date) -> bool:
        if expiry >= date.today():
            return False
        return self.cached(self.symbol, expiry, strike, side, day) is not None

    def get(self, expiry: date, strike: int, side: str, day: date) -> Optional[List[Dict[str, Any]]]:
        """Bars, [] for "Breeze has nothing", None for "not read" (no budget / no session)."""
        if expiry >= date.today():
            # still listed: Breeze has nothing yet, Kite / Fyers do
            return None if self.cache_only else (listed_minutes(expiry, int(strike), side, day, *self._where()) or None)
        raw = self.cached(self.symbol, expiry, strike, side, day)
        if raw is None:
            if self.adapter is None or not hasattr(self.adapter, 'historical_option_minutes'):
                return None
            with self.lock:
                if self.spent >= self.budget:
                    return None
                self.spent += 1
            try:
                raw = self.adapter.historical_option_minutes(self.symbol, expiry, strike, side, day,
                                                             exchange_code=self.exchange)
            except Exception as e:      # noqa: BLE001 — that contract-day is missing
                logger.warning('[OI MOM] %s %s %s %s: %s', expiry, strike, side, day, e)
                return None
        return _clean(raw, day)


def _last_close(idx: Dict[str, Dict[str, Dict[str, Any]]], d: Optional[date]) -> Optional[float]:
    """NIFTY's close on session `d` (its last stored minute)."""
    bars = idx.get(d.isoformat()) if d else None
    return bars[max(bars)]['close'] if bars else None


def plan_day(day: date, close_0920: float, trading_days: List[date]) -> Optional[Dict[str, Any]]:
    """ATM, the five strikes, the traded CE/PE and the running weekly expiry for a session."""
    from trading_app.service import cpr_option_service as cos
    con = cos.contract('NIFTY', day, 'BUY', close_0920, trading_days)
    if not con:
        return None
    atm = int(round(close_0920 / STEP) * STEP)
    return {
        'atm': atm, 'expiry': date.fromisoformat(con['expiry']),
        'strikes': [atm + STEP * k for k in range(-WIDTH, WIDTH + 1)],
        'trade': {'CE': int(math.floor(close_0920 / STEP) * STEP),
                  'PE': int(math.ceil(close_0920 / STEP) * STEP)},
    }


def last_drawable(before: date) -> Optional[date]:
    """The latest session on/before `before` whose weekly has expired — the newest day Breeze can serve.

    The Option Chart popup opens on the page's End Date (usually today), whose weekly is still trading;
    it is pointed here instead of answering 404."""
    idx = _store_minutes('NIFTY', before - timedelta(days=40), before + timedelta(days=21))
    tdays = sorted(date.fromisoformat(d) for d in idx)
    for d in reversed([x for x in tdays if x <= before]):
        b = (idx.get(d.isoformat()) or {}).get('09:19')
        if b is None:
            continue
        plan = plan_day(d, b['close'], tdays)
        if plan and plan['expiry'] < date.today():
            return d
    return None


def load(start: date, end: date, budget: Optional[int] = None, cache_only: bool = False,
         progress: Optional[Callable[[int, int], None]] = None) -> Tuple[List[DayData], Dict[str, Any]]:
    """Every session of [start, end] whose twelve contract-days could be read, oldest first."""
    # The calendar runs three weeks past `end`: the expiry helper snaps a weekly to the sessions it
    # knows, and past the last one it asks Kite for the nearest LISTED expiry — a Nov 2025 session
    # read with a calendar ending that week was put on a Dec 2026 contract.
    if not cache_only:
        for sym in ('NIFTY', 'INDIAVIX'):
            _top_up(sym, end)
    idx = _store_minutes('NIFTY', start - timedelta(days=10), end + timedelta(days=21))
    vix = _store_minutes('INDIAVIX', start, end)
    trading_days = sorted(date.fromisoformat(d) for d in idx)
    sessions = [d for d in trading_days if start <= d <= end]
    info: Dict[str, Any] = {'sessions': len(sessions), 'loaded': 0, 'missing_data': 0, 'running': 0,
                            'no_vix': 0, 'no_index': 0, 'requests': 0, 'budget': 0, 'missing_days': []}
    fetch = _Fetcher('NIFTY', request_budget() if budget is None else budget, cache_only)
    info['budget'] = fetch.budget
    today = date.today()
    plans = []
    for d in sessions:
        bars = idx.get(d.isoformat()) or {}
        b = bars.get('09:19')
        if b is None:
            info['no_index'] += 1
            continue
        if not vix.get(d.isoformat()):
            info['no_vix'] += 1
            continue
        plan = plan_day(d, b['close'], trading_days)
        if plan is None:
            info['missing_data'] += 1
            continue
        if plan['expiry'] >= today and cache_only:
            info['running'] += 1           # still listed: read from Kite / Fyers, never from the disk cache
            continue
        pos = trading_days.index(d)
        plan['prev_day'] = trading_days[pos - 1] if pos > 0 else None
        plan['day'] = d
        plans.append(plan)

    def need(plan):
        out = [(s, k, plan['day']) for s in ('CE', 'PE') for k in plan['strikes']]
        if plan['prev_day']:
            out += [(s, plan['trade'][s], plan['prev_day']) for s in ('CE', 'PE')]
        return out

    # Days fully on disk first, then the cold ones newest first — the budget goes to recent sessions.
    warm, cold = [], []
    for plan in plans:
        (warm if all(fetch.is_cached(plan['expiry'], k, s, d) for s, k, d in need(plan)) else cold).append(plan)
    cold.sort(key=lambda p: p['day'], reverse=True)
    ordered = warm + cold
    days: List[DayData] = []
    lock = threading.Lock()
    done = [0]

    def build(plan) -> Optional[DayData]:
        chain, prev = {}, {}
        for s, k, d in need(plan):
            got = fetch.get(plan['expiry'], k, s, d)
            if d == plan['day']:
                if not got:
                    return None
                chain[(s, k)] = got
            else:
                prev[s] = got or []
        # His AFL centres the basket on CSTRIKE (parity: ATM + ATM CE − ATM PE, to the 100) — usually ATM or
        # one strike away, so one more strike a side. A contract not read leaves the parity basket short and
        # the engine skips the day under basket='parity' (the ATM basket still runs).
        from trading_app.Backtest.oi_momentum_engine import parity_center
        c = parity_center(chain, plan['atm'], STEP)
        if c is not None:
            for k in (c + STEP * j for j in range(-WIDTH, WIDTH + 1)):
                for s in ('CE', 'PE'):
                    if (s, k) not in chain:
                        got = fetch.get(plan['expiry'], k, s, plan['day'])
                        if got:
                            chain[(s, k)] = got
        ds = plan['day'].isoformat()
        return DayData(day=ds, expiry=plan['expiry'].isoformat(), atm=plan['atm'], strikes=plan['strikes'],
                       trade_strike=plan['trade'], chain=chain, prev=prev,
                       vix=_vix_filled(vix.get(ds) or {}), index=idx.get(ds) or {},
                       prev_close=_last_close(idx, plan['prev_day']))

    def job(plan):
        dd = build(plan)
        with lock:
            done[0] += 1
            if dd is None:
                info['missing_data'] += 1
                info['missing_days'].append(plan['day'].isoformat())
            else:
                days.append(dd)
            if progress:
                progress(done[0], len(ordered))

    with ThreadPoolExecutor(max_workers=_WORKERS) as pool:
        list(pool.map(job, ordered))
    days.sort(key=lambda d: d.day)
    info['loaded'] = len(days)
    info['requests'] = fetch.spent
    info['missing_days'] = sorted(info['missing_days'])[-20:]
    info['cache_only'] = fetch.adapter is None
    return days, info
