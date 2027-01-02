"""Find Best Params for the Hull Suite System (Backtest/hull_suite_engine.py).

Built like MA Cross + HTF's sweep (ma_htf_optimise.py), and its board is the same Simple
Trader one (`mode='strategy'`), so the page renders and "uses" a row the same way. Two
stages, both on INDEX points:

  1. the grid — every combination of the numbers the rule turns on: the three Hull lengths,
     the pullback lookback, how many candles the break may take, and the target;
  2. the walk — from the best WALK_SEEDS rows of the grid, every other box on the page
     (slope bars, slow-line agreement, pullback nearness, stop placement and buffer, max
     risk, breakeven, direction, session, trades a day) is tried one at a time and a value is
     kept when it ranks better, for up to WALK_PASSES passes.

`optimise_timeframes` runs both stages once per chart in TIMEFRAMES (3, 5 and 15 minutes; a
15-minute chart is a different set of candles and the Hull lengths mean something else on it,
so each timeframe gets its own grid and walk) and ranks every row together, each carrying its
`timeframe`. Premium and the capital boxes only change how a trade is priced, so they are held
as set. `verify_on_option` then books the current settings and each chart's best SHORTLIST rows on
the option as the run does, tries the premium exits of `premium_exits` on every row but the page's
own, and keeps the TF_ROWS best, so the board shows what BACKTEST shows (2026-12-25).
"""
from __future__ import annotations

import itertools
from typing import Any, Callable, Dict, List, Optional

import pandas as pd

from trading_app.Backtest.hull_suite_engine import STOP_MODES, HullSuiteEngine
from trading_app.Backtest.st_bb_rsi_engine import (
    MAX_OPTION_LEGS, MIN_BOARD_TRADES, MIN_TRADES, _parse_hhmm, attach_option_legs, delay_kw, brokerage_for, return_dd,
    rupee_card, summarise)
from trading_app.Backtest.optimise_common import hhmm as _hhmm

GRID = [
    ('slow_len', (100, 200, 300)),
    ('medium_len', (50, 100)),
    ('fast_len', (20, 50)),
    ('pullback_bars', (0, 12, 24)),
    ('max_wait', (2, 3, 5)),
    ('rr', (1.0, 1.5, 2.0, 3.0, 0.0)),
]
NAMES = [n for n, _ in GRID]
WALK = [
    ('slope_bars', (1, 2, 3)),
    ('slow_slope', (True, False)),
    ('pullback_pct', (0.05, 0.1, 0.2)),
    ('stop_mode', STOP_MODES),
    ('stop_buffer', (0.0, 5.0, 10.0, 15.0, 20.0)),
    ('max_risk', (0.0, 40.0, 60.0, 80.0)),
    ('rr', (1.0, 1.5, 2.0, 2.5, 3.0, 0.0)),
    ('breakeven_rr', (0.0, 0.5, 0.75, 1.0, 1.5)),
    ('lock_to_rr', (0.0, 0.25, 0.5, 1.0)),
    ('trail_atr', (0.0, 4.0, 6.0)),
    ('direction', ('both', 'long', 'short')),
    ('entry_start', ('09:20', '09:30', '09:45')),
    ('entry_end', ('12:30', '13:30', '14:30')),
    ('exit_cutoff', ('14:00', '14:30', '15:00', '15:15')),
    ('max_trades_per_day', (1, 2, 3)),
    # The day filters (2026-12-25). Option-priced on the 40 leading rows of each chart, NIFTY 2020-26, on average: the
    # first helped 3m and 15m, the second 3m and 5m, the third 15m; each in 2020-22 and in 2023-26, and at the
    # thresholds on either side of these.
    ('prev_range', (0.0, 1.3, 1.5)),
    ('today_range', (0.0, 0.3, 0.35)),
    ('vix_rise', (0.0, 10.0)),
]
_CLOCK = {'entry_start', 'entry_end', 'exit_cutoff'}
_INT = {'slow_len', 'medium_len', 'fast_len', 'pullback_bars', 'max_wait', 'slope_bars', 'max_trades_per_day'}
_MIN = {'slow_len': 2, 'medium_len': 2, 'fast_len': 2, 'max_wait': 1, 'slope_bars': 1, 'max_trades_per_day': 1}
_STR = {'stop_mode', 'direction'}
_BOOL = {'slow_slope'}
# What `signals()` reads: a run that only changes the exit reuses the entries of the last one.
_SIGNAL_KEYS = ('slow_len', 'medium_len', 'fast_len', 'slope_bars', 'slow_slope', 'pullback_bars',
                'pullback_pct', 'direction', 'entry_start', 'entry_end', 'prev_range', 'today_range', 'vix_rise')
