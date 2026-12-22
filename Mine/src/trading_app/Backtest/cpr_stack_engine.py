"""🧱 CPR Stack Reversal — three CPRs touching, today's narrow, a reversal off it (2026-12-14).

The user's rule: "three CPR touch each other / very near → good for reversal. Timeframe 5 min and
1 hour. Last 2 CPR any, current CPR narrow. Check box: exclude if more than 3 touch (adjustment).
SL SuperTrend."

What is read here (the ask left these open — each is a box on the page):

* **CPR** of a period from the one before: P = (H + L + C) / 3, BC = (H + L) / 2, TC = 2P − BC, the zone
  = [min(BC, TC), max(BC, TC)], width % = |TC − BC| / P × 100. The timeframe picks the period (`CPR_BY_TF`,
  the user's rule): 5-minute candles read the DAILY CPRs, 1-hour candles the WEEKLY ones (this week's, last
  week's, the week before's).
* **Three touching**: today's CPR and yesterday's, and yesterday's and the day before's, overlap or sit
  within `near_pct` (0.1 %) of the price of each other (the gap between the two zones).
* **Narrow**: today's width < `narrow_pct` (0.15 % — the user asked for a little narrower than the 0.2 % the other CPR backtests use).
  The two earlier CPRs may be any width.
* **Exclude more than 3** (`exclude_more`, default on): the CPR before those three ALSO touching the
  third (4+ in a row — a long adjustment) skips the day.
* **Entry = breakout (default since 2026-12-14, the user's ADANIENT 1-hour chart of Oct 2020)**: on a day the stack
  qualifies, a candle CLOSING above both R1 (2P − prev low) and the previous period's high → BUY; below both S1
  (2P − prev high) and the previous low → SELL; the candle before closed on the near side. The period is the
  CPR's: 5 min = the previous DAY's high / low and the daily R1 / S1, 1 hour = the previous WEEK's and the weekly
  R1 / S1. `entry_rule='reversal'` keeps the first rule:
* **Reversal**: a candle that comes from above the CPR (the candle before closed above TC, or it opened
  above on the first candle of the day), trades into the zone (low ≤ top + `tol_pct`) and CLOSES back
  above it → BUY; the mirror from below → SELL. `st_agree` (default on): a BUY only while the candle
  closes above the SuperTrend line (a SELL below), so the stop is not already crossed at entry.
* **Entry** at that candle's close; **stop** = a later candle closing beyond SuperTrend(`st_period`,
  `st_mult`) on the same candles; optional target `rr` × (entry − the line at entry), touched on the
  1-minute bars; square-off `square_off` (15:15). One trade at a time, `max_trades` a day, signals
  whose candle closes `entry_start` … `entry_end`.
* **1 hour / weekly CPR is positional** (`positional`, set by `tf_rule`): no square-off — held across sessions
  until a 1-hour candle closes beyond SuperTrend (or the target); one trade at a time across days; a trade
  still held when the data ends is 'Still Open' at the last close.

Pure: candles in, trades out (index points). The route prices them on the option.
"""
from __future__ import annotations

import itertools
from typing import Any, Callable, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from trading_app.Backtest.st_bb_rsi_engine import supertrend

INTERVALS = {'5minute': 5, '60minute': 60}
# The CPR each timeframe reads (the user, 2026-12-14): 5-minute candles → the DAILY CPRs, 1-hour → the WEEKLY CPRs.
CPR_BY_TF = {'5minute': 'day', '60minute': 'week'}
# …and 1 hour / weekly is a POSITIONAL trade (the user, same day): held across sessions until the SuperTrend stop (or the
# target), no square-off; the route books it on an option held and rolled across expiries (attach_positional_legs).
POSITIONAL_TF = {'60minute'}
# A positional trade buys an expiry at least this many sessions after the entry (a week): with 1, NIFTY 2026-02-23 10:15 bought
# the 24 Feb weekly the day before it expired and the premium went 259.55 → 13.25 overnight.
POSITIONAL_MIN_SESSIONS = 5


