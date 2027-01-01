"""Simple Trader and the portfolio tabs — the decisions of the live algos, with no I/O.

Each Simple Trader strategy is a Backtest-page engine (the Quantman runs: ``StBbRsiEngine``,
``StEmaRsiCciEngine`` and the ``StRsiPpBb*`` family). The live algo calls the engine's own
``signals()`` on the closed candles so far — never a copy of the rule — and reads the LAST
candle, exactly as ``st_bb_rsi_live_engine`` does for ST + BB + RSI:

* a signal on the candle that JUST closed enters now (the backtest's "next bar's open");
* an open trade ends when a later candle's close ends it — SuperTrend against the trade
  (1, 3-7) or RSI back across its exit line (2) — or at the square-off minute;
* the OPTION's own stop-loss / trailing stop ends it between candles (``stop_level``, the
  backtest's ``_premium_stop`` driven by the live premium), after which the next candle
  that still signals re-enters ("Re-entry: Next Minute"), up to ``max_trades`` a day.

Everything takes plain dicts and a DataFrame of CLOSED candles, so it is tested without a broker.
"""
from __future__ import annotations

import copy
import hashlib
import math
import threading
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

from trading_app.Backtest.simple_trader_full_engine import SimpleTraderFullEngine
from trading_app.Backtest.st_all_indicators_engine import StAllIndicatorsEngine
from trading_app.Backtest.st_bb_rsi_engine import StBbRsiEngine, brokerage_for
from trading_app.Backtest.st_ema_rsi_cci_engine import StEmaRsiCciEngine
from trading_app.Backtest.st_rsi_cci_wr_pp_bb_fut_engine import StRsiCciWrPpBbFutEngine
from trading_app.Backtest.st_rsi_cpr_bb_sx_engine import StRsiCprBbSxEngine
from trading_app.Backtest.st_rsi_cpr_bb_wr_sx_engine import StRsiCprBbWrSxEngine
from trading_app.Backtest.st_rsi_pp_bb_engine import StRsiPpBbEngine
from trading_app.Backtest.st_rsi_pp_bb_fut_engine import StRsiPpBbFutEngine
from trading_app.Backtest.st_touch_break_engine import StTouchBreakEngine
from trading_app.Backtest.hull_suite_engine import HullSuiteEngine
from trading_app.service import hull_suite_live_engine as hsl
from trading_app.service import st_touch_break_live_engine as tb
from trading_app.service import triple_supertrend_live_engine as tsl
from trading_app.service.live_engine_common import new_day, num as _r, option_type, time_exits


class Spec:
    """One Simple Trader strategy: the engine, the candles it reads, the option it buys and
    the numbers the matching Backtest form ships with (``params`` are engine arguments, each
    overridable by ``ST<n>_<NAME>`` in the env file)."""

    def __init__(self, n, name, cls, kind, symbol, data, bar, side, premium, entry_start,
                 sl_pct, tsl_x, tsl_y, max_trades, params, fixed=None, rule='', tab='', group='', portfolio=''):
        self.n, self.name, self.cls, self.kind = n, name, cls, kind
        self.group = group                  # a top tab of its own on /algo ('sai' = ALL Indicators), '' = by kind
        self.symbol, self.data, self.bar, self.side = symbol, data, bar, side
        self.premium, self.entry_start = premium, entry_start
        self.sl_pct, self.tsl_x, self.tsl_y, self.max_trades = sl_pct, tsl_x, tsl_y, max_trades
        self.params, self.fixed, self.rule = params, fixed or {}, rule
        self.tab = tab                      # the Mine group's sub-tab name ('' for Simple Trader 1-7)
        self.portfolio = portfolio          # 'ar1' = a copy on the 🏆 All-round #1 tab (PORTFOLIOS), '' = its own tab
        self.source = None                  # a portfolio copy: the spec it was copied from (None = the row itself)
        self.strategy = n if n <= 7 else None   # which of Simple Trader 1-7 this is (a copy keeps its original's)

    @property
    def option_type(self) -> str:
        return 'CE' if self.side == 'long' else 'PE'


# 'st' = StBbRsiEngine family (exit: SuperTrend turns against the trade); 'ema' = StEmaRsiCciEngine
# (exit: RSI back across its exit line); 'tb' = StTouchBreakEngine (ST Touch Break, the Mine group:
# a setup is ARMED on a touch candle and entered intrabar — st_touch_break_live_engine). 'data' is
# 'spot' (the index) or 'fut' (the NIFTY future).
SPECS: Dict[int, Spec] = {s.n: s for s in (
    Spec(1, 'BB PP ST RSI WR', StBbRsiEngine, 'st', 'NIFTY', 'spot', 3, 'long', 250, '09:15',
         13, 15, 10, 1,
         dict(rsi_period=14, rsi_level=70, st_period=10, st_mult=2, bb_period=15, bb_mult=3,
              wr_period=14, wr_level=-30),
         fixed=dict(use_rsi=True, use_bb=True, use_st=True, use_pivot=True, use_wr=True,
                    bb_offset=0, htf='off', require_green=False),
         rule='NIFTY 3-min: close above BB(15,3) upper and R1, RSI(14) > 70, %R(14) > -30, above SuperTrend(10,2)'
              ' → buy the ≈250 CE; exit on a close below SuperTrend'),
    Spec(2, 'ST EMA RSI CCI WR CPR BB', StEmaRsiCciEngine, 'ema', 'NIFTY', 'spot', 3, 'short', 250, '09:15',
         15, 5, 5, 5,
         dict(st_period=10, st_mult=2, ema_period=200, rsi_period=20, rsi_entry=30, rsi_exit=45,
              cci_period=20, cci_level=-200, wr_period=14, wr_level=-85, bb_period=20, bb_mult=2,
              cpr_narrow=0.2),
         fixed=dict(use_cpr_narrow=True),
         rule='NIFTY 3-min: below SuperTrend(10,2), EMA(200), S1 and BB(20,2) lower; RSI(20) < 30, CCI(20) < -200,'
              ' %R(14) < -85, narrow CPR → buy the ≈250 PE; exit when RSI(20) > 45'),
    Spec(3, 'ST RSI PP BB', StRsiPpBbEngine, 'st', 'NIFTY', 'spot', 3, 'long', 250, '09:31',
         15, 15, 10, 5,
         dict(st_period=10, st_mult=2.3, rsi_period=14, rsi_level=70, bb_period=15, bb_mult=3),
         rule='NIFTY 3-min from 09:31: close above SuperTrend(10,2.3), R1 and BB(15,3) upper, RSI(14) > 70'
              ' → buy the ≈250 CE; exit on a close below SuperTrend'),
    Spec(4, 'ST RSI PP BB Fut', StRsiPpBbFutEngine, 'st', 'NIFTY', 'fut', 5, 'long', 250, '09:15',
         13, 13, 10, 5,
         dict(st_period=10, st_mult=1.8, rsi_period=20, rsi_level=68, bb_period=20, bb_mult=3.3),
         fixed=dict(require_green=True),
         rule='NIFTY FUTURE 5-min: green candle closing above SuperTrend(10,1.8), R1 and BB(20,3.3) upper,'
              ' RSI(20) > 68 → buy the ≈250 CE; exit on a close below SuperTrend'),
    Spec(5, 'ST RSI CCI WR PP BB Fut', StRsiCciWrPpBbFutEngine, 'st', 'NIFTY', 'fut', 3, 'long', 250, '09:15',
         15, 0, 0, 5,
         dict(st_period=10, st_mult=2, rsi_period=14, rsi_level=78, cci_period=20, cci_level=280,
              wr_period=14, wr_level=-15, bb_period=20, bb_mult=3),
         rule='NIFTY FUTURE 3-min: close above SuperTrend(10,2), R1 and BB(20,3) upper; RSI(14) > 78,'
              ' CCI(20) > 280, %R(14) > -15 → buy the ≈250 CE; exit on a close below SuperTrend'),
    Spec(6, 'ST RSI CPR BB Sensex', StRsiCprBbSxEngine, 'st', 'SENSEX', 'spot', 5, 'long', 500, '09:15',
         17, 15, 10, 5,
         dict(st_period=10, st_mult=1.5, rsi_period=14, rsi_level=70, bb_period=20, bb_mult=2.5,
              cpr_wide=0.35),
         fixed=dict(use_cpr_wide=True),
         rule='SENSEX 5-min: close above SuperTrend(10,1.5), Demark R1 and BB(20,2.5) upper, RSI(14) > 70,'
              ' CPR not wide → buy the ≈500 CE; exit on a close below SuperTrend'),
    Spec(7, 'ST RSI CPR BB WR SX2', StRsiCprBbWrSxEngine, 'st', 'SENSEX', 'spot', 5, 'long', 500, '09:15',
         15, 15, 10, 5,
         dict(st_period=10, st_mult=1.5, rsi_period=14, rsi_level=68, rsi_cap=80, bb_period=20, bb_mult=2.5,
              wr_period=14, wr_level=-10, cpr_narrow=0.2),
         fixed=dict(use_cpr_narrow=True),
         rule='SENSEX 5-min: close above SuperTrend(10,1.5), traditional R1 and BB(20,2.5) upper, RSI(14) 68-80,'
              ' %R(14) > -10, narrow CPR → buy the ≈500 CE; exit on a close below SuperTrend'),
    # 8 is the Mine group's "NIFTY - Both - 3m" tab, not one of the seven in the Simple Trader group. Bounce
    # only (a Through setup is known only at the break candle's close); stop_touch 0 = exit on a close past the
    # line. min_body_pct / outside_bar 'close' read the break candle's close, so the entry is confirmed there
    # (st_touch_break_live_engine). The numbers are the Backtest form's of 2026-10-28; `fixed` holds the
    # defaults of the two non-numeric settings (ST8_DIRECTION, ST8_OUTSIDE_BAR).
    Spec(8, 'ST Touch Break', StTouchBreakEngine, 'tb', 'NIFTY', 'spot', 3, 'long', 250, '10:00',
         0, 0, 0, 5,
         dict(st_period=7, st_mult=1.5, stop_touch=1, min_wick_pct=40.0, min_body_pct=50.0, touch_tol_pct=0.0),
         fixed=dict(direction='both', outside_bar='close', exit_cutoff='15:15'),
         rule='NIFTY 3-min from 10:00: a candle whose wick (≥ 40 % of its range) touches the SuperTrend(7,1.5) line and closes'
              ' on the trend side arms the next candle; if that candle breaks the touch high (low) and closes the way it broke'
              ' with a body ≥ 50 % of its range (an outside bar goes the way it closes) the ≈250 CE (PE) is bought at its close'
              ' (Bounce, both directions); exit when the index trades through the previous candle\'s SuperTrend line',
         tab='NIFTY - Both - 3m'),
)}


