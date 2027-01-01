"""Which broker accounts each live Simple Trader-chassis strategy trades at (2026-12-08).

Every row on /algo's Simple Trader, 🏆 All-round #1 and ⭐ Best score #1 tabs is spec ``n`` of one
chassis (``simple_trader_live_engine.SPECS``). Since the evening of 2026-12-08 (the user: "Keep single
active and lot flag for the Algo group … Add broker also its common for the group") a tab is ONE broker
set: its strategies share one pair of flags, which the thread and the order path read
(``sim.broker_key``: SIMPLE, AR1, BS1):

    BROKER_<i>_<KEY>_ACTIVE=true     this account takes every strategy of the tab
    BROKER_<i>_<KEY>_LOTS=<lots>     each at this size

Calls still name strategies (spec numbers); a change applies to the whole set each one belongs to.
The old per-strategy ``BROKER_<i>_ST<n>_*`` flags are not read.

and **the brokers decide paper or live** (``st_bb_rsi_algo.mode``): no account assigned = paper,
one or more = live at exactly those. ``ST<n>_MODE`` is not read any more.

Assigning or removing a broker writes those two flags in one atomic save and applies from the
strategy's NEXT entry — no restart. A position already open is untouched by a change: its legs
are sold at the accounts that bought them (``StBbRsiAlgo._leave`` walks the legs, not the flags),
so removing a broker never strands a position and adding one never joins a trade late.

Only zerodha / fyers accounts can be assigned (the chassis places and stops orders on those alone).
This module never places an order and never imports the app factory.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional

ELIGIBLE = ('zerodha', 'kite', 'fyers')
MAX_LOTS = 27                     # the exchange's freeze size, as the rest of the app caps it
_SLOTS = range(1, 21)
_IST = timezone(timedelta(hours=5, minutes=30))


def _env(username: str) -> Dict[str, str]:
    from trading_app.app.utils.user_env import UserEnvManager
    return UserEnvManager.get_all_user_vars(username) or {}


def _on(v) -> bool:
    return str(v or '').strip().lower() in ('true', '1', 'yes')


def _active(env: Dict[str, str], i: int) -> bool:
    """BROKER_N_ACTIVE, defaulting to true when missing (as ``api.is_broker_active``)."""
    return str(env.get(f'BROKER_{i}_ACTIVE', 'true')).strip().lower() not in ('false', '0', 'no')


def _specs():
    from trading_app.service import simple_trader_live_engine as sim
    return sim.SPECS


def _profiles():
    from trading_app.algo.simple_trader import simple_trader_algo as sb
    return sb.PROFILES


def group_of(spec) -> str:
    if getattr(spec, 'portfolio', ''):
        from trading_app.service.simple_trader_live_engine import PORTFOLIOS
        return PORTFOLIOS.get(spec.portfolio, spec.portfolio)
    if spec.group == 'sai':
        return 'ALL Indicators'
    return {'tb': 'ST Touch Break', 'hs': 'Hull Suite', 'tst': '3 SuperTrend'}.get(spec.kind, 'Simple Trader')


def brokers(username: str, env: Optional[Dict[str, str]] = None) -> List[Dict[str, Any]]:
    """Every configured account slot: type, name, whether it is switched on and whether the
    chassis can trade there (zerodha / fyers)."""
    env = _env(username) if env is None else env
    out = []
    for i in _SLOTS:
        t = str(env.get(f'BROKER_{i}_TYPE', '')).strip().lower()
        if not t:
            continue
        out.append({'instance': i, 'type': t, 'name': env.get(f'BROKER_{i}_NAME') or f'{t} {i}',
                    'active': _active(env, i), 'eligible': t in ELIGIBLE})
    return out


def _key(n: int) -> str:
    from trading_app.service.simple_trader_live_engine import broker_key
    return broker_key(_specs()[n])


def _keys(ns: Iterable[int]) -> List[str]:
    return list(dict.fromkeys(_key(n) for n in ns))


def _members(keys: Iterable[str]) -> List[int]:
    """Every spec of the broker sets ``keys``, in spec order."""
    ks = set(keys)
    return [n for n in _specs() if _key(n) in ks]


def _lots(env, i, key: str) -> Optional[int]:
    try:
        return int(str(env.get(f'BROKER_{i}_{key}_LOTS', '')).strip()) or None
    except ValueError:
        return None


def assignments(username: str, env: Optional[Dict[str, str]] = None) -> Dict[int, List[Dict[str, Any]]]:
    """spec n → the accounts flagged for its set (every typed slot with ``BROKER_i_<KEY>_ACTIVE=true``,
    eligible or not, so a stale flag on an unsupported account is shown rather than hidden)."""
    env = _env(username) if env is None else env
    slots = {b['instance']: b for b in brokers(username, env)}
    out: Dict[int, List[Dict[str, Any]]] = {}
    for n in _specs():
        rows, k = [], _key(n)
        for i, b in slots.items():
            if _on(env.get(f'BROKER_{i}_{k}_ACTIVE')):
                rows.append({'instance': i, 'name': b['name'], 'type': b['type'], 'lots': _lots(env, i, k),
                             'usable': b['eligible'] and b['active']})
        out[n] = rows
    return out


def _switch(env: Dict[str, str], key: str) -> str:
    """The tab's Live / Paper toggle, ``ALGO_<KEY>_SWITCH`` (live when unset) — ``st_bb_rsi_algo.switch``."""
    return 'paper' if str(env.get(f'ALGO_{key}_SWITCH', 'live')).strip().lower() == 'paper' else 'live'