PREMIUM_KEYS = ['sl_pct', 'prem_be_pct', 'prem_lock_pct']      # the premium exit each option-priced row carries
WALK_SEEDS = 8          # best grid rows the walk starts from
WALK_PASSES = 2         # most passes over the walk's fields per seed
BOARD_ROWS = 15         # rows of a single board, each re-priced on the option beside the current settings
MIN_WIN = 30.0          # a 1:1.5-2 breakout wins ~35-45 % of the time
RANK_BY = 'score'       # win % × net ÷ DD (`score`); see below
# The ranking (2026-12-04, the user: "high win % and P&L, then less Max DD"): net ÷ max DD alone
# topped the board with no-target rows winning 13-20 % of the time, and the page then re-sorted it
# on net ₹ — rows that paid brokerage three times their net. A percentile blend of the three went
# the other way (70 %-win rows at a 0.5 R target that net nearly nothing after costs). So:
#     score = (net ÷ max DD) × (win % ÷ 50)          net and DD after costs
# On the option board net is the ₹ after brokerage and DD the ₹ drawdown (the results cards'); the
# index sweep charges COST_PTS index points a trade (~₹100 brokerage on a NIFTY lot at the ≈0.6
# delta of a 250 premium) and reads its DD on that cost-charged equity, so a busy row pays for it.
COST_PTS = 2.5
WIN_PIVOT = 50.0


def balanced_score(net: float, dd: float, win: float) -> float:
    """(net ÷ max drawdown) × (win % ÷ WIN_PIVOT); a losing row keeps its plain (negative) net ÷ DD."""
    dd = abs(dd or 0.0)
    rdd = (net / dd) if dd > 0 else (999.0 if net > 0 else 0.0)
    return round(rdd * (win or 0.0) / WIN_PIVOT if net > 0 else rdd, 3)


def _costed(trades) -> tuple:
    """(net, max drawdown) of the trades in index points with COST_PTS charged on each."""
    eq = peak = dd = 0.0
    for t in trades:
        eq += float(t['pnl']) - COST_PTS
        peak = max(peak, eq)
        dd = max(dd, peak - eq)
    return round(eq, 2), round(dd, 2)


def _passes(r: Dict[str, Any], min_board: int = MIN_BOARD_TRADES) -> bool:
    return (r['win_rate'] >= MIN_WIN and r.get('recent_pnl', 0) > 0 and r.get('net_rs', r['total_pnl']) > 0
            and r['total_trades'] >= min_board)


def _rank_key(r: Dict[str, Any]):
    return (-r['score'], -r.get('net_rs', r.get('net_cost', r['total_pnl'])), abs(r.get('max_dd_rs', r['max_drawdown'])))


def rank_rows(rows: List[Dict[str, Any]], current: Optional[Dict[str, Any]] = None,
              min_board: int = MIN_BOARD_TRADES):
    """rank_quality's shape (rows that pass first; every row when fewer than 5 pass; the current
    settings' `rank`), ordered on `score`."""
    kept = [r for r in rows if _passes(r, min_board)]
    pool = sorted(kept if len(kept) >= 5 else rows, key=_rank_key)
    if current is not None:
        current['rank'] = (1 + sum(1 for r in pool if _rank_key(r) < _rank_key(current))) if (
            _passes(current, min_board) or len(kept) < 5) else None
    return pool, len(kept)
TIMEFRAMES = ('3minute', '5minute', '15minute')   # 1 / 2 minute cost 3-5x the simulation; the video's is 5


def tf_minutes(tf: str) -> int:
    """Minutes per candle of an interval value ('minute' is 1, as on the Timeframe box)."""
    digits = ''.join(ch for ch in str(tf) if ch.isdigit())
    return int(digits) if digits else (1 if str(tf) in ('minute', '1minute') else 5)


def walk_size() -> int:
    return WALK_SEEDS * WALK_PASSES * sum(len(v) - 1 for _, v in WALK)


def grid_size() -> int:
    n = 1
    for _, vals in GRID:
        n *= len(vals)
    return n


