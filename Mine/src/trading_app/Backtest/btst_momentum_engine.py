"""🌙 Overnight Option Momentum (BTST): NIFTY weekly options bought after a 50 % rise, sold next morning.

From Upsurge Club's video with Sanket Thakar (youtube CBN8XJlk4Iw, "This BTST Made 617,000% Return"). His rule, in full:

* 09:20: on the weekly expiry, mark the CE and the PE whose premium is nearest ₹62.5. It must be inside ₹50-75, else that
  side is not traded that day.
* Buy a marked option when its price is up 50 % on the mark, at any time that day (a buy-stop order). Both may trade.
* Stop 50 % under the buy price. No target. Sell at 09:25 the next session, whatever the price.
* His backtest charges 0.5 % slippage on the buy and again on the sale, one lot.

Read here, because he does not say:

* On the expiry day itself the expiring option cannot be sold next morning, so the NEXT weekly is marked (`expiry_day`
  'next'); 'skip' does not trade that day, 'same' marks the expiring one and sells it at the day's last price.
* A stop touched next morning before 09:25 is taken (his stop order rests at the broker); an open under it fills at the open.
* One buy per side per day: after a stop he waits for the next morning's mark.

Prices are 5-minute bars. A price "at" 09:20 is the close of the bar that ends then. Inside one bar the order of its high
and low is unknown: the buy bar counts as stopped only when it also CLOSES at or under the stop (`unclear` marks a bar
whose low alone was there).

Pure: no I/O. `service/btst_momentum_data.py` reads the prices.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np

STEP = 50
BAR = 5
OPEN_MIN, CLOSE_MIN = 9 * 60 + 15, 15 * 60 + 30
SIDES = ('CE', 'PE')
EXPIRY_DAY = ('next', 'skip', 'same')

DEFAULTS: Dict[str, Any] = dict(premium_min=50.0, premium_max=75.0, mark_at='09:20', rise_pct=50.0, sl_pct=50.0,
                                buy_until='15:25', sell_at='09:25', side='both', expiry_day='next', slippage_pct=0.5)

# One session of one contract: an (n, 5) array of minute-of-day, open, high, low, close
Bars = np.ndarray


@dataclass
class Marked:
    strike: int
    price: float                       # the premium at `mark_at`
    today: Bars
    tomorrow: Optional[Bars]           # None = the contract expires today (expiry_day 'same')


@dataclass
class DayData:
    day: date
    next_day: Optional[date]
    expiry: date
    marked: Dict[str, Marked] = field(default_factory=dict)
    why: Dict[str, str] = field(default_factory=dict)      # a side that could not be marked, and why
    spot: Dict[date, Dict[int, float]] = field(default_factory=dict)     # NIFTY's 5-minute closes, for the table


def mins(hm: str) -> int:
    h, m = str(hm).split(':')[:2]
    return int(h) * 60 + int(m)


def hm(m: int) -> str:
    return f'{m // 60:02d}:{m % 60:02d}'


def tick(v: float) -> float:
    return round(round(v / 0.05) * 0.05, 2)


# ── which strike ─────────────────────────────────────────────────────────────
def price_at(bars: Optional[Bars], at: int) -> Optional[float]:
    """Close of the 5-minute bar that ends at `at`; None when the option did not trade in it."""
    if bars is None or not len(bars):
        return None
    hit = bars[bars[:, 0] == at - BAR]
    return float(hit[0, 4]) if len(hit) else None


def _bs(spot: float, strike: float, years: float, iv: float, side: str) -> float:
    sd = iv * math.sqrt(years)
    d1 = math.log(spot / strike) / sd + sd / 2
    n = lambda x: 0.5 * (1 + math.erf(x / math.sqrt(2)))
    call = spot * n(d1) - strike * n(d1 - sd)
    return call if side == 'CE' else call - spot + strike


def implied(spot: float, strike: float, years: float, price: float, side: str) -> float:
    lo, hi = 0.03, 1.5
    for _ in range(40):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if _bs(spot, strike, years, mid, side) < price else (lo, mid)
    return (lo + hi) / 2


def guess_strike(spot: float, years: float, target: float, iv: float, side: str) -> int:
    """The listed strike a flat-volatility model puts at `target`: only where the search starts, never a price used."""
    way = 1 if side == 'CE' else -1
    k = int(round(spot / STEP)) * STEP
    out = way if _bs(spot, k, years, iv, side) > target else -way
    for _ in range(200):
        nxt = k + out * STEP
        if nxt <= 0 or (_bs(spot, nxt, years, iv, side) - target) * out * way <= 0:
            return nxt if nxt > 0 else k
        k = nxt
    return k


def choose_strike(price: Callable[[int], Optional[float]], start: int, target: float, side: str,
                  max_reads: int = 24) -> Optional[Tuple[int, float]]:
    """(strike, premium) nearest `target`: from `start` along the strikes until two neighbours sit either side of it.
    A strike that did not trade at the mark is stepped over. `price` may raise to give up on the day."""
    seen: Dict[int, Optional[float]] = {}
    otm = STEP if side == 'CE' else -STEP

    def px(k: int) -> Optional[float]:
        if k not in seen:
            seen[k] = price(k) if k > 0 else None
        return seen[k]

    def onward(k: int, way: int) -> Optional[int]:       # the next strike that traded, that way
        for _ in range(8):
            k += way
            if px(k) is not None:
                return k
            if len(seen) >= max_reads:
                break
        return None

    cur: Optional[int] = start
    if px(start) is None:
        cur = onward(start, -otm)
        if cur is None:
            cur = onward(start, otm)
    while cur is not None and len(seen) < max_reads:
        here = float(px(cur))                            # type: ignore[arg-type]
        if here == target:
            break
        way = otm if here > target else -otm
        nxt = onward(cur, way)
        if nxt is None:
            break
        there = float(px(nxt))                           # type: ignore[arg-type]
        if (here - target) * (there - target) <= 0:
            break
        # Far away: skip most of the distance the last step says is left, then go one at a time again
        gap = abs(there - here)
        skip = int(0.7 * abs(there - target) / gap) if gap > 0 else 0
        cur = nxt
        if skip > 1 and px(nxt + way * skip) is not None:
            cur = nxt + way * skip
    priced = [(abs(v - target), k, v) for k, v in seen.items() if v is not None]
    if not priced:
        return None
    _, k, v = min(priced)
    return k, v


# ── one option, one night ────────────────────────────────────────────────────
def walk(m: Marked, p: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The trade on one marked option, or None when it never rose enough. `next` in the answer = left on the next session."""
    trigger = tick(m.price * (1 + p['rise_pct'] / 100))
    first, last = mins(p['mark_at']), mins(p['buy_until'])
    rows = m.today[(m.today[:, 0] >= first) & (m.today[:, 0] < CLOSE_MIN)]
    at = next((i for i, r in enumerate(rows) if r[0] < last and r[2] >= trigger), None)
    if at is None:
        return None
    fill = max(trigger, float(rows[at][1]))
    stop = tick(fill * (1 - p['sl_pct'] / 100)) if p['sl_pct'] else -math.inf
    out = dict(trigger=trigger, fill=fill, stop=stop if p['sl_pct'] else None, entry_min=int(rows[at][0]),
               unclear=bool(rows[at][3] <= stop < rows[at][4]), best=float(rows[at][2]))

    def left(px: float, minute: int, nxt: bool, reason: str) -> Dict[str, Any]:
        return {**out, 'exit': round(px, 2), 'exit_min': int(minute), 'next': nxt, 'reason': reason}

    def stopped(r, nxt: bool) -> Optional[Dict[str, Any]]:
        if r[1] <= stop:
            return left(float(r[1]), r[0], nxt, 'Stop loss (gap)')
        return left(stop, r[0], nxt, 'Stop loss') if r[3] <= stop else None

    if rows[at][4] <= stop:
        return left(stop, rows[at][0], False, 'Stop loss')
    for r in rows[at + 1:]:
        hit = stopped(r, False)
        if hit:
            return hit
        out['best'] = max(out['best'], float(r[2]))
    if m.tomorrow is None:                               # it expires today: the day's last price
        return left(float(rows[-1][4]), int(rows[-1][0]) + BAR, False, 'Expiry')
    sell = mins(p['sell_at'])
    before = m.tomorrow[m.tomorrow[:, 0] < sell]
    for r in before:
        hit = stopped(r, True)
        if hit:
            return hit
        out['best'] = max(out['best'], float(r[2]))
    if len(before):
        return left(float(before[-1][4]), sell, True, f"Sold {p['sell_at']}")
    later = m.tomorrow[m.tomorrow[:, 0] >= sell]
    if len(later):                                       # no trade in it before the sale time: the first one after
        return left(float(later[0][1]), int(later[0][0]), True, f"Sold {p['sell_at']}")
    return left(math.nan, sell, True, 'No price')


