"""1-Minute Option Scalp on NIFTY weekly options, sold (the video) or bought (2026-12-25).

From "1-Minute Scalping Strategy for Nifty Weekly Options", Darshan Rathod on Lemonn (youtube qtcuykoG8h8, Hindi). What he says:

* **Chart.** NIFTY spot, 1-minute candles. SMA 200, RSI 14 (65 / 35), ADX above 15. Intraday only.
* **Up side.** Price above the SMA, RSI under 35, ADX over 15: SELL a put. **Down side.** Price under the SMA, RSI over 65, ADX
  over 15: SELL a call. A dip in an up move, a bounce in a down move.
* **Option.** 100 points in the money from ATM: call strike = ATM − 100, put strike = ATM + 100. No hedge, one lot.
* **Expiry.** A put sold on Friday, Monday or Tuesday, and a call sold on Monday or Tuesday, uses next week's expiry; the
  other days this week's.
* **Exit.** Stop 10 % over the price sold at, target 40 % under it. Once 20 % is made the stop goes to the price sold at. RSI
  reaching the other side changes nothing. Flat at 15:24.
* **Time.** Nothing before the 09:29 candle has closed, no new trade after 15:00.
* **His figures**, one lot on about ₹2 lakh: 2023 ₹39,000 · 2024 ₹79,000 · 2025 ₹93,000 · 2026 ₹52,000.

Not in the video, so each is a box or a reading of mine: ADX length 14; ATM = the nearest 50; a candle's close decides and the
option is sold at the open of the next minute; one position at a time; after an exit the next candle that qualifies sells again
(`trigger='level'`; `'cross'` waits for RSI to cross its level afresh); ₹ costs and slippage. His expiry days are for a Tuesday
expiry. `expiry_rule='video'` reads them as sessions left to the expiry (put: 2 or fewer → next week, call: 1 or fewer), which is
the same days since September 2025 and the matching ones in the Thursday years; `'weekday'` takes his weekdays as spoken.

A minute that touches both the stop and the target counts as the stop; a stop or target the minute opened past fills at that
open; the stop moved to cost works from the next minute. Pure: nothing here reaches a broker or the network.

Six settings that are NOT the video's (2026-12-25 and 26, all off in DEFAULTS, the page opens with PAGE_FILTERS): `trail_pct`, once the
stop is at cost it also follows the lowest price of the minutes before, that % of the price sold at above it; `max_loss_pts`, the stop
is never further than this many points; `min_gap_pct`, NIFTY at least this % away from the SMA; `min_range`, NIFTY has already moved
this many times its average range of the 10 sessions before; `cooldown`, minutes without a sale after a trade that made nothing;
`vix_mins`, no sale while India VIX is higher than that many minutes before (options are getting dearer). The page also sells its last
option earlier and leaves later than he does (14:45, 15:28).

`symbol` (2026-12-26, not the video's either): 'SENSEX' runs the same rule on SENSEX weekly options, 'BOTH' on the two as one account,
each with one position at a time of its own. Distances are always given in NIFTY points; INDEX has what they are on SENSEX.

`action` (2026-12-26, not the video's either): 'buy' takes the same signal by BUYING the other option, 100 points in the money: a call on
the up side, a put on the down side. Stop, target, cost, trail and max loss are the same percentages the other way round. 'both' does
the two at every signal, each with one position at a time of its own. `side` is the side of the SMA, named after the option SOLD there:
'pe' = above it (sell PE / buy CE), 'ce' = below it (sell CE / buy PE). The page's filters were chosen on selling.
"""
from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

from trading_app.Backtest.index_contrib_engine import N_MIN, OPEN_MIN, _hm, _stamp, _stats, score_of

DEFAULTS = dict(symbol='NIFTY', action='sell', sma_len=200, rsi_len=14, rsi_hi=65.0, rsi_lo=35.0, adx_len=14, adx_min=15.0, side='both', trigger='level', itm_pts=100,
                expiry_rule='video', sl_pct=10.0, target_pct=40.0, lock_pct=20.0, entry_from='09:30', entry_until='15:00',
                square_off='15:24', slippage_pct=0.0, trail_pct=0.0, max_loss_pts=0.0, min_gap_pct=0.0, min_range=0.0, cooldown=0, vix_mins=0)
