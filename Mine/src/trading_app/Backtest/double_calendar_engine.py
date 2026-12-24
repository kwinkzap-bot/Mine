"""NIFTY Monthly Double Calendar — a put calendar and a call diagonal, held for weeks.

The rule (added 2026-12-24) is The Option School's video "Can This Nifty Setup Deliver Steady Monthly Income?"
(youtube FHXnbL04CJc). It walks one trade, 1-19 October 2026, on a simulator; `tests/test_double_calendar_engine.py`
holds this engine to that trade's prices, breakevens and P&L.

* **Entry** — the first session of the month at 09:30 (`entry_day='after_expiry'`: the session after the monthly expiry).
* **Legs**, all the same lots (5), strikes on the 100-step:
      SELL this month's CE near `call_delta` (0.38)      SELL this month's PE near `put_delta` (0.30)
      BUY  next month's CE `call_shift` (100) ABOVE the sold CE      BUY next month's PE at the sold PE's strike
  He says "38 delta" and "almost similar" for the put, but the put he sells is a 0.29 delta: hence two numbers.
* **Breakevens** — the position's P&L at the sold expiry, the bought month priced by Black-Scholes at its own implied
  volatility (r 6.5 %, which gives his simulator's 21,984 / 23,244 to the point). Read at the entry and again after each
  change to the position, what is already booked included.
* **Partial booking** — profit ≥ `partial_pct` (4 %) of capital, once: close `partial_lots_pct` (40 %, his 2 of 5) of each leg.
* **Decay** — a sold option at or under `decay_px` (₹20) can earn no more while the bought one can still lose. `roll`
  (what he does): buy it back and sell the strike `roll_pts` (200) nearer the market, `max_rolls` (1) times a side; when
  that is used up or not possible the side is squared off ("we prefer squaring off that side"). `close` | `none`.
* **Breakeven crossed** (`on_breach`) — `exit`: out at once. `hold`: nothing. **This is this engine's reading, not his rule**:
  he calls the breakevens "adjustment points", none is touched in his month, and what to do "is in our course". His one
  hint, moving the bought CE back to the sold strike, was tried and dropped: by the time the upper breakeven is crossed
  the swap costs what it would bring, so the breakeven hardly moves.
* **Target** — profit ≥ `target_pct` (6 %, his ₹30,000 on ₹5 L) of capital. `stop_pct` is not in the video: 0 = off.
* **Time** — else out at `exit_hm`, `exit_sessions_before_expiry` sessions before the sold expiry: 1 by default (the user, 2026-12-24;
  the video holds to the expiry day, 0, which needs about three times the margin — see Capital).

**Entry filters** (2026-12-24, the user: more profit, less drawdown; not in the video). A month is left out when
* `min_iv_ratio`: this month's volatility ÷ next month's, read from the trade's own four options at the entry, is under it.
  The trade sells the first and buys the second, so it should not sell the cheaper one.
* `min_vix`: India VIX is under it at the entry (little premium to collect). A day without a VIX figure (before 2020) passes.
Off (0) here; the page and its route use PAGE_DEFAULTS. Chosen on 2022-26, where they lift nearly every setting; the ratio
then held on 2019-21, untouched until then (VIX was rarely under 13 there, so that one is less proven). Tried and no help: stops of 2-4 %, profit locks, time stops, leaving before the breakeven.

`check` = how often the rules are read: `daily`, once a session at the entry time, as the video steps; `5m`, every 5-minute close.

**Capital** — `held` / `locked`: the money the broker holds back, by TODAY'S rules at each month's own NIFTY (nobody keeps
old margins). Fitted on Zerodha's margin calculator, 2026-12-24: a sold option's exposure is 2 % of its contract value, the
hedged position's risk 0.7-1.2 % of one lot's, and the net premium paid is on top (~₹1 L a lot at NIFTY 25,320; the video's
simulator shows ₹4.2 L for 5 lots, this reads ₹4.5 L). **On the sold month's expiry day the bought month no longer counts as a
hedge**: 4 % a sold option + 7-10 % risk, about three times as much (measured on SENSEX's expiry that day).

Bars are 5-MINUTE (ICICI Breeze). A price "at" a time is the close of the bar that has FINISHED by then (09:25 bar for
09:30), and every fill is a close, less `slippage` points. The module is pure: callers hand in the bars.
"""
from __future__ import annotations

import itertools
import math
from datetime import date, timedelta
from typing import Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

from trading_app.Backtest.call_ratio_engine import _at, contract_expiry, exit_day
from trading_app.Backtest.second_candle_engine import _bs_delta, _bs_price

RATE = 0.065
BAR = pd.Timedelta(minutes=5)
MAX_STALE = pd.Timedelta(minutes=30)      # a far-month strike can miss a few bars; older than this is not a price
MAX_STRIKE_STEPS = 25
# Of one lot's contract value (NIFTY × lot size), the high end of what the calculator answered: (each sold option, the risk)
MARGIN, MARGIN_EXPIRY_DAY = (0.02, 0.012), (0.04, 0.10)

ENTRY_DAYS = ('first_session', 'after_expiry')
CHECKS = ('daily', '5m')
DECAY_ACTIONS = ('roll', 'close', 'none')
BREACH_ACTIONS = ('exit', 'hold')

DEFAULTS = {
    'entry_day': 'first_session', 'entry_hm': (9, 30), 'exit_hm': (15, 15),
    'call_delta': 0.38, 'put_delta': 0.30, 'call_shift': 100, 'strike_step': 100,
    'partial_pct': 4.0, 'partial_lots_pct': 40.0, 'target_pct': 6.0, 'stop_pct': 0.0,
    'decay_px': 20.0, 'decay_action': 'roll', 'roll_pts': 200, 'max_rolls': 1,
    'on_breach': 'exit', 'exit_sessions_before_expiry': 1, 'check': 'daily', 'slippage': 0.0,
    'min_iv_ratio': 0.0, 'min_vix': 0.0,
}
PAGE_FILTERS = {'min_iv_ratio': 0.98, 'min_vix': 13.0}
# What the page and its route start with (the user, 2026-12-24): of the leaders of 2022-26, one of the few that also earned in
# 2020-21. DEFAULTS stays the video's trade.
PAGE_DEFAULTS = {**DEFAULTS, 'call_delta': 0.38, 'put_delta': 0.20, 'call_shift': 0, 'check': '5m', 'on_breach': 'hold',
                 'decay_action': 'none', 'partial_pct': 0.0, 'target_pct': 4.0, **PAGE_FILTERS}
