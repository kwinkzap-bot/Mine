"""📊 RSI VWAP Logic — NIFTY index + its CE and PE, 5-minute charts (the user's TradingView layout, 2026-12-09).

The rule as asked: on 5-minute candles, SMA 6 and VWAP touch, and RSI 14 and its smoothing MA (EMA 14) touch, on
the same candle or one candle apart — on all three charts (NIFTY index, the CE, the PE) at the same time, around
10:20. Strikes from the first 5-minute candle's close (09:15-09:19): the 100 below it for the CE, the 100 above for
the PE (25,880 → 25800 CE / 25900 PE). Stop = an option candle closing below its SMA 6, plus a stop trailed every
20 points.

What the ask left open, and how it is read here (each one a parameter):

* **When**: the signal is read at the close of every candle `start` … `end` (the user, 2026-12-09: from 09:20 until
  15:00 — first buy 09:25, last 15:05; it was 10:15-10:20 at first). At that close every chart must show an SMA/VWAP
  touch and an RSI/MA touch on that candle or the `window` (1) before it, the two at most `window` candles apart.
  The first close where all three charts agree is the signal; bought at the next minute's open.
* **Touch**: the two lines cross between the previous candle and this one, or sit within a tolerance: SMA/VWAP
  `touch_pct` (0.5 %) of an option's close, `index_touch_pct` (0.02 %, ≈ 5 pts) of NIFTY's; RSI/MA `rsi_touch` (1)
  RSI point.
* **Which option**: `side='auto'` buys the one turning up at the signal close — its close above its SMA 6 AND its
  RSI above its MA — and skips the day when both or neither are; 'ce' / 'pe' force a side.
* **Stops**: a 5-minute option candle closing below its SMA 6 exits at that close (`sma_exit`). A fixed stop rests
  `sl_pts` (20) under the fill; each time the best price since the fill gains another `trail_step` (20) points the
  stop moves up 20 — +20 → cost, +40 → +20, … — touched on 1-minute bars (a gap fills at the open). Square-off 15:15.
* **VWAP**: session-anchored on hlc3 × volume; the NIFTY index has no volume, so its VWAP is the equal-weight
  session average of hlc3 (as the 3 SuperTrend filter reads it).
* **Warm-up**: SMA / RSI / MA run over the previous session's candles too, as TradingView's do.

Pure: the data loader is service/rsi_vwap_data.py.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Sequence

DEFAULTS: Dict[str, Any] = dict(
    start='09:20', end='15:00', window=1,
    sma_len=6, rsi_len=14, rsi_ma='ema', rsi_ma_len=14,
    touch_pct=0.5, index_touch_pct=0.02, rsi_touch=1.0, charts='all', side='auto',
    sl_pts=20.0, trail_step=20.0, target_pts=0.0, sma_exit=True,
    square_off='15:15', max_trades=1,
)
TF = 5
_OPEN = 9 * 60 + 15
_CLOSE = 15 * 60 + 30


def _hm(m: int) -> str:
    return f'{m // 60:02d}:{m % 60:02d}'


def _mins(hm: str) -> int:
    return int(hm[:2]) * 60 + int(hm[3:5])


@dataclass
class DayData:
    day: str
    expiry: str
    close_0920: float
    strikes: Dict[str, int]                     # {'CE': 25800, 'PE': 25900}
    index: Dict[str, Dict[str, Any]]            # HH:MM → 1-minute bar, today
    index_prev: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    opt: Dict[str, List[Dict[str, Any]]] = field(default_factory=dict)       # 'CE' / 'PE' → today's 1-minute rows
    opt_prev: Dict[str, List[Dict[str, Any]]] = field(default_factory=dict)  # the same contract, the session before


# ── candles and indicators ─────────────────────────────────────────────────────

def candles(rows: Sequence[Dict[str, Any]], session: str) -> List[Dict[str, Any]]:
    """1-minute rows (each with 'time' HH:MM, OHLC, optional volume) → 09:15-anchored 5-minute candles."""
    out: Dict[int, Dict[str, Any]] = {}
    for r in sorted(rows, key=lambda r: r['time']):
        m = _mins(r['time'])
        if m < _OPEN or m >= _CLOSE:
            continue
        k = _OPEN + (m - _OPEN) // TF * TF
        c = out.get(k)
        v = float(r.get('volume') or 0)
        if c is None:
            out[k] = {'session': session, 'time': _hm(k), 'start': k, 'open': float(r['open']), 'high': float(r['high']),
                      'low': float(r['low']), 'close': float(r['close']), 'volume': v, 'last': m}
        else:
            c['high'] = max(c['high'], float(r['high']))
            c['low'] = min(c['low'], float(r['low']))
            c['close'] = float(r['close'])
            c['volume'] += v
            c['last'] = m
    return [out[k] for k in sorted(out)]


def sma(x: Sequence[float], n: int) -> List[float]:
    out, s = [], 0.0
    for i, v in enumerate(x):
        s += v
        if i >= n:
            s -= x[i - n]
        out.append(s / n if i >= n - 1 else math.nan)
    return out


def _rma(x: Sequence[float], n: int) -> List[float]:
    """TradingView ta.rma: seeded with the SMA of the first n values, NaNs skipped at the front."""
    out, prev, seed = [], math.nan, []
    for v in x:
        if math.isnan(v):
            out.append(math.nan)
            continue
        if math.isnan(prev):
            seed.append(v)
            if len(seed) == n:
                prev = sum(seed) / n
            out.append(prev)
            continue
        prev = (prev * (n - 1) + v) / n
        out.append(prev)
    return out


def _ema(x: Sequence[float], n: int) -> List[float]:
    a = 2.0 / (n + 1)
    out, prev, seed = [], math.nan, []
    for v in x:
        if math.isnan(v):
            out.append(math.nan)
            continue
        if math.isnan(prev):
            seed.append(v)
            if len(seed) == n:
                prev = sum(seed) / n
            out.append(prev)
            continue
        prev = a * v + (1 - a) * prev
        out.append(prev)
    return out


def _wma(x: Sequence[float], n: int) -> List[float]:
    w = list(range(1, n + 1))
    out = []
    for i in range(len(x)):
        win = x[max(0, i - n + 1):i + 1]
        out.append(sum(a * b for a, b in zip(win, w)) / sum(w)
                   if len(win) == n and not any(math.isnan(v) for v in win) else math.nan)
    return out


def _nan_sma(x: Sequence[float], n: int) -> List[float]:
    out = []
    for i in range(len(x)):
        win = x[max(0, i - n + 1):i + 1]
        out.append(sum(win) / n if len(win) == n and not any(math.isnan(v) for v in win) else math.nan)
    return out


def rsi(close: Sequence[float], n: int = 14) -> List[float]:
    """Wilder's RSI, TradingView's ta.rsi."""
    if not close:
        return []
    up = [math.nan] + [max(close[i] - close[i - 1], 0.0) for i in range(1, len(close))]
    dn = [math.nan] + [max(close[i - 1] - close[i], 0.0) for i in range(1, len(close))]
    au, ad = _rma(up, n), _rma(dn, n)
    out = []
    for u, d in zip(au, ad):
        if math.isnan(u) or math.isnan(d):
            out.append(math.nan)
        else:
            out.append(100.0 if d == 0 else (0.0 if u == 0 else 100 - 100 / (1 + u / d)))
    return out


def ma(x: Sequence[float], kind: str, n: int) -> List[float]:
    if kind == 'sma':
        return _nan_sma(x, n)
    if kind in ('smma', 'rma'):
        return _rma(x, n)
    if kind == 'wma':
        return _wma(x, n)
    return _ema(x, n)


def vwap(cs: Sequence[Dict[str, Any]]) -> List[float]:
    """Session-anchored VWAP on hlc3; equal weight while the session has traded no volume (an index)."""
    out, sess, pv, vol, tp_sum, cnt = [], None, 0.0, 0.0, 0.0, 0
    for c in cs:
        if c['session'] != sess:
            sess, pv, vol, tp_sum, cnt = c['session'], 0.0, 0.0, 0.0, 0
        tp = (c['high'] + c['low'] + c['close']) / 3
        pv += tp * c['volume']
        vol += c['volume']
        tp_sum += tp
        cnt += 1
        out.append(pv / vol if vol > 0 else tp_sum / cnt)
    return out


def chart(prev_rows, today_rows, prev_day: str, day: str, p: Dict[str, Any], tol_pct: Optional[float] = None) -> Dict[str, Any]:
    """One chart's 5-minute candles (previous session + today) with SMA, VWAP, RSI, RSI MA and the touch flags."""
    cs = candles(prev_rows or [], prev_day) + candles(today_rows or [], day)
    close = [c['close'] for c in cs]
    s, v, r = sma(close, int(p['sma_len'])), vwap(cs), rsi(close, int(p['rsi_len']))
    rm = ma(r, p['rsi_ma'], int(p['rsi_ma_len']))
    ch = {'candles': cs, 'sma': s, 'vwap': v, 'rsi': r, 'rsi_ma': rm,
          'today': {c['time']: i for i, c in enumerate(cs) if c['session'] == day}}
    ch['_dp'], ch['_xp'] = _gaps(cs, s, v)
    ch['_dr'], ch['_xr'] = _gaps(cs, r, rm)
    return retouch(ch, float(p['touch_pct'] if tol_pct is None else tol_pct), float(p['rsi_touch']))


