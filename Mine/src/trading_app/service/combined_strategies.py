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
