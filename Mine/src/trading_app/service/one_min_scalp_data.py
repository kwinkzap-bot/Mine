"""Prices for the ⚡ 1-Minute Option Selling Scalp backtest (Backtest/one_min_scalp_engine.py).

NIFTY's, SENSEX's and India VIX's 1-minute candles come from the store on disk (VIX from 2020). Each option session is one ICICI request (1-minute bars), saved for good,
read through the OI Momentum loader's fetcher (a contract still listed: Zerodha, then Fyers). A run stops asking at
`request_budget()`, newest days first; a day with an option still to be read is left out and counted, and the next run carries on.
"""
from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from typing import Any, Callable, Dict, List, Optional, Tuple

import numpy as np

from trading_app.Backtest import one_min_scalp_engine as eng
from trading_app.service import btst_momentum_data as bmd
from trading_app.service import oi_momentum_data as omd

SINCE = bmd.SINCE['NIFTY']                   # 2019, its first weekly options; ICICI has SENSEX options from 27 May 2024
_SEED_DAYS = 40                              # calendar days of candles before From: the lines have settled by then
_WORKERS = 4


def request_budget() -> int:
    """The ICICI quota (~5,000 a day) is shared with the live algos."""
    return bmd.request_budget()


def grid_of(rows: List[Dict[str, Any]]) -> Optional[eng.Bars]:
    """1-minute rows ('time' HH:MM) → 4 × 375; None when there is not one."""
    if not rows:
        return None
    out = np.full((4, eng.N_MIN), np.nan)
    for r in rows:
        out[:, eng._hm(r['time'])] = r['open'], r['high'], r['low'], r['close']
    return out


class Reader:
    """`read(contract, day)` for the engine: the bars, None for a session it did not trade, NotRead when it is not known."""

    def __init__(self, budget: int, cache_only: bool = False):
        self.fetch = omd._Fetcher('NIFTY', budget, cache_only)
        self._other: Dict[str, Any] = {}             # one per index that is not NIFTY, all on one budget
        self._held: Dict[Tuple[eng.Contract, date], Optional[eng.Bars]] = {}
        self._lock = threading.Lock()

    def __call__(self, con: eng.Contract, day: date) -> Optional[eng.Bars]:
        key = (con, day)
        with self._lock:
            if key in self._held:
                return self._held[key]
        rows = self._fetcher(con).get(con[0], con[1], con[2], day)
        if rows is None:
            raise eng.NotRead(f'{con} {day}')
        got = grid_of(rows)
        with self._lock:
            self._held[key] = got
        return got

    def _fetcher(self, con: eng.Contract) -> Any:
        if len(con) == 3:
            return self.fetch
        with self._lock:
            if con[3] not in self._other:
                self._other[con[3]] = omd._Fetcher(con[3], self.fetch.budget, self.fetch.cache_only, bmd.EXCHANGE[con[3]])
            f = self._other[con[3]]
            f.budget = self.fetch.budget - sum(x.spent for x in (self.fetch, *self._other.values()) if x is not f)
        return f

    @property
    def spent(self) -> int:
        return self.fetch.spent + sum(x.spent for x in self._other.values())

    def drop(self, day: date) -> None:
        """Forget a day's bars: they are on disk."""
        with self._lock:
            for k in [k for k in self._held if k[1] == day]:
                del self._held[k]


def _vix(start: date, end: date) -> Dict[date, np.ndarray]:
    """{session: India VIX's 375 minute closes, the last one carried over a missing minute}."""
    from trading_app.Backtest.index_contrib_engine import read_store
    df = read_store('INDIAVIX', start.isoformat(), end.isoformat())
    if df is None or df.empty:
        return {}
    minute = (df.index.hour * 60 + df.index.minute).to_numpy() - eng.OPEN_MIN
    keep = (minute >= 0) & (minute < eng.N_MIN)
    out: Dict[date, np.ndarray] = {}
    for day, c in df['close'][keep].groupby(df.index[keep].date):
        line = np.full(eng.N_MIN, np.nan)
        line[(c.index.hour * 60 + c.index.minute).to_numpy() - eng.OPEN_MIN] = c.to_numpy(float)
        at = np.maximum.accumulate(np.where(np.isnan(line), 0, np.arange(eng.N_MIN)))
        out[day] = line[at]
    return out


def load(start: date, end: date, p: Dict[str, Any], cache_only: bool = False, vix: bool = False) -> List[eng.Day]:
    """The sessions of [start, end] by day; with `symbol` BOTH, NIFTY's and then SENSEX's of the same day."""
    names = ('NIFTY', 'SENSEX') if p.get('symbol') == 'BOTH' else (p.get('symbol') or 'NIFTY',)
    days = [d for s in names for d in _load(s, start, end, p, cache_only, vix)]
    return sorted(days, key=lambda d: d.day)


