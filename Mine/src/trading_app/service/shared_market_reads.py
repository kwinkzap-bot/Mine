"""One broker read for many algo threads that ask the same question at the same second.

The portfolio tabs (🏆 / ⭐ / 📈, and 🎓) run 105 threads on three indices. Each used to ask for itself, all in the
second after a candle closed, so they queued behind each other at the brokers and the orders went out 4-8 s
after the close the backtest books. On 2026-12-11 that was the whole of ⚖ Compare's ₹3,670 over 16 trades,
and Kite refused 228 option quotes ("Too many requests") between 14:09 and 14:30.

* ``SharedHistory``: 1-minute candles, one read per (feed, symbol, range).
* ``SharedKite``: last prices and option candles off one Kite session; quotes are one request a second at
  most, and that request refreshes every price the threads are watching.

Nothing here places an order, and an order never goes through it. Simple Trader 1-7 use only
``SharedKite``, and only while they hold a position (so their price can be watched every second near the stop).
"""
import threading
import time as _time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

_IST = timezone(timedelta(hours=5, minutes=30))

SHARED_SECS = 3.0          # a candle read that has the last closed minute serves everyone this long
# ...one that does not (the feed is a moment late) only the threads already waiting on it. Until 2026-12-11 it
# was kept the full 3 s, so every retry was handed the same short answer and no order could leave before ~:04.
MISS_SECS = 0.9
QUOTE_SECS = 1.0           # a last price is shared this long
QUOTE_STALE_SECS = 3.0     # if Kite refuses a read, a price no older than this still answers
WATCH_SECS = 12.0          # prices asked for in this long are refreshed together
_WATCH_MAX_ASK = 3         # a read of more keys than this is a strike ladder: not something being watched
_RETRY_SECS = 0.35

_LAST_MINUTE = 15 * 60 + 29


def _now() -> datetime:
    return datetime.now(_IST).replace(tzinfo=None)


def _minute(dt: datetime) -> datetime:
    return dt.replace(second=0, microsecond=0)


def _stamp(v: Any) -> Optional[datetime]:
    """A candle's 'date' (datetime, Timestamp or text) as naive IST wall clock."""
    try:
        d = v if isinstance(v, datetime) else datetime.fromisoformat(str(v))
        return d.replace(tzinfo=None)
    except (TypeError, ValueError):
        return None


class _Locks:
    """One lock per key, so readers of different things do not wait on each other."""

    def __init__(self):
        self._all: Dict[Any, threading.Lock] = {}
        self._guard = threading.Lock()

    def of(self, key) -> threading.Lock:
        with self._guard:
            if len(self._all) > 2000:                     # keys carry the minute: let go of the idle ones
                self._all = {k: lk for k, lk in self._all.items() if lk.locked()}
            return self._all.setdefault(key, threading.Lock())


