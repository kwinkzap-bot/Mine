"""CPR Stack live — what the Stock Option algo asks of Backtest/cpr_stack_engine.py (pure: candles in, answers out).

The rule is the backtest's own code: ``period_cprs`` / ``qualify`` say whether a symbol's three CPRs are stacked today,
``_day_signals`` whether the candle that just closed is an entry, ``Prep.line`` is the SuperTrend the stop is read on.
Nothing here is a copy of it. Where live has to differ:

* **Only the newest closed candle can enter.** An older one found after a late start is missed, not chased.
* **The day's last 1-hour candle (15:15) is decided at LAST_LOOK (15:28)**, on the 15:27 minute's close, and since
  2026-12-22 the backtest closes that candle there too (``cse.Prep``), so both read one candle. The stop is read again
  the next morning on the complete minutes: one the last look missed on a late feed exits at the open.
* The target is the same level; the thread also polls for it, so it can fill seconds after the backtest's minute.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from trading_app.Backtest import cpr_stack_engine as cse

WARMUP_DAYS = 60                      # calendar days of run-in, as the backtest route reads
LAST_LOOK = cse.LAST_LOOK             # the 15:15 one-hour candle is decided here
SESSION = (9 * 60 + 15, 15 * 60 + 30)
_ANCHOR = pd.Timedelta(hours=9, minutes=15)
PARAM_KEYS = ('entry_rule', 'near_pct', 'narrow_pct', 'exclude_more', 'tol_pct', 'direction', 'st_agree', 'st_period',
              'st_mult', 'rr', 'max_trades', 'entry_start', 'entry_end', 'square_off')


def params_of(row: Dict[str, Any]) -> Dict[str, Any]:
    """The engine's full parameter set for a strategy row {timeframe, params}."""
    given = {k: row['params'][k] for k in PARAM_KEYS if row['params'].get(k) is not None}
    return {**cse.DEFAULTS, **given, **cse.tf_rule(row['timeframe'])}


def frame(rows: Any) -> pd.DataFrame:
    """1-minute rows (a broker's answer, or a frame) → a clean frame indexed by the minute's start."""
    m = rows.copy() if isinstance(rows, pd.DataFrame) else pd.DataFrame(rows or [])
    if m.empty:
        return pd.DataFrame(columns=['open', 'high', 'low', 'close', 'volume'], index=pd.DatetimeIndex([]), dtype=float)
    if 'date' in m.columns:
        m['date'] = pd.to_datetime(m['date'])
        m = m.set_index('date')
    if getattr(m.index, 'tz', None) is not None:
        m.index = m.index.tz_localize(None)
    m = m.sort_index()
    m = m[~m.index.duplicated(keep='last')]
    if 'volume' not in m.columns:
        m['volume'] = 0.0
    return m[['open', 'high', 'low', 'close', 'volume']].astype(float)


def today_minutes(rows: Any, now: datetime) -> pd.DataFrame:
    """Today's CLOSED minutes of the 09:15-15:29 session."""
    m = frame(rows)
    if m.empty:
        return m
    now = pd.Timestamp(now.replace(tzinfo=None))
    hm = m.index.hour * 60 + m.index.minute
    # the same closing-minute junk filter the backtest's loader applies (api._sbr_load_minutes)
    junk = (hm >= SESSION[1] - 15) & ((m['high'] - m['low']) > 0.003 * m['close'])
    return m[(m.index.normalize() == now.normalize()) & (hm >= SESSION[0]) & (hm < SESSION[1]) & ~junk
             & (m.index + pd.Timedelta(minutes=1) <= now)]


def candles(minutes: pd.DataFrame, bar_minutes: int) -> pd.DataFrame:
    """Resampled as api._sbr_bars does: anchored 09:15."""
    key = (minutes.index - _ANCHOR).floor(f'{bar_minutes}min') + _ANCHOR
    b = minutes.groupby(key).agg(open=('open', 'first'), high=('high', 'max'), low=('low', 'min'), close=('close', 'last'),
                                 volume=('volume', 'sum')).dropna(subset=['open', 'close'])
    b.index.name = 'date'
    return b


