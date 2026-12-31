"""Today's live algo trades beside what the Backtest page's own logic makes of today.

The Active Trade tab's ⚖ Compare button asks, per live algo, "on today's candles, with this
algo's settings as they are now, which trades would the backtest have taken, and where did
live differ?". Nothing here re-states a rule: each algo is replayed through the engine its
Backtest-page run uses, built the way the live thread builds it —

* **Simple Trader / ALL Indicators / ST Touch Break**: ``spec.cls`` with the live
  ``engine_kwargs`` (ST Touch Break: ``st_touch_break_live_engine.engine_for``'s numbers, plus
  the 1-minute frame the backtest walks), ``engine.run()``, then the option leg priced by
  ``attach_option_legs`` (through ``price_with_reentries`` where the engine re-enters after a
  premium stop) — the /backtest run routes' own steps.
* **30-Min Fakeout**: ``ThirtyMinFakeoutEngine`` per stock with that stock's
  ``TMF_SYMBOL_DEFAULTS`` combo and the live cutoff, on its 1-minute bars — with
  ``target_rule='to_entry'``, the live target (the session extreme up to the entry), since the
  Backtest page's full-session target is hindsight and would differ on every trade by design.
* **Stock Option sets**: ``service/stock_option_compare.py``, which pairs through ``match`` here.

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
# What a live algo writes on a setup it only found while catching up after a (re)start.
NOT_WATCHING = 'while the algo was not watching'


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
            'window': _break_window(t),
            'entry_lag': _entry_lag(t, legs),
            'charges': _chassis_charges(),
            **({'skipped': True} if t.get('skipped') else {}),
        })
    return out


def _entry_lag(t: Dict[str, Any], legs: List[Dict[str, Any]]) -> Optional[int]:
    """Seconds from the candle's close to live's order, for a trade decided on a close (the backtest books that
    close, so this is where a 'Fill differs' comes from). None for an intrabar entry: its level can be crossed at
    any second of the minute. A candle closes on the minute, so the order's own seconds are the delay."""
    intrabar = t.get('break_start') is not None and not t.get('confirm')
    at = next((str(l['entry_time']) for l in legs if len(str(l.get('entry_time') or '')) == 8), None)
    return int(at[6:]) if at and not intrabar and not t.get('late') else None


def _break_window(t: Dict[str, Any]) -> Optional[List[int]]:
    """The minutes an armed setup could have been entered in, [from, to]: its break window (Hull Suite, 3
    SuperTrend), else the break candle up to its close (ST Touch Break). None for a candle-signal algo."""
    start, sig = t.get('break_start'), _mins(_hhmm(t.get('signal_bar')))
    if start is None:
        return None
    end = t.get('break_end')
    if end is None:
        end = start + (start - sig if sig is not None else 0)       # the signal candle's length again
    return [int(start), int(end)]


def attach_minute_ranges(live: List[Dict[str, Any]], minutes, date_str: str) -> List[Dict[str, Any]]:
    """Put on each live trade the index's own low / high in the minute it was entered and left
    (``entry_range`` / ``exit_range``), off the 1-minute frame the backtest is run on. A live price inside
    its minute's range is that minute's market, read seconds into it — see ``_diffs``."""
    import pandas as pd
    for t in live:
        for key in ('entry', 'exit'):
            hm = t.get(f'{key}_time')
            if not hm:
                continue
            ts = pd.Timestamp(f'{date_str} {hm}')
            if ts in minutes.index:
                bar = minutes.loc[ts]
                t[f'{key}_range'] = [round(float(bar['low']), 2), round(float(bar['high']), 2)]
    return live


def _chassis_charges() -> Optional[float]:
    """The Simple Trader chassis books a flat `brokerage_for` per bought leg (the backtest's own figure),
    not Zerodha's turnover charges — one lot here, as Compare's ₹ is one lot."""
    try:
        from trading_app.Backtest.st_bb_rsi_engine import brokerage_for
        return round(float(brokerage_for(1)), 2)
    except Exception:
        return None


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
    if 'target' in s or s.startswith('tg'):      # a backtest may book 'TG Hit'
        return 'target'
    if 'time' in s or 'eod' in s or 'square' in s:
        return 'time'
    if 'supertrend' in s or 'st ' in s:
        return 'supertrend'
    if 'sl' in s or 'stop' in s:
        return 'stop'
    return s


def _in_range(px: Any, rng: Optional[List[float]], tol: float = INDEX_TOL) -> bool:
    return bool(rng) and rng[0] - tol <= float(px) <= rng[1] + tol


def _unwatched(lv: Dict[str, Any]) -> bool:
    """A setup live only found while catching up after a start: it could not have been traded. (Until
    2026-12-10 a move already over by then was recorded as missed with no reason at all.)"""
    return lv.get('status') == 'missed' and (not lv.get('reason') or NOT_WATCHING in str(lv['reason']))