def tf_rule(timeframe: str) -> Dict[str, Any]:
    """What the timeframe fixes: the CPR period and whether the trade is held overnight."""
    return {'cpr_period': CPR_BY_TF[timeframe], 'positional': timeframe in POSITIONAL_TF}
DEFAULTS: Dict[str, Any] = {
    'cpr_period': 'day', 'near_pct': 0.1, 'narrow_pct': 0.15, 'exclude_more': True,
    'tol_pct': 0.02, 'direction': 'both', 'st_agree': True,
    'st_period': 10, 'st_mult': 3.0, 'rr': 0.0,
    'entry_start': '09:20', 'entry_end': '14:30', 'square_off': '15:15', 'max_trades': 1,
    'positional': False, 'entry_rule': 'break',
}

# ⚡ Find Best Params: every combination of these (the timeframe too, 5 min and 1 hour); the page's CPR period,
# entry window and square-off are the rule. Ranked on Score = (net ₹ ÷ max DD ₹) × (win % ÷ 50) on the option.
SWEEP_GRID: Dict[str, Tuple] = {
    # 0.35 / 0.5 and narrow 0.5: WEEKLY CPRs (1 hour) sit further apart and are wider — ADANIENT's Oct 2020 breakout
    # (the user's chart) stacked at 0.31 % apart, 0.48 % wide
    'near_pct': (0.05, 0.1, 0.15, 0.25, 0.35, 0.5),
    'narrow_pct': (0.1, 0.15, 0.2, 0.3, 0.5),
    'exclude_more': (True, False),
    'tol_pct': (0.0, 0.02, 0.05),
    'direction': ('both', 'buy', 'sell'),
    'st_agree': (True, False),
    'st': ((10, 3.0), (10, 2.0), (7, 3.0)),
    'rr': (0.0, 1.5, 2.0, 3.0),
    'max_trades': (1, 2),
}
SWEEP_TIMEFRAMES = ('5minute', '60minute')
MIN_TRADES = 8
# WEEKLY CPRs (1 hour) are 5-10× wider and further apart than daily ones: at the daily steps the stack held on 1 of 363
# ADANIENSOL weeks (2020-26) and no setting reached 8 trades. These steps give ~10-40 trades in 7 years
# (NIFTY 0.5 / 1.0: 31, RELIANCE 19, SBIN 16, ADANIENSOL 10), and a weekly row needs only MIN_TRADES_BY_TF trades.
SWEEP_GRID_BY_TF: Dict[str, Dict[str, Tuple]] = {
    '60minute': {'near_pct': (0.25, 0.5, 0.75, 1.0, 1.5), 'narrow_pct': (0.5, 0.75, 1.0, 1.5, 2.0)},
}
MIN_TRADES_BY_TF = {'5minute': MIN_TRADES, '60minute': 4}
# The page's Very near / Narrow below when the timeframe is picked (the engine's own DEFAULTS are the daily ones).
TF_PAGE_DEFAULTS = {'5minute': {'near_pct': 0.1, 'narrow_pct': 0.15}, '60minute': {'near_pct': 0.5, 'narrow_pct': 1.0}}


def cpr_of(h: float, l: float, c: float) -> Dict[str, float]:
    p = (h + l + c) / 3.0
    bc = (h + l) / 2.0
    tc = 2.0 * p - bc
    return {'pivot': p, 'bc': bc, 'tc': tc, 'top': max(bc, tc), 'bot': min(bc, tc),
            'width_pct': abs(tc - bc) / p * 100.0 if p else 0.0,
            # classic floor pivots, and the high / low of the period the CPR is built from (the previous day / week)
            'r1': 2.0 * p - l, 's1': 2.0 * p - h, 'ph': h, 'pl': l}


def gap_pct(a: Dict[str, float], b: Dict[str, float]) -> float:
    """How far apart two CPR zones are, % of price; ≤ 0 = they overlap."""
    gap = max(a['bot'], b['bot']) - min(a['top'], b['top'])
    return gap / a['pivot'] * 100.0


def touching(a: Dict[str, float], b: Dict[str, float], near_pct: float) -> bool:
    return gap_pct(a, b) <= near_pct + 1e-12