PAGE_FILTERS = dict(trail_pct=20.0, max_loss_pts=50.0, min_gap_pct=0.05, min_range=0.5, cooldown=15, vix_mins=8)
PAGE_TIMES = dict(entry_until='14:45', square_off='15:28')               # the page opens with both
SIDES = ('both', 'pe', 'ce')
ACTIONS = ('sell', 'buy', 'both')
TRIGGERS = ('level', 'cross')
EXPIRY_RULES = ('video', 'weekday', 'current', 'next')
STEP = 50
# 100-point strikes on SENSEX, which stands about 3.3 times higher: 100 NIFTY points in the money = 300, a 50-point stop = 165
INDEX = {'NIFTY': dict(step=STEP, itm=1, points=1.0), 'SENSEX': dict(step=100, itm=3, points=3.3)}
SYMBOLS = ('NIFTY', 'SENSEX', 'BOTH')
LATE = 2                        # minutes the option may go without a trade after the signal and still be sold
MIN_TRADES = 60                 # of a board row, or one a week when that is more
RANGE_DAYS = 10
NEXT_DAYS = {'PE': (4, 0, 1), 'CE': (0, 1)}          # his weekdays for next week's expiry (Monday = 0)
NEXT_LEFT = {'PE': 2, 'CE': 1}                       # the same as sessions left to the expiry

SWEEP_GRID: Dict[str, Tuple] = dict(
    rsi_hi=(60.0, 65.0, 70.0), adx_min=(0.0, 15.0, 20.0, 25.0), side=SIDES, trigger=TRIGGERS, min_gap_pct=(0.0, 0.05), min_range=(0.0, 0.5),
    vix_mins=(0, 8), sl_pct=(10.0, 15.0, 20.0), target_pct=(40.0, 60.0, 0.0), lock_pct=(0.0, 15.0, 20.0), trail_pct=(0.0, 20.0), max_loss_pts=(0.0, 50.0),
    cooldown=(0, 15))
_ENTRY = ('rsi_hi', 'adx_min', 'trigger', 'min_gap_pct', 'min_range', 'vix_mins', 'side')
_EXIT = ('sl_pct', 'target_pct', 'lock_pct', 'trail_pct', 'max_loss_pts')
SWEPT = ('action', 'rsi_hi', 'rsi_lo', 'adx_min', 'side', 'trigger', *_EXIT, 'min_gap_pct', 'min_range', 'cooldown', 'vix_mins')      # rsi_lo = 100 − rsi_hi

Bars = np.ndarray               # 4 × 375 open / high / low / close, NaN where the option did not trade
Contract = Tuple                                     # (expiry, strike, 'CE' | 'PE'), and the index's name when it is not NIFTY


class NotRead(Exception):
    """An option session that is not saved and could not be asked for."""


# ── The index ────────────────────────────────────────────────────────────────

@dataclass
class Day:
    day: date
    close: np.ndarray                                # 375 each, NaN where a minute is missing
    sma: np.ndarray
    rsi: np.ndarray
    adx: np.ndarray
    expiry: Dict[str, date] = field(default_factory=dict)
    moved: Optional[np.ndarray] = None                # the day's range up to each candle ÷ the average range of the sessions before
    vix: Optional[np.ndarray] = None                  # India VIX's minute closes, the last one carried over a missing minute
    symbol: str = 'NIFTY'


def index_days(df: pd.DataFrame, p: Dict[str, Any], start: date, end: date) -> List[Day]:
    """Sessions of [start, end] off 1-minute candles that begin well before `start`: the lines run on across sessions, as a
    chart draws them."""
    from trading_app.Backtest.ma_htf_engine import adx
    from trading_app.Backtest.st_bb_rsi_engine import rsi
    minute = (df.index.hour * 60 + df.index.minute).to_numpy() - OPEN_MIN
    keep = (minute >= 0) & (minute < N_MIN)
    df, minute = df[keep], minute[keep]
    h, l, c = (df[k].to_numpy(float) for k in ('high', 'low', 'close'))
    lines = np.stack([c, pd.Series(c).rolling(int(p['sma_len'])).mean().to_numpy(), rsi(c, int(p['rsi_len'])), adx(h, l, c, int(p['adx_len']))])
    day_of = df.index.normalize().to_numpy()
    out, ranges = [], []
    for d in np.unique(day_of):
        when = pd.Timestamp(d).date()
        at = day_of == d
        if not (minute[at] < 15).any():
            continue                                 # an evening (Muhurat) session
        so_far = np.maximum.accumulate(h[at]) - np.minimum.accumulate(l[at])
        usual = float(np.mean(ranges[-RANGE_DAYS:])) if len(ranges) >= RANGE_DAYS else 0.0
        ranges.append(float(so_far[-1]))
        if not start <= when <= end:
            continue
        grid = np.full((4, N_MIN), np.nan)
        grid[:, minute[at]] = lines[:, at]
        moved = np.full(N_MIN, np.nan)
        moved[minute[at]] = so_far / usual if usual else np.nan
        out.append(Day(when, *grid, moved=moved if usual else None))
    return out


