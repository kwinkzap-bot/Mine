"""Find Best Params for the Simple Trader strategies 2-7 (the Quantman runs).

Each strategy keeps its own engine; this module only rebuilds that engine from the
same fields the page posts to its run route, sweeps a small grid of the numbers the
run picked by eye, and scores every combination on INDEX points. The premium stop-loss
and trailing stop need option candles (a Breeze read per trade), so they are not part
of the sweep: the board is a shortlist to confirm with a normal run on the option.

Strategy 1 (BB PP ST RSI WR) is `st_bb_rsi_engine.optimise_simple_trader`.
"""
from __future__ import annotations

import itertools
import logging
from typing import Any, Callable, Dict, List, Optional, Tuple

import pandas as pd

from trading_app.Backtest.st_bb_rsi_engine import MIN_BOARD_TRADES, MIN_TRADES, MIN_WIN_RATE, _parse_hhmm, attach_option_legs, delay_kw, brokerage_for, rank_quality, return_dd, rupee_card, score_of, summarise
from trading_app.Backtest.optimise_common import hhmm as _hhmm, num as _f

_ST_PERIOD = (7, 10, 14)
_ST_MULT = (1.5, 2.0, 2.5, 3.0)
_BB_PERIOD = (15, 20)
_BB_MULT = (2.0, 2.5, 3.0, 3.5)

# Knobs that StBbRsiEngine.simulate() takes as overrides; every other swept name is an
# attribute the engine's signals() reads on each call.
_OVERRIDES = {'st_period', 'st_mult', 'bb_period', 'bb_mult', 'rsi_level', 'wr_level'}


# A carried (1-hour / 1-day) trade is a rarer event than an intraday one: a few years hold dozens, not hundreds.
POSITIONAL_MIN_TRADES, POSITIONAL_MIN_BOARD = 10, 30


def _thresholds(eng) -> Tuple[int, int]:
    """(rows kept in the sweep, trades a row needs to pass the board) for this engine."""
    return (POSITIONAL_MIN_TRADES, POSITIONAL_MIN_BOARD) if getattr(eng, 'positional', False) \
        else (MIN_TRADES, MIN_BOARD_TRADES)


def _common(data: Dict[str, Any], default_start: str = '09:15') -> Dict[str, Any]:
    return dict(
        entry_start=data.get('entry_start', default_start),
        entry_end=data.get('entry_end', '15:14'),
        exit_cutoff=data.get('exit_cutoff', '15:14'),
        max_trades_per_day=int(_f(data, 'max_trades_per_day', 5)),
        direction=str(data.get('direction', 'long')),
    )


def _pp_bb(df, d):
    from trading_app.Backtest.st_rsi_pp_bb_engine import StRsiPpBbEngine
    return StRsiPpBbEngine(
        df, st_period=int(_f(d, 'st_period', 10)), st_mult=_f(d, 'st_mult', 2.3),
        rsi_period=int(_f(d, 'rsi_period', 14)), rsi_level=_f(d, 'rsi_level', 70),
        bb_period=int(_f(d, 'bb_period', 15)), bb_mult=_f(d, 'bb_mult', 3),
        **_common(d, '09:31'))


def _pp_bb_fut(df, d):
    from trading_app.Backtest.st_rsi_pp_bb_fut_engine import StRsiPpBbFutEngine
    return StRsiPpBbFutEngine(
        df, st_period=int(_f(d, 'st_period', 10)), st_mult=_f(d, 'st_mult', 1.8),
        rsi_period=int(_f(d, 'rsi_period', 20)), rsi_level=_f(d, 'rsi_level', 68),
        bb_period=int(_f(d, 'bb_period', 20)), bb_mult=_f(d, 'bb_mult', 3.3),
        require_green=bool(d.get('require_green', True)), **_common(d))


def _cci_wr_fut(df, d):
    from trading_app.Backtest.st_rsi_cci_wr_pp_bb_fut_engine import StRsiCciWrPpBbFutEngine
    return StRsiCciWrPpBbFutEngine(
        df, st_period=int(_f(d, 'st_period', 10)), st_mult=_f(d, 'st_mult', 2),
        rsi_period=int(_f(d, 'rsi_period', 14)), rsi_level=_f(d, 'rsi_level', 78),
        cci_period=int(_f(d, 'cci_period', 20)), cci_level=_f(d, 'cci_level', 280),
        wr_period=int(_f(d, 'wr_period', 14)), wr_level=_f(d, 'wr_level', -15),
        bb_period=int(_f(d, 'bb_period', 20)), bb_mult=_f(d, 'bb_mult', 3),
        require_green=bool(d.get('require_green', False)), **_common(d))


def _cpr_sx(df, d):
    from trading_app.Backtest.st_rsi_cpr_bb_sx_engine import StRsiCprBbSxEngine
    return StRsiCprBbSxEngine(
        df, st_period=int(_f(d, 'st_period', 10)), st_mult=_f(d, 'st_mult', 1.5),
        rsi_period=int(_f(d, 'rsi_period', 14)), rsi_level=_f(d, 'rsi_level', 70),
        bb_period=int(_f(d, 'bb_period', 20)), bb_mult=_f(d, 'bb_mult', 2.5),
        cpr_wide=_f(d, 'cpr_wide', 0.35), use_cpr_wide=_f(d, 'cpr_wide', 0.35) > 0, **_common(d))


def _cpr_wr_sx(df, d):
    from trading_app.Backtest.st_rsi_cpr_bb_wr_sx_engine import StRsiCprBbWrSxEngine
    return StRsiCprBbWrSxEngine(
        df, st_period=int(_f(d, 'st_period', 10)), st_mult=_f(d, 'st_mult', 1.5),
        rsi_period=int(_f(d, 'rsi_period', 14)), rsi_level=_f(d, 'rsi_level', 68),
        rsi_cap=_f(d, 'rsi_cap', 80), bb_period=int(_f(d, 'bb_period', 20)),
        bb_mult=_f(d, 'bb_mult', 2.5), wr_period=int(_f(d, 'wr_period', 14)),
        wr_level=_f(d, 'wr_level', -10), cpr_narrow=_f(d, 'cpr_narrow', 0.2),
        use_cpr_narrow=_f(d, 'cpr_narrow', 0.2) > 0, **_common(d))


# 🎓 Simple Trader in the ⛏️ Mine group is ALL Indicators with `full` in its request: the options of strategies
# 1-7 that ALL Indicators does not have (Backtest/simple_trader_full_engine.py). Without it nothing here changes.
FULL_TIMEFRAMES = ('3minute', '5minute')          # its only timeframes, by the user's choice
FULL_SYMBOLS = ('NIFTY', 'BANKNIFTY', 'SENSEX')     # and its only symbols (the same day)


