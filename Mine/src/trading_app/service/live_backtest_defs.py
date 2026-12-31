"""The backtest of a live algo, as the request its /backtest route takes (2026-12-10).

Every live strategy's header on /algo has a Backtest button that opens the Combined popup on that strategy
(static/js/algo_backtest_popup.js). The popup runs the ordinary /api/backtest routes; what it sends is built here, from
the spec AND the settings the thread itself reads (``simple_trader_algo.settings``), so a number edited on the tab is in
the backtest too. A setting the route has no box for is named in ``notes`` rather than dropped silently.

Nothing here runs a backtest, reads a broker or touches a thread.
"""
from typing import Any, Dict, List

from trading_app.service import fno_contracts, simple_trader_live_engine as sim

# Breeze serves no SENSEX option candles before this (the /backtest popups' minStart): older signals cannot be priced.
SENSEX_FROM = '2023-10-24'
# Simple Trader 1-7 → its route, by Spec.strategy (a portfolio copy keeps its original's).
SIMPLE_EP = {1: 'st-bb-rsi', 2: 'st-ema-rsi-cci', 3: 'st-rsi-pp-bb', 4: 'st-rsi-pp-bb-fut', 5: 'st-rsi-cci-wr-pp-bb-fut',
             6: 'st-rsi-cpr-bb-sx', 7: 'st-rsi-cpr-bb-wr-sx'}
KEYS = tuple(sim.SETS) + ('straddle', 'ovn', 'scp')

_LABEL = {'premium': 'premium', 'max_trades': 'trades a day', 'sl_pct': 'premium SL %', 'tsl_x': 'TSL X %', 'tsl_y': 'TSL Y %',
          'direction': 'direction', 'outside_bar': 'outside bar', 'vwap_side': 'VWAP side', 'min_adx': 'min ADX', 'color': 'candle colour'}


def _fmt(v: Any) -> str:
    if isinstance(v, bool):
        return 'on' if v else 'off'
    return f'{v:g}' if isinstance(v, (int, float)) else str(v)


def _edited(sp, s: Dict[str, Any]) -> List[str]:
    """The settings whose live value is not the strategy's own ("RSI level 72 (its own 70)")."""
    own = {'premium': sp.premium, 'max_trades': sp.max_trades, 'sl_pct': sp.sl_pct, 'tsl_x': sp.tsl_x, 'tsl_y': sp.tsl_y, **sp.params}
    if sp.kind in ('tb', 'hs', 'tst'):
        own['direction'] = sp.fixed.get('direction', sp.side)
    if sp.kind == 'tb':
        own.update(outside_bar=sp.fixed.get('outside_bar', 'first'), vwap_side=bool(sp.fixed.get('vwap_side', False)))
    if sp.kind == 'tst':
        own.update(color=sp.fixed.get('color', 'any'), vwap_side=bool(sp.fixed.get('vwap_side', False)),
                   min_adx=sp.fixed.get('min_adx', 0))
    return [f"{_LABEL.get(k, k.replace('_', ' '))} {_fmt(s[k])} (its own {_fmt(v)})" for k, v in own.items() if k in s and s[k] != v]


def _triple_st(sp, s: Dict[str, Any], window: Dict[str, str], notes: List[str]) -> Dict[str, Any]:
    from trading_app.Backtest.triple_supertrend_engine import BREAK_DAYS, CONFIRM_DAYS, RR_CHOICES, SQUARE_OFF_CHOICES
    from trading_app.filters.triple_supertrend_scanner import MAX_TOL
    rr = float(s.get('rr') or 0)
    book = 250 if sp.symbol == 'NIFTY' else 500          # api._tst_premium: the route has no premium / stop boxes
    if s['premium'] != book:
        notes.append(f"the backtest buys the ≈{book} option, live the ≈{_fmt(s['premium'])} one")
    if s['sl_pct'] or s['tsl_x']:
        notes.append('the backtest has no premium stop; live uses one')
    for label, v, ok in (('target in R', rr, rr <= 0 or rr in RR_CHOICES), ('break candles', s['break_days'], s['break_days'] in BREAK_DAYS),
                         ('confirm candles', s['confirm_days'], s['confirm_days'] in CONFIRM_DAYS),
                         ('touch tolerance', s['tol_pct'], s['tol_pct'] <= MAX_TOL),
                         ('square-off', window['exit_cutoff'], window['exit_cutoff'] in SQUARE_OFF_CHOICES)):
        if not ok:
            notes.append(f'the backtest does not take {label} {_fmt(v)}; it ran on its nearest or default value')
    return {'timeframe': f'{sp.bar}minute', 'direction': {'long': 'buy', 'short': 'sell'}.get(s['direction'], 'both'),
            'tol_pct': s['tol_pct'], 'min_wick_pct': s['min_wick_pct'], 'entry': 'break', 'gap': 'skip', 'buffer_pct': s['buffer_pct'],
            'break_days': s['break_days'], 'color': s['color'], 'confirm_days': s['confirm_days'], 'rr': rr if rr > 0 else None,
            'vwap_side': bool(s['vwap_side']), 'min_adx': s['min_adx'], 'square_off': window['exit_cutoff'],
            'capital': 10000, 'max_open': 0, 'compound': False, 'lots': 1}


