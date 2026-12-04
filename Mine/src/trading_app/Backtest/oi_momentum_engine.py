"""OI + Premium Momentum (Prabhakaran Sir, Helping Tamil Traders, Dec 2026) — NIFTY option buying.

From two Tamil videos (youtube NANLVfu6cgo, KcgrBH8bni4): the man trades it in AmiBroker on a paid
every-second feed. Pure: every number comes in through `DayData`; nothing here fetches.

The day
-------
* After the first 5-minute candle (09:15-09:20) closes, ATM = its NIFTY close rounded to 100. The
  day's five strikes are ATM-200 … ATM+200 (100 apart); the CE traded is the 100 strike at/below the
  close, the PE the one at/above it (both a little in the money). Fixed for the day.
* Everything is measured from that close; the first candle is ignored ("adjustments").
  - premium change % per side: the five strikes' closes summed, vs their sum at 09:20;
  - OI change per side: the five strikes' OI summed, minus its sum at 09:20.

Buying the CE (the PE mirrors it on its own chart, with CE↔PE swapped in 7 and 9), on the
OPTION's 5-minute candle that has just closed:
  1. green;  2. upper wick ≤ `max_upper_wick_pct` of its range;  3. range ≤ `max_range_atr` × ATR(14);
  4. close above SuperTrend(5, 1.5);  5. close above the session VWAP;
  6. close above the previous candle's high;
  7. CE premium change ≥ +`prem_pct` % and PE ≤ −`prem_pct` %;
  8. momentum: `momentum_need` of the last `momentum_bars` candles closed above the candle before's high;
  9. OI: the PE's share of the OI added since 09:20 ≥ `oi_share_pct` (see `oi_share`);
 10. support / resistance (`sr_block`): no level within `sr_atr` × ATR above the close;
 11. India VIX ≥ `min_vix`; the signal candle closes by `entry_end`.
Bought at the next candle's open. A second entry on a side needs a pullback first (a candle closing
below the one before it).

Exits, on the option's 1-minute bars (a touch, not a close):
* fixed stop: fill − `sl_atr` × the candle ATR(14) (`sl_atr_tf=1`: the 1-minute ATR instead);
* trail: after each completed candle, the fixed stop + (highest high since entry − fill), never down;
* target: fill + max(VIX − 10, 0) × `target_pct` % × ATR, capped at `target_cap` points (`side_cap`
  when VIX < `side_vix`), and pulled under a previous-day high/low of either option in the way
  (`sr_target`: always | with_sr | off, `sr_target_buffer` below it);
* lock: price reaching `lock_at` % of the way to the target moves the stop to `lock_to` %;
* `exit_cutoff`: out at that minute's open.

What he sets by hand each morning (target %, the S/R switch, the range multiplier) are boxes here; the
S/R switch's `after_fail` is his own habit — on once a trade of the day fails to reach its target.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

SIDES = ('CE', 'PE')
OPP = {'CE': 'PE', 'PE': 'CE'}


@dataclass
class Params:
    bar_minutes: int = 5
    max_upper_wick_pct: float = 40.0
    max_range_atr: float = 1.5         # (1.5 since 2026-12-04: the only value giving his 4 Dec 10:15 + 13:10) 0 = auto by VIX (range_atr_for); his 'default 1.5, now 3 with VIX up, 2.5 / 2 as it falls'
    atr_len: int = 14
    st_len: int = 5
    st_mult: float = 1.5
    prem_pct: float = 5.0
    oi_share_pct: float = 55.0
    momentum_bars: int = 3
    momentum_need: int = 2
    momentum_rule: str = 'high'        # high = higher high (his 'ஹையர் ஹை … லோயர் லோ', part 2 57 min) | close = close above the previous close | close_high = close above the previous high (until 2026-12-04)
    skip_events: bool = False          # on = no entry inside an RBI-day window (event_blackouts.json); off (default since 2026-12-04) = trade them as he does
    sr_block: str = 'after_fail'       # off | on | after_fail
    sr_atr: float = 1.0
    min_vix: float = 10.0
    entry_start: str = '09:25'         # earliest signal-candle CLOSE (the 2nd candle's)
    entry_end: str = '14:45'
    exit_cutoff: str = '15:15'         # the user's square-off (2026-12-04); the video's 'closes at half past three' was 15:29
    sl_atr: float = 3.0
    sl_atr_tf: int = 5                 # 5 = the candle ATR (his 19 / 20 Nov CEs, his 4 Dec 13:10 riding to the close); 1 = 1-minute ATR (fits his two PE stops)
    target_pct: float = 25.0           # 25 since 2026-12-04 (his 4 Dec 10:15 +49); he sets 100 / 70 / 50 / 25 by hand
    target_cap: float = 200.0
    side_vix: float = 13.0
    side_cap: float = 15.0
    sr_target: str = 'always'          # always | with_sr (only while the S/R lines are on) | off — pull the target 10 under a prev-day level
    sr_target_buffer: float = 10.0
    sr_near: str = 'half'              # a level closer than the buffer: half = target halfway to it | next = pass it, use the next level
    lock_at: float = 95.0
    lock_to: float = 90.0
    index_side: bool = True            # CE only while NIFTY is above yesterday's close, PE only below (his index-contributor check)
    stop_after_win: bool = False       # (off since 2026-12-04: he took 13:10 after a +49) no new trade once the day has made its goal (part 1, 33 min: 'five percent on capital
                                       # a day … if the first trade gives this much I don't take a second')
    day_goal_pts: float = 0.0          # that goal in premium points a lot (5 % of his capital); 0 = any winning trade
    trail: str = 'candle'              # candle = his rule ('the trail comes only after a candle finishes'); running = every new high at once
    need_pullback: bool = True
    max_trades: int = 0                # a day; 0 = no limit
    direction: str = 'both'            # both | ce | pe


@dataclass
class DayData:
    day: str                                       # YYYY-MM-DD
    expiry: str
    atm: int
    strikes: List[int]                             # the five
    trade_strike: Dict[str, int]                   # {'CE': …, 'PE': …}
    chain: Dict[Tuple[str, int], List[Dict[str, Any]]]   # (side, strike) → today's 1-minute bars (time, o/h/l/c, volume, oi)
    prev: Dict[str, List[Dict[str, Any]]] = field(default_factory=dict)   # side → the traded contract's previous session
    vix: Dict[str, float] = field(default_factory=dict)                  # HH:MM → India VIX close
    index: Dict[str, Dict[str, Any]] = field(default_factory=dict)       # HH:MM → NIFTY 1-minute bar
    prev_close: Optional[float] = None             # NIFTY's previous session close (the index-side filter)


# ── small helpers ───────────────────────────────────────────────────────────────

def _mins(hhmm: str) -> int:
    return int(hhmm[:2]) * 60 + int(hhmm[3:5])


def _hhmm(m: int) -> str:
    return f'{m // 60:02d}:{m % 60:02d}'


def resample(bars: List[Dict[str, Any]], minutes: int, anchor: int = 9 * 60 + 15) -> List[Dict[str, Any]]:
    """1-minute bars → `minutes` candles anchored at 09:15; `time` is the candle's START, `end` its close."""
    out: List[Dict[str, Any]] = []
    for b in bars:
        m = _mins(b['time'])
        start = anchor + (m - anchor) // minutes * minutes
        if out and out[-1]['_s'] == start:
            c = out[-1]
            c['high'] = max(c['high'], b['high'])
            c['low'] = min(c['low'], b['low'])
            c['close'] = b['close']
            c['volume'] += float(b.get('volume') or 0)
        else:
            out.append({'_s': start, 'time': _hhmm(start), 'end': _hhmm(start + minutes),
                        'open': b['open'], 'high': b['high'], 'low': b['low'], 'close': b['close'],
                        'volume': float(b.get('volume') or 0)})
    return out