LEG_LABEL = {'sc': 'Sell CE', 'sp': 'Sell PE', 'bc': 'Buy CE', 'bp': 'Buy PE'}
SIDE = {'sc': -1, 'sp': -1, 'bc': 1, 'bp': 1}
RIGHT = {'sc': 'CE', 'sp': 'PE', 'bc': 'CE', 'bp': 'PE'}

FrameFor = Callable[[date, int, str], Optional[pd.DataFrame]]


# ── calendar ─────────────────────────────────────────────────────────────────

def entry_days(sessions: Sequence[date], start: date, end: date, rule: str = 'first_session') -> List[date]:
    """One entry session a month inside [start, end]."""
    from trading_app.service.expiry_calendar import _month_expiry, expiry_weekday_for
    trading = sorted(set(sessions))
    out: List[date] = []
    month = start.replace(day=1)
    while month <= end:
        nxt = (month + timedelta(days=32)).replace(day=1)
        # `after_expiry` may open on the 1st of the next month (an expiry on the 31st): the first session after it, wherever it is
        floor = month if rule == 'first_session' else _month_expiry(month, expiry_weekday_for) + timedelta(days=1)
        pick = next((d for d in trading if d >= floor), None)
        if pick is not None and start <= pick <= end and (pick - floor).days <= 6 and pick not in out:
            out.append(pick)
        month = nxt
    return out


def full_sessions(spot5: pd.Series, entry_hm=(9, 30)) -> List[date]:
    """The sessions trading at the entry time: a Muhurat evening (1 Nov 2024, a first of the month) is not one."""
    idx = spot5.index + BAR
    return sorted(set(idx[(idx.hour == entry_hm[0]) & (idx.minute == entry_hm[1])].date))


def expiries_for(entry: date, sessions: Sequence[date], listed: Sequence[date] = ()) -> Tuple[Optional[date], Optional[date]]:
    """(the month sold, the month bought)."""
    near = contract_expiry(entry, sessions, 14, listed)
    return near, (contract_expiry(near, sessions, 14, listed) if near else None)


def _last_day(near: date, sessions: Sequence[date], n_before: int, spot5: pd.Series, exit_hm) -> date:
    """The session `n_before` ahead of the sold expiry. Once that expiry has traded, only days that did trade at the exit
    time are counted: exit_day takes a holiday just before it for one (25 Dec 2019, 27 Aug 2025), and nothing closes then."""
    if n_before > 0 and len(spot5) and spot5.index[-1].date() >= near:
        days = [d for d in full_sessions(spot5[pd.Timestamp(near - timedelta(days=45)):pd.Timestamp(near)], exit_hm) if d < near]
        if len(days) >= n_before:
            return days[-n_before]
    return exit_day(near, sessions, n_before)


def far_window(near: date) -> Tuple[date, date]:
    """The range the BOUGHT month is fetched over: from the expiry before the sold one to the sold one, when the trade
    ends. The shared contract_window starts too late for it (10 days before `near`)."""
    from trading_app.service.expiry_calendar import _month_expiry, expiry_weekday_for
    return _month_expiry(near.replace(day=1) - timedelta(days=1), expiry_weekday_for), near


# ── pricing ──────────────────────────────────────────────────────────────────

def _years(ts: pd.Timestamp, expiry: date) -> float:
    return max((_at(expiry, (15, 30)) - ts).total_seconds(), 0.0) / (365 * 86400)


def implied_vol(right: str, px: float, spot: float, strike: float, t: float) -> float:
    flag, lo, hi = right[0].lower(), 0.01, 3.0
    for _ in range(50):
        mid = (lo + hi) / 2
        if _bs_price(flag, spot, strike, t, RATE, mid) < px:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def iv_ratio(ivs: Dict[str, float]) -> float:
    """The volatility sold ÷ the volatility bought, over the four legs."""
    return (ivs['sc'] + ivs['sp']) / (ivs['bc'] + ivs['bp'])


def left_out(ratio: Optional[float], vix: Optional[float], min_iv_ratio: float, min_vix: float) -> bool:
    """Do the entry filters skip this month? A figure nobody has never skips one."""
    return bool((min_vix and vix is not None and vix < min_vix) or
                (min_iv_ratio and ratio is not None and ratio < min_iv_ratio))


def price_at(frame: Optional[pd.DataFrame], ts: pd.Timestamp) -> Optional[float]:
    """The close of the last bar finished by `ts`, from the same session and at most MAX_STALE old."""
    if frame is None or frame.empty:
        return None
    pos = int(frame.index.searchsorted(ts - BAR, side='right')) - 1
    if pos < 0:
        return None
    done = frame.index[pos] + BAR
    return float(frame['close'].iloc[pos]) if done.date() == ts.date() and ts - done <= MAX_STALE else None


def pick_strike(right: str, target: float, spot: float, ts: pd.Timestamp, expiry: date,
                price: Callable[[int], Optional[float]], step: int = 100) -> Optional[Dict]:
    """The strike whose own delta (from its own premium) is nearest `target`: the at-the-money volatility says where to
    look, then it moves a strike at a time until the target lies between two neighbours. None when they do not trade."""
    out, flag, t = (1 if right == 'CE' else -1), right[0].lower(), _years(ts, expiry)
    seen: Dict[int, Optional[Dict]] = {}

    def read(strike: int) -> Optional[Dict]:
        if strike not in seen:
            px = price(strike)
            iv = implied_vol(right, px, spot, strike, t) if px else 0.0
            seen[strike] = {'strike': strike, 'px': px, 'iv': iv,
                            'delta': abs(_bs_delta(flag, spot, strike, t, RATE, iv))} if px else None
        return seen[strike]
    money = int(round(spot / step) * step)
    at = read(money) or read(money + out * step)
    if at is None:
        return None
    strike = money
    while abs(_bs_delta(flag, spot, strike, t, RATE, at['iv'])) > target and abs(strike - money) < MAX_STRIKE_STEPS * step:
        strike += out * step
    here = read(strike)
    for _ in range(MAX_STRIKE_STEPS):
        if here is None:
            return None
        way = out if here['delta'] > target else -out
        beside = read(strike + way * step)
        if beside is None:
            return None
        if (beside['delta'] > target) != (here['delta'] > target):
            return min(here, beside, key=lambda q: abs(q['delta'] - target))
        strike, here = strike + way * step, beside
    return None