def build(df: pd.DataFrame, d: Dict[str, Any], minutes_per_bar: int,
          minutes: Optional[pd.DataFrame] = None) -> HullSuiteEngine:
    """The engine the run route builds for the same payload."""
    return HullSuiteEngine(
        df=df,
        minutes=minutes if minutes_per_bar > 1 else None,
        slow_len=int(d.get('slow_len', 200) or 200),
        medium_len=int(d.get('medium_len', 100) or 100),
        fast_len=int(d.get('fast_len', 50) or 50),
        slope_bars=int(d.get('slope_bars', 2) or 2),
        slow_slope=bool(d.get('slow_slope', True)),
        pullback_bars=int(d.get('pullback_bars', 12) or 0),
        pullback_pct=float(d.get('pullback_pct', 0.1) or 0),
        max_wait=int(d.get('max_wait', 3) or 3),
        stop_mode=str(d.get('stop_mode', 'signal')),
        stop_buffer=float(d.get('stop_buffer', 0) or 0),
        max_risk=float(d.get('max_risk', 0) or 0),
        rr=float(d.get('rr', 1.5) or 0),
        breakeven_rr=float(d.get('breakeven_rr', 0) or 0),
        lock_to_rr=float(d.get('lock_to_rr', 0) or 0),
        trail_atr=float(d.get('trail_atr', 0) or 0),
        direction=str(d.get('direction', 'both')),
        entry_start=d.get('entry_start', '09:20'),
        entry_end=d.get('entry_end', '14:30'),
        exit_cutoff=d.get('exit_cutoff', '15:15'),
        max_trades_per_day=int(d.get('max_trades_per_day', 2) or 2),
        bar_minutes=minutes_per_bar,
        prev_range=float(d.get('prev_range', 0) or 0),
        today_range=float(d.get('today_range', 0) or 0),
        vix_rise=float(d.get('vix_rise', 0) or 0),
        vix=d.get('_vix'),
    )


def _memo(eng: HullSuiteEngine) -> None:
    """The lines depend only on the three lengths, the entries only on `_SIGNAL_KEYS`: each set
    is computed once for the sweep."""
    lines: Dict[tuple, Dict[str, Any]] = {}
    sigs: Dict[tuple, Dict[str, Any]] = {}
    raw_ind, raw_sig = eng.indicators, eng.signals

    def indicators():
        key = (eng.slow_len, eng.medium_len, eng.fast_len)
        if key not in lines:
            lines[key] = raw_ind()
        return lines[key]

    def signals():
        key = tuple(getattr(eng, k) for k in _SIGNAL_KEYS)
        if key not in sigs:
            sigs[key] = raw_sig()
        return sigs[key]
    eng.indicators, eng.signals = indicators, signals


def apply_row(eng: HullSuiteEngine, row: Dict[str, Any]) -> None:
    for k in NAMES + [n for n, _ in WALK]:
        if k not in row:
            continue
        v = row[k]
        if k in _CLOCK:
            setattr(eng, k, _parse_hhmm(v, getattr(eng, k)))
        elif k in _STR:
            setattr(eng, k, str(v))
        elif k in _BOOL:
            setattr(eng, k, bool(v))
        elif k in _INT:
            setattr(eng, k, max(_MIN.get(k, 0), int(v)))
        else:
            setattr(eng, k, max(0.0, float(v)))
    if eng.stop_mode not in STOP_MODES:
        eng.stop_mode = 'signal'


def _row_params(eng: HullSuiteEngine) -> Dict[str, Any]:
    out = {k: getattr(eng, k) for k in NAMES}
    for k, _ in WALK:
        out[k] = _hhmm(getattr(eng, k)) if k in _CLOCK else getattr(eng, k)
    return out


def _trades(eng: HullSuiteEngine, from_date: str) -> List[Dict[str, Any]]:
    trades = eng.simulate()
    return [t for t in trades if t['entry_time'][:10] >= from_date] if from_date else trades


def _signature(trades) -> int:
    return hash(tuple((t['entry_time'], t['exit_time'], t['type'], t['pnl']) for t in trades))