def _mode(rows: List[Dict[str, Any]], switch: str = 'live') -> str:
    """The same rule as ``st_bb_rsi_algo.mode``: live when the toggle is Live and a usable account is assigned."""
    return 'live' if switch == 'live' and any(r['usable'] for r in rows) else 'paper'


def set_switch(username: str, ns: Iterable, to: str) -> Dict[str, Any]:
    """A tab's Live / Paper toggle for the set(s) of strategies ``ns``: one env write of ``ALGO_<KEY>_SWITCH``.
    The brokers stay assigned. From each strategy's next entry; an open live position is still sold at the
    accounts that hold it."""
    to = str(to or '').strip().lower()
    if to not in ('live', 'paper'):
        raise ValueError("mode must be 'live' or 'paper'")
    keys = _keys(_check_specs(ns))
    _save(username, {f'ALGO_{k}_SWITCH': to for k in keys})
    _log(username, f"switch {to}: {', '.join(keys)}")
    return {'sets': keys, 'switch': to, 'specs': _members(keys)}


def _today(n: int) -> Dict[str, Any]:
    """Today's trades of spec n from its state file: per account ₹ (booked P&L, else the open MTM)
    and whether a leg is still open there. Paper legs are keyed 'paper'."""
    try:
        with open(_profiles()[n].state_file()) as f:
            st = json.load(f)
    except Exception:
        return {}
    day = st.get('day') or {}
    if str(day.get('date') or '')[:10] != datetime.now(_IST).strftime('%Y-%m-%d'):
        return {}
    acc: Dict[str, Dict[str, Any]] = {}
    for t in day.get('trades') or []:
        if t.get('skipped'):            # over the tab's limit on open trades: nothing was bought
            continue
        for key, leg in (t.get('legs') or {}).items():
            a = acc.setdefault(str(key), {'pnl': 0.0, 'trades': 0, 'open': False})
            if leg.get('entry') is None or not (leg.get('qty') or leg.get('lots')):
                continue
            a['trades'] += 1
            v = leg.get('pnl') if leg.get('pnl') is not None else leg.get('mtm')
            a['pnl'] += float(v or 0)
            a['open'] = a['open'] or bool(leg.get('open'))
    return acc


def overview(username: str) -> Dict[str, Any]:
    """Everything the 🧾 Brokers view and the Deploy dialog show: the accounts, every strategy with
    its brokers and mode, and per account the strategies it runs with today's ₹."""
    env = _env(username)
    profiles, specs = _profiles(), _specs()
    asg = assignments(username, env)
    from trading_app.service.simple_trader_live_engine import SETS, set_of
    rows = []
    for n, sp in specs.items():
        today = _today(n)
        rows.append({'n': n, 'label': profiles[n].label, 'group': group_of(sp), 'symbol': sp.symbol, 'tab': sp.tab,
                     'portfolio': getattr(sp, 'portfolio', ''), 'set': set_of(sp), 'set_title': SETS[set_of(sp)],
                     'brokers': asg[n], 'switch': _switch(env, _key(n)), 'mode': _mode(asg[n], _switch(env, _key(n))),
                     'enabled': str(env.get(f'ST{n}_ENABLED', 'true')).strip().lower() != 'false',
                     'running': _running(username, n),
                     'today': today})
    return {'brokers': brokers(username, env), 'strategies': rows, 'max_lots': MAX_LOTS}


# ── changes ─────────────────────────────────────────────────────────────────

class BrokerError(ValueError):
    pass