def _bs_curve(right: str, x: np.ndarray, k: float, t: float, sigma: float) -> np.ndarray:
    """_bs_price over an array of spots."""
    if t <= 0 or sigma <= 0:
        return np.maximum(x - k, 0.0) if right == 'CE' else np.maximum(k - x, 0.0)
    vt = sigma * math.sqrt(t)
    d1 = (np.log(x / k) + (RATE + 0.5 * sigma * sigma) * t) / vt
    n1, n2 = (0.5 * (1.0 + np.array([math.erf(v) for v in (d / math.sqrt(2.0)).tolist()])) for d in (d1, d1 - vt))
    call = x * n1 - k * math.exp(-RATE * t) * n2
    return call if right == 'CE' else call - x + k * math.exp(-RATE * t)


def breakevens(legs: List[Dict], booked: float, spot: float, ts: pd.Timestamp, near: date, far: date) -> Optional[Dict]:
    """{'low', 'high', 'max'} of the ₹ P&L at the sold expiry, `booked` ₹ included; None when no price makes money.
    `legs`: role, strike, entry, mark, qty (units still open)."""
    grid = np.arange(np.floor(spot * 0.8 / 5) * 5, spot * 1.2, 5.0)
    pnl = np.full(len(grid), float(booked))
    t_left = max((far - near).days, 0) / 365.0
    for g in legs:
        k, right = g['strike'], RIGHT[g['role']]
        if g['role'] in ('sc', 'sp'):
            value = np.maximum(grid - k, 0.0) if right == 'CE' else np.maximum(k - grid, 0.0)
        else:
            iv = implied_vol(right, g['mark'], spot, k, _years(ts, far))
            value = _bs_curve(right, grid, k, t_left, iv)
        pnl += SIDE[g['role']] * (value - g['entry']) * g['qty']
    pos = np.flatnonzero(pnl > 0)
    if not len(pos):
        return None

    def root(i, j):         # between grid[i] (≤ 0) and grid[j] (> 0)
        return float(grid[i] + (grid[j] - grid[i]) * (0 - pnl[i]) / (pnl[j] - pnl[i]))
    a, b = int(pos[0]), int(pos[-1])
    return {'low': root(a - 1, a) if a > 0 else float('-inf'),
            'high': root(b + 1, b) if b < len(grid) - 1 else float('inf'), 'max': float(pnl.max())}


# ── one month ────────────────────────────────────────────────────────────────

class _Position:
    """The open legs, what is booked, and the log of everything done."""

    def __init__(self, near: date, far: date, frame_for: FrameFor, grid: pd.DatetimeIndex, lot: int, slippage: float):
        self.near, self.far, self.frame_for, self.grid, self.lot, self.slip = near, far, frame_for, grid, lot, slippage
        self.legs: List[Dict] = []
        self.fills: List[Dict] = []         # one row per closed (part of a) leg
        self.booked, self.orders = 0.0, 0
        self._marks: Dict[tuple, Optional[np.ndarray]] = {}

    def copy(self) -> '_Position':
        """The same position to take another way; the contracts already read are shared, the log starts empty."""
        new = _Position(self.near, self.far, self.frame_for, self.grid, self.lot, self.slip)
        new.legs, new.booked, new.orders, new._marks = [dict(g) for g in self.legs], self.booked, self.orders, self._marks
        return new

    def expiry(self, role: str) -> date:
        return self.near if role in ('sc', 'sp') else self.far

    def marks(self, role: str, strike: int) -> Optional[np.ndarray]:
        """That contract's close at every grid time (the last one traded; NaN before its first)."""
        key = (RIGHT[role], self.expiry(role), strike)
        if key not in self._marks:
            f = self.frame_for(self.expiry(role), strike, RIGHT[role])
            if f is None or f.empty:
                self._marks[key] = None
            else:
                col = f['close'].copy()
                col.index = col.index + BAR         # a close is known when its bar ends
                self._marks[key] = col.reindex(col.index.union(self.grid)).ffill().reindex(self.grid).to_numpy()
        return self._marks[key]

    def quote(self, role: str, strike: int, i: int) -> Optional[float]:
        return price_at(self.frame_for(self.expiry(role), strike, RIGHT[role]), self.grid[i])

    def open(self, role: str, strike: int, lots: int, px: float, i: int) -> None:
        self.orders += 1
        self.legs.append({'role': role, 'strike': strike, 'lots': lots, 'entry': px + SIDE[role] * self.slip, 'at': self.grid[i]})

    def mark(self, leg: Dict, i: int) -> float:
        m = self.marks(leg['role'], leg['strike'])
        v = m[i] if m is not None else np.nan
        return float(leg['entry'] if np.isnan(v) else v)

    def close(self, leg: Dict, i: int, why: str, lots: Optional[int] = None) -> None:
        lots = leg['lots'] if lots is None else lots
        side = SIDE[leg['role']]
        px = max(self.mark(leg, i) - side * self.slip, 0.0)
        pnl = side * (px - leg['entry']) * lots * self.lot
        self.orders += 1
        self.booked += pnl
        self.fills.append({'leg': LEG_LABEL[leg['role']], 'role': leg['role'], 'strike': leg['strike'], 'lots': lots,
                           'expiry': self.expiry(leg['role']).isoformat(), 'entry_time': leg['at'].isoformat(),
                           'entry': round(leg['entry'], 2), 'exit_time': self.grid[i].isoformat(), 'exit': round(px, 2),
                           'why': why, 'pnl': round(pnl, 2)})
        leg['lots'] -= lots
        if not leg['lots']:
            self.legs.remove(leg)

    def held(self) -> Tuple[int, int, float]:
        """What `locked` needs to know: units sold in all, units on the bigger side, net ₹ of premium paid."""
        sold = [g['lots'] * self.lot for g in self.legs if g['role'] in ('sc', 'sp')]
        return sum(sold), max(sold, default=0), max(0.0, sum(SIDE[g['role']] * g['entry'] * g['lots'] * self.lot for g in self.legs))

    def leg(self, role: str) -> Optional[Dict]:
        return next((g for g in self.legs if g['role'] == role), None)

    def pnl(self, i: int) -> float:
        return self.booked + sum(SIDE[g['role']] * (self.mark(g, i) - g['entry']) * g['lots'] * self.lot for g in self.legs)

    def breakevens(self, spot: float, i: int) -> Optional[Dict]:
        return breakevens([{**g, 'mark': self.mark(g, i), 'qty': g['lots'] * self.lot} for g in self.legs],
                          self.booked, spot, self.grid[i], self.near, self.far)


