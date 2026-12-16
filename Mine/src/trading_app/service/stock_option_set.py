"""The strategies the Stock Option algo runs: the set sent from /backtest's 🧩 Combined — CPR Stack popup.

That popup's ⚡ Optimize works on results kept in the user's browser, so the set it finds ("📈 Highest return a year #1",
the user 2026-12-16) exists nowhere else; the popup's 🚀 button sends the ticked rows here and this file is what trades.
``app/utils/stock_option_set.json`` (to be tracked): {user: {next, sets: [{id, name, sent_at, rows: [{id, n, symbol, timeframe, label,
params, bt}]}]}}.

**One set = one sub-tab** (the user, 2026-12-16: "maintain more than one live algo strategy separately"), each with its own mode, accounts,
lots, positions and history. A set's id names its env flags (stock_option_algo.prefix), so an id is never given out twice.

An open position carries its own copy of its settings, so replacing the set never changes or drops a position.
"""
import hashlib
import json
import os
import re
import threading
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List

from trading_app.Backtest import cpr_stack_engine as cse
from trading_app.service import cpr_stack_live_engine as eng
from trading_app.service import saved_strategies as ss

PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'app', 'utils', 'stock_option_set.json')
MAX_ROWS = 400
MAX_SETS = 12
BT_KEYS = ('trades', 'win', 'net', 'real', 'cap', 'dd', 'est')        # its backtest's figures, for show: cap = its dearest entry × lot, est = 1 when estimated
FIRST = 'CPR Stack · HR #1'
_SYMBOL = re.compile(r'^[A-Z0-9][A-Z0-9&\-]{0,24}$')
_NUM = {'near_pct': (0, 5), 'narrow_pct': (0.01, 5), 'tol_pct': (0, 1), 'st_period': (2, 50), 'st_mult': (0.5, 10),
        'rr': (0, 10), 'max_trades': (1, 10)}
_lock = threading.Lock()


def clean(raw: Any) -> Dict[str, Any]:
    """One strategy, or ValueError saying what is wrong. Nothing is clamped: a live setting is the one sent or refused."""
    if not isinstance(raw, dict):
        raise ValueError('a strategy must be an object')
    symbol = str(raw.get('symbol') or '').strip().upper()
    p = raw.get('params') or {}
    if not _SYMBOL.match(symbol):
        raise ValueError(f'bad symbol {symbol!r}')
    tf = raw.get('timeframe') or p.get('timeframe')
    if tf not in cse.INTERVALS:
        raise ValueError(f'{symbol}: timeframe must be 5minute or 60minute')
    out: Dict[str, Any] = {}
    for k, default in cse.DEFAULTS.items():
        if k not in eng.PARAM_KEYS:
            continue
        v = p.get(k, default)
        v = default if v is None else v
        if k in _NUM:
            lo, hi = _NUM[k]
            try:
                v = float(v)
            except (TypeError, ValueError):
                raise ValueError(f'{symbol}: {k} must be a number')
            if not lo <= v <= hi:
                raise ValueError(f'{symbol}: {k} must be {lo}-{hi}')
            v = int(v) if k in ('st_period', 'max_trades') else v
        elif isinstance(default, bool):
            v = v if isinstance(v, bool) else str(v).lower() in ('1', 'true', 'yes')
        elif k == 'direction' and v not in ('both', 'buy', 'sell'):
            raise ValueError(f'{symbol}: direction must be both, buy or sell')
        elif k == 'entry_rule' and v not in ('break', 'reversal'):
            raise ValueError(f'{symbol}: entry_rule must be break or reversal')
        elif k in ('entry_start', 'entry_end', 'square_off') and not re.fullmatch(r'\d\d:\d\d', str(v)):
            raise ValueError(f'{symbol}: {k} must be HH:MM')
        out[k] = v
    if not '09:15' < out['entry_start'] <= out['entry_end'] < out['square_off'] <= '15:29':
        raise ValueError(f'{symbol}: entry window and square-off must be in order, inside the session')
    sid = hashlib.sha1(json.dumps([symbol, tf, out], sort_keys=True).encode()).hexdigest()[:10]
    bt = raw.get('bt') if isinstance(raw.get('bt'), dict) else {}
    bt = {k: round(float(bt[k]), 2) for k in BT_KEYS if isinstance(bt.get(k), (int, float))}
    return {'id': sid, 'symbol': symbol, 'timeframe': tf, 'label': str(raw.get('label') or '')[:160], 'params': out, 'bt': bt}


def _book(data: Dict[str, Any], user: str) -> Dict[str, Any]:
    """The user's sets; one empty set before the first is sent, so there is always a tab."""
    b = data.get(user) or {}
    if not b.get('sets'):
        b = {'next': max(2, int(b.get('next') or 2)), 'sets': [{'id': '1', 'name': FIRST, 'sent_at': None, 'rows': []}]}
    return b


def sets(user: str) -> List[Dict[str, Any]]:
    with _lock:
        return _book(ss._read(PATH), user)['sets']