def sessions_left(day: date, expiry: date, sessions: Sequence[date]) -> int:
    """Trading days from `day` to `expiry`, 0 on the expiry day. Days the calendar does not reach yet: weekdays."""
    held, last = set(sessions), sessions[-1]
    span = (day + timedelta(days=n) for n in range(1, (expiry - day).days + 1))
    return sum(1 for d in span if (d in held if d <= last else d.weekday() < 5))


def uses_next(rule: str, side: str, day: date, expiry: date, sessions: Sequence[date]) -> bool:
    """Does a `side` sold on `day` take the expiry after `expiry` (the week's own)?"""
    if rule == 'video':
        return sessions_left(day, expiry, sessions) <= NEXT_LEFT[side]
    if rule == 'weekday':
        return day.weekday() in NEXT_DAYS[side]
    return rule == 'next'


def signals(d: Day, p: Dict[str, Any]) -> np.ndarray:
    """Per candle: 1 = up (sell a put / buy a call), −1 = down (sell a call / buy a put), 0 = nothing, on the candle's close. Only candles whose NEXT minute may sell."""
    lo, hi = float(p['rsi_lo']), float(p['rsi_hi'])
    with np.errstate(invalid='ignore'):
        strong = d.adx > float(p['adx_min'])
        put, call = d.rsi < lo, d.rsi > hi
        if p['trigger'] == 'cross':
            before = np.concatenate(([np.nan], d.rsi[:-1]))
            put, call = put & (before >= lo), call & (before <= hi)
        if p.get('min_gap_pct'):
            strong = strong & (np.abs(d.close / d.sma - 1) * 100 > float(p['min_gap_pct']))
        if p.get('min_range') and d.moved is not None:
            strong = strong & (d.moved > float(p['min_range']))
        n = int(p.get('vix_mins') or 0)
        if n and d.vix is not None:                  # not known: trades
            strong = strong & ~(d.vix > np.concatenate((d.vix[:n], d.vix[:-n])))
        out = np.where((d.close > d.sma) & put & strong, 1, np.where((d.close < d.sma) & call & strong, -1, 0))
    if p['side'] == 'pe':
        out[out < 0] = 0
    elif p['side'] == 'ce':
        out[out > 0] = 0
    out[:max(0, _hm(p['entry_from']) - 1)] = 0
    out[_hm(p['entry_until']):] = 0
    return out


def actions(p: Dict[str, Any]) -> Tuple[str, ...]:
    a = p.get('action') or 'sell'
    return ('sell', 'buy') if a == 'both' else (a,)


def option_of(sig: int, action: str) -> str:
    return 'PE' if (sig > 0) == (action == 'sell') else 'CE'


def contract_of(d: Day, i: int, side: str, itm: int) -> Contract:
    ix = INDEX[d.symbol]
    atm = int(np.floor(d.close[i] / ix['step'] + 0.5)) * ix['step']
    con = d.expiry[side], atm + itm * ix['itm'] * (-1 if side == 'CE' else 1), side
    return con if d.symbol == 'NIFTY' else (*con, d.symbol)


def cap_of(d: Day, max_loss_pts: float) -> float:
    """Max loss in the option points of the day's index."""
    return float(max_loss_pts or 0) * INDEX[d.symbol]['points']


# ── One option ──────────────────────────────────────────────────────────

def _first(mask: np.ndarray) -> int:
    k = int(mask.argmax()) if len(mask) else 0
    return k if len(mask) and mask[k] else -1


