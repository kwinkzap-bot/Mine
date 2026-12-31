"""
Simple Trader in the ⛏️ Mine group: every option of Simple Trader 1-7 in one rule.

It is ALL Indicators (`st_all_indicators_engine`: ST, RSI band, BB, %R, CCI, EMA, R1, narrow CPR, each
with its own switch) plus what the seven runs have and that one does not:

  * `direction`      long (CE) | short (PE) | both. A short is the exact mirror: RSI under 100 - level and
                     over 100 - cap, %R under -100 - level, CCI under -level, close under the EMA, the lower
                     band, S1 and SuperTrend. The CPR width is asked the same way for both.
  * `exit_on`        st = a close beyond SuperTrend (1, 3-7) | rsi = RSI back through `rsi_exit` (2; a CE
                     leaves under it, a PE over 100 - it) | both = whichever comes first
  * `pivots`         traditional | demark (6). "CPR not wide" of strategy 6 is the same test as "narrow"
                     (width under a line), so its 0.35 goes in `cpr_narrow`.
  * `avg5`           off | pe | both: take a PE only while the candle closes under NIFTY's average close of the 5
                     sessions before today (both: and a CE only over it). Not one of the seven's (2026-12-31).
  * `min_ema_atr`    skip a signal closing nearer than this many ATR(14) to the 20-candle EMA, on the trade's side
                     (0 = off); `max_prev_range`: no trade on the day after one whose range was over this many
                     times the average of the last 10 sessions (0 = off); `stop_after_win`: no more trades that
                     day once one has made money. Not the seven's either (2026-12-31).
  * `htf`, `require_green`, `bb_offset`   strategy 1's (the base engine already reads them)

A separate class, so that the engine the live algos build (StAllIndicatorsEngine) is not touched. With
nothing of the above set it trades exactly as ALL Indicators does (tests/test_simple_trader_full.py).
"""
from __future__ import annotations

import bisect
from typing import Any, Dict

import numpy as np
import pandas as pd

from trading_app.Backtest.st_all_indicators_engine import StAllIndicatorsEngine
from trading_app.Backtest.st_bb_rsi_engine import StBbRsiEngine
from trading_app.Backtest.st_ema_rsi_cci_engine import cci, ema
from trading_app.Backtest.st_rsi_cpr_bb_sx_engine import StRsiCprBbSxEngine

EXITS = ('st', 'rsi', 'both')
PIVOTS = ('traditional', 'demark')
AVG5 = ('off', 'pe', 'both')


def _first_at_or_after(mask: np.ndarray) -> np.ndarray:
    """Per bar, the first bar at/after it where `mask` holds (len = none)."""
    n = len(mask)
    return np.minimum.accumulate(np.where(mask, np.arange(n, dtype=np.int64), n)[::-1])[::-1]