def qualifies(base: pd.DataFrame, day: date, row: Dict[str, Any]) -> Optional[str]:
    """None when the strategy's CPR stack holds on `day`, else why not. `base` = the minutes before `day`: the CPRs are
    built from the periods already over, so this is known before the open."""
    if base.empty:
        return 'no history'
    p = params_of(row)
    at = pd.Timestamp(day) + _ANCHOR
    last = float(base['close'].iloc[-1])
    m = pd.concat([base[base.index < pd.Timestamp(day)],
                   pd.DataFrame({k: [last] for k in ('open', 'high', 'low', 'close')} | {'volume': [0.0]}, index=[at])])
    entry = cse.period_cprs(m, p['cpr_period']).get(cse.period_key(at, p['cpr_period']))
    return cse.qualify(entry, float(p['near_pct']), float(p['narrow_pct']), bool(p['exclude_more']))


class View:
    """One symbol's candles on one timeframe as of a moment: the closed ones, then one stand-in for the candle forming
    (the engine never signals on a day's last candle, and the newest closed one is the one being asked about)."""

    def __init__(self, base: pd.DataFrame, today: pd.DataFrame, timeframe: str, now: datetime):
        self.bar = cse.INTERVALS[timeframe]
        self.now = pd.Timestamp(now.replace(tzinfo=None))
        self.day = self.now.strftime('%Y-%m-%d')
        base = base[base.index < self.now.normalize()]
        m = pd.concat([base, today]) if len(today) else base
        # The store keeps 15:30-15:39 of the days before; Prep drops those candles, so `closed` must not count them
        # (2026-12-21: it did, and every 5-minute strategy crashed on an index past the end).
        m = m[m.index.hour * 60 + m.index.minute < SESSION[1]]
        # as Prep closes the 1-hour 15:15 candle; one made of 15:28-15:29 alone would be dropped there, so not counted here
        bars = candles(m[m.index.hour * 60 + m.index.minute < LAST_LOOK] if self.bar == 60 else m, self.bar)
        nowm = self.now.hour * 60 + self.now.minute
        start = bars.index.hour * 60 + bars.index.minute
        is_today = bars.index.normalize() == self.now.normalize()
        ends = np.minimum(start + self.bar, SESSION[1])
        self.last_look = timeframe == '60minute' and LAST_LOOK <= nowm < SESSION[1]
        closed = ~is_today | (ends <= nowm) | (self.last_look & (start == 15 * 60 + 15))
        bars = bars[closed]
        self.closed = len(bars)
        tail = (bars.index[-1] if len(bars) else self.now.normalize() + _ANCHOR) + pd.Timedelta(minutes=self.bar)
        px = float(bars['close'].iloc[-1]) if len(bars) else 0.0
        bars = pd.concat([bars, pd.DataFrame({'open': [px], 'high': [px], 'low': [px], 'close': [px], 'volume': [0.0]},
                                             index=[tail])])
        self.pr = cse.Prep(bars, m, self.bar, cse.CPR_BY_TF[timeframe])

    def newest(self) -> Optional[int]:
        """The newest closed candle of TODAY, or None."""
        k = self.closed - 1
        return k if k >= 0 and self.pr.days[k] == self.day else None

    def start(self, k: int) -> str:
        return self.pr.idx[k].strftime('%Y-%m-%d %H:%M')

    def complete(self, k: int, today: pd.DataFrame) -> bool:
        """The feed has the candle's last minute (or a later one). The last look needs the minute before it."""
        end = self.pr.idx[k] + pd.Timedelta(minutes=self.bar)
        if self.last_look and self.pr.idx[k].hour * 60 + self.pr.idx[k].minute == 15 * 60 + 15:
            end = self.now.normalize() + pd.Timedelta(minutes=LAST_LOOK)
        end = min(end, self.now.normalize() + pd.Timedelta(minutes=SESSION[1]))
        return len(today) > 0 and today.index[-1] >= end - pd.Timedelta(minutes=1)

    def entry(self, p: Dict[str, Any], k: int) -> Optional[Dict[str, Any]]:
        """The entry candle `k` gives under `p`, or None: side, the close it is booked at, the line, the target."""
        pr = self.pr
        line = pr.line(int(p['st_period']), float(p['st_mult']))
        for i, long in cse._day_signals(pr, p, self.day, line):
            if i != k:
                continue
            px, ln, rr = float(pr.c[k]), float(line[k]), float(p['rr'] or 0)
            risk = abs(px - ln)
            z = pr.cprs[pr.day_key[self.day]]['cpr']
            return {'side': 'BUY' if long else 'SELL', 'px': round(px, 2), 'line': round(ln, 2), 'candle': self.start(k),
                    'target': round(px + rr * risk if long else px - rr * risk, 2) if rr > 0 and risk > 0 else None,
                    'level': round(max(z['r1'], z['ph']) if long else min(z['s1'], z['pl']), 2)}
        return None

    def stop_candle(self, p: Dict[str, Any], side: str, after: str) -> Optional[int]:
        """The first closed candle after `after` (a candle's start) that closed beyond the SuperTrend line."""
        pr = self.pr
        line = pr.line(int(p['st_period']), float(p['st_mult']))
        a = int(pr.idx.searchsorted(pd.Timestamp(after), side='right'))
        c, ln = pr.c[a:self.closed], line[a:self.closed]
        with np.errstate(invalid='ignore'):
            hit = np.nonzero(c < ln if side == 'BUY' else c > ln)[0]
        return a + int(hit[0]) if hit.size else None

    def line_now(self, p: Dict[str, Any]) -> Optional[float]:
        v = self.pr.line(int(p['st_period']), float(p['st_mult']))[self.closed - 1] if self.closed else np.nan
        return round(float(v), 2) if np.isfinite(v) else None

    def target_minute(self, side: str, target: Optional[float], since: str) -> Optional[str]:
        """The first minute from `since` (the candle after the entry) that traded at the target."""
        if target is None:
            return None
        pr = self.pr
        a = pr.mi.searchsorted(pd.Timestamp(since))
        hit = np.nonzero(pr.mh[a:] >= target if side == 'BUY' else pr.ml[a:] <= target)[0]
        return pr.mi[a + int(hit[0])].strftime('%Y-%m-%d %H:%M') if hit.size else None


