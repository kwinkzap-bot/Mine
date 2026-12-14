"""3 SuperTrend Touch backtest — the /scanners 🟢 3 SuperTrend touch, traded.

Added 2026-11-30 at the user's request, the /backtest default from that day.
Daily candles, SuperTrend (10, 3), (10, 3.5), (10, 4). The SIGNAL is the
scanner's touch, through the scanner's own functions (filters/
triple_supertrend_scanner: `touch`, `rejection_wick_pct`), never a copy:

  BUY   all three lines green; the day's LOW reaches a line (within `tol_pct`
        %); it CLOSES above all three; and it is a rejection candle — its
        lower wick is at least `min_wick_pct` % of its range.
  SELL  the mirror on red lines: the HIGH reaches a line, the close is below
        all three, the upper wick is the rejection.

The wick rule comes from the user's eight LUPIN samples (2019-08-23 …
2026-04-02): their line-side wicks run 28-86 % while the candle's colour and
where it closes vary, so the shape is "a wick into the line", not a colour.

Entry   `entry='break'` (default since the evening of 2026-11-30): a later
        session trades THROUGH the signal candle — above its high for a BUY,
        below its low for a SELL — within `break_days` sessions (1 = the next
        one only); filled at that level, or at the open when it gaps through.
        No break in time, or a close beyond the (10, 4) line first, and there
        is no trade. Why: COCHINSHIP 2026-11-20 (a red candle on the green
        line, H 1,144.8) was booked at its close and stopped out the next day,
        which never traded above 1,144.8 — the user's "need green, if that
        break then entry". All eight LUPIN samples broke the next session.
        Or the next session's open (`next_open`), or the signal close (`close`);
        a next open already beyond the stop line is not taken.
Fill    (since the night of 2026-11-30, the user's "entry only at the time of
        break the high/low") a break fills AT the level. A session that OPENS
        past it never traded there, so by default (`gap='skip'`) that setup is
        not taken; `gap='open'` fills it at the open instead (the behaviour
        until then — RELIANCE 2026-03-09 opened 1,375 under 03-06's 1,390.3).
        The page offers only the break entry now; `next_open` / `close` remain
        here for the tests.
Buffer  (the night of 2026-11-30) the break must clear the level by `buffer_pct`
        % — trigger = high × (1 + b) for a BUY, low × (1 − b) for a SELL —
        and fills at that trigger. CDSL 2026-09-15 cleared 09-11's 1,360.0 by
        1.3 (0.1 %); ICICIGI 10-28 / 11-02 by 0.26 %.
Invalid a trade whose ENTRY day closes beyond ANY of the three lines (BUY:
        below any line, or any line turns red that day) is closed at that close,
        `Invalid (same day)` — not held to the (10, 4) stop. CDSL 09-15 closed
        1,311 with two lines turned red; it had been held to 09-28. (Closing it
        at that close, not dropping it: the trade was on before the close.)
Colour  `color='match'` also needs the signal candle to close the trade's way
        (green for a BUY, red for a SELL); `any` (default) does not — three of
        the eight samples (2022-12-20 BUY, red doji; 2025-02-07 and 2025-04-24
        SELL, green) would fail it.
Stop    a daily CLOSE beyond the farthest line — (10, 4), the lowest green /
        highest red — on the day it happens; the line trails, so this is a
        trailing stop. Booked at that close.
Target  none by default (`rr=None`): the trend rides until the stop. With `rr`,
        entry ± rr × (entry − the (10, 4) line at entry), filled at the level
        (or that day's open when it gaps through), checked before the stop
        since it is reached inside the day and the stop only at the close.
End     a trade still open on the last day closes at that day's close.

Signal candle (since the night of 2026-11-30, the user's RELIANCE examples):
        the TOUCH (high reaches a red line / low a green one, close beyond all
        three — any shape) arms the setup; the SIGNAL candle is the first of
        the touch day and the next `confirm_days` that is a strong candle the
        trade's way — it closes that way (red SELL / green BUY) or its
        line-side wick is ≥ `min_wick_pct` of its range — and still closes
        beyond all three lines. The break is of THAT candle. RELIANCE
        2026-07-20 (green, 74 % upper wick) is its own signal; 2026-03-09
        (a strong green candle into the red line, 9 % wick) is not, so the
        next day, 03-10 (red), is, and the entry is 03-11 under its low.
        A flip of the lines or a close beyond the (10, 4) line ends the wait.
        `color='match'` drops the wick route: only a candle closing the trade's
        way counts. With `min_wick_pct=0` every touch candle is its own signal.

Positions ONE trade per stock at a time (`overlap=False`, the rule since the
        user's ask late on 2026-11-30): a signal while a trade in that stock is
        open is ignored. `overlap=True` (every signal, which was the default for
        a few hours that night — RELIANCE 2026-07-20 inside a SELL held 06-23 →
        11-02) stays in the engine only; the page and the sweep do not offer it.

Cap     `max_open` (the night of 2026-11-30, the user's ask after the 🧩 Combined
        capital panel showed 83 stocks held at once): across ALL stocks, trades
        are taken in entry order (ties by symbol) and one is skipped while
        `max_open` positions are already open (a position is open through its
        exit day's close). The per-stock trades are decided first (one per
        stock), so a skipped trade does not free its stock for a signal inside
        the span it would have run — the stock's next trade is its next one
        after that. 0 = no cap. Backtest, sweep and books apply the same
        `cap_mask`, so a board row and its backtest still agree.

Sizing (2026-11-30 evening, the user's ask): by default each trade puts at most
`capital` ₹ (10,000) into the stock — ⌊capital ÷ entry price⌋ shares, cash
delivery, real delivery charges (`delivery_charges`). A stock or index whose
one share costs more than that cannot be bought and the trade is not taken
(counted as `unaffordable`). `capital=0` sizes by F&O lots instead, at a flat
₹300 a trade, as before. A SELL held overnight cannot be done in the cash
market; under ₹ sizing it is still booked the same way (a short-sale proxy).
"""
from __future__ import annotations

import itertools
import math
from array import array

from typing import Dict, List, Optional

import numpy as np
import pandas as pd

from trading_app.Backtest.st_bb_rsi_engine import supertrend
from trading_app.filters.triple_supertrend_scanner import (
    DEFAULT_TOL, DEFAULT_WICK, ST_KEYS, SUPERTRENDS, rejection_wick_pct, touch)

DEFAULT_CAPITAL = 10000.0
FUTURES_CHARGES = 300.0          # flat ₹ a trade under lot sizing (_TMF_BROKERAGE_PER_TRADE)


def delivery_charges(buy_value: float, sell_value: float) -> float:
    """NSE cash-delivery round trip, ₹ (zero brokerage, as Zerodha): STT 0.1 %
    both sides, exchange 0.00297 % both sides, SEBI ₹10 a crore, GST 18 % on
    exchange + SEBI, stamp 0.015 % on the buy, DP ₹15.93 on the sell."""
    turnover = buy_value + sell_value
    exchange = turnover * 0.0000297
    sebi = turnover * 1e-6
    return round(turnover * 0.001 + exchange + sebi + 0.18 * (exchange + sebi)
                 + buy_value * 0.00015 + 15.93, 2)