def _touch_break(n, tab, bar, st_period, st_mult, modes, stop_touch, min_wick, touch_tol, min_body, outside_bar,
                 entry_start, entry_end, exit_cutoff, max_trades, direction, symbol='NIFTY', premium=250,
                 vwap_side=False, breakeven_rr=0.0, lock_to_rr=0.0, sl_pct=0):
    """One more Mine sub-tab: ST Touch Break with the numbers of one saved Find Best Params row (the
    Backtest page's ★ Saved list of 2026-10-30, in its order: timeframe · ST len / factor · setups ·
    stop · wick / tol / body · outside bar · entry from / until · square-off · trades a day). Premium
    250 (≈500 on SENSEX / BANKNIFTY) and no premium SL / trail, as the run priced them. Each is its own thread, flags
    (ST<n>_*) and files, paper first. The rows swept after 2026-12-05 also carry VWAP side, breakeven / lock in R
    and the premium SL % Find Best Params priced them with (`sl_pct`, the chassis's ST<n>_SL_PCT, from the fill's
    minute-before close as the backtest's close-priced entry)."""
    params = dict(st_period=st_period, st_mult=st_mult, stop_touch=stop_touch, min_wick_pct=float(min_wick),
                  min_body_pct=float(min_body), touch_tol_pct=float(touch_tol))
    if breakeven_rr:
        params.update(breakeven_rr=float(breakeven_rr), lock_to_rr=float(lock_to_rr))
    fixed = dict(direction=direction, outside_bar=outside_bar, modes=modes, entry_end=entry_end, exit_cutoff=exit_cutoff)
    if vwap_side:
        fixed['vwap_side'] = True
    side = {'both': 'CE (PE)', 'long': 'CE', 'short': 'PE'}[direction]
    dirs = {'both': 'both directions', 'long': 'BUY only', 'short': 'SELL only'}[direction]
    kind = {'bounce': 'Bounce', 'through': 'Through', 'both': 'Bounce + Through'}[modes]
    return Spec(n, 'ST Touch Break', StTouchBreakEngine, 'tb', symbol, 'spot', bar,
                'short' if direction == 'short' else 'long', premium, entry_start, sl_pct, 0, 0, max_trades,
                params, fixed=fixed,
                rule=f'{symbol} {bar}-min, entries {entry_start}-{entry_end}: a wick (≥ {min_wick:g} % of the range) touching'
                     f' SuperTrend({st_period},{st_mult:g}) arms the next candle; a {kind} break of the touch high (low)'
                     + (f' with a body ≥ {min_body:g} %' if min_body else '')
                     + (' (the touch candle closed on the trade\'s side of the session VWAP)' if vwap_side else '') +
                     f' buys the ≈{premium:g} {side} ({dirs}, outside bar → {outside_bar}); exit when the index'
                     f' {"trades through" if stop_touch else "closes beyond"} the previous candle\'s SuperTrend line'
                     + ((f', stop to {min(lock_to_rr, breakeven_rr):g} R past the fill' if lock_to_rr else ', stop to cost')
                        + f' once {breakeven_rr:g} R is reached' if breakeven_rr else '')
                     + (f', premium stop {sl_pct:g} % under the fill' if sl_pct else '') +
                     f', square-off {exit_cutoff}; up to {max_trades} a day',
                tab=tab)


# The rest of the Mine group — 9-15 are the Backtest page's ★ Saved rows of 2026-10-30 (the eighth,
# Both ★ Default, is 8 above). They replaced the Combined ⚡ Optimize rows of 2026-10-29 under the same
# numbers (9-16): those rows' ST9-16 flags were deleted and their simple_trader_<n>_*.json archived as
# *.removed-20261030.json, so no new row inherits an old MODE=live or trade history. "#n" is the saved
# row's own label.
#   n   tab                          bar len fac  setups     stop wick tol body outside from     until    sq-off  /day dir
for _sp in (
    _touch_break(9,  'NIFTY - Sell - 5m - #15', 5,  10, 2.5, 'through', 1, 25, 0, 0,  'first', '09:15', '14:30', '15:00', 5, 'short'),
    _touch_break(10, 'NIFTY - Sell - 5m - #9',  5,  14, 2,   'bounce',  1, 0,  0, 25, 'close', '10:30', '14:30', '15:15', 5, 'short'),
    _touch_break(11, 'NIFTY - Sell - 5m - #8',  5,  14, 2,   'bounce',  1, 25, 0, 25, 'close', '10:30', '14:30', '15:15', 5, 'short'),
    _touch_break(12, 'NIFTY - Sell - 3m - #6',  3,  7,  3,   'both',    1, 0,  0, 50, 'first', '10:00', '13:00', '15:00', 5, 'short'),
    _touch_break(13, 'NIFTY - Sell - 3m - #2',  3,  7,  3,   'both',    1, 0,  0, 50, 'first', '10:30', '13:00', '15:00', 5, 'short'),
    _touch_break(14, 'NIFTY - Buy - 3m - #8',   3,  14, 3,   'through', 0, 25, 0, 0,  'first', '10:30', '15:14', '15:15', 1, 'long'),
    _touch_break(15, 'NIFTY - Buy - 5m - #2',   5,  10, 2,   'bounce',  1, 40, 0, 50, 'first', '09:30', '15:14', '15:15', 1, 'long'),
):
    SPECS[_sp.n] = _sp


def _hull(n, tab, bar, slow, medium, fast, pullback_bars, max_wait, rr, slope_bars, slow_slope, pullback_pct,
          stop_mode, stop_buffer, max_risk, breakeven_rr, direction, entry_start, entry_end, exit_cutoff, max_trades,
          lock_to_rr=0.0, trail_atr=0.0, sl_pct=0, symbol='NIFTY', premium=250):
    """A Hull Suite row run live (kind 'hs', service/hull_suite_live_engine): the numbers of one Find Best Params
    row the user ticked on the Backtest page's 🧩 Combined popup — the /backtest 🌀 Hull Suite ★ group's rows.
    Premium ≈250 (≈500 on SENSEX / BANKNIFTY); `lock_to_rr` / `trail_atr` are the index exits, `sl_pct` the premium stop the board priced with
    (the chassis's ST<n>_SL_PCT, measured from the fill); paper first."""
    dirs = {'both': 'both directions', 'long': 'BUY only', 'short': 'SELL only'}[direction]
    stop_txt = 'the signal candle\'s low (high)' if stop_mode == 'signal' else 'the lower low (higher high) of it and the candle before'
    return Spec(n, 'Hull Suite', HullSuiteEngine, 'hs', symbol, 'spot', bar,
                'short' if direction == 'short' else 'long', premium, entry_start, sl_pct, 0, 0, max_trades,
                dict(slow_len=slow, medium_len=medium, fast_len=fast, pullback_bars=pullback_bars, max_wait=max_wait,
                     rr=float(rr), slope_bars=slope_bars, pullback_pct=float(pullback_pct), stop_buffer=float(stop_buffer),
                     max_risk=float(max_risk), breakeven_rr=float(breakeven_rr), lock_to_rr=float(lock_to_rr),
                     trail_atr=float(trail_atr)),
                fixed=dict(direction=direction, slow_slope=slow_slope, stop_mode=stop_mode, entry_end=entry_end,
                           exit_cutoff=exit_cutoff),
                rule=f'{symbol} {bar}-min, signals {entry_start}-{entry_end}: HMA {slow} / {medium} / {fast} — the first candle to'
                     f' close above all three (below, for a sell), the medium and fast rising over {slope_bars} candle(s)'
                     + (' and the slow too' if slow_slope else '') +
                     (f', a low within {pullback_pct:g} % of the medium in the last {pullback_bars} candles' if pullback_bars else '')
                     + f' arms a stop at its high (low); bought (≈{premium:g} CE, PE for a sell; {dirs}) the moment the index'
                     f' trades through it within {max_wait} candle(s), dropped if it trades through the stop first.'
                     f' Stop {stop_txt}' + (f' ∓ {stop_buffer:g} pts' if stop_buffer else '')
                     + (f', target {rr:g} R' if rr else ', no target')
                     + ((f', stop to {min(lock_to_rr, breakeven_rr):g} R past the fill at {breakeven_rr:g} R' if lock_to_rr
                         else f', stop to cost at {breakeven_rr:g} R') if breakeven_rr else '')
                     + (f', then trailing {trail_atr:g} × ATR(14) behind the best price' if trail_atr and breakeven_rr else '')
                     + (f', premium stop {sl_pct:g} % under the fill' if sl_pct else '')
                     + f', square-off {exit_cutoff}; up to {max_trades} a day, one at a time',
                tab=tab)


# The Hull Suite group (2026-12-05): the five rows the user ticked on the Hull Suite Find Best Params 🧩 Combined popup
# (#11 #16 #21 #22 #23; NIFTY 2020-01-01 → 2026-12-05, ≈250, premium SL 25 %, 1 lot, net of brokerage — each re-run
# equal to the board's trades and ₹). They replaced the 2026-11-26 rows #14 / #21 / #29 on 16-18 (files archived
# *.removed-20261205.json); 67-68 are new. All: no target, a profit lock then a 4 × ATR trail, both directions.
#   n   tab                                          bar slow med fast pb wait rr slope slowup near  stop       buf risk be    dir     from     until    sq-off  /day lock  trail sl%
for _sp in (
    _hull(16, 'NIFTY - Both - 5m - #11', 5,  300, 100, 20, 12, 5, 0, 2, True, 0.05, 'two_bar', 15, 0, 0.75, 'both', '09:45', '12:30', '15:15', 3, 0.25, 4, 25),
    _hull(17, 'NIFTY - Both - 5m - #16', 5,  300, 100, 20, 12, 3, 0, 2, True, 0.05, 'two_bar', 15, 0, 1.5,  'both', '09:45', '12:30', '14:30', 2, 0,    4, 25),
    _hull(18, 'NIFTY - Both - 15m - #21', 15, 300, 50, 20, 12, 5, 0, 1, True, 0.2,  'signal',  10, 0, 1,    'both', '09:45', '14:30', '14:30', 2, 0.5,  4, 25),
    _hull(67, 'NIFTY - Both - 15m - #22', 15, 300, 50, 20, 12, 3, 0, 1, True, 0.1,  'signal',  10, 0, 1.5,  'both', '09:45', '13:30', '14:30', 2, 0.5,  4, 25),
    _hull(68, 'NIFTY - Both - 15m - #23', 15, 300, 50, 20, 12, 5, 0, 1, True, 0.2,  'signal',  10, 0, 1.5,  'both', '09:45', '13:30', '14:30', 2, 0.5,  4, 25),
):
    SPECS[_sp.n] = _sp

# The Hull Suite top tab's sub-tabs: (spec number, page key, DOM prefix).
HULL_TABS = [(n, f'hull-{n}', f'hl{n}') for n, sp in SPECS.items() if sp.kind == 'hs']



