"""Prices for the 🌙 Overnight Option Momentum backtest (Backtest/btst_momentum_engine.py).

An expired weekly is read as 5-minute bars over its whole life (`historical_option_range` on `contract_window`, the ATM
Straddle's own range, so both share what is saved): one ICICI request serves every day of that week, where 1-minute bars
would take one per strike per day. A weekly still listed, or expired less than a week ago, is read a day at a time through
the OI Momentum loader's fetcher (Zerodha / Fyers, then ICICI), which does not save an early "nothing" as final.

Saved prices cost nothing. The rest stops at `request_budget()` ICICI requests a run, newest weeks first; a day still
missing a price is left out and counted, and the next run carries on from there.
"""
from __future__ import annotations

import json
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from trading_app.app.utils.logger import logger
from trading_app.Backtest import btst_momentum_engine as bme
from trading_app.service import oi_momentum_data as omd

# The first day whose weekly options can be read: NIFTY's first weekly; ICICI has no SENSEX option prices before 27 May 2024
SINCE = {'NIFTY': date(2019, 2, 11), 'SENSEX': date(2024, 5, 27)}
EXCHANGE = {'NIFTY': 'NFO', 'SENSEX': 'BFO'}
# SENSEX's weekly expiry weekday by the EXPIRY's own date: Friday, Tuesday, Thursday. Read off the contracts that have prices: Fri 3 Jan 2025
# still expired as planned, and after Tue 26 Aug 2025 came Thu 4 Sep (nothing was listed for Tue 2 Sep).
_BSE_WEEKDAYS = ((date(1900, 1, 1), 4), (date(2025, 1, 4), 1), (date(2025, 9, 1), 3))
_SETTLED_DAYS = 7
_WORKERS = 4
# The strike each day settled on. The search starts from the day before's, so another setting (no expiry days, say) could walk
# to the same strike past others that are not saved. Only a starting point: the prices still decide.
_MARKS = Path(__file__).resolve().parents[1] / '.cache' / 'btst_marks.json'
_marks_lock = threading.Lock()


def _marks_read() -> Dict[str, int]:
    try:
        return json.loads(_MARKS.read_text())
    except (OSError, ValueError):
        return {}


def _marks_add(new: Dict[str, int]) -> None:
    if not new:
        return
    with _marks_lock:
        try:
            _MARKS.parent.mkdir(parents=True, exist_ok=True)
            tmp = _MARKS.with_suffix('.tmp')
            tmp.write_text(json.dumps({**_marks_read(), **new}))
            os.replace(tmp, _MARKS)
        except OSError as e:
            logger.warning('[BTST] strikes not kept: %s', e)


class NotRead(Exception):
    """A price that is not saved and could not be asked for (budget spent, no login, a failed request)."""


def request_budget() -> int:
    """The ICICI quota (~5,000 a day) is shared with the live algos."""
    return 400 if omd.in_market() else 3500


def _index_closes(start: date, end: date, symbol: str = 'NIFTY') -> Dict[date, Dict[int, float]]:
    """The index's 5-minute closes by session, then by the bar's first minute, from the stored 1-minute candles."""
    from trading_app.Backtest import minute_candle_store as store
    entry = store._load_disk(store._cache_key('fyers', symbol))
    if entry is None:
        return {}
    c = entry['df']['close'].astype(float)
    if getattr(c.index, 'tz', None) is not None:
        c = c.tz_localize(None)
    c = c[(c.index >= pd.Timestamp(start)) & (c.index < pd.Timestamp(end) + pd.Timedelta(days=1))]
    c = c.resample('5min', label='left', closed='left').last().dropna()
    minute = c.index.hour * 60 + c.index.minute
    keep = (minute >= bme.OPEN_MIN) & (minute < bme.CLOSE_MIN)
    out: Dict[date, Dict[int, float]] = {}
    for ts, m, v in zip(c.index[keep], minute[keep], c.to_numpy()[keep]):
        out.setdefault(ts.date(), {})[int(m)] = round(float(v), 2)
    return out


def _vix_days(start: date, end: date) -> Dict[date, Tuple[Dict[int, float], Optional[float]]]:
    """{session: (India VIX's 5-minute closes, its average close over the 10 sessions before)}. The stored VIX starts in 2020."""
    closes = _index_closes(start - timedelta(days=30), end, 'INDIAVIX')
    days = sorted(closes)
    last = [closes[d][max(closes[d])] for d in days]
    return {d: (closes[d], sum(last[i - 10:i]) / 10 if i >= 10 else None) for i, d in enumerate(days)}