def period_key(ts: pd.Timestamp, cpr_period: str) -> str:
    if cpr_period == 'week':
        iso = ts.isocalendar()
        return f'{iso[0]}-W{iso[1]:02d}'
    return ts.strftime('%Y-%m-%d')


def period_cprs(minutes: pd.DataFrame, cpr_period: str = 'day') -> Dict[str, Dict[str, Any]]:
    """{period key: {'cpr': CPR built from the period before, 'prev': [the 3 earlier CPRs, newest first]}}
    from the session's 1-minute bars (09:15-15:29)."""
    m = minutes
    hm = m.index.hour * 60 + m.index.minute
    m = m[(hm >= 9 * 60 + 15) & (hm <= 15 * 60 + 29)]
    # Named once per session, not once per minute (380k strftime calls in a four-year run).
    codes, sess = pd.factorize(m.index.normalize())
    keys = np.array([period_key(ts, cpr_period) for ts in sess], dtype=object)[codes]
    g = m.groupby(keys, sort=True).agg(high=('high', 'max'), low=('low', 'min'), close=('close', 'last'))
    order = list(g.index)
    cprs: List[Optional[Dict[str, float]]] = [None]
    for k in range(1, len(order)):
        r = g.iloc[k - 1]
        cprs.append(cpr_of(float(r['high']), float(r['low']), float(r['close'])))
    out: Dict[str, Dict[str, Any]] = {}
    for k, key in enumerate(order):
        prev = [cprs[j] for j in range(k - 1, max(-1, k - 4), -1)]
        out[key] = {'cpr': cprs[k], 'prev': prev}
    return out


def qualify(entry: Optional[Dict[str, Any]], near_pct: float, narrow_pct: float, exclude_more: bool) -> Optional[str]:
    """None when the period's CPR stack qualifies, else why not."""
    if not entry:
        return 'no history'
    c, prev = entry['cpr'], entry['prev']
    if c is None or len(prev) < 2 or prev[0] is None or prev[1] is None:
        return 'no history'
    if c['width_pct'] >= narrow_pct:
        return 'not narrow'
    if not (touching(c, prev[0], near_pct) and touching(prev[0], prev[1], near_pct)):
        return 'not touching'
    if exclude_more and len(prev) > 2 and prev[2] is not None and touching(prev[1], prev[2], near_pct):
        return 'more than 3'
    return None


def session_only(bars: pd.DataFrame, minutes: pd.DataFrame, bar_minutes: int, close: int = 15 * 60 + 30
                 ) -> Tuple[pd.DataFrame, pd.DataFrame]:
    """The candles and minutes of the 09:15-15:29 session only. The stores keep a stock's closing session, 15:30-15:39,
    whose last minute is the official close (INDHOTEL 2026-12-18: 903.95 at 15:29, 904.7 at 15:39): the 1-hour 15:15 candle
    closed on it, above a 904 SuperTrend line, and the backtest stopped a SELL "at 15:30" on a price nobody could trade
    on while live, reading at 15:28, held (the user, 2026-12-18: "fix the backtest"). Only the candles holding such
    minutes are rebuilt, from that candle's session minutes; a candle made of nothing else is dropped."""
    if minutes is None or minutes.empty:
        return bars, minutes
    hm = minutes.index.hour * 60 + minutes.index.minute
    late = hm >= close
    if not late.any():
        return bars, minutes
    anchor = pd.Timedelta(hours=9, minutes=15)
    sess = minutes[~late]
    hit = pd.DatetimeIndex(((minutes.index[late] - anchor).floor(f'{bar_minutes}min') + anchor).unique())
    hit = hit[hit.isin(bars.index)]
    if len(hit):
        key = (sess.index - anchor).floor(f'{bar_minutes}min') + anchor
        mine = sess[key.isin(hit)]
        rebuilt = mine.groupby(key[key.isin(hit)]).agg(open=('open', 'first'), high=('high', 'max'),
                                                         low=('low', 'min'), close=('close', 'last'))
        bars = bars.copy()
        keep = hit.isin(rebuilt.index)
        for col in ('open', 'high', 'low', 'close'):
            bars.loc[hit[keep], col] = rebuilt.loc[hit[keep], col].to_numpy()
        bars = bars.drop(hit[~keep])
    return bars, sess