def optimise(df: pd.DataFrame, data: Dict[str, Any], minutes_per_bar: int, from_date: str = '',
             minutes: Optional[pd.DataFrame] = None, top: int = BOARD_ROWS,
             progress: Optional[Callable] = None) -> Dict[str, Any]:
    eng = build(df, data, minutes_per_bar, minutes)
    _memo(eng)
    days = sorted({str(t)[:10] for t in eng.df.index if str(t)[:10] >= from_date})
    cut = days[int(len(days) * 0.7)] if days else ''
    held = _row_params(eng)                             # the page's own settings

    def rank_key(r):                                    # rank_rows' order, passing rows first
        return (not _passes(r),) + _rank_key(r)

    scored: Dict[tuple, Dict[str, Any]] = {}

    def score(params):
        key = tuple(params[k] for k in sorted(params))
        if key in scored:
            return scored[key]
        apply_row(eng, params)
        trades = _trades(eng, from_date)
        sm = summarise(trades)
        sm.update(params)
        sm['recent_pnl'] = round(sum(t['pnl'] for t in trades if t['entry_time'][:10] >= cut), 2)
        sm['ret_dd'] = return_dd(sm)
        sm['net_cost'], sm['dd_cost'] = _costed(trades)
        sm['score'] = balanced_score(sm['net_cost'], sm['dd_cost'], sm['win_rate'])
        sm['_sig'] = _signature(trades)
        scored[key] = sm
        return sm

    current = dict(score(held))
    total = grid_size() + walk_size()
    done = 0
    for combo in itertools.product(*[v for _, v in GRID]):
        score({**held, **dict(zip(NAMES, combo))})
        done += 1
        if progress and done % 10 == 0:
            progress(done, total)

    # The walk: one field at a time from the best grid rows, keeping a value that ranks better.
    grid_rows = sorted((r for r in scored.values() if r['total_trades'] >= MIN_TRADES), key=rank_key)
    seeds, seen = [], set()
    for r in grid_rows:
        if r['_sig'] not in seen:
            seen.add(r['_sig'])
            seeds.append(r)
        if len(seeds) >= WALK_SEEDS:
            break
    for seed in seeds:
        best = seed
        for _ in range(WALK_PASSES):
            moved = False
            for k, vals in WALK:
                for v in vals:
                    if v == best[k]:
                        continue
                    cand = score({**{n: best[n] for n in held}, k: v})
                    done += 1
                    if progress and done % 10 == 0:
                        progress(min(done, total), total)
                    if cand['total_trades'] >= MIN_TRADES and rank_key(cand) < rank_key(best):
                        best, moved = cand, True
            if not moved:
                break
    if progress:
        progress(total, total)

    # One row per distinct set of trades: a box the rule ignores (pullback nearness with the
    # lookback off, say) would otherwise fill the board with copies of the same run.
    rows, seen = [], set()
    for r in sorted((r for r in scored.values() if r['total_trades'] >= MIN_TRADES), key=rank_key):
        if r['_sig'] in seen:
            continue
        seen.add(r['_sig'])
        rows.append({k: v for k, v in r.items() if k != '_sig'})
    current.pop('_sig', None)
    ordered, passed = rank_rows(rows, current)
    swept = list(dict.fromkeys(NAMES + [k for k, _ in WALK]))
    return {'total_combos_tested': len(scored), 'qualified': len(rows), 'passed': passed,
            'min_win': MIN_WIN, 'results': ordered[:top], 'best': ordered[0] if ordered else None,
            'recent_from': cut, 'min_trades': MIN_TRADES, 'min_board_trades': MIN_BOARD_TRADES,
            'positional': False, 'rank_by': RANK_BY,
            'mode': 'strategy', 'strategy': 'hull_suite', 'swept': swept, 'current': current}


def score_current(df: pd.DataFrame, data: Dict[str, Any], minutes_per_bar: int, from_date: str = '',
                  minutes: Optional[pd.DataFrame] = None) -> Dict[str, Any]:
    """Just the page's own settings, scored like a board row (for a timeframe not swept)."""
    eng = build(df, data, minutes_per_bar, minutes)
    days = sorted({str(t)[:10] for t in eng.df.index if str(t)[:10] >= from_date})
    cut = days[int(len(days) * 0.7)] if days else ''
    trades = _trades(eng, from_date)
    out = summarise(trades)
    out.update(_row_params(eng))
    out['recent_pnl'] = round(sum(t['pnl'] for t in trades if t['entry_time'][:10] >= cut), 2)
    out['ret_dd'] = return_dd(out)
    out['net_cost'], out['dd_cost'] = _costed(trades)
    out['score'] = balanced_score(out['net_cost'], out['dd_cost'], out['win_rate'])
    return out


TF_ROWS = 10            # rows per timeframe board
SHORTLIST = 40          # index rows of each chart booked on the option; the index's order is not the option's