# The ST Touch Break SENSEX sub-tab (since the afternoon of 2026-12-06): 14 rows of a SENSEX sweep priced on the minute's
# PATH (as BACKTEST and live price an intrabar fill — the boards before read it mid-minute and overstated), ≈500, from
# 2024-05-27, picked greedily for the Combined book's Score (net ÷ DD × win % ÷ 50): ₹15.45 L / 39.4 % win / DD ₹44 k on
# 2,697 trades, 1 lot, net of brokerage, cache-priced, in-sample. "#n" is the row's rank on its direction's board. They replaced
# the 14 rows ticked that morning (Combined ₹12.49 L / 36.6 % / DD ₹82.7 k once priced on the path). 19-31 keep their
# BROKER_1_ST19-31_* flags (no ST<n>_MODE, so paper — a tab switched to Live orders at Broker 1); 69 has no broker flag.
# Replaced books are archived as simple_trader_<n>_*.removed-20261206*.json. Board figures (trades · net ₹):
# Both - 5m - #3 228 · ₹165,225; Both - 5m - #5 151 · ₹128,705; Both - 5m - #7 243 · ₹174,848; Buy - 3m - #2 158 · ₹63,262; Buy - 3m - #6 165 · ₹50,472;
# Buy - 5m - #7 305 · ₹69,110; Sell - 5m - #1 178 · ₹118,544; Sell - 5m - #2 223 · ₹118,654; Sell - 5m - #3 196 · ₹109,000; Sell - 3m - #4 182 · ₹149,913;
# Sell - 3m - #6 171 · ₹121,247; Sell - 5m - #13 166 · ₹98,237; Sell - 5m - #14 167 · ₹85,979; Sell - 3m - #16 164 · ₹91,799.
def _sensex(*a, **k):
    return _touch_break(*a, symbol='SENSEX', premium=500, **k)


#   n   tab                              bar len fac  setups     stop wick tol   body outside from     until    sq-off  /day dir      vwap / BE / lock / SL %
for _sp in (
    _sensex(19, 'SENSEX - Both - 5m - #3', 5, 14, 2.5, 'both', 1, 0, 0.02, 50, 'first', '10:30', '13:00', '15:00', 1, 'both', sl_pct=30),
    _sensex(20, 'SENSEX - Both - 5m - #5', 5, 14, 2.5, 'both', 1, 0, 0.02, 50, 'close', '10:30', '13:00', '15:00', 5, 'both', vwap_side=True, sl_pct=25),
    _sensex(21, 'SENSEX - Both - 5m - #7', 5, 14, 2.5, 'both', 1, 0, 0.02, 50, 'close', '10:30', '13:00', '15:00', 1, 'both', sl_pct=35),
    _sensex(22, 'SENSEX - Buy - 3m - #2', 3, 14, 1.5, 'bounce', 0, 40, 0, 50, 'close', '10:30', '15:14', '15:00', 2, 'long', breakeven_rr=1.5, lock_to_rr=0.5, sl_pct=20),
    _sensex(23, 'SENSEX - Buy - 3m - #6', 3, 7, 1.5, 'bounce', 1, 40, 0, 50, 'first', '10:30', '15:14', '15:00', 2, 'long'),
    _sensex(24, 'SENSEX - Buy - 5m - #7', 5, 14, 1.5, 'bounce', 0, 0, 0.05, 50, 'first', '10:30', '15:14', '15:00', 1, 'long', vwap_side=True, breakeven_rr=2, lock_to_rr=1, sl_pct=20),
    _sensex(25, 'SENSEX - Sell - 5m - #1', 5, 14, 2, 'both', 1, 0, 0, 50, 'first', '10:30', '14:30', '15:15', 5, 'short', breakeven_rr=1.5, lock_to_rr=0.5, sl_pct=25),
    _sensex(26, 'SENSEX - Sell - 5m - #2', 5, 14, 2, 'both', 1, 0, 0, 50, 'first', '10:30', '15:14', '15:15', 5, 'short', breakeven_rr=1.5, lock_to_rr=0.5, sl_pct=25),
    _sensex(27, 'SENSEX - Sell - 5m - #3', 5, 14, 2, 'both', 1, 0, 0, 50, 'close', '10:30', '14:30', '15:15', 5, 'short', breakeven_rr=1.5, lock_to_rr=0.5, sl_pct=25),
    _sensex(28, 'SENSEX - Sell - 3m - #4', 3, 10, 3, 'both', 1, 25, 0, 50, 'first', '09:30', '14:30', '15:15', 2, 'short', sl_pct=20),
    _sensex(29, 'SENSEX - Sell - 3m - #6', 3, 14, 2, 'through', 0, 25, 0, 50, 'close', '10:00', '15:14', '15:15', 5, 'short', sl_pct=25),
    _sensex(30, 'SENSEX - Sell - 5m - #13', 5, 14, 2, 'both', 0, 0, 0, 50, 'first', '10:30', '14:30', '15:00', 5, 'short', breakeven_rr=1.5, lock_to_rr=0.5, sl_pct=25),
    _sensex(31, 'SENSEX - Sell - 5m - #14', 5, 14, 2, 'both', 1, 0, 0, 50, 'close', '10:30', '14:30', '15:15', 1, 'short', breakeven_rr=1.5, lock_to_rr=0.5, sl_pct=25),
    _sensex(69, 'SENSEX - Sell - 3m - #16', 3, 14, 2, 'both', 0, 0, 0, 50, 'close', '10:00', '14:30', '15:00', 1, 'short', vwap_side=True, sl_pct=20),
):
    SPECS[_sp.n] = _sp

# The ST Touch Break BANKNIFTY sub-tab (since 2026-12-06): the 9 rows ticked on a BANKNIFTY sweep's 🧩 Combined — Best
# Params popup (≈500, Score-ranked boards with VWAP side / breakeven / lock swept and a premium SL fitted per row):
# Both #1 #7, BUY #1 #2 #3 #10 #13, SELL #1 #2. They replaced the 22 rows of 2026-11-29 on 32-53: 32-40 reuse
# the numbers (their BROKER_1_ST32-40_* flags kept, no ST<n>_MODE so paper), 41-53 are gone with their
# BROKER_1_ST41-53_* flags (env backup scratch/Mine.env.bak-20261206-stb-bn); the old books are archived as
# simple_trader_<n>_*.removed-20261206.json. BANKNIFTY lists monthly options only: the contract is the nearest
# listed expiry, as every BANKNIFTY order path takes it. Board figures (2020 →, 1 lot, net of brokerage): Both #1
# 810 · ₹3,11,851, #7 212 · ₹1,68,899; BUY #1 168 · ₹1,16,979, #2 169 · ₹1,16,114, #3 257 · ₹1,27,206, #10 165 ·
# ₹67,671, #13 168 · ₹67,268; SELL #1 175 · ₹1,40,665, #2 191 · ₹1,53,991.
def _banknifty(*a, **k):
    return _touch_break(*a, symbol='BANKNIFTY', premium=500, **k)


#   n   tab                                 bar len fac  setups     stop wick tol   body outside from     until    sq-off  /day dir      vwap / BE / lock / SL %
for _sp in (
    _banknifty(32, 'BANKNIFTY - Both - 3m - #1',   3,  14, 2,   'through', 1, 0,  0.02, 50, 'close', '10:30', '15:14', '15:15', 1, 'both',  vwap_side=True),
    _banknifty(33, 'BANKNIFTY - Both - 5m - #7',   5,  14, 3,   'through', 1, 0,  0,    0,  'close', '09:15', '11:30', '15:15', 5, 'both'),
    _banknifty(34, 'BANKNIFTY - Buy - 15m - #1',   15, 14, 3,   'bounce',  1, 0,  0.05, 25, 'close', '09:15', '14:30', '15:15', 3, 'long',  breakeven_rr=1.5, lock_to_rr=0.25, sl_pct=25),
    _banknifty(35, 'BANKNIFTY - Buy - 15m - #2',   15, 14, 3,   'bounce',  1, 0,  0.05, 25, 'close', '09:15', '14:30', '15:15', 5, 'long',  breakeven_rr=1.5, lock_to_rr=0.25, sl_pct=25),
    _banknifty(36, 'BANKNIFTY - Buy - 15m - #3',   15, 14, 3,   'bounce',  1, 0,  0.05, 0,  'close', '09:15', '14:30', '15:15', 3, 'long',  breakeven_rr=1.5, lock_to_rr=0.25, sl_pct=25),
    _banknifty(37, 'BANKNIFTY - Buy - 3m - #10',   3,  7,  3,   'through', 0, 40, 0.1,  0,  'close', '10:30', '15:14', '15:00', 5, 'long',  vwap_side=True, sl_pct=30),
    _banknifty(38, 'BANKNIFTY - Buy - 5m - #13',   5,  14, 2,   'through', 1, 40, 0,    0,  'close', '10:30', '15:14', '15:15', 5, 'long'),
    _banknifty(39, 'BANKNIFTY - Sell - 3m - #1',   3,  7,  2.5, 'through', 1, 0,  0,    0,  'close', '09:30', '11:30', '15:15', 5, 'short', vwap_side=True),
    _banknifty(40, 'BANKNIFTY - Sell - 3m - #2',   3,  7,  2.5, 'through', 1, 0,  0,    25, 'close', '09:15', '11:30', '15:15', 5, 'short', vwap_side=True),
):
    SPECS[_sp.n] = _sp

# The ST Touch Break top tab's sub-tabs in order: (spec number, page key, DOM prefix). 8 keeps its original key.
# They are grouped by index on /algo (NIFTY, BANKNIFTY, SENSEX), and each index numbers its own from 1 (`mine_serial`).
_MINE_ORDER = {'NIFTY': 0, 'BANKNIFTY': 1, 'SENSEX': 2}
MINE_TABS = [(n, 'mine-nifty' if n == 8 else f'mine-{n}', 'mnn' if n == 8 else f'mn{n}')
             for n, sp in sorted(SPECS.items(), key=lambda kv: (_MINE_ORDER.get(kv[1].symbol, 9), kv[0]))
             if sp.kind == 'tb']
MINE_SYMBOLS = list(dict.fromkeys(SPECS[n].symbol for n, _k, _p in MINE_TABS))
# MINE_TABS stays after ST Touch Break left /algo (2026-12-08, below): /backtest's 🧲 group lists its rows from it.


def mine_serial(n: int) -> int:
    """The number /algo, /backtest and the alerts show for ST Touch Break spec `n`: its place among the
    tabs of its own index (NIFTY 1-8 = specs 8-15, SENSEX 1-14 = specs 19-31 + 69, BANKNIFTY 1-9 = specs 32-40)."""
    spec = lambda m: SPECS.get(m) or RETIRED[m]     # noqa: E731 — retired from /algo on 2026-12-08; /backtest still lists them
    sym = spec(n).symbol
    return [m for m, _k, _p in MINE_TABS if spec(m).symbol == sym].index(n) + 1


