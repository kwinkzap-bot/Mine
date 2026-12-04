"""Index Contributors — which stocks moved an index, by how many points.

The /index-contributors page (one view: positive / negative contributors, the
points butterfly and the points-over-the-day chart) reads everything through
this module. It
places no order and touches no algo state.

**Weights are fitted, not downloaded.** NSE's per-stock free-float market caps
sit behind an API that refuses scripts, and the constituent CSVs on
archives.nseindia.com carry no weights. But an index is linear in its
constituents' prices between two rebalances — I(t) = Σ k_i · P_i(t) with k_i =
free-float shares × capping factor ÷ divisor — so the k_i can be read straight
off 1-minute bars: ΔI(t) = Σ k_i · ΔP_i(t), solved by non-negative least
squares over the last few settled sessions (`fit_multipliers`). On NIFTY
26-30 Oct 2026 that explains 98.8 % of the index's minute moves and puts
HDFCBANK ≈ 9.9 %, ICICIBANK ≈ 9.3 %, RELIANCE ≈ 6.9 %. A stock dropped from
the index fits ≈ 0 (WIPRO, still on a stale list then, read 0.13 %).

Then a stock's points between two moments are k_i × its price change, which
add up to the index's change up to the fit's error (`resid` on the page).
Weight % at a moment = k_i P_i ÷ Σ k P (the tables' Wt column).

Data: Zerodha Kite only (`provider_ctx`) — never Fyers or ICICI, whose budgets
the live algos use. One request per symbol for a range of days, settled days
cached on disk forever (`data/index_contrib/minutes_kite/<date>.pkl`; the
`minutes/` folder holds the Fyers bars of the page's first morning, unused).
The broker is read by four scheduler jobs, not by the page (see "backend
collector" below): quotes every 20 s, today's exact bars every 15 minutes, the
day to disk at 15:40, fits before the open. While they run a page request reads
only memory and disk; with them down (Kite logged in late, say) the page falls
back to reading Kite itself as before — today's bars at most every `TODAY_TTL`
seconds per symbol, quotes per refresh. Kite's equity minutes end at 15:14 (its indices run to 15:29), so a
settled day's stocks are flat over the last 15 minutes. Previous close: the
quote's (live) or the daily store `data/stocks/<SYM>.pkl` (historical).
"""
from __future__ import annotations

import csv
import io
import json
import logging
import os
import pickle
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date as dt_date, datetime, timedelta
from typing import Any, Callable, Dict, List, NamedTuple, Optional, Sequence

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)

ROOT = os.path.join(os.path.dirname(__file__), '..', 'data', 'index_contrib')
STOCK_DAILY_DIR = os.path.join(os.path.dirname(__file__), '..', 'data', 'stocks')

TODAY_TTL = 900          # seconds between history re-reads of today's bars, per symbol
RETRY_SECS = 60          # a failed / empty read of today is retried after this, not on every poll
CONS_TTL = 24 * 3600     # constituent lists
DAILY_TTL = 6 * 3600     # index daily closes
FIT_SESSIONS = 4         # settled sessions the weights are fitted on
NSE_ARCHIVE = 'https://archives.nseindia.com/content/indices/{}.csv'

GRID: List[str] = [f'{h:02d}:{m:02d}' for h in range(9, 16) for m in range(60)
                   if (9, 15) <= (h, m) <= (15, 29)]
_GRID_POS = {t: i for i, t in enumerate(GRID)}


class Index(NamedTuple):
    key: str
    label: str
    fyers: str
    csv: Optional[str]      # NSE archive list name; None = SENSEX (BSE)


INDICES: List[Index] = [
    Index('NIFTY', 'NIFTY', 'NSE:NIFTY50-INDEX', 'ind_nifty50list'),
    Index('BANKNIFTY', 'BANKNIFTY', 'NSE:NIFTYBANK-INDEX', 'ind_niftybanklist'),
    Index('SENSEX', 'SENSEX', 'BSE:SENSEX-INDEX', None),
    Index('FINNIFTY', 'FINNIFTY', 'NSE:FINNIFTY-INDEX', 'ind_niftyfinancelist'),
    Index('MIDCPNIFTY', 'MIDCAP', 'NSE:MIDCPNIFTY-INDEX', 'ind_niftymidcapselect_list'),
    Index('AUTO', 'AUTO', 'NSE:NIFTYAUTO-INDEX', 'ind_niftyautolist'),
    Index('CAPITALMKT', 'CAPITAL MRKT', 'NSE:NIFTYCAPITALMKT-INDEX', 'ind_niftyCapitalMarkets_list'),
    Index('CHEMICALS', 'CHEMICALS', 'NSE:NIFTYCHEMICALS-INDEX', 'ind_niftyChemicals_list'),
    Index('COMMODITIES', 'COMMODITIES', 'NSE:NIFTYCOMMODITIES-INDEX', 'ind_niftycommoditieslist'),
    Index('CONSRDURBL', 'CONSR DURBL', 'NSE:NIFTYCONSRDURBL-INDEX', 'ind_niftyconsumerdurableslist'),
    Index('CONSUMPTION', 'CONSUMPTION', 'NSE:NIFTYCONSUMPTION-INDEX', 'ind_niftyconsumptionlist'),
    Index('DEFENCE', 'DEFENCE', 'NSE:NIFTYINDDEFENCE-INDEX', 'ind_niftyindiadefence_list'),
    Index('ENERGY', 'ENERGY', 'NSE:NIFTYENERGY-INDEX', 'ind_niftyenergylist'),
    Index('FMCG', 'FMCG', 'NSE:NIFTYFMCG-INDEX', 'ind_niftyfmcglist'),
    Index('HEALTHCARE', 'HEALTHCARE', 'NSE:NIFTYHEALTHCARE-INDEX', 'ind_niftyhealthcarelist'),
    Index('INFRA', 'INFRA', 'NSE:NIFTYINFRA-INDEX', 'ind_niftyinfralist'),
    Index('IT', 'IT', 'NSE:NIFTYIT-INDEX', 'ind_niftyitlist'),
    Index('MEDIA', 'MEDIA', 'NSE:NIFTYMEDIA-INDEX', 'ind_niftymedialist'),
    Index('METAL', 'METAL', 'NSE:NIFTYMETAL-INDEX', 'ind_niftymetallist'),
    Index('OILGAS', 'OIL & GAS', 'NSE:NIFTYOILANDGAS-INDEX', 'ind_niftyoilgaslist'),
    Index('PHARMA', 'PHARMA', 'NSE:NIFTYPHARMA-INDEX', 'ind_niftypharmalist'),
    Index('PSUBANK', 'PSU BANK', 'NSE:NIFTYPSUBANK-INDEX', 'ind_niftypsubanklist'),
    Index('PVTBANK', 'PVT BANK', 'NSE:NIFTYPVTBANK-INDEX', 'ind_nifty_privatebanklist'),
    Index('REALTY', 'REALTY', 'NSE:NIFTYREALTY-INDEX', 'ind_niftyrealtylist'),
    Index('SERVICES', 'SERVICES', 'NSE:NIFTYSERVSECTOR-INDEX', 'ind_niftyservicelist'),
]
BY_KEY: Dict[str, Index] = {i.key: i for i in INDICES}