def _spot(d: DayData, day: date, minute: int) -> Optional[float]:
    closes = d.spot.get(day) or {}
    return closes.get(minute - BAR, closes.get(minute))


def run_day(d: DayData, p: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], Dict[str, str]]:
    """The day's trades, and for each side what happened to it."""
    trades, why = [], dict(d.why)
    slip = p['slippage_pct'] / 100
    for side in SIDES:
        m = d.marked.get(side)
        if m is None or p['side'] not in ('both', side.lower()):
            continue
        t = walk(m, p)
        if t is None:
            why[side] = 'no rise'
            continue
        if t['reason'] == 'No price':
            why[side] = 'no price next morning'
            continue
        why[side] = 'traded'
        exit_day = d.next_day if t['next'] else d.day
        buy, sell = round(t['fill'] * (1 + slip), 2), round(t['exit'] * (1 - slip), 2)
        ein, eout = _spot(d, d.day, t['entry_min']), _spot(d, exit_day, t['exit_min'])       # type: ignore[arg-type]
        pts = round(sell - buy, 2)
        trades.append({
            'symbol': 'NIFTY', 'option_type': side, 'strike': m.strike, 'expiry': d.expiry.isoformat(), 'direction': 'BUY',
            'mark_premium': round(m.price, 2), 'trigger': t['trigger'], 'stop_premium': t['stop'],
            'entry_time': f"{d.day.isoformat()} {hm(t['entry_min'])}:00",
            'exit_time': f"{exit_day.isoformat()} {hm(t['exit_min'])}:00",                    # type: ignore[union-attr]
            'entry_premium': buy, 'exit_premium': sell, 'pnl': pts, 'pnl_pct': round(100 * pts / buy, 2),
            'entry_price': ein, 'exit_price': eout,
            'stock_pnl': round(eout - ein, 2) if ein and eout else None,
            'exit_reason': t['reason'], 'overnight': t['next'], 'best_premium': round(t['best'], 2), 'unclear': t['unclear'],
            'result': 'WIN' if pts > 0 else ('LOSS' if pts < 0 else 'SCRATCH'),
        })
    trades.sort(key=lambda t: t['entry_time'])
    return trades, why


def run_all(days: Sequence[DayData], p: Dict[str, Any]) -> Dict[str, Any]:
    trades: List[Dict[str, Any]] = []
    log = []
    for d in days:
        got, why = run_day(d, p)
        trades += got
        log.append({'date': d.day.isoformat(), 'expiry': d.expiry.isoformat(), 'sides': why,
                    'marked': {s: [m.strike, m.price] for s, m in d.marked.items()}, 'traded': len(got)})
    return {'trades': trades, 'days': log}