def atr_series(candles: List[Dict[str, Any]], n: int) -> List[Optional[float]]:
    """Wilder ATR (RMA of true range); None until `n` true ranges exist."""
    out: List[Optional[float]] = []
    prev_close = None
    trs: List[float] = []
    atr = None
    for c in candles:
        tr = c['high'] - c['low'] if prev_close is None else max(
            c['high'] - c['low'], abs(c['high'] - prev_close), abs(c['low'] - prev_close))
        prev_close = c['close']
        if atr is None:
            trs.append(tr)
            if len(trs) == n:
                atr = sum(trs) / n
        else:
            atr = (atr * (n - 1) + tr) / n
        out.append(atr)
    return out


def supertrend(candles: List[Dict[str, Any]], n: int, mult: float) -> List[Optional[Tuple[float, int]]]:
    """(line, direction) per candle, TradingView's ta.supertrend: direction 1 = up (line under price)."""
    atr = atr_series(candles, n)
    out: List[Optional[Tuple[float, int]]] = []
    fu = fl = None
    d = 1
    prev_close = None
    for c, a in zip(candles, atr):
        if a is None:
            out.append(None)
            prev_close = c['close']
            continue
        hl2 = (c['high'] + c['low']) / 2
        ub, lb = hl2 + mult * a, hl2 - mult * a
        if fu is None:
            fu, fl = ub, lb
        else:
            fu = ub if (ub < fu or prev_close > fu) else fu
            fl = lb if (lb > fl or prev_close < fl) else fl
            if d == 1 and c['close'] < fl:
                d = -1
            elif d == -1 and c['close'] > fu:
                d = 1
        out.append((fl if d == 1 else fu, d))
        prev_close = c['close']
    return out