def _roll_target(pos: _Position, leg: Dict, spot: float, i: int, p: Dict) -> Optional[Tuple[int, float]]:
    """(strike, premium) to sell instead of a decayed `leg`, or None: it must stay out of the money, short of the other
    sold strike, and bring in more than it costs to buy the old one back."""
    up = leg['role'] == 'sp'            # a put moves up towards the market, a call down
    strike = leg['strike'] + (1 if up else -1) * int(p['roll_pts'])
    other = pos.leg('sc' if up else 'sp')
    if (up and strike >= spot) or (not up and strike <= spot):
        return None
    if other and ((up and strike >= other['strike']) or (not up and strike <= other['strike'])):
        return None
    px = pos.quote(leg['role'], strike, i)
    return (strike, px) if px is not None and px > pos.mark(leg, i) else None


def _manage(pos: _Position, i: int, s: float, p: Dict, rolls: Dict[str, int], book_part: bool, note=None) -> bool:
    """The part booking and the decayed options at reading `i`, on `pos` itself. True when the position changed."""
    changed = False
    if book_part:
        lots = pos.legs[0]['lots']
        n = int(round(lots * p['partial_lots_pct'] / 100))
        if 0 < n < lots:
            for g in list(pos.legs):
                pos.close(g, i, 'Part booked', min(n, g['lots']))
            if note:
                note(i, f'Part booked: {n} of {lots} lots')
            changed = True
    for role, twin in (('sc', 'bc'), ('sp', 'bp')):
        g = pos.leg(role)
        if g is None or p['decay_action'] == 'none' or pos.mark(g, i) > p['decay_px']:
            continue
        to = _roll_target(pos, g, s, i, p) if p['decay_action'] == 'roll' and rolls[role] < int(p['max_rolls']) else None
        was, n = pos.mark(g, i), g['lots']
        pos.close(g, i, 'Rolled' if to else 'Side closed')
        if to:
            rolls[role] += 1
            pos.open(role, to[0], n, to[1], i)
            what = f"rolled to {to[0]} at {to[1]:.2f}"
        else:
            other = pos.leg(twin)
            if other:
                pos.close(other, i, 'Side closed')
            what = f'{RIGHT[role]} side closed'
        if note:
            note(i, f"Sold {RIGHT[role]} {g['strike']} down to {was:.2f}: {what}")
        changed = True
    return changed


def locked(held: Tuple[int, int, float], spots: np.ndarray, i: int, j: int, expiry_i: int) -> Tuple[float, float]:
    """The most ₹ the broker holds back on a position kept from reading `i` to `j`: (before the sold expiry's day, on it).
    `expiry_i` = that day's first reading."""
    sold, side, paid = held

    def need(a, b, rates):
        return float(spots[a:b + 1].max()) * (rates[0] * sold + rates[1] * side) + paid if b >= a and sold else 0.0
    return need(i, min(j, expiry_i - 1), MARGIN), need(max(i, expiry_i), j, MARGIN_EXPIRY_DAY)


def _entry_ratio(call: Dict, put: Dict, bc_strike: int, bc: float, bp_strike: int, bp: float, spot: float, ts, far: date) -> float:
    t = _years(ts, far)
    return iv_ratio({'sc': call['iv'], 'sp': put['iv'], 'bc': implied_vol('CE', bc, spot, bc_strike, t),
                     'bp': implied_vol('PE', bp, spot, bp_strike, t)})


def _month_grid(spot5: pd.Series, entry_ts: pd.Timestamp, cut: pd.Timestamp) -> pd.Series:
    """NIFTY at every time a trade can be read, by the time its bar ends."""
    known = spot5.copy()
    known.index = known.index + BAR
    known = known[(known.index >= entry_ts) & (known.index <= cut)]
    # The sessions' own bars only: the store's 15:30+ minutes are not a time anything can be traded at
    return known[known.index.strftime('%H:%M') <= '15:30']