def _gaps(cs, a, b):
    """|a − b| per candle (NaN where either is missing) and whether they crossed since the previous candle of the
    same session (VWAP restarts each morning)."""
    gap, cross = [], []
    for i, c in enumerate(cs):
        if math.isnan(a[i]) or math.isnan(b[i]):
            gap.append(math.nan)
            cross.append(False)
            continue
        gap.append(abs(a[i] - b[i]))
        cross.append(i > 0 and cs[i - 1]['session'] == c['session'] and not math.isnan(a[i - 1])
                     and not math.isnan(b[i - 1]) and (a[i] - b[i]) * (a[i - 1] - b[i - 1]) <= 0)
    return gap, cross


def retouch(ch: Dict[str, Any], tol_pct: float, rsi_tol: float) -> Dict[str, Any]:
    """The chart with its touch flags for these tolerances: a cross, or SMA/VWAP within `tol_pct` % of the close,
    RSI/MA within `rsi_tol` points. The indicators are shared, so a sweep builds them once."""
    cs = ch['candles']
    pt = [x or (g == g and g <= c['close'] * tol_pct / 100.0) for c, g, x in zip(cs, ch['_dp'], ch['_xp'])]
    rt = [x or (g == g and g <= rsi_tol) for g, x in zip(ch['_dr'], ch['_xr'])]
    return {**ch, 'price_touch': pt, 'rsi_touch': rt}




