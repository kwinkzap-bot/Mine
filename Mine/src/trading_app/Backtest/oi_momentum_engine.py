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

The AFL (2026-12-07, the defaults): the user's screenshots of his AmiBroker script's slides ("பிரீமியம் மாற்ற
உத்தி", LK Option Education) differ from what the videos said in these places — each a box, the old reading
kept as a choice (`video_params()` is the old set):
* basket: CSTRIKE by parity — ATM = round(09:15 close / 100); B1 = ATM CE − ATM PE at that close; CSTRIKE =
  round((ATM + B1) / 100) × 100; the five strikes are CSTRIKE ± 200 (`basket='parity'`; `'atm'` = ATM ± 200);
* premium: own > +5 % and the other < 0 % (`opp_prem_max`; None = the other ≤ −`prem_pct`);
* momentum: the five-strike PREMIUM % rising in 2 of the last 3 candle-to-candle comparisons for the side bought
  and falling in 2 of 3 for the other (`momentum_rule='premium'`);
* OI: the other side's intraday OI change greater than this side's (`oi_share_pct=50`, strict);
* S/R (`sr_rule='afl'`, always on): the 7 levels (CALL PDH / PDL / PDC, PUT PDH / PDL / PDC, PUT open) — none
  may lie on the bought option's path from its close up by the S/R distance, nor on the other option's path
  from its close down by it; distance = floor(min(ATR × `sr_atr`, `sr_cap`)) for a CALL, `sr_pe_pts` (30) for a PUT;
* time: CALL signals from the 09:20 candle, PUT from 09:35 (`pe_entry_start`), the last on the 14:45 candle (close 14:50);
  the PUT's S/R checks 6 levels — the script's open levels were left out by a stray ';' (`pe_sr_open`);
* stop = entry − 1.5 × ATR; target = entry + floor(min(ATR × max(0.5, (VIX − 10) × % / 100), 50))
  (`target_rule='afl'`, `target_pct` 100, `target_cap` 50);
* exits on the option's 5-minute candles, never on the entry candle (`exit_bars='5m'`), in his order: square-off,
  target (high ≥ target), trailing stop / near-target lock, initial stop; the trail = stop + (highest high of the
  candles completed after the entry candle − entry), exit on a candle CLOSE under it or a touch (`tsl_exit`);
* after an exit a red candle (the exit candle counts) before the next entry on that side (`reentry='red'`); the
  CALL and PUT scripts run apart, so a CE and a PE trade may be open together (`one_at_a_time=False`).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from trading_app.Backtest.optimise_common import cap_peak

SIDES = ('CE', 'PE')
OPP = {'CE': 'PE', 'PE': 'CE'}


@dataclass
class Params:
    bar_minutes: int = 5
    max_upper_wick_pct: float = 40.0
    max_range_atr: float = 1.5         # (AFL: < 1.5 × ATR; 1.5 since 2026-12-04: the only value giving his 4 Dec 10:15 + 13:10) 0 = auto by VIX (range_atr_for); his 'default 1.5, now 3 with VIX up, 2.5 / 2 as it falls'
    atr_len: int = 14
    st_len: int = 5
    st_mult: float = 1.5
    prem_pct: float = 5.0
    oi_share_pct: float = 50.0         # AFL: the other side's OI change > this side's (50 = strictly more); the videos 55
    momentum_bars: int = 3
    momentum_need: int = 2
    momentum_rule: str = 'premium'     # premium = the AFL (five-strike premium % rising 2 of 3, the other falling 2 of 3) | high = higher high (his 'ஹையர் ஹை … லோயர் லோ', part 2 57 min) | close = close above the previous close | close_high = close above the previous high (until 2026-12-04)
    skip_events: bool = False          # on = no entry inside an RBI-day window (event_blackouts.json); off (default since 2026-12-04) = trade them as he does
    sr_block: str = 'on'               # off | on | after_fail | vix (AFL: on)
    sr_atr: float = 1.0
    min_vix: float = 0.0               # the AFL has no VIX floor (its target multiplier floors at 0.5); the videos 10
    entry_start: str = '09:25'         # earliest signal-candle CLOSE (the 2nd candle's)
    entry_end: str = '14:50'           # last signal-candle CLOSE: 14:50 = the 14:45 candle, the AFL's last (its timetable: new entries stop at 14:45); the videos 14:45
    exit_cutoff: str = '15:15'         # the user's square-off (2026-12-04); the video's 'closes at half past three' was 15:29
    sl_atr: float = 1.5                # AFL: entry − 1.5 × ATR; the videos 3
    sl_atr_tf: int = 5                 # 5 = the candle ATR (his 19 / 20 Nov CEs, his 4 Dec 13:10 riding to the close); 1 = 1-minute ATR (fits his two PE stops)
    target_pct: float = 100.0          # AFL example: VIX 14 → multiplier 4 = (14 − 10) × 100 %; video rule 25 since 2026-12-04 (his 4 Dec 10:15 +49); he sets 100 / 70 / 50 / 25 by hand
    target_cap: float = 50.0           # AFL 50; the videos 200
    side_vix: float = 13.0
    side_cap: float = 15.0
    sr_target: str = 'off'             # (not in the AFL) always | with_sr (only while the S/R lines are on) | off — pull the target 10 under a prev-day level
    sr_target_buffer: float = 10.0
    sr_near: str = 'half'              # a level closer than the buffer: half = target halfway to it | next = pass it, use the next level
    lock_at: float = 95.0
    lock_to: float = 90.0
    index_side: bool = False           # (not in the AFL) CE only while NIFTY is above yesterday's close, PE only below (his index-contributor check)
    stop_after_win: bool = False       # (off since 2026-12-04: he took 13:10 after a +49) no new trade once the day has made its goal (part 1, 33 min: 'five percent on capital
                                       # a day … if the first trade gives this much I don't take a second')
    day_goal_pts: float = 0.0          # that goal in premium points a lot (5 % of his capital); 0 = any winning trade
    trail: str = 'candle'              # off | candle = his rule ('the trail comes only after a candle finishes'); running = every new high at once
    need_pullback: bool = True
    max_trades: int = 0                # a day; 0 = no limit
    direction: str = 'both'            # both | ce | pe
    # ── the AFL's rules (2026-12-07, see the module docstring); video_params() restores the old reading ──
    basket: str = 'parity'             # parity = CSTRIKE ± 200 | atm = ATM ± 200
    opp_prem_max: Optional[float] = 0.0   # the other side's premium % must be BELOW this; None = ≤ −prem_pct (videos)
    sr_rule: str = 'afl'               # afl = the 7 levels on both options' paths | atr = a level within sr_atr × ATR above
    sr_cap: float = 20.0               # CALL: S/R distance = floor(min(ATR × sr_atr, sr_cap))
    sr_pe_pts: float = 30.0            # PUT: a fixed S/R distance
    pe_entry_start: str = '09:40'      # PUT: earliest signal-candle CLOSE (the 09:35 candle)
    pe_sr_open: bool = False           # the PUT script's S/R leaves the open levels out (his slide: COPEN_UP / POPEN_DOWN dropped by a stray ';'), so a PUT buy checks 6 levels
    target_rule: str = 'afl'           # afl = floor(min(ATR × max(0.5, (VIX − 10) × % / 100), cap)) | video = the videos' formula + side cap
    target_min_mult: float = 0.5
    exit_bars: str = '5m'              # 5m = his script's candle exits (none on the entry candle) | 1m = walk the minutes
    tsl_exit: str = 'close'            # close = a candle closing under the trail | touch = its low touching it
    reentry: str = 'red'               # red = a red candle after the exit (the exit candle counts) | lower_close = the videos' pullback
    one_at_a_time: bool = False        # False = his CALL and PUT scripts trade apart


VIDEO = dict(basket='atm', opp_prem_max=None, oi_share_pct=55.0, momentum_rule='high', sr_block='after_fail',
             sr_rule='atr', min_vix=10.0, sl_atr=3.0, target_rule='video', target_pct=25.0, target_cap=200.0,
             sr_target='always', index_side=True, exit_bars='1m', reentry='lower_close', one_at_a_time=True,
             pe_entry_start='09:25', entry_end='14:45', pe_sr_open=True)


def video_params(**kw) -> 'Params':
    """The rules as read from the two videos (the defaults until 2026-12-07), with `kw` on top."""
    return Params(**{**VIDEO, **kw})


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

def parity_center(chain: Dict[Tuple[str, int], List[Dict[str, Any]]], atm: int, step: int = 100) -> Optional[int]:
    """CSTRIKE (his AFL): B1 = ATM CE − ATM PE at the first candle's close, CSTRIKE = round((ATM + B1) / step) ×
    step — the strike nearest the synthetic future. None without both ATM closes."""
    base_m = 9 * 60 + 20
    ce = _last_at(chain.get(('CE', atm)) or [], 'close', base_m)
    pe = _last_at(chain.get(('PE', atm)) or [], 'close', base_m)
    if ce is None or pe is None:
        return None
    fpo = atm + (ce - pe)
    return int(round(fpo / step) * step)


def basket_strikes(day: DayData, p: 'Params') -> Optional[List[int]]:
    """The five strikes the readings sum: CSTRIKE ± 200 (parity) or ATM ± 200. None when the parity basket
    was not read (the loader fetches it; a missing contract leaves the day out under `basket='parity'`)."""
    if p.basket != 'parity':
        return list(day.strikes)
    c = parity_center(day.chain, day.atm)
    if c is None:
        return None
    ks = [c + 100 * k for k in range(-2, 3)]
    if any(not day.chain.get((s, k)) for s in SIDES for k in ks):
        return None
    return ks


def chain_readings(day: DayData, upto: int, strikes: Optional[List[int]] = None) -> Optional[Dict[str, float]]:
    """Premium change % and OI change of each side's five strikes at minute `upto` (a candle's close),
    against the first candle's close. None while a strike has no bar yet."""
    strikes = list(day.strikes) if strikes is None else strikes
    memo = day.__dict__.setdefault('_memo', {})      # the readings do not depend on Params: a sweep reads them once
    key = ('read', upto, tuple(strikes))
    if key in memo:
        return memo[key]
    base_m = 9 * 60 + 20
    out: Dict[str, float] = {}
    for side in SIDES:
        p0 = p1 = o0 = o1 = 0.0
        for k in strikes:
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


def afl_levels(day: DayData) -> Dict[str, float]:
    """The AFL's seven S/R levels: CALL PDH / PDL / PDC, PUT PDH / PDL / PDC (the traded contracts' previous
    session) and the PUT's open today. A side with no previous session adds none ("no PUT data: no block")."""
    lv: Dict[str, float] = {}
    for s, name in (('CE', 'CALL'), ('PE', 'PUT')):
        pb = day.prev.get(s) or []
        if pb:
            lv[f'{name} PDH'] = max(b['high'] for b in pb)
            lv[f'{name} PDL'] = min(b['low'] for b in pb)
            lv[f'{name} PDC'] = pb[-1]['close']
    pe = day.chain.get(('PE', day.trade_strike['PE'])) or []
    if pe:
        lv['PUT Open'] = pe[0]['open']
    return lv


def afl_sr_block(p: Params, side: str, own_close: float, opp_close: Optional[float], atr: Optional[float],
                 levels: Dict[str, float]) -> Optional[str]:
    """His two S/R filters for buying `side`; the name of the blocking level, else None. Filter 1: a level
    on the bought option's way up, [close, close + d]; filter 2: one on the other option's way down,
    [its close − d, its close]. d = floor(min(ATR × sr_atr, sr_cap)) for a CALL, sr_pe_pts for a PUT."""
    import math
    if side == 'CE':
        if not atr:
            return None
        d = math.floor(min(atr * p.sr_atr, p.sr_cap))
    else:
        d = p.sr_pe_pts
    for name, lvl in levels.items():
        if side == 'PE' and not p.pe_sr_open and 'Open' in name:
            continue                    # as his PUT script runs: its open levels never made the list
        if own_close <= lvl <= own_close + d:
            return f'{name} {lvl:.2f} in {own_close:.2f}→{own_close + d:.2f}'
        if opp_close is not None and opp_close - d <= lvl <= opp_close:
            return f'{name} {lvl:.2f} in {OPP[side]} {opp_close - d:.2f}→{opp_close:.2f}'
    return None


def _target_distance(p: Params, vix: float, atr: float, entry: float, levels: Dict[str, float]) -> Tuple[float, str]:
    if p.target_rule == 'afl':
        import math
        mult = max(p.target_min_mult, (vix - 10.0) * p.target_pct / 100.0)
        raw = atr * mult
        t = float(math.floor(min(raw, p.target_cap) if p.target_cap else raw))
        why = (f'ATR {atr:.2f} × max({p.target_min_mult:g}, (VIX {vix:.2f} − 10) × {p.target_pct:g}%) = {raw:.2f}'
               + (f', cap {p.target_cap:g}' if p.target_cap and raw > p.target_cap else '') + ', floored')
    else:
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
                  vix: Optional[float], sr_on: bool, levels: Dict[str, float],
                  prem_path: Optional[List[Optional[Dict[str, float]]]] = None) -> Dict[str, bool]:
    """Every condition for buying `side` on candle `i` of its own 5-minute series. `prem_path` = the five-strike
    readings at the closes of candles i − momentum_bars … i (oldest first), for `momentum_rule='premium'`."""
    c = cs[i]
    a = atr[i]
    rng = c['high'] - c['low']
    upper = c['high'] - max(c['open'], c['close'])
    prev = cs[i - 1] if i >= 1 else None
    own, opp = side, OPP[side]
    mom = opp_mom = 0
    for j in (range(max(1, i - p.momentum_bars + 1), i + 1) if p.momentum_rule != 'premium' else ()):
        cur, before = cs[j], cs[j - 1]
        if p.momentum_rule == 'high':
            up = cur['high'] > before['high']
        elif p.momentum_rule == 'close_high':
            up = cur['close'] > before['high']
        else:
            up = cur['close'] > before['close']
        mom += up
    if p.momentum_rule == 'premium':
        # the AFL: the five-strike premium % at each close against the close before — the side bought rising,
        # the other falling, each in `momentum_need` of the last `momentum_bars` comparisons
        for r0, r1 in zip((prem_path or [])[:-1], (prem_path or [])[1:]):
            if r0 is None or r1 is None:
                continue
            mom += r1[f'{own}_prem'] > r0[f'{own}_prem']
            opp_mom += r1[f'{opp}_prem'] < r0[f'{opp}_prem']
    share = oi_share(read[f'{own}_oi'], read[f'{opp}_oi'])
    if p.opp_prem_max is None:
        prem_ok = read[f'{own}_prem'] >= p.prem_pct and read[f'{opp}_prem'] <= -p.prem_pct
    else:
        prem_ok = read[f'{own}_prem'] > p.prem_pct and read[f'{opp}_prem'] < p.opp_prem_max
    blocked = False
    if sr_on and a and p.sr_rule != 'afl':
        blocked = any(c['close'] < lvl <= c['close'] + p.sr_atr * a for lvl in levels.values())
    out = {
        'green': c['close'] > c['open'],
        'wick': rng > 0 and upper <= p.max_upper_wick_pct / 100.0 * rng,
        'range': a is not None and rng < range_atr_for(p, vix) * a,          # AFL: "less than 1.5 × ATR"
        'supertrend': st[i] is not None and st[i][1] == 1 and c['close'] > st[i][0],
        'vwap': c['close'] > vw[i],
        'prev_high': prev is not None and c['close'] > prev['high'],
        'premium': prem_ok,
        'momentum': mom >= p.momentum_need,
        # 50 = the AFL's "the other side's OI change is greater" (strictly); above 50 a share floor (the videos)
        'oi': share > p.oi_share_pct or (p.oi_share_pct > 50 and share >= p.oi_share_pct),
        'sr': not blocked,
        'vix': vix is not None and vix >= p.min_vix,
    }
    if p.momentum_rule == 'premium':
        out['opp_momentum'] = opp_mom >= p.momentum_need
    return out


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


