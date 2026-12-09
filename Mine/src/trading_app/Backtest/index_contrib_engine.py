"""Index Contribution Top 5 — the /index-contributors chart as an intraday rule on stock options (2026-12-09).

The user (from the NIFTY INDEX CONTRIBUTION page, Intraday mode): "At 9:30 AM, check the graph — if the green line is on
top, check the positive side; if the red line is on top, the negative side. After the side selection select the top 5
stocks. If the first 5-min candle breaks on the next candle then entry. Exit: target and SL 1:2 percentage, or exit if a
strong body red candle appears. Entry on the stock options."

The day, read as the page reads it (service/index_contrib.py):

* **Points.** A stock's points = k × (price − its 09:15 candle's close) — Intraday mode. k is the stock's multiplier in
  the index (I = Σ k·P), fitted by non-negative least squares on minute differences of `fit_sessions` (4) settled
  sessions, as `index_contrib.fit_multipliers` does — here once a MONTH (`refit`), on the 4 sessions before the month's
  first, since k is a share count and only moves on a rebalance. Green line = Σ of the positive points, red = |Σ of the
  negative|.
* **Side at `decide_at` (09:20; the user's first ask said 09:30, corrected the same day).** Read on the minutes that have
  CLOSED by then (the 09:19 bar's close — the page's 09:20 point is only known at 09:21). Green on top → the positive side (long: CE), red on top → the negative side
  (short: PE). `min_lead` points of lead are needed, else no trade that day.
* **Top N (5)** stocks of that side by points.
* **Entry.** Each stock's first `tf` (5)-minute candle of the day, 09:15-09:19, is the reference (`ref='open'`;
  `ref='after'` = the first candle from `decide_at`); the next `break_bars` (1) candle(s) must trade STRICTLY through its high (long) / low (short), by
  `buffer_pct`. Filled AT the level on the 1-minute bar that crossed it (at the open when that minute opened past it).
  No break in the window → no trade for that stock.
* **Exit**, the first of: stop `sl_pct` % and target `target_pct` % (1 : 2) — **on the OPTION PREMIUM by default**
  (`exit_on='premium'`, 10 % / 20 %, since the user's "move to premium" the same day: decided by the route on the option's
  own 1-minute bars through cpr_option_service._premium_stop, so this engine leaves the stock only the two exits below), or
  with `exit_on='stock'` on the stock's price (0.5 % / 1 % was the first default) — touched on the 1-minute bars from the
  minute after the fill, stop first when one bar touches both, at the open on a gap; a strong opposite `tf` candle at its close (long: red, body ≥ `strong_body_pct` % of its range and ≥
  `strong_min_pct` % of price — `strong_exit`); `square_off` (15:15).
* **The leg is the stock's ATM option** — CE for a long, PE for a short, bought — priced by the route through
  st_bb_rsi_engine.attach_option_legs (Breeze's recorded option minutes). This engine books stock points.

Data: the Fyers 1-minute store (data/minute_candles/fyers_<SYM>.pkl, 2017 →) of the index and each stock — read from
disk only, never fetched here. The constituents are TODAY's list (survivorship: a stock that left the index is not
there; one that joined later fits ≈ 0 before it). Pure: nothing here reaches a broker.
"""
from __future__ import annotations

import os
import pickle
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

DATA_DIR = os.path.join(os.path.dirname(__file__), '..', 'data', 'minute_candles')
OPEN_MIN = 9 * 60 + 15
N_MIN = 375                                     # 09:15 … 15:29

DEFAULTS = dict(decide_at='09:20', top_n=5, min_lead=0.0, tf=5, ref='open', break_bars=1, buffer_pct=0.0,
                sl_pct=10.0, target_pct=20.0, exit_on='premium', strong_exit=True, strong_body_pct=60.0, strong_min_pct=0.1,
                square_off='15:15', direction='both', fit_sessions=4, refit='week')


def _hm(s: str) -> int:
    h, m = str(s).split(':')[:2]
    return int(h) * 60 + int(m) - OPEN_MIN


def _stamp(day: str, m: int) -> str:
    t = OPEN_MIN + m
    return f'{day} {t // 60:02d}:{t % 60:02d}:00'


def read_store(symbol: str, start: str, end: str) -> Optional[pd.DataFrame]:
    """The stored Fyers 1-minute bars of `symbol` from `start` to `end` (inclusive), 09:15-15:29, or None."""
    path = os.path.join(DATA_DIR, f'fyers_{symbol}.pkl')
    if not os.path.exists(path):
        return None
    with open(path, 'rb') as f:
        df = pickle.load(f).get('df')
    if df is None or df.empty:
        return None
    df = df.loc[pd.Timestamp(start):pd.Timestamp(end) + pd.Timedelta(days=1)]
    m = (df.index.hour * 60 + df.index.minute - OPEN_MIN).to_numpy()
    keep = (m >= 0) & (m < N_MIN)
    return df.loc[keep, ['open', 'high', 'low', 'close']]


def decide_minute(p: Dict[str, Any]) -> int:
    """Grid index of the first minute AFTER the decision: "09:20" is stockmojo's 9:20 reading, which includes the
    09:20 minute's close (19 of 19 sides matched its History that way on 2026-12-09, 16 of 19 on the 09:19 close)."""
    return _hm(p['decide_at']) + 1


