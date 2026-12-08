"""Event blackouts — days a scheduled announcement (RBI policy) keeps the intraday algos out.

On an event day no intraday algo takes a NEW entry from the market open (or from the event's
start, with ``from_open`` off) until ``resume_after`` minutes after the event ends. RBI at
10:00-10:15 with the default 30 → nothing is entered before 10:45; after that the algos trade
as on any other day. Exits are never touched: an open position is managed as usual.

The events live in ``event_blackouts.json`` beside this file (tracked, so a branch switch
cannot delete it) and are edited from the /algo page's 📅 Events button, so a new date or a
moved time needs no code change and no restart: every check reads the file again when its
mtime changes.

Every entry path calls :func:`blocked` at the moment it would place the order — paper too, so
the paper book is the one live would have kept:

* Simple Trader chassis (ST 1-61: Simple Trader, ST Touch Break, Hull Suite, 3 SuperTrend) —
  ``StBbRsiAlgo._enter``, the trade is marked ``missed``;
* 2nd 30s Candle — the breakout is skipped and the day is over (its one trade is the open's);
* 30-Min Fakeout — the stock's trigger is ``done`` with the reason;
* CPR Logic — the fill is marked missed;
* ATM Straddle — waits (its entry window is 15:15);
* Telegram calls — the call is skipped with a ``tg_call_skipped`` alert.

EMA Confluence (multi-day futures swing) is not gated.

FAILS OPEN: an unreadable file blocks nothing (logged), as the trading calendar does.

ALLOW per algo group (the 📅 Events modal's switches, ``allow`` in the same file): a group set to
allow trades through every event window as on any other day — read at each entry like the events.
The groups are :data:`GROUPS` — the /algo tabs (2026-12-08 night): a Simple Trader chassis tag (``ST<n>``) is
its tab, Simple Trader (``st``) or the portfolio tab it belongs to (``ar1`` 🏆 All-round #1, ``bs1`` ⭐ Best score
#1), whatever family the strategy is. The family groups (ST Touch Break, Hull Suite, 3 SuperTrend, ALL Indicators)
went with their own tabs; a stale switch for one in the file is ignored. Default: every group blocked.
"""
import json
import logging
import os
import re
import tempfile
import threading
import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

_IST = timezone(timedelta(hours=5, minutes=30))
PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'event_blackouts.json')
DEFAULT_RESUME_AFTER = 30          # minutes after the event ends
OPEN = '09:00'                     # "from the open" starts before any algo's first entry
_HHMM = re.compile(r'^([01]\d|2[0-3]):[0-5]\d$')

_lock = threading.Lock()
_cache: Dict[str, Any] = {'mtime': None, 'events': [], 'allow': {}}

# (key, label) — every live intraday algo the blackout gates, in the order the modal lists them
GROUPS = [
    ('sc', '2nd 30s Candle'), ('tmf', '30-Min Fakeout'), ('cpr', 'CPR Logic'),
    ('st', 'Simple Trader'), ('ar1', '🏆 All-round #1'), ('bs1', '⭐ Best score #1'),
    ('straddle', 'ATM Straddle'), ('tg', 'Telegram calls'),
]
_GROUP_KEYS = {k for k, _ in GROUPS}


def group_of(who: str) -> Optional[str]:
    """The group of a caller's tag: 'SC', 'TMF X', 'CPR', 'Straddle', 'TgCall X', 'ST<n>'."""
    w = str(who or '').strip()
    head = w.split(' ')[0].upper()
    if head == 'SC':
        return 'sc'
    if head == 'TMF':
        return 'tmf'
    if head == 'CPR':
        return 'cpr'
    if head == 'STRADDLE':
        return 'straddle'
    if head.startswith('TGCALL'):
        return 'tg'
    m = re.match(r'^ST(\d+)$', head)
    if m:
        try:
            from trading_app.service.simple_trader_live_engine import SPECS
            pf = getattr(SPECS.get(int(m.group(1))), 'portfolio', '')
            return pf if pf in _GROUP_KEYS else 'st'
        except Exception:
            return 'st'
    return None