def _load(symbol: str, start: date, end: date, p: Dict[str, Any], cache_only: bool, vix: bool) -> List[eng.Day]:
    """The index side of every session in [start, end], with the expiry each side sells. India VIX is read when `p` or `vix` asks for it."""
    from trading_app.Backtest.index_contrib_engine import read_store
    start = max(start, bmd.SINCE[symbol])
    if not cache_only:
        omd._top_up(symbol, min(end + timedelta(days=21), date.today()))
        if p.get('vix_mins') or vix:
            omd._top_up('INDIAVIX', min(end, date.today()))
    # Past `end` for where a holiday moved an expiry
    df = read_store(symbol, (start - timedelta(days=_SEED_DAYS)).isoformat(), (end + timedelta(days=21)).isoformat())
    if df is None or df.empty:
        return []
    days = eng.index_days(df, p, start - timedelta(days=_SEED_DAYS), end + timedelta(days=21))
    sessions, listed, out = [d.day for d in days], bmd._listed(symbol), []
    fear = _vix(start, end) if p.get('vix_mins') or vix else {}
    for d in days:
        if not start <= d.day <= end:
            continue
        near = bmd.expiry_from(symbol, d.day, sessions, listed)
        far = bmd.expiry_from(symbol, near + timedelta(days=1), sessions, listed) if near else None
        if near is None or far is None:
            continue
        d.expiry = {s: far if eng.uses_next(p['expiry_rule'], s, d.day, near, sessions) else near for s in ('PE', 'CE')}
        d.symbol, d.vix = symbol, fear.get(d.day)
        out.append(d)
    return out


def _each(days: List[eng.Day], work: Callable[[eng.Day], Any], progress: Optional[Callable[[int, int], None]]) -> Dict[Tuple[date, str], Any]:
    """{(day, index): work(day)} for the days whose options could be read, newest asked for first."""
    out: Dict[Tuple[date, str], Any] = {}
    lock, done = threading.Lock(), [0]

    def one(d: eng.Day) -> None:
        try:
            got = work(d)
        except eng.NotRead:
            got = None
        with lock:
            done[0] += 1
            if got is not None:
                out[d.day, d.symbol] = got
            if progress:
                progress(done[0], len(days))
    with ThreadPoolExecutor(max_workers=_WORKERS) as pool:
        list(pool.map(one, sorted(days, key=lambda d: d.day, reverse=True)))
    return out


def _info(days: List[eng.Day], got: Dict[Tuple[date, str], Any], reader: Reader) -> Dict[str, Any]:
    read = [day for day, _ in got]
    return {'sessions': len(days), 'loaded': len(read), 'missing_data': len(days) - len(read), 'requests': reader.spent,
            'budget': reader.fetch.budget, 'cache_only': reader.fetch.adapter is None, 'first_read': min(read).isoformat() if read else None,
            'spanned': sum(min(read) <= d.day <= max(read) for d in days) if read else 0}


def run(start: date, end: date, p: Dict[str, Any], cache_only: bool = False, budget: Optional[int] = None,
        progress: Optional[Callable[[int, int], None]] = None) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """BACKTEST: (trades oldest first, what was read)."""
    days = load(start, end, p, cache_only)
    reader = Reader(request_budget() if budget is None else budget, cache_only)

    def one(d: eng.Day):
        try:
            return eng.run_day(d, p, reader)
        finally:
            reader.drop(d.day)
    got = _each(days, one, progress)
    trades = [t for d in days if (d.day, d.symbol) in got for t in got[d.day, d.symbol][0]]
    return trades, {**_info(days, got, reader), 'no_price': sum(v[1] for v in got.values())}


def prepare_sweep(start: date, end: date, p: Dict[str, Any], cache_only: bool = False, budget: Optional[int] = None,
                  progress: Optional[Callable[[int, int], None]] = None, grid: Optional[Dict[str, Any]] = None
                  ) -> Tuple[List[eng.Day], Reader, Dict[str, Any]]:
    """The days on which EVERY contract any setting could sell is saved, so all rows are compared on the same days; the reader
    then answers from disk."""
    grid = grid or eng.SWEEP_GRID
    days = load(start, end, p, cache_only, vix=any(grid.get('vix_mins', ())))
    reader = Reader(request_budget() if budget is None else budget, cache_only)
    wide = eng.widest(p, grid)

    def one(d: eng.Day) -> bool:
        try:
            for con in eng.contracts_for(d, wide):
                reader(con, d.day)
            return True
        finally:
            if d.day < date.today():
                reader.drop(d.day)
    got = _each(days, one, progress)
    return [d for d in days if (d.day, d.symbol) in got], reader, _info(days, got, reader)