def sell(bars: Bars, i: int, sq: int) -> Optional[Tuple[int, float]]:
    """(minute, price) of the first option bar after signal candle `i`, at its open; None when it did not trade in time."""
    for m in range(i + 1, min(i + 2 + LATE, sq)):
        if not np.isnan(bars[0, m]):
            return m, float(bars[0, m])
    return None


def mirrored(bars: Bars) -> Bars:
    """The prices negated: buying at 100 is selling at −100, so `sell` and `exit_of` serve a bought option too."""
    return -bars[[0, 2, 1, 3]]


def exit_of(bars: Bars, m: int, px: float, sl_pct: float, target_pct: float, lock_pct: float, sq: int, trail_pct: float = 0.0,
            max_loss_pts: float = 0.0, seen: Optional[Dict[Any, Any]] = None) -> Tuple[int, float, str]:
    """(minute, price, reason) of buying back an option sold at `px` at the open of minute `m`. `seen`: a dict kept by a caller that
    asks for many settings of the SAME sale, so each level is looked for once. A bought option: `mirrored` bars and a price under 0."""
    w = 1 if px >= 0 else -1                         # a percentage of the price, whichever way it is written
    seen = {} if seen is None else seen
    if 0 not in seen:
        seen[0] = bars[0, m:sq], bars[1, m:sq], bars[2, m:sq]
    o, h, l = seen[0]
    n = len(o)

    def hit(key, find) -> int:
        k = seen.get(key)
        if k is None:
            with np.errstate(invalid='ignore'):
                k = find()
            k = seen[key] = n if k < 0 else k
        return k
    levels = ([px * (1 + w * sl_pct / 100)] if sl_pct else []) + ([px + max_loss_pts] if max_loss_pts else [])
    stop, why = min(levels, default=np.inf), 'Stop'
    s = hit(('s', stop), lambda: _first(h >= stop)) if levels else n
    t = hit(('l', target_pct), lambda: _first(l <= px * (1 - w * target_pct / 100))) if target_pct else n
    if lock_pct:
        k = hit(('l', lock_pct), lambda: _first(l <= px * (1 - w * lock_pct / 100)))
        if k < s and k < t:                          # from the next minute the stop is the price sold at, or closer when it trails
            if ('c', k, trail_pct) not in seen:
                level = np.full(n - k - 1, px)
                if trail_pct:
                    level = np.minimum(level, np.fmin.accumulate(l)[k:-1] + w * px * trail_pct / 100)
                with np.errstate(invalid='ignore'):
                    c = _first(h[k + 1:] >= level)
                seen['c', k, trail_pct] = (n, px) if c < 0 else (k + 1 + c, float(level[c]))
            s, stop = seen['c', k, trail_pct]
            why = 'Stop at cost' if stop >= px else 'Trailing stop'
    if s < n and s <= t:
        return m + s, max(stop, float(o[s])) if s else stop, why
    if t < n:
        level = px * (1 - w * target_pct / 100)
        return m + t, min(level, float(o[t])) if t else level, 'Target'
    if 'end' not in seen:
        k = next((k for k in range(sq, N_MIN) if not np.isnan(bars[0, k])), -1)            # flat at the open of the square-off minute
        if k >= 0:
            seen['end'] = k, float(bars[0, k]), 'Square-off'
        else:                                        # it did not trade again: its last price
            k = max(int(np.flatnonzero(~np.isnan(bars[3]))[-1]), m)
            seen['end'] = k, float(bars[3, k]), 'Square-off'
    return seen['end']


def level_now(px: float, p: Dict[str, Any], cap: float, low: Optional[float]) -> Tuple[float, str, Optional[float]]:
    """(stop, its name, target) of an option sold at `px`, for the minute after the ones whose lowest price is `low` (None: the first
    minute). `exit_of` said one minute at a time, for algo/one_min_scalp; a test holds the two equal."""
    levels = ([px * (1 + p['sl_pct'] / 100)] if p['sl_pct'] else []) + ([px + cap] if cap else [])
    stop, why = min(levels, default=float('inf')), 'Stop'
    if p['lock_pct'] and low is not None and low <= px * (1 - p['lock_pct'] / 100):
        stop = min(px, low + px * p['trail_pct'] / 100) if p.get('trail_pct') else px
        why = 'Stop at cost' if stop >= px else 'Trailing stop'
    return stop, why, px * (1 - p['target_pct'] / 100) if p['target_pct'] else None