def optimise_timeframes(bars_for: Callable[[str], Optional[pd.DataFrame]], data: Dict[str, Any],
                        from_date: str = '', minutes: Optional[pd.DataFrame] = None, top: int = TF_ROWS,
                        progress: Optional[Callable] = None,
                        timeframes=TIMEFRAMES) -> Dict[str, Any]:
    """`optimise` on every chart in `timeframes`, each with its own grid and walk and its own board
    (`tf_boards`, Candle Breakout's layout: best `top` of each timeframe). Every row carries its
    `timeframe`; each board's `current` is the page's settings on that chart. `results` is every
    board's rows together and `current` the page's settings on the page's own timeframe (scored
    even when it is not one of `timeframes`)."""
    page_tf = str(data.get('interval') or '5minute')
    page_tf = {'1minute': 'minute'}.get(page_tf, page_tf)
    tfs = [tf for tf in timeframes if bars_for(tf) is not None]
    each = grid_size() + walk_size()
    boards: List[Dict[str, Any]] = []
    current: Optional[Dict[str, Any]] = None
    for n, tf in enumerate(tfs):
        tick = ((lambda d, t, n=n, tf=tf: progress(n * each + min(d, each), len(tfs) * each, timeframe=tf))
                if progress else None)
        res = optimise(bars_for(tf), dict(data, interval=tf), tf_minutes(tf), from_date, minutes,
                       top=max(top, SHORTLIST), progress=tick)
        for r in res['results'] + ([res['current']] if res.get('current') else []):
            r['timeframe'] = tf
        res['timeframe'] = tf
        res['shortlist'], res['results'] = res['results'], res['results'][:top]
        res['swept'] = ['timeframe'] + res['swept']
        boards.append(res)
        if tf == page_tf:
            current = res['current']
    if current is None and bars_for(page_tf) is not None:
        current = dict(score_current(bars_for(page_tf), data, tf_minutes(page_tf), from_date, minutes),
                       timeframe=page_tf)
    return _combined(boards, current, page_tf)


def _combined(boards: List[Dict[str, Any]], current: Optional[Dict[str, Any]], page_tf: str) -> Dict[str, Any]:
    rows = [r for b in boards for r in b['results']]
    return {'total_combos_tested': sum(b['total_combos_tested'] for b in boards),
            'qualified': sum(b['qualified'] for b in boards), 'passed': sum(b['passed'] for b in boards),
            'min_win': MIN_WIN, 'results': rows, 'best': None,
            'recent_from': boards[-1]['recent_from'] if boards else '', 'min_trades': MIN_TRADES,
            'min_board_trades': MIN_BOARD_TRADES, 'positional': False, 'rank_by': RANK_BY,
            'mode': 'strategy', 'strategy': 'hull_suite',
            'swept': list(dict.fromkeys(['timeframe'] + NAMES + [k for k, _ in WALK]
                                        + [k for b in boards for k in b['swept']])), 'current': current,
            'page_timeframe': page_tf, 'timeframes': [b['timeframe'] for b in boards], 'tf_boards': boards}


COLD_LEGS_MARKET = 150     # option legs a board may fetch from Breeze in market hours (5,000/day shared with the algos)
COLD_LEGS_AFTER = 800      # ...and after hours (~2-4 requests a leg); a re-run carries on from the cache


def cold_leg_cap(now=None) -> int:
    from datetime import datetime
    from zoneinfo import ZoneInfo
    now = now or datetime.now(ZoneInfo('Asia/Kolkata'))
    hm = now.hour * 60 + now.minute
    return COLD_LEGS_MARKET if now.weekday() < 5 and 9 * 60 <= hm < 15 * 60 + 45 else COLD_LEGS_AFTER


# (premium lock when up %, lock at %) tried on every row, beside no lock
PREMIUM_LOCKS = ((0.0, 0.0), (15.0, 5.0), (20.0, 3.0), (30.0, 10.0))
PREMIUM_SL = (20.0, 25.0)


def premium_exits(data: Dict[str, Any]) -> List[tuple]:
    """[(stop %, lock when up %, lock at %)] a board row is tried with, the page's own first. A stop is never looser
    than the page's, so fitting one cannot make the worst trade worse than the page's stop allows."""
    num = lambda k: max(0.0, min(90.0, float(data.get(k) or 0)))      # noqa: E731
    page = (num('sl_pct'), num('prem_be_pct'), num('prem_lock_pct'))
    stops = [page[0]] + [x for x in PREMIUM_SL if page[0] <= 0 or x < page[0]]
    return list(dict.fromkeys([page] + [(sl, be, lock) for sl in stops for be, lock in PREMIUM_LOCKS]))


def _leg_key(t: Dict[str, Any], bar: int) -> tuple:
    """Everything the option pricing reads off an index trade."""
    return (bar,) + tuple(t.get(k) for k in ('entry_time', 'type', 'entry_price', 'level', 'exit_time', 'exit_price',
                                             'intrabar_entry', 'intrabar_exit', 'exit_reason'))


