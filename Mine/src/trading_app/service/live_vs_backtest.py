"""Today's live algo trades beside what the Backtest page's own logic makes of today.

The Active Trade tab's ⚖ Compare button asks, per live algo, "on today's candles, with this
algo's settings as they are now, which trades would the backtest have taken, and where did
live differ?". Nothing here re-states a rule: each algo is replayed through the engine its
Backtest-page run uses, built the way the live thread builds it —

* **Simple Trader 1-7 / ST Touch Break (specs 8-15)**: ``spec.cls`` with the live
  ``engine_kwargs`` (ST Touch Break: ``st_touch_break_live_engine.engine_for``'s numbers, plus
  the 1-minute frame the backtest walks), ``engine.run()``, then the option leg priced by
  ``attach_option_legs`` (through ``price_with_reentries`` where the engine re-enters after a
  premium stop) — the /backtest run routes' own steps.
* **CPR Logic**: ``cpr_trade_rule.propose_all`` on the session's 5-minute chart, as the
  /cpr-logic sheet's Update button replays a session (``cpr_backtest_service.chart_rows``).
  Index points only: CPR decides and exits on NIFTY levels.
* **2nd 30s Candle**: ``SecondCandleBacktestEngine`` with the live params (``sc_state.json``)
  on the session's 30-second NIFTY bars; the option leg is read off the running weekly's own
  Fyers 30-second bars (``price_sc_fyers``) — here only; the Backtest page prices it on Breeze.
* **30-Min Fakeout**: ``ThirtyMinFakeoutEngine`` per stock with that stock's
  ``TMF_SYMBOL_DEFAULTS`` combo and the live cutoff, on its 1-minute bars — with
  ``target_rule='to_entry'``, the live target (the session extreme up to the entry), since the
  Backtest page's full-session target is hindsight and would differ on every trade by design.

The data loaders are the caller's (the route hands in the /backtest loaders), so this module
runs on whatever the Backtest page would read and is tested without a broker.

``match`` pairs the two lists by side and entry time; every pair says what differs.
"""
from __future__ import annotations

import logging
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger(__name__)

# Entry minutes further apart than this are two different trades, not one trade late.
MATCH_TOLERANCE_MIN = 15
# A difference under these is the same price read a second apart, not a difference.
INDEX_TOL = 3.0          # index points
PREMIUM_TOL = 2.0        # option premium points
TIME_TOL_MIN = 1         # minutes
# An index gap at the SAME minute (entry or exit time within TIME_TOL_MIN) up to this share of the
# index is execution: the backtest books the level / the candle's close, live the LTP a few seconds
# on. 2 Dec 2026: Simple Trader 2 bought at 09:18:10 with NIFTY 6.2 under the 09:18 open the
# backtest books; Touch Break 4-6 (BANKNIFTY) sold 8 pts through the line at 11:53:06 where the
# backtest books that wick minute's close — read as "logic differs" against a flat 3 points.
INDEX_FILL_PCT = 0.03


def _hhmm(v: Any) -> Optional[str]:
    """'2026-11-17 11:57:00' / '2026-11-17T11:57:05' / '11:57' → '11:57'."""
    if not v:
        return None
    s = str(v)
    if len(s) >= 16 and s[10] in ' T':
        return s[11:16]
    return s[:5] if len(s) >= 5 and s[2] == ':' else None


def _mins(hhmm: Optional[str]) -> Optional[int]:
    return int(hhmm[:2]) * 60 + int(hhmm[3:5]) if hhmm else None


def _side(v: Any) -> str:
    s = str(v or '').lower()
    return 'BUY' if s in ('buy', 'long') else 'SELL' if s in ('sell', 'short') else str(v or '')


def _avg(legs: List[Dict[str, Any]], key: str) -> Optional[float]:
    num = den = 0.0
    for l in legs:
        if l.get(key) is not None:
            q = float(l.get('qty') or l.get('lots') or 1)
            num += float(l[key]) * q
            den += q
    return round(num / den, 2) if den else None


# ── live side ────────────────────────────────────────────────────────────────

def live_simple(state: Dict[str, Any], date_str: str) -> List[Dict[str, Any]]:
    """Today's Simple Trader / ST Touch Break trades off the algo's day state. Trades that never
    reached an order (armed, not triggered) are not trades; missed / failed ones are kept, since
    a backtest trade beside one says why live has nothing."""
    day = (state or {}).get('day') or {}
    if day.get('date') != date_str:
        return []
    out = []
    for t in day.get('trades') or []:
        if t.get('status') not in ('open', 'closed', 'failed', 'missed'):
            continue
        legs = list((t.get('legs') or {}).values())
        opt = t.get('option') or {}
        out.append({
            'n': t.get('n'), 'status': t.get('status'), 'mode': t.get('mode'), 'side': _side(t.get('type')),
            'entry_time': _hhmm(t.get('entry_time')), 'exit_time': _hhmm(t.get('exit_time')),
            'index_entry': t.get('index_entry'), 'index_exit': t.get('index_exit'),
            'strike': opt.get('strike'), 'option_type': opt.get('type'),
            'entry_premium': _avg(legs, 'entry'), 'exit_premium': _avg(legs, 'exit'),
            'reason': t.get('result') or t.get('error'),
            'signal_bar': _hhmm(t.get('signal_bar')),
            'charges': _chassis_charges(),
        })
    return out