def _triple_st(n, tab, bar, direction, tol_pct, min_wick, color, confirm, break_days, buffer_pct, rr,
               symbol='SENSEX', premium=500, vwap_side=False, min_adx=0, square_off='15:15'):
    """A 3 SuperTrend Touch row run live (kind 'tst', service/triple_supertrend_live_engine): the numbers of one
    intraday Find Best Params row the user ticked on the Backtest page's 🧩 Combined popup (2026-12-02, SENSEX
    2020-01-01 → 2026-12-02, 5-minute, ≈500, 1 lot, option P&L net of brokerage) — the /backtest 🟢 3 SuperTrend ★
    group's rows. Entries from candles starting before 15:00, square-off 15:15, gap = skip, no premium SL / trail,
    as the board priced them; paper first. `vwap_side` / `min_adx` are the backtest's intraday trend filters
    (triple_supertrend_engine.trend_filter, 2026-12-03): a signal candle closing on the wrong side of the session VWAP,
    or with ADX(14) at or under `min_adx`, arms nothing — the rows priced with them on (NIFTY) carry them.
    `square_off` is the backtest's Square-off box (2026-12-04): out at it, and no entry from it (or 15:00, the earlier)
    — the BANKNIFTY rows were priced at 14:15."""
    dirs = {'both': 'both directions', 'long': 'BUY only', 'short': 'SELL only'}[direction]
    tgt = f'target {rr:g} R off the (10,4) line' if rr else 'no target'
    return Spec(n, '3 SuperTrend Touch', None, 'tst', symbol, 'spot', bar,
                'short' if direction == 'short' else 'long', premium, '09:15', 0, 0, 0, 10,
                dict(tol_pct=float(tol_pct), min_wick_pct=float(min_wick), confirm_days=int(confirm),
                     break_days=int(break_days), buffer_pct=float(buffer_pct), rr=float(rr or 0)),
                fixed=dict(direction=direction, color=color, entry_end=min('15:00', square_off), exit_cutoff=square_off,
                           vwap_side=bool(vwap_side), min_adx=float(min_adx)),
                rule=f'{symbol} {bar}-min, SuperTrend (10,3) (10,3.5) (10,4): a candle whose low (high) reaches a green'
                     f' (red) line' + (f' within {tol_pct:g} %' if tol_pct else '') + ', closing beyond all three, arms'
                     f' the signal candle — it or the next {confirm} that closes ' + (
                         'the trade\'s way' if color == 'match' else
                         f'the trade\'s way or rejects the line with a wick ≥ {min_wick:g} % of its range')
                     + ', still beyond all three; ≈' + f'{premium} CE (PE; {dirs}) bought the moment the index trades through'
                     f' its high (low)' + (f' by {buffer_pct:g} %' if buffer_pct else '') + f' within {break_days} candle(s)'
                     ' (a break candle closing beyond the (10,4) line, or opening past the level, ends it; none from'
                     f' {min("15:00", square_off)}). Out at the entry candle\'s close if it closes beyond any line, {tgt}, a close'
                     f' beyond the (10,4) line, or {square_off}; one at a time' + (
                         ' — only a signal candle closing on its side of the session VWAP' if vwap_side else '') + (
                         (' and' if vwap_side else ' — only a signal candle') + f' with ADX(14) above {min_adx:g}'
                         if min_adx else ''),
                tab=tab)


# The 3 SuperTrend group (2026-12-02): the seven rows ticked on the /backtest 3 SuperTrend Touch Best Params 🧩 Combined
# popup (SENSEX, 5-minute — each checked equal to the board's trades and ₹: #2 641 / ₹2,93,598 … #40 80 / ₹1,28,060).
#   n   tab                          bar dir      tol  wick colour   conf brk buffer rr
for _sp in (
    _triple_st(54, 'SENSEX - Both - 5m - #2',   5, 'both',  0.1, 0,  'match', 1, 1, 0.02, None),
    _triple_st(55, 'SENSEX - Both - 5m - #21',  5, 'both',  0,   0,  'match', 0, 2, 0.05, 3),
    _triple_st(56, 'SENSEX - Both - 5m - #24',  5, 'both',  0,   40, 'any',   0, 2, 0.05, 3),
    _triple_st(57, 'SENSEX - Sell - 5m - #31',  5, 'short', 0,   0,  'match', 0, 2, 0,    None),
    _triple_st(58, 'SENSEX - Sell - 5m - #34',  5, 'short', 0,   0,  'match', 0, 1, 0,    None),
    _triple_st(59, 'SENSEX - Sell - 5m - #37',  5, 'short', 0,   0,  'match', 0, 2, 0.05, 3),
    _triple_st(60, 'SENSEX - Sell - 5m - #40',  5, 'short', 0,   0,  'match', 0, 1, 0,    3),
    # 2026-12-03: row #2 ticked on the NIFTY board (2020-01-01 → 2026-12-03, ≈250, VWAP side + ADX > 20 on) — 3-minute,
    # re-run equal to the board's 1,855 trades (filters off it is 2,980: they are part of the row).
    _triple_st(61, 'NIFTY - Both - 3m - #2',    3, 'both',  0.1, 0,  'match', 0, 2, 0.02, 3,
               symbol='NIFTY', premium=250, vwap_side=True, min_adx=20),
    # 2026-12-04: the five rows ticked on the BANKNIFTY board (2020-01-01 → 2026-12-04, ≈500 monthly, lot 30, VWAP side +
    # ADX > 20, square-off 14:15 — the page's BANKNIFTY default that day). The popup hides the timeframe: re-run, all five
    # are 3-minute (1,220 / 430 / 429 / 433 / 442 index trades vs the board's 1,214 / 425 / 424 / 428 / 437 priced — the
    # gap is the board's unpriced legs); 5m reads ~232 for the SELL rows, 15:15 or filters off far more. (They were first
    # put on 5m by a re-run that passed direction 'short', which the engine reads as both.) Specs 62-66 had never been used.
    _triple_st(62, 'BANKNIFTY - Both - 3m - #12', 3, 'both', 0.1, 0, 'match', 2, 1, 0.02, 3,
               symbol='BANKNIFTY', vwap_side=True, min_adx=20, square_off='14:15'),
    _triple_st(63, 'BANKNIFTY - Sell - 3m - #25', 3, 'short', 0.1, 40, 'any', 2, 1, 0.05, 3,
               symbol='BANKNIFTY', vwap_side=True, min_adx=20, square_off='14:15'),
    _triple_st(64, 'BANKNIFTY - Sell - 3m - #26', 3, 'short', 0.1, 40, 'any', 1, 1, 0.05, 3,
               symbol='BANKNIFTY', vwap_side=True, min_adx=20, square_off='14:15'),
    _triple_st(65, 'BANKNIFTY - Sell - 3m - #27', 3, 'short', 0.1, 25, 'any', 1, 1, 0.05, 3,
               symbol='BANKNIFTY', vwap_side=True, min_adx=20, square_off='14:15'),
    _triple_st(66, 'BANKNIFTY - Sell - 3m - #29', 3, 'short', 0.1, 40, 'any', 2, 1, 0.05, 2,
               symbol='BANKNIFTY', vwap_side=True, min_adx=20, square_off='14:15'),
):
    SPECS[_sp.n] = _sp

# The 3 SuperTrend top tab's sub-tabs: (spec number, page key, DOM prefix). One index row on the page (SENSEX 54-60,
# NIFTY 61, BANKNIFTY 62-66), each index numbering its own, as ST Touch Break does.
TST_TABS = [(n, f'tst-{n}', f'ts{n}') for n, sp in SPECS.items() if sp.kind == 'tst']


_SAI_GATES = ('st', 'rsi', 'bb', 'wr', 'cci', 'ema', 'pivot', 'cpr')
_SAI_LABEL = {'st': 'ST', 'rsi': 'RSI', 'bb': 'BB', 'wr': '%R', 'cci': 'CCI', 'ema': 'EMA', 'pivot': 'PP', 'cpr': 'CPR'}


def _all_ind(n, tab, bar, gates, st_period, st_mult, bb_period, bb_mult, rsi_level, wr_level, cci_level, cpr_narrow,
             stop_mode, entry_start, entry_end, max_trades, exit_cutoff, symbol='NIFTY', premium=250,
             sl_pct=15, tsl_x=15, tsl_y=10):
    """An ALL Indicators row run live (kind 'st', group 'sai'): the numbers of one Find Best Params row the user ticked on
    the Backtest page's ALL Indicators board (2026-12-06, NIFTY 2020-01-01 → 2026-12-06, ≈250 CE, premium SL 15 % + trail
    15 / 10, 1 lot) — the /backtest 🎓 ALL Indicators ★ group's rows. `gates` is the row's label ('ST+BB+%R+PP+CPR'): a gate
    not in it is not asked. Lengths the board did not sweep are the page's (RSI 14, %R 14, CCI 20, EMA 200, RSI cap 85).
    `stop_mode` 'touch' = out the moment the index trades through the previous candle's SuperTrend line (watched on the
    poll and each closed minute, as ST Touch Break's); 'close' = a candle closing below it. Long only; paper first."""
    on = {g for g in _SAI_GATES if _SAI_LABEL[g] in gates.split('+')}
    rsi_cap = 85.0
    params = dict(st_period=st_period, st_mult=float(st_mult), rsi_period=14, rsi_level=float(rsi_level),
                  rsi_cap=rsi_cap, bb_period=bb_period, bb_mult=float(bb_mult), wr_period=14, wr_level=float(wr_level),
                  cci_period=20, cci_level=float(cci_level), ema_period=200, cpr_narrow=float(cpr_narrow or 0))
    fixed = {'use_' + g: g in on for g in _SAI_GATES if g != 'cpr'}
    fixed.update(use_cpr_narrow='cpr' in on, stop_mode=stop_mode, entry_end=entry_end, exit_cutoff=exit_cutoff)
    parts = []
    if 'st' in on:
        parts.append(f'above SuperTrend({st_period},{st_mult:g})')
    if 'rsi' in on:
        parts.append(f'RSI(14) {rsi_level:g}-{rsi_cap:g}')
    if 'bb' in on:
        parts.append(f'close above BB({bb_period},{bb_mult:g}) upper')
    if 'wr' in on:
        parts.append(f'%R(14) > {wr_level:g}')
    if 'cci' in on:
        parts.append(f'CCI(20) > {cci_level:g}')
    if 'ema' in on:
        parts.append('above EMA(200)')
    if 'pivot' in on:
        parts.append('above R1')
    if 'cpr' in on:
        parts.append(f'CPR narrower than {cpr_narrow:g} %')
    stop = ('the index trading through the previous candle\'s SuperTrend line' if stop_mode == 'touch'
            else 'a candle closing below SuperTrend')
    return Spec(n, 'ALL Indicators', StAllIndicatorsEngine, 'st', symbol, 'spot', bar, 'long', premium, entry_start,
                sl_pct, tsl_x, tsl_y, max_trades, params, fixed=fixed,
                rule=f'{symbol} {bar}-min, signals {entry_start}-{entry_end}: ' + ', '.join(parts) +
                     f' on a closed candle → buy the ≈{premium} CE at once; exit on {stop}, square-off {exit_cutoff};'
                     f' premium SL {sl_pct:g} %, trailing +{tsl_y:g} % of entry per +{tsl_x:g} % risen; up to {max_trades} a day',
                tab=tab, group='sai')