def spec_def(sp, s: Dict[str, Any]) -> Dict[str, Any]:
    """Live spec `sp` on settings `s` → one row of the popup: {id, n, name, group, ep, status_ep, symbol, interval, lot,
    side, min_start, body, about, notes}. `body` + symbol, interval, start_date and end_date is the route's request."""
    fam = sim.family(sp)
    window = {'entry_start': sp.entry_start, 'entry_end': sp.fixed.get('entry_end', '15:14'), 'exit_cutoff': sp.fixed.get('exit_cutoff', '15:14')}
    notes: List[str] = []
    lot = fno_contracts.index_lots()[sp.symbol]
    params = {k: s.get(k, v) for k, v in sp.params.items()}
    body: Dict[str, Any] = {
        'premium': s['premium'], 'price_options': True, 'direction': s['direction'], 'max_trades_per_day': s['max_trades'],
        'sl_pct': s['sl_pct'], 'tsl_x': s['tsl_x'], 'tsl_y': s['tsl_y'], **window,
        'lots': 1, 'lot_value': lot, 'compounding': False, 'start_capital': 25000, 'per_lot': 0}
    status_ep = 'st-bb-rsi/status'
    if sp.kind == 'tb':
        ep = 'st-touch-break'
        params['stop_mode'] = 'touch' if params.pop('stop_touch', 0) else 'close'
        body.update(params, modes=s['modes'], outside_bar=s['outside_bar'], vwap_side=bool(s['vwap_side']), min_adx=0, target_rr=0, trail_atr=0)
    elif sp.kind == 'hs':
        ep = 'hull-suite'
        body.update(params, slow_slope=bool(s['slow_slope']), stop_mode=s['stop_mode'])
        if s['tsl_x'] and s['tsl_y']:
            notes.append('the backtest has no trailing premium stop; live uses one')
    elif sp.kind == 'tst':
        ep, status_ep = 'triple-supertrend', 'triple-supertrend/status'
        body = _triple_st(sp, s, window, notes)
    else:
        ep = 'st-all-indicators' if sp.group in ('sai', 'stf') else SIMPLE_EP[sp.strategy]
        body.update(params, **{k: v for k, v in sp.fixed.items() if k not in window})
        if sp.group == 'stf':           # the Backtest page's 🎓 Simple Trader run (Backtest/simple_trader_full_engine.py)
            body.update(full=True, exit_on='st', prem_be_pct=0, prem_lock_pct=0)
        # these routes read "CPR off" as a threshold of 0
        for gate, num in (('use_cpr_narrow', 'cpr_narrow'), ('use_cpr_wide', 'cpr_wide')):
            if gate in sp.fixed and not sp.fixed[gate]:
                body[num] = 0
    direction = s['direction']
    own = 'minute' if sp.bar == 1 else f'{sp.bar}minute'
    serial = sim.pf_serial(sp.n) if sp.portfolio else sp.n
    edited = _edited(sp, s)
    if edited:
        notes.insert(0, 'your edited live settings are used: ' + ', '.join(edited))
    return {'id': f'st{sp.n}', 'n': sp.n, 'name': f'{serial}. {sp.tab or sp.name}', 'group': fam, 'ep': ep, 'status_ep': status_ep,
            'symbol': sp.symbol, 'interval': own, 'lot': lot, 'side': {'long': 'CE', 'short': 'PE'}.get(direction),
            'min_start': SENSEX_FROM if sp.symbol == 'SENSEX' else None, 'body': body, 'about': sp.rule, 'notes': notes}


def straddle_def(s: Dict[str, Any]) -> Dict[str, Any]:
    """The live ATM Straddle's boxes → the /backtest/option-selling request."""
    keys = ('cadence', 'entry_day', 'skip_one_night', 'entry_time', 'target_pct', 'stop_pct', 'adjust', 'adjust_pts', 'max_adjust',
            'wings', 'lock_at', 'lock_to', 'lots', 'compounding', 'start_capital')
    lock = f", lock {_fmt(s['lock_at'])} → {_fmt(s['lock_to'])}" if s['lock_at'] else ''
    adjust = '' if s['adjust'] == 'none' else f", {str(s['adjust']).replace('_', ' ')} at {_fmt(s['adjust_pts'])} points (up to {s['max_adjust']})"
    wings = f", wings {_fmt(s['wings'])}" if s['wings'] else ''
    size = f"1 lot per ₹{s['per_lot']:,.0f} of the balance" if s['compounding'] else f"{s['lots']} lot{'s' if s['lots'] > 1 else ''}"
    return {'id': 'straddle', 'n': 0, 'name': 'NIFTY ATM Straddle', 'group': 'ATM Straddle', 'ep': 'option-selling',
            'status_ep': 'option-selling/status', 'symbol': 'NIFTY', 'interval': '5minute', 'lot': fno_contracts.index_lots()['NIFTY'], 'side': 'CE+PE',
            'min_start': None,
            'body': {**{k: s[k] for k in keys}, 'capital_per_lot': s['per_lot'], 'exit_check': '1m', 'open_settle_secs': 60},
            'about': f"Sells the ATM CE + PE, {s['cadence']}, {str(s['entry_day']).replace('_', ' ')} {s['entry_time']}: target "
                     f"{_fmt(s['target_pct'])} % / stop {_fmt(s['stop_pct'])} % of the premium{lock}{adjust}{wings}; {size}",
            'notes': ['the backtest reads target, stop and lock on 1-minute closes; live reads them every few seconds']}