def break_window(ref1: int, T: int, tf: int, bars: int, sq: int) -> Tuple[int, int]:
    """Minutes the break is looked for in: the `bars` candles after the reference candle, from the decision on (never
    before the side is known). A decision past those candles looks at the `bars` candles from the decision."""
    win0 = max(ref1, T)
    end = ref1 + tf * bars
    if end <= win0:
        end = win0 + tf * bars
    return win0, min(end, sq)


def stored_through(symbol: str) -> Optional[pd.Timestamp]:
    """The last stored bar of `symbol`, or None."""
    path = os.path.join(DATA_DIR, f'fyers_{symbol}.pkl')
    if not os.path.exists(path):
        return None
    with open(path, 'rb') as f:
        df = pickle.load(f).get('df')
    return None if df is None or df.empty else df.index[-1]


def top_up(symbols: Sequence[str], through: str, fetcher=None, pace: float = 0.4,
           progress: Optional[Callable[[int, int, str], None]] = None) -> Dict[str, Any]:
    """Extend each stock's stored Fyers minutes to `through` (YYYY-MM-DD) — only the missing tail, one request a stock.

    The store is filled only by whoever reads it through `get_minute_history`, so stocks nothing else read had stopped
    (19 of NIFTY 50 on 2026-10-30 / 11-30): those days then picked the top 5 from a partial index. Fyers alone (no ICICI
    fallback: Breeze equity minutes carry stray wicks). `fetcher` is the Fyers adapter (tests inject one).
    Returns {'fetched': [...], 'failed': [...], 'current': n}."""
    import time
    from trading_app.Backtest import minute_candle_store as store
    if fetcher is None:
        from trading_app.service.provider_logic import get_fyers_adapter
        fetcher = get_fyers_adapter()
        if fetcher is None:
            raise LookupError('Fyers is not logged in')
    end = pd.Timestamp(through)
    out = {'fetched': [], 'failed': [], 'current': 0}
    for i, s in enumerate(symbols):
        last = stored_through(s)
        if last is not None and last.normalize() >= end and (last.hour * 60 + last.minute >= 15 * 60 + 29
                                                             or end < pd.Timestamp.today().normalize()):
            out['current'] += 1
            continue
        df = store.get_minute_history(fetcher, f'NSE:{s}-EQ', s,
                                      (last or end - pd.Timedelta(days=30)).strftime('%Y-%m-%d'), through,
                                      provider_tag='fyers', retain=False)
        got = stored_through(s)
        (out['fetched'] if got is not None and (last is None or got > last) else out['failed']).append(s)
        if progress:
            progress(i + 1, len(symbols), s)
        time.sleep(pace)
    return out


@dataclass
class DayFrame:
    """One stock's (or the index's) bars of one session on the 375-minute grid (NaN = no bar)."""
    o: np.ndarray
    h: np.ndarray
    l: np.ndarray
    c: np.ndarray


def by_day(df: pd.DataFrame, days: Optional[set] = None) -> Dict[str, DayFrame]:
    out: Dict[str, DayFrame] = {}
    if df is None or df.empty:
        return out
    d = df.index.strftime('%Y-%m-%d').to_numpy()
    m = (df.index.hour * 60 + df.index.minute - OPEN_MIN).to_numpy()
    vals = df[['open', 'high', 'low', 'close']].to_numpy(dtype=np.float64)
    cuts = np.flatnonzero(d[1:] != d[:-1]) + 1
    for a, b in zip(np.r_[0, cuts], np.r_[cuts, len(d)]):
        day = d[a]
        if days is not None and day not in days:
            continue
        arr = np.full((4, N_MIN), np.nan)
        arr[:, m[a:b]] = vals[a:b].T
        out[day] = DayFrame(*arr)
    return out


def _ffill(x: np.ndarray) -> np.ndarray:
    """Forward-fill NaNs; leading NaNs take the first value."""
    ok = ~np.isnan(x)
    if not ok.any():
        return x
    idx = np.where(ok, np.arange(len(x)), 0)
    np.maximum.accumulate(idx, out=idx)
    out = x[idx]
    first = x[ok][0]
    out[:np.argmax(ok)] = first
    return out


def fit_k(index_days: Sequence[np.ndarray], stock_days: Dict[str, Sequence[Optional[np.ndarray]]]) -> Dict[str, Any]:
    """k per stock from ΔI = Σ k ΔP on minute closes (NNLS) — index_contrib.fit_multipliers on grid arrays.
    Minutes used: the index has a bar and ≥ 80 % of the stocks with that session do."""
    from scipy.optimize import nnls
    syms = list(stock_days)
    rows, ys = [], []
    for d, I in enumerate(index_days):
        have = [stock_days[s][d] for s in syms if stock_days[s][d] is not None]
        if not have:
            continue
        cnt = np.sum([~np.isnan(x) for x in have], axis=0)
        use = ~np.isnan(I) & (cnt >= 0.8 * len(have))
        if use.sum() < 30:
            continue
        cols = []
        for s in syms:
            x = stock_days[s][d]
            cols.append(np.diff(_ffill(x)[use]) if x is not None and (~np.isnan(x)).any() else np.zeros(use.sum() - 1))
        rows.append(np.column_stack(cols))
        ys.append(np.diff(I[use]))
    if not rows:
        raise LookupError('no session to fit the weights on')
    A, b = np.vstack(rows), np.concatenate(ys)
    k, _ = nnls(A, b)
    ss = float(((b - b.mean()) ** 2).sum()) or 1.0
    return {'k': {s: float(k[i]) for i, s in enumerate(syms)},
            'r2': round(1 - float(((b - A @ k) ** 2).sum()) / ss, 4)}