def vwap_series(candles: List[Dict[str, Any]]) -> List[float]:
    """Session VWAP of the typical price; equal-weight when the session carries no volume."""
    weighted = any(c['volume'] > 0 for c in candles)
    out, pv, vv = [], 0.0, 0.0
    for c in candles:
        tp = (c['high'] + c['low'] + c['close']) / 3
        w = c['volume'] if weighted else 1.0
        pv += tp * w
        vv += w
        out.append(pv / vv if vv else tp)
    return out


def oi_share(own_chg: float, opp_chg: float) -> float:
    """The OPPOSITE side's share (%) of the OI added since 09:20 — 100 · opp / (own + opp) when both
    were added, and the same reading (50 + 50 · (opp − own) / (|opp| + |own|)) when one side was
    unwound: CE −38 L, PE +61 L reads 100 % for a CE buy. Nothing added either side reads 50."""
    den = abs(opp_chg) + abs(own_chg)
    return 50.0 if den == 0 else 50.0 + 50.0 * (opp_chg - own_chg) / den


def _last_at(bars: List[Dict[str, Any]], key: str, upto: int) -> Optional[float]:
    """The last value of `key` among bars starting before minute `upto` (forward-filled)."""
    val = None
    for b in bars:
        if _mins(b['time']) >= upto:
            break
        v = b.get(key)
        if v is not None:
            val = float(v)
    return val


# ── the day ─────────────────────────────────────────────────────────────────────

def chain_readings(day: DayData, upto: int) -> Optional[Dict[str, float]]:
    """Premium change % and OI change of each side's five strikes at minute `upto` (a candle's close),
    against the first candle's close. None while a strike has no bar yet."""
    memo = day.__dict__.setdefault('_memo', {})      # the readings do not depend on Params: a sweep reads them once
    key = ('read', upto)
    if key in memo:
        return memo[key]
    base_m = 9 * 60 + 20
    out: Dict[str, float] = {}
    for side in SIDES:
        p0 = p1 = o0 = o1 = 0.0
        for k in day.strikes:
            bars = day.chain.get((side, k)) or []
            a, b = _last_at(bars, 'close', base_m), _last_at(bars, 'close', upto)
            oa, ob = _last_at(bars, 'oi', base_m), _last_at(bars, 'oi', upto)
            if a is None or b is None:
                memo[key] = None
                return None
            p0, p1 = p0 + a, p1 + b
            o0, o1 = o0 + (oa or 0.0), o1 + (ob or 0.0)
        out[f'{side}_prem'] = (p1 / p0 - 1) * 100 if p0 else 0.0
        out[f'{side}_oi'] = o1 - o0
    memo[key] = out
    return out


def _levels(day: DayData, side: str) -> Dict[str, float]:
    """Previous-session high/low of both options and the traded option's own open — the lines he
    plots on its chart. Premium numbers; ATM-ish CE and PE sit on one scale."""
    lv: Dict[str, float] = {}
    for s, tag in ((side, 'own'), (OPP[side], 'opp')):
        pb = day.prev.get(s) or []
        if pb:
            lv[f'{tag} prev high'] = max(b['high'] for b in pb)
            lv[f'{tag} prev low'] = min(b['low'] for b in pb)
    today = day.chain.get((side, day.trade_strike[side])) or []
    if today:
        lv['own open'] = today[0]['open']
    return lv


def _target_distance(p: Params, vix: float, atr: float, entry: float, levels: Dict[str, float]) -> Tuple[float, str]:
    t = max(vix - 10.0, 0.0) * p.target_pct / 100.0 * atr
    why = f'(VIX {vix:.2f} − 10) × {p.target_pct:g}% × ATR {atr:.2f}'
    if p.target_cap and t > p.target_cap:
        t, why = p.target_cap, f'cap {p.target_cap:g}'
    if vix < p.side_vix and p.side_cap and t > p.side_cap:
        t, why = p.side_cap, f'VIX {vix:.2f} < {p.side_vix:g}: cap {p.side_cap:g}'
    if p.sr_target not in (False, 'off') and t > 0:
        # Set at every entry: the nearest resistance above the fill — a previous-session high or low of the
        # CE or the PE — that the formula's target would run into puts the target under it. A level closer
        # than the buffer is not skipped (it was until 2026-12-04, so the target ran straight through it):
        # the target then sits halfway to it.
        for name, lvl in sorted(levels.items(), key=lambda kv: kv[1]):
            if 'prev' not in name or not (entry < lvl < entry + t):
                continue
            under = lvl - p.sr_target_buffer - entry
            if under > 0:
                t, why = under, f'{p.sr_target_buffer:g} under {name} {lvl:.2f}'
            elif p.sr_near == 'next':
                continue
            else:
                t, why = (lvl - entry) / 2.0, f'halfway to {name} {lvl:.2f} (closer than {p.sr_target_buffer:g})'
            break
    return t, why