def price_pool(symbol: str, lists, premium: float, calendar, minutes: Optional[pd.DataFrame], cap: int,
               exits: List[tuple], progress: Optional[Callable] = None, delay: Optional[Dict[str, float]] = None) -> tuple:
    """({leg key: the trade priced with no premium stop, every pair of `exits` beside it in `alt_exits`}, counts).
    `lists` is [(trades, bar_minutes)] over all rows: they share most trades, so each is priced once. The cache is
    read first; of the trades whose candles were never read the newest `cap` go to Breeze, the rest wait for a later
    run. At most MAX_OPTION_LEGS go into one pricing call, which drops the oldest past that: until 2026-12-25 a 3m
    board's older trades fell off there and were reported as "not priced yet"."""
    union: Dict[tuple, Dict[str, Any]] = {}
    for trades, bar in lists:
        for t in trades:
            union.setdefault(_leg_key(t, bar), t)
    alt = [(sl, 0.0, be, lock) for sl, be, lock in exits]
    pool: Dict[tuple, Dict[str, Any]] = {}
    lot = None

    def price(keys, **kw):
        nonlocal lot
        unread = []
        for bar in sorted({k[0] for k in keys}):
            mine = [k for k in keys if k[0] == bar]
            for n in range(0, len(mine), MAX_OPTION_LEGS):
                part = mine[n:n + MAX_OPTION_LEGS]
                priced, info = attach_option_legs(symbol, [dict(union[k], _k=k) for k in part], premium or None, bar,
                                                  None, calendar=calendar, index_minutes=minutes, alt_exits=alt, **(delay or {}), **kw)
                pool.update((p['_k'], p) for p in priced)
                lot = info.get('lot') or lot
                unread += ([part[i] for i in info['not_cached']] if 'not_cached' in info
                           else [k for k in part if k not in pool])
        return unread

    cold = sorted(price(list(union), cache_only=True), key=lambda k: k[1], reverse=True)
    todo = cold[:max(0, int(cap))]
    for n in range(0, len(todo), 40):
        if progress:
            progress(n, len(todo))
        price(todo[n:n + 40])
    if progress:
        progress(len(todo), len(todo))
    return pool, {'trades': len(union), 'cold': len(cold), 'fetched': len(todo), 'left': len(cold) - len(todo),
                  'lot': lot}


def _with_exit(t: Dict[str, Any], n: int) -> Dict[str, Any]:
    """The pooled trade under exit `n`, as `attach_option_legs` books that stop."""
    hit = (t.get('alt_exits') or {n: None})[n]
    out = {k: v for k, v in t.items() if k not in ('alt_exits', '_k')}
    if hit:
        pnl = round(hit['exit'] - t['entry_premium'], 2)
        out.update(exit_premium=hit['exit'], pnl=pnl, exit_reason=hit['kind'],
                   exit_time=f"{t['entry_time'][:10]} {hit['time']}:00",
                   result='WIN' if pnl > 0 else ('LOSS' if pnl < 0 else 'SCRATCH'))
    return out


def _best_exit(legs: List[Dict[str, Any]], count: int, data: Dict[str, Any], lot: Optional[int]) -> int:
    """The exit (of `count`) whose book scores highest at the page's lots, after brokerage."""
    lots = max(1, int(data.get('lots', 1) or 1))
    qty, brok = (float(data.get('lot_value') or 0) or lot or 65) * lots, brokerage_for(lots)
    best, at = None, 0
    for n in range(count):
        pts = [(h['exit'] - t['entry_premium']) if (h := (t.get('alt_exits') or {n: None})[n]) else t['pnl']
               for t in legs]
        eq = peak = dd = 0.0
        for p in pts:
            eq += p * qty - brok
            peak = max(peak, eq)
            dd = max(dd, peak - eq)
        sc = balanced_score(eq, dd, 100.0 * sum(1 for p in pts if p > 0) / len(pts)) if pts else 0.0
        if best is None or sc > best:
            best, at = sc, n
    return at


def verify_timeframes(res: Dict[str, Any], bars_for: Callable[[str], Optional[pd.DataFrame]],
                      data: Dict[str, Any], symbol: str, calendar, start_date: str,
                      minutes: Optional[pd.DataFrame] = None, progress: Optional[Callable] = None,
                      cold_cap: Optional[int] = None) -> None:
    """`verify_on_option` on each timeframe's shortlist, on its own chart, cut to the rows its board shows, then the
    combined rows rebuilt. The page's settings on a timeframe outside the sweep are priced on their own. Every row's
    option legs are read once, together (`price_pool`, at most `cold_cap` cold legs fetched)."""
    boards = res['tf_boards']
    cur = res.get('current')
    page_tf = res.get('page_timeframe', '')
    jobs = [(b, b['timeframe'], b.pop('shortlist', b['results']), len(b['results'])) for b in boards]
    lone = None
    if cur is not None and not any(b.get('current') is cur for b in boards):
        lone = {'current': cur, 'swept': res['swept'], 'recent_from': res.get('recent_from', '')}
        jobs.append((lone, cur['timeframe'], [], 0))
    lists = []
    for b, tf, rows, _ in jobs:
        b['results'] = rows
        lists.append(_row_trades(b, bars_for(tf), data, tf_minutes(tf), start_date, minutes))
    pool, stats = price_pool(symbol, [x for li in lists for x in li], float(data.get('premium') or 0), calendar, minutes,
                             cold_leg_cap() if cold_cap is None else cold_cap, premium_exits(data), delay=delay_kw(data),
                             progress=(lambda k, m: progress(k, m, stage='fetching option candles')) if progress else None)
    for n, ((b, tf, rows, shown), trades) in enumerate(zip(jobs, lists)):
        if progress:
            progress(n, len(jobs), timeframe=tf)
        _book_rows(b, trades, pool, data, stats['lot'])
        b['results'] = b['results'][:shown]
    if progress:
        progress(len(jobs), len(jobs))
    cur = lone['current'] if lone else next((b['current'] for b in boards if b['timeframe'] == page_tf), None)
    res.update(_combined(boards, cur, page_tf), basis='option',
               verified=sum(b.get('verified', 0) for b in boards), option_cache=stats)