def _sessions(symbol: str = 'NIFTY') -> Optional[pd.DataFrame]:
    """Every stored session's high, low, close and the 5-day average of closes up to it."""
    from trading_app.Backtest import minute_candle_store as store
    entry = store._load_disk(store._cache_key('fyers', symbol))
    if entry is None:
        return None
    df = entry['df'][['high', 'low', 'close']].astype(float)
    if getattr(df.index, 'tz', None) is not None:
        df = df.tz_localize(None)
    df = df.between_time('09:15', '15:29')
    by = df.groupby(df.index.normalize())
    first = df.index.to_series().groupby(df.index.normalize()).first()
    t = pd.DataFrame({'high': by['high'].max(), 'low': by['low'].min(), 'close': by['close'].last()})
    t = t[(first.dt.hour == 9) & (first.dt.minute < 20)]                    # not an evening (Muhurat) session
    t['avg5'] = t['close'].ewm(span=5).mean()
    return t


def _index_days(symbol: str = 'NIFTY') -> Dict[date, Tuple[float, float, float]]:
    """{session: (the session before's high, its low, the 5-day average of closes up to it)}, over every stored day, so a run's
    From date does not move them."""
    t = _sessions(symbol)
    if t is None:
        return {}
    t = t.shift(1).dropna()
    return {ts.date(): (float(h), float(l), float(a)) for ts, h, l, a in zip(t.index, t['high'], t['low'], t['avg5'])}


def before(symbol: str, day: date) -> Tuple[date, float, float, float]:
    """What the entry filters know on the morning of `day` (algo/overnight_momentum): (the last session stored before it, that
    session's high, low, the 5-day average up to it). LookupError without one."""
    t = _sessions(symbol)
    t = t[t.index < pd.Timestamp(day)] if t is not None else None
    if t is None or t.empty:
        raise LookupError(f'no stored {symbol} candles')
    r = t.iloc[-1]
    return t.index[-1].date(), float(r['high']), float(r['low']), float(r['avg5'])


def vix_before(day: date) -> Tuple[date, float]:
    """(the last session with India VIX before `day`, its average close over the 10 sessions up to it)."""
    closes = _index_closes(day - timedelta(days=30), day - timedelta(days=1), 'INDIAVIX')
    days = sorted(closes)
    if len(days) < 10:
        raise LookupError('no stored India VIX candles')
    return days[-1], sum(closes[d][max(closes[d])] for d in days[-10:]) / 10


def _by_day(raw: Any) -> Dict[date, bme.Bars]:
    """Bars as an adapter returns them → {session: (n, 5) array}, 09:15-15:30 only."""
    from trading_app.Backtest.call_ratio_engine import _frame
    df = _frame(raw)
    if df is None or df.empty:
        return {}
    minute = (df.index.hour * 60 + df.index.minute).to_numpy()
    keep = (minute >= bme.OPEN_MIN) & (minute < bme.CLOSE_MIN)
    table = np.column_stack([minute[keep], df[['open', 'high', 'low', 'close']].to_numpy()[keep]])
    days = df.index.normalize()[keep]
    return {ts.date(): table[days == ts] for ts in days.unique()}


def _five(rows: Optional[List[Dict[str, Any]]]) -> Optional[bme.Bars]:
    """1-minute rows ('time' HH:MM) → 5-minute bars."""
    if not rows:
        return None
    out: Dict[int, List[float]] = {}
    for r in rows:
        m = bme.mins(r['time']) // bme.BAR * bme.BAR
        b = out.get(m)
        if b is None:
            out[m] = [m, r['open'], r['high'], r['low'], r['close']]
        else:
            b[2], b[3], b[4] = max(b[2], r['high']), min(b[3], r['low']), r['close']
    return np.array([out[m] for m in sorted(out)], dtype=float)