def fit_plan(sessions: List[str], start: str, end: str, n: int = 4, refit: str = 'month') -> Dict[str, List[str]]:
    """{period key → the n sessions before the period's first session}, for every period with a session in range.
    The period key is 'YYYY-MM' (refit='month') or the ISO week 'YYYY-Www' (refit='week')."""
    # anchored on the period's FIRST session in the calendar, never the run's From: a day's weights (and so its picks)
    # must not depend on where a run starts (until 2026-12-09 a run from 12-02 fitted December on 11-26…12-01)
    first: Dict[str, int] = {}
    for i, d in enumerate(sessions):
        first.setdefault(period_of(d, refit), i)
    plan: Dict[str, List[str]] = {}
    for d in sessions:
        if d < start or d > end:
            continue
        key = period_of(d, refit)
        i = first[key]
        if key in plan or i < n:
            continue
        plan[key] = sessions[i - n:i]
    return plan


def period_of(day: str, refit: str) -> str:
    if refit == 'week':
        y, w, _ = pd.Timestamp(day).isocalendar()
        return f'{y}-W{w:02d}'
    return day[:7]


def points_at(k: Dict[str, float], c0: Dict[str, float], cT: Dict[str, float]) -> Dict[str, float]:
    """Each stock's Intraday points at the decision: k × (close then − 09:15 close)."""
    return {s: k[s] * (cT[s] - c0[s]) for s in k if s in c0 and s in cT and k[s] > 0}


def choose(points: Dict[str, float], top_n: int, min_lead: float = 0.0, direction: str = 'both'
           ) -> Tuple[Optional[str], List[Tuple[str, float]], float, float]:
    """(side 'long' | 'short' | None, [(stock, points)] of that side's top N, green total, red total)."""
    pos = sum(v for v in points.values() if v > 0)
    neg = -sum(v for v in points.values() if v < 0)
    if abs(pos - neg) < max(min_lead, 1e-9):
        return None, [], pos, neg
    side = 'long' if pos > neg else 'short'
    if direction in ('long', 'buy') and side != 'long' or direction in ('short', 'sell') and side != 'short':
        return None, [], pos, neg
    pick = sorted(((s, v) for s, v in points.items() if (v > 0 if side == 'long' else v < 0)),
                  key=lambda x: -abs(x[1]))[:top_n]
    return side, pick, pos, neg