# A `full` run's premium profit lock (cpr_option_service._premium_stop's be / lock): once the option is
# `prem_be_pct` % over its price the stop rests `prem_lock_pct` % over it. 0 = off.
LOCK_KEYS = ('prem_be_pct', 'prem_lock_pct')
# The premium exits (SL %, TSL X, TSL Y, lock when up %, lock at %) a `full` run's priced rows are tried with, and what
# its board ranks on: Score = (net / max DD) x (win % / 50), so a lock that lifts win % at the same return / DD wins.
# Chosen 2026-12-31 on the average of ten settings (NIFTY 2020-26), not on the best row.
FULL_STOPS = ((12.0, 10.0, 5.0, 0.0, 0.0), (8.0, 10.0, 5.0, 0.0, 0.0), (13.0, 15.0, 10.0, 0.0, 0.0),
              (15.0, 25.0, 15.0, 0.0, 0.0), (12.0, 10.0, 5.0, 10.0, 2.0), (12.0, 10.0, 5.0, 8.0, 1.0))
FULL_RANK = 'score'
FULL_ROWS = 15                                    # rows a `full` board shows (the user, 2026-12-31)


# The rules that skip weaker trades. A search priced on options walks the index without them and `verify_on_option`
# applies them to the rows it picked: searched with them on, the rows chosen on 2020-23 did worse on 2024-26.
SKIP_RULES = ('stop_after_win', 'max_prev_range', 'min_ema_atr')
PRICED_ROWS = 28                                  # rows a `full` board prices on options, to show the best FULL_ROWS
MIN_A_YEAR = 12                                   # and the fewest trades a year one of them may have


def slippage_of(d: Dict[str, Any]) -> float:
    """₹ lost to the bid-offer gap on every trade of a `full` search (0 = not counted). Uncharged, a search prefers
    many small trades that a real fill would eat."""
    return max(0.0, _f(d, 'slippage', 0)) if is_full(d) else 0.0


def _index_cost(d: Dict[str, Any]) -> float:
    """That slippage and the brokerage as index points a trade: an option moves about half as much as its index."""
    lots = max(1.0, _f(d, 'lots', 1))
    return (slippage_of(d) + brokerage_for(int(lots))) / (max(1.0, _f(d, 'lot_value', 65)) * lots) / 0.5


def _varied(rows: List[Dict[str, Any]], cost: float, years: float, n: int) -> List[Dict[str, Any]]:
    """The rows of a `full` search worth pricing on options. The index walk has no premium stop, so it cannot say which
    row the option will like: the leaders of four readings in turn (net / drawdown with none, half and all of the cost
    of a trade taken off, and net after cost), never two of one kind (same indicators, SuperTrend factor, BB width and
    RSI level) nor two that made about the same trades. The best rows by one reading alone were near-copies."""
    rows = [r for r in rows if r['total_pnl'] > 0 and r['total_trades'] >= MIN_A_YEAR * years]
    net = lambda r, c: r['total_pnl'] - c * r['total_trades']
    keys = [lambda r, c=c: net(r, c) / max(r['max_drawdown'], 1.0) for c in (0.0, cost / 2, cost)] + [lambda r: net(r, cost)]
    lists = [sorted(rows, key=lambda r, k=k: -k(r)) for k in keys]
    near = lambda a, b: (abs(a['total_trades'] - b['total_trades']) <= 0.02 * b['total_trades']
                         and abs(a['total_pnl'] - b['total_pnl']) <= 0.03 * b['total_pnl'])
    out: List[Dict[str, Any]] = []
    kinds = set()
    for r in itertools.chain.from_iterable(zip(*lists)):
        kind = tuple(r.get(k) for k in ('gates', 'st_mult', 'bb_mult', 'rsi_level'))
        if len(out) >= n:
            break
        if kind in kinds or any(near(p, r) for p in out):
            continue
        kinds.add(kind)
        out.append(r)
    return out


def after_slippage(priced: List[Dict[str, Any]], slip: float) -> Dict[str, float]:
    """Net ₹, max drawdown ₹, win % and Score of priced trades with `slip` ₹ taken off each."""
    run = peak = dd = 0.0
    wins = n = 0
    for t in priced:
        if t.get('pnl_rupees') is None:
            continue
        v = t['pnl_rupees'] - slip
        run, n, wins = run + v, n + 1, wins + (v > 0)
        peak = max(peak, run)
        dd = max(dd, peak - run)
    win = 100.0 * wins / n if n else 0.0
    return dict(slip_net=round(run), slip_dd=round(dd), slip_win=round(win, 1), score=score_of(run, dd, win))


def lock_of(d: Dict[str, Any]) -> Tuple[float, float]:
    """(lock when up %, lock at %) of a `full` request; (0, 0) = off, and always without `full`."""
    be, at = (max(0.0, _f(d, k, 0)) for k in LOCK_KEYS)
    return (be, min(at, be)) if is_full(d) and be > 0 else (0.0, 0.0)


def is_full(d: Dict[str, Any]) -> bool:
    return bool(d.get('full'))


def full_settings(d: Dict[str, Any]) -> Dict[str, Any]:
    """The extra boxes of a `full` request, as the engine takes them. The run and the sweep both read them here."""
    return dict(direction=str(d.get('direction', 'long')), exit_on=str(d.get('exit_on', 'st')),
                rsi_exit=_f(d, 'rsi_exit', 55), pivots=str(d.get('pivots', 'traditional')),
                avg5=str(d.get('avg5', 'off')), min_ema_atr=max(0.0, _f(d, 'min_ema_atr', 0)),
                max_prev_range=max(0.0, _f(d, 'max_prev_range', 0)), stop_after_win=bool(d.get('stop_after_win', False)),
                htf=str(d.get('htf', 'off') or 'off').lower(), require_green=bool(d.get('require_green', False)),
                bb_offset=int(_f(d, 'bb_offset', 0)), use_future=bool(d.get('use_future', False)))


def warmup_days(d: Dict[str, Any]) -> int:
    """Days of run-in before the start: 45, or more for a `full` run's higher-timeframe SuperTrend."""
    if not is_full(d):
        return 45
    from trading_app.Backtest.st_bb_rsi_engine import HTF_WARMUP_DAYS
    return HTF_WARMUP_DAYS.get(full_settings(d)['htf'], 45)


def _all_ind(df, d):
    from trading_app.Backtest.st_all_indicators_engine import StAllIndicatorsEngine
    on = lambda k: bool(d.get(k, True))
    build, more = StAllIndicatorsEngine, {}
    if is_full(d):
        from trading_app.Backtest.simple_trader_full_engine import SimpleTraderFullEngine
        build, more = SimpleTraderFullEngine, full_settings(d)
        more.pop('use_future')                          # the candles it is given, not the engine's
        more['on_option'] = on('price_options')
    return build(
        df, st_period=int(_f(d, 'st_period', 10)), st_mult=_f(d, 'st_mult', 2),
        rsi_period=int(_f(d, 'rsi_period', 14)), rsi_level=_f(d, 'rsi_level', 60),
        rsi_cap=_f(d, 'rsi_cap', 85), bb_period=int(_f(d, 'bb_period', 20)),
        bb_mult=_f(d, 'bb_mult', 2), wr_period=int(_f(d, 'wr_period', 14)),
        wr_level=_f(d, 'wr_level', -30), cci_period=int(_f(d, 'cci_period', 20)),
        cci_level=_f(d, 'cci_level', 100), ema_period=int(_f(d, 'ema_period', 200)),
        cpr_narrow=_f(d, 'cpr_narrow', 0.2), use_cpr_narrow=_f(d, 'cpr_narrow', 0.2) > 0,
        use_st=on('use_st'), use_rsi=on('use_rsi'), use_bb=on('use_bb'), use_wr=on('use_wr'),
        use_cci=on('use_cci'), use_ema=on('use_ema'), use_pivot=on('use_pivot'),
        stop_mode=str(d.get('stop_mode', 'close')), minutes=d.get('_minutes'),
        positional=bool(d.get('positional', False)), **{**_common(d), **more})


