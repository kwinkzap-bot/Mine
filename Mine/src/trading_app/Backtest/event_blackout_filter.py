"""Event blackouts (RBI policy days) in the intraday option BACKTESTS and their Find Best Params.

The live algos take no new entry on an event day from the open until the event's end +
``resume_after`` (app/utils/event_blackout.py). The backtests read the same list — the
/algo 📅 Events file, which also carries the past RBI meetings — and drop every trade whose
ENTRY falls inside such a window, so a backtest row and its sweep are what the live algo
would have traded. The dropped trades are kept aside (``event_excluded``) for the page's
📅 button.

It is a filter on the finished trade list, applied where each engine produces it
(``simulate`` / ``run``), so a backtest and its Find Best Params get it from the same place.
What it cannot do: a trade dropped here may have kept a later one of that day out of the
engine (one position at a time, N a day); live would have been free to take that later one.
Event days are ~6 a year, so the difference is small; it is not modelled.
"""
import functools
from typing import Any, Dict, List, Optional, Tuple

from trading_app.app.utils import event_blackout as eb

_cache: Dict[str, Any] = {'key': None, 'by_day': {}}


def _by_day() -> Dict[str, List[Dict[str, Any]]]:
    events = eb.load()
    key = tuple((e['id'], e['date'], e['start'], e['end'], e['resume_after'], e['from_open']) for e in events)
    if _cache['key'] != key:
        by_day: Dict[str, List[Dict[str, Any]]] = {}
        for e in events:
            by_day.setdefault(e['date'], []).append(dict(e, **eb.window(e)))
        _cache.update(key=key, by_day=by_day)
    return _cache['by_day']


def fingerprint() -> str:
    """Short tag of the event list, for a sweep's cache key: a board built before an event
    was added (or moved) is not served after it."""
    import hashlib
    _by_day()
    return hashlib.md5(repr(_cache['key']).encode()).hexdigest()[:8]


def event_for(entry_time: Any, by_day: Optional[Dict[str, List[Dict[str, Any]]]] = None) -> Optional[Dict[str, Any]]:
    """The event whose window holds this entry ('YYYY-MM-DD HH:MM…' or ISO 'T'), or None. `by_day` = _by_day() already read."""
    s = str(entry_time or '')
    if len(s) < 16:
        return None
    evs = (_by_day() if by_day is None else by_day).get(s[:10])
    if not evs:
        return None
    hm = s[11:16]
    for e in evs:
        if e['from'] <= hm < e['until']:
            return e
    return None


def reason(e: Dict[str, Any]) -> str:
    return f"{e['label']} {e['date']} {e['start']}-{e['end']} — no entries {e['from']}-{e['until']}"


def split(trades: List[Dict[str, Any]], key: str = 'entry_time') -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """(kept, excluded). Each excluded trade is a copy carrying ``event_blackout`` (why)."""
    if not trades:
        return [], []
    by_day = _by_day()          # once a list: a sweep splits millions of trades, and each read looks at the file
    if not by_day and not any(t.get('event_blackout') for t in trades):
        return list(trades or []), []
    kept, out = [], []
    for t in trades:
        if t.get('event_blackout'):             # already set aside (carried through the option pricing)
            out.append(t)
            continue
        e = event_for(t.get(key), by_day)
        if e is None:
            kept.append(t)
        else:
            out.append(dict(t, event_blackout=reason(e)))
    return kept, out


def excludes_events(fn):
    """Decorate an engine's ``simulate`` (returns trades) or ``run`` (returns (trades, summary)
    with ``summarise`` given): the blackout trades are dropped, and kept on
    ``self.event_excluded``."""
    @functools.wraps(fn)
    def wrapper(self, *a, **k):
        res = fn(self, *a, **k)
        trades = res[0] if isinstance(res, tuple) else res
        kept, out = split(trades)
        self.event_excluded = out
        if not out:
            return res
        if isinstance(res, tuple):
            summ = getattr(self, '_event_summarise', None)
            return (kept, summ(kept) if summ else res[1]) + tuple(res[2:])
        return kept
    return wrapper


def carry(engine: Any, from_date: str = '') -> List[Dict[str, Any]]:
    """The engine's dropped trades (inside the range), to be priced on the option WITH the kept
    ones — the route's ``_payload`` splits them out again (``split`` knows them by
    ``event_blackout``), so the 📅 popup shows the same option legs and ₹ the backtest books."""
    return [dict(t) for t in getattr(engine, 'event_excluded', None) or []
            if not from_date or str(t.get('entry_time', ''))[:10] >= from_date]


_KEEP = ('entry_time', 'exit_time', 'direction', 'type', 'side', 'option_type', 'strike', 'symbol',
         'entry_price', 'exit_price', 'entry_premium', 'exit_premium', 'index_entry', 'index_exit', 'index_pnl',
         'pnl', 'points', 'lots', 'lot_size', 'gross_pnl_rupees', 'brokerage', 'pnl_rupees',
         'exit_reason', 'reason', 'event_blackout')


def rows(excluded: List[Dict[str, Any]], from_date: str = '', lot: Optional[float] = None,
         lots: Optional[int] = None, native: bool = False) -> List[Dict[str, Any]]:
    """What the page's 📅 popup lists: one row per dropped trade. A trade priced on the option
    (``entry_premium``) is booked in ₹ as the backtest books one — premium points × lot × lots,
    less ``brokerage_for(lots)`` — when the route gives ``lot`` and the trade has no ₹ yet."""
    out = []
    for t in excluded or []:
        if from_date and str(t.get('entry_time', ''))[:10] < from_date:
            continue
        r = {k: t.get(k) for k in _KEEP if t.get(k) is not None}
        if native and r.get('entry_premium') is None and t.get('entry_price') is not None:
            # an option-native engine (Option Breakout, OI Momentum): its prices ARE premiums
            r['entry_premium'], r['exit_premium'] = t.get('entry_price'), t.get('exit_price')
        r['priced'] = r.get('entry_premium') is not None
        if r['priced'] and t.get('pnl_rupees') is None and lot and t.get('pnl') is not None:
            from trading_app.Backtest.st_bb_rsi_engine import brokerage_for
            n = int(lots or t.get('lots') or 1)
            gross = float(t['pnl']) * float(lot) * n
            brok = brokerage_for(n)
            r.update(lots=n, lot_size=int(lot), gross_pnl_rupees=round(gross, 2), brokerage=round(brok, 2),
                     pnl_rupees=round(gross - brok, 2))
        out.append(r)
    return out


def _key(t: Dict[str, Any]) -> Tuple[str, str]:
    return str(t.get('entry_time', ''))[:16].replace('T', ' '), str(t.get('type') or t.get('direction') or '')


def payload(excluded: List[Dict[str, Any]], from_date: str = '', lot: Optional[float] = None,
            lots: Optional[int] = None, native: bool = False, engine: Any = None) -> Dict[str, Any]:
    """Merged into a backtest's JSON answer; the page's 📅 button reads ``event_excluded``.
    With ``engine``, a carried trade the option pricing dropped (no option candles, or older than
    the market-hours cap) is listed anyway, on the index — it was still left out."""
    excluded = list(excluded or [])
    if engine is not None:
        have = {_key(t) for t in excluded}
        excluded += [t for t in carry(engine, from_date) if _key(t) not in have]
        excluded.sort(key=lambda t: str(t.get('entry_time', '')))
    r = rows(excluded, from_date, lot, lots, native)
    return {'event_excluded': r, 'event_excluded_count': len(r)}