class _Reader:
    def __init__(self, budget: int, cache_only: bool, symbol: str = 'NIFTY'):
        self.symbol, self.exchange = symbol, EXCHANGE[symbol]
        self.fetch = omd._Fetcher(symbol, budget, cache_only, self.exchange)       # holds the ICICI login, the budget and the count
        self.failed = 0

    def _spend(self) -> None:
        f = self.fetch
        with f.lock:
            if f.spent >= f.budget:
                raise NotRead('budget')
            f.spent += 1

    def whole(self, expiry: date, strike: int, side: str) -> Dict[date, bme.Bars]:
        """A settled contract's whole life."""
        from trading_app.Backtest.call_ratio_engine import contract_window
        from trading_app.service import icici_data_service as ids
        # A SENSEX weekly's life, one request. contract_window knows NSE's expiry weekdays only.
        frm, to = contract_window(expiry) if self.symbol == 'NIFTY' else (expiry - timedelta(days=12), expiry)
        ad = self.fetch.adapter
        if ad is None or not hasattr(ad, 'historical_option_range'):
            right = 'call' if side == 'CE' else 'put'
            raw = ids._slice_cache_get(f'{self.symbol}:{expiry.isoformat()}:{strike}:{right}:5minute:r:{frm.isoformat()}:{to.isoformat()}')
            if raw is None:
                raise NotRead('not saved')
            return _by_day(raw)
        raw = ad.historical_option_range(self.symbol, expiry, strike, side, frm, to, exchange_code=self.exchange, before_request=self._spend)
        if not raw and ad.last_history_error():
            self.failed += 1
            raise NotRead('failed')
        return _by_day(raw)

    def day(self, expiry: date, strike: int, side: str, day: date) -> Optional[bme.Bars]:
        """One session of a contract still listed or just expired."""
        got = self.fetch.get(expiry, strike, side, day)
        if got is None and (expiry < date.today() or self.fetch.cache_only):
            raise NotRead('not read')
        return _five(got)


def expiry_from(symbol: str, day: date, sessions: List[date], listed: Tuple[date, ...] = ()) -> Optional[date]:
    """The first weekly expiry on/after `day`; one still to come is moved to the date the exchange lists in its week."""
    from trading_app.Backtest.option_selling_engine import _weekly_on_or_after
    if symbol == 'NIFTY':
        exp = _weekly_on_or_after(day, sessions)
    else:
        exp, held = None, set(sessions)
        for n in range(21):
            d = day + timedelta(days=n)
            if d.weekday() != next(w for since, w in reversed(_BSE_WEEKDAYS) if since <= d):
                continue
            if d <= sessions[-1]:                         # a holiday: the session before it
                d = next((x for x in (d - timedelta(days=b) for b in range(6)) if x in held), d)
            if d >= day:
                exp = d
                break
    if exp is not None and sessions and exp > sessions[-1]:
        return max((d for d in listed if exp - timedelta(days=6) <= d <= exp and d >= day), default=exp)
    return exp


def plan(sessions: List[date], start: date, end: date, expiry_day: str, listed: Tuple[date, ...] = (), symbol: str = 'NIFTY'
         ) -> Tuple[Dict[date, List[Tuple[date, Optional[date]]]], Dict[str, int]]:
    """{expiry: [(day, the session it is sold on)]}. The second is None when the option expires that very day."""
    out: Dict[date, List[Tuple[date, Optional[date]]]] = {}
    left = {'expiry_skipped': 0, 'waiting': 0}
    for i, d in enumerate(sessions):
        if not start <= d <= end:
            continue
        expires_today = expiry_from(symbol, d, sessions, listed) == d
        if expires_today and expiry_day == 'skip':
            left['expiry_skipped'] += 1
            continue
        if expires_today and expiry_day == 'same':
            out.setdefault(d, []).append((d, None))
            continue
        if i + 1 >= len(sessions):
            left['waiting'] += 1                         # bought today, sold tomorrow: not finished yet
            continue
        exp = expiry_from(symbol, d + timedelta(days=1), sessions, listed)
        if exp is not None:
            out.setdefault(exp, []).append((d, sessions[i + 1]))
    return out, left


def _listed(symbol: str = 'NIFTY') -> Tuple[date, ...]:
    try:
        from datetime import datetime
        from trading_app.service import icici_symbol_master as ism
        ex = EXCHANGE[symbol]
        return tuple(datetime.strptime(x, '%Y-%m-%d').date() for x in ism.expiries(ism.stock_code(symbol, ex) or symbol, ex))
    except Exception as e:                  # noqa: BLE001 — the calendar's date stands
        logger.warning('[BTST] listed %s expiries unavailable: %s', symbol, e)
        return ()