def _ema_cci(df, d):
    from trading_app.Backtest.st_ema_rsi_cci_engine import StEmaRsiCciEngine
    return StEmaRsiCciEngine(
        df=df, st_period=int(_f(d, 'st_period', 10)), st_mult=_f(d, 'st_mult', 2),
        ema_period=int(_f(d, 'ema_period', 200)), rsi_period=int(_f(d, 'rsi_period', 20)),
        rsi_entry=_f(d, 'rsi_entry', 30), rsi_exit=_f(d, 'rsi_exit', 45),
        cci_period=int(_f(d, 'cci_period', 20)), cci_level=_f(d, 'cci_level', -200),
        wr_period=int(_f(d, 'wr_period', 14)), wr_level=_f(d, 'wr_level', -85),
        bb_period=int(_f(d, 'bb_period', 20)), bb_mult=_f(d, 'bb_mult', 2),
        cpr_narrow=_f(d, 'cpr_narrow', 0.2), use_cpr_narrow=bool(d.get('use_cpr_narrow', True)),
        entry_start=d.get('entry_start', '09:15'), entry_end=d.get('entry_end', '15:14'),
        exit_cutoff=d.get('exit_cutoff', '15:14'),
        max_trades_per_day=int(_f(d, 'max_trades_per_day', 5)),
        direction=str(d.get('direction', 'short')))


# A `full` search reaches the strict entries of Simple Trader 1-7 (RSI 78, CCI 280, %R -10, BB 3.3): few, bigger trades.
FULL_GRID = [('st_period', _ST_PERIOD), ('st_mult', (1.5, 2.0, 3.0)), ('bb_period', _BB_PERIOD), ('bb_mult', (2.0, 2.5, 3.0, 3.3)),
             ('rsi_level', (60, 66, 72, 78)), ('wr_level', (-12, -25, -40)), ('cci_level', (0, 120, 250))]


def _base_grid(rsi: Tuple[float, ...]) -> List[Tuple[str, tuple]]:
    return [('st_period', _ST_PERIOD), ('st_mult', _ST_MULT), ('bb_period', _BB_PERIOD),
            ('bb_mult', _BB_MULT), ('rsi_level', rsi)]


# strategy -> (engine builder, grid builder(data), runs on the NIFTY future)
SPECS: Dict[str, Tuple[Callable, Callable[[Dict[str, Any]], List[Tuple[str, tuple]]], bool]] = {
    'st_ema_rsi_cci': (_ema_cci, lambda d: [
        ('st_mult', (1.5, 2.0, 2.5)), ('rsi_entry', (25, 30, 35)), ('rsi_exit', (40, 45, 50)),
        ('cci_level', (-150, -200, -250)), ('wr_level', (-80, -85, -90))], False),   # the index, as live
    'st_rsi_pp_bb': (_pp_bb, lambda d: _base_grid((65, 70, 75, 80)), False),
    'st_rsi_pp_bb_fut': (_pp_bb_fut, lambda d: _base_grid((62, 65, 68, 72)), True),
    'st_rsi_cci_wr_pp_bb_fut': (_cci_wr_fut, lambda d: _base_grid((72, 75, 78, 82)) + [
        ('cci_level', (200, 280, 350)), ('wr_level', (-10, -15, -25))], True),
    'st_rsi_cpr_bb_sx': (_cpr_sx, lambda d: _base_grid((65, 70, 75, 80)) + (
        [('cpr_wide', (0.25, 0.35, 0.5))] if _f(d, 'cpr_wide', 0.35) > 0 else []), False),
    'st_rsi_cpr_bb_wr_sx': (_cpr_wr_sx, lambda d: _base_grid((64, 68, 72, 76)) + [
        ('wr_level', (-5, -10, -20))] + (
        [('cpr_narrow', (0.15, 0.2, 0.3))] if _f(d, 'cpr_narrow', 0.2) > 0 else []), False),
    'st_all_indicators': (_all_ind, lambda d: FULL_GRID if is_full(d) else _base_grid((55, 60, 65, 70)) + [
        ('wr_level', (-20, -30, -40)), ('cci_level', (0, 100, 150))], False),
}


def uses_future(strategy: str, symbol: str, data: Dict[str, Any]) -> bool:
    if strategy == 'st_all_indicators':
        return is_full(data) and symbol == 'NIFTY' and bool(data.get('use_future', False))
    return SPECS[strategy][2] and symbol == 'NIFTY' and bool(data.get('use_future', True))


def grid_size(strategy: str, data: Dict[str, Any]) -> int:
    n = 1
    for _, vals in SPECS[strategy][1](data):
        n *= len(vals)
    return n


# ALL Indicators: which gates are on is part of the search, not just their numbers.
GATE_LABEL = {'st': 'ST', 'rsi': 'RSI', 'bb': 'BB', 'wr': '%R', 'cci': 'CCI', 'ema': 'EMA', 'pivot': 'PP', 'cpr': 'CPR'}
_GATES = tuple(GATE_LABEL)
_GATE_PARAMS = {'st': ('st_period', 'st_mult'), 'bb': ('bb_period', 'bb_mult'), 'rsi': ('rsi_level',),
                'wr': ('wr_level',), 'cci': ('cci_level',)}
_DECIDERS = ('st', 'rsi', 'bb', 'wr', 'pivot')    # the base engine returns no signal unless one of these is on
GATE_SHORTLIST = 12                               # gate subsets (best on the page's own numbers) given the full number sweep
TF_SHORTLIST = 6                                  # the same, and the rows priced on the option, on each timeframe's own board
# ALL Indicators ranks on net P&L over max drawdown, not profit factor: on NIFTY 2019-26 profit factor
# put a +3,086-point row (507 DD) at the top of the 5-minute board above a +5,859-point one (524 DD).
RANK_BY = {'st_all_indicators': 'return_dd'}
# The intraday session, walked one setting at a time from the best rows of the number sweep (as ST
# Touch Break walks its own): on 15 minutes, entries from 10:00 at one a day took the best row from
# +5,778 points / 792 DD to +6,735 / 740. A positional run has no session, so it is not walked.
SESSION_AXES: Dict[str, Tuple[Any, ...]] = {
    'entry_start': ('09:15', '09:30', '10:00', '10:30'),
    'entry_end': ('11:30', '13:00', '14:30', '15:14'),
    'max_trades_per_day': (1, 2, 3, 5),
    'exit_cutoff': ('15:00', '15:14'),
}
# The SuperTrend exit is walked first, on every board (positional too): ST Touch Break's stop — out the
# moment the index trades through the previous candle's line — took the 15-minute best row from +5,643
# points / 661 DD to +7,208 / 423 and the 5-minute one from +5,453 / 456 to +6,645 / 368.
EXIT_AXES: Dict[str, Tuple[Any, ...]] = {'stop_mode': ('close', 'touch')}
RSI_EXITS = (45.0, 50.0, 55.0, 60.0)              # walked too when a `full` run leaves on the RSI
EXIT_SEEDS = 12                                   # best rows the other stop is tried on before the session walk
SESSION_SEEDS = 4                                 # best rows the session is walked from
SESSION_PASSES = 2                                # most walks over the session axes per seed