def _check_slot(username: str, instance, env) -> Dict[str, Any]:
    try:
        i = int(instance)
    except (TypeError, ValueError):
        raise BrokerError('broker must be an account number')
    b = next((b for b in brokers(username, env) if b['instance'] == i), None)
    if not b:
        raise BrokerError(f'Broker {i} is not configured')
    if not b['eligible']:
        raise BrokerError(f"{b['name']} is {b['type']} — these strategies trade at zerodha / fyers accounts only")
    return b


def _check_specs(ns: Iterable) -> List[int]:
    specs, out = _specs(), []
    for v in ns:
        try:
            n = int(v)
        except (TypeError, ValueError):
            raise BrokerError(f'unknown strategy {v!r}')
        if n not in specs:
            raise BrokerError(f'unknown strategy {n}')
        if n not in out:
            out.append(n)
    if not out:
        raise BrokerError('no strategy given')
    return out


def _check_lots(lots) -> int:
    try:
        v = int(lots)
    except (TypeError, ValueError):
        raise BrokerError('lots must be a whole number')
    if not 1 <= v <= MAX_LOTS:
        raise BrokerError(f'lots must be 1-{MAX_LOTS}')
    return v


def _save(username: str, saves: Dict[str, str]) -> None:
    from trading_app.app.utils.user_env import UserEnvManager
    if saves and not UserEnvManager.save_user_vars(username, saves):
        raise BrokerError('could not write the env file')


def _running(username: str, n: int) -> bool:
    from trading_app.algo.simple_trader import simple_trader_algo as sb
    try:
        inst = sb.get_instance(username, _profiles()[n])
        return bool(inst and inst.is_running())
    except Exception:
        return False


def set_running(username: str, ns: Iterable, on: bool) -> Dict[str, Any]:
    """▶ Start all / ■ Stop all for a group of strategies (the 🏆 All-round #1 tab): ONE env write of every
    ``ST<n>_ENABLED``, then each thread started (inside 09:00-15:30 on a trading day) or stopped — what each tab's own
    Start / Stop does, for all of them at once. Stop takes no new entries; an open position is NOT squared off by it
    (close it from the Order Placement strip)."""
    from trading_app.algo.simple_trader import simple_trader_algo as sb
    ns = _check_specs(ns)
    _save(username, {f'ST{n}_ENABLED': 'true' if on else 'false' for n in ns})
    started, stopped = [], []
    for n in ns:
        pr = _profiles()[n]
        if on:
            if sb.ensure_running(username, source='start-all', p=pr):
                started.append(n)
        else:
            inst = sb.get_instance(username, pr)
            if inst and inst.is_running():
                inst.stop()
                stopped.append(n)
    _log(username, f"{'start' if on else 'stop'} all: {', '.join(f'ST{n}' for n in ns)}")
    return {'specs': ns, 'enabled': bool(on), 'started': started, 'stopped': stopped,
            'running': [n for n in ns if _running(username, n)]}


def _open_at(n: int, i: int) -> bool:
    return bool((_today(n).get(str(i)) or {}).get('open'))


def assign(username: str, ns: Iterable, instance, lots, replace: bool = False) -> Dict[str, Any]:
    """Put broker ``instance`` on the set(s) of strategies ``ns`` at ``lots`` each: every strategy of each
    set trades there (a set already there just takes the new size). ``replace`` is kept for callers: a set
    has one broker list, so there is nothing else in it to take the broker off (``removed`` is empty).
    One atomic env write; applies from each strategy's next entry."""
    env = _env(username)
    b = _check_slot(username, instance, env)
    ns, lots = _check_specs(ns), _check_lots(lots)
    i, keys = b['instance'], _keys(ns)
    saves = {}
    for k in keys:
        saves[f'BROKER_{i}_{k}_ACTIVE'] = 'true'
        saves[f'BROKER_{i}_{k}_LOTS'] = str(lots)
    _save(username, saves)
    members = _members(keys)
    _log(username, f"{b['name']} ← {', '.join(keys)} ({len(members)} strategies) at {lots} lot(s)")
    return {'broker': b, 'assigned': members, 'sets': keys, 'lots': lots, 'removed': [], 'still_open': []}


def unassign(username: str, ns: Iterable, instance) -> Dict[str, Any]:
    """Take broker ``instance`` off the set(s) of strategies ``ns`` (its _LOTS is kept for a later re-assign).
    A set left with no broker trades paper from its next entry. A position open there is still sold there
    (``still_open`` lists them)."""
    env = _env(username)
    try:
        i = int(instance)
    except (TypeError, ValueError):
        raise BrokerError('broker must be an account number')
    ns = _check_specs(ns)
    keys = _keys(ns)
    saves = {f'BROKER_{i}_{k}_ACTIVE': 'false' for k in keys if _on(env.get(f'BROKER_{i}_{k}_ACTIVE'))}
    _save(username, saves)
    if saves:
        _log(username, f"Broker {i} removed from {', '.join(keys)}")
    off = _members(k for k in keys if f'BROKER_{i}_{k}_ACTIVE' in saves)
    return {'instance': i, 'removed': off, 'sets': keys, 'still_open': [n for n in off if _open_at(n, i)]}