class Prep:
    """What every run on one set of candles shares: the arrays, each session's candles, the CPRs and the
    SuperTrend lines (built once per length / factor)."""

    def __init__(self, bars: pd.DataFrame, minutes: pd.DataFrame, bar_minutes: int, cpr_period: str = 'day'):
        bars, minutes = session_only(bars.sort_index(), minutes, bar_minutes)
        # The 1-hour 15:15 candle closes at LAST_LOOK, the last price live can still trade on; the CPRs keep the full day.
        self.close_min = LAST_LOOK if bar_minutes == 60 else SESSION_CLOSE
        if bar_minutes == 60:
            bars, _ = session_only(bars, minutes, bar_minutes, LAST_LOOK)
        self.idx = bars.index
        self.o, self.h, self.l, self.c = (bars[k].to_numpy(float) for k in ('open', 'high', 'low', 'close'))
        self.step = pd.Timedelta(minutes=bar_minutes)
        codes, sess = pd.factorize(self.idx.normalize())
        self.days = np.array([ts.strftime('%Y-%m-%d') for ts in sess])[codes]
        ends = self.idx + self.step
        # a candle's close, never past the session's: the 1-hour candle from 15:15 closes at 15:28, not 16:15
        self.endm = np.minimum(np.asarray(ends.hour * 60 + ends.minute, dtype=int), self.close_min)
        self.mi = minutes.index
        self.mh, self.ml = minutes['high'].to_numpy(float), minutes['low'].to_numpy(float)
        self.cpr_period = cpr_period
        self.cprs = period_cprs(minutes, cpr_period)
        self.day_range: Dict[str, Tuple[int, int]] = {}
        for k, d in enumerate(self.days):
            a, _b = self.day_range.get(d, (k, k))
            self.day_range[d] = (a, k + 1)
        self.day_key = {d: period_key(self.idx[a], cpr_period) for d, (a, _b) in self.day_range.items()}
        self._lines: Dict[Tuple[int, float], np.ndarray] = {}
        # What the combos of a sweep share (_walk): a day's signal candles per entry settings, and each trade per
        # (entry candle, side, SuperTrend, target). Neither depends on near / narrow / exclude / trades a day.
        self.signals: Dict[Tuple, Dict[str, List[Tuple[int, bool]]]] = {}
        self.trades: Dict[Tuple, Dict[Tuple[int, bool], Tuple[Dict[str, Any], int, Tuple]]] = {}

    def line(self, period: int, mult: float) -> np.ndarray:
        k = (int(period), float(mult))
        if k not in self._lines:
            self._lines[k] = supertrend(self.h, self.l, self.c, k[0], k[1])[0]
        return self._lines[k]

    def sessions(self, start: str, end: str) -> List[str]:
        return [d for d in self.day_range if start <= d <= end]


SESSION_CLOSE = 15 * 60 + 30
# When the day's last 1-hour candle is decided, backtest and live alike. Until 2026-12-22 the backtest read its 15:29
# close: TATAPOWER that day was 321.60 at 15:28, through the 321.80 level (live sold), and 321.95 at 15:29 (no backtest
# trade). 22 of 140 one-hour trades on 25 stocks differed that way over 2025-26.
LAST_LOOK = 15 * 60 + 28


def _hm(s: str) -> int:
    return int(s[:2]) * 60 + int(s[3:5])