# SENSEX has no NSE list. Its members are all large caps listed on NSE too, so
# the fit runs on NIFTY 50 ∪ these and keeps what fits (`_PRUNE_PCT`): a
# candidate that is not in SENSEX fits ≈ 0 and is dropped.
SENSEX_EXTRA = ['ADANIPORTS', 'ASIANPAINT', 'AXISBANK', 'BAJAJFINSV', 'BAJFINANCE', 'BEL',
                'BHARTIARTL', 'ETERNAL', 'HCLTECH', 'HDFCBANK', 'HINDUNILVR', 'ICICIBANK',
                'INDUSINDBK', 'INFY', 'ITC', 'KOTAKBANK', 'LT', 'M&M', 'MARUTI', 'NESTLEIND',
                'NTPC', 'POWERGRID', 'RELIANCE', 'SBIN', 'SUNPHARMA', 'TATASTEEL', 'TCS',
                'TECHM', 'TITAN', 'TMPV', 'TRENT', 'ULTRACEMCO', 'ADANIENT']
_PRUNE_PCT = 0.1   # % weight under which an UNLISTED candidate is dropped (SENSEX only)


class BadRequest(ValueError):
    """Caller error — the route answers 400."""


class ProviderUnavailable(Exception):
    """No symbol-speaking data provider is logged in."""


# ── small helpers ─────────────────────────────────────────────────────────

def _atomic_dump(path: str, obj: Any, as_json: bool = False):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f'{path}.tmp'
    if as_json:
        with open(tmp, 'w') as f:
            json.dump(obj, f)
    else:
        with open(tmp, 'wb') as f:
            pickle.dump(obj, f)
    os.replace(tmp, path)


def _load(path: str, as_json: bool = False):
    try:
        if not os.path.exists(path):
            return None
        if as_json:
            with open(path) as f:
                return json.load(f)
        with open(path, 'rb') as f:
            return pickle.load(f)
    except Exception as e:
        logger.warning(f'[IndexContrib] read failed {path}: {e}')
        return None


def stock_token(sym: str) -> str:
    return f'NSE:{sym}-EQ'


def _now() -> datetime:
    return datetime.now()


def market_open_now(now: Optional[datetime] = None) -> bool:
    now = now or _now()
    return now.weekday() < 5 and (9, 15) <= (now.hour, now.minute) <= (15, 30)


def parse_date(s: Optional[str]) -> dt_date:
    if not s:
        return _now().date()
    try:
        return datetime.strptime(s, '%Y-%m-%d').date()
    except ValueError:
        raise BadRequest(f'bad date {s!r}, want YYYY-MM-DD')


# ── constituents ──────────────────────────────────────────────────────────

_CONS_FILE = os.path.join(ROOT, 'constituents.json')
_cons_lock = threading.Lock()


def _http_csv(name: str) -> str:
    import requests
    r = requests.get(NSE_ARCHIVE.format(name), timeout=15,
                     headers={'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)'})
    r.raise_for_status()
    return r.text


def parse_constituents_csv(text: str) -> List[Dict[str, str]]:
    rows = []
    for r in csv.DictReader(io.StringIO(text)):
        sym = (r.get('Symbol') or '').strip()
        if sym and sym.upper() != 'SYMBOL':
            rows.append({'symbol': sym, 'name': (r.get('Company Name') or '').strip(),
                         'industry': (r.get('Industry') or '').strip()})
    return rows


def constituents(key: str, fetch: Callable[[str], str] = _http_csv) -> List[Dict[str, Any]]:
    """[{symbol, name, industry, listed}] — `listed` False = a SENSEX candidate."""
    idx = BY_KEY.get(key)
    if idx is None:
        raise BadRequest(f'unknown index {key}')
    if idx.csv is None:
        nifty = {r['symbol']: r for r in constituents('NIFTY', fetch)}
        out, seen = [], set()
        for s in list(nifty) + SENSEX_EXTRA:
            if s in seen:
                continue
            seen.add(s)
            base = nifty.get(s, {'symbol': s, 'name': s, 'industry': ''})
            out.append({**base, 'listed': False})
        return out
    with _cons_lock:
        cache = _load(_CONS_FILE, as_json=True) or {}
        hit = cache.get(key)
        if hit and time.time() - hit.get('at', 0) < CONS_TTL and hit.get('rows'):
            return [{**r, 'listed': True} for r in hit['rows']]
        try:
            rows = parse_constituents_csv(fetch(idx.csv))
            if rows:
                cache[key] = {'at': time.time(), 'rows': rows}
                _atomic_dump(_CONS_FILE, cache, as_json=True)
                return [{**r, 'listed': True} for r in rows]
        except Exception as e:
            logger.warning(f'[IndexContrib] constituents {key}: {e}')
        if hit and hit.get('rows'):
            return [{**r, 'listed': True} for r in hit['rows']]
        raise LookupError(f'no constituent list for {idx.label} (NSE archive unreachable)')


# ── minute store ──────────────────────────────────────────────────────────

def _normalize_candles(candles) -> pd.DataFrame:
    df = pd.DataFrame(candles)
    if df.empty:
        return df
    if 'date' in df.columns:
        df = df.set_index('date')
    df.index = pd.to_datetime(df.index)
    if getattr(df.index, 'tz', None) is not None:
        df.index = df.index.tz_convert('Asia/Kolkata').tz_localize(None)
    df.columns = [str(c).lower() for c in df.columns]
    for c in ('open', 'close'):
        df[c] = pd.to_numeric(df[c], errors='coerce')
    df = df.dropna(subset=['close'])
    return df[~df.index.duplicated(keep='last')].sort_index()