def run_trade(entry: date, sessions: Sequence[date], spot5: pd.Series, frame_for: FrameFor,
              lots: int, lot_size: int, capital: float, params: Optional[Dict] = None) -> Dict:
    """One month from entry to exit. `spot5` = NIFTY's 5-minute closes, `frame_for(expiry, strike, right)` = that
    contract's 5-minute bars. 'status' = traded | open | skipped."""
    p = {**DEFAULTS, **(params or {})}
    near, far = expiries_for(entry, sessions, p.get('listed_expiries', ()))
    out: Dict = {'entry_date': entry, 'expiry': near, 'far_expiry': far, 'events': [], 'fills': []}

    def skip(reason):
        return {**out, 'status': 'skipped', 'reason': reason}
    if near is None or far is None:
        return skip('No monthly expiries resolved')
    entry_ts = _at(entry, p['entry_hm'])
    cut = _at(_last_day(near, sessions, int(p['exit_sessions_before_expiry']), spot5, p['exit_hm']), p['exit_hm'])
    known = _month_grid(spot5, entry_ts, cut)
    if known.empty or known.index[0] != entry_ts:
        return skip('No NIFTY bar at the entry time')
    grid, spots = known.index, known.to_numpy(dtype=float)
    spot = float(spots[0])
    out['spot'] = spot
    out['vix'] = vix = (p.get('vix') or {}).get(entry)
    if left_out(None, vix, 0, p['min_vix']):
        return {**skip(f"Filtered: India VIX {vix:.1f} is under {p['min_vix']:g}"), 'filtered': True}

    step = int(p['strike_step'])
    call = pick_strike('CE', p['call_delta'], spot, entry_ts, near, lambda k: price_at(frame_for(near, k, 'CE'), entry_ts), step)
    put = pick_strike('PE', p['put_delta'], spot, entry_ts, near, lambda k: price_at(frame_for(near, k, 'PE'), entry_ts), step)
    if not call or not put:
        return skip(f"No ICICI premium at entry for this month's {'CE' if not call else 'PE'} strikes")
    pos = _Position(near, far, frame_for, grid, lot_size, float(p['slippage']))
    bc_strike, bp_strike = call['strike'] + int(p['call_shift']), put['strike']
    bc, bp = pos.quote('bc', bc_strike, 0), pos.quote('bp', bp_strike, 0)
    if bc is None or bp is None:
        missing = f'{bc_strike} CE' if bc is None else f'{bp_strike} PE'
        return skip(f"No ICICI premium at entry for next month's {missing}")
    out['iv_ratio'] = ratio = _entry_ratio(call, put, bc_strike, bc, bp_strike, bp, spot, entry_ts, far)
    if left_out(ratio, None, p['min_iv_ratio'], 0):
        return {**skip(f"Filtered: volatility sold ÷ bought {ratio:.2f} is under {p['min_iv_ratio']:g}"), 'filtered': True}
    for role, strike, px in (('sc', call['strike'], call['px']), ('sp', put['strike'], put['px']),
                             ('bc', bc_strike, bc), ('bp', bp_strike, bp)):
        pos.open(role, strike, lots, px, 0)
    out.update({'entry_ts': entry_ts, 'strikes': {g['role']: g['strike'] for g in pos.legs},
                'entry_px': {g['role']: g['entry'] for g in pos.legs},
                'call_delta': call['delta'], 'put_delta': put['delta'],
                'debit': sum(SIDE[g['role']] * g['entry'] for g in pos.legs)})
    be = pos.breakevens(spot, 0)
    if be is None:
        return skip('The position makes no money at any price')
    out.update({'be_low': be['low'], 'be_high': be['high'], 'max_profit': be['max']})

    events: List[Dict] = out['events']

    def note(i, what):
        events.append({'time': grid[i].isoformat(), 'spot': round(float(spots[i]), 2), 'what': what,
                       'pnl': round(pos.pnl(i), 2)})

    partial_at = capital * p['partial_pct'] / 100 if p['partial_pct'] > 0 else None
    target_at = capital * p['target_pct'] / 100 if p['target_pct'] > 0 else None
    stop_at = -capital * p['stop_pct'] / 100 if p['stop_pct'] > 0 else None
    rolls = {'sc': 0, 'sp': 0}
    done_partial = False
    peak = trough = 0.0
    daily = p['check'] == 'daily'
    reason, last = None, 0
    expiry_i = int(grid.searchsorted(pd.Timestamp(near)))
    held, since, margins = pos.held(), 0, []

    for i in range(1, len(grid)):
        ts, s = grid[i], float(spots[i])
        pnl = pos.pnl(i)
        peak, trough, last = max(peak, pnl), min(trough, pnl), i
        if ts == cut:
            reason = 'Time exit'
            break
        if daily and (ts.hour, ts.minute) != tuple(p['entry_hm']):
            continue
        if target_at is not None and pnl >= target_at:
            reason = 'Target'
            break
        if stop_at is not None and pnl <= stop_at:
            reason = 'Stop loss'
            break
        if p['on_breach'] == 'exit' and (be is None or not be['low'] <= s <= be['high']):
            reason = 'No profit left at any price' if be is None else f"Breakeven crossed ({'up' if s > be['high'] else 'down'})"
            break
        book_part = not done_partial and partial_at is not None and pnl >= partial_at
        done_partial = done_partial or book_part
        changed = _manage(pos, i, s, p, rolls, book_part, note)
        if changed:
            margins.append(locked(held, spots, since, i, expiry_i))
            held, since = pos.held(), i
        if not pos.legs:
            reason = 'Both sides closed'
            break
        if changed:
            be = pos.breakevens(s, i)

    margins.append(locked(held, spots, since, last, expiry_i))
    status = 'traded'
    if reason is None:
        if last and grid[last].date() == cut.date():
            reason = 'Time exit'                # the day's bars stop short of the exit time
        else:
            status, reason = 'open', 'Open (data ends)'
    for g in list(pos.legs):
        pos.close(g, last, reason)
    note(last, reason)
    out.update({'status': status, 'reason': reason, 'exit_ts': grid[last], 'exit_spot': float(spots[last]),
                'gross': pos.booked, 'orders': pos.orders, 'fills': pos.fills, 'peak': peak, 'trough': trough,
                'sessions_held': len(set(grid[:last + 1].date)), 'rolls': sum(rolls.values()),
                'part_booked': done_partial, 'margin': max(m for m, _ in margins), 'margin_expiry': max(m for _, m in margins)})
    return out


# ── the page's rows ──────────────────────────────────────────────────────────

def trade_row(res: Dict, lots: int, lot_size: int, capital: float, brokerage_per_order: float) -> Dict:
    """One grid row. A 'skipped' month carries its reason only."""
    row: Dict = {'date': res['entry_date'].isoformat(), 'status': res['status'], 'exit_reason': res['reason'],
                 'expiry': res['expiry'].isoformat() if res.get('expiry') else None,
                 'far_expiry': res['far_expiry'].isoformat() if res.get('far_expiry') else None,
                 'spot': round(res['spot'], 2) if res.get('spot') else None,
                 'lots': lots, 'lot_size': lot_size, 'capital': round(capital, 2), 'filtered': bool(res.get('filtered')),
                 'vix': round(res['vix'], 2) if res.get('vix') else None,
                 'iv_ratio': round(res['iv_ratio'], 3) if res.get('iv_ratio') else None}
    if res['status'] == 'skipped':
        return {**row, 'result': 'SKIP', 'pnl_rupees': None, 'pnl_pct': None}
    brokerage = brokerage_per_order * res['orders']
    net = res['gross'] - brokerage

    def edge(v):
        return round(v, 2) if np.isfinite(v) else None
    for role in LEG_LABEL:
        row[f'{role}_strike'] = res['strikes'][role]
        row[f'{role}_entry'] = round(res['entry_px'][role], 2)
    row.update({
        'call_delta': round(res['call_delta'], 3), 'put_delta': round(res['put_delta'], 3), 'debit': round(res['debit'], 2),
        'be_low': edge(res['be_low']), 'be_high': edge(res['be_high']), 'max_profit': round(res['max_profit']),
        'entry_time': res['entry_ts'].isoformat(), 'exit_time': res['exit_ts'].isoformat(),
        'exit_spot': round(res['exit_spot'], 2), 'sessions_held': res['sessions_held'],
        'margin': round(res['margin']), 'margin_expiry': round(res['margin_expiry']),
        'part_booked': res['part_booked'], 'rolls': res['rolls'], 'orders': res['orders'],
        'gross_pnl_rupees': round(res['gross'], 2), 'brokerage': round(brokerage, 2),
        'pnl_rupees': round(net, 2), 'pnl_pct': round(100 * net / capital, 2),
        'peak_pct': round(100 * res['peak'] / capital, 2), 'trough_pct': round(100 * res['trough'] / capital, 2),
        'events': res['events'], 'fills': res['fills'],
        'result': 'OPEN' if res['status'] == 'open' else 'WIN' if net > 0 else 'LOSS' if net < 0 else 'SCRATCH',
    })
    return row


def _return_year(net, capital, months):
    """Net a year as % of the capital needed."""
    return np.round(100.0 * net / np.maximum(capital, 1.0) / max(months / 12, 1 / 12), 1).item() if np.ndim(net) == 0 else (
        np.round(100.0 * net / np.maximum(capital, 1.0) / max(months / 12, 1 / 12), 1))