def _day_signals(pr: Prep, p: Dict[str, Any], day: str, line: np.ndarray) -> List[Tuple[int, bool]]:
    """[(candle, is a BUY)]: the day's candles that signal under `p`, in time order."""
    a, b = pr.day_range[day]
    if b - a < 2:
        return []
    z = pr.cprs[pr.day_key[day]]['cpr']
    tol = float(p['tol_pct']) / 100.0
    can_buy, can_sell = p['direction'] in ('both', 'buy'), p['direction'] in ('both', 'sell')
    positional = bool(p.get('positional'))
    endm, cc, ln = pr.endm[a:b], pr.c[a:b], line[a:b]
    came = np.concatenate(([pr.o[a]], cc[:-1]))
    # Positional (1 hour): any candle may enter, the day's last one (15:15 → 15:30) too — the trade is held
    # overnight, so neither the intraday "entries until" nor "nothing left to hold today" applies.
    ok = np.isfinite(ln) & (endm >= _hm(p['entry_start'])) & ((endm <= _hm(p['entry_end'])) | positional)
    if not positional:
        ok[-1] = False                                    # nothing left to hold after the day's last candle
    none = np.zeros(b - a, bool)
    if p.get('entry_rule', 'break') == 'break':           # closes through R1 AND the previous high (S1 AND the low)
        up, dn = max(z['r1'], z['ph']), min(z['s1'], z['pl'])
        buy = (came <= up) & (cc > up) & ok if can_buy else none
        sell = (came >= dn) & (cc < dn) & ok if can_sell else none
    else:                                                 # reversal off the CPR
        top, bot = z['top'], z['bot']
        buy = (came > top) & (pr.l[a:b] <= top * (1 + tol)) & (cc > top) & ok if can_buy else none
        sell = (came < bot) & (pr.h[a:b] >= bot * (1 - tol)) & (cc < bot) & ok if can_sell else none
    if p['st_agree']:
        with np.errstate(invalid='ignore'):
            buy, sell = buy & (cc > ln), sell & (cc < ln)
    # a candle that is both reads as the BUY
    return [(a + int(j), bool(buy[j])) for j in np.nonzero(buy | sell)[0]]