Reader = Callable[[Contract, date], Optional[Bars]]  # None = the option did not trade that day; raises NotRead


def run_day(d: Day, p: Dict[str, Any], read: Reader) -> Tuple[List[Dict[str, Any]], int]:
    """(the day's trades, signals passed over because the option had no price). One position at a time, one of each with action 'both'."""
    if p.get('action') == 'both':
        a, b = (run_day(d, {**p, 'action': x}, read) for x in actions(p))
        return sorted(a[0] + b[0], key=lambda t: t['entry_time']), a[1] + b[1]
    action = actions(p)[0]
    w = 1 if action == 'sell' else -1
    sig, sq = signals(d, p), _hm(p['square_off'])
    slip = float(p['slippage_pct']) / 100
    out, no_price, free = [], 0, 0                   # `free`: the first candle that may signal again
    for i in np.flatnonzero(sig):
        if i < free:
            continue
        side = option_of(sig[i], action)
        con = contract_of(d, i, side, int(p['itm_pts']))
        bars = read(con, d.day)
        if bars is not None and w < 0:
            bars = mirrored(bars)
        got = sell(bars, i, sq) if bars is not None else None
        if got is None:
            no_price += 1
            continue
        m, raw = got
        px = raw * (1 - w * slip)
        x, out_px, why = exit_of(bars, m, px, p['sl_pct'], p['target_pct'], p['lock_pct'], sq, p.get('trail_pct', 0),
                                 cap_of(d, p.get('max_loss_pts', 0)))
        out.append(_row(d, i, con, m, px, x, out_px * (1 + w * slip), why, p, 1 if sig[i] > 0 else -1))
        free = x                                     # the exit minute's own close may signal again
        if out[-1]['pnl'] <= 0:
            free += int(p.get('cooldown') or 0)
    return out, no_price


def _row(d: Day, i: int, con: Contract, m: int, px: float, x: int, out_px: float, why: str, p: Dict[str, Any],
         up: int) -> Dict[str, Any]:
    expiry, strike, side = con[:3]
    long, w = up > 0, 1 if px >= 0 else -1
    a, b = round(px, 2), round(out_px, 2)            # under 0 when the option was bought
    spot = lambda k: float(next((v for v in d.close[k::-1] if not np.isnan(v)), np.nan))
    i0, i1 = round(spot(i), 2), round(spot(x), 2)
    day = d.day.isoformat()
    stops = ([px * (1 + w * p['sl_pct'] / 100)] if p['sl_pct'] else []) + ([px + cap_of(d, p['max_loss_pts'])] if p.get('max_loss_pts') else [])
    return {
        'action': 'SELL' if w > 0 else 'BUY', 'symbol': d.symbol, 'type': 'Long' if long else 'Short', 'direction': 'BUY' if long else 'SELL', 'option_type': side, 'strike': strike,
        'expiry': expiry.isoformat(), 'entry_time': _stamp(day, m), 'exit_time': _stamp(day, x),
        'entry_premium': abs(a), 'exit_premium': abs(b), 'pnl': round(a - b, 2), 'pnl_pct': round((a - b) / abs(a) * 100, 2) if a else 0.0,
        'exit_reason': why, 'entry_price': i0, 'exit_price': i1, 'stock_pnl': round((i1 - i0) * (1 if long else -1), 2),
        'sl_price': max(0.0, round(w * min(stops), 2)) if stops else None,
        'target_price': round(w * px * (1 - w * p['target_pct'] / 100), 2) if p['target_pct'] else None,
        'rsi': round(float(d.rsi[i]), 1), 'adx': round(float(d.adx[i]), 1), 'sma': round(float(d.sma[i]), 2),
        'signal_candle': _stamp(day, i)[11:16], 'minutes_held': x - m}


# ── ⚡ Find Best Params ───────────────────────────────────────────────────────

def widest(p: Dict[str, Any], grid: Dict[str, Sequence]) -> Dict[str, Any]:
    """The loosest entry of the grid and of the page: every contract any row can sell is among its candles."""
    his = [*grid['rsi_hi'], p['rsi_hi']]
    return {**p, 'rsi_hi': min(his), 'rsi_lo': max(*(100 - x for x in grid['rsi_hi']), p['rsi_lo']), 'adx_min': min(*grid['adx_min'], p['adx_min']),
            'side': 'both', 'trigger': 'level', 'min_gap_pct': 0.0, 'min_range': 0.0, 'vix_mins': 0}


