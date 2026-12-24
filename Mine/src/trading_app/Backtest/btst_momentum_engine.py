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

Added 2026-12-24, not his: three entry filters (`filtered`) and `book_pct` (sell at 15:25 the same day once the option is that % up),
off in DEFAULTS; PAGE_FILTERS and INDEX say what the page's form opens with.

Prices are 5-minute bars. A price "at" 09:20 is the close of the bar that ends then. Inside one bar the order of its high
and low is unknown: the buy bar counts as stopped only when it also CLOSES at or under the stop (`unclear` marks a bar
whose low alone was there).

Pure: no I/O. `service/btst_momentum_data.py` reads the prices.
"""
from __future__ import annotations

import itertools
import math
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np

STEP = 50
# What differs by index. Premium range: the page's start values. SENSEX stands at ~3.3 × NIFTY, so its options as far out of the money
# cost ~3.3 × the video's ₹50-75; ₹ at risk per lot is then about the same (20 × 200 against 65 × 62.5).
INDEX = {'NIFTY': dict(step=50, premium_min=50.0, premium_max=75.0, vix_rise_pct=0.0), 'SENSEX': dict(step=100, premium_min=165.0, premium_max=245.0, vix_rise_pct=5.0)}
BAR = 5
OPEN_MIN, CLOSE_MIN = 9 * 60 + 15, 15 * 60 + 30
SIDES = ('CE', 'PE')
EXPIRY_DAY = ('next', 'skip', 'same')

DEFAULTS: Dict[str, Any] = dict(symbol='NIFTY', premium_min=50.0, premium_max=75.0, mark_at='09:20', rise_pct=50.0, sl_pct=50.0,
                                buy_until='15:25', sell_at='09:25', side='both', expiry_day='next', slippage_pct=0.5,
                                near_day_pct=0.0, avg5_pct=0.0, vix_rise_pct=0.0, book_pct=0.0)      # not the video's, so off
# What the page opens with (2026-12-24); vix_rise_pct is each INDEX's own
PAGE_FILTERS = dict(near_day_pct=1.0, avg5_pct=0.5, book_pct=150.0)
BOOK_MIN = 15 * 60 + 25                 # book_pct is asked, and sold, at this time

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
    prev_high: Optional[float] = None  # NIFTY's previous session, and the 5-day average of its closes up to it
    prev_low: Optional[float] = None
    avg5: Optional[float] = None
    vix: Dict[int, float] = field(default_factory=dict)      # India VIX's 5-minute closes that day
    vix_avg: Optional[float] = None    # its average close over the 10 sessions before
    is_expiry: bool = False            # a weekly expires this very day (what `expiry_day` is about)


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


def guess_strike(spot: float, years: float, target: float, iv: float, side: str, step: int = STEP) -> int:
    """The listed strike a flat-volatility model puts at `target`: only where the search starts, never a price used."""
    way = 1 if side == 'CE' else -1
    k = int(round(spot / step)) * step
    out = way if _bs(spot, k, years, iv, side) > target else -way
    for _ in range(200):
        nxt = k + out * step
        if nxt <= 0 or (_bs(spot, nxt, years, iv, side) - target) * out * way <= 0:
            return nxt if nxt > 0 else k
        k = nxt
    return k


def choose_strike(price: Callable[[int], Optional[float]], start: int, target: float, side: str,
                  max_reads: int = 24, step: int = STEP) -> Optional[Tuple[int, float]]:
    """(strike, premium) nearest `target`: from `start` along the strikes until two neighbours sit either side of it.
    A strike that did not trade at the mark is stepped over. `price` may raise to give up on the day."""
    seen: Dict[int, Optional[float]] = {}
    otm = step if side == 'CE' else -step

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
        if p['book_pct'] and r[0] == BOOK_MIN - BAR and r[4] >= fill * (1 + p['book_pct'] / 100):
            return left(float(r[4]), BOOK_MIN, False, f'Booked {hm(BOOK_MIN)}')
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


def index_at(d: DayData, side: str, minute: int) -> Tuple[float, float]:
    """(room, lean) when an option is bought in the bar starting at `minute`, read on NIFTY's last CLOSED 5-minute bar, in % of it and
    signed the option's way: room = past yesterday's high (CE) / low (PE), negative = still short of it; lean = on the right side
    of the 5-day average. NaN when a price is missing."""
    closes = d.spot.get(d.day) or {}
    at = max((m for m in closes if m <= minute - BAR), default=None)
    if at is None:
        return math.nan, math.nan
    px, way, edge = closes[at], 1 if side == 'CE' else -1, d.prev_high if side == 'CE' else d.prev_low
    return (way * (px - edge) / px * 100 if edge else math.nan), (way * (px - d.avg5) / px * 100 if d.avg5 else math.nan)


def filtered(d: DayData, side: str, minute: int, p: Dict[str, Any]) -> bool:
    """An entry filter says no: NIFTY is still more than `near_day_pct` % short of yesterday's high (CE) / low (PE), or more than
    `avg5_pct` % on the wrong side of its 5-day average, or India VIX is over its 10-day average by more than `vix_rise_pct` %. Asked once, when the option reaches its buy price: that side is then
    done for the day."""
    if not p['near_day_pct'] and not p['avg5_pct'] and not p['vix_rise_pct']:
        return False
    room, lean = index_at(d, side, minute)
    return bool(p['near_day_pct'] and room < -p['near_day_pct'] or p['avg5_pct'] and lean < -p['avg5_pct']
                or p['vix_rise_pct'] and vix_rise(d, minute) > p['vix_rise_pct'])


def vix_rise(d: DayData, minute: int) -> float:
    """How far India VIX stands over its 10-day average (%), on its last closed 5-minute bar. NaN = not known (no VIX before 2020)."""
    at = max((m for m in d.vix if m <= minute - BAR), default=None)
    return (d.vix[at] / d.vix_avg - 1) * 100 if at is not None and d.vix_avg else math.nan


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
        if filtered(d, side, t['entry_min'], p):
            why[side] = 'filtered'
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
            'symbol': p['symbol'], 'option_type': side, 'strike': m.strike, 'expiry': d.expiry.isoformat(), 'direction': 'BUY',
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


# ── ⚡ Find Best Params ───────────────────────────────────────────────────────
# The page's pick time, premium range and slippage are the rule: another range or time is another option, so other prices.
SWEEP_GRID: Dict[str, Sequence] = {
    'rise_pct': (20.0, 30.0, 40.0, 50.0, 60.0, 75.0, 100.0),
    'sl_pct': (0.0, 30.0, 40.0, 50.0, 60.0, 70.0),
    'sell_at': ('09:20', '09:25', '09:30', '09:45', '10:15', '11:15', '15:15'),
    'buy_until': ('10:30', '12:00', '13:30', '15:25'),
    'side': ('both', 'ce', 'pe'),
    'expiry_day': ('next', 'skip'),
    'near_day_pct': (0.0, 1.0),
    'avg5_pct': (0.0, 0.5),
    'vix_rise_pct': (0.0, 5.0),
    'book_pct': (0.0, 150.0),
}
MIN_TRADES = 30
_EPOCH = date(1970, 1, 1).toordinal() * 1440


def min_trades(sessions: int) -> int:
    """A row needs a trade every 20 sessions, and 30 at least."""
    return max(MIN_TRADES, sessions // 20)


def days_for(days: Sequence[DayData], p: Dict[str, Any]) -> List[DayData]:
    """The days BACKTEST trades under `p`: 'skip' is the same prices without the expiry days."""
    return [d for d in days if not (p['expiry_day'] == 'skip' and d.is_expiry)]


def _outcomes(m: Marked, p: Dict[str, Any], rise: float, sls: Sequence[float], sells: Sequence[int]):
    """`walk` for one rise and every (stop, sale time) at once: (entry minute, buy, points[sl][sell], stopped[sl][sell],
    exit minute[sl][sell], left next session[sl][sell]), or None when it is never bought. A test holds it equal to `walk`."""
    trigger = tick(m.price * (1 + rise / 100))
    t = m.today[(m.today[:, 0] >= mins(p['mark_at'])) & (m.today[:, 0] < CLOSE_MIN)]
    hits = np.flatnonzero(t[:, 2] >= trigger)
    if not len(hits):
        return None
    at, slip = int(hits[0]), p['slippage_pct'] / 100
    fill = max(trigger, float(t[at, 1]))
    buy = round(fill * (1 + slip), 2)
    booked = lambda px: round(round(round(px, 2) * (1 - slip), 2) - buy, 2)
    rest, tom = t[at + 1:], m.tomorrow
    held = []                                            # (points, minute, next) of each sale time when no stop is touched
    for s in sells:
        if tom is None:
            held.append((booked(float(t[-1, 4])), int(t[-1, 0]) + BAR, False))
            continue
        k = int(np.searchsorted(tom[:, 0], s))           # bars before the sale time
        held.append((booked(float(tom[k - 1, 4])), s, True) if k
                    else (booked(float(tom[0, 1])), int(tom[0, 0]), True) if len(tom) else (math.nan, s, True))
    bar = np.flatnonzero(rest[:, 0] == BOOK_MIN - BAR) if p['book_pct'] else ()
    sold = float(rest[int(bar[0]), 4]) if len(bar) else 0.0
    early = (booked(sold), BOOK_MIN, False) if len(bar) and sold >= fill * (1 + p['book_pct'] / 100) else None
    pts, stopped, when, nxts = [], [], [], []
    for sl in sls:
        stop = tick(fill * (1 - sl / 100)) if sl else -math.inf
        out = None                                       # the same three, of the stop
        if t[at, 4] <= stop:
            out = (booked(stop), int(t[at, 0]), False)
        elif sl:
            for bars, nxt in ((rest, False), (tom, True)):
                j = np.flatnonzero(bars[:, 3] <= stop) if bars is not None else ()
                if len(j):
                    r = bars[int(j[0])]
                    out = (booked(float(r[1]) if r[1] <= stop else stop), int(r[0]), nxt)
                    break
        cut = [out is not None and (not out[2] or out[1] < s) for s in sells]
        if early and not (out is not None and not out[2] and out[1] < BOOK_MIN):
            cut, row = [False] * len(sells), [early] * len(sells)
        else:
            row = [out if c else h for c, h in zip(cut, held)]
        pts.append([x[0] for x in row])                  # type: ignore[index]
        when.append([x[1] for x in row])                 # type: ignore[index]
        nxts.append([x[2] for x in row])                 # type: ignore[index]
        stopped.append(cut)
    return int(t[at, 0]), buy, pts, stopped, when, nxts


def peak_premium(opened: Sequence[float], closed: Sequence[float], cost: Sequence[float]) -> float:
    """The most premium open at one moment (₹). A sale frees its money before a buy at the same minute, as the page's other
    capital figures (BtCapitalNeeder) read it."""
    ev = sorted([(a, 1, c) for a, c in zip(opened, cost)] + [(b, 0, -c) for b, c in zip(closed, cost)])
    now = peak = 0.0
    for _, _, c in ev:
        now += c
        peak = max(peak, now)
    return round(peak, 2)


def sweep(days: Sequence[DayData], p: Dict[str, Any], qty: int, brokerage: float, grid: Optional[Dict[str, Sequence]] = None,
          progress: Optional[Callable[[int, int, str], None]] = None, keep: int = 100, keep_net: int = 50,
          books: bool = False) -> Dict[str, Any]:
    """Every combination of `grid` on `days` (read with both sides), each equal to BACKTEST of its settings. ₹ = points × qty −
    brokerage. Best `keep` by Score and `keep_net` by net; settings that book the same trades are one row (`same`).
    `books`: each row carries its trades, [bought, sold, ₹, premium paid], the times in minutes since 1970 (IST), in entry order."""
    from trading_app.Backtest.index_contrib_engine import score_of, stats
    g = {**SWEEP_GRID, **(grid or {})}
    if p['expiry_day'] == 'same':
        g['expiry_day'] = tuple('same' if x == 'next' else x for x in g['expiry_day'])
    rises, sls, sells = g['rise_pct'], g['sl_pct'], [mins(x) for x in g['sell_at']]
    legs = [(i, d, k, d.marked[s]) for i, d in enumerate(days) for k, s in enumerate(SIDES) if s in d.marked]
    day_i = np.array([x[0] for x in legs], int)
    side_i = np.array([x[2] for x in legs], int)
    expiry = np.array([x[1].is_expiry for x in legs], bool)
    ordinal = np.array([x[1].day.toordinal() for x in legs], int)
    sold_on = np.array([(x[1].next_day or x[1].day).toordinal() for x in legs], int)
    year = np.array([x[1].day.year for x in legs], int)
    half = days[len(days) // 2].day if days else None
    late = ordinal >= (half.toordinal() if half else 0)
    recent = ordinal > (days[-1].day.toordinal() - 365 if days else 0)
    need = min_trades(len(days))
    combos, tested, found, kept = 0, 0, {}, []           # found: {trades' hash: [net, score, same, settings, where]}
    entries = list(itertools.product(rises, g['book_pct']))
    shape = (len(legs), len(sls), len(sells))

    def picked(ri: int, until: str, side: str, ed: str, near: float, avg: float, vix: float) -> np.ndarray:
        """The legs these settings buy, in BACKTEST's order (which the drawdown is read in)."""
        q = kept[ri]
        ok = q['entry'] < mins(until)
        if side != 'both':
            ok = ok & (side_i == SIDES.index(side.upper()))
        if ed == 'skip':
            ok = ok & ~expiry
        if near:
            ok = ok & ~(q['room'] < -near)               # NaN = not known: bought, as run_day does
        if avg:
            ok = ok & ~(q['lean'] < -avg)
        if vix:
            ok = ok & ~(q['vix'] > vix)
        return q['order'][ok[q['order']]]

    for ri, (rise, book) in enumerate(entries):
        q = dict(entry=np.full(len(legs), 10 ** 6), buy=np.zeros(len(legs)), room=np.full(len(legs), math.nan),
                 lean=np.full(len(legs), math.nan), vix=np.full(len(legs), math.nan), pts=np.full(shape, math.nan), cut=np.zeros(shape, bool),
                 when=np.zeros(shape, int), nxt=np.zeros(shape, bool))
        for n, (_, d, k, m) in enumerate(legs):
            got = _outcomes(m, {**p, 'book_pct': book}, rise, sls, sells)
            if got:
                q['entry'][n], q['buy'][n], q['pts'][n], q['cut'][n], q['when'][n], q['nxt'][n] = got
                q['room'][n], q['lean'][n] = index_at(d, SIDES[k], got[0])
                q['vix'][n] = vix_rise(d, got[0])
        q['rs'] = np.round(np.round(q['pts'] * qty, 2) - brokerage, 2)
        q['order'] = np.lexsort((side_i, q['entry'], day_i))
        kept.append(q)
        for picks in itertools.product(g['buy_until'], g['side'], g['expiry_day'], g['near_day_pct'], g['avg5_pct'], g['vix_rise_pct']):
            pick = picked(ri, *picks)
            for a, sl in enumerate(sls):
                for b, sell in enumerate(g['sell_at']):
                    combos += 1
                    v = q['rs'][pick, a, b]
                    good = ~np.isnan(v)
                    ids, v = pick[good], v[good]
                    if len(v) < need:
                        continue
                    tested += 1
                    key = hash((ids.tobytes(), q['entry'][ids].tobytes(), v.tobytes()))
                    if key in found:
                        found[key][2] += 1
                        continue
                    st = stats(v)
                    found[key] = [st['net'], score_of(st['net'], st['dd'], st['win']), 1, picks, (ri, a, b)]
        if progress:
            progress(ri + 1, len(entries), 'groups of settings tried')
    rows = sorted(found.values(), key=lambda r: (-r[1], -r[0]))
    listed = rows[:keep]
    listed += [r for r in sorted(rows[keep:], key=lambda r: -r[0])[:keep_net] if r[0] > 0]
    best = []
    for _, score, same, picks, (ri, a, b) in listed:     # the figures only a listed row needs
        q = kept[ri]
        r = {'rise_pct': entries[ri][0], 'sl_pct': sls[a], 'sell_at': g['sell_at'][b],
             **dict(zip(('buy_until', 'side', 'expiry_day', 'near_day_pct', 'avg5_pct', 'vix_rise_pct'), picks)), 'book_pct': entries[ri][1]}
        ids = picked(ri, *picks)
        ids = ids[~np.isnan(q['rs'][ids, a, b])]
        v = q['rs'][ids, a, b]
        r.update(**stats(v), score=score, same=same)
        best.append(r)
        years = [float(v[year[ids] == y].sum()) for y in np.unique(year[ids])]
        out_day = np.where(q['nxt'][ids, a, b], sold_on[ids], ordinal[ids])
        opened, closed = (ordinal[ids] * 1440 + q['entry'][ids]).tolist(), (out_day * 1440 + q['when'][ids, a, b]).tolist()
        cost = np.round(q['buy'][ids] * qty, 2).tolist()
        peak = peak_premium(opened, closed, cost)
        if books:
            r['book'] = [[o - _EPOCH, c - _EPOCH, x, m] for o, c, x, m in zip(opened, closed, v.tolist(), cost)]
        r.update(h1=round(float(v[~late[ids]].sum()), 2), h2=round(float(v[late[ids]].sum()), 2),
                 last_year=round(float(v[recent[ids]].sum()), 2), stops=int(q['cut'][ids, a, b].sum()),
                 years_up=sum(1 for y in years if y > 0), years=len(years), premium_open=peak, capital=round(peak + r['dd'], 2))
    profitable = sum(1 for r in rows if r[0] > 0)
    return {'rows': best, 'combos': combos, 'tested': tested, 'different': len(rows), 'half': half.isoformat() if half else None,
            'min_trades': need, 'profitable': profitable}


def combo_params(row: Dict[str, Any], p: Dict[str, Any]) -> Dict[str, Any]:
    """The settings of a board row: the page's, with the swept ones replaced."""
    return {**p, **{k: row[k] for k in SWEEP_GRID}}