def get(user: str, sid: str) -> Dict[str, Any]:
    """One set, or KeyError."""
    for x in sets(user):
        if x['id'] == str(sid):
            return x
    raise KeyError(sid)


def rows(user: str) -> List[Dict[str, Any]]:
    """Every strategy of every set, for the thread. Its id carries the set's: the same strategy in two sets is two."""
    return [{**r, 'id': f"{x['id']}-{r['id']}", 'set': x['id'], 'set_name': x['name']} for x in sets(user) for r in x['rows']]


def clean_capital(raw: Any) -> Any:
    """The set's capital as the Combined popup worked it out, for show only: {from, to, all | 5minute | 60minute: {peak, dd, …}} or None."""
    if not isinstance(raw, dict) or not isinstance(raw.get('all'), dict):
        return None
    out: Dict[str, Any] = {k: str(raw.get(k) or '')[:10] for k in ('from', 'to')}
    for part in ('all', *cse.INTERVALS):
        c = raw.get(part)
        if isinstance(c, dict):
            try:
                out[part] = {k: round(float(c[k]), 2) for k in ('count', 'trades', 'priced', 'peak', 'dd', 'net', 'sum')} | {'at': str(c.get('at') or '')[:16]}
            except (KeyError, TypeError, ValueError):
                raise ValueError('the capital sent cannot be read')
    return out


def clean_name(name: Any, taken: List[str]) -> str:
    name = ' '.join(str(name or '').split())
    if not 1 <= len(name) <= 40:
        raise ValueError('the name must be 1-40 characters')
    if name.lower() in (t.lower() for t in taken):
        raise ValueError(f'there is already a tab called {name}')
    return name


def _clean_rows(raw: Any) -> List[Dict[str, Any]]:
    """One bad strategy refuses the whole set; the same one twice is kept once."""
    if not isinstance(raw, list) or not raw:
        raise ValueError('no strategies to send')
    if len(raw) > MAX_ROWS:
        raise ValueError(f'at most {MAX_ROWS} strategies')
    out = list({r['id']: r for r in map(clean, raw)}.values())
    out.sort(key=lambda r: (r['symbol'], r['timeframe'] != '5minute'))
    for n, r in enumerate(out, 1):
        r['n'] = n
    return out


def _change(user: str, fn) -> Any:
    with _lock:
        data = ss._read(PATH)
        b = _book(data, user)
        out = fn(b)
        data[user] = b
        ss._write(data, PATH)
        return out


def _at(b: Dict[str, Any], sid: str) -> Dict[str, Any]:
    x = next((x for x in b['sets'] if x['id'] == str(sid)), None)
    if x is None:
        raise ValueError('that tab is gone: reload the page')
    return x


def _now() -> str:
    return datetime.now(timezone(timedelta(hours=5, minutes=30))).strftime('%Y-%m-%d %H:%M')


def add(user: str, name: Any, raw: Any, before=None, capital: Any = None) -> Dict[str, Any]:
    """A new set. `before(id)` runs before it exists (its env flags are put on paper there)."""
    new, cap = _clean_rows(raw), clean_capital(capital)

    def fn(b):
        if len(b['sets']) >= MAX_SETS:
            raise ValueError(f'at most {MAX_SETS} tabs')
        x = {'id': str(b['next']), 'name': clean_name(name, [y['name'] for y in b['sets']]), 'sent_at': _now(), 'capital': cap, 'rows': new}
        if before:
            before(x['id'])
        b['next'] += 1
        b['sets'].append(x)
        return x
    return _change(user, fn)


def replace(user: str, sid: str, raw: Any, capital: Any = None) -> Dict[str, Any]:
    new, cap = _clean_rows(raw), clean_capital(capital)

    def fn(b):
        x = _at(b, sid)
        x.update(rows=new, capital=cap, sent_at=_now())
        return x
    return _change(user, fn)


def put_capital(user: str, sid: str, sent_at: Any, capital: Any, bt: Any) -> Dict[str, Any]:
    """The capital of a set that was sent without it ({<set>-<id>: figures} per strategy). Figures only; the strategies are not touched."""
    cap = clean_capital(capital)

    def fn(b):
        x = _at(b, sid)
        if cap is None or x['sent_at'] != sent_at:
            raise ValueError('that is the capital of another set')
        for r in x['rows']:
            f = (bt if isinstance(bt, dict) else {}).get(f"{x['id']}-{r['id']}") or {}
            r['bt'].update({k: round(float(f[k]), 2) for k in ('cap', 'dd', 'est') if isinstance(f.get(k), (int, float))})
        x['capital'] = cap
        return x
    return _change(user, fn)


def rename(user: str, sid: str, name: Any) -> Dict[str, Any]:
    def fn(b):
        x = _at(b, sid)
        x['name'] = clean_name(name, [y['name'] for y in b['sets'] if y is not x])
        return x
    return _change(user, fn)


def remove(user: str, sid: str) -> None:
    def fn(b):
        x = _at(b, sid)
        if len(b['sets']) < 2:
            raise ValueError('this is the only tab: send another set first, or press Stop')
        b['sets'].remove(x)
    _change(user, fn)
