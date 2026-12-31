"""⚖ Compare for the Stock Option sub-tabs: one CPR Stack set's live trades today beside what the backtest makes of today.

The replay is ``cpr_stack_engine.run`` itself with each strategy's own settings, on the candles live reads (the settled
minutes before today from the store, today off the algo's own feed), through the live engine's ``View`` so a half-finished
day reads as live read it: only closed candles, and a trade still held is open, not squared off at the last candle seen.

A strategy that carried a position in is replayed from that entry's day, so the backtest is holding it too.
Pure: every reader is the caller's (routes/api.py hands them in), so it is tested without a broker.
"""
from __future__ import annotations

import logging
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from typing import Any, Callable, Dict, List, Optional, Tuple

import pandas as pd

from trading_app.service import cpr_stack_live_engine as eng
from trading_app.service import live_vs_backtest as lvb

logger = logging.getLogger(__name__)
cse = eng.cse
PREM_TOL_PCT = 1.0      # an option premium this % apart is the same price: 2 points is nothing on 640 and a third of 6
_NOT_TAKEN = re.compile(r'^(\d\d:\d\d) (BUY|SELL) not taken: (.*)$', re.S)


def _tf(timeframe: str) -> str:
    return '5m' if timeframe == '5minute' else '1H'


def _name(r: Dict[str, Any]) -> str:
    return f"{r['symbol']} {_tf(r['timeframe'])}"


def _strike(v: Any) -> Any:
    """1640.0 off the broker's list and 1640 off the backtest are one strike."""
    return int(v) if v is not None and float(v).is_integer() else v


def _charges(contracts: int = 1) -> Optional[float]:
    one = lvb._chassis_charges()
    return round(one * contracts, 2) if one is not None else None


def _tols(px: Any, premium: Any) -> Dict[str, Any]:
    return {'px_tol': lvb._px_tol(px), 'prem_tol': round(max(0.05, float(premium) * PREM_TOL_PCT / 100), 2) if premium else None}


def live_rows(positions: List[Dict[str, Any]], history: List[Dict[str, Any]], day: Dict[str, Any], rows: List[Dict[str, Any]],
              set_id: str, today: str) -> List[Dict[str, Any]]:
    """The set's trades that were open at some time today, and the signals it turned down."""
    out = []

    def add(t, legs, status, spot_out, exit_time, reason, contracts):
        bought = [f for a in legs for f in a['fills'] if f['action'] == 'BUY' and f['tsym'] == t['contracts'][0]]
        qty = sum(f['qty'] for f in bought)
        sold = [f for a in legs for f in a['fills'] if f['action'] == 'SELL']
        prem = t.get('entry_premium')
        close = eng.candle_after(t['candle'], t['timeframe'])
        lag = (datetime.strptime(t['entry_time'][:19], '%Y-%m-%d %H:%M:%S') - datetime.strptime(close, '%Y-%m-%d %H:%M')).total_seconds()
        last = [f for f in sold if f['tsym'] == sold[-1]['tsym']] if sold else []
        done = status == 'closed'
        out.append({
            'sid': t['sid'], 'day': t['entry_time'][:10], 'symbol': _name(t), 'status': status, 'mode': t['mode'], 'side': t['side'],
            'entry_time': t['entry_time'][11:16], 'exit_time': exit_time[11:16] if done else None, 'exit_day': exit_time[:10] if done else None,
            'index_entry': t['px'], 'index_exit': spot_out if done else None, 'strike': _strike(t['strike']), 'option_type': t['right'],
            'entry_premium': prem,
            'exit_premium': round(sum(f['qty'] * f['price'] for f in last) / sum(f['qty'] for f in last), 2) if done and last else None,
            'points': round(sum(f['qty'] * f['price'] * (1 if f['action'] == 'SELL' else -1) for a in legs for f in a['fills']) / qty, 2) if done and qty else None,
            'reason': reason, 'lot': t['lot_size'], 'charges': _charges(contracts), 'entry_lag': int(lag) if 0 <= lag < 300 else None,
            **_tols(t['px'], prem)})

    for p in positions:
        if p['set'] == set_id:
            add({**p, 'candle': p['entry_candle']}, list(p['accounts'].values()), 'open', None, '', None, len(p['contracts']))
    for h in history:
        if h.get('set') == set_id and str(h['exit_time'])[:10] == today:
            add({**h, 'candle': h['signal_candle'], 'px': h['index_entry'], 'right': h['option_type']}, list(h['legs'].values()), 'closed',
                h.get('index_exit'), h['exit_time'], h['result'], len(h['contracts']))
    by = {r['id']: r for r in rows}
    for sid, note in ((day.get('notes') or {}) if day.get('date') == today else {}).items():
        m = _NOT_TAKEN.match(str(note))
        if m and sid in by:
            r = by[sid]
            close = lvb._mins(eng.candle_after(f'{today} {m[1]}', r['timeframe'])[11:])
            out.append({'sid': sid, 'day': today, 'symbol': _name(r), 'status': 'missed', 'side': m[2], 'entry_time': None, 'exit_time': None,
                        'signal_bar': m[1], 'window': [close, close], 'reason': m[3]})
    return out