def trade_day(day: str, f: DayFrame, side: str, p: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """One picked stock on one session → a trade dict (stock points), or None when the reference candle is not
    broken in its window. See the module docstring for the rule."""
    long = side == 'long'
    tf = int(p['tf'])
    T = decide_minute(p)
    sq = _hm(p['square_off'])
    # the reference candle: the first tf-candle starting at/after the decision (on the 09:15 grid), or the day's first
    ref0 = 0 if p['ref'] == 'open' else -(-T // tf) * tf
    ref1 = ref0 + tf
    win0, win1 = break_window(ref1, T, tf, int(p['break_bars']), sq)
    if win0 >= win1:
        return None
    rh, rl = np.nanmax(f.h[ref0:ref1]) if np.isfinite(f.h[ref0:ref1]).any() else np.nan, \
        np.nanmin(f.l[ref0:ref1]) if np.isfinite(f.l[ref0:ref1]).any() else np.nan
    if not np.isfinite(rh) or not np.isfinite(rl):
        return None
    buf = float(p['buffer_pct']) / 100
    level = rh * (1 + buf) if long else rl * (1 - buf)
    ent_m, px = None, None
    for m in range(win0, win1):
        o, h, l = f.o[m], f.h[m], f.l[m]
        if np.isnan(o):
            continue
        if long and h > level:
            ent_m, px = m, max(level, o)
            break
        if not long and l < level:
            ent_m, px = m, min(level, o)
            break
    if ent_m is None:
        return None
    on_stock = p.get('exit_on', 'stock') == 'stock'
    sl = (px * (1 - p['sl_pct'] / 100) if long else px * (1 + p['sl_pct'] / 100)) if on_stock else None
    tg = (px * (1 + p['target_pct'] / 100) if long else px * (1 - p['target_pct'] / 100)) if on_stock else None
    exit_m, xp, reason, intrabar = None, None, None, False
    for m in range(ent_m + 1, sq):
        o, h, l, c = f.o[m], f.h[m], f.l[m], f.c[m]
        if np.isnan(o):
            continue
        if not on_stock:
            pass                                   # SL / target are the premium's (the route's option pricing)
        elif long:
            if o <= sl:
                exit_m, xp, reason = m, o, 'Stop (gap)'
            elif l <= sl:
                exit_m, xp, reason, intrabar = m, sl, 'Stop', True
            elif o >= tg:
                exit_m, xp, reason = m, o, 'Target (gap)'
            elif h >= tg:
                exit_m, xp, reason, intrabar = m, tg, 'Target', True
        else:
            if o >= sl:
                exit_m, xp, reason = m, o, 'Stop (gap)'
            elif h >= sl:
                exit_m, xp, reason, intrabar = m, sl, 'Stop', True
            elif o <= tg:
                exit_m, xp, reason = m, o, 'Target (gap)'
            elif l <= tg:
                exit_m, xp, reason, intrabar = m, tg, 'Target', True
        if exit_m is not None:
            break
        # a tf-candle closes at this minute: the strong opposite candle, not on the entry candle
        if p['strong_exit'] and (m + 1) % tf == 0 and m - tf + 1 > ent_m:
            a = m - tf + 1
            co, cc = f.o[a:m + 1], f.c[a:m + 1]
            ch, cl = f.h[a:m + 1], f.l[a:m + 1]
            if np.isfinite(co).any():
                ko = co[np.isfinite(co)][0]
                kc = cc[np.isfinite(cc)][-1]
                rng = np.nanmax(ch) - np.nanmin(cl)
                body = (ko - kc) if long else (kc - ko)       # against the trade
                if rng > 0 and body > 0 and body >= p['strong_body_pct'] / 100 * rng \
                        and body >= p['strong_min_pct'] / 100 * ko:
                    exit_m, xp, reason = m + 1, kc, 'Strong candle'
                    break
    if exit_m is None:
        last = np.flatnonzero(np.isfinite(f.c[:sq]))
        if not len(last) or last[-1] < ent_m:
            return None
        exit_m, xp, reason = sq, f.c[last[-1]], f'Square-off {p["square_off"]}'
    pnl = (xp - px) if long else (px - xp)
    return {
        'entry_time': _stamp(day, ent_m), 'exit_time': _stamp(day, exit_m),
        'direction': 'BUY' if long else 'SELL', 'type': 'Long' if long else 'Short',
        'entry_price': round(float(px), 2), 'exit_price': round(float(xp), 2), 'level': round(float(px), 2),
        'ref_high': round(float(rh), 2), 'ref_low': round(float(rl), 2),
        'sl_price': round(float(sl), 2) if on_stock else None,
        'target_price': round(float(tg), 2) if on_stock else None,
        'pnl': round(float(pnl), 2), 'pnl_pct': round(float(pnl / px * 100), 2),
        'result': 'WIN' if pnl > 0 else ('LOSS' if pnl < 0 else 'SCRATCH'),
        'exit_reason': reason, 'days_held': 0,
        'intrabar_entry': True, 'intrabar_exit': intrabar,
    }


@dataclass
class Prep:
    """Everything a run or a sweep needs, read once: per session the side, both totals and the ranked picks (up to
    `max_n`), and the picked stock-days' bars."""
    days: List[Dict[str, Any]]
    picks: List[Tuple[str, str, str, int, float, float]]      # (day, symbol, side, rank, points, lead)
    frames: Dict[Tuple[str, str], DayFrame]
    fits: Dict[str, Dict[str, Any]]
    no_data: List[str]
    params: Dict[str, Any]
    calendar: List[Any] = None                                 # every index session read (datetime.date), for pricing
    read: Callable[[str, str, str], Optional[pd.DataFrame]] = None

    def minutes(self, symbol: str, days: Sequence[str]) -> Optional[pd.DataFrame]:
        """The stock's 1-minute bars over `days` (for the option pricer's path reads and its stock exit re-read)."""
        return self.read(symbol, min(days), max(days)) if days else None


def prepare(symbols: Sequence[str], start: str, end: str, params: Optional[Dict[str, Any]] = None,
            index: str = 'NIFTY', read: Callable[[str, str, str], Optional[pd.DataFrame]] = read_store,
            progress: Optional[Callable[[int, int, str], None]] = None, max_n: Optional[int] = None) -> Prep:
    """Read the bars and decide every session's side and picks at `decide_at`. With `max_n` the picks go that deep and
    `min_lead` / `direction` are left to the caller (a sweep filters on them); without it they are the params'."""
    p = {**DEFAULTS, **(params or {})}
    pad = (pd.Timestamp(start) - pd.Timedelta(days=45)).strftime('%Y-%m-%d')
    T = decide_minute(p)
    total = len(symbols) * 2 + 1
    step = [0]

    def tick(what):
        step[0] += 1
        if progress:
            progress(step[0], total, what)

    # the index runs ~45 days past `end` (as far as stored): the option pricer's calendar needs the month's expiry day
    tail = min(pd.Timestamp(end) + pd.Timedelta(days=45), pd.Timestamp.today().normalize()).strftime('%Y-%m-%d')
    ix = read(index, pad, max(end, tail))
    tick(index)
    if ix is None or ix.empty:
        raise LookupError(f'no stored 1-minute bars for {index}')
    ix_days = by_day(ix)
    sessions = sorted(ix_days)
    plan = fit_plan(sessions, start, end, int(p['fit_sessions']), p['refit'])
    fit_days = {d for ds in plan.values() for d in ds}

    # pass 1: each stock's 09:15 close and its close at the decision, every session; its full day on fit sessions
    c0: Dict[str, Dict[str, float]] = {}
    cT: Dict[str, Dict[str, float]] = {}
    fit_arr: Dict[str, Dict[str, np.ndarray]] = {}
    no_data: List[str] = []
    for s in symbols:
        df = read(s, pad, end)
        tick(s)
        if df is None or df.empty:
            no_data.append(s)
            continue
        days = by_day(df)
        c0[s], cT[s], fit_arr[s] = {}, {}, {}
        for d, f in days.items():
            first = np.flatnonzero(np.isfinite(f.c[:T]))
            if len(first):
                c0[s][d] = f.c[first[0]] if first[0] == 0 else np.nan
                cT[s][d] = f.c[first[-1]]
            if d in fit_days:
                fit_arr[s][d] = f.c
        del df, days
    syms = [s for s in symbols if s in c0]

    fits: Dict[str, Dict[str, Any]] = {}
    for key, ds in plan.items():
        try:
            fits[key] = fit_k([ix_days[d].c for d in ds],
                              {s: [fit_arr[s].get(d) for d in ds] for s in syms})
            fits[key]['sessions'] = ds
        except LookupError:
            pass
    fit_arr.clear()

    deep = max_n is not None
    n = int(max_n if deep else p['top_n'])
    days_out: List[Dict[str, Any]] = []
    picks: List[Tuple[str, str, str, int, float, float]] = []
    for d in sessions:
        if d < start or d > end:
            continue
        fit = fits.get(period_of(d, p['refit']))
        if not fit:
            days_out.append({'date': d, 'side': None, 'why': 'no weight fit'})
            continue
        z0 = {s: c0[s][d] for s in syms if d in c0[s] and np.isfinite(c0[s][d])}
        zT = {s: cT[s][d] for s in syms if d in cT[s]}
        # every constituent must have its bars that day AND on the fit's sessions, or the points are a partial index
        # (2026-12-09: 19 of 50 stocks' stored minutes stopped on 10-30 / 11-30, and the day picked SBIN / JIOFIN /
        # M&M… where the whole index read ETERNAL / ICICIBANK / BSE / SBIN / TITAN)
        gone = [s for s in symbols if s not in z0 or s not in zT or s not in fit['k']]
        if gone:
            days_out.append({'date': d, 'side': None, 'why': f'{len(gone)} stocks have no stored bars: '
                             + ', '.join(gone[:8]) + ('…' if len(gone) > 8 else '')})
            continue
        pts = points_at(fit['k'], z0, zT)
        side, pick, pos, neg = (choose(pts, n) if deep else
                                choose(pts, n, float(p['min_lead']), p['direction']))
        days_out.append({'date': d, 'side': side, 'green': round(pos, 2), 'red': round(neg, 2),
                         'picks': [{'symbol': s, 'points': round(v, 2)} for s, v in pick[:int(p['top_n'])]],
                         'r2': fit['r2']})
        for rank, (s, v) in enumerate(pick, 1):
            picks.append((d, s, side, rank, v, abs(pos - neg)))

    # pass 2: each picked stock, its picked sessions only
    want_by: Dict[str, set] = {}
    for d, s, *_ in picks:
        want_by.setdefault(s, set()).add(d)
    frames: Dict[Tuple[str, str], DayFrame] = {}
    for s in symbols:
        want = want_by.get(s)
        if not want:
            tick(s)
            continue
        df = read(s, min(want), max(want))
        tick(s)
        for d, f in (by_day(df, want) if df is not None else {}).items():
            frames[(d, s)] = f
    from datetime import date as _date
    return Prep(days_out, picks, frames,
                {k: {'r2': v['r2'], 'sessions': v['sessions']} for k, v in fits.items()}, no_data, p,
                calendar=[_date.fromisoformat(d) for d in sessions], read=read)


def run(symbols: Sequence[str], start: str, end: str, params: Optional[Dict[str, Any]] = None,
        index: str = 'NIFTY', read: Callable[[str, str, str], Optional[pd.DataFrame]] = read_store,
        progress: Optional[Callable[[int, int, str], None]] = None, prep: Optional[Prep] = None) -> Dict[str, Any]:
    """The whole backtest in stock points. Returns {'trades', 'days', 'fits', 'no_data'}.

    `days` has one row per session: the side, green / red totals at the decision and the picks. `read(sym, a, b)` is
    the bar source (the Fyers store by default; tests pass their own). A `prep` from `prepare(..., max_n=…)` (same
    dates, decide_at, refit) is filtered to these params instead of read again."""
    p = {**DEFAULTS, **(params or {})}
    if prep is None:
        prep = prepare(symbols, start, end, p, index=index, read=read, progress=progress)
    trades: List[Dict[str, Any]] = []
    for d, s, side, rank, v, lead in prep.picks:
        if not _keep(side, rank, lead, p):
            continue
        f = prep.frames.get((d, s))
        if f is None:
            continue
        t = trade_day(d, f, side, p)
        if t:
            t.update(symbol=s, rank=rank, points=round(v, 2))
            trades.append(t)
    trades.sort(key=lambda t: (t['entry_time'], t['rank']))
    return {'trades': trades, 'days': prep.days, 'no_data': prep.no_data, 'fits': prep.fits, 'prep': prep}


def _keep(side: Optional[str], rank: int, lead: float, p: Dict[str, Any]) -> bool:
    if side is None or rank > int(p['top_n']) or lead < max(float(p['min_lead']), 1e-9):
        return False
    d = p['direction']
    return not (d in ('long', 'buy') and side != 'long' or d in ('short', 'sell') and side != 'short')


# ── ⚡ Find Best Params ────────────────────────────────────────────────────────────────────────────────────────────
# The page's decide_at, reference candle and candle size are the rule (the user's 09:20 / first candle); the sweep
# walks the rest. Entry depends only on (break_bars, buffer); the exit on (SL, target, strong candle, square-off);
# top N / min lead / direction only filter the picks. So each picked stock-day is entered once per entry setting and
# its exits for every exit setting come from running min / max arrays (`_exits`), then each filter is a mask.
SWEEP_GRID = dict(
    top_n=(3, 5, 7), min_lead=(0.0, 10.0, 25.0), direction=('both', 'long', 'short'),
    break_bars=(1, 2, 3), buffer_pct=(0.0, 0.1),
    sl_pct=(0.3, 0.5, 0.75, 1.0), rr=(1.5, 2.0, 3.0),
    strong=('off', '60/0.1', '75/0.25'), square_off=('14:30', '15:15'),
)
MIN_TRADES = 30
NEVER = 1e6                       # an SL % no price reaches (premium mode's stock walk)
PREMIUM_GRID = dict(sl_pct=(10.0, 15.0, 20.0, 25.0, 30.0), rr=(1.0, 1.5, 2.0, 3.0))


def _entry(f: DayFrame, side: str, p: Dict[str, Any]) -> Optional[Tuple[int, float, float, float]]:
    """(entry minute, fill, ref high, ref low) as trade_day enters, or None."""
    long = side == 'long'
    tf = int(p['tf'])
    T = decide_minute(p)
    sq = _hm(p['square_off'])
    ref0 = 0 if p['ref'] == 'open' else -(-T // tf) * tf
    ref1 = ref0 + tf
    win0, win1 = break_window(ref1, T, tf, int(p['break_bars']), sq)
    if win0 >= win1:
        return None
    hh, ll = f.h[ref0:ref1], f.l[ref0:ref1]
    if not np.isfinite(hh).any() or not np.isfinite(ll).any():
        return None
    rh, rl = float(np.nanmax(hh)), float(np.nanmin(ll))
    buf = float(p['buffer_pct']) / 100
    level = rh * (1 + buf) if long else rl * (1 - buf)
    o = f.o[win0:win1]
    ok = np.isfinite(o)
    hit = ok & ((f.h[win0:win1] > level) if long else (f.l[win0:win1] < level))
    if not hit.any():
        return None
    j = int(np.argmax(hit))
    m = win0 + j
    return m, (max(level, f.o[m]) if long else min(level, f.o[m])), rh, rl


def _strong_ends(f: DayFrame, long: bool, tf: int, body_pct: float, min_pct: float) -> np.ndarray:
    """Minutes m (a tf-candle's last minute, whose own bar exists) where that candle is strong against the trade."""
    out = []
    for m in range(tf - 1, N_MIN, tf):
        if np.isnan(f.o[m]):
            continue
        a = m - tf + 1
        co, cc = f.o[a:m + 1], f.c[a:m + 1]
        if not np.isfinite(co).any():
            continue
        ko = co[np.isfinite(co)][0]
        kc = cc[np.isfinite(cc)][-1]
        rng = np.nanmax(f.h[a:m + 1]) - np.nanmin(f.l[a:m + 1])
        body = (ko - kc) if long else (kc - ko)
        if rng > 0 and body > 0 and body >= body_pct / 100 * rng and body >= min_pct / 100 * ko:
            out.append(m)
    return np.asarray(out, dtype=np.int64)


def _exits(f: DayFrame, long: bool, ent_m: int, px: float, sl_pcts: np.ndarray, rrs: np.ndarray, sq: int,
           strong_m: Optional[int]) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """For every (sl, rr) pair at once: (pnl points, exit code 0 stop 1 target 2 strong 3 square-off, exit minute),
    each shaped (len(sl_pcts), len(rrs)) — trade_day's walk, read off running extremes."""
    seg = slice(ent_m + 1, sq)
    o = f.o[seg]
    ok = np.isfinite(o)
    n = len(o)
    if long:
        adverse = np.where(ok, np.fmin(o, f.l[seg]), np.inf)
        favour = np.where(ok, np.fmax(o, f.h[seg]), -np.inf)
        run_adv = -np.minimum.accumulate(adverse) if n else adverse
        run_fav = np.maximum.accumulate(favour) if n else favour
        sl = px * (1 - sl_pcts / 100)
        stop_i = np.searchsorted(run_adv, -sl, side='left')          # first i with min ≤ sl
    else:
        adverse = np.where(ok, np.fmax(o, f.h[seg]), -np.inf)
        favour = np.where(ok, np.fmin(o, f.l[seg]), np.inf)
        run_adv = np.maximum.accumulate(adverse) if n else adverse
        run_fav = -np.minimum.accumulate(favour) if n else favour
        sl = px * (1 + sl_pcts / 100)
        stop_i = np.searchsorted(run_adv, sl, side='left')           # first i with max ≥ sl
    tgp = sl_pcts[:, None] * rrs[None, :]
    tg = px * (1 + tgp / 100) if long else px * (1 - tgp / 100)
    tgt_i = np.searchsorted(run_fav, tg if long else -tg, side='left')
    stop_i = np.broadcast_to(stop_i[:, None], tgt_i.shape)
    hit_i = np.minimum(stop_i, tgt_i)                                 # stop wins a shared bar
    is_stop = stop_i <= tgt_i
    strong_i = n if strong_m is None else strong_m - (ent_m + 1)
    code = np.where(hit_i < n, np.where(is_stop, 0, 1), 3)
    code = np.where((hit_i > strong_i) & (strong_i < n), 2, code)
    pnl = np.zeros(code.shape)
    xm = np.zeros(code.shape, dtype=np.int64)
    oc = np.where(ok, o, np.nan)
    hi = np.clip(hit_i, 0, max(n - 1, 0))
    if n:
        bar_o = oc[hi]
        slb = np.broadcast_to(sl[:, None], code.shape)
        if long:
            xs = np.where(bar_o <= slb, bar_o, slb)
            xt = np.where(bar_o >= tg, bar_o, tg)
        else:
            xs = np.where(bar_o >= slb, bar_o, slb)
            xt = np.where(bar_o <= tg, bar_o, tg)
        xp = np.where(code == 0, xs, xt)
        xm = ent_m + 1 + hi
    else:
        xp = np.full(code.shape, np.nan)
    if (code == 2).any():
        kc = f.c[strong_m]
        xp = np.where(code == 2, kc, xp)
        xm = np.where(code == 2, strong_m + 1, xm)
    if (code == 3).any():
        last = np.flatnonzero(np.isfinite(f.c[:sq]))
        xp = np.where(code == 3, f.c[last[-1]] if len(last) else np.nan, xp)
        xm = np.where(code == 3, sq, xm)
    pnl = (xp - px) if long else (px - xp)
    return pnl, code, xm


def _strong_cfg(name: str) -> Optional[Tuple[float, float]]:
    if name in ('off', None, False):
        return None
    a, b = str(name).split('/')
    return float(a), float(b)


def combo_params(c: Dict[str, Any], base: Dict[str, Any]) -> Dict[str, Any]:
    """A sweep row's settings as backtest params (sl/rr → target %, strong → its three boxes)."""
    p = {**base, **{k: c[k] for k in ('top_n', 'min_lead', 'direction', 'break_bars', 'buffer_pct', 'sl_pct',
                                     'square_off')}}
    p['target_pct'] = round(c['sl_pct'] * c['rr'], 4)
    cfg = _strong_cfg(c['strong'])
    p['strong_exit'] = cfg is not None
    if cfg:
        p['strong_body_pct'], p['strong_min_pct'] = cfg
    return p


def score_of(net: float, dd: float, win: float) -> float:
    """Hull Suite's Score: (net ÷ max DD) × (win % ÷ 50), after costs; 0 when net ≤ 0."""
    if net <= 0:
        return 0.0
    return round(net / max(dd, 1.0) * (win / 50.0), 3)


def stats(pnl: Sequence[float]) -> Dict[str, float]:
    """The board's and BACKTEST's figures from one list of ₹ per trade (in entry order)."""
    return _stats(np.asarray(pnl, float))


def _stats(pnl: np.ndarray) -> Dict[str, float]:
    n = len(pnl)
    if not n:
        return dict(trades=0, win=0.0, net=0.0, dd=0.0, pf=0.0, worst=0.0, avg=0.0, wins=0, avg_win=0.0, avg_loss=0.0)
    eq = np.cumsum(pnl)
    dd = float(np.max(np.maximum.accumulate(np.r_[0.0, eq])[1:] - eq)) if n else 0.0
    gw, gl = float(pnl[pnl > 0].sum()), float(-pnl[pnl < 0].sum())
    return dict(trades=n, win=round(100 * float((pnl > 0).mean()), 1), net=round(float(pnl.sum()), 2),
                dd=round(max(dd, 0.0), 2), pf=round(gw / gl, 2) if gl else (99.0 if gw else 0.0),
                worst=round(float(pnl.min()), 2), avg=round(float(pnl.mean()), 2),
                wins=int((pnl > 0).sum()), avg_win=round(gw / max(1, int((pnl > 0).sum())), 2),
                avg_loss=round(-gl / max(1, int((pnl < 0).sum())), 2))


def sweep(prep: Prep, lots_of: Dict[str, int], cost: float = 0.0, grid: Optional[Dict[str, Sequence]] = None,
          progress: Optional[Callable[[int, int, str], None]] = None, keep: int = 40,
          skip: Optional[Callable[[str], bool]] = None) -> Dict[str, Any]:
    """Every combination of `grid` (SWEEP_GRID) on stock ₹ = points × lot (`lots_of[sym]`) − `cost` a trade.
    `skip(entry_time)` → True drops that trade (the route passes the RBI-day windows, as its BACKTEST drops them; a
    dropped trade holds nothing here, since each picked stock trades on its own).
    Returns {'rows': best by Score + best by net (each with its trades for re-pricing), 'combos', 'tested'}."""
    g = {**SWEEP_GRID, **(grid or {})}
    base = prep.params
    tf = int(base['tf'])
    if base.get('exit_on', 'stock') == 'premium':
        # the stock decides only the entry, the strong candle and the square-off; SL / target are walked on the
        # premium by the caller (`PREMIUM_GRID` through legs_at's alt_exits), so here they never hit
        g = {**g, 'sl_pct': (NEVER,), 'rr': (1.0,)}
    sls = np.asarray(g['sl_pct'], float)
    rrs = np.asarray(g['rr'], float)
    picks = [(i, x) for i, x in enumerate(prep.picks) if (x[0], x[1]) in prep.frames and x[2]]
    # trades[(bb, buf, strong, sq)] → arrays over (pick, sl, rr)
    tables: Dict[Tuple, Dict[str, np.ndarray]] = {}
    entry_keys = [(bb, buf) for bb in g['break_bars'] for buf in g['buffer_pct']]
    total = len(entry_keys) * len(picks)
    done = 0
    strong_cache: Dict[Tuple, np.ndarray] = {}
    for bb, buf in entry_keys:
        rows: Dict[Tuple, List] = {}
        for i, (d, s, side, rank, v, lead) in picks:
            done += 1
            if progress and done % 500 == 0:
                progress(done, total, 'stock-days walked')
            f = prep.frames[(d, s)]
            long = side == 'long'
            for sq_s in g['square_off']:
                sq = _hm(sq_s)
                e = _entry(f, side, {**base, 'break_bars': bb, 'buffer_pct': buf, 'square_off': sq_s})
                if e is not None and skip is not None and skip(_stamp(d, e[0])):
                    e = None
                for st in g['strong']:
                    key = (bb, buf, st, sq_s)
                    if e is None:
                        continue
                    ent_m, px, rh, rl = e
                    cfg = _strong_cfg(st)
                    strong_m = None
                    if cfg:
                        ck = (d, s, long, st)
                        ends = strong_cache.get(ck)
                        if ends is None:
                            ends = strong_cache[ck] = _strong_ends(f, long, tf, *cfg)
                        later = ends[(ends - tf + 1 > ent_m) & (ends < sq)]
                        strong_m = int(later[0]) if len(later) else None
                    pnl, code, xm = _exits(f, long, ent_m, px, sls, rrs, sq, strong_m)
                    rows.setdefault(key, []).append((i, ent_m, px, pnl, code, xm))
        for key, lst in rows.items():
            tables[key] = {
                'pick': np.array([r[0] for r in lst]), 'ent_m': np.array([r[1] for r in lst]),
                'px': np.array([r[2] for r in lst]),
                'pnl': np.stack([r[3] for r in lst]), 'code': np.stack([r[4] for r in lst]),
                'xm': np.stack([r[5] for r in lst]),
            }
        strong_cache.clear()

    pk = prep.picks
    day_ix = {d: j for j, d in enumerate(sorted({x[0] for x in pk}))}
    out: List[Dict[str, Any]] = []
    tested = 0
    for (bb, buf, st, sq_s), t in tables.items():
        pi = t['pick']
        side = np.array([pk[i][2] for i in pi])
        rank = np.array([pk[i][3] for i in pi])
        lead = np.array([pk[i][5] for i in pi])
        lot = np.array([lots_of.get(pk[i][1], 1) for i in pi], float)
        order = np.lexsort((rank, t['ent_m'], np.array([day_ix[pk[i][0]] for i in pi])))
        for tn in g['top_n']:
            for ml in g['min_lead']:
                for dr in g['direction']:
                    mask = (rank <= tn) & (lead >= max(ml, 1e-9))
                    if dr == 'long':
                        mask &= side == 'long'
                    elif dr == 'short':
                        mask &= side == 'short'
                    sel = order[mask[order]]
                    if len(sel) < MIN_TRADES:
                        tested += len(sls) * len(rrs)
                        continue
                    for a, slp in enumerate(sls):
                        for b, rr in enumerate(rrs):
                            tested += 1
                            rs = np.round(np.round(t['pnl'][sel, a, b], 2) * lot[sel] - cost, 2)   # as BACKTEST books
                            st_ = _stats(rs)
                            codes = t['code'][sel, a, b]
                            out.append(dict(
                                top_n=tn, min_lead=ml, direction=dr, break_bars=bb, buffer_pct=buf,
                                sl_pct=float(slp), rr=float(rr), target_pct=round(float(slp * rr), 4),
                                strong=st, square_off=sq_s, **st_,
                                score=score_of(st_['net'], st_['dd'], st_['win']),
                                targets=int((codes == 1).sum()), stops=int((codes == 0).sum()),
                                strong_exits=int((codes == 2).sum()), time_exits=int((codes == 3).sum()),
                                _key=((bb, buf, st, sq_s), sel, a, b)))
    by_score = sorted(out, key=lambda r: (-r['score'], -r['net']))[:keep]
    by_net = sorted(out, key=lambda r: -r['net'])[:keep // 2]
    seen, rows_out = set(), []
    for r in by_score + by_net:
        k = tuple(r[x] for x in ('top_n', 'min_lead', 'direction', 'break_bars', 'buffer_pct', 'sl_pct', 'rr',
                                 'strong', 'square_off'))
        if k in seen:
            continue
        seen.add(k)
        tk, sel, a, b = r.pop('_key')
        t = tables[tk]
        r['_trades'] = [_trade_row(pk[t['pick'][j]], t, j, a, b, base, r) for j in sel]
        rows_out.append(r)
    return {'rows': rows_out, 'combos': len(out), 'tested': tested}


def _trade_row(pick, t, j, a, b, base, r) -> Dict[str, Any]:
    d, s, side, rank, v, lead = pick
    long = side == 'long'
    code = int(t['code'][j, a, b])
    pnl = float(t['pnl'][j, a, b])
    px = float(t['px'][j])
    reason = ('Stop', 'Target', 'Strong candle', f"Square-off {r['square_off']}")[code]
    return {'symbol': s, 'rank': rank, 'points': round(v, 2),
            'entry_time': _stamp(d, int(t['ent_m'][j])), 'exit_time': _stamp(d, int(t['xm'][j, a, b])),
            'direction': 'BUY' if long else 'SELL', 'type': 'Long' if long else 'Short',
            'entry_price': round(px, 2), 'exit_price': round(px + pnl if long else px - pnl, 2),
            'pnl': round(pnl, 2), 'pnl_pct': round(pnl / px * 100, 2) if px else 0.0,
            'exit_reason': reason, 'intrabar_entry': True, 'intrabar_exit': code in (0, 1), 'days_held': 0}