def range_atr_for(p: Params, vix: Optional[float]) -> float:
    """The candle-range multiplier. A number is used as is; 0 follows VIX the way he describes setting it
    by hand ("1.5 by default; with VIX up I give 3, and bring it to 2.5, 2 as it falls"). The VIX steps
    (15 / 13 / 11) are not his — he names none — and are the same steps he uses for the target."""
    if p.max_range_atr > 0:
        return p.max_range_atr
    v = vix or 0.0
    return 3.0 if v >= 15 else 2.5 if v >= 13 else 2.0 if v >= 11 else 1.5


def signal_checks(p: Params, side: str, cs: List[Dict[str, Any]], i: int, atr: List[Optional[float]],
                  st: List[Optional[Tuple[float, int]]], vw: List[float], read: Dict[str, float],
                  vix: Optional[float], sr_on: bool, levels: Dict[str, float]) -> Dict[str, bool]:
    """Every condition for buying `side` on candle `i` of its own 5-minute series."""
    c = cs[i]
    a = atr[i]
    rng = c['high'] - c['low']
    upper = c['high'] - max(c['open'], c['close'])
    prev = cs[i - 1] if i >= 1 else None
    mom = 0
    for j in range(max(1, i - p.momentum_bars + 1), i + 1):
        cur, before = cs[j], cs[j - 1]
        if p.momentum_rule == 'high':
            up = cur['high'] > before['high']
        elif p.momentum_rule == 'close_high':
            up = cur['close'] > before['high']
        else:
            up = cur['close'] > before['close']
        mom += up
    own, opp = side, OPP[side]
    blocked = False
    if sr_on and a:
        blocked = any(c['close'] < lvl <= c['close'] + p.sr_atr * a for lvl in levels.values())
    return {
        'green': c['close'] > c['open'],
        'wick': rng > 0 and upper <= p.max_upper_wick_pct / 100.0 * rng,
        'range': a is not None and rng <= range_atr_for(p, vix) * a,
        'supertrend': st[i] is not None and st[i][1] == 1 and c['close'] > st[i][0],
        'vwap': c['close'] > vw[i],
        'prev_high': prev is not None and c['close'] > prev['high'],
        'premium': read[f'{own}_prem'] >= p.prem_pct and read[f'{opp}_prem'] <= -p.prem_pct,
        'momentum': mom >= p.momentum_need,
        'oi': oi_share(read[f'{own}_oi'], read[f'{opp}_oi']) >= p.oi_share_pct,
        'sr': not blocked,
        'vix': vix is not None and vix >= p.min_vix,
    }


def _walk(p: Params, bars: List[Dict[str, Any]], t0: int, entry: float, init_sl: float,
          tdist: float, path: Optional[List[Tuple[int, float]]] = None) -> Tuple[float, int, str]:
    """Hold from minute `t0` on the option's 1-minute bars. Returns (exit price, exit minute, reason).
    `path`, when given, collects (minute, stop) each time the stop moves — the trailing line the chart draws."""
    stop, stop_kind = init_sl, 'Stop loss'
    if path is not None:
        path.append((t0, round(init_sl, 2)))
    target = entry + tdist if tdist > 0 else None
    lock_trig = entry + p.lock_at / 100.0 * tdist if tdist > 0 else None
    lock_px = entry + p.lock_to / 100.0 * tdist if tdist > 0 else None
    locked = False
    hh = None                                   # highest high of the candles completed since entry
    run_hh = entry                              # highest price traded since the fill (trail='running')
    cut = _mins(p.exit_cutoff)
    anchor = 9 * 60 + 15
    cand_hi = None
    last = None
    for b in bars:
        m = _mins(b['time'])
        if m < t0:
            continue
        if p.trail == 'candle' and m > t0 and (m - anchor) % p.bar_minutes == 0 and cand_hi is not None:
            hh = cand_hi if hh is None else max(hh, cand_hi)
            cand_hi = None
            trail = init_sl + (hh - entry)
            if trail > stop:
                stop, stop_kind = trail, ('Profit lock' if locked else 'Trailing SL')
                if path is not None:
                    path.append((m, round(stop, 2)))
        if m >= cut:
            return b['open'], m, 'Time exit'
        o, h, l, c = b['open'], b['high'], b['low'], b['close']
        if m > t0 and o <= stop:
            return o, m, stop_kind
        if target is not None and m > t0 and o >= target:
            return o, m, 'Target'
        walk = [o, h, l, c] if c < o else [o, l, h, c]
        cur = o
        for px in walk[1:]:
            if px < cur and px <= stop:
                # a stop raised ABOVE the price (a lock_to over lock_at) fills at the market, not at a level
                # the price never traded at (until 2026-12-04 it booked the level)
                return min(stop, cur), m, stop_kind
            if px > cur:
                if target is not None and px >= target:
                    return target, m, 'Target'
                if not locked and lock_trig is not None and px >= lock_trig:
                    locked = True
                    if lock_px > stop:
                        stop, stop_kind = lock_px, 'Profit lock'
                        if path is not None:
                            path.append((m, round(stop, 2)))
                if p.trail == 'running' and px > run_hh:
                    # "10 points up from the entry, the stop moves up 10" — as the price trades, not at a close
                    run_hh = px
                    trail = init_sl + (run_hh - entry)
                    if trail > stop:
                        stop, stop_kind = trail, ('Profit lock' if locked else 'Trailing SL')
                        if path is not None:
                            path.append((m, round(stop, 2)))
            cur = px
        cand_hi = h if cand_hi is None else max(cand_hi, h)
        last = b
    if last is None:
        return entry, t0, 'No bars'
    return last['close'], _mins(last['time']), 'Session end'


