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
_cache: Dict[str, Any] = {'mtime': None, 'events': []}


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
        except Exception as e:
            logger.error(f'[EventBlackout] {PATH} unreadable — no blackout applied: {e}')
            return list(_cache['events'])
        _cache.update(mtime=mtime, events=events)
        return list(events)


def save(events: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Normalise, sort and write atomically (a reader sees the old file or the new one)."""
    clean = sorted((normalise(e) for e in events), key=lambda e: (e['date'], e['start']))
    d = os.path.dirname(PATH)
    fd, tmp = tempfile.mkstemp(dir=d, prefix='.event_blackouts.', suffix='.tmp')
    try:
        with os.fdopen(fd, 'w') as f:
            json.dump({'events': clean}, f, indent=2)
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
        _cache.update(mtime=None, events=[])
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
    }