def _trade_at(pr: Prep, p: Dict[str, Any], day: str, line: np.ndarray, i: int, long: bool
              ) -> Tuple[Dict[str, Any], int, Tuple]:
    """(trade, the candle it exits on, its trade_key) for a signal on candle `i`."""
    a, b = pr.day_range[day]
    key = pr.day_key[day]
    z = pr.cprs[key]['cpr']
    c, idx, step, endm = pr.c, pr.idx, pr.step, pr.endm
    rr, sq = float(p['rr'] or 0), p['square_off']
    positional = bool(p.get('positional'))
    breakout = p.get('entry_rule', 'break') == 'break'
    side = 'BUY' if long else 'SELL'
    entry_ts = idx[i].normalize() + pd.Timedelta(minutes=int(endm[i]))      # the candle's close
    px = c[i]
    risk = abs(px - line[i])
    target = (px + rr * risk if long else px - rr * risk) if rr > 0 and risk > 0 else None
    last = len(c) - 1 if positional else b - 1            # positional: the stop is read on every later candle
    with np.errstate(invalid='ignore'):
        stop = c[i + 1:last + 1] < line[i + 1:last + 1] if long else c[i + 1:last + 1] > line[i + 1:last + 1]
    if positional:
        out = np.nonzero(stop)[0]
        if out.size:
            exit_k, reason = i + 1 + int(out[0]), 'ST stop'
        else:                                             # still held when the data ends
            exit_k, reason = last, 'Still Open'
    else:
        sq_hit = endm[i + 1:b] >= _hm(sq)
        sq_hit[-1] = True                                 # the day's last candle always ends it
        ek = int(np.nonzero(stop | sq_hit)[0][0])
        exit_k = i + 1 + ek
        reason = 'ST stop' if stop[ek] else f'Square-off {sq}'
    exit_px = c[exit_k]
    exit_ts, intrabar = None, False
    if target is not None:
        ma = pr.mi.searchsorted(idx[i + 1])
        mb = pr.mi.searchsorted(idx[exit_k] + step if reason == 'Still Open' else
                                idx[exit_k].normalize() + pd.Timedelta(minutes=int(endm[exit_k])))
        hit = np.nonzero(pr.mh[ma:mb] >= target)[0] if long else np.nonzero(pr.ml[ma:mb] <= target)[0]
        if hit.size:
            exit_ts, intrabar = pr.mi[ma + int(hit[0])], True
            exit_k = int(idx.searchsorted(exit_ts, side='right')) - 1
            exit_px, reason = target, 'Target'
    if exit_ts is None:
        exit_ts = idx[exit_k] + step
        if positional:                                    # the session's last candle closes at 15:28, not 16:15
            exit_ts = idx[exit_k].normalize() + pd.Timedelta(minutes=int(endm[exit_k]))
        elif exit_ts.strftime('%H:%M') > sq:
            exit_ts = pd.Timestamp(f'{day} {sq}:00')
    pnl = (exit_px - px) if long else (px - exit_px)
    if breakout:
        level = max(z['r1'], z['ph']) if long else min(z['s1'], z['pl'])
    else:
        level = z['top'] if long else z['bot']
    t = {
        'signal_date': idx[i].strftime('%Y-%m-%d %H:%M'),
        'entry_time': entry_ts.strftime('%Y-%m-%d %H:%M:%S'),
        'exit_time': exit_ts.strftime('%Y-%m-%d %H:%M:%S'),
        'direction': side, 'type': 'Long' if long else 'Short',
        'entry_price': round(px, 2), 'exit_price': round(float(exit_px), 2), 'level': round(px, 2),
        'sl_price': round(float(line[i]), 2),
        'target_price': round(target, 2) if target is not None else None,
        'pnl': round(pnl, 2), 'pnl_pct': round(pnl / px * 100, 2) if px else 0.0,
        'result': 'WIN' if pnl > 0 else ('LOSS' if pnl < 0 else 'SCRATCH'),
        'exit_reason': reason,
        'days_held': (exit_ts.normalize() - entry_ts.normalize()).days,
        'positional': positional,
        'intrabar_entry': False, 'intrabar_exit': intrabar,
        'entry_rule': 'break' if breakout else 'reversal',
        'break_level': round(level, 2),
        'r1': round(z['r1'], 2), 's1': round(z['s1'], 2), 'prev_high': round(z['ph'], 2),
        'prev_low': round(z['pl'], 2),
        'cpr_top': round(z['top'], 2), 'cpr_bot': round(z['bot'], 2), 'cpr_width_pct': round(z['width_pct'], 3),
        'cpr_gaps': [round(gap_pct(z, pr.cprs[key]['prev'][0]), 3),
                     round(gap_pct(pr.cprs[key]['prev'][0], pr.cprs[key]['prev'][1]), 3)],
    }
    return t, exit_k, trade_key(t)


def _walk(pr: Prep, p: Dict[str, Any], days: List[str], excluded: Optional[List[Dict[str, Any]]] = None,
          event_for: Optional[Callable] = None) -> List[Tuple[Dict[str, Any], Tuple]]:
    """The rule on the sessions `days` that qualify (the caller has checked the CPR stack): [(trade, its
    trade_key)]. A day's signals and each trade are worked out once per Prep and read by every combo that shares
    them, so the trades are SHARED — copy one before changing it (`run` does)."""
    rr, st = float(p['rr'] or 0), (int(p['st_period']), float(p['st_mult']))
    positional = bool(p.get('positional'))
    rule = p.get('entry_rule', 'break')
    line = pr.line(*st)
    sig_of = pr.signals.setdefault((st, p['direction'], bool(p['st_agree']), float(p['tol_pct']), rule, positional,
                                    p['entry_start'], p['entry_end']), {})
    trade_of = pr.trades.setdefault((st, rr, rule, positional, p['square_off']), {})
    max_tr = int(p['max_trades'])
    last = len(pr.c) - 1
    trades: List[Tuple[Dict[str, Any], Tuple]] = []
    ev_seen: set = set()
    busy_until = -1                                       # the candle the last trade exits on (positional: days later)
    for day in days:
        signals = sig_of.get(day)
        if signals is None:
            signals = sig_of[day] = _day_signals(pr, p, day, line)
        taken = 0
        for sig in signals:
            if taken >= max_tr:
                break
            i, long = sig
            if i <= busy_until or (positional and i >= last):
                continue
            got = trade_of.get(sig)
            if got is None:
                got = trade_of[sig] = _trade_at(pr, p, day, line, i, long)
            t, exit_k, tkey = got
            ev = event_for(t['entry_time']) if event_for else None
            if ev:
                wkey = (day, ev.get('from'), long)     # one set-aside per side per window; it holds no slot
                if excluded is not None and wkey not in ev_seen:
                    from trading_app.Backtest.event_blackout_filter import reason as _ev_reason
                    ev_seen.add(wkey)
                    excluded.append(dict(t, event_blackout=_ev_reason(ev)))
                continue
            trades.append((t, tkey))
            taken += 1
            busy_until = exit_k
    return trades