def contracts_for(d: Day, p: Dict[str, Any]) -> List[Contract]:
    """Every contract a qualifying candle of the day points at."""
    sig = signals(d, p)
    return sorted({contract_of(d, i, option_of(sig[i], a), int(p['itm_pts'])) for i in np.flatnonzero(sig) for a in actions(p)})


def combos(grid: Dict[str, Sequence]) -> Tuple[List[Dict[str, Any]], List[Tuple[float, ...]]]:
    """(entry settings, exit settings in _EXIT order). A lock at or past the target, or a trail without a lock, can never matter, so it
    is not a setting of its own."""
    entries = [dict(zip(_ENTRY, v)) for v in itertools.product(*(grid[k] for k in _ENTRY))]
    for e in entries:
        e['rsi_lo'] = 100 - e['rsi_hi']
    exits = {(sl, tgt, lock, trail if lock else 0.0, cap): 1 for sl, tgt, lock, trail, cap in itertools.product(*(grid[k] for k in _EXIT))
             if not (lock and tgt and lock >= tgt)}
    return entries, list(exits)


REASONS = ('Stop', 'Stop at cost', 'Trailing stop', 'Target', 'Square-off')
SALE_KEYS = ('symbol', 'action', 'option_type', 'strike', 'entry', 'entry_premium')        # entry: minutes since 1970, IST


def epoch(day: str, m: int) -> int:
    return (date.fromisoformat(day) - date(1970, 1, 1)).days * 1440 + OPEN_MIN + int(m)


def sale_of(symbol: str, action: str, side: str, strike: int, at: int, px: float) -> List[Any]:
    return [symbol, action.upper(), side, int(strike), at, px]


def book_of(trades: Sequence[Dict[str, Any]], sales: List[List[Any]]) -> List[Any]:
    """BACKTEST trades as a row's `book`; their entries are added to `sales`."""
    at = lambda s: epoch(s[:10], _hm(s[11:16]))
    out: List[Any] = []
    for t in trades:
        out += [len(sales), at(t['exit_time']), t['exit_premium'], REASONS.index(t['exit_reason'])]
        sales.append(sale_of(t['symbol'], t['action'], t['option_type'], t['strike'], at(t['entry_time']), t['entry_premium']))
    return out