class SharedHistory:
    """A candle adapter whose ``historical_data`` is shared by every thread asking the same range."""
    _cache: Dict[Any, Any] = {}
    _locks = _Locks()

    def __init__(self, adapter):
        self._a = adapter

    def __getattr__(self, k):
        return getattr(self._a, k)

    def _feed(self):
        """Who answers: the algo's own provider chain, so two algos on different feeds never share."""
        ctx, user = getattr(self._a, '__dict__', {}).get('context'), getattr(self._a, '__dict__', {}).get('user')
        if ctx is None:
            return type(self._a).__name__
        from trading_app.service.multichart_service import algo_chain
        return (type(self._a).__name__, tuple(algo_chain(user, ctx)))

    @staticmethod
    def _complete(rows, began: datetime, to_date) -> bool:
        """Does this read, begun at `began`, hold the last minute that had closed by then?"""
        if str(to_date)[:10] != began.date().isoformat():
            return True                                   # a range of settled days
        want = _minute(began) - timedelta(minutes=1)
        if want.hour * 60 + want.minute > _LAST_MINUTE:
            want = want.replace(hour=_LAST_MINUTE // 60, minute=_LAST_MINUTE % 60)
        last = _stamp(rows[-1].get('date'))
        return last is not None and last >= want

    def _usable(self, hit) -> bool:
        at, began, rows, complete = hit
        # A read begun in an earlier minute may hold that minute half-formed: never served as a closed one.
        if _minute(began) != _minute(_now()):
            return False
        return _time.monotonic() - at < (SHARED_SECS if complete else MISS_SECS)

    def historical_data(self, *args, **kw):
        key = (self._feed(), args, tuple(sorted(kw.items())))
        with self._locks.of(key):
            hit = self._cache.get(key)
            if hit and self._usable(hit):
                return hit[2]
            began = _now()
            rows = self._a.historical_data(*args, **kw)
            if rows:
                if len(self._cache) > 200:
                    self._cache.clear()
                to_date = args[2] if len(args) > 2 else kw.get('to_date')
                self._cache[key] = (_time.monotonic(), began, rows, self._complete(rows, began, to_date))
            return rows


class _Book:
    """What one Kite login has been asked and has answered."""

    def __init__(self, kite):
        self.kite = kite                                  # one client, so its connection is kept open
        self.lock = threading.Lock()
        self.px: Dict[str, Any] = {}                      # key → (monotonic, entry or None)
        self.watch: Dict[str, float] = {}
        self.hist: Dict[Any, Any] = {}
        self.hist_locks = _Locks()


class SharedKite:
    """A Kite session whose ``ltp`` and ``historical_data`` are shared. Everything else is the session's own."""
    _books: Dict[Any, _Book] = {}
    _guard = threading.Lock()

    def __init__(self, book: _Book):
        self._book = book

    @classmethod
    def of(cls, kite) -> 'SharedKite':
        token = getattr(kite, 'access_token', None) or id(kite)
        with cls._guard:
            book = cls._books.get(token)
            if book is None:
                if len(cls._books) > 8:                   # yesterday's logins
                    cls._books.clear()
                book = cls._books[token] = _Book(kite)
        return cls(book)

    def __getattr__(self, k):
        return getattr(self._book.kite, k)

    def _held(self, keys: List[str], secs: float) -> Optional[Dict[str, Any]]:
        """Every key's answer if all were read within `secs`, else None."""
        now, out = _time.monotonic(), {}
        for k in keys:
            hit = self._book.px.get(k)
            if hit is None or now - hit[0] >= secs:
                return None
            if hit[1] is not None:
                out[k] = hit[1]
        return out

    def ltp(self, *instruments) -> Dict[str, Any]:
        keys = list(instruments[0]) if instruments and isinstance(instruments[0], (list, tuple)) else list(instruments)
        if not keys:
            return {}
        got = self._held(keys, QUOTE_SECS)
        if got is not None:
            return got
        b = self._book
        with b.lock:
            got = self._held(keys, QUOTE_SECS)            # read by another thread while this one waited
            if got is not None:
                return got
            now = _time.monotonic()
            if len(keys) <= _WATCH_MAX_ASK:
                b.watch.update((k, now) for k in keys)
            b.watch = {k: at for k, at in b.watch.items() if now - at < WATCH_SECS}
            ask = sorted(set(keys) | set(b.watch))
            try:
                res = self._read(ask)
            except Exception:
                old = self._held(keys, QUOTE_STALE_SECS)
                if old:
                    return old
                raise
            at = _time.monotonic()
            if len(b.px) > 3000:
                b.px.clear()
            for k in ask:
                b.px[k] = (at, res.get(k))
            return {k: res[k] for k in keys if k in res}

    def _read(self, ask: List[str]) -> Dict[str, Any]:
        try:
            return self._book.kite.ltp(ask) or {}
        except Exception as e:
            if 'too many requests' not in str(e).lower():
                raise
        _time.sleep(_RETRY_SECS)
        return self._book.kite.ltp(ask) or {}

    def historical_data(self, instrument_token, from_date, to_date, interval, *a, **kw):
        """Shared per contract and minute asked up to, so a candle still forming is never served as closed."""
        b = self._book
        key = (instrument_token, str(from_date), str(to_date)[:16], interval, a, tuple(sorted(kw.items())))
        with b.hist_locks.of(key):
            hit = b.hist.get(key)
            if hit and _time.monotonic() - hit[0] < SHARED_SECS:
                return hit[1]
            rows = b.kite.historical_data(instrument_token, from_date, to_date, interval, *a, **kw)
            if rows:
                if len(b.hist) > 400:
                    b.hist.clear()
                b.hist[key] = (_time.monotonic(), rows)
            return rows


def own_book(kite) -> SharedKite:
    """The same one-second memory for one caller alone: it never waits behind another algo's read."""
    return SharedKite(_Book(kite))


__all__ = ['SharedHistory', 'SharedKite', 'own_book']