def summarise(rows: List[Dict]) -> Dict:
    """Stats on the closed months (call_ratio_engine's own), plus the worst month and what was done along the way."""
    from trading_app.Backtest import call_ratio_engine as cre
    closed = [r for r in rows if r['status'] == 'traded']
    out = cre.summarise(rows)
    held = [r for r in rows if r['status'] != 'skipped']
    usual, expiry = (max((r[k] for r in held), default=0) for k in ('margin', 'margin_expiry'))
    capital = max(usual, expiry) + out['max_drawdown_rupees']
    out.update({'margin': usual, 'margin_expiry': expiry, 'capital_needed': round(capital),
                'filtered_months': sum(1 for r in rows if r.get('filtered')),
                'expiry_months': sum(1 for r in held if r['margin_expiry']),
                'return_year': _return_year(out['total_pnl_rupees'], capital, len(rows)),
                'worst_rupees': min((r['pnl_rupees'] for r in closed), default=0.0),
                'part_booked': sum(1 for r in closed if r['part_booked']),
                'rolled': sum(1 for r in closed if r['rolls'])})
    return out


# ── Find Best Params ─────────────────────────────────────────────────────────
# Every combination on the page's own times, lots, capital, slippage, part-booked lots, ₹ level and roll distance.
STRUCTURE_GRID = {'entry_day': ENTRY_DAYS, 'call_delta': (0.38, 0.30, 0.45), 'put_delta': (0.30, 0.20, 0.38), 'call_shift': (100, 0, 200)}
EXIT_GRID = {'check': ('daily', '5m'), 'on_breach': ('exit', 'hold'), 'decay_action': ('roll', 'close', 'none'),
             'exit_sessions_before_expiry': (0, 1, 5), 'stop_pct': (0.0, 3.0, 6.0), 'partial_pct': (4.0, 0.0),
             'target_pct': (6.0, 4.0, 8.0, 10.0, 0.0)}
FILTER_KEYS = ('min_iv_ratio', 'min_vix')
FILTERS = tuple(itertools.product((0.0, PAGE_FILTERS['min_iv_ratio']), (0.0, PAGE_FILTERS['min_vix'])))
SWEEP_KEYS = (*STRUCTURE_GRID, *EXIT_GRID, *FILTER_KEYS)
STRUCTURES = tuple(itertools.product(*(v for k, v in STRUCTURE_GRID.items() if k != 'entry_day')))
# A part booking at or past the target never happens
EXITS = tuple(x for x in itertools.product(*EXIT_GRID.values()) if not (x[5] and x[6] and x[5] >= x[6]))
MIN_TRADED = 0.8            # a row needs this share of the months any row could close under its entry filter
MIN_KEPT = 0.4              # and this share of all the months
_NEVER = 1 << 30


def filters_for(params: Dict) -> List[Tuple[float, float]]:
    """The entry filters a board tries: FILTERS and the page's own."""
    mine = tuple(float(params.get(k) or 0.0) for k in FILTER_KEYS)
    return [*FILTERS, *([] if mine in FILTERS else [mine])]


def sweep_size(params: Optional[Dict] = None) -> int:
    return len(ENTRY_DAYS) * len(STRUCTURES) * len(EXITS) * len(filters_for(params or {}))


class _State:
    """The position between two changes. Every combination that got here by the same steps shares it, so a level's first
    crossing is looked up once."""
    __slots__ = ('pos', 'rolls', 'part_done', 'shared', 'at', 'be_from', '_be', '_pnl', '_hits', '_kids', '_held')

    def __init__(self, pos, rolls, part_done, shared, at, be_from=None):
        self.pos, self.rolls, self.part_done, self.shared, self.at = pos, rolls, part_done, shared, at
        self.be_from = be_from              # the state whose breakevens still stand (nothing changed since)
        self._be, self._pnl, self._hits, self._kids = _NEVER, {}, {}, {}
        self._held = pos.held()

    def be(self):
        if self.be_from is not None:
            return self.be_from.be()
        if self._be is _NEVER:
            self._be = self.pos.breakevens(float(self.shared['spots'][self.at]), self.at)
        return self._be

    def _reads(self, check: str) -> np.ndarray:
        reads = self.shared['reads'][check]
        return reads[reads.searchsorted(self.at, side='right'):]

    def _marks(self, leg: Dict, reads: np.ndarray) -> np.ndarray:
        m = self.pos.marks(leg['role'], leg['strike'])
        if m is None:
            return np.full(len(reads), leg['entry'])
        m = m[reads]
        return np.where(np.isnan(m), leg['entry'], m)

    def pnl(self, check: str) -> np.ndarray:
        if check not in self._pnl:
            reads, total = self._reads(check), 0.0
            for g in self.pos.legs:
                total = total + SIDE[g['role']] * (self._marks(g, reads) - g['entry']) * g['lots'] * self.pos.lot
            self._pnl[check] = self.pos.booked + total
        return self._pnl[check]

    def first(self, check: str, what: str, level: float = 0.0) -> int:
        """The first reading (its place on the month's grid) where `what` happens, _NEVER when it does not."""
        key = (check, what, level)
        if key not in self._hits:
            reads = self._reads(check)
            if what == 'up':
                hit = self.pnl(check) >= level
            elif what == 'down':
                hit = self.pnl(check) <= level
            elif what == 'breach':
                be, s = self.be(), self.shared['spots'][reads]
                hit = np.ones(len(reads), bool) if be is None else (s < be['low']) | (s > be['high'])
            else:
                hit = np.zeros(len(reads), bool)
                for role in ('sc', 'sp'):
                    g = self.pos.leg(role)
                    if g is not None:
                        hit |= self._marks(g, reads) <= level
            k = int(hit.argmax()) if len(hit) else 0
            self._hits[key] = int(reads[k]) if len(hit) and hit[k] else _NEVER
        return self._hits[key]

    def closed_at(self, i: int, per_order: float) -> float:
        """Net ₹ with everything still open closed at `i`."""
        key = ('net', i, 0.0)
        if key not in self._hits:
            pos, total = self.pos, self.pos.booked
            for g in pos.legs:
                side = SIDE[g['role']]
                total += side * (max(pos.mark(g, i) - side * pos.slip, 0.0) - g['entry']) * g['lots'] * pos.lot
            self._hits[key] = round(total - per_order * (pos.orders + len(pos.legs)), 2)
        return self._hits[key]

    def locked_to(self, i: int) -> float:
        key = ('locked', i, 0.0)
        if key not in self._hits:
            self._hits[key] = max(locked(self._held, self.shared['spots'], self.at, i, self.shared['expiry_i']))
        return self._hits[key]

    def after(self, i: int, book_part: bool, decay: Optional[str], params: Dict) -> '_State':
        key = (i, book_part, decay)
        if key not in self._kids:
            pos, rolls = self.pos.copy(), dict(self.rolls)
            changed = _manage(pos, i, float(self.shared['spots'][i]), {**params, 'decay_action': decay or 'none'}, rolls, book_part)
            self._kids[key] = _State(pos, rolls, self.part_done or book_part, self.shared, i, None if changed else self)
        return self._kids[key]