def size_trade(entry_price: float, exit_price: float, direction: str, pnl: float,
               capital: float = DEFAULT_CAPITAL, lot_size: int = 1, lots: int = 1):
    """(qty, gross ₹, charges ₹) for one trade, or None when `capital` cannot
    buy a single share. `capital` > 0: ⌊capital ÷ entry⌋ shares, delivery
    charges; otherwise lots × lot_size at FUTURES_CHARGES."""
    if capital and capital > 0:
        qty = int(math.floor(capital / entry_price)) if entry_price > 0 else 0
        if qty < 1:
            return None
        if direction == 'BUY':
            buy, sell = entry_price * qty, exit_price * qty
        else:
            buy, sell = exit_price * qty, entry_price * qty
        return qty, round(pnl * qty, 2), delivery_charges(buy, sell)
    qty = max(1, int(lots)) * max(1, int(lot_size))
    return qty, round(pnl * qty, 2), FUTURES_CHARGES


ENTRIES = ('break', 'next_open', 'close')
GAPS = ('skip', 'open')
DEFAULT_GAP = 'skip'
BUFFERS = (0.0, 0.25, 0.5, 1.0)
# 0.5 %: in the 2018-26 run it kept the net of no buffer (+₹6.0 L Buy & Sell at
# ₹10k) at a higher win rate and PF, with 102 same-day invalids instead of 173.
DEFAULT_BUFFER = 0.5
DEFAULT_ENTRY = 'break'
BREAK_DAYS = (1, 2, 3)
# 2 since the night of 2026-11-30: tested 2018-22 and checked on 2023-26 (Buy
# only, ₹10k, cap 20) it raised BOTH win rate and net in both halves — 29.1 →
# 31.5 % / +₹2.65 → 2.83 L, and 39.9 → 41.2 % / +₹1.94 → 2.19 L.
DEFAULT_BREAK_DAYS = 2
# The page's default side (the route's too): SELL lost in both halves (PF 0.56
# / 0.38, ₹-2.65 L uncapped), and a stock short cannot be held overnight in cash.
DEFAULT_DIRECTION = 'buy'
COLORS = ('any', 'match')
DEFAULT_COLOR = 'any'


CONFIRM_DAYS = (0, 1, 2)
DEFAULT_CONFIRM_DAYS = 1
DEFAULT_OVERLAP = False


def closes_trade_way(row: Dict, side: str) -> bool:
    return row['close'] > row['open'] if side == 'up' else row['close'] < row['open']


def colour_ok(row: Dict, side: str, color: str) -> bool:
    """`match`: the candle closed the trade's way (green BUY / red SELL)."""
    return color != 'match' or closes_trade_way(row, side)


def strong_candle(row: Dict, side: str, min_wick_pct: float, color: str) -> bool:
    """A signal candle: closes the trade's way, or (unless `color='match'`)
    rejects the line with a wick ≥ `min_wick_pct` % of its range."""
    if closes_trade_way(row, side):
        return True
    return color != 'match' and rejection_wick_pct(row, side) >= min_wick_pct
RR_CHOICES = (1.0, 1.5, 2.0, 3.0)
# Calendar days of daily history before `start` so the bands have settled.
WARMUP_DAYS = 300


def _lines(df: pd.DataFrame):
    h, l, c = (df[k].to_numpy(float) for k in ('high', 'low', 'close'))
    out = [supertrend(h, l, c, p, m) for p, m in SUPERTRENDS]
    lines = np.vstack([o[0] for o in out])
    dirs = np.vstack([o[1] for o in out])
    shared = np.where((dirs == 1).all(axis=0), 1, np.where((dirs == -1).all(axis=0), -1, 0))
    return lines, dirs, shared


def signals(df: pd.DataFrame, start: str, end: str, direction: str = 'both',
            tol_pct: float = DEFAULT_TOL, min_wick_pct: float = DEFAULT_WICK,
            color: str = DEFAULT_COLOR, confirm_days: int = DEFAULT_CONFIRM_DAYS) -> List[Dict]:
    """Every SIGNAL candle whose touch falls in [start, end], in date order:
    {'i' (the signal candle), 'date', 'touch_date', 'side' ('up'|'down'),
    'touched', 'wick_pct', the signal candle's OHLC and the three lines}."""
    return _signals_from(_touches(df, start, end, direction, tol_pct), df,
                         min_wick_pct, color, confirm_days)


def _row(df_arrays, lines, shared, i) -> Dict:
    o, h, l, c = df_arrays
    return {'open': o[i], 'high': h[i], 'low': l[i], 'close': c[i], 'all_dir': int(shared[i]),
            **{k: float(lines[j, i]) for j, k in enumerate(ST_KEYS)}}


def _touches(df: pd.DataFrame, start: str, end: str, direction: str, tol_pct: float) -> Dict:
    """The touch days (scanner `touch`, any shape) and the arrays to read on."""
    df = df.sort_index()
    lines, _dirs, shared = _lines(df)
    arrs = tuple(df[k].to_numpy(float) for k in ('open', 'high', 'low', 'close'))
    days = df.index.normalize()
    lo, hi = pd.Timestamp(start), pd.Timestamp(end)
    sides = {'both': ('up', 'down'), 'buy': ('up',), 'sell': ('down',)}.get(direction, ('up', 'down'))
    found = []
    for i in np.where((days >= lo) & (days <= hi) & (shared != 0))[0]:
        if not np.isfinite(lines[:, i]).all():
            continue
        side = 'up' if shared[i] == 1 else 'down'
        if side not in sides:
            continue
        hit = touch(_row(arrs, lines, shared, i), side, tol_pct, 0.0)
        if hit:
            found.append((int(i), side, hit))
    last = int(np.searchsorted(days, hi, side='right')) - 1
    return {'found': found, 'lines': lines, 'shared': shared, 'arrs': arrs, 'days': days, 'last': last}


def _signals_from(t: Dict, df, min_wick_pct: float, color: str, confirm_days: int) -> List[Dict]:
    lines, shared, arrs, days, last = t['lines'], t['shared'], t['arrs'], t['days'], t['last']
    far = lines[2]
    out, seen = [], set()
    for ti, side, hit in t['found']:
        want = 1 if side == 'up' else -1
        for s in range(ti, min(ti + confirm_days, last) + 1):
            row = _row(arrs, lines, shared, s)
            c = row['close']
            if shared[s] != want or (side == 'up' and c < far[s]) or (side == 'down' and c > far[s]):
                break                                   # trend flipped / stopped: the setup is gone
            beyond = all((c > row[k]) if side == 'up' else (c < row[k]) for k in ST_KEYS)
            if beyond and strong_candle(row, side, min_wick_pct, color):
                if (s, side) not in seen:
                    seen.add((s, side))
                    out.append({'i': int(s), 'date': days[s].strftime('%Y-%m-%d'),
                                'touch_date': days[ti].strftime('%Y-%m-%d'), 'side': side,
                                'touched': ' · '.join(hit),
                                'wick_pct': round(rejection_wick_pct(row, side), 1), **row})
                break
    out.sort(key=lambda x: (x['i'], x['side']))
    return out