def _rows_of(bars: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [{'time': k, **{f: b[f] for f in ('open', 'high', 'low', 'close')}, 'volume': b.get('volume') or 0}
            for k, b in sorted(bars.items())]


def confluence(ch: Dict[str, Any], k_time: str, p: Dict[str, Any]) -> Optional[Dict[str, str]]:
    """At the close of today's candle `k_time`: an SMA/VWAP touch and an RSI/MA touch on that candle or the `window`
    before it (today's only), at most `window` candles apart; None if either is missing."""
    idx = ch['today']
    if k_time not in idx:
        return None
    k = idx[k_time]
    lo = max(min(idx.values()), k - int(p['window']))
    pt = [i for i in range(lo, k + 1) if ch['price_touch'][i]]
    rt = [i for i in range(lo, k + 1) if ch['rsi_touch'][i]]
    if not pt or not rt:
        return None
    best = min(((i, j) for i in pt for j in rt), key=lambda ij: (abs(ij[0] - ij[1]), -max(ij)))
    if abs(best[0] - best[1]) > int(p['window']):
        return None
    return {'sma_vwap': ch['candles'][best[0]]['time'], 'rsi_ma': ch['candles'][best[1]]['time']}


def _up(ch: Dict[str, Any], i: int) -> bool:
    """Turning up at candle i: close above its SMA and RSI above its MA."""
    s, r, m = ch['sma'][i], ch['rsi'][i], ch['rsi_ma'][i]
    return (not any(math.isnan(x) for x in (s, r, m))) and ch['candles'][i]['close'] > s and r > m


# ── the day ────────────────────────────────────────────────────────────────────

def run_day(d: DayData, p: Dict[str, Any], prev_day: str = 'prev') -> Dict[str, Any]:
    """{'trades': [...], 'why': str | None, 'signal': {...} | None} for one session."""
    p = {**DEFAULTS, **(p or {})}
    charts = {'CE': chart(d.opt_prev.get('CE'), d.opt.get('CE'), prev_day, d.day, p),
              'PE': chart(d.opt_prev.get('PE'), d.opt.get('PE'), prev_day, d.day, p)}
    if p['charts'] == 'all':
        charts['NIFTY'] = chart(_rows_of(d.index_prev), _rows_of(d.index), prev_day, d.day, p, p['index_touch_pct'])
    times = [_hm(m) for m in range(_mins(p['start']), _mins(p['end']) + 1, TF)]
    trades: List[Dict[str, Any]] = []
    why = 'no confluence on all charts'
    signal = None
    busy = 0                                      # one trade at a time: the next signal must close after the exit
    for kt in times:
        if len(trades) >= int(p['max_trades']):
            break
        if _mins(kt) + TF <= busy:
            continue
        found = {name: confluence(ch, kt, p) for name, ch in charts.items()}
        if not all(found.values()):
            continue
        ce_up = _up(charts['CE'], charts['CE']['today'][kt])
        pe_up = _up(charts['PE'], charts['PE']['today'][kt])
        side = p['side'].upper() if p['side'] in ('ce', 'pe') else ('CE' if ce_up and not pe_up
                                                                     else 'PE' if pe_up and not ce_up else None)
        signal = {'candle': kt, 'touches': found, 'ce_up': ce_up, 'pe_up': pe_up, 'side': side}
        if side is None:
            why = f'confluence at {kt} but {"both" if ce_up else "neither"} option turning up'
            continue
        t = _walk(d, charts, side, kt, p)
        if t is None:
            why = f'confluence at {kt}: no {side} minutes after it'
            continue
        t['touches'] = found
        trades.append(t)
        why = None
        busy = t['exit_min']
    return {'trades': trades, 'why': why, 'signal': signal}


def _walk(d: DayData, charts: Dict[str, Any], side: str, kt: str, p: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Bought at the open of the minute after candle `kt` closes; out on the stop / trail / target touch,
    a candle closing under its SMA, or the square-off."""
    ch = charts[side]
    mins = sorted(d.opt.get(side) or [], key=lambda r: r['time'])
    entry_min = _mins(kt) + TF
    sq = _mins(p['square_off'])
    bars = [r for r in mins if _mins(r['time']) >= entry_min]
    if not bars or _mins(bars[0]['time']) >= sq:
        return None
    sma_at = {c['time']: (ch['sma'][i], c) for c, i in ((c, i) for i, c in enumerate(ch['candles'])) if c['session'] == d.day}
    fill = float(bars[0]['open'])
    step = float(p['trail_step'] or 0)
    stop = fill - float(p['sl_pts']) if p['sl_pts'] else -math.inf
    target = fill + float(p['target_pts']) if p['target_pts'] else math.inf
    best = fill
    exit_px = reason = exit_time = None
    path = [(bars[0]['time'], round(stop, 2))] if stop > -math.inf else []
    for r in bars:
        m = _mins(r['time'])
        o, h, lo, c = (float(r[k]) for k in ('open', 'high', 'low', 'close'))
        if m >= sq:
            exit_px, reason, exit_time = o, f'Square-off {p["square_off"]}', r['time']
            break
        if lo <= stop:
            exit_px = min(o, stop)
            reason = 'Trail SL' if stop >= fill else 'Stop loss'
            exit_time = r['time']
            break
        if h >= target:
            exit_px, reason, exit_time = max(o, target), 'Target', r['time']
            break
        best = max(best, h)
        if step > 0:
            k = int((best - fill) // step)
            if k >= 1 and fill + (k - 1) * step > stop:
                stop = fill + (k - 1) * step
                path.append((r['time'], round(stop, 2)))
        # the 5-minute candle this minute ends
        if (m - _OPEN) % TF == TF - 1 and p['sma_exit']:
            ct = _hm(_OPEN + (m - _OPEN) // TF * TF)
            sv = sma_at.get(ct)
            if sv and not math.isnan(sv[0]) and sv[1]['close'] < sv[0]:
                exit_px, reason, exit_time = sv[1]['close'], 'Close < SMA', _hm(m + 1)
                break
    if exit_px is None:                     # data ended before the square-off
        r = bars[-1]
        exit_px, reason, exit_time = float(r['close']), 'Last bar', _hm(_mins(r['time']) + 1)
    idx_at = lambda hm: (d.index.get(hm) or {}).get('open') or (d.index.get(_hm(_mins(hm) - 1)) or {}).get('close')
    ein, eout = idx_at(bars[0]['time']), idx_at(exit_time)
    pts = round(float(exit_px) - fill, 2)
    return {
        'symbol': 'NIFTY', 'option_type': side, 'strike': d.strikes[side], 'expiry': d.expiry,
        'direction': 'BUY', 'signal_candle': kt,
        'entry_time': f'{d.day} {bars[0]["time"]}:00', 'exit_time': f'{d.day} {exit_time}:00',
        'exit_min': _mins(exit_time),
        'entry_premium': round(fill, 2), 'exit_premium': round(float(exit_px), 2), 'pnl': pts,
        'entry_price': round(float(ein), 2) if ein else None, 'exit_price': round(float(eout), 2) if eout else None,
        'stock_pnl': round(float(eout) - float(ein), 2) if ein and eout else None,
        'exit_reason': reason, 'best_premium': round(best, 2), 'trail_path': path,
        'pnl_pct': round(100 * pts / fill, 2) if fill else 0.0,
        'result': 'WIN' if pts > 0 else ('LOSS' if pts < 0 else 'SCRATCH'),
    }


def run_all(days: Sequence[DayData], p: Dict[str, Any]) -> Dict[str, Any]:
    """Every session in order; each one's warm-up is its own previous session (loaded beside it)."""
    trades, log = [], []
    for d in days:
        r = run_day(d, p)
        trades += r['trades']
        log.append({'date': d.day, 'strikes': d.strikes, 'traded': len(r['trades']), 'why': r['why'],
                    'signal': r['signal']})
    return {'trades': trades, 'days': log}


# ── ⚡ Find Best Params ────────────────────────────────────────────────────────
# The page's indicator lengths (SMA / RSI / RSI MA), its `start` candle and square-off are the rule; the sweep walks
# when the signal may come, how close a "touch" is, which charts must agree, and the exits. One trade a day.
SWEEP_GRID: Dict[str, Sequence] = dict(
    end=('10:00', '10:30', '11:00', '12:00', '13:00', '14:00', '15:00'),
    window=(0, 1, 2), touch_pct=(0.25, 0.5, 1.0, 2.0), index_touch_pct=(0.02, 0.05, 0.1), rsi_touch=(1.0, 2.0, 3.0),
    charts=('all', 'options'),
)
EXIT_GRID: Dict[str, Sequence] = dict(
    sl_pts=(0.0, 10.0, 20.0, 30.0), trail_step=(0.0, 10.0, 20.0, 30.0), target_pts=(0.0, 30.0, 60.0),
    sma_exit=(True, False),
)
MIN_TRADES = 10


def score_of(net: float, dd: float, win: float) -> float:
    """(net ÷ max DD) × (win % ÷ 50), after costs; 0 when net ≤ 0 — Hull Suite's / Index Contribution's Score."""
    return 0.0 if net <= 0 else round(net / max(dd, 1.0) * (win / 50.0), 3)


def stats(pnl: Sequence[float]) -> Dict[str, float]:
    n = len(pnl)
    if not n:
        return dict(trades=0, win=0.0, net=0.0, dd=0.0, pf=0.0, worst=0.0, avg=0.0)
    eq = peak = dd = gw = gl = 0.0
    wins = 0
    for x in pnl:
        eq += x
        peak = max(peak, eq)
        dd = max(dd, peak - eq)
        if x > 0:
            gw += x
            wins += 1
        elif x < 0:
            gl -= x
    return dict(trades=n, win=round(100.0 * wins / n, 1), net=round(eq, 2), dd=round(dd, 2),
                pf=round(gw / gl, 2) if gl else (99.0 if gw else 0.0), worst=round(min(pnl), 2), avg=round(eq / n, 2))


def _first_signal(charts: Dict[str, Any], names: Sequence[str], times: Sequence[str], window: int,
                  p: Dict[str, Any], d: DayData, side: str) -> Optional[tuple]:
    """run_day's choice for max_trades = 1: the first candle close where every chart in `names` agrees and an option
    can be picked (and has minutes to buy), as (kt, side)."""
    q = {**p, 'window': window}
    sq = _mins(p['square_off'])
    for kt in times:
        if not all(confluence(charts[n], kt, q) for n in names):
            continue
        ce_up = _up(charts['CE'], charts['CE']['today'][kt])
        pe_up = _up(charts['PE'], charts['PE']['today'][kt])
        s = side.upper() if side in ('ce', 'pe') else ('CE' if ce_up and not pe_up else 'PE' if pe_up and not ce_up else None)
        if s is None:
            continue
        em = _mins(kt) + TF
        if any(em <= _mins(r['time']) < sq for r in d.opt.get(s) or []):
            return kt, s
    return None


def sweep(days: Sequence[DayData], page: Dict[str, Any], rupees: Callable[[float], float],
          grid: Optional[Dict[str, Sequence]] = None, exit_grid: Optional[Dict[str, Sequence]] = None,
          skip: Optional[Callable[[str], bool]] = None, min_trades: int = MIN_TRADES, keep: int = 40,
          progress: Optional[Callable[[int, int, str], None]] = None) -> Dict[str, Any]:
    """Every SWEEP_GRID × EXIT_GRID combination with the page's other settings, one trade a day, ₹ = rupees(points).
    `skip(entry_time)` drops a trade (RBI windows, as BACKTEST drops them). A row equals run_all of combo_params(row)."""
    page = {**DEFAULTS, **page}
    grid = grid or SWEEP_GRID
    exit_grid = exit_grid or EXIT_GRID
    last = max(grid['end'])
    times = [_hm(m) for m in range(_mins(page['start']), _mins(last) + 1, TF)]
    base = []
    for i, d in enumerate(days):
        base.append({'CE': chart(d.opt_prev.get('CE'), d.opt.get('CE'), 'prev', d.day, page),
                     'PE': chart(d.opt_prev.get('PE'), d.opt.get('PE'), 'prev', d.day, page),
                     'NIFTY': chart(_rows_of(d.index_prev), _rows_of(d.index), 'prev', d.day, page,
                                    page['index_touch_pct'])})
        if progress and i % 25 == 0:
            progress(i, len(days), 'sessions charted')
    half = days[len(days) // 2].day if days else ''
    exits = [dict(zip(exit_grid, v)) for v in _product(*exit_grid.values())]
    walks: Dict[tuple, Optional[Dict[str, Any]]] = {}
    rows: List[Dict[str, Any]] = []
    sig_keys = [(tp, it, rt, ch, w) for tp in grid['touch_pct'] for it in grid['index_touch_pct']
                for rt in grid['rsi_touch'] for ch in grid['charts'] for w in grid['window']]
    tol_cache: Dict[tuple, List[Dict[str, Any]]] = {}
    combos = 0
    for n_sig, (tp, it, rt, chs, w) in enumerate(sig_keys):
        if chs == 'options' and it != grid['index_touch_pct'][0]:
            continue                                # the index tolerance means nothing without the index
        tk = (tp, it, rt)
        if tk not in tol_cache:
            tol_cache.clear()
            tol_cache[tk] = [{'CE': retouch(b['CE'], tp, rt), 'PE': retouch(b['PE'], tp, rt),
                              'NIFTY': retouch(b['NIFTY'], it, rt)} for b in base]
        charts_by_day = tol_cache[tk]
        names = ('CE', 'PE', 'NIFTY') if chs == 'all' else ('CE', 'PE')
        sig = [_first_signal(charts_by_day[i], names, times, w, page, d, page['side']) for i, d in enumerate(days)]
        for end in grid['end']:
            picks = [(i, s) for i, s in enumerate(sig) if s and s[0] <= end]
            for ex in exits:
                combos += 1
                ek = (ex['sl_pts'], ex['trail_step'], ex['target_pts'], ex['sma_exit'])
                pnl, reasons, h1, dearest = [], {}, 0.0, 0.0
                for i, (kt, s) in picks:
                    key = (i, kt, s) + ek
                    if key not in walks:
                        walks[key] = _walk(days[i], base[i], s, kt, {**page, **ex})
                    t = walks[key]
                    if t is None or (skip and skip(t['entry_time'])):
                        continue
                    x = rupees(t['pnl'])
                    pnl.append(x)
                    dearest = max(dearest, t['entry_premium'])      # one trade a day: the most ever open at once
                    reasons[t['exit_reason']] = reasons.get(t['exit_reason'], 0) + 1
                    if t['entry_time'][:10] < half:
                        h1 += x
                if len(pnl) < min_trades:
                    continue
                st = stats(pnl)
                rows.append({'end': end, 'window': w, 'touch_pct': tp, 'index_touch_pct': it, 'rsi_touch': rt,
                             'charts': chs, **ex, **st, 'score': score_of(st['net'], st['dd'], st['win']),
                             'h1': round(h1, 2), 'h2': round(st['net'] - h1, 2), 'prem_peak': dearest,
                             'trail_exits': reasons.get('Trail SL', 0), 'stops': reasons.get('Stop loss', 0),
                             'sma_exits': reasons.get('Close < SMA', 0), 'targets': reasons.get('Target', 0),
                             'time_exits': sum(v for k, v in reasons.items() if k.startswith('Square-off'))})
        if progress:
            progress(n_sig + 1, len(sig_keys), 'signal settings')
    # settings that book the very same trades are one row (the first in grid order — the tightest), counted in `same`
    same: Dict[tuple, int] = {}
    for r in rows:
        k = (r['trades'], r['net'], r['dd'], r['worst'])
        same[k] = same.get(k, 0) + 1
    seen, out = set(), []
    for r in sorted(rows, key=lambda r: (-r['score'], -r['net'])) + sorted(rows, key=lambda r: -r['net']):
        k = (r['trades'], r['net'], r['dd'], r['worst'])
        if k in seen:
            continue
        seen.add(k)
        out.append({**r, 'same': same[k]})
        if len(out) >= 2 * keep:
            break
    return {'rows': out, 'combos': combos, 'tested': len(rows), 'half': half}


def combo_params(row: Dict[str, Any], page: Dict[str, Any]) -> Dict[str, Any]:
    """The run_all parameters of a board row: the page's, the row's swept fields, one trade a day."""
    return {**DEFAULTS, **page, **{k: row[k] for k in (*SWEEP_GRID, *EXIT_GRID)}, 'max_trades': 1}


def _product(*seqs):
    from itertools import product
    return product(*seqs)