# ── contracts ─────────────────────────────────────────────────────────────

def _exp(o: Dict[str, Any]) -> Optional[date]:
    e = o.get('expiry')
    return e.date() if hasattr(e, 'date') else e


def expiry_for(listed: List[date], today: date, positional: bool, sessions_ahead) -> Optional[date]:
    """Intraday: the nearest expiry. Held for days: the nearest at least POSITIONAL_MIN_SESSIONS sessions away."""
    floor = sessions_ahead(today, cse.POSITIONAL_MIN_SESSIONS) if positional else today
    ahead = [e for e in sorted(listed) if e >= floor]
    return ahead[0] if ahead else None


def pick_contract(contracts: List[Dict[str, Any]], expiry: date, right: str, px: float, premium: Optional[float] = None,
                  marks: Optional[Dict[str, float]] = None) -> Optional[Dict[str, Any]]:
    """The listed strike nearest the price (a stock), or, with `premium`, the one whose mark is nearest it."""
    rows = [o for o in contracts if o.get('instrument_type') == right and _exp(o) == expiry and o.get('strike')]
    if premium:
        rows = [o for o in rows if (marks or {}).get(o['tradingsymbol'])]
        return min(rows, key=lambda o: (abs(marks[o['tradingsymbol']] - premium), abs(o['strike'] - px))) if rows else None
    return min(rows, key=lambda o: abs(o['strike'] - px)) if rows else None


def walk_book(levels: List[Dict[str, Any]], qty: int) -> Optional[Tuple[float, float]]:
    """(average price, worst price touched) to trade `qty` through one side of the depth; None if it is not all there."""
    left, cash = int(qty), 0.0
    for lv in levels or []:
        px, q = float(lv.get('price') or 0), int(lv.get('quantity') or 0)
        if px <= 0 or q <= 0:
            continue
        take = min(left, q)
        cash += take * px
        left -= take
        if not left:
            return cash / qty, px
    return None


def gap_pct(quote: Dict[str, Any], qty: int) -> Optional[float]:
    """What buying and selling `qty` back at once would cost, % of the middle price; None when the book cannot fill it."""
    d = (quote or {}).get('depth') or {}
    b, s = walk_book(d.get('sell'), qty), walk_book(d.get('buy'), qty)
    if not b or not s:
        return None
    return (b[0] - s[0]) / ((b[0] + s[0]) / 2) * 100.0


def sessions_ahead(day: date, n: int) -> date:
    """The n-th trading session after `day` (the backtest's cal[min_sessions] from the entry day)."""
    from trading_app.app.utils.trading_calendar import next_trading_day
    d = day
    for _ in range(n):
        d = next_trading_day(d)
    return d


def candle_after(start: str, timeframe: str) -> str:
    """Where a target starts to count: the candle after the entry one (its own start; overnight, the next session's minutes)."""
    return (datetime.strptime(start, '%Y-%m-%d %H:%M') + timedelta(minutes=cse.INTERVALS[timeframe])).strftime('%Y-%m-%d %H:%M')