def _chassis_charges() -> Optional[float]:
    """The Simple Trader chassis books a flat `brokerage_for` per bought leg (the backtest's own figure),
    not Zerodha's turnover charges — one lot here, as Compare's ₹ is one lot."""
    try:
        from trading_app.Backtest.st_bb_rsi_engine import brokerage_for
        return round(float(brokerage_for(1)), 2)
    except Exception:
        return None


def live_cpr(state: Dict[str, Any], date_str: str) -> List[Dict[str, Any]]:
    day = (state or {}).get('day') or {}
    if day.get('date') != date_str:
        return []
    out = []
    for t in day.get('trades') or []:
        if t.get('status') not in ('open', 'closed'):
            continue
        legs = list((t.get('legs') or {}).values())
        opt = t.get('option') or {}
        out.append({
            'n': t.get('n'), 'status': t.get('status'), 'mode': t.get('mode'), 'side': _side(t.get('trade')),
            'entry_time': _hhmm(t.get('fill_time')), 'exit_time': _hhmm(t.get('exit_time')),
            'index_entry': t.get('fill'), 'index_exit': t.get('exit'),
            'entry_level': t.get('entry'), 'sl': t.get('sl'), 'target': t.get('target'),
            'strike': opt.get('strike'), 'option_type': opt.get('type'),
            'entry_premium': _avg(legs, 'entry'), 'exit_premium': _avg(legs, 'exit'),
            'reason': t.get('result'), 'pts': t.get('pts'), 'setup_time': t.get('setup_time'),
        })
    return out


# ── backtest side ────────────────────────────────────────────────────────────

def backtest_simple(spec, s: Dict[str, Any], minutes, candles_df, date_str: str,
                    price: bool = True, symbol: Optional[str] = None) -> Dict[str, Any]:
    """Today's trades of Simple Trader spec `spec` with live settings `s` (``settings()`` plus the
    spec's window, as the thread hands them to ``on_bar``), on `candles_df` (closed candles of the
    spec's bar, 09:15-anchored, with run-in) and `minutes` (the 1-minute frame they came from).

    Returns {'trades': [...], 'priced': bool, 'warning': str|None}."""
    import pandas as pd
    from trading_app.service import simple_trader_live_engine as sim
    from trading_app.service import st_touch_break_live_engine as tb

    window = {'entry_start': spec.entry_start, 'entry_end': spec.fixed.get('entry_end', '15:14'),
              'exit_cutoff': spec.fixed.get('exit_cutoff', '15:14')}
    m = {**spec.fixed, **s, **window}
    if spec.kind == 'tb':
        # The live engine's numbers (tb.engine_for), plus the 1-minute frame the backtest walks
        # inside each candle — the /backtest/st-touch-break route's construction.
        from trading_app.Backtest.st_touch_break_engine import StTouchBreakEngine
        live = tb.engine_for(candles_df, m, spec.bar)
        eng = StTouchBreakEngine(
            candles_df, st_period=live.st_period, st_mult=live.st_mult,
            touch_tol_pct=float(m.get('touch_tol_pct', 0)), min_wick_pct=float(m.get('min_wick_pct', 0)),
            min_body_pct=float(m.get('min_body_pct', 0)), outside_bar=live.outside_bar, modes=live.modes,
            direction=live.direction, stop_mode=live.stop_mode,
            entry_start=m['entry_start'], entry_end=m['entry_end'], exit_cutoff=m['exit_cutoff'],
            max_trades_per_day=live.max_trades_per_day, minutes=minutes, bar_minutes=spec.bar,
            vwap_side=live.vwap_side, breakeven_rr=live.breakeven_rr, lock_to_rr=live.lock_to_rr)
    elif spec.kind == 'hs':
        # Hull Suite: the live engine's own construction (hull_suite_live_engine.engine_for) with the 1-minute
        # frame the backtest walks inside each candle — the /backtest/hull-suite run's.
        from trading_app.service import hull_suite_live_engine as hsl
        eng = hsl.engine_for(candles_df, m, spec.bar)
        eng.minutes = eng._frame(minutes)
    elif spec.kind == 'tst':
        eng = None
    else:
        eng = spec.cls(candles_df, **sim.engine_kwargs(spec, m))
    if spec.kind == 'tst':
        # 3 SuperTrend Touch: the /backtest intraday run (triple_supertrend_engine.run_intraday) with the live settings
        from trading_app.Backtest.triple_supertrend_engine import run_intraday
        rr = float(m.get('rr') or 0)
        trades = run_intraday(
            candles_df.set_index('date') if 'date' in candles_df.columns else candles_df, minutes, date_str, date_str,
            spec.bar, direction={'long': 'buy', 'short': 'sell'}.get(str(m.get('direction')), 'both'),
            tol_pct=float(m.get('tol_pct', 0)), min_wick_pct=float(m.get('min_wick_pct', 0)), color=str(m.get('color', 'any')),
            confirm_days=int(m.get('confirm_days', 0)), break_days=int(m.get('break_days', 1)),
            buffer_pct=float(m.get('buffer_pct', 0)), rr=rr if rr > 0 else None, entry_end=m['entry_end'],
            square_off=m['exit_cutoff'], vwap_side=bool(m.get('vwap_side')), min_adx=float(m.get('min_adx') or 0))
    else:
        trades, _ = eng.run()
    trades = [t for t in trades if str(t['entry_time'])[:10] == date_str]
    out = {'trades': trades, 'priced': False, 'warning': None}
    if not (price and trades):
        return out
    from trading_app.Backtest.st_bb_rsi_engine import attach_option_legs
    sessions = sorted(set(minutes.index.date))
    sl, tx, ty = float(s.get('sl_pct') or 0), float(s.get('tsl_x') or 0), float(s.get('tsl_y') or 0)
    premium = float(s.get('premium') or spec.premium)

    def price_fn(batch, prog=None):
        return attach_option_legs(symbol or spec.symbol, batch, premium, spec.bar, prog, calendar=sessions,
                                  sl_pct=sl, tsl_x=tx, tsl_y=ty, index_minutes=minutes)
    try:
        if eng is not None and hasattr(eng, 'trade_after'):
            from trading_app.Backtest.st_ema_rsi_cci_engine import price_with_reentries
            priced, info = price_with_reentries(eng, trades, price_fn)
        else:
            priced, info = price_fn(trades)
        priced = [t for t in priced if str(t['entry_time'])[:10] == date_str]
        out.update(trades=priced, priced=True)
        if info.get('unpriced'):
            out['warning'] = f"{info['unpriced']} backtest trade(s) had no option candles — shown on the index only"
            # keep the unpriced index trades visible rather than dropping them
            got = {t['entry_time'] for t in priced}
            out['trades'] = sorted(priced + [t for t in trades if t['entry_time'] not in got],
                                   key=lambda t: t['entry_time'])
    except Exception as e:      # no ICICI session: the index trade still compares
        logger.warning(f'[compare] option pricing failed for spec {spec.n}: {e}')
        out['warning'] = f'Option premiums unavailable ({e}); index only'
    _ = pd
    return out