# The ALL Indicators group (2026-12-06): the four INTRADAY rows the user ticked on the ALL Indicators Find Best Params board
# (all timeframes, NIFTY 2020-01-01 → 2026-12-06, ≈250, SL 15 % / TSL 15-10, 1 lot, net of brokerage — each re-run equal to
# the board's trades and ₹ to the rupee). The four 1-hour / 1-day rows ticked with them were carried live as specs 74-77 for
# a few hours on 2026-12-07 and removed the same day with the backtest's 1h / 1d timeframes, at the user's ask. Specs 70-73 had
# never been used; no broker flags. Board figures (trades · net ₹): 1m #1 206 · ₹82,655; 1m #2 297 · ₹1,20,303;
# 3m #1 251 · ₹2,17,022; 3m #3 248 · ₹2,08,043.
#   n   tab                          bar gates                          len fac  bb  bbx rsi  %R   cci cpr  stop     from     until    /day sq-off
for _sp in (
    _all_ind(70, 'NIFTY - Buy - 1m - #1', 1, 'ST+RSI+BB+%R+CCI+PP+CPR', 7, 1.5, 20, 3, 70, -30, 0, 0.2, 'close', '09:15', '13:00', 5, '15:14'),
    _all_ind(71, 'NIFTY - Buy - 1m - #2', 1, 'ST+RSI+BB+%R+CCI+EMA+PP+CPR', 7, 1.5, 20, 3, 70, -30, 0, 0.2, 'close', '09:15', '15:14', 5, '15:14'),
    _all_ind(72, 'NIFTY - Buy - 3m - #1', 3, 'ST+BB+%R+PP+CPR', 7, 2, 15, 3, 60, -40, 100, 0.2, 'touch', '09:15', '15:14', 5, '15:14'),
    _all_ind(73, 'NIFTY - Buy - 3m - #3', 3, 'ST+BB+%R+PP+CPR', 7, 2, 15, 3, 60, -40, 100, 0.2, 'close', '09:15', '15:14', 5, '15:14'),
):
    SPECS[_sp.n] = _sp

# The ALL Indicators top tab's sub-tabs: (spec number, page key, DOM prefix).
SAI_TABS = [(n, f'sai-{n}', f'sa{n}') for n, sp in SPECS.items() if sp.group == 'sai']


# ── 🏆 All-round #1: one /algo tab of its own (2026-12-08) ────────────────────────────────────────────────────────
# The user: "convert the All groups popup's ⚡ Optimize 🏆 All-round #1 row to live … don't edit the existing ones, use a
# new tab and include all the strategies". The set is 37 rows. Every one is a spec of its OWN here (74-110): a copy of the
# live spec it came from (Simple Trader, ST Touch Break, 3 SuperTrend, ALL Indicators 70-71 — same engine, numbers, window
# and stops; `source` names it), or, for the 16 ALL Indicators rows that were backtest-only (/backtest 🎓 rows m3 c2 c5 b3
# b4 d1 d3 e2 e3 e4 g1 s1 s2 s5 s6 w1), the row itself with its own symbol, premium and fitted premium stop. So this tab has
# its own threads, books (simple_trader_<n>_*.json) and flags (ST<n>_*, BROKER_<i>_ST<n>_ACTIVE|LOTS): assigning a broker
# here trades the set without touching the original tabs, and the original tabs' ST<n>_* overrides are NOT carried over
# (a copy reads the backtest row's numbers). `portfolio` keeps them off MINE_TABS / HULL_TABS / TST_TABS / SAI_TABS.
PORTFOLIOS = {'simple': 'Simple Trader', 'ar1': '🏆 All-round #1', 'bs1': '⭐ Best score #1', 'hr1': '📈 Highest return #1'}
AR1_FIRST = 78                                   # 74-77 (Simple Trader 2 3 5 7) left on 2027-01-01: see _PF_SIMPLE_FIRST; not reused
AR1_SOURCES = (10, 14, 34, 35, 37, 38, 39, 40, 19, 25, 29,   # ST Touch Break NIFTY 3 7 · BANKNIFTY 3 4 6 7 8 9 · SENSEX 1 7 11
               66, 57, 58, 60,                  # 3 SuperTrend BANKNIFTY #29 · SENSEX #31 #34 #40
               70, 71)                          # ALL Indicators NIFTY 1m #1 #2
_KIND_NAME = {'tb': 'ST Touch Break', 'hs': 'Hull Suite', 'tst': '3 SuperTrend', 'st': 'Simple Trader', 'ema': 'Simple Trader'}


def family(sp: 'Spec') -> str:
    """The strategy family a spec belongs to, as /algo names its top tabs."""
    if sp.group == 'sai':
        return 'ALL Indicators'
    if sp.group == 'stf' and sp.portfolio == 'simple':      # one rule on three indexes: its own tab lists them by index
        return sp.symbol
    return _KIND_NAME.get(sp.kind, 'Simple Trader')


def _pf_copy(n: int, o: 'Spec', pf: str, source) -> 'Spec':
    """Spec `n` on portfolio tab `pf`: a copy of `o` (same engine, numbers, window, stops), its own params / fixed."""
    sp = copy.copy(o)
    sp.n, sp.portfolio, sp.source = n, pf, source
    sp.params, sp.fixed = dict(o.params), dict(o.fixed)
    if not sp.tab:                              # Simple Trader 1-7 carry no tab name
        sp.tab = f'{sp.symbol} - {o.name}'
    return sp


def _ar1_copy(n: int, src: int) -> 'Spec':
    return _pf_copy(n, SPECS[src], 'ar1', src)


def _ar1_new(n: int, sp: 'Spec') -> 'Spec':
    sp.n, sp.portfolio, sp.source = n, 'ar1', None
    return sp


_SAI_ROW_IDS = ('m3', 'c2', 'c5', 'b3', 'b4', 'd1', 'd3', 'e2', 'e3', 'e4', 'g1', 's1', 's2', 's5', 's6', 'w1')
_AR1_NEW = (
    #   n   tab                                  bar gates                          len fac  bb  bbx rsi  %R   cci  cpr  stop     from     until  /day sq-off
    _all_ind(0, 'NIFTY - Buy - 1m - #3', 1, 'ST+RSI+BB+%R+CCI+EMA+PP+CPR', 7, 1.5, 20, 3, 70, -30, 0, 0.2, 'close', '09:15', '15:14', 3, '15:14'),
    _all_ind(0, 'NIFTY - Buy - 3m - #2 · SL 12', 3, 'ST+BB+%R+PP+CPR', 7, 2, 15, 3, 60, -40, 100, 0.2, 'close', '09:15', '15:14', 5, '15:14',
             sl_pct=12, tsl_x=10, tsl_y=5),
    _all_ind(0, 'NIFTY - Buy - 3m - #5 · SL 12', 3, 'ST+BB+%R+PP+CPR', 7, 2, 15, 3, 60, -40, 100, 0.2, 'touch', '09:15', '15:14', 5, '15:14',
             sl_pct=12, tsl_x=10, tsl_y=5),
    *[_all_ind(*a, symbol='BANKNIFTY', premium=500, **k) for a, k in (
        ((0, 'BANKNIFTY - Buy - 1m - #3', 1, 'ST+BB+EMA+PP+CPR', 7, 1.5, 20, 3.5, 60, -30, 100, 0.2, 'close', '09:15', '14:30', 2, '15:14'), dict(sl_pct=10, tsl_x=10, tsl_y=5)),
        ((0, 'BANKNIFTY - Buy - 1m - #4', 1, 'ST+BB+EMA+PP+CPR', 7, 1.5, 20, 3.5, 60, -30, 100, 0.2, 'close', '09:15', '15:14', 2, '15:00'), dict(sl_pct=10, tsl_x=10, tsl_y=5)),
        ((0, 'BANKNIFTY - Buy - 2m - #1', 2, 'ST+RSI+BB+CCI+PP', 7, 2, 15, 2.5, 70, -30, 150, 0, 'close', '09:15', '15:14', 5, '15:14'), dict(sl_pct=15, tsl_x=15, tsl_y=10)),
        ((0, 'BANKNIFTY - Buy - 2m - #3', 2, 'ST+RSI+BB+CCI+PP', 7, 1.5, 15, 2.5, 70, -30, 150, 0, 'close', '10:00', '15:14', 5, '15:14'), dict(sl_pct=12, tsl_x=10, tsl_y=5)),
        ((0, 'BANKNIFTY - Buy - 3m - #2', 3, 'ST+RSI+BB+PP', 7, 1.5, 20, 2.5, 70, -30, 100, 0, 'touch', '10:00', '15:14', 5, '15:00'), dict(sl_pct=15, tsl_x=15, tsl_y=10)),
        ((0, 'BANKNIFTY - Buy - 3m - #3', 3, 'ST+RSI+BB+PP', 7, 1.5, 20, 2.5, 70, -30, 100, 0, 'touch', '10:00', '15:14', 2, '15:00'), dict(sl_pct=15, tsl_x=15, tsl_y=10)),
        ((0, 'BANKNIFTY - Buy - 3m - #4', 3, 'ST+RSI+BB+PP', 7, 1.5, 20, 2.5, 70, -30, 100, 0, 'touch', '10:00', '14:30', 5, '15:00'), dict(sl_pct=15, tsl_x=15, tsl_y=10)),
        ((0, 'BANKNIFTY - Buy - 15m - #1', 15, 'ST+RSI+CCI+EMA+CPR', 7, 1.5, 20, 2, 65, -30, 0, 0.2, 'close', '09:15', '15:14', 1, '15:00'), dict(sl_pct=15, tsl_x=15, tsl_y=10)),
    )],
    *[_all_ind(*a, symbol='SENSEX', premium=500, **k) for a, k in (
        ((0, 'SENSEX - Buy - 1m - #1', 1, 'ST+BB+%R+CCI+PP+CPR', 14, 1.5, 15, 3.5, 60, -30, 0, 0.2, 'close', '09:15', '15:14', 5, '15:14'), dict(sl_pct=10, tsl_x=10, tsl_y=5)),
        ((0, 'SENSEX - Buy - 1m - #2', 1, 'ST+BB+PP+CPR', 7, 2.5, 20, 3.5, 60, -30, 100, 0.2, 'close', '09:15', '15:14', 5, '15:14'), dict(sl_pct=15, tsl_x=10, tsl_y=5)),
        ((0, 'SENSEX - Buy - 1m - #5', 1, 'ST+BB+%R+CCI+PP+CPR', 10, 2, 20, 3.5, 60, -20, 0, 0.2, 'close', '09:15', '15:14', 5, '15:14'), dict(sl_pct=12, tsl_x=10, tsl_y=5)),
        ((0, 'SENSEX - Buy - 1m - #6', 1, 'ST+BB+%R+CCI+PP+CPR', 10, 3, 20, 3.5, 60, -30, 0, 0.2, 'close', '09:15', '15:14', 5, '15:14'), dict(sl_pct=10, tsl_x=10, tsl_y=5)),
        ((0, 'SENSEX - Buy - 2m - #1', 2, 'ST+RSI+BB+%R+CCI+PP+CPR', 7, 1.5, 15, 3, 65, -30, 150, 0.2, 'close', '09:15', '15:14', 2, '15:14'), dict(sl_pct=12, tsl_x=10, tsl_y=5)),
    )],
)
for _i, _src in enumerate(AR1_SOURCES):
    SPECS[AR1_FIRST + _i] = _ar1_copy(AR1_FIRST + _i, _src)