class SimpleTraderFullEngine(StAllIndicatorsEngine):
    def __init__(self, df, direction: str = 'long', exit_on: str = 'st', rsi_exit: float = 55.0,
                 pivots: str = 'traditional', avg5: str = 'off', min_ema_atr: float = 0.0,
                 max_prev_range: float = 0.0, stop_after_win: bool = False, on_option: bool = True, **kw):
        self.exit_on = exit_on if exit_on in EXITS else 'st'
        self.rsi_exit = float(rsi_exit)
        self.pivots = pivots if pivots in PIVOTS else 'traditional'
        self.avg5 = avg5 if avg5 in AVG5 else 'off'
        self.min_ema_atr, self.max_prev_range = max(0.0, float(min_ema_atr)), max(0.0, float(max_prev_range))
        # On options the winner is known only once priced: `price_with_reentries` ends the day. On the index, `simulate`.
        self.stop_after_win, self.on_option = bool(stop_after_win), bool(on_option)
        super().__init__(df, **kw)
        self.direction = direction if direction in ('long', 'short', 'both') else 'long'

    # Always the mirror of `rsi_level`: Find Best Params sets the level on a built engine.
    rsi_lower = property(lambda self: 100.0 - self.rsi_level, lambda self, v: None)

    def _base(self) -> Dict[str, Any]:
        return StRsiCprBbSxEngine._base(self) if self.pivots == 'demark' else super()._base()

    def _avg5_line(self) -> np.ndarray:
        """Per bar, the average of the last closes of the 5 sessions before its own (NaN = not known)."""
        if 'avg5' not in self._ind_cache:
            b = self._base()
            day = pd.Series([str(t)[:10] for t in b['ts']])
            line = pd.Series(b['c']).groupby(day).last().rolling(5).mean().shift(1)
            self._ind_cache['avg5'] = day.map(line).to_numpy(dtype=float)
        return self._ind_cache['avg5']

    def _from_ema(self) -> np.ndarray:
        """Per bar, how far the close is over the 20-candle EMA, in ATR(14)."""
        if 'from_ema' not in self._ind_cache:
            b = self._base()
            h, l, c = (np.asarray(b[k], dtype=float) for k in ('h', 'l', 'c'))
            prev = np.r_[c[:1], c[:-1]]
            tr = np.maximum(h - l, np.maximum(np.abs(h - prev), np.abs(l - prev)))
            atr = pd.Series(tr).ewm(alpha=1 / 14, adjust=False).mean().to_numpy()
            self._ind_cache['from_ema'] = (c - ema(c, 20)) / np.maximum(atr, 1e-9)
        return self._ind_cache['from_ema']

    def _prev_range(self) -> np.ndarray:
        """Per bar, yesterday's high - low over the average of the 10 sessions ending yesterday (NaN = not known)."""
        if 'prev_range' not in self._ind_cache:
            b = self._base()
            day = pd.Series([str(t)[:10] for t in b['ts']])
            r = pd.Series(b['h']).groupby(day).max() - pd.Series(b['l']).groupby(day).min()
            self._ind_cache['prev_range'] = day.map((r / r.rolling(10).mean()).shift(1)).to_numpy(dtype=float)
        return self._ind_cache['prev_range']

    def simulate(self, **over):
        trades = super().simulate(**over)
        if not self.stop_after_win or self.on_option:
            return trades
        out, won = [], None
        for t in trades:
            if t['entry_time'][:10] != won:
                out.append(t)
                won = t['entry_time'][:10] if t['pnl'] > 0 else won
        return out

    def signals(self, **over) -> Dict[str, Any]:
        sg = StBbRsiEngine.signals(self, **over)            # both sides, mirrored; the parents keep the long one only
        b = self._base()
        k_cci, k_ema = ('cci', self.cci_period), ('ema', self.ema_period)
        if k_cci not in self._ind_cache:
            self._ind_cache[k_cci] = cci(b['h'], b['l'], b['c'], self.cci_period)
        if k_ema not in self._ind_cache:
            self._ind_cache[k_ema] = ema(b['c'], self.ema_period)
        cci_v, ema_v, c = self._ind_cache[k_cci], self._ind_cache[k_ema], b['c']
        cap = self.rsi_cap if self.use_rsi and self.rsi_cap < 100 else np.inf
        with np.errstate(invalid='ignore'):
            up, dn = sg['rsi'] < cap, sg['rsi'] > 100.0 - cap
            if self.use_cpr_narrow:
                tight = b['cpr_width'] < self.cpr_narrow
                up, dn = up & tight, dn & tight
            if self.use_cci:
                up, dn = up & (cci_v > self.cci_level), dn & (cci_v < -self.cci_level)
            if self.use_ema:
                up, dn = up & (c > ema_v), dn & (c < ema_v)
            if self.avg5 != 'off':
                line = self._avg5_line()
                dn = dn & (c < line)
                if self.avg5 == 'both':
                    up = up & (c > line)
            if self.min_ema_atr:
                far = self._from_ema()
                up, dn = up & (far > self.min_ema_atr), dn & (far < -self.min_ema_atr)
            if self.max_prev_range:
                calm = ~(self._prev_range() > self.max_prev_range)          # not known = trades
                up, dn = up & calm, dn & calm
        sg['signal'] = np.where((sg['signal'] == 1) & up, 1, np.where((sg['signal'] == -1) & dn, -1, 0))
        sg['cci'], sg['ema'] = cci_v, ema_v
        return sg

    # ── The RSI exit ──────────────────────────────────────────────────────────
    # The base `_day` looks each exit up in two tables: the first bar whose close ends the trade
    # (`_exit_tables`, sold at the next open) and the first that trades through the line (`_touch_tables`).

    def _exit_tables(self, st_dir, cutoff):
        flips, cuts = super()._exit_tables(st_dir, cutoff)
        if self.exit_on == 'st':
            return flips, cuts
        key = (self.rsi_period, self.rsi_exit)
        hit = self._exit_cache.get('rsi_exit')
        if hit is None or hit[0] != key:
            r = self._ind('rsi', self.rsi_period)
            with np.errstate(invalid='ignore'):             # -1 ends a long, 1 a short, as a SuperTrend flip
                hit = (key, {-1: _first_at_or_after(r < self.rsi_exit),
                             1: _first_at_or_after(r > 100.0 - self.rsi_exit)})
            self._exit_cache['rsi_exit'] = hit
        if self._st_exit():
            return {side: np.minimum(flips[side], hit[1][side]) for side in (-1, 1)}, cuts
        return hit[1], cuts

    def _touch_tables(self, st_dir, st_line):
        if self._st_exit():
            return super()._touch_tables(st_dir, st_line)
        none = np.full(len(st_dir), len(st_dir), dtype=np.int64)
        return {1: none, -1: none}

    def _st_exit(self) -> bool:
        return self.use_st and self.exit_on != 'rsi'

    def _day(self, a, b, idxs, o, c, signal, st_dir, st_line, rsi_v, lv, tmin, ts, P):
        if self.exit_on == 'st':
            return super()._day(a, b, idxs, o, c, signal, st_dir, st_line, rsi_v, lv, tmin, ts, P)
        # `use_st` is what makes the base look its exits up; the entry gates have been read by now.
        out = super()._day(a, b, idxs, o, c, signal, st_dir, st_line, rsi_v, lv, tmin, ts, dict(P, use_st=True))
        for t in out:
            if t['exit_reason'] in ('SuperTrend Down', 'SuperTrend Up'):
                k = bisect.bisect_left(ts, t['exit_time']) - 1         # the close that ended it
                flipped = st_dir[k] == (-1 if t['type'] == 'Long' else 1)
                if not (self._st_exit() and flipped):
                    t['exit_reason'] = 'RSI Exit'
        return out