LATER_MIN_SESSIONS = 250     # sessions the later-years check needs on each side of its split


def _later_figures(trades: List[Dict[str, Any]], data: Dict[str, Any], lot: Optional[int]) -> Dict[str, Any]:
    """The board's own figures for one stretch of booked trades."""
    out = summarise(trades)
    out.update(rupee_card(trades, data, lot))
    out['worst_rs'] = round(min((t['pnl_rupees'] for t in trades), default=0.0))
    out['score'] = balanced_score(out['net_rs'], out['max_dd_rs'], out['win_rate'])
    return {k: out[k] for k in ('score', 'total_trades', 'win_rate', 'net_rs', 'max_dd_rs', 'profit_factor', 'worst_rs')}


def later_check(bars_for: Callable[[str], Optional[pd.DataFrame]], data: Dict[str, Any], symbol: str, calendar,
                start_date: str, minutes: pd.DataFrame, years: int, progress: Optional[Callable] = None,
                cold_cap: Optional[int] = None, timeframes=TIMEFRAMES) -> Dict[str, Any]:
    """Would this search have found rows that went on working? The whole search is run again on candles that stop
    `years` years before the last one, and the rows it puts on each board are then booked on the years after, which it
    never saw. {'split', 'to', 'boards': [{'timeframe', 'rows': [settings + 'early' / 'later' figures], 'current',
    'profitable', 'median'}]}, or {'note'} when there are too few sessions."""
    fine = HullSuiteEngine._frame(minutes)
    split = (fine.index[-1].normalize() - pd.DateOffset(years=int(years)) + pd.Timedelta(days=1))
    cut = str(split.date())
    days = sorted({str(d)[:10] for d in fine.index.normalize().unique() if str(d)[:10] >= start_date})
    before = sum(1 for d in days if d < cut)
    if min(before, len(days) - before) < min(LATER_MIN_SESSIONS, 200 * int(years)):
        return {'note': f'Too few days for a {int(years)}-year check: pick an earlier Start Date or fewer years.'}
    early_minutes = fine[fine.index < split]
    full: Dict[str, Optional[pd.DataFrame]] = {}

    def full_bars(tf):
        if tf not in full:
            b = bars_for(tf)
            full[tf] = None if b is None else HullSuiteEngine._frame(b)
        return full[tf]

    def early_bars(tf):
        b = full_bars(tf)
        return None if b is None else b[b.index < split]

    cap = cold_leg_cap() if cold_cap is None else max(0, int(cold_cap))
    res = optimise_timeframes(early_bars, data, start_date, early_minutes, progress=progress, timeframes=timeframes)
    verify_timeframes(res, early_bars, data, symbol, calendar, start_date, minutes=early_minutes, progress=progress,
                      cold_cap=cap)
    cap = max(0, cap - res['option_cache']['fetched'])
    jobs, lists = [], []
    for b in res['tf_boards']:
        tf, bar = b['timeframe'], tf_minutes(b['timeframe'])
        eng = build(full_bars(tf), data, bar, minutes)
        _memo(eng)
        for row in ([b['current']] if b.get('current') else []) + b['results']:
            apply_row(eng, row)
            jobs.append((b, row, len(lists)))
            lists.append((_trades(eng, cut), bar))
    exits = premium_exits(data)
    pool, stats = price_pool(symbol, lists, float(data.get('premium') or 0), calendar, minutes, cap, exits, delay=delay_kw(data))
    boards: Dict[str, Dict[str, Any]] = {}
    for b, row, at in jobs:
        trades, bar = lists[at]
        n = exits.index(tuple(row[k] for k in PREMIUM_KEYS))
        legs = [_with_exit(pool[k], n) for t in trades if (k := _leg_key(t, bar)) in pool]
        out = {k: row[k] for k in res['swept'] + PREMIUM_KEYS if k in row}
        out['early'] = {k: row[k] for k in ('score', 'total_trades', 'win_rate', 'net_rs', 'max_dd_rs',
                                            'profit_factor', 'worst_rs')}
        out['later'] = dict(_later_figures(legs, data, stats['lot']), unpriced=len(trades) - len(legs))
        board = boards.setdefault(b['timeframe'], {'timeframe': b['timeframe'], 'rows': [], 'current': None})
        if row is b.get('current'):
            board['current'] = out
        else:
            board['rows'].append(out)
    for board in boards.values():
        later = [r['later'] for r in board['rows']]
        board['profitable'] = sum(1 for x in later if x['net_rs'] > 0)
        board['median'] = {k: round(float(pd.Series([x[k] for x in later]).median()), 2)
                           for k in ('score', 'win_rate', 'net_rs', 'max_dd_rs')} if later else None
    return {'split': cut, 'from': start_date, 'to': str(fine.index[-1].date()), 'years': int(years),
            'boards': list(boards.values()), 'left': res['option_cache']['left'] + stats['left']}