for _i, _sp in enumerate(_AR1_NEW):
    _n = AR1_FIRST + len(AR1_SOURCES) + _i
    SPECS[_n] = _ar1_new(_n, _sp)


# ── ⭐ Best score #1: a second portfolio tab (2026-12-08) ──────────────────────────────────────────────────────────
# The 🧩 All groups popup's ⚡ Optimize ⭐ Best score #1 set (29 rows), at the user's ask: "convert this Best Score #1 to
# the Algo live in a separate tab as like in All-round #1". Specs 111-139, built exactly as 🏆's: a copy of the live spec
# (`source`), or of the backtest-only 🎓 ALL Indicators row (`source` None) — the 10 rows 🏆 already holds are copied
# from there, three (c3, b1, s3) are new. Own threads, books, flags and brokers; neither the original tabs nor 🏆 change.
_SAI_ROWS = dict(zip(_SAI_ROW_IDS, (SPECS[AR1_FIRST + len(AR1_SOURCES) + i] for i in range(len(_SAI_ROW_IDS)))))
_SAI_ROWS.update(
    c3=_all_ind(0, 'NIFTY - Buy - 3m - #3 · SL 12', 3, 'ST+BB+%R+CCI+PP+CPR', 7, 2, 15, 3, 60, -40, 150, 0.2, 'close', '09:15', '15:14', 5, '15:14',
                sl_pct=12, tsl_x=10, tsl_y=5),
    b1=_all_ind(0, 'BANKNIFTY - Buy - 1m - #1', 1, 'ST+BB+EMA+PP+CPR', 7, 1.5, 20, 3.5, 60, -30, 100, 0.2, 'close', '09:15', '15:14', 2, '15:14',
                symbol='BANKNIFTY', premium=500, sl_pct=12, tsl_x=10, tsl_y=5),
    s3=_all_ind(0, 'SENSEX - Buy - 1m - #3', 1, 'ST+BB+%R+CCI+PP+CPR', 7, 2.5, 20, 3.5, 60, -40, 0, 0.2, 'touch', '09:15', '15:14', 5, '15:14',
                symbol='SENSEX', premium=500, sl_pct=15, tsl_x=10, tsl_y=5),
)
BS1_FIRST = 115                                      # 111-114 (Simple Trader 2 3 5 7) left on 2027-01-01; not reused
BS1_ROWS = (10, 34, 37, 39, 19, 25, 29,             # ST Touch Break NIFTY 3 · BANKNIFTY 3 6 8 · SENSEX 1 7 11
            66, 58, 60,                             # 3 SuperTrend BANKNIFTY #29 · SENSEX #34 #40
            70, 71, 'c2', 'c3',                     # ALL Indicators NIFTY 1m #1 #2, 3m #2 #3 · SL 12
            'b1', 'b3', 'd1', 'e2', 'e3', 'e4', 'g1',   # BANKNIFTY 1m #1 #3, 2m #1, 3m #2 #3 #4, 15m #1
            's2', 's3', 's5', 's6')                 # SENSEX 1m #2 #3 #5 #6
for _i, _row in enumerate(BS1_ROWS):
    SPECS[BS1_FIRST + _i] = (_pf_copy(BS1_FIRST + _i, SPECS[_row], 'bs1', _row) if isinstance(_row, int)
                             else _pf_copy(BS1_FIRST + _i, _SAI_ROWS[_row], 'bs1', None))


# ── 📈 Highest return #1: a third portfolio tab (2026-12-10) ─────────────────────────────────────────────────────────
# The user: "deploy this Highest return a year #1 into Live Algo with new tab and backtest new group", then the same
# afternoon "update … Highest return #1 as like image attached with selected strategy": the 18 rows ticked on /backtest →
# 🔎 All Best Params → Combined (2020-01-01 → 2026-12-09, 1 lot, net of brokerage, 4,020 trades). They replaced the first
# set (10 rows, specs 140-149, which ran on paper for that afternoon only; its numbers are in git). Unlike 🏆 / ⭐ these are
# rows of that day's Find Best Params boards, not copies of a strategy that already exists, so `source` is None and the
# numbers below are the only record of them; /backtest's group of the same name reads them from here (pages._pf_own_rows,
# OWN_PF). Each was recovered by re-running its board offline and matching it to the ticked chip ("#n" = the chip's place).
def _hr1_new(n: int, sp: 'Spec') -> 'Spec':
    sp.n, sp.portfolio, sp.source = n, 'hr1', None
    return sp


HR1_FIRST = 153              # 140-149 were the first set, 150-152 its old Simple Trader rows (left 2027-01-01): do not reuse them
# ' · 10 Dec' keeps these apart from the older 🏆 / ⭐ rows of the same board place (strategy_brokers.resolve goes by name)
_HR1_ROWS = (
    #            tab                                    bar len fac setups  stop wick tol body outside from     until    sq-off  /day dir
    _touch_break(0, 'NIFTY - Buy - 3m - #3 · 10 Dec', 3, 14, 3, 'through', 0, 25, 0, 0, 'close', '10:30', '14:30', '15:15', 1, 'long', sl_pct=20),
    _touch_break(0, 'NIFTY - Buy - 5m - #17 · 10 Dec', 5, 10, 3, 'through', 0, 25, 0.02, 50, 'close', '10:30', '14:30', '15:15', 1, 'long', sl_pct=20),
    _touch_break(0, 'NIFTY - Sell - 3m - #4 · 10 Dec', 3, 10, 3, 'through', 0, 25, 0.02, 25, 'close', '09:30', '13:00', '15:00', 5, 'short', sl_pct=20),
    _touch_break(0, 'BANKNIFTY - Both - 15m - #7 · 10 Dec', 15, 7, 2, 'through', 0, 25, 0, 0, 'first', '09:15', '14:30', '15:15', 5, 'both',
                 symbol='BANKNIFTY', premium=500, breakeven_rr=1, lock_to_rr=0.25, sl_pct=25),
    _touch_break(0, 'BANKNIFTY - Buy - 15m - #1 · 10 Dec', 15, 14, 3, 'bounce', 0, 0, 0.05, 0, 'first', '09:15', '14:30', '15:15', 5, 'long',
                 symbol='BANKNIFTY', premium=500, breakeven_rr=1, lock_to_rr=0, sl_pct=25),
    _touch_break(0, 'BANKNIFTY - Sell - 3m - #1 · 10 Dec', 3, 7, 2.5, 'through', 1, 0, 0, 0, 'close', '09:30', '11:30', '15:15', 5, 'short',
                 symbol='BANKNIFTY', premium=500, vwap_side=True, breakeven_rr=2, lock_to_rr=1),
    _touch_break(0, 'BANKNIFTY - Sell - 5m - #13 · 10 Dec', 5, 10, 3, 'through', 1, 0, 0, 0, 'close', '09:15', '15:14', '15:15', 1, 'short',
                 symbol='BANKNIFTY', premium=500, vwap_side=True, sl_pct=25),
    _touch_break(0, 'SENSEX - Both - 15m - #13 · 10 Dec', 15, 7, 1.5, 'bounce', 1, 25, 0, 0, 'first', '10:00', '15:14', '15:15', 1, 'both',
                 symbol='SENSEX', premium=500, breakeven_rr=2, lock_to_rr=1, sl_pct=20),
    _touch_break(0, 'SENSEX - Buy - 3m - #1 · 10 Dec', 3, 7, 2, 'bounce', 1, 25, 0, 0, 'close', '09:30', '14:30', '15:15', 2, 'long',
                 symbol='SENSEX', premium=500, breakeven_rr=2, lock_to_rr=1, sl_pct=30),
    _touch_break(0, 'SENSEX - Sell - 15m - #20 · 10 Dec', 15, 10, 2, 'bounce', 0, 0, 0.05, 0, 'first', '10:00', '15:14', '15:15', 5, 'short',
                 symbol='SENSEX', premium=500, breakeven_rr=1, lock_to_rr=0.5),
    _hull(0, 'SENSEX - Both - 15m - #1 · 10 Dec', 15, 200, 50, 20, 24, 3, 0, 3, False, 0.2, 'two_bar', 5, 0, 1.5, 'both', '09:45', '13:30', '15:15', 2,
          lock_to_rr=0.25, trail_atr=4, sl_pct=25, symbol='SENSEX', premium=500),
    _all_ind(0, 'BANKNIFTY - Buy - 2m - #1 · 10 Dec', 2, 'ST+RSI+BB+CCI+PP', 7, 2, 15, 2.5, 70, -30, 150, 0, 'close', '09:15', '15:14', 5, '15:00',
             symbol='BANKNIFTY', premium=500, sl_pct=15, tsl_x=10, tsl_y=5),
    _all_ind(0, 'BANKNIFTY - Buy - 3m - #3 · 10 Dec', 3, 'ST+RSI+BB+PP', 7, 1.5, 20, 2.5, 70, -30, 100, 0, 'touch', '10:00', '15:14', 2, '15:00',
             symbol='BANKNIFTY', premium=500, sl_pct=15, tsl_x=15, tsl_y=10),
    _all_ind(0, 'SENSEX - Buy - 1m - #2 · 10 Dec', 1, 'ST+BB+PP+CPR', 7, 2.5, 20, 3.5, 60, -30, 100, 0.2, 'close', '09:15', '15:14', 5, '15:14',
             symbol='SENSEX', premium=500, sl_pct=15, tsl_x=10, tsl_y=5),
    _all_ind(0, 'SENSEX - Buy - 1m - #3 · 10 Dec', 1, 'ST+BB+%R+CCI+PP+CPR', 7, 2.5, 20, 3.5, 60, -40, 0, 0.2, 'touch', '09:15', '15:14', 5, '15:14',
             symbol='SENSEX', premium=500, sl_pct=15, tsl_x=10, tsl_y=5),
)
for _i, _sp in enumerate(_HR1_ROWS):
    SPECS[HR1_FIRST + _i] = _hr1_new(HR1_FIRST + _i, _sp)