def _log(username: str, text: str) -> None:
    from trading_app.app.utils.logger import logger
    logger.warning(f'[strategy-brokers] {username}: {text}')


# ── Optimize rows → live strategies ─────────────────────────────────────────

def resolve(rows: Iterable[Dict[str, Any]]) -> Dict[str, Any]:
    """Map the rows of a ⚡ Optimize set (from /backtest's Combined popups) to live specs. A row is
    ``{name, spec}`` (ST Touch Break and the old Simple Trader 1-7: the spec number itself) or
    ``{name, kind, symbol, tab}`` (Hull Suite 'hs', 3 SuperTrend 'tst', ALL Indicators 'sai': the
    live tab of that name on that index). ``found`` / ``missing`` are the strategies' OWN tabs — a
    backtest-only row has none and comes back in ``missing``. ``portfolios`` (2026-12-08) lists each
    portfolio tab (🏆 All-round #1) that holds a copy of at least one row: its ``found`` are those
    copies (spec numbers of that tab), its ``missing`` the rows it lacks, so 🚀 Deploy can target it
    instead and leave the original tabs alone."""
    specs = _specs()
    by_tab, pf_tab, pf_src = {}, {}, {}

    def tab_key(kind, symbol, tab):
        symbol, tab = str(symbol or 'NIFTY').upper(), _norm(tab)
        if kind == 'stf' and tab.startswith(_norm(symbol + ' - ')):       # 🎓 rows: their own tab leaves the index out of the name
            tab = tab[len(_norm(symbol + ' - ')):].strip()
        return kind, symbol, tab
    for n, sp in specs.items():
        key = tab_key(sp.group if sp.group in ('sai', 'stf') else sp.kind, sp.symbol, sp.tab)
        pf = getattr(sp, 'portfolio', '')
        if not pf:
            by_tab[key] = n
        else:
            pf_tab.setdefault(pf, {})[key] = n
            if getattr(sp, 'source', None) is not None:
                pf_src.setdefault(pf, {})[sp.source] = n

    def own(r):
        if r.get('spec') is not None:
            try:
                n = int(r['spec'])
            except (TypeError, ValueError):
                return None
            return n if n in specs and not getattr(specs[n], 'portfolio', '') else None
        if r.get('kind') and r.get('tab') and r.get('own', True) is not False:
            return by_tab.get(tab_key(r['kind'], r.get('symbol'), r['tab']))
        return None

    def name(r):
        return str(r.get('name') or r.get('tab') or '?')

    from trading_app.service.simple_trader_live_engine import RETIRED

    def source(r):
        """The spec a row names, own tab or not: a strategy retired from /algo (2026-12-08) still has its copies."""
        n = own(r)
        if n is None and r.get('spec') is not None:
            try:
                n = int(r['spec'])
            except (TypeError, ValueError):
                return None
            n = n if n in RETIRED else None
        return n

    rows = list(rows or [])
    found, missing = [], []
    for r in rows:
        n = own(r)
        if n is None:
            missing.append(name(r))
        elif n not in [f['n'] for f in found]:
            found.append({'n': n, 'name': str(r.get('name') or ''), 'label': _profiles()[n].label})
    portfolios = []
    from trading_app.service.simple_trader_live_engine import PORTFOLIOS
    for pf, title in PORTFOLIOS.items():
        pfound, pmiss = [], []
        for r in rows:
            n = source(r)
            c = pf_src.get(pf, {}).get(n) if n is not None else None
            if c is None and r.get('kind') and r.get('tab'):
                c = pf_tab.get(pf, {}).get(tab_key(r['kind'], r.get('symbol'), r['tab']))
            if c is None:
                pmiss.append(name(r))
            elif c not in [f['n'] for f in pfound]:
                pfound.append({'n': c, 'name': str(r.get('name') or ''), 'label': _profiles()[c].label})
        if pfound:
            portfolios.append({'id': pf, 'title': title, 'found': pfound, 'missing': pmiss,
                               'size': sum(1 for sp in specs.values() if getattr(sp, 'portfolio', '') == pf)})
    return {'found': found, 'missing': missing, 'portfolios': portfolios}


def _norm(tab) -> str:
    return re.sub(r'\s+', ' ', str(tab or '')).strip().lower()
