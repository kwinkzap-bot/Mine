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
    _kept = None                        # (settings, signals)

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
        """Kept until a setting changes: `trade_after` asks for them again after every trade the option's stop ended."""
        if over:
            return self._signals(**over)
        key = tuple((k, v) for k, v in vars(self).items() if isinstance(v, (int, float, str, bool)))
        if self._kept is None or self._kept[0] != key:
            self._kept = (key, self._signals())
        return self._kept[1]

    def trade_after(self, day: str, after_ts: str, taken: int):
        """The parents' own, looking at that day's candles only: they go through the whole history on every call, and a
        Find Best Params asks tens of thousands of times."""
        if taken >= self.max_trades_per_day:
            return None
        P, b, sg = self._params({}), self._base(), self.signals()
        ts = b['ts']
        if 'windowed' not in sg:            # kept with the signals: the window is one of the settings they are kept under
            sg['windowed'] = sg['signal'] * ((b['tmin'] >= P['entry_start']) & (b['tmin'] < P['entry_end']))
        if 'day_at' not in self._ind_cache:
            self._ind_cache['day_at'] = {ts[a][:10]: d for d, a in enumerate(b['starts'])}
        d = self._ind_cache['day_at'].get(day)
        if d is None:
            return None
        a, end, signal = int(b['starts'][d]), int(b['ends'][d]), sg['windowed']
        idxs = [i for i in (a + np.flatnonzero(signal[a:end])).tolist() if ts[i + 1] > after_ts]
        out = self._day(a, end, idxs, b['o'], b['c'], signal, sg['st_dir'], sg['st_line'], sg['rsi'], sg['lv'], b['tmin'], ts,
                        dict(P, max_trades_per_day=1))
        return out[0] if out else None

    def _mask(self, name: str, *key) -> tuple:
        """(per bar: this gate lets a long through, a short through), kept: a sweep asks the same few hundred comparisons
        tens of thousands of times. `key` = every number the gate reads."""
        k = ('mask', name) + key
        hit = self._ind_cache.get(k)
        if hit is None:
            b = self._base()
            o, c, x = b['o'], b['c'], key[-1] if key else None
            with np.errstate(invalid='ignore'):
                if name == 'rsi':
                    v = self._ind('rsi', key[0])
                    hit = v > x[0], v < x[1]
                elif name == 'rsi_cap':
                    v = self._ind('rsi', key[0])
                    hit = v < x, v > 100.0 - x
                elif name == 'bb':
                    up, lo = self._ind('bb', *key)
                    hit = c > up, c < lo
                elif name == 'st':
                    line, way = self._ind('st', *key)
                    hit = (way == 1) & np.isfinite(line), (way == -1) & np.isfinite(line)
                elif name == 'pivot':
                    hit = c > b['r1'], c < b['s1']
                elif name == 'wr':
                    v = self._ind('wr', key[0])
                    hit = v > x, v < -100.0 - x
                elif name == 'htf':
                    v = self._ind('htf', *key)
                    hit = v == 1, v == -1
                elif name == 'green':
                    hit = c > o, c < o
                elif name == 'cpr':
                    hit = (b['cpr_width'] < x,) * 2
                elif name == 'cci':
                    v = self._cci_line()
                    hit = v > x, v < -x
                elif name == 'ema':
                    v = self._ema_line()
                    hit = c > v, c < v
                elif name == 'avg5':
                    v = self._avg5_line()
                    hit = c > v, c < v
                elif name == 'far':
                    v = self._from_ema()
                    hit = v > x, v < -x
                elif name == 'calm':
                    hit = (~(self._prev_range() > x),) * 2              # not known = trades
            self._ind_cache[k] = hit
        return hit

    def _cci_line(self) -> np.ndarray:
        k, b = ('cci', self.cci_period), self._base()
        if k not in self._ind_cache:
            self._ind_cache[k] = cci(b['h'], b['l'], b['c'], self.cci_period)
        return self._ind_cache[k]

    def _ema_line(self) -> np.ndarray:
        k = ('ema', self.ema_period)
        if k not in self._ind_cache:
            self._ind_cache[k] = ema(self._base()['c'], self.ema_period)
        return self._ind_cache[k]

    def _signals(self, **over) -> Dict[str, Any]:
        """StBbRsiEngine.signals on both sides, mirrored, with ALL Indicators' gates and this engine's: the same rule, every
        gate read off `_mask` (tests/test_simple_trader_full.py holds it equal to the parents' own)."""
        P, b = self._params(over), self._base()
        gates = [self._mask(*g) for on, g in (
            (P['use_rsi'], ('rsi', P['rsi_period'], (P['rsi_level'], P['rsi_lower']))),
            (P['use_bb'], ('bb', P['bb_period'], P['bb_mult'], P['bb_offset'])),
            (P['use_st'], ('st', P['st_period'], P['st_mult'])),
            (P['use_pivot'], ('pivot',)),
            (P['use_wr'], ('wr', P['wr_period'], P['wr_level'])),
            (P['htf'] != 'off', ('htf', P['htf'], P['st_period'], P['st_mult'])),
            (P['require_green'], ('green',))) if on]
        n = len(b['c'])
        if not gates:                       # nothing left to decide a side
            up, dn = np.zeros(n, dtype=bool), np.zeros(n, dtype=bool)
        else:
            gates += [self._mask(*g) for on, g in (
                (self.use_rsi and self.rsi_cap < 100, ('rsi_cap', self.rsi_period, self.rsi_cap)),
                (self.use_cpr_narrow, ('cpr', self.cpr_narrow)),
                (self.use_cci, ('cci', self.cci_period, self.cci_level)),
                (self.use_ema, ('ema', self.ema_period)),
                (bool(self.min_ema_atr), ('far', self.min_ema_atr)),
                (bool(self.max_prev_range), ('calm', self.max_prev_range))) if on]
            up, dn = gates[0][0].copy(), gates[0][1].copy()
            for u, d in gates[1:]:
                up &= u
                dn &= d
            if self.avg5 != 'off':
                over5, under5 = self._mask('avg5')
                dn &= under5
                if self.avg5 == 'both':
                    up &= over5
        if P['direction'] == 'long':
            dn[:] = False
        elif P['direction'] == 'short':
            up[:] = False
        bb_up, bb_lo = self._ind('bb', P['bb_period'], P['bb_mult'], P['bb_offset'])
        st_line, st_dir = self._ind('st', P['st_period'], P['st_mult'])
        return {'signal': np.where(up, 1, np.where(dn, -1, 0)), 'rsi': self._ind('rsi', P['rsi_period']),
                'st_line': st_line, 'st_dir': st_dir, 'lv': {'bb_up': bb_up, 'bb_lo': bb_lo, 'r1': b['r1'], 's1': b['s1']},
                'cci': self._cci_line(), 'ema': self._ema_line()}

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