def load(start: date, end: date, p: Dict[str, Any], budget: Optional[int] = None, cache_only: bool = False,
         progress: Optional[Callable[[int, int], None]] = None) -> Tuple[List[bme.DayData], Dict[str, Any]]:
    """Every session of [start, end] whose options could be marked, oldest first."""
    symbol = p.get('symbol', 'NIFTY')
    step = bme.INDEX[symbol]['step']
    start = max(start, SINCE[symbol])
    if not cache_only:
        for s in (symbol, 'INDIAVIX'):
            omd._top_up(s, min(end + timedelta(days=10), date.today()))
    # Past `end` for the last trades' sale and for where a holiday moved an expiry
    spot = _index_closes(start, end + timedelta(days=21), symbol)
    before, unknown = _index_days(symbol), (None, None, None)
    vix = _vix_days(start, end)
    mark = bme.mins(p['mark_at'])
    sessions = sorted(d for d, c in spot.items() if bme.OPEN_MIN in c)       # an evening (Muhurat) session is not one
    listed = _listed(symbol)
    groups, left = plan(sessions, start, end, p['expiry_day'], listed, symbol)
    reader = _Reader(request_budget() if budget is None else budget, cache_only, symbol)
    total = sum(len(v) for v in groups.values())
    info: Dict[str, Any] = {'sessions': total, 'loaded': 0, 'missing_data': 0, 'missing_days': [], 'budget': reader.fetch.budget, **left}
    target = (p['premium_min'] + p['premium_max']) / 2
    sides = [s for s in bme.SIDES if p['side'] in ('both', s.lower())]
    lock, days, done = threading.Lock(), [], [0]
    marks, found = _marks_read(), {}

    def week(expiry: date) -> None:
        settled = expiry < date.today() - timedelta(days=_SETTLED_DAYS)
        memo: Dict[tuple, Any] = {}                      # this expiry's contracts only: gone when its week is done
        iv = {s: 0.15 for s in sides}

        def bars(strike: int, side: str, day: date) -> Optional[bme.Bars]:
            key = (strike, side) if settled else (strike, side, day)
            if key not in memo:
                memo[key] = reader.whole(expiry, strike, side) if settled else reader.day(expiry, strike, side, day)
            return memo[key].get(day) if settled else memo[key]

        def one(day: date, sold: Optional[date]) -> bme.DayData:
            dd = bme.DayData(day=day, next_day=sold, expiry=expiry, is_expiry=expiry_from(symbol, day, sessions, listed) == day,
                             **dict(zip(('prev_high', 'prev_low', 'avg5'), before.get(day, unknown))),
                             **dict(zip(('vix', 'vix_avg'), vix.get(day, ({}, None)))),
                             spot={d: spot.get(d) or {} for d in (day, sold) if d is not None})
            level = spot[day].get(mark - bme.BAR)
            years = max((expiry - day).days + 0.25, 0.25) / 365
            for side in sides:
                if level is None:
                    dd.why[side] = 'no index price'
                    continue
                price = lambda k, s=side: bme.price_at(bars(k, s, day), mark)
                key = ('' if symbol == 'NIFTY' else symbol + '|') + f'{expiry}|{day}|{side}|{mark}|{target:g}'
                known = marks.get(key)
                at = known or bme.guess_strike(level, years, target, iv[side], side, step)
                px = price(at)
                if px is not None and px > 0.5:          # start again from the volatility that strike really trades at
                    iv[side] = min(max(bme.implied(level, at, years, px, side), 0.05), 1.0)
                    at = known or bme.guess_strike(level, years, target, iv[side], side, step)
                got = bme.choose_strike(price, at, target, side, step=step)
                if got is not None and settled:
                    found[key] = got[0]
                if got is None:
                    dd.why[side] = 'no option prices'
                elif not p['premium_min'] <= got[1] <= p['premium_max']:
                    dd.why[side] = 'none in the premium range'
                else:
                    dd.marked[side] = bme.Marked(got[0], got[1], bars(got[0], side, day),
                                                 None if sold is None else _or_empty(bars(got[0], side, sold)))
            return dd

        for day, sold in groups[expiry]:
            try:
                dd = one(day, sold)
            except NotRead:
                dd = None
            with lock:
                done[0] += 1
                if dd is None:
                    info['missing_data'] += 1
                    info['missing_days'].append(day.isoformat())
                else:
                    days.append(dd)
                if progress:
                    progress(done[0], total)

    with ThreadPoolExecutor(max_workers=_WORKERS) as pool:
        list(pool.map(week, sorted(groups, reverse=True)))
    days.sort(key=lambda d: d.day)
    _marks_add({k: v for k, v in found.items() if marks.get(k) != v})
    info.update(loaded=len(days), requests=reader.fetch.spent, failed=reader.failed, missing_days=sorted(info['missing_days'])[-20:],
                cache_only=reader.fetch.adapter is None)
    return days, info


def _or_empty(b: Optional[bme.Bars]) -> bme.Bars:
    return b if b is not None else np.empty((0, 5))