def overnight_def(r: Dict[str, Any]) -> Dict[str, Any]:
    """One 🌙 Overnight Momentum row → the /backtest/btst-momentum request."""
    p = r['params']
    return {'id': f"ovn-{r['id'].lower()}", 'n': r['n'], 'name': f"{r['symbol']} overnight", 'group': 'Overnight', 'ep': 'btst-momentum',
            'status_ep': 'triple-supertrend/status', 'symbol': r['symbol'], 'interval': '5minute', 'lot': fno_contracts.index_lots()[r['symbol']], 'side': 'CE+PE',
            'min_start': '2024-05-27' if r['symbol'] == 'SENSEX' else None, 'body': {**p, 'slippage_pct': 0.5, 'lots': 1},
            'about': f"Weekly CE and PE near ₹{p['premium_min']:g}-{p['premium_max']:g} at {p['mark_at']}, bought when up {p['rise_pct']:g} % before {p['buy_until']}, "
                     f"stop {p['sl_pct']:g} %, sold {p['sell_at']} next session or 15:25 the same day if up {p['book_pct']:g} %", 'notes': []}


def scalp_def(r: Dict[str, Any]) -> Dict[str, Any]:
    """One ⚡ 1-Min Scalping row → the /backtest/one-min-scalp request."""
    from trading_app.service.one_min_scalp_set import SINCE
    p = r['params']
    return {'id': f"scp-{r['id'].lower()}", 'n': r['n'], 'name': f"{r['symbol']} 1-min scalping", 'group': '1-Min Scalping', 'ep': 'one-min-scalp',
            'status_ep': 'triple-supertrend/status', 'symbol': r['symbol'], 'interval': 'minute', 'lot': fno_contracts.index_lots()[r['symbol']], 'side': 'CE+PE',
            'min_start': SINCE if r['symbol'] == 'SENSEX' else None, 'body': {**p, 'lots': 1, 'capital_per_lot': 200000},
            'about': f"Sells the weekly option in the money when RSI crosses {p['rsi_lo']:g} / {p['rsi_hi']:g} against the SMA 200 side: stop {p['sl_pct']:g} %, "
                     f"to cost at {p['lock_pct']:g} % then {p['trail_pct']:g} % trail, {'target ' + _fmt(p['target_pct']) + ' %' if p['target_pct'] else 'no target'}, out {p['square_off']}",
            'notes': ['no slippage is counted; live pays the bid–offer gap and sells a few seconds after the candle closes']}


def _book(username: str, algo) -> Dict[str, Any]:
    """Where an algo outside the Simple Trader broker sets trades, for 💰 Capital: `algo` has settings / mode / accounts."""
    return {'live': algo.mode(username) == 'live', 'enabled': bool(algo.settings(username)['enabled']),
            'accounts': [{'i': a['instance'], 'name': a['name'], 'lots': a['lots']} for a in algo.accounts(username) if a['tradable']]}


def defs(username: str, key: str) -> Dict[str, Any]:
    """{title, rows} of one /algo tab: simple | ar1 | bs1 | hr1 | straddle | ovn | scp. KeyError for anything else.

    💰 Capital counts every tab of the Option group. A new one there needs its key here (its tab's data-tb), rows of 1 lot and,
    when it is not a Simple Trader set, `book`; tests/test_algo_capital.py fails until it has them."""
    if key == 'ovn':
        from trading_app.service import overnight_momentum_set as oms
        from trading_app.algo.overnight_momentum import overnight_momentum_algo as ov
        return {'title': oms.NAME, 'rows': [overnight_def(r) for r in oms.ROWS], 'book': _book(username, ov)}
    if key == 'scp':
        from trading_app.service import one_min_scalp_set as oss
        from trading_app.algo.one_min_scalp import one_min_scalp_algo as sc
        return {'title': oss.NAME, 'from': oss.SINCE, 'rows': [scalp_def(r) for r in oss.ROWS], 'book': _book(username, sc)}
    if key == 'straddle':
        from trading_app.algo.straddle import straddle_algo as sa
        return {'title': 'ATM Straddle', 'rows': [straddle_def(sa.settings(username))]}
    from trading_app.algo.simple_trader import simple_trader_algo as sb
    title = sim.SETS[key]
    specs = [sp for sp in sim.SPECS.values() if sim.set_of(sp) == key]
    return {'title': title, 'rows': [spec_def(sp, sb.settings(username, sb.PROFILES[sp.n])) for sp in specs],
            'max_open': sb.max_open(username, specs[0])}