class _Prep:
    """One symbol's arrays, computed once and shared by every combo."""

    def __init__(self, df: pd.DataFrame, end: str):
        self.df = df
        lines, _dirs, _shared = _lines(df)
        self.far = lines[2]                          # the (10, 4) line
        self.lines, self.dirs = lines, _dirs
        self.o, self.h, self.l, self.c = (df[k].to_numpy(float) for k in ('open', 'high', 'low', 'close'))
        self.days = df.index.normalize()
        self.last = int(np.searchsorted(self.days, pd.Timestamp(end), side='right')) - 1


def _invalid_on(p: _Prep, k: int, long: bool) -> bool:
    """The entry day closed beyond ANY of the three lines (or one flipped)."""
    want = 1 if long else -1
    if (p.dirs[:, k] != want).any():
        return True
    c = p.c[k]
    return bool(c < p.lines[:, k].max()) if long else bool(c > p.lines[:, k].min())


def _simulate(p: _Prep, sig: Dict, entry: str, rr: Optional[float],
              break_days: int = DEFAULT_BREAK_DAYS, gap: str = DEFAULT_GAP,
              buffer_pct: float = DEFAULT_BUFFER) -> Optional[Dict]:
    """The trade one signal makes, or None when it is not taken (no break in
    time, no next session in range, or a next open already beyond the stop
    line). Its `_exit_i` is the bar it closes on, for the one-position rule."""
    i = sig['i']
    o, h, c, far, last = p.o, p.h, p.c, p.far, p.last
    l = p.l
    long = sig['side'] == 'up'
    gapped = False
    if entry == 'break':
        b = buffer_pct / 100.0
        level = sig['high'] * (1 + b) if long else sig['low'] * (1 - b)
        k = px = None
        for j in range(i + 1, min(i + break_days, last) + 1):
            if long and h[j] > level:
                gapped = o[j] > level
                if gapped and gap == 'skip':
                    return None                         # never traded at the level
                k, px = j, (o[j] if gapped else level)
                break
            if not long and l[j] < level:
                gapped = o[j] < level
                if gapped and gap == 'skip':
                    return None
                k, px = j, (o[j] if gapped else level)
                break
            # Closed beyond the stop line before it broke: the setup is gone.
            if (long and c[j] < far[j]) or (not long and c[j] > far[j]):
                return None
        if k is None:
            return None
    elif entry == 'close':
        k, px = i, c[i]
    else:
        if i + 1 > last:
            return None
        k, px = i + 1, o[i + 1]
        # Opened beyond the stop line: the setup failed before it began.
        if (long and px <= far[i]) or (not long and px >= far[i]):
            return None
    risk = (px - far[i]) if long else (far[i] - px)
    target = None
    if rr and risk > 0:
        target = px + rr * risk if long else px - rr * risk
    exit_j = exit_px = reason = None
    # A break entry whose own day closes beyond any line is out at that close.
    if entry == 'break' and _invalid_on(p, k, long):
        exit_j, exit_px, reason = k, c[k], 'Invalid (same day)'
    # Entered at the close: the first day that can exit is the next one.
    for j in (range(k + 1 if entry == 'close' else k, last + 1) if exit_j is None else ()):
        if target is not None:
            # On the entry day itself the open IS the entry, so no gap fill.
            gap = j > k
            if long and h[j] >= target:
                exit_j, exit_px, reason = j, (max(target, o[j]) if gap else target), 'Target'
                break
            if not long and l[j] <= target:
                exit_j, exit_px, reason = j, (min(target, o[j]) if gap else target), 'Target'
                break
        if (long and c[j] < far[j]) or (not long and c[j] > far[j]):
            exit_j, exit_px, reason = j, c[j], 'ST stop'
            break
    if exit_j is None:
        exit_j, exit_px, reason = last, c[last], 'Open at end'
    pnl = (exit_px - px) if long else (px - exit_px)
    days = p.days
    return {
        'signal_date': sig['date'],
        'touch_date': sig.get('touch_date', sig['date']),
        'signal_high': round(sig['high'], 2), 'signal_low': round(sig['low'], 2),
        # A break inside the day is stamped midday: daily bars cannot say when.
        'entry_time': days[k].strftime('%Y-%m-%d') + (
            'T15:30:00' if entry == 'close'
            else 'T12:00:00' if entry == 'break' and not gapped else 'T09:15:00'),
        'exit_time': days[exit_j].strftime('%Y-%m-%d') + 'T15:30:00',
        'direction': 'BUY' if long else 'SELL',
        'type': 'Long' if long else 'Short',
        'entry_price': round(px, 2),
        'exit_price': round(exit_px, 2),
        'sl_price': round(far[i], 2),
        'target_price': round(target, 2) if target is not None else None,
        'pnl': round(pnl, 2),
        'pnl_pct': round(pnl / px * 100, 2) if px else 0.0,
        'result': 'WIN' if pnl > 0 else ('LOSS' if pnl < 0 else 'SCRATCH'),
        'exit_reason': reason,
        'days_held': int(exit_j - k),
        'touched': sig['touched'],
        'wick_pct': sig['wick_pct'],
        'st_3': round(sig['st_3'], 2), 'st_3_5': round(sig['st_3_5'], 2),
        'st_4': round(sig['st_4'], 2),
        '_exit_i': int(exit_j),
    }


def _walk(p: _Prep, sigs: List[Dict], entry: str, rr: Optional[float], cache=None,
          break_days: int = DEFAULT_BREAK_DAYS, overlap: bool = DEFAULT_OVERLAP,
          gap: str = DEFAULT_GAP, buffer_pct: float = DEFAULT_BUFFER) -> List[Dict]:
    """Every signal's trade; with `overlap=False` one position at a time — a
    signal while a trade is open is ignored."""
    trades: List[Dict] = []
    busy_until = -1
    for sig in sigs:
        if not overlap and sig['i'] <= busy_until:
            continue
        key = (sig['i'], sig['side'], entry, break_days, rr, gap, buffer_pct)
        if cache is not None and key in cache:
            t = cache[key]
        else:
            t = _simulate(p, sig, entry, rr, break_days, gap, buffer_pct)
            if cache is not None:
                cache[key] = t
        if t is None:
            continue
        trades.append(t)
        busy_until = t['_exit_i']
    return trades