# ── Simple Trader: the eight ticked rows (2026-12-31) ────────────────────────────────────────────────────────────────
# The user: "Ticked strategy should be updated or replaced in Simple Trader group and also with live algo Simple Trader".
# The rows ticked on /backtest → ⛏️ Mine → 🎓 Simple Trader → 🧩 Combined → ⚡ Optimize, 🎯 Your targets #1, in place of
# Simple Trader 1-7 (now in RETIRED, still the templates of the 🏆 / ⭐ / 📈 rows). "#n" = the row's place on that day's
# board of its index and candles; each spec's numbers are the board's, and together, at most 3 trades open at once, they
# re-ran to the popup's figures: 1,936 trades, 42.8 % win, ₹11,11,553 after brokerage and ₹300 slippage, drawdown ₹39,243
# (2020-01-01 → 2026-12-31, 1 lot). They follow the popup's order (row id), which decides who trades when two signals share
# the last free place; keep it. All eight: CE and PE (exact mirror), a PE only under NIFTY's / the index's 5-day average
# close, no trade after a day over 1.3 × the usual range, at least 1.75 ATR from the 20-candle EMA, done for the day after a
# win. Same broker set (SIMPLE) and ALGO_SIMPLE_SWITCH as the seven had. Numbers 1-7 are not reused.
SIMPLE_FIRST = 168
SIMPLE_MAX_OPEN = 3          # ALGO_SIMPLE_MAX_OPEN overrides; 0 = no limit
STF_WARMUP_DAYS = 45         # as the backtest: 10 sessions of ranges and a settled EMA 200
_STF_COMMON = dict(avg5='pe', stop_after_win=True, max_prev_range=1.3, min_ema_atr=1.75)


def _full_row(n, symbol, bar, place, gates, st, bb, rsi=60, wr=-30, cci=100, stop_mode='close', entry_end='15:14',
              exit_cutoff='15:14', sl=(12, 10, 5)):
    """One Find Best Params row of 🎓 Simple Trader run live (kind 'st', group 'stf', SimpleTraderFullEngine): its gates and
    numbers, the page's for what the row does not ask (as `_all_ind`)."""
    base = _all_ind(n, '', bar, gates, st[0], st[1], bb[0], bb[1], rsi, wr, cci, 0.2 if 'CPR' in gates.split('+') else 0,
                    stop_mode, '09:15', entry_end, 5, exit_cutoff, symbol=symbol, premium=250 if symbol == 'NIFTY' else 500,
                    sl_pct=sl[0], tsl_x=sl[1], tsl_y=sl[2])
    asks = base.rule.split(': ', 1)[1].split(' on a closed candle')[0]
    out = "the index trading through the previous candle's SuperTrend line" if stop_mode == 'touch' else 'a candle closing beyond SuperTrend'
    c = _STF_COMMON
    return Spec(n, 'Simple Trader', SimpleTraderFullEngine, 'st', symbol, 'spot', bar, 'both', base.premium, '09:15', *sl, 5,
                base.params, fixed=dict(base.fixed, **c),
                rule=f'{symbol} {bar}-min, signals 09:15-{entry_end}: {asks} on a closed candle → buy the ≈{base.premium} CE at once,'
                     f' or the PE on the exact opposite; exit on {out} · a PE only while the index is under its 5-day average close'
                     f' · at least {c["min_ema_atr"]:g} ATR from the 20-candle EMA; nothing after a day over {c["max_prev_range"]:g} × the usual'
                     f' range; done for the day after a win',
                tab=f'Both - {bar}m - #{place}', group='stf', portfolio='simple')


for _sp in (
    _full_row(168, 'BANKNIFTY', 3, 7, 'ST+RSI+BB+PP+CPR', (7, 3), (20, 3.3), rsi=78),
    _full_row(169, 'BANKNIFTY', 5, 7, 'ST+BB+EMA+PP+CPR', (7, 1.5), (20, 3), stop_mode='touch', sl=(15, 25, 15)),
    _full_row(170, 'BANKNIFTY', 5, 9, 'ST+BB+CCI+EMA+PP', (10, 1.5), (15, 2.5), cci=250, sl=(15, 25, 15)),
    _full_row(171, 'NIFTY', 3, 1, 'ST+RSI+BB+%R+CCI+PP+CPR', (14, 3), (15, 2.5), rsi=72, wr=-12, cci=120),
    _full_row(172, 'NIFTY', 3, 11, 'ST+RSI+BB+%R+CCI+PP+CPR', (10, 1.5), (15, 2.5), rsi=78, wr=-25, cci=120),
    _full_row(173, 'NIFTY', 3, 5, 'ST+RSI+BB+%R+PP+CPR', (10, 1.5), (15, 2.5), rsi=78, wr=-40, sl=(15, 25, 15)),
    _full_row(174, 'NIFTY', 3, 7, 'ST+RSI+BB+%R+CCI+PP+CPR', (10, 1.5), (15, 2.5), rsi=66, wr=-25, cci=250),
    _full_row(175, 'SENSEX', 3, 5, 'ST+RSI+BB+CCI+EMA+PP+CPR', (7, 1.5), (15, 2), rsi=60, cci=250, entry_end='14:30',
              exit_cutoff='15:00', sl=(15, 25, 15)),
):
    SPECS[_sp.n] = _sp
SIMPLE_TABS = [(n, f'simple-{n}', f'sim{n}') for n, sp in SPECS.items() if sp.portfolio == 'simple']

# ── The same eight on 🏆 / ⭐ / 📈 (2027-01-01) ────────────────────────────────────────────────────────────────────────
# The user: these three tabs still held the old Simple Trader rows (2 3 5 7; 📈 had three rows of its own). Each now opens with
# copies of the eight (`source`), with own threads and books, and holds a limited number of trades at once (MAX_OPEN): the swap
# raises the net, the limit is what cuts the capital. 1 lot, 2020-26, after brokerage and ₹300 slippage, before → after:
# 🏆 ₹33.2 L on ₹3.32 L → ₹35.7 L on ₹2.04 L; ⭐ ₹28.1 L on ₹2.67 L → ₹32.8 L on ₹1.90 L; 📈 ₹17.3 L on ₹1.39 L → ₹24.4 L on
# ₹1.52 L. In-sample: in 2025-26 alone 🏆 returns no more per rupee than its old rows under the same limit.
_PF_SIMPLE_FIRST = {'ar1': 176, 'bs1': 184, 'hr1': 192}          # next free number: 200
for _pf, _first in _PF_SIMPLE_FIRST.items():
    for _i, (_src, _k, _p) in enumerate(SIMPLE_TABS):
        _sp = SPECS[_first + _i] = _pf_copy(_first + _i, SPECS[_src], _pf, _src)
        _sp.tab = f'{_sp.symbol} - {_sp.tab}'


def _tabs(pf: str, prefix: str):
    """A tab's sub-tabs, Simple Trader first: (spec number, page key, DOM prefix)."""
    ns = sorted((n for n, sp in SPECS.items() if sp.portfolio == pf), key=lambda n: SPECS[n].group != 'stf')
    return [(n, f'{pf}-{n}', f'{prefix}{n}') for n in ns]


AR1_TABS, BS1_TABS, HR1_TABS = _tabs('ar1', 'ar'), _tabs('bs1', 'bs'), _tabs('hr1', 'hr')
# Every portfolio tab's sub-tabs, by id.
PF_TABS = {'simple': SIMPLE_TABS, 'ar1': AR1_TABS, 'bs1': BS1_TABS, 'hr1': HR1_TABS}
OWN_PF = ('simple', 'hr1')   # tabs whose rows are numbers of their own: /backtest builds its group from the specs
# tab → the most trades its strategies may hold open together (the rest are followed on paper, see simple_trader_algo)
MAX_OPEN = {'simple': SIMPLE_MAX_OPEN, 'ar1': 5, 'bs1': 6, 'hr1': 4}     # ALGO_<KEY>_MAX_OPEN overrides; 0 = no limit
# (🏆 was 6 for some hours: 5 makes room for 🌙 Overnight Momentum at the same account, Broker 1)

# ── Retired from /algo (2026-12-08) ──────────────────────────────────────────────────────────────────────────────────
# The user: "remove the Hull Suite, 3 SuperTrend, All Indicator and its all data … only in the Algo route not in the
# backtest". Their own live specs (Hull Suite 16-18 + 67-68, 3 SuperTrend 54-66, ALL Indicators 70-73) leave SPECS, so no
# thread, /api/algo/simple-trader-<n> route, broker flag, Compare key or /algo tab is made for them. They stay here only as
# the templates the 🏆 / ⭐ copies above were built from (those copies, specs 74-139, keep trading on their own tabs).
# Their books were archived as simple_trader_<n>_*.removed-20261208.json and their env lines removed (backup
# scratch/Mine.env.bak-20261208-retire). /backtest is untouched: its 🌀 / 🟢 / 🎓 ★ rows are its own (backtest.js).
# ST Touch Break's own specs (8-15, 19-40, 69) followed the same evening ("Remove ST Touch Break also"): archived
# *.removed-20261208b.json, env backup scratch/Mine.env.bak-20261208-group. MINE_TABS keeps listing them for /backtest.
# Simple Trader 1-7 followed on 2026-12-31 (replaced by specs 168-175 above); their books stay on disk, unread.
RETIRED: Dict[int, 'Spec'] = {n: SPECS.pop(n) for n in [n for n, sp in SPECS.items() if not sp.portfolio]}
HULL_TABS, TST_TABS, SAI_TABS = [], [], []

# ── One broker set per /algo tab (2026-12-08) ────────────────────────────────────────────────────────────────────────
# The user: "Keep single active and lot flag for the Algo group … Add broker also its common for the group". Every
# strategy left on /algo belongs to one tab (SETS), and that tab has ONE pair of broker flags, read by the thread
# (Profile.bpfx → st_bb_rsi_algo.accounts), the order dispatcher (api._STBB_FLAGS) and strategy_brokers:
#     BROKER_<i>_<KEY>_ACTIVE=true   BROKER_<i>_<KEY>_LOTS=<lots>      KEY = SIMPLE | AR1 | BS1 | HR1
# The per-strategy BROKER_<i>_ST<n>_* flags are not read any more.
SETS = dict(PORTFOLIOS)


def set_of(spec) -> str:
    """The /algo tab (broker set) a spec trades under: its portfolio, else 'simple'."""
    return getattr(spec, 'portfolio', '') or 'simple'


def broker_key(spec) -> str:
    """The env-flag key of a spec's broker set: BROKER_<i>_<key>_ACTIVE / _LOTS."""
    return set_of(spec).upper()


def pf_serial(n: int) -> int:
    """The number spec `n` carries on its portfolio tab (1 … the set's size)."""
    return [m for m, _k, _p in PF_TABS[SPECS[n].portfolio]].index(n) + 1


def ar1_serial(n: int) -> int:
    """The number the 🏆 All-round #1 tab and the alerts show for spec `n`."""
    return [m for m, _k, _p in AR1_TABS].index(n) + 1