def _now() -> datetime:
    return datetime.now(_IST)


def _hhmm(v: Any, field: str) -> str:
    s = str(v or '').strip()
    if len(s) == 4 and s[1] == ':':
        s = '0' + s
    s = s[:5]
    if not _HHMM.match(s):
        raise ValueError(f'{field} must be HH:MM (24-hour), got {v!r}')
    return s


def normalise(ev: Dict[str, Any]) -> Dict[str, Any]:
    """A clean event, or ValueError saying what is wrong."""
    try:
        day = date.fromisoformat(str(ev.get('date') or '').strip()).isoformat()
    except ValueError:
        raise ValueError(f"date must be YYYY-MM-DD, got {ev.get('date')!r}")
    start = _hhmm(ev.get('start'), 'start')
    end = _hhmm(ev.get('end') or start, 'end')
    if end < start:
        raise ValueError(f'end {end} is before start {start}')
    try:
        resume = int(float(ev.get('resume_after', DEFAULT_RESUME_AFTER)))
    except (TypeError, ValueError):
        raise ValueError('resume_after must be a number of minutes')
    if not 0 <= resume <= 360:
        raise ValueError('resume_after must be 0-360 minutes')
    from_open = ev.get('from_open', True)
    if isinstance(from_open, str):
        from_open = from_open.strip().lower() not in ('0', 'false', 'no', 'off', '')
    return {
        'id': str(ev.get('id') or uuid.uuid4().hex[:10]),
        'date': day,
        'start': start,
        'end': end,
        'resume_after': resume,
        'from_open': bool(from_open),
        'label': (str(ev.get('label') or 'RBI policy').strip() or 'RBI policy')[:80],
    }


def window(ev: Dict[str, Any]) -> Dict[str, str]:
    """{'from': HH:MM, 'until': HH:MM} — entries are refused from ≤ now < until."""
    h, m = [int(x) for x in ev['end'].split(':')]
    until = datetime(2000, 1, 1, h, m) + timedelta(minutes=int(ev.get('resume_after') or 0))
    return {'from': OPEN if ev.get('from_open', True) else ev['start'],
            'until': until.strftime('%H:%M') if until.day == 1 else '23:59'}


def load() -> List[Dict[str, Any]]:
    """Every event, sorted by date then start. Re-read only when the file changes."""
    with _lock:
        try:
            mtime = os.path.getmtime(PATH)
        except OSError:
            _cache.update(mtime=None, events=[])
            return []
        if _cache['mtime'] == mtime:
            return list(_cache['events'])
        try:
            with open(PATH, 'r') as f:
                raw = json.load(f)
            events = []
            for ev in (raw.get('events') if isinstance(raw, dict) else raw) or []:
                try:
                    events.append(normalise(ev))
                except ValueError as e:
                    logger.error(f'[EventBlackout] bad event {ev!r} ignored: {e}')
            events.sort(key=lambda e: (e['date'], e['start']))
            allow = raw.get('allow') if isinstance(raw, dict) else None
            allow = {k: bool(v) for k, v in (allow or {}).items() if k in _GROUP_KEYS}
        except Exception as e:
            logger.error(f'[EventBlackout] {PATH} unreadable — no blackout applied: {e}')
            return list(_cache['events'])
        _cache.update(mtime=mtime, events=events, allow=allow)
        return list(events)


def allowed() -> Dict[str, bool]:
    """{group: True} for the groups that trade through event windows (every group listed)."""
    load()
    with _lock:
        a = dict(_cache.get('allow') or {})
    return {k: bool(a.get(k)) for k, _ in GROUPS}