def _diffs(lv: Dict[str, Any], bt: Dict[str, Any]) -> List[Dict[str, Any]]:
    out = []
    # A stock row carries its own tolerance (a share of its price) and reads 'Price', not 'Index'.
    px_tol = lv.get('px_tol') or bt.get('px_tol')
    # ... and a stock option's premium its own (Stock Option: ₹1 to ₹640 a share), else the index options' 2 points.
    prem_tol = lv.get('prem_tol') or bt.get('prem_tol') or PREMIUM_TOL
    for key, label, kind in _FIELDS:
        if px_tol and kind == 'index':
            label = label.replace('Index', 'Price')
        a, b = lv.get(key), bt.get(key)
        if a is None or b is None:
            continue
        if kind == 'time':
            gap = abs(_mins(a) - _mins(b))
            if gap > TIME_TOL_MIN:
                out.append({'field': label, 'live': a, 'backtest': b, 'gap': f'{gap} min'})
        elif kind in ('index', 'premium'):
            gap = float(a) - float(b)
            if abs(gap) > ((px_tol or INDEX_TOL) if kind == 'index' else prem_tol):
                d = {'field': label, 'live': a, 'backtest': b, 'gap': round(gap, 2)}
                # A stock row only when its minutes were read (Stock Option; 30-Min Fakeout's carry none).
                if kind == 'index' and (not px_tol or lv.get('entry_range' if key == 'index_entry' else 'exit_range')):
                    t_key = 'entry_time' if key == 'index_entry' else 'exit_time'
                    ta, tb = _mins(_hhmm(lv.get(t_key)) or lv.get(t_key)), _mins(_hhmm(bt.get(t_key)) or bt.get(t_key))
                    same_min = ta is not None and tb is not None and abs(ta - tb) <= TIME_TOL_MIN
                    if same_min and abs(gap) <= abs(float(b)) * INDEX_FILL_PCT / 100:
                        d['fill'] = True
                    # Further apart than that, but live's price is inside what the index traded in that very
                    # minute: the same decision, seconds into a fast minute. 10 Dec 2026, Simple Trader 6
                    # (SENSEX): the backtest buys the 09:29 close, 84,732; the 09:30 minute ran 84,732 ->
                    # 84,805 and live's order went out 6 s into it at 84,774 (the CE 523.75 -> 564.6).
                    elif same_min and _in_range(a, lv.get('entry_range' if key == 'index_entry' else 'exit_range'), px_tol or INDEX_TOL):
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
    """Pair each live trade with the backtest trade of the same side nearest its entry, within `tol`
    minutes; one that never filled pairs on its signal candle, or anywhere in the window it waited in.
    Rows: {'live', 'backtest', 'status', 'diffs'}; status is match / fill (same trade, executed seconds
    apart) / differs / live_only / backtest_only / not_running (live had not started yet)."""
    used = set()
    rows = []
    for lv in sorted(live, key=lambda t: t.get('entry_time') or t.get('signal_bar') or ''):
        t0 = _mins(lv.get('entry_time') or lv.get('signal_bar'))
        best, gap = None, None
        for j, b in enumerate(bt):
            if (j in used or b['side'] != lv['side'] or t0 is None or not b.get('entry_time')
                    or b.get('symbol') != lv.get('symbol')):
                continue
            bt0 = _mins(b['entry_time'])
            g = abs(bt0 - t0)
            win = lv.get('window') if not lv.get('entry_time') else None
            near = g <= tol or (win is not None and win[0] <= bt0 <= win[1])
            if near and (gap is None or g < gap):
                best, gap = j, g
        if best is None:
            rows.append({'live': lv, 'backtest': None, 'diffs': [],
                         'status': 'not_running' if _unwatched(lv) else 'live_only'})
            continue
        used.add(best)
        b = bt[best]
        if lv.get('status') in ('missed', 'failed'):
            rows.append({'live': lv, 'backtest': b, 'status': 'not_running' if _unwatched(lv) else 'differs',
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


def before_start(rows: List[Dict[str, Any]], state: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Backtest trades from before the algo began watching today (the day state's ``watch_from``) are
    `not_running`: an algo added at 15:23 did not disagree about a 12:30 entry, it was not there."""
    since = _mins(_hhmm(((state or {}).get('day') or {}).get('watch_from')))
    for r in rows:
        if since is not None and r['status'] == 'backtest_only' and (_mins(r['backtest'].get('entry_time')) or 0) < since:
            r['status'] = 'not_running'
    return rows


def over_limit(rows: List[Dict[str, Any]]) -> tuple:
    """(rows, note): the trades live left out because its tab already held as many as it may (Simple Trader: 3) are no
    difference in the rule, and the replay of one strategy knows no such limit. They leave the list and are counted."""
    kept = [r for r in rows if not (r['live'] or {}).get('skipped')]
    n = len(rows) - len(kept)
    return kept, (f"{n} trade{'s' * (n != 1)} not taken: the tab already held its limit of open trades" if n else None)


def ran_today(state: Dict[str, Any], date_str: str) -> bool:
    """Did the algo's thread run on `date_str`? Its state carries the day it last ran."""
    return str(((state or {}).get('day') or {}).get('date') or '') == date_str


def summary(rows: List[Dict[str, Any]]) -> Dict[str, int]:
    out = {'match': 0, 'fill': 0, 'differs': 0, 'live_only': 0, 'backtest_only': 0, 'not_running': 0}
    for r in rows:
        out[r['status']] += 1
    return out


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


__all__ = ['live_simple', 'attach_minute_ranges', 'before_start', 'backtest_simple', 'bt_rows_simple', 'match', 'summary',
           'live_tmf', 'backtest_tmf', 'bt_rows_tmf']
