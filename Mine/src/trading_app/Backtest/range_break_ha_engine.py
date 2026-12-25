"""10-Minute Range Breakout on Heikin-Ashi candles (2026-12-25).

From "Don't Trade at 9:15! Wait for This Setup", Raj Arora on Upsurge Club (youtube 5IC1dhPCRHI, Hindi). What he says:

* **Range.** The highest high and lowest low of the first 10 minutes (two 5-minute candles, 09:15-09:25). No trade while
  price stays inside it.
* **Signal candle.** The first 5-minute HEIKIN-ASHI candle that closes outside the range. Its high (buy) / low (sell) is
  the line. A 5-minute candle closing back inside cancels it.
* **Confirmation.** A 1-minute Heikin-Ashi candle that breaks that line. Its own high / low is the next line.
* **Entry.** The price trading a small buffer past the confirmation candle (₹1 on a ₹2,600 stock, 0.04 %).
* **Stop.** The other end of the signal candle, with the same small buffer.
* **Exit.** At least 1:1, ideally 1:2. At 1:1 the stop goes to cost, at 1:2 to 1:1, at 1:3 to 1:2 and so on (`trail='step'`).
  He also names a stop under the last two Heikin-Ashi candles (`two_ha`). Flat the same day.
* **Option.** Read on the stock's own chart, then its ATM call (buy) / put (sell).
* **Stocks.** His own shortlist: pre-market gainers and losers, news, or five to ten favourites that move a lot.

Not in the video, so each is a box: the break and the confirmation are read on the candle's CLOSE (his 1-minute example says
so: 09:42 traded through the line, 09:43 closed through it and is the one he takes); the gainers / losers are the F&O stocks
whose 09:15 price is furthest from yesterday's close (`top_n`); last entry 15:00; square-off 15:15; one trade per stock a day;
no fixed target by default, since the stepped stop is what he runs. Half the quantity booked at 1:1, his round-number habit
and the "seven or eight more confirmations" of his paid course are not here.

Checked on his own example, MUTHOOTFIN 2026-11-04: signal 09:30, confirmation 09:43, entry 09:44, as on his screen.

Heikin-Ashi candles run on from the session before, as a chart draws them. Fills are always the real price, never a
Heikin-Ashi one. Data: the stored Fyers 1-minute candles. Pure: nothing here reaches a broker or the network.
"""
from __future__ import annotations

import heapq
import itertools
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

from trading_app.Backtest.index_contrib_engine import N_MIN, OPEN_MIN, _hm, _stamp, _stats, read_store, score_of

DEFAULTS = dict(range_min=10, candles='ha', confirm=True, buffer_pct=0.04, target_r=0.0, trail='step', max_risk_pct=0.0,
                direction='both', top_n=3, entry_until='15:00', square_off='15:15')
RANGES = (5, 10, 15, 30)
TRAILS = ('step', 'cost', 'two_ha', 'none')
TF = 5
SEED = 200                      # minutes of the session before that start the Heikin-Ashi candles (their weight halves each candle)
MAX_GAP = 25.0                  # a bigger move from yesterday's close is a split or a demerger, not a mover
MIN_TRADES = 30

SWEEP_GRID: Dict[str, Tuple] = dict(
    range_min=RANGES, candles=('ha', 'normal'), confirm=(True, False), direction=('both', 'long', 'short'),
    top_n=(1, 2, 3, 5), entry_until=('10:30', '12:00', '15:00'), max_risk_pct=(0.0, 1.0, 2.0),
    target_r=(0.0, 1.0, 2.0, 3.0), trail=TRAILS)
SWEPT = tuple(SWEEP_GRID)


def futures_charges(buy: float, sell: float) -> float:
    """One futures round trip at Zerodha, ₹: brokerage 0.03 % capped at ₹20 an order, STT 0.05 % of the sale, exchange
    0.00173 %, SEBI ₹10 a crore, stamp 0.002 % of the buy, GST 18 %. Today's rates on every year."""
    brok = min(20.0, buy * 0.0003) + min(20.0, sell * 0.0003)
    exch, sebi = (buy + sell) * 0.0000173, (buy + sell) * 1e-6
    return round(brok + sell * 0.0005 + exch + sebi + buy * 0.00002 + 0.18 * (brok + exch + sebi), 2)