def _subset_label(on) -> str:
    return '+'.join(GATE_LABEL[g] for g in _GATES if g in on)


def _set_gates(eng, on, data: Dict[str, Any], cpr_narrow: float) -> None:
    for g in ('st', 'rsi', 'bb', 'wr', 'cci', 'ema', 'pivot'):
        setattr(eng, 'use_' + g, g in on)
    eng.use_cpr_narrow = 'cpr' in on
    eng.cpr_narrow = float(cpr_narrow)
    eng.rsi_cap = _f(data, 'rsi_cap', 85) if 'rsi' in on else 1e9      # RSI off = no band either


def _exit_of(eng) -> Dict[str, Any]:
    return {'stop_mode': eng.stop_mode,
            **({'rsi_exit': eng.rsi_exit} if getattr(eng, 'exit_on', 'st') != 'st' else {})}


def _session(eng) -> Dict[str, Any]:
    """The engine's intraday session as a board row writes it (the Logic popup's own values)."""
    return {**_exit_of(eng),
            'entry_start': _hhmm(eng.entry_start), 'entry_end': _hhmm(eng.entry_end),
            'exit_cutoff': _hhmm(eng.exit_cutoff), 'max_trades_per_day': int(eng.max_trades_per_day)}


def _apply_row(eng, names, row: Dict[str, Any], data: Dict[str, Any]) -> None:
    """Put a board row's numbers (and, for ALL Indicators, its gate switches and session) on the engine."""
    for k in names:
        if k not in row or k in ('gates', 'timeframe') or k in _STOP_KEYS:
            continue                                # a row's premium stop is the pricing's, not the engine's
        if k in ('entry_start', 'entry_end', 'exit_cutoff'):
            setattr(eng, k, _parse_hhmm(row[k], getattr(eng, k)))
        elif k == 'max_trades_per_day':
            eng.max_trades_per_day = max(1, int(row[k]))
        elif k == 'stop_mode':
            eng.stop_mode = 'touch' if row[k] == 'touch' else 'close'
        else:
            setattr(eng, k, _num(k, row[k]))
    if 'use_st' in row:
        on = {g for g in _GATES if row.get('use_' + g)}
        _set_gates(eng, on, data, row.get('cpr_narrow') or 0.2)


def _simulate_one(eng, params: Dict[str, Any], from_date: str) -> List[Dict[str, Any]]:
    over = {k: (float(v) if k in ('st_mult', 'bb_mult', 'rsi_level', 'wr_level') else v)
            for k, v in params.items() if k in _OVERRIDES}
    for k, v in params.items():
        if k not in _OVERRIDES:
            setattr(eng, k, float(v))
    trades = eng.simulate(lean=True, **over)          # no signal cards: the sweep reads times and P&L
    return [t for t in trades if t['entry_time'][:10] >= from_date] if from_date else trades