def day_series(day: DayData, p: Params) -> Optional[Dict[str, Dict[str, Any]]]:
    """Per side: today's 1-minute bars, the 5-minute candles (previous session first, `off` of them), and the
    ATR / SuperTrend / VWAP / S/R lines the rules read. None when a traded contract has no bars.
    Memoised on the day by the Params it reads (a sweep builds it once); callers only read it."""
    memo = day.__dict__.setdefault('_memo', {})
    key = ('series', p.bar_minutes, p.atr_len, p.st_len, p.st_mult)
    if key not in memo:
        memo[key] = _day_series(day, p)
    return memo[key]


def _day_series(day: DayData, p: Params) -> Optional[Dict[str, Dict[str, Any]]]:
    series: Dict[str, Dict[str, Any]] = {}
    for side in SIDES:
        today = day.chain.get((side, day.trade_strike[side])) or []
        if not today:
            return None
        prev_c = resample(day.prev.get(side) or [], p.bar_minutes)
        today_c = resample(today, p.bar_minutes)
        cs = prev_c + today_c
        series[side] = {
            'bars': today, 'cs': cs, 'off': len(prev_c),
            'atr': atr_series(cs, p.atr_len), 'st': supertrend(cs, p.st_len, p.st_mult),
            'vw': [None] * len(prev_c) + vwap_series(today_c), 'levels': _levels(day, side),
            # ATR(14) of the 1-minute bars (previous session first), by HH:MM of today's minutes — the fixed stop's
            'atr1': dict(zip([b['time'] for b in today],
                             atr_series((day.prev.get(side) or []) + today, p.atr_len)[-len(today):])),
        }
    return series


def chart_day(day: DayData, p: Optional[Params] = None) -> Dict[str, Any]:
    """Everything the Option Chart popup draws for one session: per side its 5-minute candles with the
    SuperTrend / VWAP lines and S/R levels, the trades with their stops and targets, and the five-strike
    readings at every candle close. Times are HH:MM (candle starts)."""
    p = p or Params()
    trades, diag = run_day(day, p)
    series = day_series(day, p)
    out: Dict[str, Any] = {'day': day.day, 'expiry': day.expiry, 'atm': day.atm, 'strikes': day.strikes,
                           'trade_strike': day.trade_strike, 'trades': trades, 'one_short': diag.get('fails', {}),
                           'sides': {}, 'readings': []}
    if series is None:
        out['error'] = diag.get('skip', 'no bars')
        return out
    for side in SIDES:
        sd = series[side]
        rows = []
        for j in range(sd['off'], len(sd['cs'])):
            c, st = sd['cs'][j], sd['st'][j]
            rows.append({'time': c['time'], 'open': c['open'], 'high': c['high'], 'low': c['low'], 'close': c['close'],
                         'st': round(st[0], 2) if st else None, 'trend': st[1] if st else None,
                         'vwap': round(sd['vw'][j], 2) if sd['vw'][j] is not None else None,
                         'atr': round(sd['atr'][j], 2) if sd['atr'][j] is not None else None})
        out['sides'][side] = {'strike': day.trade_strike[side], 'candles': rows,
                              'levels': {k: round(v, 2) for k, v in sd['levels'].items()}}
    ce = series['CE']
    for j in range(ce['off'], len(ce['cs'])):
        end = _mins(ce['cs'][j]['end'])
        r = chain_readings(day, end) if end > 9 * 60 + 20 else None
        if r is None:
            continue
        out['readings'].append({
            'time': ce['cs'][j]['time'], 'ce_prem': round(r['CE_prem'], 2), 'pe_prem': round(r['PE_prem'], 2),
            'ce_oi': r['CE_oi'], 'pe_oi': r['PE_oi'],
            'oi_share_ce_buy': round(oi_share(r['CE_oi'], r['PE_oi']), 1),
            'vix': day.vix.get(_hhmm(end - 1))})
    return out