def score_entry(entry: date, sessions: Sequence[date], spot5: pd.Series, frame_for: FrameFor, lots: int, lot_size: int,
                capital: float, params: Dict, per_order: float, pause: Callable[[], None] = lambda: None) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """One entry day under every STRUCTURES × EXITS combination, what run_trade + trade_row give: (net ₹, NaN where the month is
    skipped or still open; the most ₹ the broker held back, 0 where skipped; each structure's iv_ratio, NaN where skipped). The entry
    filters are not applied: `board` does that."""
    p = {**DEFAULTS, **params}
    nets, needs = np.full((len(STRUCTURES), len(EXITS)), np.nan), np.zeros((len(STRUCTURES), len(EXITS)))
    ratios = np.full(len(STRUCTURES), np.nan)
    near, far = expiries_for(entry, sessions, p.get('listed_expiries', ()))
    if near is None or far is None:
        return nets, needs, ratios
    entry_ts = _at(entry, p['entry_hm'])
    cuts = {n: _at(_last_day(near, sessions, n, spot5, p['exit_hm']), p['exit_hm']) for n in EXIT_GRID['exit_sessions_before_expiry']}
    known = _month_grid(spot5, entry_ts, max(cuts.values()))
    if known.empty or known.index[0] != entry_ts:
        return nets, needs, ratios
    grid, spots = known.index, known.to_numpy(dtype=float)
    spot, step = float(spots[0]), int(p['strike_step'])
    # (the first reading the time exit comes before, where it closes or None while the month is still running)
    ends = {}
    for n, cut in cuts.items():
        k = int(grid.searchsorted(cut))
        if k < len(grid) and grid[k] == cut:
            ends[n] = (k, k)
        else:
            ends[n] = (k, k - 1 if k > 1 and grid[k - 1].date() == cut.date() else None)
    index = np.arange(1, len(grid))
    hm = grid[1:].hour * 60 + grid[1:].minute
    shared = {'spots': spots, 'expiry_i': int(grid.searchsorted(pd.Timestamp(near))), 'reads': {'5m': index, 'daily': index[hm == p['entry_hm'][0] * 60 + p['entry_hm'][1]]}}
    first = _Position(near, far, frame_for, grid, lot_size, float(p['slippage']))
    picks: Dict[tuple, Optional[Dict]] = {}

    def pick(right, delta):
        if (right, delta) not in picks:
            picks[right, delta] = pick_strike(right, delta, spot, entry_ts, near,
                                              lambda k: price_at(frame_for(near, k, right), entry_ts), step)
        return picks[right, delta]
    exits = [(check, breach == 'exit', decay, *ends[n], -capital * stop / 100 if stop else None,
              capital * part / 100 if part else None, capital * target / 100 if target else None)
             for check, breach, decay, n, stop, part, target in EXITS]
    done: Dict[tuple, int] = {}             # two deltas can pick one strike
    for row, (call_delta, put_delta, shift) in enumerate(STRUCTURES):
        call, put = pick('CE', call_delta), pick('PE', put_delta)
        if not call or not put:
            continue
        strikes = (call['strike'], put['strike'], shift)
        if strikes in done:
            nets[row], needs[row], ratios[row] = nets[done[strikes]], needs[done[strikes]], ratios[done[strikes]]
            continue
        done[strikes] = row
        pause()
        pos = first.copy()
        bc_strike, bp_strike = call['strike'] + shift, put['strike']
        bc, bp = pos.quote('bc', bc_strike, 0), pos.quote('bp', bp_strike, 0)
        if bc is None or bp is None:
            continue
        for role, strike, px in (('sc', call['strike'], call['px']), ('sp', put['strike'], put['px']),
                                 ('bc', bc_strike, bc), ('bp', bp_strike, bp)):
            pos.open(role, strike, lots, px, 0)
        root = _State(pos, {'sc': 0, 'sp': 0}, False, shared, 0)
        if root.be() is None:
            continue
        ratios[row] = _entry_ratio(call, put, bc_strike, bc, bp_strike, bp, spot, entry_ts, far)
        for col, (check, breach, decay, limit, last, stop, part, target) in enumerate(exits):
            st, need = root, 0.0
            while True:
                if not st.pos.legs:                             # both sides closed
                    nets[row, col] = round(st.pos.booked - per_order * st.pos.orders, 2)
                    break
                leave = min(st.first(check, 'up', target) if target is not None else _NEVER,
                            st.first(check, 'down', stop) if stop is not None else _NEVER,
                            st.first(check, 'breach') if breach else _NEVER)
                book = st.first(check, 'up', part) if part is not None and not st.part_done else _NEVER
                worn = st.first(check, 'decay', p['decay_px']) if decay != 'none' else _NEVER
                change = min(book, worn)
                if min(leave, change) >= limit:
                    if last is not None:
                        nets[row, col] = st.closed_at(last, per_order)
                    need = max(need, st.locked_to(min(limit, len(grid) - 1) if last is None else last))
                    break
                need = max(need, st.locked_to(min(leave, change)))
                if leave <= change:
                    nets[row, col] = st.closed_at(leave, per_order)
                    break
                st = st.after(change, book == change, decay if worn == change else None, p)
            needs[row, col] = round(need)
    return nets, needs, ratios


def score_of(net, dd, win):
    """(net ÷ max drawdown) × (win % ÷ 50); a losing row keeps its plain net ÷ drawdown. As the other boards."""
    ratio = np.where(dd > 0, net / np.where(dd > 0, dd, 1.0), np.where(net > 0, 999.0, 0.0))
    return np.where(net > 0, ratio * win / 50.0, ratio)