def qualified_days(pr: Prep, start: str, end: str, near_pct: float, narrow_pct: float, exclude_more: bool,
                   stats: Optional[Dict[str, Any]] = None) -> List[str]:
    out, why = [], []
    for d in pr.sessions(start, end):
        w = qualify(pr.cprs.get(pr.day_key[d]), near_pct, narrow_pct, exclude_more)
        why.append(w)
        if w is None:
            out.append(d)
    if stats is not None:
        stats.update({'sessions': len(why), 'qualified_days': len(out), 'not_narrow': why.count('not narrow'),
                      'not_touching': why.count('not touching'), 'more_than_3': why.count('more than 3')})
    return out


def explain_no_trades(pr: Prep, start: str, end: str, p: Dict[str, Any]) -> str:
    """Why a run booked nothing, in words: how many days (weeks) the stack held and what failed, and — when the
    stack never held — the loosest thresholds that would have found one."""
    p = {**DEFAULTS, **{k: v for k, v in p.items() if v is not None}}
    unit = 'weeks' if p['cpr_period'] == 'week' else 'days'
    st: Dict[str, Any] = {}
    days = qualified_days(pr, start, end, float(p['near_pct']), float(p['narrow_pct']), bool(p['exclude_more']), st)
    n_per = len({pr.day_key[d] for d in pr.sessions(start, end)})
    if not st.get('sessions'):
        return f'No candles between {start} and {end}.'
    if days:
        q = len({pr.day_key[d] for d in days})
        what = ('closed through R1 + the previous high (or S1 + the previous low)'
                if p.get('entry_rule', 'break') == 'break' else 'bounced off the CPR')
        return (f'The 3 CPRs stacked on {q} of {n_per} {unit}, but no candle there {what}'
                + (' on the SuperTrend side' if p['st_agree'] else '') + ' inside the entry window.')
    why = (f"The 3 CPRs never stacked: of {n_per} {unit}, the current CPR was not narrow (< {p['narrow_pct']} %) in "
           f"{st['not_narrow']} sessions, not touching (within {p['near_pct']} %) in {st['not_touching']}"
           + (f", more than 3 touching in {st['more_than_3']}" if p['exclude_more'] else '') + '.')
    for near, narrow in ((0.25, 0.3), (0.35, 0.5), (0.5, 0.5), (0.5, 0.75), (0.5, 1.0), (1.0, 1.0), (1.0, 1.5), (1.5, 2.0)):
        if near < p['near_pct'] and narrow < p['narrow_pct']:
            continue
        k = qualified_days(pr, start, end, max(near, p['near_pct']), max(narrow, p['narrow_pct']), bool(p['exclude_more']))
        if k:
            q = len({pr.day_key[d] for d in k})
            why += (f" With Very near {max(near, p['near_pct'])} % and Narrow below {max(narrow, p['narrow_pct'])} % "
                    f"it stacks on {q} {unit}" + (' — weekly CPRs sit further apart and are wider than daily ones.'
                                                  if unit == 'weeks' else '.'))
            break
    return why