def _optimise_gates(strategy: str, frames: List[Tuple[Optional[str], Dict[str, Any]]],
                    bars_for: Callable[[Optional[str]], Optional[pd.DataFrame]], from_date: str,
                    top: int, progress, floor: int = 0, page_tf: Optional[str] = None,
                    shortlist: Optional[int] = None) -> Dict[str, Any]:
    """Find Best Params for ALL Indicators that also searches WHICH indicators to keep on —
    a rule with all eight gates is rarely the best one — and, given several frames, on which
    timeframe. `frames` is [(timeframe, fields)] and `bars_for(timeframe)` that frame's candles
    (one frame with timeframe None: the page's own run). Stage 1 scores every subset of the
    gates on every frame on the page's own numbers; stage 2 sweeps the numbers (only those of
    gates that are on) of the best `shortlist` (default GATE_SHORTLIST) (frame, subset) pairs, every frame's best
    `floor`, and the page's own subset on the page's timeframe. Stage 3 walks the SuperTrend exit (EXIT_AXES) and the
    intraday session (SESSION_AXES) one setting at a time from the best SESSION_SEEDS rows. Every stage picks and
    ranks on net P&L over max drawdown (RANK_BY), and rows that trade exactly alike (a gate that
    never binds) are kept once, with the fewest gates. One engine is held at a time: a 1-minute
    one carries hundreds of MB of indicator arrays."""
    build, grid_fn, _ = SPECS[strategy]
    named = frames[0][0] is not None            # rows say which timeframe they ran on
    subsets = [set(c) for r in range(1, len(_GATES) + 1) for c in itertools.combinations(_GATES, r)
               if set(c) & set(_DECIDERS)]
    held: Dict[int, Any] = {}

    def engine(i):
        if i not in held:
            held.clear()
            df = bars_for(frames[i][0])
            held[i] = build(df, frames[i][1]) if df is not None and not df.empty else None
        return held[i]

    def stamp(sm, i, on, params, trades):
        sm.update(params)
        if held.get(i) is not None:                     # the exit (and intraday, the session) the row ran with
            sm.update(_session(held[i]) if not held[i].positional else _exit_of(held[i]))
        sm.update(gates=_subset_label(on), recent_pnl=round(sum(t['pnl'] for t in trades if t['entry_time'][:10] >= cuts[i]), 2),
                  cpr_narrow=cpr_val if 'cpr' in on else 0.0, **{'use_' + g: g in on for g in _GATES})
        if named:
            sm['timeframe'] = frames[i][0]
        return sm

    def params_for(on):
        return {k: page[k] for g in on for k in _GATE_PARAMS.get(g, ())}

    def sweeps(on):
        ks = [k for g in _GATES if g in on for k in _GATE_PARAMS.get(g, ())]
        return [dict(zip(ks, v)) for v in itertools.product(*[grid[k] for k in ks])]

    def tick():
        if progress:
            progress(done, total, **({'timeframe': frames[i][0]} if named else {}))

    cuts: Dict[int, str] = {}
    grid: Dict[str, tuple] = {}
    page: Dict[str, Any] = {}
    page_on, cpr_val, page_i, current, positional = set(), 0.2, None, None, False
    stage1: List[Tuple[int, set, Dict[str, Any]]] = []
    total, done = len(subsets) * len(frames), 0
    for i, (tf, d) in enumerate(frames):
        eng = engine(i)
        if eng is None:                         # no candles for this timeframe
            total -= len(subsets)
            continue
        grid = dict(grid_fn(d))
        page = {n: getattr(eng, n) for n in grid}
        page_on = {g for g in _GATES[:-1] if getattr(eng, 'use_' + g)} | ({'cpr'} if eng.use_cpr_narrow else set())
        cpr_val = eng.cpr_narrow if eng.cpr_narrow > 0 else 0.2
        days = sorted({str(t)[:10] for t in eng._base()['ts'] if str(t)[:10] >= from_date})
        cuts[i] = days[int(len(days) * 0.7)] if days else ''
        ts_all = eng._base()['ts']
        min_trades, min_board = _thresholds(eng)
        positional = bool(getattr(eng, 'positional', False))
        if tf == page_tf:
            # the page's own settings, scored the same way
            page_i = i
            cur_trades = eng.simulate()
            if from_date:
                cur_trades = [t for t in cur_trades if t['entry_time'][:10] >= from_date]
            current = stamp(summarise(cur_trades), i, page_on, params_for(page_on), cur_trades)
        for on in subsets:
            _set_gates(eng, on, d, cpr_val)
            trades = _simulate_one(eng, params_for(on), from_date)
            done += 1
            if done % 10 == 0:
                tick()
            if len(trades) >= min_trades:
                stage1.append((i, on, stamp(summarise(trades), i, on, params_for(on), trades)))
        eng = None                              # `held` keeps the only reference, so the next frame frees it first
    if not cuts:                                # not one frame had candles
        return {'total_combos_tested': 0, 'qualified': 0, 'passed': 0, 'min_win': MIN_WIN_RATE,
                'results': [], 'best': None, 'recent_from': '', 'current': None, 'min_trades': 0,
                'min_board_trades': 0, 'positional': bool(frames[0][1].get('positional')),
                'mode': 'strategy', 'strategy': strategy, 'swept': [], 'timeframes': [],
                'gate_subsets': len(subsets), 'gate_shortlist': 0}
    keep = [x for x in stage1 if x[2]['total_pnl'] > 0]
    keep.sort(key=lambda x: (-return_dd(x[2]), -x[2]['total_pnl'], x[2]['max_drawdown']))
    # Two thirds of the shortlist on return / drawdown, the rest on profit factor: a subset that is
    # mediocre on the page's own numbers can be the best one once its numbers are swept (3 minutes:
    # ST+BB+%R+EMA+PP+CPR, +3,200 pts at 245 DD, is a profit-factor pick).
    n = GATE_SHORTLIST if shortlist is None else shortlist
    chosen = [(i, on) for i, on, _ in keep[:n - n // 3]]
    by_pf = sorted(keep, key=lambda x: (-x[2]['profit_factor'], x[2]['max_drawdown'], -x[2]['total_pnl']))
    chosen += [(i, on) for i, on, _ in by_pf if (i, on) not in chosen][:n // 3]
    for f in cuts:
        chosen += [(i, on) for i, on, _ in [x for x in keep if x[0] == f][:floor] if (i, on) not in chosen]
    if page_i is not None and page_on and (page_i, page_on) not in chosen and page_on & set(_DECIDERS):
        chosen.append((page_i, page_on))
    total += sum(len(sweeps(on)) for _, on in chosen)
    rows: List[Dict[str, Any]] = []
    for i in sorted({i for i, _ in chosen}, reverse=True):     # last frame first: its engine is still held
        eng = engine(i)
        for on in [on for j, on in chosen if j == i]:
            _set_gates(eng, on, frames[i][1], cpr_val)
            for params in sweeps(on):
                trades = _simulate_one(eng, params, from_date)
                done += 1
                if done % 20 == 0:
                    tick()
                if len(trades) >= min_trades:
                    rows.append(stamp(summarise(trades), i, on, params, trades))
        eng = None
    # Stage 3: the exit, and the intraday session (none on a positional run), walked from the best rows of the sweep.
    by = RANK_BY.get(strategy, 'pf')
    rsi_out = is_full(frames[0][1]) and full_settings(frames[0][1])['exit_on'] != 'st'
    walk = dict(EXIT_AXES, **({'rsi_exit': RSI_EXITS} if rsi_out else {}), **({} if positional else SESSION_AXES))

    def score(sm):
        ok = (sm['win_rate'] >= MIN_WIN_RATE and sm.get('recent_pnl', 0) > 0
              and sm['total_trades'] >= min_board)
        return (ok, return_dd(sm) if by == 'return_dd' else sm['profit_factor'])
    names = list(grid) + ['cpr_narrow'] + list(walk)
    tried = {tuple(str(r.get(k)) for k in ['timeframe', 'gates'] + names) for r in rows}

    def try_row(i, eng, cand):
        nonlocal done
        _apply_row(eng, names, cand, frames[i][1])
        trades = _simulate_one(eng, {}, from_date)
        done += 1
        if done % 20 == 0:
            tick()
        if len(trades) < min_trades:
            return None
        on = {g for g in _GATES if cand.get('use_' + g)}
        sm = stamp(summarise(trades), i, on, {k: cand[k] for k in grid if k in cand}, trades)
        k = tuple(str(sm.get(x)) for x in ['timeframe', 'gates'] + names)
        if k not in tried:
            tried.add(k)
            rows.append(sm)
        return sm

    def frame_of(row):
        return next(j for j in cuts if not named or frames[j][0] == row.get('timeframe'))
    # The other stop on the best EXIT_SEEDS rows first (one run each): it does not help every row — on
    # 5 minutes it lifted the 5th row past the 1st (+6,645 / 368 DD vs +5,529 / 446) — so the session
    # walk's seeds are picked after it.
    firsts = rank_quality(list(rows), None, min_board=min_board, by=by)[0][:EXIT_SEEDS]
    total += len(firsts)
    for r in sorted(firsts, key=lambda r: str(r.get('timeframe'))):
        i = frame_of(r)
        try_row(i, engine(i), dict(r, stop_mode='touch' if r.get('stop_mode') == 'close' else 'close'))
    seeds = [r for r in rank_quality(list(rows), None, min_board=min_board, by=by)[0][:SESSION_SEEDS]] if walk else []
    total += len(seeds) * SESSION_PASSES * sum(len(v) for v in walk.values())
    for seed in seeds:
        i = frame_of(seed)
        eng = engine(i)
        here, best = dict(seed), score(seed)
        for _ in range(SESSION_PASSES):
            moved = False
            for axis, values in walk.items():
                for v in values:
                    if str(v) == str(here[axis]):
                        continue
                    sm = try_row(i, eng, dict(here, **{axis: v}))
                    if sm is None:
                        continue
                    if score(sm) > best:
                        here, best, moved = sm, score(sm), True
            if not moved:
                break
        eng = None
    held.clear()
    # One row per distinct book: gates that never bind leave the same trades under another name.
    alike: Dict[tuple, Dict[str, Any]] = {}
    for r in rows:
        k = (r.get('timeframe'), r['total_trades'], r['wins'], r['total_pnl'], r['max_drawdown'])
        if k not in alike or len(r['gates'].split('+')) < len(alike[k]['gates'].split('+')):
            alike[k] = r
    rows = list(alike.values())
    if progress:
        progress(total, total)
    ordered, passed = rank_quality(rows, current, min_board=min_board, by=by)
    if is_full(frames[0][1]):
        d0 = frames[0][1]
        years = len({str(t)[:10] for t in ts_all if str(t)[:10] >= from_date}) / 250
        ordered = (_varied(rows, _index_cost(d0), years, 2 * PRICED_ROWS) if bool(d0.get('price_options', True)) else []) \
            or _fill_rows(rows, min_board)
    return {'total_combos_tested': total, 'qualified': len(rows), 'passed': passed,
            'min_win': MIN_WIN_RATE, 'results': ordered[:top],
            'best': ordered[0] if ordered else None,
            'recent_from': cuts.get(page_i, next(iter(cuts.values()))), 'min_trades': min_trades,
            'min_board_trades': min_board, 'positional': positional,
            'mode': 'strategy', 'strategy': strategy,
            'swept': (['timeframe'] if named else []) + ['gates'] + list(grid) + ['cpr_narrow'] + list(walk),
            'rank_by': by,
            'current': current, 'timeframes': [frames[i][0] for i in cuts] if named else [],
            'gate_subsets': len(subsets), 'gate_shortlist': len(chosen)}


# ALL Indicators' Find Best Params also searches the timeframe, one board per timeframe, all intraday (in
# and out the same session, inside the page's window). The values are the Timeframe dropdown's own. The
# positional 1-hour / 1-day boards were removed on 2026-12-07 at the user's ask.
TIMEFRAMES = {'intraday': ('minute', '2minute', '3minute', '5minute', '15minute')}


def optimise_timeframes(strategy: str, bars_for: Callable[[str], Optional[pd.DataFrame]],
                        data: Dict[str, Any], from_date: str = '', top: int = 80,
                        progress=None, only: Optional[Tuple[str, ...]] = None) -> Dict[str, Dict[str, Any]]:
    """{timeframe: board}, one board per timeframe of TIMEFRAMES (1m ... 15m, in that order): the
    gate search above on that timeframe's candles alone, ranked against its own rows (`positional`
    says which kind it is). The page's own settings are `current` on its Timeframe's board."""
    page_tf = str(data.get('interval') or '')
    boards = {}
    if is_full(data) and bool(data.get('price_options', True)):
        data = {k: v for k, v in data.items() if k not in SKIP_RULES}
    modes = {'intraday': FULL_TIMEFRAMES} if is_full(data) else TIMEFRAMES
    for mode, tfs in modes.items():
        for tf in [t for t in tfs if only is None or t in only]:
            tick = (lambda done, total, tf=tf, **kw: progress(done, total, **dict(kw, board=tf))) if progress else None
            boards[tf] = _optimise_gates(strategy, [(tf, dict(data, interval=tf, positional=mode == 'positional'))],
                                         bars_for, from_date, top, tick, page_tf=page_tf, shortlist=TF_SHORTLIST)
    return boards


def optimise(strategy: str, df: pd.DataFrame, data: Dict[str, Any], from_date: str = '',
             top: int = 25, progress=None) -> Dict[str, Any]:
    if strategy == 'st_all_indicators' and data.get('sweep_gates', True):
        return _optimise_gates(strategy, [(None, data)], lambda _: df, from_date, top, progress)
    build, grid_fn, _ = SPECS[strategy]
    eng = build(df, data)
    min_trades, min_board = _thresholds(eng)
    grid = grid_fn(data)
    names = [n for n, _ in grid]
    total = grid_size(strategy, data)
    is_sweep_engine = hasattr(eng, 'simulate') and hasattr(eng, '_base')      # StBbRsiEngine family
    base = eng._base() if is_sweep_engine else None
    days = sorted({str(t)[:10] for t in (base['ts'] if base else eng._context()['ts'])
                   if str(t)[:10] >= from_date})
    cut = days[int(len(days) * 0.7)] if days else ''
    # The page's own settings first (the sweep below overwrites the engine's attributes):
    # scored the same way, so the board can say where the current run sits on it.
    if not is_sweep_engine:
        eng._ctx = None
    cur_trades = eng.simulate()
    if from_date:
        cur_trades = [t for t in cur_trades if t['entry_time'][:10] >= from_date]
    current = summarise(cur_trades)
    current.update({n: getattr(eng, n) for n in names})
    current['recent_pnl'] = round(sum(t['pnl'] for t in cur_trades if t['entry_time'][:10] >= cut), 2)
    rows: List[Dict[str, Any]] = []
    done = 0
    for combo in itertools.product(*[v for _, v in grid]):
        params = dict(zip(names, combo))
        if is_sweep_engine:
            over = {k: (float(v) if k in ('st_mult', 'bb_mult', 'rsi_level', 'wr_level') else v)
                    for k, v in params.items() if k in _OVERRIDES}
            for k, v in params.items():
                if k not in _OVERRIDES:
                    setattr(eng, k, float(v))
            trades = eng.simulate(**over)
        else:                                   # StEmaRsiCciEngine: no overrides, rebuild its signals
            for k, v in params.items():
                setattr(eng, k, float(v))
            eng._ctx = None
            trades = eng.simulate()
        if from_date:
            trades = [t for t in trades if t['entry_time'][:10] >= from_date]
        done += 1
        if progress and done % 20 == 0:
            progress(done, total)
        if len(trades) < min_trades:
            continue
        sm = summarise(trades)
        sm.update(params)
        sm['recent_pnl'] = round(sum(t['pnl'] for t in trades if t['entry_time'][:10] >= cut), 2)
        rows.append(sm)
    if progress:
        progress(total, total)
    ordered, passed = rank_quality(rows, current, min_board=min_board)
    return {'total_combos_tested': total, 'qualified': len(rows), 'passed': passed,
            'min_win': MIN_WIN_RATE, 'results': ordered[:top],
            'best': ordered[0] if ordered else None, 'recent_from': cut, 'min_trades': min_trades,
            'min_board_trades': min_board, 'positional': bool(getattr(eng, 'positional', False)),
            'mode': 'strategy', 'strategy': strategy, 'swept': names, 'current': current}


def _num(name: str, v):
    return int(v) if name.endswith('_period') else float(v)


SHORTLIST = 6        # index rows re-priced on the option, beside the current settings
# ALL Indicators' premium stop, fitted per row ON THE OPTION (2026-12-07, the user: "reduce the max DD"): after a
# row is priced with the page's SL / TSL it is priced again with each of these (SL %, TSL X, TSL Y) and keeps the
# one with the best net ÷ max DD (the board's rank), if it beats the page's by POLISH_GAIN. On NIFTY 2020-26 the 15m
# #1 row went DD ₹40,135 → ₹25,623 (net ₹2.20 L → ₹2.08 L) at 10 % / 10-5; a 3m row ₹14.6 k → ₹12.1 k at 12 % /
# 10-5 (net ₹2.29 L → ₹2.18 L); neither setting was best on both. In-sample. ~6 s a variant per row, cache-warm.
POLISH_STOPS = {'st_all_indicators': ((10.0, 10.0, 5.0), (12.0, 10.0, 5.0), (15.0, 10.0, 5.0))}
POLISH_GAIN = 0.03
_STOP_KEYS = ('sl_pct', 'tsl_x', 'tsl_y') + LOCK_KEYS


def _fill_rows(rows: List[Dict[str, Any]], min_board: int) -> List[Dict[str, Any]]:
    """A `full` search's index rows, best first, without dropping any: `rank_quality` cuts the list to the rows that pass
    its gate, which on 5 minutes left 6. First the rows that pass, then those that miss only the win rate, then the rest."""
    def tier(r):
        sound = r.get('recent_pnl', 0) > 0 and r['total_pnl'] > 0 and r['total_trades'] >= min_board
        return 0 if sound and r['win_rate'] >= MIN_WIN_RATE else 1 if sound else 2
    return sorted(rows, key=lambda r: (tier(r), -return_dd(r), -r['total_pnl'], r['max_drawdown']))


def _shared_legs(price_all, seen: Dict[tuple, Any], exits: tuple, every: Tuple[tuple, ...]):
    """`price_all` (attach_option_legs with `each_stop=every`) asked only for trades no earlier row had, and for all of the
    board's exits at once: rows share most of their trades, a leg's price depends on nothing but what is in the key, and
    reading its candles is nearly all the work."""
    def key(t):
        return tuple(t.get(k) for k in ('entry_time', 'type', 'entry_price', 'level', 'exit_time', 'exit_price',
                                                'intrabar_entry', 'intrabar_exit', 'exit_reason'))

    def price(batch, prog=None):
        new = [t for t in batch if key(t) not in seen]
        if new:
            each, info = price_all(new, prog)
            for n, t in enumerate(new):
                seen[key(t)] = {x: each[i][n] for i, x in enumerate(every)}
            seen['info'] = {k: v for k, v in info.items() if k not in ('index_trades', 'unpriced', 'truncated')}
        got = [seen[key(t)][exits] for t in batch]
        return [dict(p) for p in got if p is not None], dict(seen.get('info') or {}, unpriced=sum(p is None for p in got))
    return price


def verify_on_option(strategy: str, res: Dict[str, Any], df: pd.DataFrame, data: Dict[str, Any],
                     symbol: str, interval: str, calendar, on_future: bool, start_date: str,
                     progress=None, shortlist: Optional[int] = None,
                     index_minutes: Optional[pd.DataFrame] = None) -> None:
    """Re-price the current settings and the best index rows on the option, exactly as the
    strategy's own run does (`price_with_reentries` around `attach_option_legs`, the page's
    premium and SL / TSL, spot-level strikes on the future), and replace res['results'] /
    res['current'] with those figures, ranked by `rank_quality`. Each row keeps its index
    figures as index_pnl / index_pf. A priced row is what BACKTEST shows for the same values.
    `shortlist` = how many rows to price (default SHORTLIST / GATE_SHORTLIST); no current, none priced.
    `index_minutes` (else data['_minutes']) = the index's 1-minute bars, which BACKTEST hands `attach_option_legs`
    so an intrabar leg is read on the minute's path: without them the board read those legs mid-minute and
    differed from BACKTEST (ALL Indicators 15m #1, 2026-12-07: board DD ₹38,570 / net ₹2,33,450 vs BACKTEST
    ₹40,135 / ₹2,19,818 on the same 628 trades)."""
    from trading_app.Backtest.st_ema_rsi_cci_engine import price_with_reentries, with_spot_level
    from trading_app.Backtest.st_touch_break_optimise import book_entry
    build, _, _ = SPECS[strategy]
    eng = build(df, data)
    names = res['swept']
    _p = data.get('premium')
    premium = float(250 if _p in (None, '') else _p) or None      # 0 = ATM (a stock), never the 250 default
    sl_pct = max(0.0, float(data.get('sl_pct') or 0))
    tsl_x = max(0.0, float(data.get('tsl_x') or 0))
    tsl_y = max(0.0, float(data.get('tsl_y') or 0))
    mpb = int(''.join(ch for ch in str(interval) if ch.isdigit()) or 3)
    cut = res.get('recent_from') or ''
    sweep_engine = hasattr(eng, '_base')
    positional = bool(getattr(eng, 'positional', False))
    if index_minutes is None:
        index_minutes = data.get('_minutes')

    def trades_for(row):
        _apply_row(eng, names, row, data)           # the row's numbers, as the run would have built it
        if not sweep_engine:
            eng._ctx = None
        return [t for t in eng.simulate() if t['entry_time'][:10] >= start_date]

    cur = res.get('current')
    todo = [(cur, trades_for(cur))] if cur is not None else []
    seen = {tuple(t['entry_time'] for t in todo[0][1])} if todo else set()
    limit = shortlist if shortlist is not None else (GATE_SHORTLIST if 'gates' in names else SHORTLIST)
    for row in res['results']:
        if len(todo) - (cur is not None) >= (PRICED_ROWS if is_full(data) else limit):
            break
        trades = trades_for(row)
        sig = tuple(t['entry_time'] for t in trades)
        if sig in seen:
            continue
        seen.add(sig)
        todo.append((row, trades))

    full = is_full(data)
    by = FULL_RANK if full else RANK_BY.get(strategy, 'pf')
    polish = (FULL_STOPS if full else POLISH_STOPS.get(strategy, ())) if not positional else ()
    stop_keys = _STOP_KEYS if full else _STOP_KEYS[:3]
    slip = slippage_of(data)
    page_stops = (sl_pct, tsl_x, tsl_y) + (lock_of(data) if full else ())
    rows, current = [], None
    seen_legs: Dict[tuple, Any] = {}
    every = tuple(dict.fromkeys((page_stops,) + polish)) if full else ()

    def all_exits(batch, prog):
        return attach_option_legs(symbol, with_spot_level(batch, symbol) if on_future else batch, premium, mpb, prog,
                                  calendar=calendar, index_minutes=index_minutes, each_stop=every, **delay_kw(data))
    for n, (row, trades) in enumerate(todo, 1):
        if progress:
            progress(n - 1, len(todo))
        _apply_row(eng, names, row, data)           # trade_after() re-reads the engine's numbers
        if not sweep_engine:
            eng._ctx = None
        if positional:
            # One contract held (and rolled) until the index trade turns or the premium stop / trail
            # is hit, across as many sessions as that takes; no same-day re-entry.
            from trading_app.Backtest.hilega_milega_engine import attach_positional_legs
            priced, info = attach_positional_legs(
                symbol, with_spot_level(trades, symbol) if on_future else trades, premium or 0.0, None,
                calendar=calendar, roll=str(data.get('roll', 'same')),
                min_sessions=max(0, int(data.get('min_sessions', 5) or 0)),
                sl_pct=sl_pct, tsl_x=tsl_x, tsl_y=tsl_y, **delay_kw(data))
        else:
            def price(sl, tx, ty, be=0.0, at=0.0):
                def legs(batch, prog):
                    return attach_option_legs(
                        symbol, with_spot_level(batch, symbol) if on_future else batch,
                        premium, mpb, prog, calendar=calendar, sl_pct=sl, tsl_x=tx, tsl_y=ty,
                        be_pct=be, lock_pct=at, index_minutes=index_minutes, **delay_kw(data))
                return price_with_reentries(
                    eng, list(trades), _shared_legs(all_exits, seen_legs, (sl, tx, ty, be, at), every) if full else legs)
            # A `full` board's rows take a fitted exit only; its star row keeps the page's own.
            stops = polish[0] if full and row is not cur else page_stops
            priced, info = price(*stops)
            if polish and row is not cur:
                def rd(p, i):
                    card = rupee_card(p, data, i.get('lot'))
                    if slip:
                        return after_slippage(p, slip)['score']
                    sm = dict(summarise(p), **card)
                    return score_of(sm['net_rs'], sm['max_dd_rs'], sm['win_rate']) if full else return_dd(sm)
                base = best = rd(priced, info)
                for st in [x for x in polish if x != stops]:
                    p2, i2 = price(*st)
                    v = rd(p2, i2)
                    if v > best and v > base * (1 + POLISH_GAIN):
                        best, priced, info, stops = v, p2, i2, st
        out = {k: row[k] for k in names if k in row and k not in _STOP_KEYS}
        if polish:
            out.update(zip(stop_keys, stops if row is not cur else page_stops))
        out.update({k: v for k, v in row.items() if k.startswith('use_')})
        out.update(summarise(priced))
        out.update(rupee_card(priced, data, info.get('lot')))
        out.update(index_pnl=row['total_pnl'], index_pf=row['profit_factor'],
                   unpriced=info.get('unpriced', 0), reentries=info.get('reentries', 0),
                   recent_pnl=round(sum(t['pnl'] for t in priced if t['entry_time'][:10] >= cut), 2))
        if full:
            if slip:
                out.update(after_slippage(priced, slip), slippage=slip)
            out['worst_rs'] = round(min((t['pnl_rupees'] for t in priced if t.get('pnl_rupees') is not None), default=0.0))
        # The row's own trades, compact (BOOK_FIELDS): the 🧩 Combined popup merges ticked rows on them.
        out['book'] = [book_entry(t) for t in priced if t.get('pnl_rupees') is not None]
        if row is cur:
            current = out
        else:
            rows.append(out)
    if progress:
        progress(len(todo), len(todo))
    ordered, passed = rank_quality(rows, current, min_board=res.get('min_board_trades', MIN_BOARD_TRADES),
                                   by=by)
    if full and slip:           # `rank_quality` read the Score before slippage
        for r in rows + ([current] if current is not None else []):
            r['score'] = score_of(r['slip_net'], r['slip_dd'], r['slip_win'])
    if full:                    # every priced row stays, best Score first; one of those that made the same trades
        rows = list({repr(r['book']): r for r in reversed(rows)}.values())
        ordered = sorted(rows, key=lambda r: (-r['score'], -r['net_rs'], r['max_dd_rs']))[:limit]
        if current is not None and current.get('rank'):
            current['rank'] = 1 + sum(r['score'] > current['score'] for r in ordered)
        res['rank_by'] = by
    if polish:                  # each row carries its own stop: USE puts it in the page's SL / TSL boxes
        res['swept'] = [k for k in names if k not in _STOP_KEYS] + list(stop_keys)
    res.update(results=ordered, best=ordered[0] if ordered else None, current=current,
               passed=passed, basis='option', verified=len(todo))


def verify_timeframes(strategy: str, boards: Dict[str, Dict[str, Any]],
                      bars_for: Callable[[str], Optional[pd.DataFrame]], data: Dict[str, Any],
                      symbol: str, calendar, start_date: str, progress=None,
                      minutes: Optional[pd.DataFrame] = None, on_future: bool = False) -> None:
    """`verify_on_option` for `optimise_timeframes`' boards: each board's best TF_SHORTLIST index
    rows, and the page's own settings on its board, are priced on that timeframe's candles and
    engine, and the board is re-ranked on those figures. A board whose pricing fails (no ICICI
    login) keeps its index rows and says why in `option_error`. `minutes` (the 1-minute candles)
    time a SuperTrend touch stop to its minute, so the option is sold where the index crossed."""
    for tf, board in boards.items():
        if not board.get('results') and board.get('current') is None:
            continue
        tick = (lambda k, total, tf=tf: progress(k, total, stage='pricing', board=tf, timeframe=tf)) if progress else None
        try:
            verify_on_option(strategy, board, bars_for(tf),
                             dict(data, interval=tf, positional=bool(board.get('positional')), _minutes=minutes),
                             symbol, tf, calendar, on_future, start_date, progress=tick, shortlist=FULL_ROWS if is_full(data) else TF_SHORTLIST)
        except Exception as e:      # noqa: BLE001 — no ICICI login: keep the index board
            logging.getLogger(__name__).warning('[SIMPLE-TRADER OPT] %s %s option verification failed: %s',
                                                strategy, tf, e)
            board.update(option_error=str(e), results=board['results'][:25])


def early_bars(df: Optional[pd.DataFrame], data: Dict[str, Any]) -> Optional[pd.DataFrame]:
    """`later_from` (a `full` search only): the search and the pricing that ranks its rows see no candle from that day on."""
    cut = data.get('later_from')
    return df if not cut or df is None else df[df['date'] < pd.Timestamp(cut)].reset_index(drop=True)


def add_later(strategy: str, board: Dict[str, Any], df: pd.DataFrame, data: Dict[str, Any], symbol: str, tf: str,
              calendar, minutes: Optional[pd.DataFrame] = None) -> None:
    """Give each row of a board chosen on `early_bars` its trades from `later_from` on, years nothing in the search had
    seen: `later` (BOOK_FIELDS, as `book`) and `later_unpriced`. On those days a row is what BACKTEST shows for its settings."""
    from trading_app.Backtest.st_ema_rsi_cci_engine import price_with_reentries
    from trading_app.Backtest.st_touch_break_optimise import book_entry
    data = dict(data, interval=tf, positional=False, _minutes=minutes)
    cut, rows = data['later_from'], board.get('results') or []
    if board.get('option_error') or not rows:
        return
    eng = SPECS[strategy][0](df, data)
    every = tuple(dict.fromkeys(tuple(r[k] for k in _STOP_KEYS) for r in rows))
    seen: Dict[tuple, Any] = {}

    def all_exits(batch, prog):
        return attach_option_legs(symbol, batch, float(data.get('premium') or 250), int(tf[0]), prog, calendar=calendar,
                                  index_minutes=minutes, each_stop=every, **delay_kw(data))
    for r in rows:
        _apply_row(eng, board['swept'], r, data)
        trades = [t for t in eng.simulate() if t['entry_time'][:10] >= cut]
        priced, info = price_with_reentries(eng, trades, _shared_legs(all_exits, seen, tuple(r[k] for k in _STOP_KEYS), every))
        rupee_card(priced, data, info.get('lot'))           # writes each trade's rupees
        r['later'] = [book_entry(t) for t in priced if t.get('pnl_rupees') is not None]
        r['later_unpriced'] = info.get('unpriced', 0)


def stamp_full(board: Dict[str, Any], data: Dict[str, Any]) -> None:
    """Write a `full` run's fixed settings on every row of a board, so USE and a saved row bring them back."""
    fixed = full_settings(data)
    rows = [r for r in [*(board.get('results') or []), board.get('current'), board.get('best')] if r]
    for r in rows:
        r.update({k: v for k, v in fixed.items() if k != 'rsi_exit' or k not in r}, full=True)