def set_allow(changes: Dict[str, Any]) -> Dict[str, bool]:
    """Turn groups on/off ({group: bool}); unknown keys are refused. Saved with the events."""
    bad = [k for k in changes if k not in _GROUP_KEYS]
    if bad:
        raise ValueError(f'unknown algo group(s): {", ".join(bad)}')
    a = allowed()
    for k, v in changes.items():
        a[k] = v if isinstance(v, bool) else str(v).strip().lower() in ('1', 'true', 'yes', 'on')
    save(load(), allow=a)
    return allowed()


def save(events: List[Dict[str, Any]], allow: Optional[Dict[str, bool]] = None) -> List[Dict[str, Any]]:
    """Normalise, sort and write atomically (a reader sees the old file or the new one). The
    per-group ``allow`` switches are kept unless given."""
    clean = sorted((normalise(e) for e in events), key=lambda e: (e['date'], e['start']))
    if allow is None:
        allow = allowed()
    allow = {k: True for k, v in allow.items() if v and k in _GROUP_KEYS}
    d = os.path.dirname(PATH)
    fd, tmp = tempfile.mkstemp(dir=d, prefix='.event_blackouts.', suffix='.tmp')
    try:
        with os.fdopen(fd, 'w') as f:
            json.dump({'allow': allow, 'events': clean} if allow else {'events': clean}, f, indent=2)
            f.write('\n')
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, PATH)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    with _lock:
        _cache.update(mtime=None, events=[], allow={})
    return clean


def add(ev: Dict[str, Any]) -> Dict[str, Any]:
    new = normalise({k: v for k, v in ev.items() if k != 'id'})
    events = load()
    if any(e['date'] == new['date'] and e['start'] == new['start'] for e in events):
        raise ValueError(f"an event on {new['date']} at {new['start']} already exists")
    save(events + [new])
    return new


def remove(event_id: str) -> bool:
    events = load()
    keep = [e for e in events if e['id'] != event_id]
    if len(keep) == len(events):
        return False
    save(keep)
    return True


def active(now: Optional[datetime] = None, events: Optional[List[Dict[str, Any]]] = None) -> Optional[Dict[str, Any]]:
    """The event whose blackout covers ``now`` (IST), with its window, or None."""
    now = now or _now()
    if now.tzinfo is not None:
        now = now.astimezone(_IST)
    day, hm = now.date().isoformat(), now.strftime('%H:%M')
    for ev in (load() if events is None else events):
        if ev['date'] != day:
            continue
        w = window(ev)
        if w['from'] <= hm < w['until']:
            return dict(ev, **w)
    return None


def blocked(now: Optional[datetime] = None, who: str = '') -> Optional[str]:
    """The reason a new entry must not go out now, or None. Never raises."""
    try:
        ev = active(now)
    except Exception as e:
        logger.error(f'[EventBlackout] check failed — not blocking: {e}')
        return None
    if not ev:
        return None
    g = group_of(who)
    if g and allowed().get(g):
        if who:
            logger.info(f"[EventBlackout] {who}: {ev['label']} window, but {g} is allowed to trade — entering")
        return None
    reason = (f"{ev['label']} blackout ({ev['start']}-{ev['end']}) — no new entries until {ev['until']}")
    if who:
        logger.info(f'[EventBlackout] {who}: {reason}')
    return reason


def status(now: Optional[datetime] = None) -> Dict[str, Any]:
    """For the page: every event with its window, today's, and the one in force now."""
    now = now or _now()
    today = now.astimezone(_IST).date().isoformat() if now.tzinfo else now.date().isoformat()
    events = [dict(e, **window(e)) for e in load()]
    return {
        'events': events,
        'today': [e for e in events if e['date'] == today],
        'active': active(now),
        'upcoming': [e for e in events if e['date'] >= today],
        'default_resume_after': DEFAULT_RESUME_AFTER,
        'allow': allowed(),
        'groups': [{'key': k, 'label': l} for k, l in GROUPS],
    }
