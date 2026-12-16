"""The /backtest page's 🔖 Saved list, kept on the server.

Until 2026-12-15 the rows lived only in the browser's localStorage, which belongs to ONE address in ONE
browser: http://localhost:5000 and http://127.0.0.1:5000 are two lists, and a private window's is thrown away.

The page posts everything it holds (``items``) and what it has removed (``removed``: key → ISO time) and
gets the merged list back, so a row still sitting in any browser is recovered the next time that browser
opens the page. Removals are remembered: an old copy elsewhere must not bring a deleted row back, while the
same row saved AGAIN after its removal is a new row.

``bt_saved_strategies.json`` sits beside the event blackouts and is meant to be tracked, so a branch switch
cannot delete it. An unreadable file raises — it is never overwritten with a shorter list.
"""
import json
import os
import tempfile
import threading
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'app', 'utils', 'bt_saved_strategies.json')
MAX_ROWS = 5000
MAX_ROW_BYTES = 64 * 1024

_lock = threading.Lock()


def _when(v: Any) -> datetime:
    """An ISO time as the browser writes it (…Z); anything else is the oldest time there is."""
    try:
        d = datetime.fromisoformat(str(v).replace('Z', '+00:00'))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except ValueError:
        return datetime.min.replace(tzinfo=timezone.utc)


def _read(path: Optional[str] = None) -> Dict[str, Any]:
    path = path or PATH
    try:
        with open(path, encoding='utf-8') as f:
            data = json.load(f)
    except FileNotFoundError:
        return {}
    if not isinstance(data, dict):
        raise RuntimeError(f'{path} is not a saved-strategies file')
    return data


def _write(data: Dict[str, Any], path: Optional[str] = None) -> None:
    path = path or PATH
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix='.bt_saved.', suffix='.tmp')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(data, f, indent=1, ensure_ascii=False)
            f.write('\n')
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _check(items: Any, removed: Any) -> None:
    """Refuse the whole request rather than drop a row: the page replaces its copy with the answer."""
    if not isinstance(items, list) or not isinstance(removed, dict):
        raise ValueError('items must be a list and removed an object')
    for x in items:
        if not isinstance(x, dict) or not isinstance(x.get('key'), str) or not x['key']:
            raise ValueError('a saved row needs a key')
        if len(json.dumps(x)) > MAX_ROW_BYTES:
            raise ValueError('a saved row is too large')


def rows(user: str) -> List[Dict[str, Any]]:
    with _lock:
        return (_read().get(user) or {}).get('items') or []


def sync(user: str, items: Any, removed: Any = None) -> List[Dict[str, Any]]:
    """Merge a browser's list into the user's and return the result, newest first."""
    removed = {} if removed is None else removed
    _check(items, removed)
    with _lock:
        data = _read()
        mine = data.get(user) or {}
        old_items, old_gone = mine.get('items') or [], mine.get('removed') or {}
        gone = dict(old_gone)
        for k, t in removed.items():
            if k not in gone or _when(t) > _when(gone[k]):
                gone[k] = t
        by_key: Dict[str, Dict[str, Any]] = {}
        for x in [*old_items, *items]:
            k = x['key']
            if k in gone and _when(x.get('saved_at')) <= _when(gone[k]):
                continue
            if k not in by_key or _when(x.get('saved_at')) > _when(by_key[k].get('saved_at')):
                by_key[k] = x
        out = sorted(by_key.values(), key=lambda x: _when(x.get('saved_at')), reverse=True)
        if len(out) > MAX_ROWS:
            raise ValueError(f'more than {MAX_ROWS} saved rows')
        if out != old_items or gone != old_gone:
            data[user] = {'items': out, 'removed': gone}
            _write(data)
        return out