def split_days(df: pd.DataFrame) -> Dict[str, Dict[str, Any]]:
    """{'YYYY-MM-DD': {'o': first open, 'c': {'HH:MM': close}}}, 09:15-15:29 only."""
    out: Dict[str, Dict[str, Any]] = {}
    if df is None or df.empty:
        return out
    for day, g in df.groupby(df.index.normalize()):
        c = {}
        for ts, row in g.iterrows():
            t = ts.strftime('%H:%M')
            if t in _GRID_POS:
                c[t] = float(row['close'])
        if c:
            first = g[[ts.strftime('%H:%M') in _GRID_POS for ts in g.index]]
            out[day.strftime('%Y-%m-%d')] = {'o': float(first['open'].iloc[0]), 'c': c}
    return out


class MinuteStore:
    """1-minute closes per (day, provider symbol); settled days on disk, today in memory.

    `history(token, from_date, to_date, interval)` is the provider's
    `historical_data` — injected so the tests never reach a broker.
    """

    def __init__(self, root: str = ROOT, sub: str = 'minutes'):
        self.dir = os.path.join(root, sub)
        self._lock = threading.RLock()
        self._days: Dict[str, Dict[str, Any]] = {}      # date -> {sym: {'o','c'}}
        self._today_at: Dict[str, float] = {}           # sym -> last history read of today
        self._tried_at: Dict[str, float] = {}           # sym -> last attempt at today (ok or not)
        self._live: Dict[str, Dict[str, float]] = {}    # sym -> {'HH:MM': ltp} (today)
        self._live_day: Optional[str] = None
        self._settled: set = set()                      # days collect_eod has written

    def _path(self, day: str) -> str:
        return os.path.join(self.dir, f'{day}.pkl')

    def _day(self, day: str) -> Dict[str, Any]:
        d = self._days.get(day)
        if d is None:
            d = _load(self._path(day)) or {}
            self._days[day] = d
            if len(self._days) > 12:            # keep memory bounded
                for old in sorted(self._days)[:-12]:
                    self._days.pop(old, None)
        return d

    def get(self, day: str, sym: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            return self._day(day).get(sym)

    def _need(self, sym: str, days: Sequence[str], today: str, today_ttl: float = TODAY_TTL) -> List[str]:
        need = []
        for d in days:
            have = self._day(d).get(sym)
            if d == today and d not in self._settled:
                # A refused / empty read waits RETRY_SECS: the page polls every
                # 5 s and the Fyers budget is shared with the live algos.
                if time.time() - self._tried_at.get(sym, 0) < RETRY_SECS:
                    continue
                if have is None or time.time() - self._today_at.get(sym, 0) > today_ttl:
                    need.append(d)
            elif have is None:
                need.append(d)
        return need

    def ensure(self, history: Callable, syms: Sequence[str], days: Sequence[str],
               workers: int = 4, today: Optional[str] = None, today_ttl: float = TODAY_TTL):
        """Read whatever (sym, day) is missing: one range request per symbol.

        `today_ttl`: how old today's history may get before it is read again.
        While the backend collector runs, its quotes keep today current, so
        the page passes "never" and today's bars are read once per symbol."""
        today = today or _now().strftime('%Y-%m-%d')
        with self._lock:
            jobs = {s: self._need(s, days, today, today_ttl) for s in syms}
        jobs = {s: n for s, n in jobs.items() if n}
        if not jobs:
            return

        def one(item):
            sym, need = item
            try:
                df = _normalize_candles(history(sym, min(need), max(need), 'minute'))
            except Exception as e:
                logger.warning(f'[IndexContrib] minutes {sym} {min(need)}..{max(need)}: {e}')
                return sym, need, {}
            return sym, need, split_days(df)

        with ThreadPoolExecutor(max_workers=max(1, min(workers, len(jobs)))) as ex:
            results = list(ex.map(one, jobs.items()))
        dirty = set()
        with self._lock:
            for sym, need, got in results:
                for d in need:
                    # Only bars are cached. The adapters log a refused or
                    # rate-limited request and hand back [], which looks just
                    # like "no bars" — caching that would blank the day for good.
                    if d in got:
                        self._day(d)[sym] = got[d]
                        if d != today:
                            dirty.add(d)
                if today in need:
                    self._tried_at[sym] = time.time()
                    if today in got:
                        self._today_at[sym] = time.time()
            for d in dirty:
                _atomic_dump(self._path(d), self._day(d))

    def record_quotes(self, quotes: Dict[str, Dict[str, Any]], now: Optional[datetime] = None):
        """Live LTPs land in the minute they were read (the minute's running close)."""
        now = now or _now()
        t = now.strftime('%H:%M')
        if t not in _GRID_POS:
            return
        day = now.strftime('%Y-%m-%d')
        with self._lock:
            if self._live_day != day:
                self._live, self._live_day = {}, day
            for sym, q in quotes.items():
                lp = (q or {}).get('last_price')
                if lp:
                    self._live.setdefault(sym, {})[t] = float(lp)

    def settle(self, history: Callable, syms: Sequence[str], day: str, workers: int = 2) -> Dict[str, int]:
        """After the close: write `day` to disk for good — the provider's exact
        1-minute bars, then the collector's own reads for the minutes those bars
        do not reach (Kite's equity minutes end at 15:14; the collector's quotes
        run to 15:29). A symbol whose read fails keeps the collector's minutes
        alone rather than being dropped. Returns {'bars': n, 'live_only': n}."""
        def one(sym):
            try:
                return sym, split_days(_normalize_candles(history(sym, day, day, 'minute'))).get(day)
            except Exception as e:
                logger.warning(f'[IndexContrib] settle {sym} {day}: {e}')
                return sym, None
        with ThreadPoolExecutor(max_workers=max(1, min(workers, len(syms) or 1))) as ex:
            results = list(ex.map(one, syms))
        out = {'bars': 0, 'live_only': 0}
        with self._lock:
            live = self._live if self._live_day == day else {}
            d = self._day(day)
            for sym, rec in results:
                lv = live.get(sym) or {}
                if rec is None and not lv:
                    continue
                if rec is None:
                    rec = {'o': lv[min(lv)], 'c': {}}
                    out['live_only'] += 1
                else:
                    out['bars'] += 1
                c = dict(rec['c'])
                last = max(c) if c else ''
                c.update({t: v for t, v in lv.items() if t > last})
                d[sym] = {'o': rec['o'], 'c': c}
            if out['bars'] or out['live_only']:
                _atomic_dump(self._path(day), d)
                self._settled.add(day)      # never re-read as "today" again
        return out

    def series(self, day: str, sym: str, upto: Optional[str] = None) -> Dict[str, float]:
        """History closes, then live reads for minutes history has not reached."""
        with self._lock:
            base = dict((self._day(day).get(sym) or {}).get('c') or {})
            if self._live_day == day:
                last = max(base) if base else ''
                for t, v in (self._live.get(sym) or {}).items():
                    if t >= last:
                        base[t] = v
        if upto:
            base = {t: v for t, v in base.items() if t <= upto}
        return base


STORE = MinuteStore()
KITE_STORE = MinuteStore(sub='minutes_kite')   # never mixed with Fyers' bars


def grid_values(series: Dict[str, float], upto_pos: int) -> List[Optional[float]]:
    """The series on GRID[0..upto_pos], carried forward over missing minutes."""
    out, last = [], None
    for t in GRID[:upto_pos + 1]:
        v = series.get(t)
        if v is not None:
            last = v
        out.append(None if last is None else round(last, 2))
    # A symbol with no first-minute print: back-fill from its first value.
    first = next((v for v in out if v is not None), None)
    return [first if v is None else v for v in out]


# ── daily closes ──────────────────────────────────────────────────────────

def stock_daily_closes(sym: str) -> Optional[pd.Series]:
    """The app's daily store (`data/stocks`, kept fresh by the nightly prewarm) — read only."""
    obj = _load(os.path.join(STOCK_DAILY_DIR, f'{sym}.pkl'))
    df = obj.get('df') if isinstance(obj, dict) else obj
    if not isinstance(df, pd.DataFrame) or df.empty or 'close' not in df:
        return None
    s = df['close'].copy()
    s.index = pd.to_datetime(s.index).normalize()
    return s[~s.index.duplicated(keep='last')].sort_index()


def close_before(series: Optional[pd.Series], day: dt_date) -> Optional[float]:
    if series is None or series.empty:
        return None
    s = series[series.index < pd.Timestamp(day)]
    return float(s.iloc[-1]) if not s.empty else None


class DailyStore:
    """Index daily closes (provider 'day' bars), refreshed at most every DAILY_TTL."""

    def __init__(self, root: str = ROOT, sub: str = 'daily'):
        self.dir = os.path.join(root, sub)
        self._lock = threading.Lock()
        self._mem: Dict[str, Dict[str, Any]] = {}

    def closes(self, history: Optional[Callable], fyers_sym: str, years: int = 3) -> Optional[pd.Series]:
        path = os.path.join(self.dir, fyers_sym.replace(':', '_') + '.pkl')
        with self._lock:
            ent = self._mem.get(fyers_sym) or _load(path)
        fresh = ent and time.time() - ent.get('at', 0) < DAILY_TTL
        if not fresh and history is not None:
            end = _now().date()
            start = end - timedelta(days=365 * years) if not ent else \
                pd.Timestamp(ent['s'].index[-1]).date() - timedelta(days=7)
            parts = []
            cur = start
            try:
                while cur <= end:                  # Fyers serves ≤ 366 days a request
                    nxt = min(end, cur + timedelta(days=360))
                    df = _normalize_candles(history(fyers_sym, cur.isoformat(), nxt.isoformat(), 'day'))
                    if not df.empty:
                        parts.append(df['close'])
                    cur = nxt + timedelta(days=1)
            except Exception as e:
                logger.warning(f'[IndexContrib] daily {fyers_sym}: {e}')
            if parts:
                s = pd.concat(([ent['s']] if ent else []) + parts)
                s.index = pd.to_datetime(s.index).normalize()
                s = s[~s.index.duplicated(keep='last')].sort_index()
                ent = {'s': s, 'at': time.time()}
                with self._lock:
                    self._mem[fyers_sym] = ent
                    _atomic_dump(path, ent)
        if ent:
            with self._lock:
                self._mem[fyers_sym] = ent
        return ent['s'] if ent else None


DAILY = DailyStore()
KITE_DAILY = DailyStore(sub='daily_kite')


# ── the fit ───────────────────────────────────────────────────────────────

def fit_multipliers(index_days: Sequence[Dict[str, float]],
                    stock_days: Dict[str, Sequence[Dict[str, float]]]) -> Dict[str, Any]:
    """k per stock from ΔI(t) = Σ k_i ΔP_i(t), non-negative least squares.

    index_days[d] / stock_days[sym][d] are {'HH:MM': close} for the same
    sessions. Minute differences inside a session only (never across the
    overnight gap). A stock missing a minute is carried forward; a stock with
    no bars that session contributes nothing that session.
    """
    from scipy.optimize import nnls
    syms = list(stock_days)
    rows, ys = [], []
    for d, idx in enumerate(index_days):
        # Only minutes most stocks have a bar for. Kite's equity minutes end at
        # 15:14 while its index runs to 15:29: carried forward, those 15 flat
        # minutes against a moving index took the fit's R² from 0.99 to 0.85.
        have = [stock_days[s][d] for s in syms if d < len(stock_days[s]) and stock_days[s][d]]
        need = 0.8 * len(have)
        times = [t for t in GRID if t in idx and sum(1 for ser in have if t in ser) >= need]
        if len(times) < 30:
            continue
        I = np.array([idx[t] for t in times])
        cols = []
        for s in syms:
            ser = stock_days[s][d] if d < len(stock_days[s]) else {}
            vals, last = [], None
            for t in times:
                v = ser.get(t) if ser else None
                last = v if v is not None else last
                vals.append(last)
            first = next((v for v in vals if v is not None), None)
            arr = np.array([first if v is None else v for v in vals], dtype=float) if first else np.zeros(len(times))
            cols.append(np.diff(arr))
        rows.append(np.column_stack(cols))
        ys.append(np.diff(I))
    if not rows:
        raise LookupError('no session with minute bars to fit the weights on')
    A, b = np.vstack(rows), np.concatenate(ys)
    k, _ = nnls(A, b)
    pred = A @ k
    ss = float(((b - b.mean()) ** 2).sum()) or 1.0
    return {'k': {s: float(k[i]) for i, s in enumerate(syms)},
            'r2': round(1 - float(((b - pred) ** 2).sum()) / ss, 4), 'n': int(len(b))}


def _fit_path(key: str, source: str = 'fyers') -> str:
    return os.path.join(ROOT, 'fits', f'{key}.json' if source == 'fyers' else f'{source}_{key}.json')


def sessions_before(day: dt_date, index_closes: Optional[pd.Series], n: int) -> List[str]:
    if index_closes is not None and not index_closes.empty:
        s = index_closes[index_closes.index < pd.Timestamp(day)]
        return [d.strftime('%Y-%m-%d') for d in s.index[-n:]]
    out, d = [], day
    while len(out) < n:                    # no daily bars: weekdays will do
        d -= timedelta(days=1)
        if d.weekday() < 5:
            out.insert(0, d.isoformat())
    return out


# ── the context the routes hand in ────────────────────────────────────────

class Ctx:
    """The provider's two calls, so the tests can fake both, and the stores its bars go to."""

    def __init__(self, history: Callable, quote: Optional[Callable] = None, source: str = 'fyers'):
        self.history = history
        self.quote = quote
        self.source = source

    @property
    def store(self) -> 'MinuteStore':
        return KITE_STORE if self.source == 'kite' else STORE

    @property
    def daily(self) -> 'DailyStore':
        return KITE_DAILY if self.source == 'kite' else DAILY

    @classmethod
    def from_kite(cls, kite, tokens: Dict[str, int], pace: Callable[[], None] = lambda: None) -> 'Ctx':
        """Zerodha Kite. The page keeps speaking Fyers-style symbols inside; they
        become Kite's numeric tokens (history) and exchange:tradingsymbol
        (quotes) only here. `pace` is the app's shared Kite limiter (3 req/s)."""
        def history(sym, frm, to, interval):
            tok = kite_token(sym, tokens)
            if tok is None:
                logger.warning(f'[IndexContrib] no Kite token for {sym}')
                return []
            if interval == 'minute':
                frm, to = f'{str(frm)[:10]} 09:00:00', f'{str(to)[:10]} 15:35:00'
            pace()
            return kite.historical_data(tok, frm, to, interval)

        def quote(syms):
            names = {kite_quote_name(s): s for s in syms}
            names.pop(None, None)
            out, keys = {}, list(names)
            for i in range(0, len(keys), 250):
                try:
                    pace()
                    got = kite.quote(keys[i:i + 250]) or {}
                except Exception as e:
                    logger.warning(f'[IndexContrib] Kite quote: {e}')
                    continue
                for k, q in got.items():
                    if k in names:
                        out[names[k]] = q
            return out
        return cls(history, quote, source='kite')


# Our index symbols (Fyers-style, the cache keys) → Kite's (exchange, tradingsymbol).
KITE_INDEX = {
    'NSE:NIFTY50-INDEX': ('NSE', 'NIFTY 50'), 'NSE:NIFTYBANK-INDEX': ('NSE', 'NIFTY BANK'),
    'BSE:SENSEX-INDEX': ('BSE', 'SENSEX'), 'NSE:FINNIFTY-INDEX': ('NSE', 'NIFTY FIN SERVICE'),
    'NSE:MIDCPNIFTY-INDEX': ('NSE', 'NIFTY MID SELECT'), 'NSE:NIFTYAUTO-INDEX': ('NSE', 'NIFTY AUTO'),
    'NSE:NIFTYCAPITALMKT-INDEX': ('NSE', 'NIFTY CAPITAL MKT'), 'NSE:NIFTYCHEMICALS-INDEX': ('NSE', 'NIFTY CHEMICALS'),
    'NSE:NIFTYCOMMODITIES-INDEX': ('NSE', 'NIFTY COMMODITIES'), 'NSE:NIFTYCONSRDURBL-INDEX': ('NSE', 'NIFTY CONSR DURBL'),
    'NSE:NIFTYCONSUMPTION-INDEX': ('NSE', 'NIFTY CONSUMPTION'), 'NSE:NIFTYINDDEFENCE-INDEX': ('NSE', 'NIFTY IND DEFENCE'),
    'NSE:NIFTYENERGY-INDEX': ('NSE', 'NIFTY ENERGY'), 'NSE:NIFTYFMCG-INDEX': ('NSE', 'NIFTY FMCG'),
    'NSE:NIFTYHEALTHCARE-INDEX': ('NSE', 'NIFTY HEALTHCARE'), 'NSE:NIFTYINFRA-INDEX': ('NSE', 'NIFTY INFRA'),
    'NSE:NIFTYIT-INDEX': ('NSE', 'NIFTY IT'), 'NSE:NIFTYMEDIA-INDEX': ('NSE', 'NIFTY MEDIA'),
    'NSE:NIFTYMETAL-INDEX': ('NSE', 'NIFTY METAL'), 'NSE:NIFTYOILANDGAS-INDEX': ('NSE', 'NIFTY OIL AND GAS'),
    'NSE:NIFTYPHARMA-INDEX': ('NSE', 'NIFTY PHARMA'), 'NSE:NIFTYPSUBANK-INDEX': ('NSE', 'NIFTY PSU BANK'),
    'NSE:NIFTYPVTBANK-INDEX': ('NSE', 'NIFTY PVT BANK'), 'NSE:NIFTYREALTY-INDEX': ('NSE', 'NIFTY REALTY'),
    'NSE:NIFTYSERVSECTOR-INDEX': ('NSE', 'NIFTY SERV SECTOR'),
}
KITE_BSE_TOKENS = {'SENSEX': 265}


def kite_quote_name(sym: str) -> Optional[str]:
    if sym in KITE_INDEX:
        ex, ts = KITE_INDEX[sym]
        return f'{ex}:{ts}'
    if sym.startswith('NSE:') and sym.endswith('-EQ'):
        return f'NSE:{sym[4:-3]}'
    return None


def kite_token(sym: str, tokens: Dict[str, int]) -> Optional[int]:
    if sym in KITE_INDEX:
        ex, ts = KITE_INDEX[sym]
        return KITE_BSE_TOKENS.get(ts) if ex == 'BSE' else tokens.get(ts)
    if sym.startswith('NSE:') and sym.endswith('-EQ'):
        return tokens.get(sym[4:-3])
    return None


_kite_tok_mem: Dict[str, Any] = {}


def kite_nse_tokens(kite) -> Dict[str, int]:
    """NSE tradingsymbol → instrument token (equities + indices), one dump a day.

    Its own list: the app's instrument cache keys bare tradingsymbols across
    exchanges, so 'INFY' there is BSE's token (128053508), not NSE's (408065)."""
    path = os.path.join(ROOT, 'kite_nse_tokens.json')
    today = _now().date().isoformat()
    if _kite_tok_mem.get('date') == today:
        return _kite_tok_mem['t']
    ent = _load(path, as_json=True)
    if not ent or ent.get('date') != today:
        rows = kite.instruments('NSE') or []
        t = {r['tradingsymbol']: int(r['instrument_token']) for r in rows
             if r.get('segment') in ('NSE', 'INDICES')}
        if len(t) < 1000:                  # a truncated dump: keep the last good one
            if not ent:
                raise ProviderUnavailable('Kite instrument list could not be read')
            logger.warning(f'[IndexContrib] Kite NSE dump had {len(t)} rows; using the last one')
        else:
            ent = {'date': today, 't': t}
            _atomic_dump(path, ent, as_json=True)
    _kite_tok_mem.update({'date': today, 't': ent['t']})
    return ent['t']


_gentle_lock = threading.Lock()


def _kite_ctx(gentle: float = 0.0) -> Optional[Ctx]:
    """Zerodha Kite, if a zerodha account is logged in and may read history.

    `gentle` (seconds): the backend jobs space their requests this far apart on
    top of the shared limiter, which Kite's orders also wait on, so a bulk
    read never fills it."""
    from trading_app.service.provider_logic import get_kite, _kite_serves_history
    from trading_app.app.utils.user_env import UserEnvManager
    from trading_app.service.kite_order_services import get_global_rate_limiter
    try:
        from flask import session, has_request_context
        user = (session.get('username') if has_request_context() else None) or 'Mine'
    except Exception:
        user = 'Mine'
    for n in range(1, 11):
        if (UserEnvManager.get_user_var(user, f'BROKER_{n}_TYPE', '') or '').strip().lower() != 'zerodha':
            continue
        kite = get_kite(user=user, instance=n)
        if kite is None or not _kite_serves_history(kite):
            continue
        try:
            tokens = kite_nse_tokens(kite)
        except Exception as e:
            logger.warning(f'[IndexContrib] Kite instruments: {e}')
            continue
        wait = get_global_rate_limiter().wait
        if gentle > 0:
            def pace():
                with _gentle_lock:
                    time.sleep(gentle)
                    wait()
        else:
            pace = wait
        return Ctx.from_kite(kite, tokens, pace)
    return None


def provider_ctx(gentle: float = 0.0) -> Ctx:
    """Zerodha Kite only — never Fyers or ICICI.

    The live algos run on Fyers (and fall back to ICICI quotes), so this page
    stays off both: with no Kite session it says so instead of borrowing their
    request budgets (decided 2026-12-04)."""
    k = _kite_ctx(gentle)
    if k is None:
        raise ProviderUnavailable('Log in to Zerodha (Kite) — this page reads its 1-minute bars and quotes from Kite only.')
    return k


# ── backend collector (scheduler jobs) ────────────────────────────────────
#
# The page used to drive every broker read: opening it fetched the bars, each
# 20 s refresh asked Kite for quotes. Now four jobs in app/scheduler.py do it
# whether or not a page is open, and a page only reads what they left:
#   index_contrib_prewarm  09:05      tokens, constituent lists, today's fits
#   index_contrib_collect  every 20 s quotes for every index + constituent
#   index_contrib_history  every 15 m today's exact 1-minute bars
#   index_contrib_eod      15:40      the day written to disk for good
# Kite only (`provider_ctx`), spaced by GENTLE_SECS on top of the shared limiter.

COLLECT_SECS = 20
GENTLE_SECS = 0.5            # bulk reads at ≤ 2 req/s, under the shared 3 req/s
HISTORY_TTL = 600            # the 15-minute job re-reads today if older than this
_collector: Dict[str, Any] = {'at': 0.0, 'day': None, 'quotes': {}, 'n': 0, 'error': None,
                              'history_at': 0.0, 'eod': None, 'prewarm': None}
_collect_lock = threading.Lock()


def universe() -> List[str]:
    """Every index symbol plus every constituent of every index (deduplicated)."""
    syms = [i.fyers for i in INDICES]
    seen = set(syms)
    for i in INDICES:
        try:
            cons = constituents(i.key)
        except Exception as e:
            logger.warning(f'[IndexContrib] constituents {i.key}: {e}')
            continue
        for c in cons:
            t = stock_token(c['symbol'])
            if t not in seen:
                seen.add(t)
                syms.append(t)
    return syms


def collector_fresh(now: Optional[float] = None) -> bool:
    """The collector read quotes in the last two ticks, today."""
    now = time.time() if now is None else now
    return (_collector['day'] == _now().strftime('%Y-%m-%d')
            and now - _collector['at'] <= 2 * COLLECT_SECS + 5)


def collector_quotes(syms: Sequence[str]) -> Optional[Dict[str, Dict[str, Any]]]:
    """The collector's last quotes for `syms`, or None when it is not running."""
    if not collector_fresh():
        return None
    q = _collector['quotes']
    return {s: q[s] for s in syms if s in q}


def collect_tick(ctx: Optional[Ctx] = None) -> Dict[str, Any]:
    """One quote read of the whole universe (2 Kite requests for ~400 names)
    into the live minutes. A no-op outside 09:15-15:30."""
    if not market_open_now():
        return {'skipped': 'market closed'}
    if not _collect_lock.acquire(blocking=False):
        return {'skipped': 'busy'}
    try:
        ctx = ctx or provider_ctx(GENTLE_SECS)
        syms = universe()
        quotes = ctx.quote(syms) if ctx.quote else {}
        if not quotes:
            _collector['error'] = 'no quotes'
            return {'quotes': 0}
        ctx.store.record_quotes(quotes)
        _collector.update({'at': time.time(), 'day': _now().strftime('%Y-%m-%d'),
                           'quotes': quotes, 'n': len(quotes), 'error': None})
        return {'quotes': len(quotes)}
    except ProviderUnavailable as e:
        _collector['error'] = str(e)
        return {'skipped': str(e)}
    finally:
        _collect_lock.release()


def collect_history(ctx: Optional[Ctx] = None) -> Dict[str, Any]:
    """Today's exact 1-minute bars for the universe (the quotes only sample
    each minute), one request per symbol whose bars are older than HISTORY_TTL."""
    now = _now()
    if now.weekday() >= 5 or not (9, 16) <= (now.hour, now.minute) <= (15, 35):
        return {'skipped': 'market closed'}
    ctx = ctx or provider_ctx(GENTLE_SECS)
    syms = universe()
    today = now.strftime('%Y-%m-%d')
    ctx.store.ensure(ctx.history, syms, [today], workers=2, today=today, today_ttl=HISTORY_TTL)
    _collector['history_at'] = time.time()
    have = sum(1 for s in syms if ctx.store.get(today, s))
    return {'symbols': len(syms), 'with_bars': have}


def collect_eod(ctx: Optional[Ctx] = None, day: Optional[dt_date] = None) -> Dict[str, Any]:
    """After the close: today's bars + the collector's last minutes, to disk."""
    day = day or _now().date()
    if day.weekday() >= 5:
        return {'skipped': 'weekend'}
    ctx = ctx or provider_ctx(GENTLE_SECS)
    out = ctx.store.settle(ctx.history, universe(), day.isoformat())
    _collector['eod'] = {'day': day.isoformat(), **out}
    logger.info(f'[IndexContrib] EOD {day}: {out}')
    return out


def prewarm(ctx: Optional[Ctx] = None, day: Optional[dt_date] = None) -> Dict[str, Any]:
    """Before the open: Kite's token dump, every constituent list and every
    index's fit for the day, so neither the page nor the collector pays them."""
    day = day or _now().date()
    if day.weekday() >= 5:
        return {'skipped': 'weekend'}
    ctx = ctx or provider_ctx(GENTLE_SECS)
    done, failed = [], []
    for i in INDICES:
        try:
            fit_for(ctx, i.key, day, constituents(i.key))
            done.append(i.key)
        except Exception as e:
            logger.warning(f'[IndexContrib] prewarm {i.key}: {e}')
            failed.append(i.key)
    _collector['prewarm'] = {'day': day.isoformat(), 'done': len(done), 'failed': failed}
    return _collector['prewarm']


def collector_status() -> Dict[str, Any]:
    c = _collector
    return {'running': collector_fresh(), 'quotes': c['n'], 'error': c['error'],
            'at': datetime.fromtimestamp(c['at']).strftime('%H:%M:%S') if c['at'] else None,
            'history_at': datetime.fromtimestamp(c['history_at']).strftime('%H:%M:%S') if c['history_at'] else None,
            'eod': c['eod'], 'prewarm': c['prewarm']}


def fit_for(ctx: Ctx, key: str, day: dt_date, cons: List[Dict[str, Any]]) -> Dict[str, Any]:
    """The index's k per stock, fitted on the FIT_SESSIONS settled sessions before `day`."""
    idx = BY_KEY[key]
    path = _fit_path(key, ctx.source)
    cache = _load(path, as_json=True) or {}
    syms = [c['symbol'] for c in cons]
    hit = cache.get(day.isoformat())
    if hit and set(hit.get('candidates') or []) == set(syms):
        return hit
    sess = sessions_before(day, ctx.daily.closes(ctx.history, idx.fyers), FIT_SESSIONS)
    today = _now().strftime('%Y-%m-%d')
    toks = {s: stock_token(s) for s in syms}
    ctx.store.ensure(ctx.history, [idx.fyers] + list(toks.values()), sess, today=today)
    index_days = [ctx.store.series(d, idx.fyers) for d in sess]
    stock_days = {s: [ctx.store.series(d, toks[s]) for d in sess] for s in syms}
    res = fit_multipliers(index_days, stock_days)
    listed = {c['symbol']: c.get('listed', True) for c in cons}
    # Weight at the last fit session's close, to prune unlisted candidates.
    last = sess[-1]
    lv = {s: (list(stock_days[s][-1].values()) or [0])[-1] for s in syms}
    tot = sum(res['k'][s] * lv[s] for s in syms) or 1.0
    keep = {s: v for s, v in res['k'].items()
            if listed.get(s, True) or 100 * v * lv[s] / tot >= _PRUNE_PCT}
    out = {'k': keep, 'r2': res['r2'], 'n': res['n'], 'sessions': sess, 'candidates': syms,
           'at': _now().isoformat(timespec='seconds'), 'last_session': last}
    cache[day.isoformat()] = out
    for old in sorted(cache)[:-10]:
        cache.pop(old, None)
    _atomic_dump(path, cache, as_json=True)
    return out


# ── payloads ──────────────────────────────────────────────────────────────

def session_for(ctx: Optional[Ctx], day: dt_date) -> dt_date:
    """The session a request for `day` shows.

    Today before 09:15, on a weekend or on a holiday the page shows the last
    session instead of an empty chart (a past weekend date is still refused).
    """
    now = _now()
    if day != now.date():
        return day
    if day.weekday() < 5 and (now.hour, now.minute) >= (9, 15):
        # No NIFTY bar 15 minutes into the session = a holiday (or a dead feed).
        if (now.hour, now.minute) < (9, 30) or ctx is None or _has_today_bars(ctx):
            return day
    hist = ctx.history if ctx is not None else None
    daily = ctx.daily if ctx is not None else DAILY
    prev = sessions_before(day, daily.closes(hist, BY_KEY['NIFTY'].fyers), 1)
    return date_from(prev[-1]) if prev else day


def _page_ttl() -> float:
    """How old today's history may be before a PAGE request re-reads it: never
    while the collector runs (its jobs keep today current), else TODAY_TTL."""
    return float('inf') if collector_fresh() else TODAY_TTL


def _page_quotes(ctx: Ctx, syms: Sequence[str]) -> Dict[str, Dict[str, Any]]:
    """The collector's quotes when it runs; a page's own Kite read otherwise."""
    q = collector_quotes(syms)
    if q is not None:
        return q
    q = ctx.quote(list(syms)) if ctx.quote else {}
    if market_open_now():
        ctx.store.record_quotes(q)
    return q


def _has_today_bars(ctx: Ctx) -> bool:
    tok = BY_KEY['NIFTY'].fyers
    if collector_fresh() and ctx.store.series(_now().strftime('%Y-%m-%d'), tok):
        return True
    ctx.store.ensure(ctx.history, [tok], [_now().strftime('%Y-%m-%d')], today_ttl=_page_ttl())
    return bool(ctx.store.series(_now().strftime('%Y-%m-%d'), tok))


def date_from(s: str) -> dt_date:
    return datetime.strptime(s, '%Y-%m-%d').date()


def _upto_pos(day: dt_date, series_list: Sequence[Dict[str, float]]) -> int:
    """Last grid minute with data (any symbol), capped at now for today."""
    last = max((max(s) for s in series_list if s), default=None)
    if last is None:
        return -1
    pos = _GRID_POS[last]
    if day == _now().date():
        now_t = _now().strftime('%H:%M')
        if now_t in _GRID_POS:
            pos = min(pos, _GRID_POS[now_t])
    return pos


def day_payload(ctx: Ctx, key: str, day: dt_date, since: Optional[str] = None) -> Dict[str, Any]:
    """Everything the page draws for one index on one day.

    Every stock's minute closes on the 09:15-15:29 grid plus its k, previous
    close and open — the page computes every mode (Prev, Intraday, 1m … 1h)
    and the replay from these. `since` = only the grid
    from that minute on (the live poll).
    """
    idx = BY_KEY.get(key)
    if idx is None:
        raise BadRequest(f'unknown index {key}')
    day = session_for(ctx, day)
    if day.weekday() >= 5:
        raise BadRequest(f'{day} is a weekend')
    cons = constituents(key)
    fit = fit_for(ctx, key, day, cons)
    meta = {c['symbol']: c for c in cons}
    syms = [s for s in meta if s in fit['k']]
    toks = {s: stock_token(s) for s in syms}
    ds = day.isoformat()
    today = _now().date()
    live = day == today
    ctx.store.ensure(ctx.history, [idx.fyers] + list(toks.values()), [ds], today=today.isoformat(),
                     today_ttl=_page_ttl())
    quotes = _page_quotes(ctx, [idx.fyers] + list(toks.values())) if live else {}

    ix_series = ctx.store.series(ds, idx.fyers)
    st_series = {s: ctx.store.series(ds, toks[s]) for s in syms}
    upto = _upto_pos(day, [ix_series] + list(st_series.values()))
    if upto < 0:
        raise LookupError(f'no 1-minute bars for {idx.label} on {ds}'
                          + (' yet' if live else ' (holiday?)'))
    start = _GRID_POS.get(since, 0) if since else 0
    start = min(start, upto)

    def prev_open(sym, tok, series):
        q = quotes.get(tok) or {}
        ohlc = q.get('ohlc') or {}
        day_rec = ctx.store.get(ds, tok) or {}
        prev = None
        if live and ohlc.get('close'):
            prev = float(ohlc['close'])
        if prev is None:
            prev = close_before(stock_daily_closes(sym) if sym else ctx.daily.closes(None, tok), day)
        if prev is None:       # the previous session's last minute
            prev_day = sessions_before(day, ctx.daily.closes(None, idx.fyers), 1)
            ps = ctx.store.series(prev_day[0], tok) if prev_day else {}
            prev = ps[max(ps)] if ps else None
        op = day_rec.get('o') or (float(ohlc['open']) if live and ohlc.get('open') else None)
        if op is None and series:
            op = series[min(series)]
        return prev, op

    ix_prev, ix_open = prev_open(None, idx.fyers, ix_series)
    stocks = []
    for s in syms:
        prev, op = prev_open(s, toks[s], st_series[s])
        vals = grid_values(st_series[s], upto)
        if prev is None or not any(v is not None for v in vals):
            continue
        stocks.append({'s': s, 'name': meta[s].get('name') or s, 'ind': meta[s].get('industry') or '',
                       'k': fit['k'][s], 'prev': prev, 'open': op, 'c': vals[start:]})
    # Re-scale k so Σ k·prev = the index's previous close: the points then add
    # up on the index's own scale (the fit is on differences, so it is ~0.5 % off).
    # Only with every fitted stock present: a stock whose bars have not come in
    # yet would otherwise push its weight onto the others and inflate every
    # point until it arrives.
    tot = sum(x['k'] * x['prev'] for x in stocks)
    scale = (ix_prev / tot) if ix_prev and tot and len(stocks) == len(syms) else 1.0
    for x in stocks:
        x['k'] = x['k'] * scale
    return {
        'success': True, 'key': key, 'label': idx.label, 'date': ds, 'live': live, 'source': ctx.source,
        'grid': GRID[start:upto + 1], 'from': start,
        'index': {'prev': ix_prev, 'open': ix_open, 'c': grid_values(ix_series, upto)[start:]},
        'stocks': stocks,
        'fit': {'r2': fit['r2'], 'sessions': fit['sessions'], 'n': fit['n'], 'scale': round(scale, 4)},
        'collector': collector_status(),
        'updated': _collector_time(),
    }


def indices_payload(ctx: Ctx, day: dt_date) -> Dict[str, Any]:
    """The left list: every index's minute grid, previous close and open for `day`."""
    day = session_for(ctx, day)
    ds = day.isoformat()
    today = _now().date()
    live = day == today
    toks = [i.fyers for i in INDICES]
    ctx.store.ensure(ctx.history, toks, [ds], today=today.isoformat(), today_ttl=_page_ttl())
    quotes = _page_quotes(ctx, toks) if live else {}
    out = []
    for i in INDICES:
        ser = ctx.store.series(ds, i.fyers)
        upto = _upto_pos(day, [ser])
        q = quotes.get(i.fyers) or {}
        prev = float(q['ohlc']['close']) if live and (q.get('ohlc') or {}).get('close') else \
            close_before(ctx.daily.closes(ctx.history, i.fyers), day)
        rec = ctx.store.get(ds, i.fyers) or {}
        op = rec.get('o') or (float(q['ohlc']['open']) if live and (q.get('ohlc') or {}).get('open') else None)
        vals = grid_values(ser, upto) if upto >= 0 else []
        if not vals and q.get('last_price'):
            vals = [float(q['last_price'])]
        out.append({'key': i.key, 'label': i.label, 'prev': prev, 'open': op, 'c': vals})
    return {'success': True, 'date': ds, 'live': live, 'source': ctx.source, 'grid': GRID, 'indices': out,
            'updated': _collector_time()}


def _collector_time() -> str:
    """'Last updated' = when the data was read: the collector's tick while it runs."""
    if collector_fresh():
        return datetime.fromtimestamp(_collector['at']).strftime('%H:%M:%S')
    return _now().strftime('%H:%M:%S')


def index_list() -> List[Dict[str, str]]:
    return [{'key': i.key, 'label': i.label} for i in INDICES]