def sweep(days: Sequence[Day], p: Dict[str, Any], read: Reader, qty: Any, cost: float, *, skip: Optional[Callable[[str], bool]] = None,
          grid: Optional[Dict[str, Sequence]] = None, keep: int = 100, keep_net: int = 50, min_trades: Optional[int] = None,
          progress: Optional[Callable[[int, int], None]] = None, books: bool = False) -> Dict[str, Any]:
    """Every setting of the grid over `days` (all of whose contracts `read` must have), each row equal to `run_day` of its settings
    booked at `qty` ({index: units}, or one number) and `cost` ₹ a trade. A setting the grid does not name is the page's. `skip(entry_time)` leaves a trade out, as
    BACKTEST's event days do.

    Each signal candle is sold once and bought back under every exit setting; an entry setting is then walked for all exits and
    cooldowns at once: `free[v]` is the first candle at which variant v may sell again.

    `books` (🧩 Combined): `sales` = every option entered, `SALE_KEYS` each, and each row's `book` = its trades as one flat list, four
    numbers a trade: which sale, exit time (minutes since 1970, IST), exit price, reason (its place in REASONS)."""
    grid = grid or SWEEP_GRID
    if p.get('action') == 'both':                    # half the board each, or the stronger one would fill it
        two = [sweep(days, {**p, 'action': a}, read, qty, cost, skip=skip, grid=grid, keep=keep // 2, keep_net=keep_net // 2, min_trades=min_trades, books=books,
                     progress=(lambda n, of, k=k: progress(n + k * of, 2 * of)) if progress else None) for k, a in enumerate(actions(p))]
        rows = sorted((r for t in two for r in t['rows']), key=lambda r: (-r['score'], -r['net']))
        if books:                                    # one list of sales: the buying ones after the selling ones
            first = len(two[0]['sales'])
            for r in rows:
                if r['action'] == 'buy':
                    r['book'] = [v + first if i % 4 == 0 else v for i, v in enumerate(r['book'])]
            two[0]['sales'] = two[0]['sales'] + two[1]['sales']
        return {**two[0], 'rows': rows, **{k: two[0][k] + two[1][k] for k in ('combos', 'profitable', 'distinct')}}
    action = actions(p)[0]
    w = 1 if action == 'sell' else -1
    grid = {k: tuple(grid.get(k) or (p.get(k, 0),)) for k in (*_ENTRY, *_EXIT, 'cooldown')}
    min_trades = min_trades or max(MIN_TRADES, len(days) // 5)
    entries, exits = combos(grid)
    cools = [int(c) for c in grid['cooldown']]
    nx, slip, sq = len(exits), float(p['slippage_pct']) / 100, _hm(p['square_off'])
    wait = np.repeat(np.asarray(cools, dtype=np.int32), nx)                # variant v = cooldown v // nx, exit v % nx
    out_at: List[np.ndarray] = []                    # per sale: exit minute, ₹ and reason under each exit setting
    money: List[np.ndarray] = []
    why: List[List[str]] = []
    when: List[str] = []
    sales: List[List[Any]] = []
    left: List[List[Tuple[int, float]]] = []         # `books`: per sale, exit minute and price under each exit setting
    paid: List[float] = []                           # ₹ of premium at the entry
    walked: List[List[Tuple[np.ndarray, np.ndarray]]] = [[] for _ in entries]              # per entry: (sales, sales × variants taken)
    sides = {'both': (1, -1), 'pe': (1,), 'ce': (-1,)}
    for n, d in enumerate(days):
        sold: Dict[int, int] = {}                    # signal candle → sale number, −1 when the option did not trade
        done: Dict[Tuple[int, ...], Tuple[np.ndarray, np.ndarray]] = {}
        skipped: Dict[int, bool] = {}
        day, last, sig = d.day.isoformat(), None, None
        for ei, e in enumerate(entries):
            key = tuple(e[k] for k in _ENTRY[:-1])
            if key != last:
                last, sig = key, signals(d, {**p, **e, 'side': 'both'})
                cand = [(int(i), int(sig[i])) for i in np.flatnonzero(sig)]
            at = tuple(i for i, s in cand if s in sides[e['side']])
            if not at:
                continue
            if at not in done:
                free = np.zeros(nx * len(cools), dtype=np.int32)
                ids, masks, soonest = [], [], 0
                for i in at:
                    if i < soonest:
                        continue
                    sale = sold.get(i)
                    if sale is None:
                        bars = read(contract_of(d, i, option_of(sig[i], action), int(p['itm_pts'])), d.day)
                        if bars is not None and w < 0:
                            bars = mirrored(bars)
                        s = sell(bars, i, sq) if bars is not None else None
                        if s is None:
                            sold[i] = -1
                            continue
                        m, px, seen = s[0], s[1] * (1 - w * slip), {}
                        got = [exit_of(bars, m, px, sl, tgt, lock, sq, trail, cap_of(d, cap), seen) for sl, tgt, lock, trail, cap in exits]
                        pts = [round(round(px, 2) - round(b * (1 + w * slip), 2), 2) for _, b, _ in got]
                        sale = sold[i] = len(money)
                        out_at.append(np.tile(np.array([x for x, _, _ in got], dtype=np.int32), len(cools))
                                      + np.where(np.tile(np.array(pts) <= 0, len(cools)), wait, 0).astype(np.int32))
                        money.append(np.array([round(round(v * (qty[d.symbol] if isinstance(qty, dict) else qty), 2) - cost, 2) for v in pts]))
                        why.append([w for _, _, w in got])
                        when.append(day)
                        if books:
                            con = contract_of(d, i, option_of(sig[i], action), int(p['itm_pts']))
                            sales.append(sale_of(d.symbol, action, con[2], con[1], epoch(day, m), round(abs(px), 2)))
                            left.append([(x, round(abs(b * (1 + w * slip)), 2)) for x, b, _ in got])
                        paid.append(round(abs(px), 2) * (qty[d.symbol] if isinstance(qty, dict) else qty))
                        skipped[sale] = bool(skip and skip(_stamp(day, m)))
                    if sale < 0:
                        continue
                    take = free <= i
                    free = np.where(take, out_at[sale], free)
                    soonest = int(free.min())
                    if not skipped[sale]:
                        ids.append(sale)
                        masks.append(take)
                done[at] = np.array(ids, dtype=np.int32), np.array(masks, dtype=bool)
            if len(done[at][0]):
                walked[ei].append(done[at])
        if progress:
            progress(n + 1, len(days))

    half = days[len(days) // 2].day.isoformat() if days else ''
    rs = np.array(money) if money else np.zeros((0, nx))
    dates = np.asarray(when, dtype='U10')
    mark = np.random.default_rng(1).integers(1, 2 ** 63, size=len(rs), dtype=np.uint64)
    found: Dict[Tuple[int, int], List[Any]] = {}     # (exit setting, its sales) → [score, net, entry, variant, how many settings]
    for ei, parts in enumerate(walked):
        if not parts:
            continue
        ids, took = np.concatenate([a for a, _ in parts]), np.concatenate([b for _, b in parts])
        mine = np.where(took, np.tile(rs[ids], (1, len(cools))), 0.0)
        count, net = took.sum(0), mine.sum(0)
        eq = np.cumsum(mine, axis=0)
        dd = (np.maximum(np.maximum.accumulate(eq, axis=0), 0) - eq).max(0)
        win = (mine > 0).sum(0) / np.maximum(count, 1) * 100
        same = (mark[ids][:, None] * took).sum(0)
        for v in np.flatnonzero(count >= min_trades):
            k = int(v) % nx, int(same[v])
            if k in found:
                found[k][4] += 1
            else:
                found[k] = [score_of(float(net[v]), float(dd[v]), float(win[v])), float(net[v]), ei, int(v), 1]
    ranked = sorted(found.values(), key=lambda r: (-r[0], -r[1]))
    lead = ranked[:keep] + sorted(ranked[keep:], key=lambda r: -r[1])[:keep_net]
    rows = []
    for _, _, ei, v, same in lead:
        ids = np.concatenate([a[b[:, v]] for a, b in walked[ei]])
        x = v % nx
        rows.append({'action': action, 'premium': round(max(paid[i] for i in ids), 2), **entries[ei], **dict(zip(_EXIT, exits[x])), 'cooldown': cools[v // nx], 'same': same,
                     **figures(rs[ids, x], [why[i][x] for i in ids], dates[ids], half)})
        if books:
            rows[-1]['book'] = [v for i in ids.tolist() for v in (i, epoch(when[i], left[i][x][0]), left[i][x][1], REASONS.index(why[i][x]))]
    if books:                                        # only the sales some row uses
        used = {s: n for n, s in enumerate(sorted({s for r in rows for s in r['book'][::4]}))}
        sales = [sales[s] for s in used]
        for r in rows:
            r['book'] = [used[v] if i % 4 == 0 else v for i, v in enumerate(r['book'])]
    top = sorted(rows[:keep], key=lambda r: (-r['score'], -r['net'])) + rows[keep:]
    return {'rows': top, 'combos': len(entries) * nx * len(cools), 'half': half, 'profitable': sum(r[1] > 0 for r in ranked),
            'distinct': len(ranked), 'min_trades': min_trades, **({'sales': sales} if books else {})}


def figures(rs: Sequence[float], reasons: Sequence[str], dates: Sequence[str], half: str) -> Dict[str, Any]:
    """One row of the board from its trades' ₹ after costs."""
    rs, dates = np.asarray(rs, float), np.asarray(dates, dtype='U10')
    st, reasons = _stats(rs), list(reasons)
    years = {str(y): round(float(rs[[d[:4] == y for d in dates]].sum()), 0) for y in sorted({d[:4] for d in dates})}
    return {**st, 'score': score_of(st['net'], st['dd'], st['win']), 'targets': reasons.count('Target'), 'stops': reasons.count('Stop'),
            'at_cost': reasons.count('Stop at cost'), 'trailed': reasons.count('Trailing stop'),
            'time_exits': reasons.count('Square-off'), 'years': years,
            'h1': round(float(rs[dates < half].sum()), 2), 'h2': round(float(rs[dates >= half].sum()), 2)}