def replay(r: Dict[str, Any], view: 'eng.View', since: str, today: str, now: datetime, event_for=None) -> List[Dict[str, Any]]:
    """The strategy's backtest trades from `since` to today, `open` True for one still held."""
    p = eng.params_of(r)
    out = cse.run(None, None, since, today, view.bar, event_for=event_for, prep=view.pr, **p)
    hm = now.strftime('%H:%M')
    for t in out:
        t['open'] = t['exit_reason'] == 'Still Open' or (not p['positional'] and t['entry_time'][:10] == today and hm < p['square_off']
                                                       and t['exit_reason'].startswith('Square-off'))
    return out


def _bt_row(r: Dict[str, Any], t: Dict[str, Any], lot: Optional[int]) -> Dict[str, Any]:
    done, priced = not t['open'], t.get('entry_premium') is not None
    return {'sid': r['id'], 'day': t['entry_time'][:10], 'symbol': _name(r), 'side': t['direction'],
            'entry_time': t['entry_time'][11:16], 'exit_time': t['exit_time'][11:16] if done else None, 'exit_day': t['exit_time'][:10] if done else None,
            'index_entry': t['entry_price'], 'index_exit': t['exit_price'] if done else None,
            'strike': _strike(t.get('strike')), 'option_type': t.get('option_type') or ('CE' if t['direction'] == 'BUY' else 'PE'),
            'entry_premium': t.get('entry_premium'), 'exit_premium': t.get('exit_premium') if done else None,
            'points': t['pnl'] if done and priced else None, 'reason': t['exit_reason'] if done else None, 'status': 'closed' if done else 'open',
            'lot': lot, 'charges': _charges(1 + int(t.get('rolls') or 0)), **_tols(t['entry_price'], t.get('entry_premium'))}


def _ranges(live: List[Dict[str, Any]], minutes: pd.DataFrame, today: str) -> None:
    """The price's low / high around each of today's live exits: the price live wrote down is the last one it had seen,
    so the minute before counts too."""
    for t in live:
        if t.get('exit_time') and t.get('exit_day') == today:
            at = pd.Timestamp(f"{today} {t['exit_time']}")
            m = minutes[(minutes.index >= at - pd.Timedelta(minutes=1)) & (minutes.index <= at)]
            if len(m):
                t['exit_range'] = [float(m['low'].min()), float(m['high'].max())]