def column_stats(nets: np.ndarray, first_half: np.ndarray, years: Sequence[int]) -> Dict[str, np.ndarray]:
    """summarise()'s figures for every column of `nets` (months, oldest first × settings; NaN = not a closed trade)."""
    have = ~np.isnan(nets)
    x = np.where(have, nets, 0.0)
    n = have.sum(axis=0)
    equity = np.cumsum(x, axis=0)
    dd = (np.maximum(np.maximum.accumulate(equity, axis=0), 0.0) - equity).max(axis=0) if len(x) else np.zeros(x.shape[1])
    gain, loss = np.where(x > 0, x, 0.0).sum(axis=0), -np.where(x < 0, x, 0.0).sum(axis=0)
    win = 100.0 * (x > 0).sum(axis=0) / np.maximum(n, 1)
    net = x.sum(axis=0)
    years = np.asarray(years)
    by_year = [(x[years == y].sum(axis=0), have[years == y].any(axis=0)) for y in np.unique(years)]
    return {'total_trades': n, 'win_rate': win, 'net_pnl_rupees': net, 'max_drawdown_rupees': dd,
            'worst_rupees': np.where(have, nets, 0.0).min(axis=0) if len(x) else net,
            'profit_factor': np.where(loss > 0, gain / np.where(loss > 0, loss, 1.0), np.where(gain > 0, 999.0, 0.0)),
            'score': score_of(net, dd, win), 'net_first': x[first_half].sum(axis=0), 'net_second': x[~first_half].sum(axis=0),
            'years_up': sum((s > 0).astype(int) for s, _ in by_year), 'years': sum(h.astype(int) for _, h in by_year)}


def _halves(days: Sequence[date], middle: date) -> np.ndarray:
    return np.array([d < middle for d in days], dtype=bool)


def _distinct(nets: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    """(the first column of every different set of trades, how many settings book each)."""
    cols = np.ascontiguousarray(np.nan_to_num(nets.T, nan=1e18))
    _, first, same = np.unique(cols.view(np.dtype((np.void, cols.dtype.itemsize * cols.shape[1]))).ravel(),
                               return_index=True, return_counts=True)
    order = np.argsort(first)
    return first[order], same[order]


def board(scored: Dict[date, Dict[str, tuple]], params: Dict, current: Optional[Dict[date, tuple]] = None,
          top: int = 100, top_net: int = 50) -> Dict:
    """The board of {entry day: {entry rule: score_entry's answer}}: the `top` rows by Score and `top_net` by net ₹ among those
    with enough closed months, settings that book the same trades as one row (`same`). `current` = the page's own settings,
    {entry day: (net ₹ or NaN, ₹ held back)}, always listed. Each entry filter only blanks the months it leaves out."""
    kept, scored_rows, all_days = [], 0, sorted(d for d in scored)
    if not all_days:
        return {'rows': [], 'scored': 0, 'min_trades': 0, 'months': 0, 'middle': None}
    middle, vix = all_days[len(all_days) // 2], params.get('vix') or {}

    def pack(stats, k):
        return {name: (int(v[k]) if name in ('total_trades', 'years', 'years_up') else round(float(v[k]), 3 if name == 'score' else 2))
                for name, v in stats.items()}

    def figures(nets, needs, days):
        stats = column_stats(nets, _halves(days, middle), [d.year for d in days])
        stats['margin'] = needs.max(axis=0)
        stats['capital_needed'] = np.round(stats['margin'] + stats['max_drawdown_rupees'])
        stats['return_year'] = _return_year(stats['net_pnl_rupees'], stats['capital_needed'], len(days))
        return stats

    def closable(nets):
        return int((~np.isnan(nets)).any(axis=1).sum())
    floors, months = [], 0
    for rule in ENTRY_DAYS:
        days = [d for d in all_days if rule in scored[d]]
        if not days:
            continue
        months = max(months, len(days))
        every, held, ratios = (np.stack([scored[d][rule][n] for d in days]) for n in (0, 1, 2))
        for iv_ratio, low in filters_for(params):
            # (months, structures): does the month pass
            out = np.array([[left_out(r, vix.get(d), iv_ratio, low) for r in row] for d, row in zip(days, ratios)])[:, :, None]
            nets = np.where(out, np.nan, every).reshape(len(days), -1)
            # A filter's own bar: the months it lets through, and never so few that the row is a handful of trades
            floor = max(1, math.ceil(MIN_TRADED * closable(nets)), math.ceil(MIN_KEPT * closable(every.reshape(len(days), -1))))
            enough = np.flatnonzero((~np.isnan(nets)).sum(axis=0) >= floor)
            if not len(enough):
                continue
            floors.append(floor)
            first, same = _distinct(nets[:, enough])
            cols = enough[first]
            stats = figures(nets[:, cols], np.where(out, 0.0, held).reshape(len(days), -1)[:, cols], days)
            scored_rows += len(cols)
            best = set(np.lexsort((-stats['net_pnl_rupees'], -stats['score']))[:top].tolist())
            for k in sorted(best | set(np.argsort(-stats['net_pnl_rupees'], kind='stable')[:top_net].tolist())):
                s, e = divmod(int(cols[k]), len(EXITS))
                kept.append(({'entry_day': rule, 'min_iv_ratio': iv_ratio, 'min_vix': low,
                              **dict(zip(list(STRUCTURE_GRID)[1:], STRUCTURES[s])), **dict(zip(EXIT_GRID, EXITS[e])),
                              **pack(stats, k), 'months': len(days), 'same': int(same[k])},
                             (tuple(days), np.nan_to_num(nets[:, cols[k]], nan=1e18).tobytes())))
    # A filter that left nothing out of a row's months books the same trades as the row without it: one row, the plainer one
    seen: Dict[tuple, Dict] = {}
    for row, key in sorted(kept, key=lambda x: (x[0]['min_iv_ratio'] > 0) + (x[0]['min_vix'] > 0)):
        if key in seen:
            seen[key]['same'] += row['same']
        else:
            seen[key] = row
    kept = sorted(seen.values(), key=lambda r: (-r['score'], -r['net_pnl_rupees']))
    rows = kept[:top]
    chosen = {id(r) for r in rows}
    rows += [r for r in sorted(kept, key=lambda r: -r['net_pnl_rupees'])[:top_net] if id(r) not in chosen]
    if current:
        days = sorted(current)
        stats = figures(*(np.array([[current[d][n]] for d in days], dtype=float) for n in (0, 1)), days)
        rows.append({**{k: params[k] for k in SWEEP_KEYS}, **pack(stats, 0), 'months': len(days), 'same': 1, '_current': True})
    return {'rows': rows, 'scored': scored_rows, 'min_trades': min(floors, default=0), 'middle': middle, 'months': months}