# ── Candles ──────────────────────────────────────────────────────────────────

def heikin_ashi(o, h, l, c) -> np.ndarray:
    """4 × n Heikin-Ashi open / high / low / close; a missing candle (NaN) stays missing and does not break the chain."""
    out = np.full((4, len(o)), np.nan)
    po = pc = None
    close = (o + h + l + c) / 4.0
    for i in np.flatnonzero(~np.isnan(c)):
        ho = (o[i] + c[i]) / 2.0 if po is None else (po + pc) / 2.0
        hc = close[i]
        out[:, i] = ho, max(h[i], ho, hc), min(l[i], ho, hc), hc
        po, pc = ho, hc
    return out


def fold(bars: np.ndarray, tf: int) -> np.ndarray:
    """4 × n minutes → 4 × n/tf candles (NaN minutes skipped)."""
    n = bars.shape[1] // tf
    b = bars[:, :n * tf].reshape(4, n, tf)
    ok = ~np.isnan(b[3])
    any_ = ok.any(axis=1)
    first, last, r = ok.argmax(axis=1), tf - 1 - ok[:, ::-1].argmax(axis=1), np.arange(n)
    out = np.stack([b[0][r, first], np.where(ok, b[1], -np.inf).max(axis=1), np.where(ok, b[2], np.inf).min(axis=1), b[3][r, last]])
    out[:, ~any_] = np.nan
    return out