def run_symbol(df: pd.DataFrame, start: str, end: str, direction: str = 'both',
               tol_pct: float = DEFAULT_TOL, min_wick_pct: float = DEFAULT_WICK,
               entry: str = DEFAULT_ENTRY, rr: Optional[float] = None,
               break_days: int = DEFAULT_BREAK_DAYS, color: str = DEFAULT_COLOR,
               confirm_days: int = DEFAULT_CONFIRM_DAYS, overlap: bool = DEFAULT_OVERLAP,
               gap: str = DEFAULT_GAP, buffer_pct: float = DEFAULT_BUFFER) -> List[Dict]:
    """Trades for one symbol's daily bars (with ≥ WARMUP_DAYS before `start`).
    `pnl` is in the symbol's own points, positive = profit."""
    if df is None or len(df) < 30:
        return []
    df = df.sort_index()
    p = _Prep(df, end)
    trades = _walk(p, signals(df, start, end, direction, tol_pct, min_wick_pct, color, confirm_days),
                   entry, rr, break_days=break_days, overlap=overlap, gap=gap, buffer_pct=buffer_pct)
    trades.sort(key=lambda t: (t['entry_time'], t['direction']))
    for t in trades:
        t.pop('_exit_i', None)
    return trades


# ── Find Best Params ─────────────────────────────────────────────────────
# Every combo of the boxes below. A symbol's lines are computed once, its
# candidate days once at the loosest touch (largest tolerance, no wick), and
# each (signal, entry, target) trade once; a combo is then only a filter and
# the one-position walk — the same _walk the backtest runs, so a board row
# and the backtest of it agree trade for trade (a test holds this).
OPT_DIRECTION = ('both', 'buy', 'sell')
OPT_TOL = (0.0, 0.05, 0.1)          # a real touch: see scanner MAX_TOL
OPT_WICK = (0.0, 25.0, 40.0)
OPT_COLOR = COLORS
OPT_CONFIRM = CONFIRM_DAYS
# The break entry only (the page's one entry), at the level: break window ×
# buffer. Gap fills at the open are no longer swept (entry only at the level).
OPT_ENTRY = (('break', 1, 'skip'), ('break', 2, 'skip'))
OPT_BUFFER = BUFFERS
OPT_RR = (None, 1.0, 1.5, 2.0, 3.0)
OPT_OVERLAP = (False,)            # one trade per stock at a time — the rule


def _redundant(wick: float, color: str, confirm: int) -> bool:
    """With no wick floor and any colour every touch candle is its own
    signal, so a later confirmation day can never be used: the same trades."""
    return wick == 0 and color == 'any' and confirm > 0


OPT_COMBOS = (len(OPT_DIRECTION) * len(OPT_TOL) * len(OPT_ENTRY) * len(OPT_BUFFER) * len(OPT_RR)
              * len(OPT_OVERLAP)
              * sum(1 for w in OPT_WICK for c in OPT_COLOR for k in OPT_CONFIRM
                    if not _redundant(w, c, k)))
OPT_MIN_TRADES = 30
# The board keeps the best of each ranking, not all OPT_COMBOS rows.
OPT_BOARD_NET, OPT_BOARD_NET_DD = 300, 150
# …and the best by `bal_score` (low DD AND high net, the user's ask 2026-12-02),
# plus every ★ `frontier` row.
OPT_BOARD_BAL = 150


def rank_balance(rows: List[Dict]) -> List[Dict]:
    """Mark each row, in place, for "very low DD and max profit":

    * `bal_score` 0-100 — the LOWER of its net percentile (100 = most net ₹) and
      its drawdown percentile (100 = smallest max DD), among the rows that made
      money. 80 means top 20 % on BOTH; a big-net, big-DD row (or a tiny-DD,
      tiny-net one) scores low. A losing row is 0.
    * `frontier` — no other row has at least its net with at most its DD
      (one of the two strictly better): the best net you can get for that DD.

    Percentiles are within `rows`, so call it on the whole set the board is cut from."""
    win = [r for r in rows if (r.get('net_pnl_rupees') or 0) > 0]
    for r in rows:
        r['bal_score'], r['frontier'] = 0.0, False
    n = len(win)
    if not n:
        return rows

    def pct(vals, better_high):
        # Percentile of each value (ties share the best rank of their group).
        order = sorted(range(n), key=lambda i: vals[i], reverse=better_high)
        out, k = [0.0] * n, 0
        while k < n:
            j = k
            while j + 1 < n and vals[order[j + 1]] == vals[order[k]]:
                j += 1
            p = 100.0 if n == 1 else (1 - k / (n - 1)) * 100
            for m in range(k, j + 1):
                out[order[m]] = p
            k = j + 1
        return out

    pn = pct([r['net_pnl_rupees'] for r in win], True)
    pd_ = pct([r.get('max_drawdown_rupees') or 0.0 for r in win], False)
    for r, a, b in zip(win, pn, pd_):
        r['bal_score'] = round(min(a, b), 1)
    best = float('-inf')
    for r in sorted(win, key=lambda r: (r.get('max_drawdown_rupees') or 0.0, -r['net_pnl_rupees'])):
        if r['net_pnl_rupees'] > best:
            r['frontier'] = True
            best = r['net_pnl_rupees']
    return rows


def board(rows: List[Dict]) -> List[Dict]:
    """The board cut: best OPT_BOARD_NET by net, OPT_BOARD_NET_DD by net ÷ DD,
    OPT_BOARD_BAL by bal_score and every frontier row, listed by net ₹.
    `rows` must already carry rank_balance's marks."""
    keep, ids = [], set()

    def take(rs):
        for r in rs:
            if id(r) not in ids:
                ids.add(id(r))
                keep.append(r)

    take(sorted(rows, key=lambda r: r['net_pnl_rupees'], reverse=True)[:OPT_BOARD_NET])
    take(sorted(rows, key=lambda r: -(r['net_dd'] or -1e9))[:OPT_BOARD_NET_DD])
    take(sorted(rows, key=lambda r: (-r['bal_score'], -r['net_pnl_rupees']))[:OPT_BOARD_BAL])
    take(r for r in rows if r['frontier'])
    keep.sort(key=lambda r: r['net_pnl_rupees'], reverse=True)
    return keep


def sweep_symbol(df: pd.DataFrame, start: str, end: str) -> Dict[tuple, List[tuple]]:
    """{(direction, tol, wick, color, confirm, entry, break_days, gap, buffer, rr, overlap):
    [(entry_time, 'BUY'|'SELL', pnl points, entry price, exit price, exit_time), ...]}
    for one symbol, every combo — through the backtest's own _touches,
    _signals_from and _walk."""
    if df is None or len(df) < 30:
        return {}
    df = df.sort_index()
    p = _Prep(df, end)
    cache: Dict = {}
    out: Dict[tuple, List[tuple]] = {}
    for direction in OPT_DIRECTION:
        for tol in OPT_TOL:
            t = _touches(df, start, end, direction, tol)
            for wick in OPT_WICK:
                for color in OPT_COLOR:
                    for confirm in OPT_CONFIRM:
                        if _redundant(wick, color, confirm):
                            continue
                        sigs = _signals_from(t, df, wick, color, confirm)
                        for (entry, bdays, gap), buf in itertools.product(OPT_ENTRY, OPT_BUFFER):
                            for rr in OPT_RR:
                                for overlap in OPT_OVERLAP:
                                    trades = _walk(p, sigs, entry, rr, cache, bdays, overlap, gap, buf)
                                    trades.sort(key=lambda x: (x['entry_time'], x['direction']))
                                    out[(direction, tol, wick, color, confirm, entry, bdays, gap, buf, rr,
                                         overlap)] = [
                                        (x['entry_time'], x['direction'], x['pnl'], x['entry_price'],
                                         x['exit_price'], x['exit_time']) for x in trades]
    return out


