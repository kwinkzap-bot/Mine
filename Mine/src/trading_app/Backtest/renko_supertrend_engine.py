"""🧱 Renko SuperTrend (2026-12-20) — SuperTrend worked out on Renko bricks, traded on the normal candles. Pure: no broker, no I/O.

Bricks
    Built from the CLOSES of the chosen candles (3 / 5 min), never from a chart's Renko feed. A brick prints when a
    close is one full brick beyond the last one; turning round takes two (the traditional rule). One close can print
    several, all the same way. The size is `brick` % of the previous session's close (or fixed points), so it is known
    before the day starts and is never redrawn; the bricks run on across sessions.
Where the bricks start (`shift`, 2026-12-20)
    Every brick stands on the one before it, so the level the first one starts from moves them all, for years: the same
    settings scored 4.8 to 16.7 over eight first days. `shift` 0-4 starts them that many fifths of a brick above the
    first close. None is the right one, so the search runs all `SHIFTS` and ranks a setting on its middle result.
Majority vote (`vote`, 2026-12-20)
    Five sets of bricks, started a fifth of a brick apart, and the trade follows what at least three of them say: the
    SuperTrend side, the last brick's colour and how many in a row (each the middle of the five). `shift` then moves all
    five together, by 25ths of a brick. Off = one set of bricks.
SuperTrend
    The app's one `st_bb_rsi_engine.supertrend`, on the bricks (high / low = the brick's two ends). What a candle sees
    is the state after the last brick its close printed.
Entry, at a candle's close, at that close — a price that traded, not the brick's own level
    'flip'   SuperTrend turned on this candle: green → BUY (CE), red → SELL (PE).
    'trend'  also when the bricks turn back to the trend's colour after a pullback, SuperTrend unchanged.
Entry filters (2026-12-20, all off by default; a signal that fails one takes no slot)
    `day_range`  the entry close is beyond the previous session's high (BUY) / low (SELL).
    `max_adx`    ADX(14) of the last closed 5-minute candle is under this: a trend just starting, not one already run.
    `fresh`      yesterday closed on the other side of its 5-day EMA: the move is not already stretched.
Exit
    SuperTrend turning against the trade, or `exit_bricks` bricks in a row against it, both at a candle's close;
    an optional target of `target_bricks` bricks touched on 1-minute bars; the square-off. One trade at a time, and a
    turn may close one trade and open the opposite one at the same close.
"""
from __future__ import annotations

import itertools
from typing import Any, Callable, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from trading_app.Backtest.cpr_stack_engine import score, session_only

INTERVALS = {'3minute': 3, '5minute': 5}             # 1 minute was dropped on 2026-12-20 (the user)
DEFAULTS: Dict[str, Any] = {
    'brick': 0.1, 'brick_unit': 'pct', 'st_period': 10, 'st_mult': 3.0, 'entry_rule': 'flip', 'direction': 'both',
    'exit_bricks': 0, 'target_bricks': 0.0, 'entry_start': '09:20', 'entry_end': '14:30', 'square_off': '15:15',
    'max_trades': 3, 'day_range': False, 'max_adx': 0.0, 'fresh': False, 'shift': 0, 'vote': False,
}
SHIFTS = (0, 1, 2, 3, 4)
SWEEP_GRID: Dict[str, Tuple] = {
    'brick': (0.1, 0.15, 0.2, 0.3, 0.35, 0.4, 0.5),
    'st': ((10, 1.5), (7, 2.0), (10, 2.0), (10, 3.0), (14, 3.0)),
    'entry_rule': ('flip', 'trend'),
    'exit_bricks': (0, 2),
    'target_bricks': (0.0, 3.0, 6.0),
    'direction': ('both', 'buy', 'sell'),
    'max_trades': (1, 2, 3, 5),
    'day_range': (False, True),
    'max_adx': (0.0, 25.0),
    'fresh': (False, True),
}
SWEPT = ('brick', 'st_period', 'st_mult', 'entry_rule', 'exit_bricks', 'target_bricks', 'direction', 'max_trades',
         'day_range', 'max_adx', 'fresh')