def _walk_candles(p: Params, cs: List[Dict[str, Any]], k0: int, entry: float, init_sl: float, tdist: float,
                  path: Optional[List[Tuple[int, float]]] = None) -> Tuple[float, int, str, int]:
    """His script's exits on the option's 5-minute candles `cs` (today's), entered at the open of candle `k0`.
    Nothing is checked on the entry candle. Each later candle, in his order: (1) the square-off — a candle
    starting at/after `exit_cutoff` is left at its open; (2) target — high ≥ target, out at the target (the
    open on a gap); (3) near-target lock (high ≥ `lock_at` % of the way → the stop to `lock_to` %, a touch of
    it out at it, whatever the trail mode) and the trail — stop + (highest high of the candles completed
    after the entry candle − entry), out on a CLOSE under it (`tsl_exit='close'`, at that close) or a
    touch (`'touch'`, at it, the open on a gap); (4) the initial stop — low ≤ it, out at it.
    OHLC cannot say whether the high or the low came first; he notes that too. Returns (price, minute,
    reason, end minute of the exit candle)."""
    cut = _mins(p.exit_cutoff)
    target = entry + tdist if tdist > 0 else None
    lock_trig = entry + p.lock_at / 100.0 * tdist if tdist > 0 else None
    lock_px = entry + p.lock_to / 100.0 * tdist if tdist > 0 else None
    locked = False
    tsl = init_sl
    if path is not None:
        path.append((_mins(cs[k0]['time']), round(init_sl, 2)))
    last = cs[k0]
    for c in cs[k0 + 1:]:
        s, e = _mins(c['time']), _mins(c['end'])
        o, h, l, cl = c['open'], c['high'], c['low'], c['close']
        last = c
        if s >= cut:
            return o, s, 'Time exit', e
        if target is not None and h >= target:
            return max(o, target), s, 'Target', e
        armed_now = False
        if lock_trig is not None and not locked and h >= lock_trig:
            locked = armed_now = True
            if path is not None:
                path.append((s, round(lock_px, 2)))
        if locked and l <= lock_px:
            # armed in this candle: it went up to the trigger, then back to the lock; armed earlier: a gap fills at the open
            return (lock_px if armed_now else min(o, lock_px)), s, 'Profit lock', e
        if p.trail != 'off' and tsl > init_sl:
            if p.tsl_exit == 'touch' and l <= tsl:
                return min(o, tsl), s, 'Trailing SL', e
            if p.tsl_exit != 'touch' and cl < tsl:
                return cl, e, 'Trailing SL', e
        if p.trail != 'off' and p.tsl_exit != 'touch' and cl < init_sl:
            return cl, e, 'Stop loss', e                 # his trail starts AT the stop: a close under it is step 3
        if l <= init_sl:
            return min(o, init_sl), s, 'Stop loss', e
        if p.trail != 'off':
            new = init_sl + (h - entry)                   # this candle is now completed: its high lifts the trail
            if new > tsl:
                tsl = new
                if path is not None:
                    path.append((e, round(tsl, 2)))
    return last['close'], _mins(last['end']), 'Session end', _mins(last['end'])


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
    strikes = basket_strikes(day, p) or list(day.strikes)
    out: Dict[str, Any] = {'day': day.day, 'expiry': day.expiry, 'atm': day.atm, 'strikes': strikes,
                           'cstrike': parity_center(day.chain, day.atm),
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
        lv = sd['levels'] if p.sr_rule != 'afl' else {k: v for k, v in afl_levels(day).items()
                                                      if k.startswith('CALL' if side == 'CE' else 'PUT')}
        out['sides'][side] = {'strike': day.trade_strike[side], 'candles': rows,
                              'levels': {k: round(v, 2) for k, v in lv.items()}}
    ce = series['CE']
    for j in range(ce['off'], len(ce['cs'])):
        end = _mins(ce['cs'][j]['end'])
        r = chain_readings(day, end, strikes) if end > 9 * 60 + 20 else None
        if r is None:
            continue
        out['readings'].append({
            'time': ce['cs'][j]['time'], 'ce_prem': round(r['CE_prem'], 2), 'pe_prem': round(r['PE_prem'], 2),
            'ce_oi': r['CE_oi'], 'pe_oi': r['PE_oi'],
            'oi_share_ce_buy': round(oi_share(r['CE_oi'], r['PE_oi']), 1),
            'vix': day.vix.get(_hhmm(end - 1))})
    return out


def _candle_end(m: int, minutes: int, anchor: int = 9 * 60 + 15) -> int:
    """End minute of the `minutes` candle holding minute `m`."""
    return anchor + ((m - anchor) // minutes + 1) * minutes


def run_day(day: DayData, p: Optional[Params] = None) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Every trade of one session, and what stopped the rest (`diag`)."""
    p = p or Params()
    diag: Dict[str, Any] = {'day': day.day, 'signals': 0, 'fails': {}}
    series = day_series(day, p)
    if series is None:
        diag['skip'] = 'no bars for a traded contract'
        return [], diag
    strikes = basket_strikes(day, p)
    if strikes is None:
        diag['skip'] = 'parity basket not read'
        return [], diag
    from trading_app.Backtest.event_blackout_filter import event_for, reason as ev_reason
    trades: List[Dict[str, Any]] = []
    ev_seen: set = set()
    # busy[side]: the minute that side's trade ends (both sides share it under one_at_a_time)
    busy = {'CE': -1, 'PE': -1}
    exit_end = {'CE': -1, 'PE': -1}                    # end of the candle a side's last trade left in
    pullback_ok = {'CE': True, 'PE': True}
    sr_active = p.sr_block == 'on'
    e_start = {'CE': _mins(p.entry_start), 'PE': _mins(p.pe_entry_start)}
    e_end = _mins(p.entry_end)
    sides = [s for s in SIDES if p.direction in ('both', s.lower())]
    sr_levels = afl_levels(day) if p.sr_rule == 'afl' else {}
    # Walk the candle closes in time; both series share the 09:15-anchored grid.
    ends = sorted({_mins(c['end']) for s in SIDES for c in series[s]['cs'][series[s]['off']:]})
    at = {s: {_mins(c['end']): j for j, c in enumerate(series[s]['cs']) if j >= series[s]['off']} for s in SIDES}
    for end in ends:
        if p.max_trades and sum(1 for t in trades if not t.get('event_blackout')) >= p.max_trades:
            break
        for side in SIDES:
            sd = series[side]
            idx = at[side].get(end)
            if idx is None:
                continue
            c, pc = sd['cs'][idx], sd['cs'][idx - 1] if idx >= 1 else None
            if p.reentry == 'red':
                # his State 2 → 3: a red candle completed after the exit — the exit candle itself counts
                if c['close'] < c['open'] and end >= exit_end[side]:
                    pullback_ok[side] = True
            elif pc is not None and c['close'] < pc['close'] and end > busy[side]:
                pullback_ok[side] = True
        if end > e_end:
            continue
        if p.stop_after_win:
            booked = [t['pnl'] for t in trades if not t.get('event_blackout')]
            if (sum(booked) >= p.day_goal_pts and sum(booked) > 0) if p.day_goal_pts > 0 else any(x > 0 for x in booked):
                break
        read = chain_readings(day, end, strikes)
        if read is None:
            continue
        vix = day.vix.get(_hhmm(end - 1))
        for side in sides:
            if end <= busy[side] or end < e_start[side]:
                continue
            sd = series[side]
            idx = at[side].get(end)
            if idx is None or sd['atr'][idx] is None:
                continue
            prem_path = None
            if p.momentum_rule == 'premium':
                prem_path = []
                for j in range(idx - p.momentum_bars, idx + 1):
                    m_end = _mins(sd['cs'][j]['end']) if j >= sd['off'] else None
                    prem_path.append(chain_readings(day, m_end, strikes) if m_end and m_end >= 9 * 60 + 20 else None)
            checks = signal_checks(p, side, sd['cs'], idx, sd['atr'], sd['st'], sd['vw'], read, vix,
                                   sr_active, sd['levels'], prem_path)
            sr_why = None
            if p.sr_rule == 'afl':
                on = sr_active if p.sr_block != 'vix' else (vix is not None and vix < p.side_vix)
                if on:
                    oidx = at[OPP[side]].get(end)
                    opp_close = series[OPP[side]]['cs'][oidx]['close'] if oidx is not None else None
                    sr_why = afl_sr_block(p, side, sd['cs'][idx]['close'], opp_close, sd['atr'][idx], sr_levels)
                checks['sr'] = sr_why is None
            if p.need_pullback and not pullback_ok[side]:
                checks['pullback'] = False
            if p.index_side and day.prev_close:
                ib = day.index.get(_hhmm(end - 1))
                checks['index'] = ib is not None and ((ib['close'] > day.prev_close) == (side == 'CE'))
            if p.sr_block == 'vix' and p.sr_rule != 'afl':
                # part 1: below VIX 13 the S/R lines block, above it they are not considered
                checks['sr'] = signal_checks(p, side, sd['cs'], idx, sd['atr'], sd['st'], sd['vw'], read, vix,
                                             vix is not None and vix < p.side_vix, sd['levels'], prem_path)['sr']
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
            k0 = next((j for j in range(idx + 1, len(sd['cs'])) if _mins(sd['cs'][j]['time']) == t0), None)
            if p.exit_bars == '5m' and k0 is not None:
                xpx, xm, reason, x_end = _walk_candles(p, sd['cs'], k0, entry, init_sl, tdist, spath)
            else:
                xpx, xm, reason = _walk(p, sd['bars'], t0, entry, init_sl, tdist, spath)
                x_end = _candle_end(xm, p.bar_minutes)
            pnl = round(xpx - entry, 2)
            ib_in, ib_out = day.index.get(_hhmm(t0)), day.index.get(_hhmm(min(xm, 15 * 60 + 29)))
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
                'expiry': day.expiry, 'atm': day.atm, 'basket': f'{strikes[0]}-{strikes[-1]}',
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
            for s2 in (SIDES if p.one_at_a_time else (side,)):
                busy[s2] = max(busy[s2], xm)
            exit_end[side] = x_end
            pullback_ok[side] = False
            if p.sr_block == 'after_fail' and reason not in ('Target', 'Profit lock'):
                sr_active = True
            if p.one_at_a_time:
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
    'target_cap': [30.0, 50.0, 80.0],
    'max_range_atr': [1.5, 2.0, 2.5, 3.0, 0.0],          # 0 = by VIX
    'sr_block': ['on', 'after_fail', 'off'],
    'index_side': [True, False],
    'stop_after_win': [True, False],
}
SWEEP_WALK: Dict[str, List[Any]] = {
    'sl_atr': [1.0, 1.5, 2.0, 3.0],
    'trail': ['candle', 'running'],
    'max_upper_wick_pct': [20.0, 30.0, 40.0, 50.0],
    'oi_share_pct': [50.0, 55.0, 60.0],
    'prem_pct': [3.0, 5.0, 7.0],
    'momentum_need': [1, 2, 3],
    'momentum_rule': ['premium', 'high', 'close', 'close_high'],
    'tsl_exit': ['close', 'touch'],
    'exit_bars': ['5m', '1m'],
    'basket': ['parity', 'atm'],
    'min_vix': [0.0, 10.0],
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
            trades = run_all(days, p)
            row.update(score_trades(trades, lot_value, lots, brokerage, split),
                       cap_peak=cap_peak(trades, lambda t: t['entry_premium'] * lot_value * lots))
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