def _row_trades(res, df, data, minutes_per_bar, start_date, minutes):
    """[(trades, bar_minutes)] of the board's rows, the page's own settings first."""
    eng = build(df, data, minutes_per_bar, minutes)
    _memo(eng)
    out = []
    for row in ([res['current']] if res.get('current') is not None else []) + list(res['results']):
        apply_row(eng, row)
        out.append((_trades(eng, start_date), minutes_per_bar))
    return out


def verify_on_option(res: Dict[str, Any], df: pd.DataFrame, data: Dict[str, Any], minutes_per_bar: int,
                     symbol: str, calendar, start_date: str, minutes: Optional[pd.DataFrame] = None,
                     shortlist: int = BOARD_ROWS, cold_cap: int = 0) -> None:
    """One board on its own: its best `shortlist` index rows and the page's settings booked on the option."""
    res['results'] = res['results'][:shortlist]
    trades = _row_trades(res, df, data, minutes_per_bar, start_date, minutes)
    pool, stats = price_pool(symbol, trades, float(data.get('premium') or 0), calendar, minutes, cold_cap,
                             premium_exits(data), delay=delay_kw(data))
    _book_rows(res, trades, pool, data, stats['lot'])


def _book_rows(res: Dict[str, Any], row_trades, pool: Dict[tuple, Dict[str, Any]], data: Dict[str, Any],
               lot: Optional[int]) -> None:
    """Replace res['results'] / res['current'] with their books on the option, re-ranked. The page's row keeps the
    page's premium exit; every other row takes its best of `premium_exits`. Each keeps its index figures as
    index_pnl / index_pf."""
    from trading_app.Backtest.st_touch_break_optimise import book_entry
    exits = premium_exits(data)
    cut = res.get('recent_from') or ''
    names = [k for k in res['swept'] if k not in PREMIUM_KEYS]
    cur = res.get('current')
    todo = ([cur] if cur is not None else []) + list(res['results'])
    rows, current = [], None
    for row, (trades, bar) in zip(todo, row_trades):
        legs = [pool[k] for t in trades if (k := _leg_key(t, bar)) in pool]
        n = 0 if row is cur else _best_exit(legs, len(exits), data, lot)
        priced = [_with_exit(t, n) for t in legs]
        out = {k: row[k] for k in names if k in row}
        out.update(zip(PREMIUM_KEYS, exits[n]))
        out.update(summarise(priced))
        out.update(rupee_card(priced, data, lot))
        out.update(index_pnl=row['total_pnl'], index_pf=row['profit_factor'], unpriced=len(trades) - len(legs),
                   worst_rs=round(min((t['pnl_rupees'] for t in priced), default=0.0)),
                   recent_pnl=round(sum(t['pnl'] for t in priced if t['entry_time'][:10] >= cut), 2))
        out['book'] = [book_entry(t) for t in priced]
        out['ret_dd'] = return_dd(out)
        out['score'] = balanced_score(out['net_rs'], out['max_dd_rs'], out['win_rate'])
        if row is cur:
            current = out
        else:
            rows.append(out)
    ordered, passed = rank_rows(rows, current, min_board=res.get('min_board_trades', MIN_BOARD_TRADES))
    res.update(results=ordered, best=ordered[0] if ordered else None, current=current, passed=passed,
               swept=names + PREMIUM_KEYS, basis='option', verified=len(todo))