@dataclass
class StockDay:
    """One stock's session on the 375-minute grid, with the end of the session before it."""
    symbol: str
    day: str
    gap: float                                  # 09:15 open against yesterday's last close, %
    bars: np.ndarray                            # 4 × 375
    seed: np.ndarray                            # 4 × SEED, the session before's last minutes
    rank: int = 0                               # 1 = the day's biggest mover
    _made: Dict[str, Tuple[np.ndarray, np.ndarray]] = field(default_factory=dict)

    def candles(self, kind: str) -> Tuple[np.ndarray, np.ndarray]:
        """(1-minute, 5-minute) candles of `kind` ('ha' | 'normal'), today only."""
        got = self._made.get(kind)
        if got is None:
            if kind == 'ha':
                run = np.concatenate([self.seed, self.bars], axis=1)
                got = heikin_ashi(*run)[:, SEED:], heikin_ashi(*fold(run, TF))[:, SEED // TF:]
            else:
                got = self.bars, fold(self.bars, TF)
            self._made[kind] = got
        return got


# ── One stock on one day ─────────────────────────────────────────────────────

def find_entry(sd: StockDay, p: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The day's first entry whatever its time or risk: {'m', 'px', 'stop', 'long', 'high', 'low', 'signal', 'confirm'} or
    None. `entry_until` and `max_risk_pct` are read afterwards (`allowed`): the first entry past either is the day's last."""
    rng = int(p['range_min'])
    box = sd.bars[:, :rng]
    if np.isnan(box[3]).all():
        return None
    hi, lo = float(np.nanmax(box[1])), float(np.nanmin(box[2]))
    m1, m5 = sd.candles(p['candles'])
    buf = float(p['buffer_pct']) / 100.0
    c1, px_o, px_h, px_l = m1[3], sd.bars[0], sd.bars[1], sd.bars[2]
    side = None                                                      # +1 buy, −1 sell, None = nothing waiting
    line = stop = level = 0.0
    sig = conf = None
    for i in range(rng // TF, N_MIN // TF):
        c = m5[3][i]
        if not np.isnan(c):
            if side is not None and ((c <= hi) if side > 0 else (c >= lo)):
                side = None                                          # closed back inside the range
            if side is None:
                if c > hi and p['direction'] != 'short':
                    side, line, stop = 1, m5[1][i], m5[2][i] * (1 - buf)
                elif c < lo and p['direction'] != 'long':
                    side, line, stop = -1, m5[2][i], m5[1][i] * (1 + buf)
                if side is not None:
                    sig, conf = i, None
                    level = line * (1 + side * buf)                  # used as it is when no confirmation is asked for
        if side is None:
            continue
        a = (i + 1) * TF
        for m in range(a, min(a + TF, N_MIN)):
            if np.isnan(px_o[m]):
                continue
            armed = conf is not None or not p['confirm']
            if armed and ((px_h[m] > level) if side > 0 else (px_l[m] < level)):
                px = max(level, px_o[m]) if side > 0 else min(level, px_o[m])
                return {'m': m, 'px': float(px), 'stop': float(stop), 'long': side > 0, 'high': hi, 'low': lo, 'signal': sig * TF,
                        'confirm': conf}
            if (px_l[m] <= stop) if side > 0 else (px_h[m] >= stop):
                side = None                                          # the stop traded first: wait for a new signal candle
                break
            if conf is None and p['confirm'] and ((c1[m] > line) if side > 0 else (c1[m] < line)):
                conf = m
                level = (m1[1][m] if side > 0 else m1[2][m]) * (1 + side * buf)
    return None


def risk_pct(e: Dict[str, Any]) -> float:
    return abs(e['px'] - e['stop']) / e['px'] * 100.0


def allowed(e: Dict[str, Any], p: Dict[str, Any]) -> bool:
    return e['m'] < min(_hm(p['entry_until']), _hm(p['square_off'])) and (not p['max_risk_pct'] or risk_pct(e) <= p['max_risk_pct'])


class Exits:
    """Every exit of one entry, on the stock's 1-minute bars from the minute AFTER the entry minute.

    A stop moved by a minute's high rests from the next minute. A minute that touches both stop and target is the stop; one
    that opens past either is filled at its open. The entry minute itself can only stop out (its high is not counted)."""

    def __init__(self, sd: StockDay, e: Dict[str, Any], square_off: str):
        self.e, self.sq = e, _hm(square_off)
        s = self.s = 1.0 if e['long'] else -1.0                      # a sell is walked upside down, as a buy
        o, h, l, c = sd.bars
        if s < 0:
            o, h, l, c = -o, -l, -h, -c
        self.px, self.stop = s * e['px'], s * e['stop']
        self.R = self.px - self.stop
        k = np.arange(e['m'] + 1, self.sq)
        self.k = k = k[~np.isnan(c[k])]
        self.o, self.h, self.l = o[k], h[k], l[k]
        self.last = float(c[k[-1]]) if len(k) else float(c[e['m']])
        self.bad_entry = l[e['m']] <= self.stop
        best = np.maximum.accumulate(self.h) if len(k) else self.h
        reach = (np.r_[-np.inf, best[:-1]] - self.px) / self.R if len(k) else self.h
        self.steps = np.floor(np.maximum(reach, 0.0) + 1e-9)         # whole R's banked before this minute
        self._sd, self._levels = sd, {}

    def level(self, trail: str) -> np.ndarray:
        got = self._levels.get(trail)
        if got is None:
            on = self.steps >= 1
            if trail == 'none':
                got = np.full(len(self.k), self.stop)
            elif trail == 'cost':
                got = np.where(on, self.px, self.stop)
            elif trail == 'step':
                got = np.where(on, self.px + (self.steps - 1) * self.R, self.stop)
            else:                                                    # under the last two closed 5-minute Heikin-Ashi candles
                m5 = self._sd.candles('ha')[1]
                lows = m5[2] if self.s > 0 else -m5[1]
                j = self.k // TF
                two = np.fmin(lows[np.maximum(j - 1, 0)], lows[np.maximum(j - 2, 0)])
                got = np.where(on, np.fmax(two, self.px), self.stop)
                got = np.maximum.accumulate(got) if len(got) else got
            self._levels[trail] = got
        return got

    def exit(self, target_r: float, trail: str) -> Tuple[int, float, str, bool]:
        """(minute, price, reason, inside the minute)."""
        if self.bad_entry:
            return self.e['m'], self.s * self.stop, 'Stop', True
        lev = self.level(trail)
        n = len(self.k)
        hit = self.l <= lev
        a = int(hit.argmax()) if n and hit.any() else n
        b = n
        if target_r:
            tg = self.px + target_r * self.R
            on = self.h >= tg
            b = int(on.argmax()) if n and on.any() else n
            if b < n and (b < a or (b == a and self.o[b] >= tg)):
                gap = self.o[b] >= tg
                return int(self.k[b]), self.s * float(self.o[b] if gap else tg), 'Target', not gap
        if a < n:
            at = float(lev[a])
            gap = self.o[a] <= at
            why = 'Stop' if at <= self.stop else 'Stop at cost' if at <= self.px else 'Trailing stop'
            return int(self.k[a]), self.s * float(self.o[a] if gap else at), why, not gap
        return self.sq, self.s * self.last, 'Square-off', False


def trade_row(sd: StockDay, e: Dict[str, Any], x: Tuple[int, float, str, bool], square_off: str) -> Dict[str, Any]:
    m, xp, why, inside = x
    s = 1 if e['long'] else -1
    px, xp = round(e['px'], 2), round(xp, 2)
    pnl = round((xp - px) * s, 2)
    return {
        'symbol': sd.symbol, 'rank': sd.rank, 'gap_pct': round(sd.gap, 2),
        'entry_time': _stamp(sd.day, e['m']), 'exit_time': _stamp(sd.day, m),
        'direction': 'BUY' if e['long'] else 'SELL', 'type': 'Long' if e['long'] else 'Short',
        'entry_price': px, 'exit_price': xp, 'level': px, 'sl_price': round(e['stop'], 2), 'target_price': None,
        'range_high': round(e['high'], 2), 'range_low': round(e['low'], 2), 'signal_candle': _stamp(sd.day, e['signal'])[11:16],
        'confirm_candle': _stamp(sd.day, e['confirm'])[11:16] if e['confirm'] is not None else None,
        'risk_pct': round(risk_pct(e), 2), 'r': round((xp - px) * s / abs(e['px'] - e['stop']), 2),
        'pnl': pnl, 'pnl_pct': round(pnl / px * 100, 2), 'result': 'WIN' if pnl > 0 else 'LOSS' if pnl < 0 else 'SCRATCH',
        'exit_reason': f'{why} {square_off}' if why == 'Square-off' else why, 'days_held': 0,
        'intrabar_entry': True, 'intrabar_exit': inside,
    }


# ── The stocks of each day ───────────────────────────────────────────────────

@dataclass
class Prep:
    days: List[StockDay]                        # by day, then rank
    sessions: List[str]
    no_data: List[str]
    max_n: int                                  # movers kept a day; 0 = every stock

    def minutes(self, symbol: str) -> pd.DataFrame:
        """The kept sessions' real 1-minute bars of one stock, as the option pricing wants them."""
        out = []
        for sd in self.days:
            if sd.symbol == symbol:
                k = np.flatnonzero(~np.isnan(sd.bars[3]))
                out.append(pd.DataFrame(sd.bars[:, k].T, columns=['open', 'high', 'low', 'close'],
                                        index=pd.Timestamp(sd.day) + pd.to_timedelta(OPEN_MIN + k, unit='m')))
        return pd.concat(out) if out else pd.DataFrame(columns=['open', 'high', 'low', 'close'])


def prepare(symbols: Sequence[str], start: str, end: str, max_n: int = 0,
            read: Callable[[str, str, str], Optional[pd.DataFrame]] = read_store,
            progress: Optional[Callable[[int, int], None]] = None) -> Prep:
    """Read each stock once and keep, for each session, the `max_n` that opened furthest from yesterday's close (0 = all).
    A tie goes to the later name, so the order of `symbols` does not matter."""
    keep: Dict[str, List[Tuple[float, str, StockDay]]] = {}
    sessions, no_data = set(), []
    before = (pd.Timestamp(start) - pd.Timedelta(days=12)).strftime('%Y-%m-%d')
    for n, sym in enumerate(symbols):
        df = read(sym, before, end)
        if df is None or df.empty:
            no_data.append(sym)
        else:
            v = df[['open', 'high', 'low', 'close']].to_numpy(dtype=np.float64).T
            m = (df.index.hour * 60 + df.index.minute - OPEN_MIN).to_numpy()
            d = df.index.normalize().to_numpy()
            cuts = np.r_[0, np.flatnonzero(d[1:] != d[:-1]) + 1, len(d)]
            names = [str(x)[:10] for x in d[cuts[:-1]]]
            for j in range(1, len(names)):
                day, a, b = names[j], cuts[j], cuts[j + 1]
                if day < start or m[a] != 0:                         # an evening session, or no 09:15 candle
                    continue
                sessions.add(day)
                gap = (v[0][a] / v[3][a - 1] - 1) * 100
                if abs(gap) > MAX_GAP:
                    continue
                heap = keep.setdefault(day, [])
                if max_n and len(heap) >= max_n and (abs(gap), sym) <= heap[0][:2]:
                    continue
                bars, seed = np.full((4, N_MIN), np.nan), np.full((4, SEED), np.nan)
                bars[:, m[a:b]] = v[:, a:b]
                p0 = cuts[j - 1]
                late = m[p0:a] >= N_MIN - SEED
                seed[:, m[p0:a][late] - (N_MIN - SEED)] = v[:, p0:a][:, late]
                item = (abs(gap), sym, StockDay(sym, day, float(gap), bars, seed))
                (heapq.heappushpop if max_n and len(heap) >= max_n else heapq.heappush)(heap, item)
        if progress:
            progress(n + 1, len(symbols))
    out = []
    for day in sorted(keep):
        for r, (_g, _s, sd) in enumerate(sorted(keep[day], key=lambda x: x[:2], reverse=True), 1):
            sd.rank = r
            out.append(sd)
    return Prep(out, sorted(sessions), no_data, max_n)


def in_top(sd: StockDay, top_n: int) -> bool:
    return not top_n or sd.rank <= top_n


def run(prep: Prep, params: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Every trade of these settings, in entry order."""
    p = {**DEFAULTS, **params}
    out = []
    for sd in prep.days:
        if in_top(sd, p['top_n']):
            e = find_entry(sd, p)
            if e and allowed(e, p):
                out.append(trade_row(sd, e, Exits(sd, e, p['square_off']).exit(p['target_r'], p['trail']), p['square_off']))
    return sorted(out, key=lambda t: (t['entry_time'], t['rank']))


# ── ⚡ Find Best Params ───────────────────────────────────────────────────────

def sweep(prep: Prep, base: Dict[str, Any], qty_of: Dict[str, int], grid: Optional[Dict[str, Sequence]] = None,
          skip: Optional[Callable[[str], Any]] = None, progress: Optional[Callable[[int, int], None]] = None, keep: int = 40,
          min_trades: int = MIN_TRADES) -> Dict[str, Any]:
    """Every combination of the grid on the stock's price × `qty_of[symbol]`, after futures charges; buffer and square-off
    are the page's. A row's trades are `run`'s, less those `skip(entry_time)` drops (RBI days, as BACKTEST drops them).
    Best `keep` by Score + half as many by net; rows that book the same trades are one (`same` = how many)."""
    base = {**DEFAULTS, **base}
    g = {**SWEEP_GRID, **(grid or {})}
    if not prep.max_n:
        g['top_n'] = (0,)                                            # a list of names trades every one of them
    exits = list(itertools.product(g['target_r'], g['trail']))
    ents: Dict[Tuple, int] = {}                                      # each distinct entry is walked once
    info: List[Tuple[StockDay, Dict[str, Any]]] = []
    pnl, code, blocked = [], [], []
    keys = list(itertools.product(g['range_min'], g['candles'], g['confirm'], g['direction']))
    ids: Dict[Tuple, List[int]] = {k: [] for k in keys}
    for n, sd in enumerate(prep.days):
        for k in keys:
            e = find_entry(sd, {**base, **dict(zip(('range_min', 'candles', 'confirm', 'direction'), k))})
            if e is None or e['m'] >= _hm(base['square_off']):
                continue
            ek = (n, e['m'], e['px'], e['stop'], e['long'])
            at = ents.get(ek)
            if at is None:
                at = ents[ek] = len(info)
                info.append((sd, e))
                x, q, rs, cs = Exits(sd, e, base['square_off']), qty_of.get(sd.symbol, 1), [], []
                px, s = round(e['px'], 2), 1 if e['long'] else -1
                for tr, tl in exits:
                    _m, xp, why, _i = x.exit(tr, tl)
                    xp = round(xp, 2)
                    fee = futures_charges(*((px * q, xp * q) if s > 0 else (xp * q, px * q)))
                    rs.append(round(round(round((xp - px) * s, 2) * q, 2) - fee, 2))
                    cs.append(why)
                pnl.append(rs)
                code.append(cs)
                blocked.append(bool(skip and skip(_stamp(sd.day, e['m']))))
            ids[k].append(at)
        if progress and n % 50 == 0:
            progress(n, len(prep.days))
    if not info:
        return {'rows': [], 'combos': 0, 'days': len(prep.sessions)}
    P = np.array(pnl)
    mins = np.array([e['m'] for _, e in info])
    risk = np.array([risk_pct(e) for _, e in info])
    rank = np.array([sd.rank for sd, _ in info])
    half = prep.sessions[len(prep.sessions) // 2]
    late = np.array([sd.day >= half for sd, _ in info])
    free = ~np.array(blocked)
    order = {i: (sd.day, e['m'], sd.rank) for i, (sd, e) in enumerate(info)}
    rows, seen, combos = [], {}, 0
    for k in keys:
        idx = np.array(sorted(ids[k], key=order.get), dtype=int)
        for tn, until, mr in itertools.product(g['top_n'], g['entry_until'], g['max_risk_pct']):
            combos += len(exits)
            if not len(idx):
                continue
            ok = free[idx] & (mins[idx] < _hm(until))
            if tn:
                ok &= rank[idx] <= tn
            if mr:
                ok &= risk[idx] <= mr
            sel = idx[ok]
            if len(sel) < min_trades:
                continue
            for j, (tr, tl) in enumerate(exits):
                rs = P[sel, j]
                twin = (sel.tobytes(), rs.tobytes())
                if twin in seen:
                    seen[twin]['same'] += 1
                    continue
                st = _stats(rs)
                r = dict(zip(('range_min', 'candles', 'confirm', 'direction'), k))
                r.update(top_n=tn, entry_until=until, max_risk_pct=mr, target_r=tr, trail=tl, same=1, **st,
                         score=score_of(st['net'], st['dd'], st['win']), h1=round(float(rs[~late[sel]].sum()), 2),
                         h2=round(float(rs[late[sel]].sum()), 2), _at=(sel, j))
                seen[twin] = r
                rows.append(r)
    lead = sorted(rows, key=lambda r: (-r['score'], -r['net']))[:keep]
    lead += [r for r in sorted(rows, key=lambda r: -r['net'])[:keep // 2] if not any(r is x for x in lead)]
    for r in lead:
        sel, j = r.pop('_at')
        r['_trades'] = [trade_row(info[i][0], info[i][1], Exits(*info[i], base['square_off']).exit(*exits[j]), base['square_off'])
                        for i in sel]
        r['targets'] = sum(code[i][j] == 'Target' for i in sel)
        r['stops'] = sum(code[i][j] == 'Stop' for i in sel)
        r['trailed'] = sum(code[i][j] in ('Stop at cost', 'Trailing stop') for i in sel)
        r['time_exits'] = sum(code[i][j] == 'Square-off' for i in sel)
    return {'rows': lead, 'combos': combos, 'kept': len(rows), 'days': len(prep.sessions), 'half': half}