def run_day(day: DayData, p: Optional[Params] = None) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Every trade of one session, and what stopped the rest (`diag`)."""
    p = p or Params()
    diag: Dict[str, Any] = {'day': day.day, 'signals': 0, 'fails': {}}
    series = day_series(day, p)
    if series is None:
        diag['skip'] = 'no bars for a traded contract'
        return [], diag
    from trading_app.Backtest.event_blackout_filter import event_for, reason as ev_reason
    trades: List[Dict[str, Any]] = []
    ev_seen: set = set()
    busy_until = -1
    pullback_ok = {'CE': True, 'PE': True}
    sr_active = p.sr_block == 'on'
    e_start, e_end = _mins(p.entry_start), _mins(p.entry_end)
    sides = [s for s in SIDES if p.direction in ('both', s.lower())]
    # Walk the candle closes in time; both series share the 09:15-anchored grid.
    ends = sorted({_mins(c['end']) for s in SIDES for c in series[s]['cs'][series[s]['off']:]})
    for end in ends:
        if p.max_trades and sum(1 for t in trades if not t.get('event_blackout')) >= p.max_trades:
            break
        for side in SIDES:
            sd = series[side]
            idx = next((j for j in range(sd['off'], len(sd['cs'])) if _mins(sd['cs'][j]['end']) == end), None)
            if idx is None:
                continue
            c, pc = sd['cs'][idx], sd['cs'][idx - 1] if idx >= 1 else None
            if pc is not None and c['close'] < pc['close'] and end > busy_until:
                pullback_ok[side] = True
        if end <= busy_until or end < e_start or end > e_end:
            continue
        if p.stop_after_win:
            booked = [t['pnl'] for t in trades if not t.get('event_blackout')]
            if (sum(booked) >= p.day_goal_pts and sum(booked) > 0) if p.day_goal_pts > 0 else any(x > 0 for x in booked):
                break
        read = chain_readings(day, end)
        if read is None:
            continue
        vix = day.vix.get(_hhmm(end - 1))
        for side in sides:
            sd = series[side]
            idx = next((j for j in range(sd['off'], len(sd['cs'])) if _mins(sd['cs'][j]['end']) == end), None)
            if idx is None or sd['atr'][idx] is None:
                continue
            checks = signal_checks(p, side, sd['cs'], idx, sd['atr'], sd['st'], sd['vw'], read, vix,
                                   sr_active, sd['levels'])
            if p.need_pullback and not pullback_ok[side]:
                checks['pullback'] = False
            if p.index_side and day.prev_close:
                ib = day.index.get(_hhmm(end - 1))
                checks['index'] = ib is not None and ((ib['close'] > day.prev_close) == (side == 'CE'))
            if p.sr_block == 'vix':
                # part 1: below VIX 13 the S/R lines block, above it they are not considered
                checks['sr'] = signal_checks(p, side, sd['cs'], idx, sd['atr'], sd['st'], sd['vw'], read, vix,
                                             vix is not None and vix < p.side_vix, sd['levels'])['sr']
            failed = [k for k, ok in checks.items() if not ok]
            if failed:
                if len(failed) == 1:
                    diag['fails'][failed[0]] = diag['fails'].get(failed[0], 0) + 1
                continue
            diag['signals'] += 1
            entry_bar = next((b for b in sd['bars'] if _mins(b['time']) >= end), None)
            if entry_bar is None:
                continue
            t0 = _mins(entry_bar['time'])
            if t0 >= _mins(p.exit_cutoff):
                continue
            entry = entry_bar['open']
            atr = sd['atr'][idx]
            sl_a = atr
            if p.sl_atr_tf == 1:
                # the last completed minute before the fill
                sl_a = sd['atr1'].get(_hhmm(t0 - 1)) or atr
            init_sl = entry - p.sl_atr * sl_a
            # The target is pulled under a previous-day level only while he has the S/R lines on (after a
            # failed trade: "bring it 10 below … 330, not 340"); his 18 Nov first PE rode past them.
            tdist, why = _target_distance(p, vix, atr, entry,
                                          sd['levels'] if (sr_active or p.sr_target != 'with_sr') else {})
            spath: List[Tuple[int, float]] = []
            xpx, xm, reason = _walk(p, sd['bars'], t0, entry, init_sl, tdist, spath)
            pnl = round(xpx - entry, 2)
            ib_in, ib_out = day.index.get(_hhmm(t0)), day.index.get(_hhmm(xm))
            ipx_in = ib_in['open'] if ib_in else None
            ipx_out = ib_out['open'] if ib_out else None
            long = side == 'CE'
            trades.append({
                'entry_time': f'{day.day} {_hhmm(t0)}:00', 'exit_time': f'{day.day} {_hhmm(xm)}:00',
                'type': 'Long' if long else 'Short', 'side': 'BUY' if long else 'SELL',
                'entry_price': ipx_in, 'exit_price': ipx_out,
                'index_pnl': (round((ipx_out - ipx_in) * (1 if long else -1), 2)
                              if ipx_in is not None and ipx_out is not None else None),
                'entry_premium': round(entry, 2), 'exit_premium': round(xpx, 2), 'pnl': pnl,
                'result': 'WIN' if pnl > 0 else ('LOSS' if pnl < 0 else 'SCRATCH'),
                'exit_reason': reason, 'strike': day.trade_strike[side], 'option_type': side,
                'expiry': day.expiry, 'atm': day.atm,
                'signal_time': sd['cs'][idx]['time'], 'atr': round(atr, 2), 'sl_atr': round(sl_a, 2), 'vix': round(vix, 2),
                'stop': round(init_sl, 2), 'target': round(entry + tdist, 2) if tdist > 0 else None,
                'target_why': why,
                # each move of the stop (fixed → trail → lock), HH:MM of the minute it took effect
                'trail_path': [{'time': _hhmm(m), 'stop': v} for m, v in spath],
                'ce_prem_pct': round(read['CE_prem'], 1), 'pe_prem_pct': round(read['PE_prem'], 1),
                'oi_share': round(oi_share(read[f'{side}_oi'], read[f'{OPP[side]}_oi']), 1),
                'sr_block': sr_active,
            })
            ev = event_for(trades[-1]['entry_time']) if p.skip_events else None
            if ev is not None:
                # An RBI-day window (Backtest/event_blackout_filter): the entry is not taken, so it holds no
                # slot — a later signal that day trades. The first one per side and window is kept, marked,
                # for the 📅 RBI list (run_all's split moves it there); the rest are only counted.
                key = (side, ev.get('id') or ev.get('date'))
                if key in ev_seen:
                    trades.pop()
                else:
                    ev_seen.add(key)
                    trades[-1]['event_blackout'] = ev_reason(ev)
                diag['event_skipped'] = diag.get('event_skipped', 0) + 1
                continue
            busy_until = xm
            pullback_ok[side] = False
            if p.sr_block == 'after_fail' and reason not in ('Target', 'Profit lock'):
                sr_active = True
            break
    return trades, diag


# ── Find Best Params ────────────────────────────────────────────────────────────
# The ★ row is Params() as it stands — his rules from both videos. Stage 1 is a grid over what he sets by
# hand (target %, the candle-range multiplier, the S/R lines) and the two part-1 rules; stage 2 walks the
# other boxes one at a time from the best stage-1 rows until nothing improves. Ranked on net ₹ at the
# page's lots (brokerage per trade as the backtest books it). In-sample: each row also carries its net in
# each half of the range, so a row that earns only in one half shows it.
SWEEP_GRID: Dict[str, List[Any]] = {
    'target_pct': [25.0, 50.0, 70.0, 100.0],            # his four ("100 / 70 / 50 / 25")
    'max_range_atr': [1.5, 2.0, 2.5, 3.0, 0.0],          # 0 = by VIX
    'sr_block': ['after_fail', 'on', 'off'],
    'index_side': [True, False],
    'stop_after_win': [True, False],
}
SWEEP_WALK: Dict[str, List[Any]] = {
    'sl_atr': [2.0, 2.5, 3.0, 4.0],
    'trail': ['candle', 'running'],
    'max_upper_wick_pct': [20.0, 30.0, 40.0, 50.0],
    'oi_share_pct': [50.0, 55.0, 60.0, 65.0],
    'prem_pct': [3.0, 5.0, 7.0],
    'momentum_need': [1, 2, 3],
    'momentum_rule': ['high', 'close', 'close_high'],
    'sr_target': ['always', 'off'],
    'sr_near': ['half', 'next'],
    'day_goal_pts': [0.0, 50.0, 100.0, 150.0],
}
SWEPT = list(SWEEP_GRID) + list(SWEEP_WALK)
WALK_FROM = 5          # stage-1 rows the walk starts from
MIN_TRADES = 30


def score_trades(trades: List[Dict[str, Any]], lot_value: float, lots: int, brokerage: float,
                 split: Optional[str] = None) -> Dict[str, Any]:
    """Net ₹ (premium points × lot × lots − brokerage a trade), win %, PF, max drawdown and net per half."""
    nets = [t['pnl'] * lot_value * lots - brokerage for t in trades]
    wins = [n for n in nets if n > 0]
    loss = [n for n in nets if n <= 0]
    eq = peak = dd = 0.0
    for n in nets:
        eq += n
        peak = max(peak, eq)
        dd = max(dd, peak - eq)
    net = sum(nets)
    out = {'total_trades': len(trades), 'win_rate': round(100.0 * len(wins) / len(nets), 1) if nets else 0.0,
           'net_pnl_rupees': round(net, 2), 'points': round(sum(t['pnl'] for t in trades), 2),
           'profit_factor': round(sum(wins) / -sum(loss), 2) if loss and sum(loss) < 0 else (99.0 if wins else 0.0),
           'max_drawdown_rupees': round(dd, 2), 'net_dd': round(net / dd, 2) if dd > 0 else None,
           'avg_pnl_rupees': round(net / len(nets), 2) if nets else 0.0}
    if split:
        a = sum(n for t, n in zip(trades, nets) if t['entry_time'][:10] < split)
        out.update(first_half_rupees=round(a, 2), second_half_rupees=round(net - a, 2))
    return out


def run_all(days: List[DayData], p: Params, excluded: Optional[List[Dict[str, Any]]] = None) -> List[Dict[str, Any]]:
    """Every day's trades, less those entering inside an RBI-day window (Backtest/event_blackout_filter.py),
    which go to `excluded` when given — the backtest, its sweep and its rows read the same list."""
    from trading_app.Backtest.event_blackout_filter import split
    trades: List[Dict[str, Any]] = []
    for d in days:
        trades += run_day(d, p)[0]
    kept, out = split(trades) if p.skip_events else (trades, [])
    if excluded is not None:
        excluded.extend(out)
    return kept


def sweep(days: List[DayData], base: Optional[Params] = None, lot_value: float = 65.0, lots: int = 1,
          brokerage: float = 103.0, progress=None, grid: Optional[Dict[str, List[Any]]] = None,
          walk: Optional[Dict[str, List[Any]]] = None, walk_from: int = WALK_FROM,
          min_trades: int = MIN_TRADES) -> Dict[str, Any]:
    """Every combo tried, best first by net ₹, plus the ★ base row. A row's settings are `SWEPT` keys; the
    rest are `base`'s, so a row's backtest (the same Params) books the same trades."""
    from dataclasses import replace
    base = base or Params()
    grid = SWEEP_GRID if grid is None else grid
    walk = SWEEP_WALK if walk is None else walk
    ds = sorted(d.day for d in days)
    split = ds[len(ds) // 2] if ds else None
    seen: Dict[Tuple, Dict[str, Any]] = {}
    keys = list(dict.fromkeys(list(grid) + list(walk) + SWEPT))     # every board column, whatever is swept
    n_grid = 1
    for v in grid.values():
        n_grid *= len(v)
    total = [n_grid + walk_from * sum(len(v) for v in walk.values()) * 2]
    done = [0]

    def run(p: Params) -> Dict[str, Any]:
        k = tuple(getattr(p, x) for x in keys)
        if k not in seen:
            row = {x: getattr(p, x) for x in keys}
            row.update(score_trades(run_all(days, p), lot_value, lots, brokerage, split))
            seen[k] = row
            done[0] += 1
            if progress:
                progress(done[0], max(total[0], done[0]))
        return seen[k]

    star = dict(run(base))
    star['_current'] = True
    import itertools
    for combo in itertools.product(*grid.values()):
        run(replace(base, **dict(zip(grid, combo))))

    def rank(r):
        return (r['total_trades'] >= min_trades, r['net_pnl_rupees'])

    starts = sorted(seen.values(), key=rank, reverse=True)[:walk_from]
    for st in starts:
        cur = replace(base, **{x: st[x] for x in keys})
        best = run(cur)
        for _ in range(3):                       # passes
            moved = False
            for name, vals in walk.items():
                for v in vals:
                    r = run(replace(cur, **{name: v}))
                    if rank(r) > rank(best):
                        best, cur, moved = r, replace(cur, **{name: v}), True
            if not moved:
                break
    rows = sorted((r for r in seen.values() if r['total_trades'] >= min_trades), key=lambda r: -r['net_pnl_rupees'])
    return {'star': star, 'results': rows, 'tested': len(seen), 'split': split, 'swept': keys}