def tick_up(v: float) -> float:
    """Quantman's stop prices sit on the 0.05 tick, rounded UP (cpr_option_service._premium_stop)."""
    return math.ceil(round(v / 0.05, 6)) * 0.05


def stop_level(entry: float, peak: float, sl_pct: float, tsl_x: float, tsl_y: float) -> Dict[str, Any]:
    """The premium stop for a leg bought at `entry` whose premium has peaked at `peak`:
    `sl_pct` % under the entry and, for every `tsl_x` % the premium has risen from entry, `tsl_y`
    % of entry higher — the backtest's rule (``cpr_option_service._premium_stop``)."""
    base = tick_up(entry * (1.0 - sl_pct / 100.0))
    stop = base
    if tsl_x > 0 and tsl_y > 0 and entry > 0:
        steps = int(((peak / entry - 1.0) * 100.0) // tsl_x)
        if steps > 0:
            stop = max(stop, tick_up(base + steps * tsl_y / 100.0 * entry))
    return {'stop': round(stop, 2), 'kind': 'Trailing SL' if stop > base else 'Stop Loss', 'base': round(base, 2)}


def engine_kwargs(spec: Spec, s: Dict[str, Any]) -> Dict[str, Any]:
    kw = {k: s.get(k, v) for k, v in spec.params.items()}
    kw.update(spec.fixed)
    kw.update(entry_start=s.get('entry_start', spec.entry_start),
              entry_end=s.get('entry_end', spec.fixed.get('entry_end', '15:14')),       # a row's own window (ALL Indicators)
              exit_cutoff=s.get('exit_cutoff', spec.fixed.get('exit_cutoff', '15:14')), max_trades_per_day=int(s.get('max_trades', spec.max_trades)),
              direction=spec.side)
    return kw


class _Read:
    """What the last closed candle says, whichever engine family produced it."""

    def __init__(self, spec: Spec, bars: pd.DataFrame, s: Dict[str, Any]):
        eng = spec.cls(bars, **engine_kwargs(spec, s))
        sg = eng.signals()
        self.engine, self.sg, self.spec = eng, sg, spec
        i = len(eng.df) - 1
        self.i = i
        if spec.kind == 'ema':
            idx = eng.df.index
            self.ts = idx[i].strftime('%Y-%m-%d %H:%M:%S')
            self.tmin = int(idx[i].hour * 60 + idx[i].minute)
            self.close = float(sg['c'][i])
            self.rsi = float(sg['rsi'][i])
            self.side = int(sg['signal'][i])
            self.entry_start, self.entry_end = eng.entry_start, eng.entry_end
            self.exit_cutoff, self.max_trades = eng.exit_cutoff, eng.max_trades_per_day
        else:
            b = eng._base()
            self.ts = str(b['ts'][i])
            self.tmin = int(b['tmin'][i])
            self.close = float(b['c'][i])
            self.low, self.high = float(b['l'][i]), float(b['h'][i])
            self.rsi = float(sg['rsi'][i])
            self.side = int(sg['signal'][i])
            self.entry_start, self.entry_end = eng.entry_start, eng.entry_end
            self.exit_cutoff, self.max_trades = eng.exit_cutoff, eng.max_trades_per_day

    def exit_reason(self, long: bool) -> Optional[str]:
        """The reason this candle's close ends an open trade of that side, else None."""
        if self.spec.kind == 'ema':
            e = self.engine
            if (self.rsi < 100.0 - e.rsi_exit) if long else (self.rsi > e.rsi_exit):
                return 'RSI Exit'
            return None
        if int(self.sg['st_dir'][self.i]) == (-1 if long else 1):
            return 'SuperTrend Down' if long else 'SuperTrend Up'
        return None

    def signal_info(self, long: bool) -> Dict[str, Any]:
        i, sg = self.i, self.sg
        if self.spec.kind == 'ema':
            return {'rsi': _r(self.rsi, 1), 'close': _r(self.close), 'supertrend': _r(sg['st_line'][i]),
                    'bb_band': _r((sg['bb_up'] if long else sg['bb_lo'])[i]),
                    'pivot': 'R1' if long else 'S1', 'pivot_level': _r(sg['cpr']['r1' if long else 's1'][i]),
                    'cci': _r(sg['cci'][i], 1), 'wr': _r(sg['wr'][i], 1), 'ema': _r(sg['ema'][i])}
        lv = sg['lv']
        out = {'rsi': _r(self.rsi, 1), 'close': _r(self.close), 'supertrend': _r(sg['st_line'][i]),
               'bb_band': _r((lv['bb_up'] if long else lv['bb_lo'])[i]),
               'pivot': 'R1' if long else 'S1', 'pivot_level': _r((lv['r1'] if long else lv['s1'])[i])}
        if 'cci' in sg:
            out['cci'] = _r(sg['cci'][i], 1)
        if 'cpr_width' in sg:
            out['cpr_width'] = _r(sg['cpr_width'][i], 3)
        return out


_reads: Dict[Any, _Read] = {}
_reads_lock = threading.Lock()


def _read(spec: Spec, bars: pd.DataFrame, s: Dict[str, Any]) -> _Read:
    """Simple Trader's eight sit on four tabs (2027-01-01) and a reading is ~40 ms: the copies that see the very same
    candles under the same numbers take one reading. Keyed on the candles themselves, so it can never answer for others."""
    if spec.group != 'stf':
        return _Read(spec, bars, s)
    key = (spec.cls, repr(sorted(engine_kwargs(spec, s).items())), bars.index.values.tobytes(), tuple(bars.columns),
           hashlib.blake2b(bars.to_numpy(dtype=float).tobytes()).digest())
    with _reads_lock:                                    # a second thread waits for the first one's reading
        rd = _reads.get(key)
        if rd is None:
            while len(_reads) >= 32:
                _reads.pop(next(iter(_reads)))
            rd = _reads[key] = _Read(spec, bars, s)
        return rd


def on_bar(day: Dict[str, Any], bars: pd.DataFrame, s: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Read the LAST candle of `bars` (every candle in it is closed). `s['spec']` is the
    strategy number. Returns events: {'event': 'entry'|'exit', 'trade': t, ...}. Mutates `day`."""
    if bars is None or bars.empty:
        return []
    spec = SPECS[int(s['spec'])]
    if spec.kind == 'tb':
        return tb.on_bar(day, bars, dict(spec.fixed, **s), spec.bar)
    if spec.kind == 'hs':
        return hsl.on_bar(day, bars, dict(spec.fixed, **s), spec.bar)
    if spec.kind == 'tst':
        return tsl.on_bar(day, bars, dict(spec.fixed, **s), spec.bar)
    rd = _read(spec, bars, s)
    if rd.ts[:10] != day['date'] or rd.ts == day.get('last_bar'):
        return []
    day['last_bar'] = rd.ts
    bar_end = rd.tmin + spec.bar
    events: List[Dict[str, Any]] = []

    touch = touch_stop(spec)
    open_t = next((t for t in day['trades'] if t['status'] == 'open'), None)
    if open_t is not None:
        # Only candles from the entry candle on can end the trade, as the backtest only looks from
        # the bar it filled on.
        if rd.tmin >= open_t['entry_bar_start']:
            long = open_t['type'] == 'Long'
            line = open_t.get('stop_line')
            if touch and line and rd.tmin >= open_t['entry_bar_start'] + spec.bar \
                    and ((rd.low <= line) if long else (rd.high >= line)):
                # the touch stop a poll / minute read missed: this candle traded through the previous candle's
                # line, as the backtest's `k_touch` (which wins over a flip on the same candle)
                open_t['stop_min'] = rd.tmin
                events.append({'event': 'exit', 'trade': open_t, 'reason': 'SuperTrend stop',
                               'bar': rd.ts, 'index_close': float(line)})
                return events
            reason = rd.exit_reason(long)
            if reason:
                events.append({'event': 'exit', 'trade': open_t, 'reason': reason,
                               'bar': rd.ts, 'index_close': rd.close})
            elif touch:
                # the line the NEXT candle is stopped on: this candle's, while it is on the trade's side
                st_dir, st_line = int(rd.sg['st_dir'][rd.i]), rd.sg['st_line'][rd.i]
                ok = st_dir == (1 if long else -1) and np.isfinite(st_line)
                open_t['stop_line'] = round(float(st_line), 2) if ok else None
        return events

    if spec.fixed.get('stop_after_win') and any(won(t) for t in day['trades']):
        return events                       # done for the day, as price_with_reentries ends it
    entered = len(day['trades'])
    if touch and day['trades']:
        # after a touch stop the backtest takes the next signal from the candle AFTER the one that traded through the line
        last = day['trades'][-1]
        if last.get('result') == 'SuperTrend stop' and last.get('exit_time'):
            hh, mm = (int(x) for x in str(last['exit_time'])[:5].split(':'))
            # a stop found in a closed minute or candle is sold just after it, in the NEXT candle: the minute it happened in counts
            em = last['stop_min'] if last.get('stop_min') is not None else hh * 60 + mm
            if rd.tmin <= 555 + ((em - 555) // spec.bar) * spec.bar:
                return events
    if (rd.side and entered < rd.max_trades
            and rd.entry_start <= rd.tmin < rd.entry_end and bar_end < rd.exit_cutoff):
        long = rd.side == 1
        t = {'n': entered + 1, 'type': 'Long' if long else 'Short', 'status': 'open',
             'signal_bar': rd.ts, 'entry_bar_start': bar_end, 'signal': rd.signal_info(long)}
        day['trades'].append(t)
        events.append({'event': 'entry', 'trade': t, 'bar': rd.ts})
    return events


def won(t: Dict[str, Any]) -> bool:
    """Did this finished trade make option points (before brokerage)? Read off the bought legs: two accounts, their sum."""
    if t.get('status') != 'closed':
        return False
    got = [(float(l['exit']) - float(l['entry'])) * float(l.get('qty') or l.get('lots') or 1) for l in (t.get('legs') or {}).values()
           if l.get('entry') is not None and l.get('exit') is not None and (l.get('qty') or not l.get('entry_record'))]
    return sum(got) > 0


def touch_stop(spec: Spec) -> bool:
    """A candle-signal row ('st' kind) whose SuperTrend exit is the touch, not the close (ALL Indicators' stop_mode)."""
    return spec.kind == 'st' and spec.fixed.get('stop_mode') == 'touch'


__all__ = ['SPECS', 'RETIRED', 'SETS', 'set_of', 'broker_key', 'Spec', 'MINE_TABS', 'MINE_SYMBOLS', 'mine_serial', 'HULL_TABS', 'TST_TABS', 'SAI_TABS', 'PORTFOLIOS', 'AR1_TABS', 'ar1_serial', 'BS1_TABS', 'PF_TABS', 'pf_serial', 'family', 'new_day', 'on_bar', 'time_exits', 'option_type', 'stop_level', 'tick_up',
           'engine_kwargs', 'brokerage_for', 'touch_stop', 'won', 'MAX_OPEN', 'SIMPLE_TABS', 'STF_WARMUP_DAYS']