def run(bars: pd.DataFrame, minutes: pd.DataFrame, start: str, end: str, bar_minutes: int,
        excluded: Optional[List[Dict[str, Any]]] = None, event_for=None,
        stats: Optional[Dict[str, Any]] = None, prep: Optional[Prep] = None, **params) -> List[Dict[str, Any]]:
    """Trades (index points) on `bars` (open/high/low/close, DatetimeIndex = candle start) for sessions
    `start` … `end`. `minutes` = the 1-minute bars (CPRs and target touches). An entry inside an RBI-day
    window (`event_for`) goes to `excluded` and takes no slot."""
    p = {**DEFAULTS, **{k: v for k, v in params.items() if v is not None}}
    pr = prep or Prep(bars, minutes, bar_minutes, p['cpr_period'])
    days = qualified_days(pr, start, end, float(p['near_pct']), float(p['narrow_pct']), bool(p['exclude_more']), stats)
    return [dict(t) for t, _k in _walk(pr, p, days, excluded, event_for)]


def combos(entry_rule: str = 'break', timeframe: str = '5minute') -> List[Dict[str, Any]]:
    """Every SWEEP_GRID combination (the timeframe's own steps where SWEEP_GRID_BY_TF has them); under the
    breakout entry the touch tolerance is not read, so only 0."""
    grid = {**SWEEP_GRID, **SWEEP_GRID_BY_TF.get(timeframe, {})}
    if entry_rule == 'break':
        grid['tol_pct'] = (0.0,)
    keys = list(grid)
    out = []
    for vals in itertools.product(*(grid[k] for k in keys)):
        d = dict(zip(keys, vals))
        st = d.pop('st')
        d['st_period'], d['st_mult'] = st
        out.append(d)
    return out


def trade_key(t: Dict[str, Any]) -> Tuple:
    return (t['entry_time'], t['direction'], t['exit_time'], t['exit_price'])


def sweep(pr: Prep, start: str, end: str, base: Dict[str, Any], event_for=None, progress=None
          ) -> Tuple[List[Tuple[Dict[str, Any], List[Tuple]]], Dict[Tuple, Dict[str, Any]]]:
    """([(combo, [trade keys])] for every SWEEP_GRID combo on one timeframe, {trade key: trade}) — each
    trade (index points) kept once, so the route prices every unique trade on the option once."""
    qcache: Dict[Tuple, List[str]] = {}
    events: Dict[str, Any] = {}

    def _event(entry_time: str):                          # the same entries come back in thousands of combos
        if entry_time not in events:
            events[entry_time] = event_for(entry_time)
        return events[entry_time]
    out, trades = [], {}
    cs = combos(base.get('entry_rule', DEFAULTS['entry_rule']),
                '60minute' if base.get('cpr_period') == 'week' else '5minute')
    for n, d in enumerate(cs, 1):
        p = {**DEFAULTS, **base, **d}
        q = (p['near_pct'], p['narrow_pct'], p['exclude_more'])
        if q not in qcache:
            qcache[q] = qualified_days(pr, start, end, *q)
        keys = []
        for t, k in (_walk(pr, p, qcache[q], None, _event if event_for else None) if qcache[q] else []):
            trades.setdefault(k, t)
            keys.append(k)
        out.append((d, keys))
        if progress and n % 200 == 0:
            progress(n, len(cs))
    return out, trades


def score(rupees: List[float]) -> Dict[str, Any]:
    """Board figures of one combo's trade ₹ (entry order)."""
    n = len(rupees)
    if not n:
        return {'trades': 0}
    arr = np.asarray(rupees, float)
    eq = np.cumsum(arr)
    dd = float(np.max(np.maximum.accumulate(np.concatenate(([0.0], eq)))[1:] - eq)) if n else 0.0
    dd = max(dd, 0.0)
    wins = int((arr > 0).sum())
    gw, gl = float(arr[arr > 0].sum()), float(-arr[arr < 0].sum())
    net = float(arr.sum())
    win = wins / n * 100
    sc = (net / dd if dd > 0 else (net if net > 0 else 0.0)) * (win / 50.0)
    half = n // 2
    return {'trades': n, 'win': round(win, 1), 'net': round(net), 'dd': round(dd), 'worst': round(float(arr.min())),
            'pf': round(gw / gl, 2) if gl else None, 'score': round(sc, 2),
            'h1': round(float(arr[:half].sum())), 'h2': round(float(arr[half:].sum()))}