def pair(live: List[Dict[str, Any]], bt: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """``live_vs_backtest.match`` per strategy and entry day, then what it cannot see: one side out, the other still in."""
    out = []
    for key in sorted({(t['sid'], t['day']) for t in live + bt}):
        mine = lambda ts: [t for t in ts if (t['sid'], t['day']) == key]
        for x in lvb.match(mine(live), mine(bt)):
            a, b = x['live'], x['backtest']
            if a and b and a['status'] != 'missed' and a.get('exit_day') != b.get('exit_day'):
                say = lambda t: f"{t['exit_day'][5:]} {t['exit_time']} {t['reason']}" if t.get('exit_day') else 'still open'
                x['diffs'] = [d for d in x['diffs'] if d['field'] != 'Exit time'] + [{'field': 'Exit', 'live': say(a), 'backtest': say(b)}]
                x['status'] = 'differs'
            out.append(x)
    out.sort(key=lambda x: ((x['live'] or x['backtest'])['day'], (x['live'] or x['backtest']).get('entry_time')
                            or (x['live'] or x['backtest']).get('signal_bar') or '', (x['live'] or x['backtest'])['symbol']))
    return out


def compare(rows: List[Dict[str, Any]], live: List[Dict[str, Any]], now: datetime, load_base: Callable[[str, str], pd.DataFrame],
            load_today: Callable[[str], Optional[pd.DataFrame]], price: Optional[Callable] = None, event_for=None,
            sent_at: Optional[str] = None, enabled: bool = True, live_why: Optional[Dict[str, Any]] = None,
            stacked: Optional[Dict[str, Optional[str]]] = None, workers: int = 4) -> Dict[str, Any]:
    """{'rows', 'warning', 'scanned', 'stacked'}. ``load_base(symbol, since)`` = the minutes before today with their run-in;
    ``load_today(symbol)`` = today's minutes; ``price(symbol, timeframe, trades, minutes)`` -> (priced trades, lot).
    `stacked` (kept by the caller for the day) remembers which strategies' CPRs hold, so a second click reads only those."""
    now = now.replace(tzinfo=None)
    today = now.strftime('%Y-%m-%d')
    stacked = {} if stacked is None else stacked
    since: Dict[str, str] = {}
    for t in live:
        since[t['sid']] = min(since.get(t['sid'], today), t['day'])
    by: Dict[str, List[Dict[str, Any]]] = {}
    for r in rows:
        if r['id'] in since or stacked.get(r['id'], None) is None:      # not looked at yet, or stacked
            by.setdefault(r['symbol'], []).append(r)
    failed: Dict[str, str] = {}

    def base_of(symbol) -> Tuple[str, Optional[pd.DataFrame]]:
        try:
            base = load_base(symbol, min([since.get(r['id'], today) for r in by[symbol]]))
            for r in by[symbol]:
                stacked[r['id']] = eng.qualifies(base, now.date(), r)
            keep = any(stacked[r['id']] is None or r['id'] in since for r in by[symbol])
            return symbol, base if keep else None
        except Exception as e:      # noqa: BLE001 — that stock is named in the warning
            failed[symbol] = str(e)
            return symbol, None

    with ThreadPoolExecutor(max_workers=workers) as ex:
        bases = {s: b for s, b in ex.map(base_of, list(by)) if b is not None}

    bt: List[Dict[str, Any]] = []
    unpriced = 0
    taken: Dict[str, List[Dict[str, Any]]] = {}      # every trade of the replay, for what a live trade alone ran into
    for symbol, base in bases.items():
        mins = load_today(symbol)
        got = eng.today_minutes(mins, now) if mins is not None else eng.frame([])
        if got.empty:
            if (now.hour, now.minute) >= (9, 20):
                failed[symbol] = 'no candles today'
            continue
        _ranges([t for t in live if t['symbol'].rsplit(' ', 1)[0] == symbol], got, today)
        views: Dict[str, eng.View] = {}
        for r in by[symbol]:
            start = since.get(r['id'], today)
            if stacked[r['id']] is not None and start == today:
                continue
            tf = r['timeframe']
            if tf not in views:
                views[tf] = eng.View(base, got, tf, now)
            mine = {(t['day'], t['entry_time']) for t in live if t['sid'] == r['id']}
            taken[r['id']] = replay(r, views[tf], start, today, now, event_for)
            trades = [t for t in taken[r['id']]
                      if t['entry_time'][:10] == today or t['open'] or t['exit_time'][:10] >= today
                      or (t['entry_time'][:10], t['entry_time'][11:16]) in mine]
            lot = None
            if trades and price:
                try:
                    trades, lot = price(symbol, tf, trades, pd.concat([base, got]))
                except Exception as e:      # noqa: BLE001 — the stock's own prices still compare
                    logger.warning('[compare] %s: option pricing failed: %s', symbol, e)
            unpriced += sum(1 for t in trades if t.get('entry_premium') is None) if price else 0
            bt += [_bt_row(r, t, lot) for t in trades]

    out = pair(live, bt)
    names, known = {r['id'] for r in rows}, live_why or {}
    for x in out:
        t = x['live'] or x['backtest']
        if x['status'] == 'backtest_only':
            if not enabled or (sent_at and sent_at[:10] == today and t['day'] == today and t['entry_time'] <= sent_at[11:16]):
                x['status'] = 'not_running'
            elif known.get(t['sid']):
                x['note'] = f"Live took no trade here: it read the CPRs as “{known[t['sid']]}”"
        elif x['status'] == 'live_only':
            sym = t['symbol'].rsplit(' ', 1)[0]
            at = f"{t['day']} {t.get('entry_time')}"
            held = next((b for b in taken.get(t['sid'], []) if b['entry_time'][:16] < at <= b['exit_time'][:16]), None)
            # `stacked` is today's reading: it says nothing about a trade taken on an earlier day (30 Dec 2026, AUBANK)
            why = ('the strategy is no longer in this set' if t['sid'] not in names else failed.get(sym)
                   or (f"it was still in its {held['entry_time'][11:16]} {held['direction']}" if held else None)
                   or (stacked.get(t['sid']) if t['day'] == today else None))
            if why:
                x['note'] = f'No backtest trade: {why}'
    warn = []
    if failed:
        warn.append(f"{len(failed)} stock(s) could not be replayed: " + ', '.join(f'{s} ({w})' for s, w in sorted(failed.items())[:5]) + ('…' if len(failed) > 5 else ''))
    if unpriced:
        warn.append(f'{unpriced} backtest trade(s) had no option candles, so their ₹ is not in the total')
    return {'rows': out, 'warning': '; '.join(warn) or None, 'scanned': len({r['symbol'] for r in rows}) - len(failed),
            'stacked': sum(1 for r in rows if stacked.get(r['id'], '') is None)}


def future_sessions(day, days: int = 110) -> List[Any]:
    """The sessions after `day`: the pricing counts them to choose an expiry, and candles only reach today."""
    from trading_app.app.utils.trading_calendar import next_trading_day
    out, d = [], day
    while d < day + timedelta(days=days):
        d = next_trading_day(d)
        out.append(d)
    return out


__all__ = ['compare', 'live_rows', 'pair', 'replay', 'future_sessions']