# (stop %, breakeven at %, lock %) on the option premium, tried for every priced board row beside the page's own. Every one
# has a stop: without it one trade has lost ₹16,652 a lot.
PREMIUM_EXITS = ((25.0, 0.0, 0.0), (35.0, 0.0, 0.0), (25.0, 15.0, 3.0), (25.0, 20.0, 3.0), (30.0, 15.0, 3.0), (30.0, 20.0, 3.0))
FAMILY = 3
MIN_TRADES = 30          # ...and one trade per ten sessions (min_trades)
COST_PCT = 0.01          # of price, a trade: the index-point search's stand-in for brokerage and slippage (≈2.5 NIFTY pts)
SESSION_OPEN, SESSION_CLOSE = 9 * 60 + 15, 15 * 60 + 30


def _hm(s: str) -> int:
    return int(s[:2]) * 60 + int(s[3:5])


def _supertrend(high: np.ndarray, low: np.ndarray, close: np.ndarray, period: int, mult: float) -> Tuple[np.ndarray, np.ndarray]:
    """`st_bb_rsi_engine.supertrend`, number for number (a test holds it), on plain floats: the search runs it thousands of
    times and reading numpy arrays one cell at a time was half its time. The shared one is the live algos': left alone."""
    n = len(close)
    line, direction = np.full(n, np.nan), np.zeros(n, dtype=int)
    if n < period:
        return line, direction
    prev = np.concatenate(([np.nan], close[:-1]))
    tr = np.maximum.reduce([high - low, np.abs(high - prev), np.abs(low - prev)])
    tr[0] = high[0] - low[0]
    atr, first = float(np.nanmean(tr[:period])), period - 1
    tr, hl2, c = tr.tolist(), ((high + low) / 2.0).tolist(), close.tolist()
    up, dn, d = hl2[first] - mult * atr, hl2[first] + mult * atr, 1
    lines, dirs = [up], [1]
    for i in range(first + 1, n):
        atr = (atr * (period - 1) + tr[i]) / period
        u, v, x, px = hl2[i] - mult * atr, hl2[i] + mult * atr, c[i - 1], c[i]
        u2 = (u if u > up else up) if x > up else u
        v2 = (v if v < dn else dn) if x < dn else v
        if d == -1 and px > dn:
            d = 1
        elif d == 1 and px < up:
            d = -1
        up, dn = u2, v2
        lines.append(up if d == 1 else dn)
        dirs.append(d)
    line[first:], direction[first:] = lines, dirs
    return line, direction