def bt_rows_simple(trades: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [{
        'side': _side(t.get('type')),
        'entry_time': _hhmm(t.get('entry_time')), 'exit_time': _hhmm(t.get('exit_time')),
        'index_entry': t.get('entry_price'), 'index_exit': t.get('exit_price'),
        'strike': t.get('strike'), 'option_type': t.get('option_type'),
        'entry_premium': t.get('entry_premium'), 'exit_premium': t.get('exit_premium'),
        'reason': t.get('exit_reason'), 'signal_bar': _hhmm(t.get('signal_time')),
        'setup': t.get('setup'), 'charges': _chassis_charges(),
    } for t in trades]


def backtest_cpr(date_str: str, fetch_bars: Callable, symbol: str = 'NIFTY') -> List[Dict[str, Any]]:
    """The /cpr-logic sheet's replay of one session: what its Update button would write for it."""
    from datetime import date as _date
    from trading_app.service import cpr_backtest_service as svc
    from trading_app.service.cpr_trade_rule import propose_all
    d = _date.fromisoformat(date_str)
    daily, intraday = fetch_bars(symbol, d, d)
    bars = intraday.get(date_str) or []
    if not bars:
        raise LookupError(f'no 5-minute candles for {date_str}')
    res = svc.analyse([{'date': date_str}], daily, intraday)
    r = (res.get('rows') or [{}])[0]
    c = r.get('chart')
    if not c:
        raise LookupError(r.get('error') or 'the chart could not be read for the session')
    rows = []
    for p, why, setup_i, sim in propose_all(c, bars):
        if not p or not sim or sim.get('result') == 'No fill':
            continue
        fill = sim.get('fill', p.get('entry'))
        pnl = sim.get('pnl')
        out_px = None if fill is None or pnl is None else round(fill + pnl if p['trade'] == 'BUY' else fill - pnl, 2)
        rows.append({
            'side': _side(p['trade']), 'entry_time': _hhmm(sim.get('entry_time')),
            'exit_time': _hhmm(sim.get('exit_time')),
            'index_entry': fill, 'index_exit': out_px,
            'entry_level': p.get('entry'), 'sl': p.get('sl'), 'target': p.get('target'),
            'reason': sim.get('result'), 'pts': sim.get('pnl'),
            # The sheet stamps a fill / exit with its 5-minute candle; live with the poll's minute.
            'bar_min': 5,
            'setup_time': bars[setup_i]['time'] if setup_i is not None and setup_i < len(bars) else None,
            'why': why,
        })
    return rows


# ── pairing ──────────────────────────────────────────────────────────────────

_FIELDS = (  # (key, label, kind)
    ('entry_time', 'Entry time', 'time'), ('exit_time', 'Exit time', 'time'),
    ('index_entry', 'Index entry', 'index'), ('index_exit', 'Index exit', 'index'),
    ('strike', 'Strike', 'exact'), ('option_type', 'Option', 'exact'),
    ('entry_premium', 'Option entry', 'premium'), ('exit_premium', 'Option exit', 'premium'),
    ('reason', 'Exit reason', 'reason'),
)


_FILL_FIELDS = {'Option entry', 'Option exit'}


def _norm_reason(r: Any) -> str:
    s = str(r or '').lower()
    if 'target' in s or s.startswith('tg'):      # 2nd Candle's backtest books 'TG Hit', live 'TARGET'
        return 'target'
    if 'time' in s or 'eod' in s or 'square' in s:
        return 'time'
    if 'supertrend' in s or 'st ' in s:
        return 'supertrend'
    if 'sl' in s or 'stop' in s:
        return 'stop'
    return s


def _in_candle(live_t: Any, bt_t: Any, bar_min: Any) -> bool:
    """`live_t` falls inside the `bar_min`-minute candle the backtest stamped `bt_t`."""
    a, b = _mins(live_t), _mins(bt_t)
    return bool(bar_min) and a is not None and b is not None and 0 <= a - b < int(bar_min)


def _diffs(lv: Dict[str, Any], bt: Dict[str, Any]) -> List[Dict[str, Any]]:
    out = []
    # A stock row carries its own tolerance (a share of its price) and reads 'Price', not 'Index'.
    px_tol = lv.get('px_tol') or bt.get('px_tol')
    for key, label, kind in _FIELDS:
        if px_tol and kind == 'index':
            label = label.replace('Index', 'Price')
        a, b = lv.get(key), bt.get(key)
        if a is None or b is None:
            continue
        if kind == 'time':
            gap = abs(_mins(a) - _mins(b))
            if gap > TIME_TOL_MIN:
                d = {'field': label, 'live': a, 'backtest': b, 'gap': f'{gap} min'}
                # A backtest that stamps its fills with the candle (CPR: 5-minute bars) cannot say the
                # minute inside it; a live time inside that candle is the same decision. 9 Dec 2026, CPR
                # Logic: live 09:42 / 10:22, sheet 09:40 / 10:20, index 0.85 / 0.95 apart.
                if _in_candle(a, b, bt.get('bar_min')):
                    d['fill'] = True
                    d['gap'] = f'in the {b} candle'
                out.append(d)
        elif kind in ('index', 'premium'):
            gap = float(a) - float(b)
            if abs(gap) > ((px_tol or INDEX_TOL) if kind == 'index' else PREMIUM_TOL):
                d = {'field': label, 'live': a, 'backtest': b, 'gap': round(gap, 2)}
                if kind == 'index' and not px_tol:
                    t_key = 'entry_time' if key == 'index_entry' else 'exit_time'
                    ta, tb = _mins(_hhmm(lv.get(t_key)) or lv.get(t_key)), _mins(_hhmm(bt.get(t_key)) or bt.get(t_key))
                    same_min = ta is not None and tb is not None and (
                        abs(ta - tb) <= TIME_TOL_MIN
                        or _in_candle(_hhmm(lv.get(t_key)) or lv.get(t_key), _hhmm(bt.get(t_key)) or bt.get(t_key),
                                      bt.get('bar_min')))
                    if same_min and abs(gap) <= abs(float(b)) * INDEX_FILL_PCT / 100:
                        d['fill'] = True
                    # A premium stop ('Stop Loss') is decided on the option, not the index: hit at the same
                    # minute on both sides, where the index stood is incidental — 3 Dec 2026, Simple Trader
                    # 6 (SENSEX) stopped at 09:21 on both with the option 0.8 apart and the index 41 pts
                    # (0.05 %) apart. An index-decided exit (SuperTrend, target) keeps the 0.03 % rule.
                    elif (same_min and key == 'index_exit'
                          and _norm_reason(lv.get('reason')) == _norm_reason(bt.get('reason')) == 'stop'):
                        d['fill'] = True
                out.append(d)
        elif kind == 'reason':
            if _norm_reason(a) != _norm_reason(b):
                out.append({'field': label, 'live': a, 'backtest': b})
        elif str(a) != str(b):
            d = {'field': label, 'live': a, 'backtest': b}
            # The strike nearest the premium is picked off a live quote seconds after the decision; the
            # backtest picks it off a candle. Same option type, another strike is execution — 3 Dec
            # 2026, 3 SuperTrend 1 (SENSEX ≈500): live 83900 PE at 457.6, backtest 84000 PE at 540.8.
            if key == 'strike' and str(lv.get('option_type')) == str(bt.get('option_type')):
                d['fill'] = True
            out.append(d)
    return out


def match(live: List[Dict[str, Any]], bt: List[Dict[str, Any]],
          tol: int = MATCH_TOLERANCE_MIN) -> List[Dict[str, Any]]:
    """Pair each live trade with the backtest trade of the same side nearest its entry (signal
    candle for one that never filled), within `tol` minutes. Rows: {'live', 'backtest', 'status',
    'diffs'}; status is match / fill (same trade, only the option fill apart) / differs /
    live_only / backtest_only."""
    used = set()
    rows = []
    for lv in sorted(live, key=lambda t: t.get('entry_time') or t.get('signal_bar') or ''):
        t0 = _mins(lv.get('entry_time') or lv.get('signal_bar'))
        best, gap = None, None
        for j, b in enumerate(bt):
            if (j in used or b['side'] != lv['side'] or t0 is None or not b.get('entry_time')
                    or b.get('symbol') != lv.get('symbol')):
                continue
            g = abs(_mins(b['entry_time']) - t0)
            if g <= tol and (gap is None or g < gap):
                best, gap = j, g
        if best is None:
            rows.append({'live': lv, 'backtest': None, 'status': 'live_only', 'diffs': []})
            continue
        used.add(best)
        b = bt[best]
        if lv.get('status') in ('missed', 'failed'):
            rows.append({'live': lv, 'backtest': b, 'status': 'differs',
                         'diffs': [{'field': 'Live', 'live': lv['status'], 'backtest': 'traded'}]})
            continue
        d = _diffs(lv, b)
        # Same side, minutes and index levels with only the option's price apart is the same
        # decision filled differently (a market order seconds after the candle the backtest
        # books, in a fast premium) — execution, not logic.
        fill_only = d and all(x['field'] in _FILL_FIELDS or x.get('fill') for x in d)
        rows.append({'live': lv, 'backtest': b, 'diffs': d,
                     'status': 'fill' if fill_only else 'differs' if d else 'match'})
    for j, b in enumerate(bt):
        if j not in used:
            rows.append({'live': None, 'backtest': b, 'status': 'backtest_only', 'diffs': []})
    rows.sort(key=lambda r: ((r['live'] or r['backtest']).get('entry_time') or '',
                             (r['live'] or r['backtest']).get('symbol') or ''))
    return rows


def not_running(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """An algo whose thread never ran today (no state for the day: added after the session, or
    off) could not have taken the backtest's trades — those rows are `not_running`, not a
    mismatch. 2026-12-03: 3 SuperTrend NIFTY (spec 61) went in that evening and read
    'Backtest only' for an 11:07 SELL it never had the chance to take."""
    for r in rows:
        if r['status'] == 'backtest_only':
            r['status'] = 'not_running'
    return rows


def ran_today(state: Dict[str, Any], date_str: str) -> bool:
    """Did the algo's thread run on `date_str`? Its state carries the day it last ran."""
    return str(((state or {}).get('day') or {}).get('date') or '') == date_str


def summary(rows: List[Dict[str, Any]]) -> Dict[str, int]:
    out = {'match': 0, 'fill': 0, 'differs': 0, 'live_only': 0, 'backtest_only': 0, 'not_running': 0}
    for r in rows:
        out[r['status']] += 1
    return out


# ── 2nd 30s Candle ───────────────────────────────────────────────────────────

def live_sc(history: List[Dict[str, Any]], state: Dict[str, Any], date_str: str) -> List[Dict[str, Any]]:
    """Today's 2nd 30s Candle trades off its history (closed) and state (the one still open)."""
    out = []
    for t in history or []:
        if str(t.get('date') or str(t.get('entry_time', ''))[:10]) != date_str:
            continue
        out.append({
            'status': 'closed', 'mode': 'paper' if t.get('paper') else 'live', 'side': _side(t.get('direction')),
            'entry_time': _hhmm(t.get('entry_time')), 'exit_time': _hhmm(t.get('exit_time')),
            'index_entry': t.get('entry_spot'), 'index_exit': t.get('exit_spot'),
            'sl': t.get('sl_level'), 'target': t.get('target_level'),
            'strike': t.get('strike'), 'option_type': t.get('option_type'),
            'entry_premium': t.get('opt_entry_price'), 'exit_premium': t.get('opt_exit_price'),
            'reason': t.get('reason'),
        })
    a = (state or {}).get('active_trade')
    if a and str(a.get('entry_time', ''))[:10] == date_str:
        out.append({
            'status': 'open', 'side': _side(a.get('direction')), 'entry_time': _hhmm(a.get('entry_time')),
            'exit_time': None, 'index_entry': a.get('entry_spot'), 'index_exit': None,
            'strike': a.get('strike'), 'option_type': a.get('option_type'),
            'entry_premium': a.get('opt_entry_price'), 'exit_premium': None, 'reason': None,
        })
    return out


def backtest_sc(candles: List[Dict[str, Any]], params: Dict[str, Any], date_str: str,
                strike_step: float = 50.0, price_fn: Optional[Callable] = None) -> Dict[str, Any]:
    """The Candle Breakout backtest's run of today with the live params. `price_fn(trades)` →
    (priced, notes) is the route's _sc_price_real; without it (or if it fails) index only."""
    import pandas as pd
    from trading_app.Backtest.second_candle_engine import SecondCandleBacktestEngine
    if not candles:
        raise LookupError(f'no 30-second NIFTY bars for {date_str}')
    eng = SecondCandleBacktestEngine(
        df=pd.DataFrame(candles), candle_index=int(params.get('candle_index', 2)),
        rr_ratio=float(params.get('rr_ratio', 3.0)), exit_hour=int(params.get('exit_hour', 15)),
        exit_minute=int(params.get('exit_minute', 25)), enable_long=bool(params.get('enable_long', True)),
        enable_short=bool(params.get('enable_short', True)), option_pnl=False, strike_step=strike_step)
    trades, _ = eng.run()
    trades = [t for t in trades if str(t['entry_time'])[:10] == date_str]
    out = {'trades': trades, 'priced': False, 'warning': None}
    if price_fn is None or not trades:
        return out
    try:
        priced, notes = price_fn(trades)
        if priced:
            out.update(trades=priced, priced=True)
        if notes:
            out['warning'] = ' '.join(notes)
    except Exception as e:      # no ICICI session: the index trade still compares
        logger.warning(f'[compare] SC option pricing failed: {e}')
        out['warning'] = f'Option premiums unavailable ({e}); index only'
    return out


def _bars_by_time(bars: List[Dict[str, Any]]):
    """{naive IST Timestamp: bar} of Kite-shaped candles (date may be tz-aware or a string)."""
    import pandas as pd
    out = {}
    for b in bars or []:
        ts = pd.Timestamp(b.get('date'))
        if ts.tzinfo is not None:
            ts = ts.tz_convert('Asia/Kolkata').tz_localize(None)
        out[ts] = b
    return out


def _at(by_time, ts):
    """The bar stamped `ts`, else the last one before it."""
    if ts in by_time:
        return by_time[ts]
    before = [t for t in by_time if t <= ts]
    return by_time[max(before)] if before else None


def _read(opt_bar, idx_bar, level, option_type=None):
    """The option's price inside its 30-second bar where the index stood at `level`. With the option
    type: walked along the index bar's own path (open → first extreme → second extreme → close) and the
    option's matching one — the backtest's reading (cpr_option_service._path_read), right for a wick
    fill too. Without it: that share of the way from the option bar's open to its close, else the mid."""
    o, c = float(opt_bar['open']), float(opt_bar['close'])
    if option_type and idx_bar is not None and level is not None and opt_bar.get('high') is not None:
        from trading_app.service.cpr_option_service import _path_read
        io, ih, il, ic = (float(idx_bar[k]) for k in ('open', 'high', 'low', 'close'))
        first = 'low' if ic >= io else 'high'
        pts = [io, il, ih, ic] if first == 'low' else [io, ih, il, ic]
        lv = float(level)
        for k in range(3):
            a, b = pts[k], pts[k + 1]
            if min(a, b) - 1e-9 <= lv <= max(a, b) + 1e-9:
                bar = {x: float(opt_bar[x]) for x in ('open', 'high', 'low', 'close')}
                return round(_path_read(bar, {'seg': k, 'frac': 0.0 if a == b else (lv - a) / (b - a),
                                              'first': first}, option_type), 2)
    frac = None
    if idx_bar is not None and level is not None:
        io, ic = float(idx_bar['open']), float(idx_bar['close'])
        if io != ic and min(io, ic) <= float(level) <= max(io, ic):
            frac = (float(level) - io) / (ic - io)
    return round(o + (c - o) * (0.5 if frac is None else frac), 2)


def price_sc_fyers(trades: List[Dict[str, Any]], index_bars: List[Dict[str, Any]],
                   fetch_option: Callable[[float, str], List[Dict[str, Any]]],
                   step: float = 50.0, premium: float = 250.0, max_steps: int = 15) -> Dict[str, Any]:
    """2nd 30s Candle trades priced on the running weekly's own 30-second bars (Fyers), for the
    Compare tab only. The strike is the one nearest `premium` at the entry bar (the backtest's
    ≈₹250 rule), walked out from ATM; `fetch_option(strike, 'CE'|'PE')` → that contract's
    30-second bars today. Returns {'trades', 'unpriced'}."""
    import pandas as pd
    idx = _bars_by_time(index_bars)
    cache: Dict[tuple, Any] = {}

    def bars(k, ot):
        if (k, ot) not in cache:
            cache[(k, ot)] = _bars_by_time(fetch_option(k, ot))
        return cache[(k, ot)]

    out, unpriced = [], 0
    for t in trades:
        ot = 'CE' if str(t.get('type')).lower() in ('long', 'buy') else 'PE'
        t_in, t_out = pd.Timestamp(str(t['entry_time'])), pd.Timestamp(str(t['exit_time']))
        i_in, i_out = _at(idx, t_in), _at(idx, t_out)
        otm = step if ot == 'CE' else -step          # the cheaper direction
        k = round(float(t['entry_price']) / step) * step

        def prem(strike):
            b = _at(bars(strike, ot), t_in)
            return None if b is None else _read(b, i_in, t['entry_price'], ot)
        seen = {}
        p = prem(k)
        for _ in range(max_steps):
            if p is None:
                break
            seen[k] = p
            nxt = k + otm if p > premium else k - otm
            if nxt in seen:
                break
            pn = prem(nxt)
            if pn is None:
                break
            seen[nxt] = pn
            if (p - premium) * (pn - premium) <= 0:      # straddled the target
                break
            k, p = nxt, pn
        if not seen:
            unpriced += 1
            out.append(t)
            continue
        strike = min(seen, key=lambda x: abs(seen[x] - premium))
        ob_out = _at(bars(strike, ot), t_out)
        out.append(dict(t, strike=int(strike), option_type=ot, entry_premium=seen[strike],
                        exit_premium=None if ob_out is None else _read(ob_out, i_out, t['exit_price'], ot)))
    return {'trades': out, 'unpriced': unpriced}


def _cross_minute(by_time, date_str: str, stamp: Optional[str], level: Any, bar_min: int):
    """The first 1-minute bar inside the `bar_min`-minute candle stamped `stamp` whose range holds
    `level` — the minute the index actually traded there. None when no minute does."""
    import pandas as pd
    if not stamp or level is None:
        return None
    t0 = pd.Timestamp(f'{date_str} {stamp}')
    for k in range(int(bar_min or 1)):
        b = by_time.get(t0 + pd.Timedelta(minutes=k))
        if b is not None and float(b['low']) - 1e-9 <= float(level) <= float(b['high']) + 1e-9:
            return t0 + pd.Timedelta(minutes=k)
    return None


def price_cpr_fyers(rows: List[Dict[str, Any]], index_minutes: List[Dict[str, Any]],
                    fetch_option: Callable[[float, str], List[Dict[str, Any]]], date_str: str,
                    step: float = 50.0, premium: float = 200.0) -> Dict[str, Any]:
    """CPR Logic's backtest rows (index trades stamped with their 5-minute candle) priced as the live
    algo books them: the ≈`premium` CE (BUY) / PE (SELL) at the entry, read on the running weekly's own
    1-minute bars (Fyers) at the minute the index crossed the level inside that candle, and the same
    contract at the exit minute. Each priced row's times move to those minutes. Returns {'rows', 'unpriced'}.
    Compare only: the /cpr-logic sheet stays index points."""
    idx = _bars_by_time(index_minutes)
    trades, keep = [], []
    for r in rows:
        bm = r.get('bar_min') or 1
        t_in = _cross_minute(idx, date_str, r.get('entry_time'), r.get('index_entry'), bm)
        t_out = _cross_minute(idx, date_str, r.get('exit_time'), r.get('index_exit'), bm)
        if t_in is None or t_out is None:
            keep.append((r, None))
            continue
        keep.append((r, len(trades)))
        trades.append({'type': 'long' if r['side'] == 'BUY' else 'short', 'entry_time': str(t_in),
                       'exit_time': str(t_out), 'entry_price': r['index_entry'], 'exit_price': r['index_exit']})
    got = price_sc_fyers(trades, index_minutes, fetch_option, step=step, premium=premium) if trades else {
        'trades': [], 'unpriced': 0}
    out, unpriced = [], got['unpriced'] + sum(1 for _, j in keep if j is None)
    for r, j in keep:
        t = got['trades'][j] if j is not None else None
        if not t or t.get('entry_premium') is None:
            out.append(r)
            continue
        out.append(dict(r, entry_time=_hhmm(t['entry_time']), exit_time=_hhmm(t['exit_time']),
                        strike=t['strike'], option_type=t['option_type'],
                        entry_premium=t['entry_premium'], exit_premium=t['exit_premium']))
    return {'rows': out, 'unpriced': unpriced}


def bt_rows_sc(trades: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [{
        'side': _side(t.get('type')),
        'entry_time': _hhmm(t.get('entry_time')), 'exit_time': _hhmm(t.get('exit_time')),
        'index_entry': t.get('entry_price'), 'index_exit': t.get('exit_price'),
        'sl': t.get('sl_price'), 'target': t.get('target_price'),
        'strike': t.get('strike'), 'option_type': t.get('option_type'),
        'entry_premium': t.get('entry_premium'), 'exit_premium': t.get('exit_premium'),
        'reason': t.get('exit_reason'),
    } for t in trades]


# ── 30-Min Fakeout (stocks) ──────────────────────────────────────────────────

TMF_PX_TOL_PCT = 0.1     # a stock price this % apart is the same price read a few seconds apart


def _px_tol(px: Any) -> Optional[float]:
    return round(float(px) * TMF_PX_TOL_PCT / 100, 2) if px else None


def live_tmf(history: List[Dict[str, Any]], date_str: str) -> List[Dict[str, Any]]:
    """Today's 30-Min Fakeout trades (one row per stock leg) off its history file."""
    out = []
    for t in history or []:
        if str(t.get('date') or str(t.get('entry_time', ''))[:10]) != date_str:
            continue
        out.append({
            'symbol': t.get('symbol'), 'status': 'closed', 'mode': t.get('mode'), 'side': _side(t.get('direction')),
            'entry_time': _hhmm(t.get('entry_time')), 'exit_time': _hhmm(t.get('exit_time')),
            'index_entry': t.get('entry_price'), 'index_exit': t.get('exit_price'),
            'sl': t.get('sl_price'), 'target': t.get('target_price'), 'qty': t.get('qty'),
            'reason': t.get('reason'), 'px_tol': _px_tol(t.get('entry_price')),
        })
    return out


def backtest_tmf(symbols: List[str], load_minutes: Callable[[str], Any], date_str: str,
                 exit_hour: int = 15, exit_minute: int = 5, capital: float = 100000.0,
                 workers: int = 8) -> Dict[str, Any]:
    """Every stock live scans, through ThirtyMinFakeoutEngine with that stock's own combo and the
    live cutoff, on today's 1-minute bars (`load_minutes(symbol)` → DataFrame or None)."""
    from concurrent.futures import ThreadPoolExecutor
    from trading_app.Backtest.thirty_min_fakeout_engine import ThirtyMinFakeoutEngine
    from trading_app.Backtest.tmf_symbol_universe import TMF_SYMBOL_DEFAULTS, TMF_EQUITY_LEVERAGE

    def one(sym):
        combo = TMF_SYMBOL_DEFAULTS.get(sym)
        if not combo:
            return [], None
        df = load_minutes(sym)
        if df is None or df.empty:
            return [], sym
        trades, _ = ThirtyMinFakeoutEngine(
            df=df, exit_hour=exit_hour, exit_minute=exit_minute,
            enable_long=combo['direction'] != 'short', enable_short=combo['direction'] != 'long',
            use_entry_buffer=combo['use_entry_buffer'], use_body_filter=combo['use_body_filter'],
            use_c2_close_filter=combo['use_c2_close_filter'], target_rule='to_entry').run()
        for t in trades:
            t['symbol'] = sym
            t['qty'] = max(1, int((capital * TMF_EQUITY_LEVERAGE) // t['entry_price'])) if t['entry_price'] > 0 else 1
        return trades, None

    trades, missing = [], []
    with ThreadPoolExecutor(max_workers=workers) as ex:
        for got, miss in ex.map(one, symbols):
            trades += got
            if miss:
                missing.append(miss)
    trades = [t for t in trades if str(t['entry_time'])[:10] == date_str]
    trades.sort(key=lambda t: (t['entry_time'], t['symbol']))
    warn = (f"{len(missing)} stock(s) had no 1-minute bars today: {', '.join(sorted(missing)[:8])}"
            f"{'…' if len(missing) > 8 else ''}") if missing else None
    return {'trades': trades, 'warning': warn, 'scanned': len(symbols) - len(missing)}


def bt_rows_tmf(trades: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [{
        'symbol': t.get('symbol'), 'side': _side(t.get('type')),
        'entry_time': _hhmm(t.get('entry_time')), 'exit_time': _hhmm(t.get('exit_time')),
        'index_entry': t.get('entry_price'), 'index_exit': t.get('exit_price'),
        'sl': t.get('sl_price'), 'target': t.get('target_price'), 'qty': t.get('qty'),
        'reason': t.get('exit_reason'), 'px_tol': _px_tol(t.get('entry_price')),
    } for t in trades]


__all__ = ['price_cpr_fyers', 'live_simple', 'live_cpr', 'backtest_simple', 'bt_rows_simple', 'backtest_cpr', 'match', 'summary',
           'live_sc', 'backtest_sc', 'bt_rows_sc', 'price_sc_fyers', 'live_tmf', 'backtest_tmf', 'bt_rows_tmf']