# 10 since the night of 2026-11-30, with slots growing on booked profit (below).
DEFAULT_MAX_OPEN = 10
DEFAULT_COMPOUND = True


def cap_mask(entry_keys, exit_keys, sym_keys, max_open: int, nets=None,
             unit: Optional[float] = None, info: Optional[Dict] = None) -> np.ndarray:
    """Which trades are taken under the position cap, in the arrays' own order.
    Trades go in entry order, ties by `sym_keys`; a position frees its slot
    after its exit (an exit on day D still holds the slot at D's entries, which
    come before the 15:30 close).

    Fixed cap: `max_open` slots. Compounding (`nets` and `unit` given — the
    user's ask, the night of 2026-11-30): the account starts at `max_open` ×
    `unit` (10 × ₹10,000 = ₹1,00,000) and the slots are ⌊(start + net ₹ booked
    by trades already exited) ÷ unit⌋ — +₹10,000 booked → 11, a loss shrinks
    it. Each position stays `unit`. `info` gets start / end equity and the
    fewest / most slots seen."""
    import heapq
    n = len(entry_keys)
    keep = np.ones(n, dtype=bool)
    if not max_open or max_open <= 0 or n == 0:
        return keep
    compound = nets is not None and unit
    start = max_open * unit if compound else 0.0
    booked = 0.0
    lo = hi = max_open
    order = np.lexsort((np.asarray(sym_keys), np.asarray(entry_keys)))
    held: List[tuple] = []
    for i in order:
        e = entry_keys[i]
        while held and held[0][0] < e:
            booked += heapq.heappop(held)[1]
        slots = int((start + booked) // unit) if compound else max_open
        lo, hi = min(lo, slots), max(hi, slots)
        if len(held) < slots:
            heapq.heappush(held, (int(exit_keys[i]), float(nets[i]) if compound else 0.0))
        else:
            keep[i] = False
    if info is not None:
        while held:
            booked += heapq.heappop(held)[1]
        info.update({'start_equity': round(start, 2), 'end_equity': round(start + booked, 2),
                     'min_slots': lo, 'max_slots': hi,
                     'end_slots': int((start + booked) // unit) if compound else max_open})
    return keep


def apply_cap(trades: List[Dict], max_open: int, unit: Optional[float] = None,
              info: Optional[Dict] = None, net_key: str = 'pnl_rupees'):
    """(taken, skipped) for trade dicts carrying entry_time / exit_time /
    symbol (and `net_key` ₹ when compounding with `unit`)."""
    if not max_open or max_open <= 0:
        return list(trades), 0
    syms = sorted({t['symbol'] for t in trades})
    sid = {s: i for i, s in enumerate(syms)}
    mask = cap_mask([time_key(t['entry_time']) for t in trades],
                    [time_key(t['exit_time']) for t in trades],
                    [sid[t['symbol']] for t in trades], max_open,
                    nets=[t[net_key] for t in trades] if unit else None, unit=unit, info=info)
    taken = [t for t, k in zip(trades, mask) if k]
    return taken, len(trades) - len(taken)


def time_key(entry_time: str) -> int:
    """'YYYY-MM-DDTHH:MM…' → YYYYMMDDHHMM, so a combo's trades sort as numbers."""
    t = entry_time
    return int(t[0:4] + t[5:7] + t[8:10] + t[11:13] + t[14:16])


class ComboRows:
    """One combo's trades across the universe as typed buffers (entry / exit
    time keys, symbol id, net ₹, gross ₹), filled a symbol at a time. A sweep
    holds thousands of combos × thousands of trades: as Python tuples that was
    ~1 GB inside the live app; array.array has no per-object overhead."""
    __slots__ = ('_t', '_x', '_s', '_n', '_g')

    def __init__(self):
        self._t, self._x, self._s = array('q'), array('q'), array('i')
        self._n, self._g = array('d'), array('d')

    def add(self, times, nets, grosses, exits=None, sym=0):
        self._t.extend(times)
        self._n.extend(nets)
        self._g.extend(grosses)
        self._x.extend(exits if exits is not None else times)
        self._s.extend([sym] * len(times))

    def arrays(self, max_open: int = 0, unit: Optional[float] = None):
        def np_(a, dt):
            return np.frombuffer(a, dtype=dt) if len(a) else np.zeros(0, dt)
        t, n, g = np_(self._t, np.int64), np_(self._n, np.float64), np_(self._g, np.float64)
        if max_open and len(t):
            k = cap_mask(t, np_(self._x, np.int64), np_(self._s, np.int32), max_open,
                         nets=n if unit else None, unit=unit)
            t, n, g = t[k], n[k], g[k]
        return t, n, g


def _score_one(key, t, net, gross, recent_key: int, min_trades: int) -> Optional[Dict]:
    """thirty_min_fakeout_engine.summarize_trades' numbers, on arrays: a WIN is
    gross > 0, the ₹ figures are net, drawdown from a start of 0."""
    n = len(t)
    if n < min_trades:
        return None
    order = np.argsort(t, kind='stable')
    t, net, gross = t[order], net[order], gross[order]
    win = gross > 0
    gp, gl = float(net[win].sum()), abs(float(net[~win].sum()))
    pf = gp / gl if gl > 0 else (999.0 if gp > 0 else 0.0)
    cum = np.cumsum(net)
    dd = float(np.max(np.maximum.accumulate(np.maximum(cum, 0.0)) - cum)) if n else 0.0
    dd = round(max(dd, 0.0), 2)
    total = float(cum[-1])
    rec = t >= recent_key
    nrec = int(rec.sum())
    direction, tol, wick, color, confirm, entry, bdays, gap, buf, rr, overlap = key
    return {
        'direction': direction, 'tol_pct': tol, 'min_wick_pct': wick, 'color': color,
        'confirm_days': confirm, 'entry': entry, 'break_days': bdays, 'gap': gap,
        'buffer_pct': buf, 'overlap': overlap, 'rr': rr if rr else 'none',
        'total_trades': n, 'wins': int(win.sum()),
        'win_rate': round(int(win.sum()) / n * 100, 1),
        'gross_pnl_rupees': round(float(gross.sum()), 2),
        'net_pnl_rupees': round(total, 2),
        'avg_pnl_rupees': round(total / n, 2),
        'profit_factor_rupees': round(pf, 2),
        'max_drawdown_rupees': dd,
        'net_dd': round(total / dd, 2) if dd > 0 else None,
        'recent_trades': nrec,
        'recent_net_rupees': round(float(net[rec].sum()), 2),
        'recent_win_rate': round(float((gross[rec] > 0).sum()) / nrec * 100, 1) if nrec else None,
    }


def score_arrays(per_combo: Dict[tuple, 'ComboRows'], recent_from: str,
                 min_trades: int = OPT_MIN_TRADES, max_open: int = 0,
                 unit: Optional[float] = None, trim: bool = True) -> List[Dict]:
    """Rank every combo; keep the board's cut (`board`), listed by net ₹.
    `trim=False` returns every scored combo, marked and by net, for a caller
    that merges several sweeps and cuts the board itself."""
    recent_key = int(recent_from.replace('-', '')) * 10000
    results = []
    for key, rows in per_combo.items():
        r = _score_one(key, *rows.arrays(max_open, unit), recent_key, min_trades)
        if r is not None:
            results.append(r)
    rank_balance(results)
    if not trim:
        return sorted(results, key=lambda r: r['net_pnl_rupees'], reverse=True)
    return board(results)


def score_combos(per_combo: Dict[tuple, List[tuple]], recent_from: str,
                 min_trades: int = OPT_MIN_TRADES) -> List[Dict]:
    """score_arrays for (entry_time, side, net ₹, gross ₹, …) tuples (no cap)."""
    packed = {}
    for key, rows in per_combo.items():
        c = ComboRows()
        c.add([time_key(r[0]) for r in rows], [r[2] for r in rows], [r[3] for r in rows])
        packed[key] = c
    return score_arrays(packed, recent_from, min_trades)


def row_key(r: Dict) -> tuple:
    """A board row back to its sweep key."""
    return (r['direction'], r['tol_pct'], r['min_wick_pct'], r['color'], r['confirm_days'],
            r['entry'], r['break_days'], r['gap'], r['buffer_pct'],
            None if r['rr'] == 'none' else r['rr'], r['overlap'])


def trades_for(df: pd.DataFrame, start: str, end: str, keys) -> Dict[tuple, List[Dict]]:
    """Each sweep key's trades for one symbol — the trades sweep_symbol scored,
    for the board rows that carry their book to the 🧩 Combined popup."""
    if df is None or len(df) < 30:
        return {}
    df = df.sort_index()
    p = _Prep(df, end)
    cache: Dict = {}
    touches: Dict = {}
    sigcache: Dict = {}
    out = {}
    for key in keys:
        direction, tol, wick, color, confirm, entry, bdays, gap, buf, rr, overlap = key
        tk = (direction, tol)
        if tk not in touches:
            touches[tk] = _touches(df, start, end, direction, tol)
        sk = (direction, tol, wick, color, confirm)
        if sk not in sigcache:
            sigcache[sk] = _signals_from(touches[tk], df, wick, color, confirm)
        trades = _walk(p, sigcache[sk], entry, rr, cache, bdays, overlap, gap, buf)
        out[key] = sorted(trades, key=lambda x: (x['entry_time'], x['direction']))
    return out


# ── Intraday (3 / 5 / 15-minute candles, the user's ask the night of 2026-11-30) ──
# The same rule on an index's N-minute candles (09:15-anchored, built from the
# stored 1-minute bars): touch → signal candle → a later candle of the SAME
# session breaks it by the buffer, filled at the level at the 1-minute bar the
# index crossed it (`intrabar_entry`, so the option leg is read at that minute);
# out on a candle CLOSE beyond the (10, 4) line, the entry candle closing beyond
# any line (`Invalid (same day)`), the R:R target (from the candle after the
# entry candle, at the minute it is touched), or 15:15. No break can enter from
# `entry_end` (15:00) on; one trade at a time. The ₹ is the ≈₹250 CE (BUY) /
# PE (SELL) — st_bb_rsi_engine.attach_option_legs, as ST Touch Break.
INTRADAY_INTERVALS = {'3minute': 3, '5minute': 5, '15minute': 15}
ENTRY_END, SQUARE_OFF = '15:00', '15:15'

# The backtest's Square-off box (2026-12-04, the user: "increase the win % and net, then
# decrease Max DD" on the BANKNIFTY 3m board). Entries stop at the square-off too, so no
# trade is opened only to be closed at the next candle. BANKNIFTY 3m, the board's top row
# (2020-01-01 → 2026-12-04, cache-priced ≈₹500, 1 lot, VWAP + ADX 20): 15:15 = 1,695 trades,
# 38.3 % win, ₹3.93 L, DD ₹64.8 k; 14:15 = 1,487, 42.9 %, ₹4.41 L, DD ₹40.7 k, both halves
# up and every year positive (14:00-14:30 read alike; rows #5 / #11 the same). On NIFTY 3m
# (spec 61) and SENSEX 5m win % rises but net falls, so it is per index: the page sets
# 14:15 for BANKNIFTY, 15:15 elsewhere. The live algos keep 15:15.
SQUARE_OFF_CHOICES = ('14:00', '14:15', '14:30', '14:45', '15:00', '15:15')
BANKNIFTY_SQUARE_OFF = '14:15'


# Trend filters on the intraday signal candle (2026-12-03). The board's losses are
# chop days: every rupee of the NIFTY 3m row (2020-26) came from trades held to
# 15:15 while 1,903 ST-stop exits lost ₹22 L, and the whole ₹1.19 L drawdown was
# Mar–Nov 2022. A BUY only above the session VWAP (SELL below) and ADX(14) of the
# candles above `min_adx` kept: DD ₹1.19 L → ₹40 k, net ₹6.96 L → ₹7.50 L, win
# 39.7 → 42.9 %, in both halves (2020 – Jun 2023 / Jul 2023 – 2026); ADX 18 / 20 / 22
# all alike. A daily loss cap on top added nothing. Off in the engine's defaults.
DEFAULT_MIN_ADX = 20.0
ADX_PERIOD = 14


def adx(high, low, close, n: int = ADX_PERIOD) -> np.ndarray:
    """Wilder's ADX (RMA smoothing, as TradingView's `ta.dmi`)."""
    high, low, close = (np.asarray(x, float) for x in (high, low, close))
    up = np.diff(high, prepend=high[0])
    dn = -np.diff(low, prepend=low[0])
    pdm = np.where((up > dn) & (up > 0), up, 0.0)
    ndm = np.where((dn > up) & (dn > 0), dn, 0.0)
    prev = np.concatenate(([close[0]], close[:-1]))
    tr = np.maximum(high - low, np.maximum(np.abs(high - prev), np.abs(low - prev)))
    rma = lambda x: pd.Series(x).ewm(alpha=1.0 / n, adjust=False).mean().to_numpy()
    atr = rma(tr)
    with np.errstate(divide='ignore', invalid='ignore'):
        pdi = 100 * rma(pdm) / atr
        ndi = 100 * rma(ndm) / atr
        dx = np.nan_to_num(100 * np.abs(pdi - ndi) / (pdi + ndi))
    return rma(dx)


def session_vwap(bars: pd.DataFrame) -> np.ndarray:
    """The session's running average typical price at each candle's close — a VWAP
    with every candle weighing the same. Index volume is not usable: the NIFTY store
    carries 0 through 2024 and only some minutes from 2025 (mixed sources), and a
    weighted mean over that would move with which feed filled the day."""
    day = bars.index.normalize()
    tp = (bars['high'] + bars['low'] + bars['close']) / 3
    return (tp.groupby(day).cumsum() / tp.groupby(day).cumcount().add(1)).to_numpy()


def trend_arrays(bars: pd.DataFrame, vwap_side: bool, min_adx: float):
    """(vwap or None, adx or None): what trend_filter reads, computed once per series."""
    return (session_vwap(bars) if vwap_side else None,
            adx(bars['high'], bars['low'], bars['close']) if min_adx else None)


def trend_filter(bars: pd.DataFrame, sigs: List[Dict], vwap_side: bool = False,
                 min_adx: float = 0.0, arrays=None) -> List[Dict]:
    """The signals whose candle closed on the trade's side of the session VWAP
    (`vwap_side`) and with ADX(14) above `min_adx` (0 = off)."""
    if not sigs or (not vwap_side and not min_adx):
        return sigs
    vw, ax = arrays if arrays is not None else trend_arrays(bars, vwap_side, min_adx)
    out = []
    for s in sigs:
        i = s['i']
        if vw is not None and ((s['close'] > vw[i]) != (s['side'] == 'up')):
            continue
        if ax is not None and not ax[i] > min_adx:
            continue
        out.append(s)
    return out


def _hm(ts) -> str:
    return ts.strftime('%H:%M')


def _first_minute(minutes: pd.DataFrame, start, bar_minutes: int, test) -> Optional[pd.Timestamp]:
    """The first 1-minute bar inside [start, start + bar_minutes) passing `test`."""
    if minutes is None:
        return None
    w = minutes.loc[start: start + pd.Timedelta(minutes=bar_minutes) - pd.Timedelta(seconds=1)]
    for ts, row in w.iterrows():
        if test(row):
            return ts
    return None


class _IntradayPrep:
    """One intraday series' arrays, shared by every combo of a sweep."""

    def __init__(self, bars: pd.DataFrame, minutes: Optional[pd.DataFrame], bar_minutes: int):
        self.bars = bars
        self.lines, self.dirs, _sh = _lines(bars)
        self.far = self.lines[2]
        self.o, self.h, self.l, self.c = (bars[k].to_numpy(float) for k in ('open', 'high', 'low', 'close'))
        self.idx = bars.index
        self.n = len(bars)
        self.minutes = minutes
        self.bar_minutes = bar_minutes
        self.step = pd.Timedelta(minutes=bar_minutes)
        self.hm = [ts.strftime('%H:%M') for ts in self.idx]
        self.day = [ts.date() for ts in self.idx]

    def beyond_any(self, k, long):
        want = 1 if long else -1
        if (self.dirs[:, k] != want).any():
            return True
        c = self.c[k]
        return bool(c < self.lines[:, k].max()) if long else bool(c > self.lines[:, k].min())


def _sim_intraday(p: '_IntradayPrep', sig: Dict, break_days: int, buffer_pct: float, gap: str,
                  rr: Optional[float], entry_end: str = ENTRY_END,
                  square_off: str = SQUARE_OFF) -> Optional[Dict]:
    """One signal's intraday trade (see run_intraday), or None; `_exit_i` is
    the candle it closes on."""
    o, h, l, c, far, idx, n = p.o, p.h, p.l, p.c, p.far, p.idx, p.n
    i = sig['i']
    long = sig['side'] == 'up'
    day = p.day[i]
    b = buffer_pct / 100.0
    level = sig['high'] * (1 + b) if long else sig['low'] * (1 - b)
    k = entry_ts = px = None
    gapped = False
    for j in range(i + 1, min(i + break_days, n - 1) + 1):
        if p.day[j] != day or p.hm[j] >= entry_end:
            break
        crossed = h[j] > level if long else l[j] < level
        if crossed:
            gapped = o[j] > level if long else o[j] < level
            if gapped and gap == 'skip':
                break
            k = j
            px = o[j] if gapped else level
            entry_ts = idx[j] if gapped else (_first_minute(
                p.minutes, idx[j], p.bar_minutes,
                (lambda r: r['high'] > level) if long else (lambda r: r['low'] < level)) or idx[j])
            break
        if (long and c[j] < far[j]) or (not long and c[j] > far[j]):
            break
    if k is None:
        return None
    risk = (px - far[i]) if long else (far[i] - px)
    target = (px + rr * risk if long else px - rr * risk) if (rr and risk > 0) else None
    exit_k = exit_px = reason = exit_ts = None
    intrabar_exit = False
    if p.beyond_any(k, long):
        exit_k, exit_px, reason = k, c[k], 'Invalid (same day)'
    m = k
    while exit_k is None:
        end_ts = idx[m] + p.step
        if target is not None and m > k and ((h[m] >= target) if long else (l[m] <= target)):
            gapped = o[m] >= target if long else o[m] <= target
            exit_k, exit_px, reason = m, (o[m] if gapped else target), 'Target'
            if not gapped:
                exit_ts = _first_minute(p.minutes, idx[m], p.bar_minutes,
                                        (lambda r: r['high'] >= target) if long else (lambda r: r['low'] <= target))
                intrabar_exit = exit_ts is not None
            else:
                exit_ts = idx[m]
                intrabar_exit = True
            break
        if (long and c[m] < far[m]) or (not long and c[m] > far[m]):
            exit_k, exit_px, reason = m, c[m], 'ST stop'
            break
        last_of_day = m + 1 >= n or p.day[m + 1] != day
        if end_ts.strftime('%H:%M') >= square_off or last_of_day:
            exit_k, exit_px, reason = m, c[m], f'Square-off {square_off}'
            break
        m += 1
    if exit_ts is None:
        exit_ts = idx[exit_k] + p.step
        if exit_ts.strftime('%H:%M') > square_off:
            exit_ts = pd.Timestamp(f'{day} {square_off}:00')
    pnl = (exit_px - px) if long else (px - exit_px)
    return {
        'signal_date': idx[i].strftime('%Y-%m-%d %H:%M'),
        'touch_date': sig['touch_date'],
        'signal_high': round(sig['high'], 2), 'signal_low': round(sig['low'], 2),
        'entry_time': entry_ts.strftime('%Y-%m-%d %H:%M:%S'),
        'exit_time': exit_ts.strftime('%Y-%m-%d %H:%M:%S'),
        'direction': 'BUY' if long else 'SELL', 'type': 'Long' if long else 'Short',
        'entry_price': round(px, 2), 'exit_price': round(exit_px, 2), 'level': round(px, 2),
        'sl_price': round(far[i], 2),
        'target_price': round(target, 2) if target is not None else None,
        'pnl': round(pnl, 2), 'pnl_pct': round(pnl / px * 100, 2) if px else 0.0,
        'result': 'WIN' if pnl > 0 else ('LOSS' if pnl < 0 else 'SCRATCH'),
        'exit_reason': reason, 'days_held': 0,
        # Filled at the level is a fill inside a minute, even the candle's FIRST minute. Until 2026-12-14 this was
        # `entry_ts != idx[k]`, so a break in that minute read as a close entry and its option was priced on the minute
        # before, ahead of the break: BANKNIFTY #29 that morning took 63600 PE at 514.5 where live bought 63500 at 500.
        'intrabar_entry': not gapped, 'intrabar_exit': intrabar_exit,
        'touched': sig['touched'], 'wick_pct': sig['wick_pct'],
        'st_3': round(sig['st_3'], 2), 'st_3_5': round(sig['st_3_5'], 2), 'st_4': round(sig['st_4'], 2),
        '_exit_i': int(exit_k),
    }


def _walk_intraday(p: '_IntradayPrep', sigs: List[Dict], break_days: int, buffer_pct: float, gap: str,
                   rr: Optional[float], cache: Optional[Dict] = None,
                   excluded: Optional[List[Dict]] = None, square_off: str = SQUARE_OFF,
                   entry_end: str = ENTRY_END) -> List[Dict]:
    """One trade at a time over `sigs` (cached per signal + break + buffer + target). A trade
    entering inside an RBI-day window (Backtest/event_blackout_filter.py) is not taken and does
    not hold the slot — as live, which skips it and stays free for the next; it goes to
    `excluded` when given."""
    from trading_app.Backtest.event_blackout_filter import event_for, reason
    trades: List[Dict] = []
    busy_until = -1
    for sig in sigs:
        if sig['i'] <= busy_until:
            continue
        key = (sig['i'], sig['side'], break_days, buffer_pct, gap, rr, square_off, entry_end)
        if cache is not None and key in cache:
            t = cache[key]
        else:
            t = _sim_intraday(p, sig, break_days, buffer_pct, gap, rr, entry_end, square_off)
            if cache is not None:
                cache[key] = t
        if t is None:
            continue
        ev = event_for(t['entry_time'])
        if ev is not None:
            if excluded is not None:
                x = dict(t, event_blackout=reason(ev))
                x.pop('_exit_i', None)
                excluded.append(x)
            continue
        trades.append(t)
        busy_until = t['_exit_i']
    return trades


def run_intraday(bars: pd.DataFrame, minutes: Optional[pd.DataFrame], start: str, end: str,
                 bar_minutes: int, direction: str = 'both', tol_pct: float = DEFAULT_TOL,
                 min_wick_pct: float = DEFAULT_WICK, color: str = DEFAULT_COLOR,
                 confirm_days: int = DEFAULT_CONFIRM_DAYS, break_days: int = DEFAULT_BREAK_DAYS,
                 buffer_pct: float = DEFAULT_BUFFER, gap: str = DEFAULT_GAP,
                 rr: Optional[float] = None, entry_end: str = ENTRY_END,
                 square_off: str = SQUARE_OFF, vwap_side: bool = False,
                 min_adx: float = 0.0, excluded: Optional[List[Dict]] = None) -> List[Dict]:
    """Index-point trades on intraday candles (`bars` indexed by candle start).
    `confirm_days` / `break_days` count CANDLES here; `vwap_side` / `min_adx`
    are trend_filter's. No entry at or after the earlier of `entry_end` and `square_off`."""
    if bars is None or len(bars) < 30:
        return []
    bars = bars.sort_index()
    p = _IntradayPrep(bars, minutes, bar_minutes)
    sigs = trend_filter(bars, signals(bars, start, end, direction, tol_pct, min_wick_pct, color,
                                      confirm_days), vwap_side, min_adx)
    out = []
    for t in _walk_intraday(p, sigs, break_days, buffer_pct, gap, rr, excluded=excluded,
                            square_off=square_off, entry_end=min(entry_end, square_off)):
        t = dict(t)
        t.pop('_exit_i', None)
        out.append(t)
    return out


# Find Best Params on intraday candles: the daily grid with buffers sized for
# minutes (0.5 % is ~130 NIFTY points) and both sides kept (NIFTY earns on both).
IOPT_BUFFER = (0.0, 0.02, 0.05, 0.1)
IOPT_ENTRY = (('break', 1, 'skip'), ('break', 2, 'skip'))


def sweep_intraday(bars: pd.DataFrame, minutes: Optional[pd.DataFrame], start: str, end: str,
                   bar_minutes: int, progress=None, vwap_side: bool = False, min_adx: float = 0.0,
                   square_off: str = SQUARE_OFF):
    """(trade table, {key: array of table ids}) for every intraday combo. A trade
    shared by many combos is one table entry, so it is priced on the option once."""
    bars = bars.sort_index()
    p = _IntradayPrep(bars, minutes, bar_minutes)
    cache: Dict = {}
    table: List[Dict] = []
    tid: Dict[int, int] = {}
    combos: Dict[tuple, array] = {}
    plan = [(d, tol, w, col, conf) for d in OPT_DIRECTION for tol in OPT_TOL for w in OPT_WICK
            for col in OPT_COLOR for conf in OPT_CONFIRM if not _redundant(w, col, conf)]
    touches: Dict = {}
    arrays = trend_arrays(bars, vwap_side, min_adx)
    for n_done, (direction, tol, wick, color, confirm) in enumerate(plan, 1):
        if (direction, tol) not in touches:
            touches[(direction, tol)] = _touches(bars, start, end, direction, tol)
        sigs = trend_filter(bars, _signals_from(touches[(direction, tol)], bars, wick, color, confirm),
                            vwap_side, min_adx, arrays)
        for (entry, bdays, gap), buf in itertools.product(IOPT_ENTRY, IOPT_BUFFER):
            for rr in OPT_RR:
                ids = array('i')
                for t in _walk_intraday(p, sigs, bdays, buf, gap, rr, cache, square_off=square_off,
                                        entry_end=min(ENTRY_END, square_off)):
                    k = id(t)
                    if k not in tid:
                        tid[k] = len(table)
                        table.append(t)
                    ids.append(tid[k])
                combos[(direction, tol, wick, color, confirm, entry, bdays, gap, buf, rr, False)] = ids
        if progress:
            progress(n_done, len(plan))
    return table, combos


IOPT_COMBOS = (len(OPT_DIRECTION) * len(OPT_TOL) * len(IOPT_ENTRY) * len(IOPT_BUFFER) * len(OPT_RR)
               * sum(1 for w in OPT_WICK for c in OPT_COLOR for k in OPT_CONFIRM if not _redundant(w, c, k)))