def build_bricks(closes: np.ndarray, sizes: np.ndarray, shift: float = 0) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(open, close, count): the bricks `closes` print, and how many exist after each close. `sizes[i]` = the brick
    size in force at close i. The first close, plus `shift` fifths of a brick, is the starting level; it prints nothing."""
    bo: List[float] = []
    bc: List[float] = []
    count = np.zeros(len(closes), dtype=int)
    if not len(closes):
        return np.array(bo), np.array(bc), count
    top = bot = float(closes[0]) + float(sizes[0]) * shift / len(SHIFTS)                 # the last brick's two ends (equal before the first brick)
    for i, (px, size) in enumerate(zip(closes.tolist(), sizes.tolist())):
        eps = size * 1e-9
        while px >= top + size - eps:            # up: one brick above the last one's top
            bo.append(top)
            bot, top = top, top + size
            bc.append(top)
        while px <= bot - size + eps:            # down: one below its bottom (from a green brick, two from its close)
            bo.append(bot)
            top, bot = bot, bot - size
            bc.append(bot)
        count[i] = len(bc)
    return np.array(bo), np.array(bc), count


class Prep:
    """One set of candles and everything the settings share on it: brick sets and SuperTrend states, each built once."""

    def __init__(self, bars: pd.DataFrame, minutes: pd.DataFrame, bar_minutes: int):
        bars, minutes = session_only(bars.sort_index(), minutes, bar_minutes)
        hm = bars.index.hour * 60 + bars.index.minute
        bars = bars[(hm >= SESSION_OPEN) & (hm < SESSION_CLOSE)]
        self.idx, self.c = bars.index, bars['close'].to_numpy(float)
        self.step = pd.Timedelta(minutes=bar_minutes)
        self.endm = np.minimum(np.asarray(self.idx.hour * 60 + self.idx.minute, dtype=int) + bar_minutes, SESSION_CLOSE)
        codes, sess = pd.factorize(self.idx.normalize())
        self.day = codes
        self.days = np.array([d.strftime('%Y-%m-%d') for d in sess])
        self.last_of_day = np.append(codes[1:] != codes[:-1], True) if len(codes) else np.array([], bool)
        ends = self.c[self.last_of_day] if len(codes) else np.array([])
        # the previous session's close, for the day's brick size (the first session has only its own first candle)
        self.prev_close = np.concatenate((self.c[:1], ends[:-1]))[codes] if len(codes) else np.array([])
        self.mi = minutes.index
        self.mh, self.ml = minutes['high'].to_numpy(float), minutes['low'].to_numpy(float)
        self.m_from = self.mi.searchsorted(self.idx)                  # each candle's first minute
        self.mc = minutes['close'].to_numpy(float)
        self._filters: Optional[Dict[str, np.ndarray]] = None
        self._bricks: Dict[Tuple, Tuple] = {}
        self._states: Dict[Tuple, Dict[str, np.ndarray]] = {}
        self._tables: Dict[Tuple, Dict[str, np.ndarray]] = {}

    def sizes(self, brick: float, unit: str) -> np.ndarray:
        return np.full(len(self.c), float(brick)) if unit == 'pts' else self.prev_close * float(brick) / 100.0

    def bricks(self, brick: float, unit: str, shift: float = 0) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
        k = (float(brick), unit, round(float(shift), 4))
        if k not in self._bricks:
            self._bricks[k] = build_bricks(self.c, self.sizes(brick, unit), k[2])
        return self._bricks[k]

    def state(self, p: Dict[str, Any]) -> Dict[str, np.ndarray]:
        """Per candle, after its close: `dir` (+1 / −1, 0 = not ready), `line`, `colour` of the last brick and `run`,
        how many of that colour in a row. With `vote`, each is the middle of five brick starts."""
        k = (float(p['brick']), p['brick_unit'], int(p['st_period']), float(p['st_mult']), int(p['shift']), bool(p['vote']))
        if k in self._states:
            return self._states[k]
        if p['vote']:
            five = [self._one(*k[:4], k[4] / len(SHIFTS) + s) for s in SHIFTS]
            run = np.median([x['colour'] * x['run'] for x in five], axis=0).astype(int)
            self._states[k] = {'dir': np.median([x['dir'] for x in five], axis=0).astype(int),
                               'line': np.median([x['line'] for x in five], axis=0), 'colour': np.sign(run), 'run': np.abs(run)}
        else:
            self._states[k] = self._one(*k[:5])
        return self._states[k]

    def _one(self, brick: float, unit: str, st_period: int, st_mult: float, shift: float) -> Dict[str, np.ndarray]:
        """`state` on one set of bricks."""
        bo, bc, count = self.bricks(brick, unit, shift)
        n = len(self.c)
        if not len(bc):
            zero = np.zeros(n, int)
            return {'dir': zero, 'line': np.full(n, np.nan), 'colour': zero, 'run': zero}
        line, direction = _supertrend(np.maximum(bo, bc), np.minimum(bo, bc), bc, st_period, st_mult)
        colour = np.where(bc > bo, 1, -1)
        starts = np.concatenate(([True], colour[1:] != colour[:-1]))
        pos = np.arange(len(bc))
        run = pos - np.maximum.accumulate(np.where(starts, pos, 0)) + 1
        at, has = np.maximum(count - 1, 0), count > 0
        return {'dir': np.where(has, direction[at], 0), 'line': np.where(has, line[at], np.nan),
                'colour': np.where(has, colour[at], 0), 'run': np.where(has, run[at], 0)}

    def forget(self) -> None:
        """Drop the tables: five brick starts of them are too much to keep in the live process."""
        self._tables.clear()
        self._states.clear()
        self._bricks.clear()

    def filters(self) -> Dict[str, np.ndarray]:
        """Per candle, at its close: `beyond` (+1 above the previous session's high, −1 below its low, 0 inside), `adx`
        (of the last 5-minute candle closed by then) and `stretch` (side of yesterday's close to its 5-day EMA)."""
        if self._filters is None:
            m = pd.DataFrame({'high': self.mh, 'low': self.ml, 'close': self.mc}, index=self.mi)
            m = m[m.index.hour * 60 + m.index.minute >= SESSION_OPEN]          # a feed's stray pre-open minutes
            how = {'high': 'max', 'low': 'min', 'close': 'last'}
            daily = m.groupby(m.index.normalize()).agg(how)
            prev = daily.shift(1).reindex(self.idx.normalize())
            ema = daily['close'].ewm(span=5).mean()
            stretch = np.sign(daily['close'] - ema).shift(1).reindex(self.idx.normalize())
            f = m.groupby(m.index.floor('5min')).agg(how)
            adx = _adx(f)
            # a 5-minute candle is closed when its last minute is: 09:20 reads 09:15's, 09:21 still does
            closes = self.idx.normalize() + pd.to_timedelta(self.endm, unit='m') - pd.Timedelta(minutes=5)
            at = f.index.searchsorted(closes, side='right') - 1
            self._filters = {
                'beyond': np.where(self.c > prev['high'].to_numpy(), 1, np.where(self.c < prev['low'].to_numpy(), -1, 0)),
                'adx': np.where(at >= 0, adx[np.maximum(at, 0)], np.nan), 'stretch': np.nan_to_num(stretch.to_numpy())}
        return self._filters


def _adx(f: pd.DataFrame, n: int = 14) -> np.ndarray:
    rma = lambda x: x.ewm(alpha=1 / n, adjust=False).mean()
    up, dn, pc = f['high'].diff(), -f['low'].diff(), f['close'].shift()
    tr = rma(pd.concat([f['high'] - f['low'], (f['high'] - pc).abs(), (f['low'] - pc).abs()], axis=1).max(axis=1))
    plus = 100 * rma(up.where((up > dn) & (up > 0), 0.0)) / tr
    minus = 100 * rma(dn.where((dn > up) & (dn > 0), 0.0)) / tr
    return rma(100 * (plus - minus).abs() / (plus + minus)).to_numpy()


def _allowed(pr: Prep, p: Dict[str, Any], t: Dict[str, np.ndarray]) -> np.ndarray:
    """The table's rows the direction and the entry filters let through."""
    i, side = t['i'], t['side']
    want = {'buy': 1, 'sell': -1}.get(p['direction'], 0)
    ok = side == want if want else np.ones(len(i), bool)
    if p['day_range'] or p['fresh'] or float(p['max_adx']) > 0:
        f = pr.filters()
        if p['day_range']:
            ok &= f['beyond'][i] == side
        if p['fresh']:
            ok &= f['stretch'][i] == -side
        if float(p['max_adx']) > 0:
            ok &= f['adx'][i] < float(p['max_adx'])         # not ready (NaN) = no trade
    return ok


def _next_true(mask: np.ndarray) -> np.ndarray:
    """For each i, the first k > i with mask[k]; len(mask) when there is none."""
    n = len(mask)
    nxt = np.minimum.accumulate(np.where(mask, np.arange(n), n)[::-1])[::-1]
    return np.append(nxt[1:], n)


def _table(pr: Prep, p: Dict[str, Any]) -> Dict[str, np.ndarray]:
    """Every signal of the settings in time order, each with the trade it would be: candle `i`, `side`, exit candle `k`,
    exit price `px`, `pnl` in index points, `why`, and the target's minute (`tm`, −1 = none). Direction, filters and trades
    a day are read afterwards, so all their values share one table."""
    key = tuple(p[x] for x in ('brick', 'brick_unit', 'st_period', 'st_mult', 'entry_rule', 'exit_bricks',
                               'target_bricks', 'entry_start', 'entry_end', 'square_off', 'shift', 'vote'))
    if key in pr._tables:
        return pr._tables[key]
    s = pr.state(p)
    d, colour, run, c = s['dir'], s['colour'], s['run'], pr.c
    before = lambda a: np.concatenate(([0], a[:-1])) if len(a) else a
    d0, col0 = before(d), before(colour)
    sig = (d != d0) & (d0 != 0) & (d != 0)
    if p['entry_rule'] == 'trend':
        sig |= (d != 0) & (d == d0) & (colour == d) & (col0 == -d)
    square = pr.endm >= _hm(p['square_off'])
    sig &= (pr.endm >= _hm(p['entry_start'])) & (pr.endm <= _hm(p['entry_end'])) & ~square & ~pr.last_of_day
    i = np.nonzero(sig)[0]
    side = d[i]
    end_day, n_ex = square | pr.last_of_day, int(p['exit_bricks'])
    k = np.zeros(len(i), int)
    why = np.empty(len(i), object)
    for sd in (1, -1):
        flip = d == -sd
        back = (colour == -sd) & (run >= n_ex) if n_ex > 0 else np.zeros(len(c), bool)
        m = side == sd
        k[m] = _next_true(flip | back | end_day)[i[m]]
        why[m] = np.where(flip[k[m]], 'ST flip', np.where(back[k[m]], 'Brick reversal', f"Square-off {p['square_off']}"))
    px, tm = c[k].copy() if len(i) else np.array([]), np.full(len(i), -1)
    if float(p['target_bricks']) > 0 and len(i):
        tgt = c[i] + side * float(p['target_bricks']) * pr.sizes(p['brick'], p['brick_unit'])[i]
        m_end = np.append(pr.m_from[1:], len(pr.mi))
        for n in range(len(i)):
            a, b = pr.m_from[i[n] + 1], m_end[k[n]]
            hit = pr.mh[a:b] >= tgt[n] if side[n] > 0 else pr.ml[a:b] <= tgt[n]
            j = int(hit.argmax()) if b > a else 0
            if b > a and hit[j]:
                tm[n], px[n], why[n] = a + j, tgt[n], 'Target'
                k[n] = int(pr.m_from.searchsorted(a + j, side='right')) - 1
    pr._tables[key] = {'i': i, 'side': side, 'k': k, 'px': px, 'pnl': (px - c[i]) * side, 'why': why, 'tm': tm}
    return pr._tables[key]


def _taken(pr: Prep, t: Dict[str, np.ndarray], p: Dict[str, Any], lo: int, hi: int,
           blocked: Callable[[int], bool]) -> Tuple[np.ndarray, np.ndarray, List[int]]:
    """(rows of the table traded with no daily limit, each one's number in its day, rows set aside by an event).
    A limit of N trades a day is then the rows numbered ≤ N: later trades never change earlier ones."""
    rows, nth, aside = [], [], []
    free, day, num = -1, -1, 0
    ok = np.nonzero(_allowed(pr, p, t) & (t['i'] >= lo) & (t['i'] < hi))[0]
    for n, i, k in zip(ok.tolist(), t['i'][ok].tolist(), t['k'][ok].tolist()):
        if i < free:
            continue
        if blocked(i):
            aside.append(n)                       # holds no slot
            continue
        if pr.day[i] != day:
            day, num = pr.day[i], 0
        num += 1
        rows.append(n)
        nth.append(num)
        free = k                                  # the exit candle's own close may open the next trade
    return np.array(rows, int), np.array(nth, int), aside


def _entry_stamp(pr: Prep, i: int) -> pd.Timestamp:
    return pr.idx[i].normalize() + pd.Timedelta(minutes=int(pr.endm[i]))


def _trade(pr: Prep, p: Dict[str, Any], t: Dict[str, np.ndarray], n: int) -> Dict[str, Any]:
    i, k, long = int(t['i'][n]), int(t['k'][n]), t['side'][n] > 0
    px, out, pnl = float(pr.c[i]), float(t['px'][n]), float(t['pnl'][n])
    hit = int(t['tm'][n]) >= 0
    ent = _entry_stamp(pr, i)
    end = pr.mi[int(t['tm'][n])] if hit else _entry_stamp(pr, k)
    size = float(pr.sizes(p['brick'], p['brick_unit'])[i])
    sl = float(pr.state(p)['line'][i])
    tgt = float(p['target_bricks'])
    return {
        'signal_date': pr.idx[i].strftime('%Y-%m-%d %H:%M'),
        'entry_time': ent.strftime('%Y-%m-%d %H:%M:%S'), 'exit_time': end.strftime('%Y-%m-%d %H:%M:%S'),
        'direction': 'BUY' if long else 'SELL', 'type': 'Long' if long else 'Short',
        'entry_price': round(px, 2), 'exit_price': round(out, 2), 'level': round(px, 2), 'sl_price': round(sl, 2),
        'target_price': round(px + (tgt if long else -tgt) * size, 2) if tgt > 0 else None,
        'pnl': round(pnl, 2), 'pnl_pct': round(pnl / px * 100, 2) if px else 0.0,
        'result': 'WIN' if pnl > 0 else ('LOSS' if pnl < 0 else 'SCRATCH'), 'exit_reason': str(t['why'][n]),
        'days_held': 0, 'brick_points': round(size, 2), 'intrabar_entry': False, 'intrabar_exit': hit,
    }


def _blocker(pr: Prep, event_for: Optional[Callable]) -> Callable[[int], bool]:
    if event_for is None:
        return lambda _i: False
    seen: Dict[int, bool] = {}

    def blocked(i: int) -> bool:
        if i not in seen:
            seen[i] = bool(event_for(_entry_stamp(pr, i).strftime('%Y-%m-%d %H:%M:%S')))
        return seen[i]
    return blocked


def _range(pr: Prep, start: str, end: str) -> Tuple[int, int]:
    return (int(pr.idx.searchsorted(pd.Timestamp(start))),
            int(pr.idx.searchsorted(pd.Timestamp(end) + pd.Timedelta(days=1))))


def run(pr: Prep, start: str, end: str, excluded: Optional[List[Dict[str, Any]]] = None,
        event_for: Optional[Callable] = None, **params) -> List[Dict[str, Any]]:
    """Trades in index points, entries from `start` to `end`. An entry inside an event window goes to `excluded`
    (one a side a day) and takes no slot."""
    p = {**DEFAULTS, **{k: v for k, v in params.items() if v is not None}}
    t = _table(pr, p)
    rows, nth, aside = _taken(pr, t, p, *_range(pr, start, end), _blocker(pr, event_for))
    if excluded is not None and aside:
        from trading_app.Backtest.event_blackout_filter import reason
        seen = set()
        for n in aside:
            tr = _trade(pr, p, t, n)
            w = (tr['entry_time'][:10], tr['type'])
            if w not in seen:
                seen.add(w)
                excluded.append(dict(tr, event_blackout=reason(event_for(tr['entry_time']))))
    return [_trade(pr, p, t, n) for n in rows[nth <= int(p['max_trades'])].tolist()]


def combos() -> List[Dict[str, Any]]:
    keys = list(SWEEP_GRID)
    out = []
    for vals in itertools.product(*(SWEEP_GRID[k] for k in keys)):
        d = dict(zip(keys, vals))
        d['st_period'], d['st_mult'] = d.pop('st')
        out.append(d)
    return out


def middle(scores: List[float]) -> int:
    """Which of them is the middle one (the lower of two middles)."""
    return sorted(range(len(scores)), key=lambda n: scores[n])[(len(scores) - 1) // 2]


def sweep(pr: Prep, start: str, end: str, base: Dict[str, Any], event_for: Optional[Callable] = None,
          progress: Optional[Callable] = None, top: int = 15) -> Tuple[List[Dict[str, Any]], int]:
    """(the `top` settings, all with the majority vote, by their MIDDLE Score over the brick starts in SHIFTS, how many were tried). Scored on index
    points less COST_PCT a trade. Settings booking the same trades at every start are one row (`same`); each needs
    `min_trades` of the range's sessions at every start. A row: its settings in `d`, the middle start's figures in `points`."""
    cs = combos()
    lo, hi = _range(pr, start, end)
    blocked = _blocker(pr, event_for)
    need = min_trades(len(np.unique(pr.day[lo:hi])))
    got: List[List[Tuple]] = [[] for _ in cs]                     # per setting: (what it traded, its figures) per start
    for at, shift in enumerate(SHIFTS):
        walks: Dict[Tuple, Tuple] = {}
        scored: Dict[int, Dict[str, Any]] = {}
        for n, d in enumerate(cs):
            if progress and n % 500 == 0:
                progress(at * len(cs) + n, len(SHIFTS) * len(cs))
            if len(got[n]) < at:
                continue                                          # too few trades at an earlier start
            p = {**DEFAULTS, **base, **d, 'brick_unit': 'pct', 'vote': True, 'shift': shift}
            wk = tuple(d[k] for k in SWEPT if k != 'max_trades')
            if wk not in walks:
                t = _table(pr, p)
                walks[wk] = (t, *_taken(pr, t, p, lo, hi, blocked)[:2])
            t, rows, nth = walks[wk]
            rows = rows[nth <= d['max_trades']]
            if len(rows) >= need:
                i = t['i'][rows]
                sig = hash((i.tobytes(), t['k'][rows].tobytes(), np.round(t['px'][rows], 2).tobytes()))
                if sig not in scored:
                    scored[sig] = score(t['pnl'][rows] - pr.c[i] * COST_PCT / 100.0)
                got[n].append((sig, scored[sig]))
        pr.forget()
    found: Dict[Tuple, Dict[str, Any]] = {}
    for d, g in zip(cs, got):
        if len(g) < len(SHIFTS):
            continue
        sig = tuple(x[0] for x in g)
        if sig in found:
            found[sig]['same'] += 1
        else:
            found[sig] = {'d': {**d, 'brick_unit': 'pct', 'vote': True}, 'same': 1, 'points': g[middle([x[1]['score'] for x in g])][1]}
    best = sorted(found.values(), key=lambda r: (-r['points']['score'], -r['points']['net']))
    # at most FAMILY rows that differ only in the exit and the trades a day: near-copies would fill the whole list
    out, seen = [], {}
    for r in best:
        fam = tuple(r['d'][k] for k in SWEPT if k not in ('exit_bricks', 'target_bricks', 'max_trades'))
        seen[fam] = seen.get(fam, 0) + 1
        if seen[fam] <= FAMILY:
            out.append(r)
        if len(out) == top:
            break
    return out, len(cs)


def min_trades(sessions: int) -> int:
    """What a board row needs: a handful of lucky trades tops any ranking, so a longer range asks for more."""
    return max(MIN_TRADES, int(sessions) // 10)


def trade_key(t: Dict[str, Any]) -> Tuple:
    return (t['entry_time'], t['direction'], t['exit_time'], t['exit_price'])


def board_walk(minutes, bars, start: str, end: str, base: Dict[str, Any], top: int, star: Optional[Tuple[str, Dict[str, Any]]] = None,
               event_for: Optional[Callable] = None, progress: Optional[Callable] = None) -> Tuple[List[Tuple], int, Dict, Dict]:
    """The search of one Find Best Params board, before any option is priced: (rows, settings tried, pool, turn). `bars` = the candles
    of each timeframe; `star` = (timeframe, the page's own settings). A row is (its settings, its trades' keys at each brick start);
    `pool` = every trade by key; `turn` = the place of the first row that needs it."""
    rows, tried, pool, turn = [], 0, {}, {}
    for tf, mins in INTERVALS.items():
        prep = Prep(bars[tf], minutes, mins)
        unit = f"settings walked ({tf.replace('minute', ' min').strip()})"
        best, n = sweep(prep, start, end, base, event_for=event_for, top=top,
                        progress=(lambda d, t, _u=unit: progress(d, t, _u)) if progress else None)
        tried += n
        todo = [(r['d'], {'same': r['same'], 'index_net': r['points']['net']}) for r in best]
        if star and tf == star[0]:
            todo.append((star[1], {'star': True}))
        for place, (d, extra) in enumerate(todo):
            starts = []                                 # the row's trades at each brick start
            for shift in SHIFTS:
                trades = run(prep, start, end, event_for=event_for, **{**base, **d, 'shift': shift})
                for t in trades:
                    k = trade_key(t)
                    pool.setdefault(k, t)
                    turn[k] = min(turn.get(k, place), place)    # whole rows first, each timeframe's best row first
                starts.append([trade_key(t) for t in trades])
            rows.append(({**{k: d[k] for k in SWEPT}, 'brick_unit': d['brick_unit'], 'vote': d['vote'], 'timeframe': tf, **extra}, starts))
        prep.forget()
    return rows, tried, pool, turn
