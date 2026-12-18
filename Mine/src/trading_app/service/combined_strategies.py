"""The strategy list of /backtest's 🧩 Combined — CPR Stack popup: its OWN copy of the 🔖 Saved rows.

The user (2026-12-16): "Copy all strategy list to some other place only specific to this popup". The first read
makes the copy; after that saving or removing a row in 🔖 Saved changes nothing here. Its 📋 Copy from Saved button
was removed the same day at the user's ask, so to take a new copy delete the user's entry from the file. Only CPR
Stack rows are taken: the popup runs one strategy, on 5 minutes and 1 hour.

``bt_combined_strategies.json`` sits beside the Saved file and, like it, is meant to be tracked.
"""
import os
import threading
from datetime import datetime, timezone
from typing import Any, Dict, List

from trading_app.service import saved_strategies as ss

PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'app', 'utils', 'bt_combined_strategies.json')
STRATEGY = 'cpr_stack'

_lock = threading.Lock()


def _saved(user: str) -> List[Dict[str, Any]]:
    return [x for x in ss.rows(user) if x.get('strategy') == STRATEGY]


def get(user: str) -> Dict[str, Any]:
    with _lock:
        data = ss._read(PATH)
        if not data.get(user):
            saved = _saved(user)
            if not saved:
                return {'copied_at': None, 'items': []}
            data[user] = {'copied_at': datetime.now(timezone.utc).isoformat(timespec='seconds'), 'items': saved}
            ss._write(data, PATH)
        return data[user]


# What the popup sends to 🚀 Send to live algo beside each row's own settings (backtest_saved_combined.js `defOf`).
SENT_PARAMS = ('timeframe', 'entry_rule', 'near_pct', 'narrow_pct', 'exclude_more', 'tol_pct', 'direction', 'st_agree',
               'st_period', 'st_mult', 'rr', 'max_trades')
SENT_WINDOW = {'entry_start': '09:20', 'entry_end': '14:30', 'square_off': '15:15'}


def live_sets(user: str, items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Each /algo → Stock Option sub-tab and the keys of this list's rows it runs (the user, 2026-12-18: a "Live algo"
    picker — All, CPR Stack HR #1, CPR Stack HN #1). A row is matched on the id `stock_option_set.clean` gives the
    settings this popup would send for it, so a row sent from here is found and one edited since is not."""
    from trading_app.service import stock_option_set as sos
    by_id: Dict[str, str] = {}
    for x in items:
        p = x.get('params') or {}
        body = {**{k: p[k] for k in SENT_PARAMS if p.get(k) is not None}, **SENT_WINDOW}
        try:
            by_id[sos.clean({'symbol': x.get('symbol'), 'timeframe': p.get('timeframe') or '5minute',
                             'params': body})['id']] = x['key']
        except (ValueError, KeyError):
            continue
    out = []
    for s in sos.sets(user):
        keys = [by_id[r['id']] for r in s.get('rows') or [] if r.get('id') in by_id]
        if s.get('rows'):
            out.append({'id': s['id'], 'name': s['name'], 'count': len(s['rows']), 'keys': keys})
    return out
