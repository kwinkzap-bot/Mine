"""🏆 All symbols on /backtest's Renko SuperTrend: the best settings of every symbol in the list (2026-12-20).

Two kinds of result, one file a symbol under .cache/renko_scan/:
  est/   scripts/renko_scan.py, a separate process on the stored candles alone. No broker, no request: the option's P&L
         is ESTIMATED from the stock's points (`estimate`). Off the live app, and never in market hours.
  real/  the Renko board itself (api._rs_board), priced on the option's own candles: every Find Best Params the user
         runs saves its best rows here, and `💰 Get real prices` runs the board symbol after symbol, best estimates first,
         in market hours too.
The popup shows a symbol's real result when there is one, else the estimate. Up to TOP rows are kept; it shows its best 5, 10, 15 or 20
(`show`, by each row's `pick`).

Why not real prices for all: a stock needs ~300-900 of ICICI's 5,000 requests a day, shared with the live algos.
"""
import json
import os
import pickle
import signal
import subprocess
import sys
import tempfile
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from trading_app.app.utils.trading_calendar import is_trading_day

_HERE = os.path.dirname(os.path.abspath(__file__))
DIR = os.path.join(_HERE, '..', '.cache', 'renko_scan')
SCRIPT = os.path.join(_HERE, '..', '..', '..', 'scripts', 'renko_scan.py')
TOP = 20                            # rows kept a symbol
SHOW = (5, 10, 15, 20)              # the popup's Rows per symbol
FRESH_DAYS = 7                      # ▶ Scan skips a symbol scanned this recently
EST_EXIT = (25.0, 20.0, 3.0)        # the premium stop and profit lock an estimated row carries
# Real option points against the stock's, 360ONE / ABB / SBIN / RELIANCE (5,773 trades, 2020-26): correlation 0.82-0.88;
# at half the points the mean was 1.17 / 0.79 / 0.72 / 0.83 of the estimate, so 0.42 reads true on average.
EST_DELTA = 0.42


def in_market(now: Optional[datetime] = None) -> bool:
    """09:14-15:45 IST on a day the market is open (not weekends, not NSE holidays): the scan does not run, 💰 leaves Zerodha alone."""
    now = now or datetime.now(ZoneInfo('Asia/Kolkata'))
    return is_trading_day(now.date()) and 9 * 60 + 14 <= now.hour * 60 + now.minute < 15 * 60 + 45


def _days_to_expiry(day: date) -> int:
    """To the month's last Tuesday (Thursday before Sep 2025), as NSE's stock options; holidays are ignored."""
    for month in range(2):
        y, m = divmod(day.year * 12 + day.month - 1 + month, 12)
        last = (date(y + (m == 11), (m + 1) % 12 + 1, 1) - timedelta(days=1))
        want = 1 if (y, m + 1) >= (2025, 9) else 3
        expiry = last - timedelta(days=(last.weekday() - want) % 7)
        if expiry >= day:
            return (expiry - day).days
    return 0


def estimate(price: float, points: float, day: date, premium: Optional[float] = None) -> Tuple[float, float]:
    """(entry premium, option points) guessed from the stock's price and points: premium as the Combined — CPR Stack popup
    estimates it, P&L = EST_DELTA of the points, never worse than the 25 % premium stop."""
    prem = premium or price * 0.00534 * (_days_to_expiry(day) + 0.5) ** 0.5
    return prem, max(-EST_EXIT[0] / 100 * prem, EST_DELTA * points)


def best(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The TOP of `rows` (best first), each with its `pick`: 0 is the first to show. Different settings are picked before
    near-copies: rows that differ only in the exit, the trades a day or the brick start count as one until the others run out."""
    same = ('timeframe', 'brick', 'st_period', 'st_mult', 'entry_rule', 'direction', 'day_range', 'max_adx', 'fresh')
    seen, first, rest = set(), [], []
    for n, r in enumerate(rows):
        k = tuple(r.get(x) for x in same)
        (rest if k in seen else first).append(n)
        seen.add(k)
    return [{**rows[n], 'pick': p} for n, p in sorted((n, p) for p, n in enumerate((first + rest)[:TOP]))]


def _shown(d: Dict[str, Any], show: int) -> List[int]:
    """The places of the `show` best rows of a result. One saved before 2026-12-22 has 5 rows and no `pick`."""
    return [n for n, r in enumerate(d.get('rows') or []) if r.get('pick', n) < show]


# ── the files ─────────────────────────────────────────────────────────────────
def _path(*parts: str) -> str:
    return os.path.join(DIR, *parts)


def _read(path: str) -> Any:
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def write(path: str, data: Any) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f'{path}.{os.getpid()}.tmp'
    with open(tmp, 'w') as f:
        json.dump(data, f)
    os.replace(tmp, path)


def save(kind: str, symbol: str, data: Dict[str, Any], books: Optional[List[List[list]]] = None) -> None:
    """One symbol's result; a real one over a shorter range than the saved one is not kept. `books`: each row's trades
    (book_entry lists), for the popup's combined report."""
    if kind == 'real':
        old = _read(_path('real', f'{symbol}.json'))
        if old and old.get('rows') and str(data['asked']) > str(old['asked']):
            return
    at = datetime.now().isoformat(timespec='seconds')
    if books is not None:
        save_books(kind, symbol, at, books)
    write(_path(kind, f'{symbol}.json'), {**data, 'symbol': symbol, 'at': at})


def save_books(kind: str, symbol: str, at: str, books: List[List[list]]) -> None:
    """The trades of each row of the result saved at `at`, in their own file: the results are read on every poll, these are
    not. A trade: [entry, exit time, C | P, strike, entry premium, exit premium, reason (its place in `reasons`), gross ₹]."""
    why: Dict[str, int] = {}
    rows = [[[e[0], e[1][11:16], e[2][:1], e[3], e[4], e[5], why.setdefault(e[7], len(why)), e[8]] for e in b] for b in books]
    write(_path('books', kind, f'{symbol}.json'), {'at': at, 'reasons': list(why), 'rows': rows})


def books(symbols: List[str], show: int = TOP) -> Dict[str, Any]:
    """{symbol: the saved trades of the rows results(…, show) gives, or None when they are not those of the result on show}."""
    out = {}
    for s in symbols:
        real = _read(_path('real', f'{s}.json')) or {}
        kind = 'real' if real.get('rows') else 'est'
        res = real if kind == 'real' else _read(_path('est', f'{s}.json')) or {}
        got = _read(_path('books', kind, f'{s}.json'))
        out[s] = {**got, 'rows': [got['rows'][n] for n in _shown(res, show)]} if got and got['at'] == res.get('at') else None
    return out


def _all(kind: str) -> Dict[str, Dict[str, Any]]:
    try:
        names = [n[:-5] for n in os.listdir(_path(kind)) if n.endswith('.json')]
    except OSError:
        return {}
    got = {n: _kept(_path(kind, f'{n}.json')) for n in names}
    return {n: d for n, d in got.items() if d}


_seen: Dict[str, Tuple[int, Any]] = {}


def _kept(path: str) -> Any:
    """_read, once per version of the file: the open popup asks for 400 of them every few seconds. Never change what it returns."""
    try:
        stamp = os.stat(path).st_mtime_ns
    except OSError:
        return None
    if (_seen.get(path) or (None,))[0] != stamp:
        _seen[path] = (stamp, _read(path))
    return _seen[path][1]


def results(symbols: List[str], show: int = TOP) -> List[Dict[str, Any]]:
    """Every symbol of the list with its result: {symbol, real, rows: its `show` best, kept: how many are saved, pending: how many
    of those shown have prices to fetch …}; rows [] when it has none yet."""
    est, real = _all('est'), _all('real')
    out = []
    for s in symbols:
        kind = bool((real.get(s) or {}).get('rows'))
        d = (real if kind else est).get(s) or {}
        rows = [d['rows'][n] for n in _shown(d, show)]
        out.append({**d, 'rows': rows, 'kept': len(d.get('rows') or []), 'pending': sum((r.get('pending') or 0) > 0 for r in rows),
                    'symbol': s, 'real': kind})
    return out


def _fresh(d: Optional[Dict[str, Any]], start: str) -> bool:
    return bool(d) and d.get('asked') == start and d['at'][:10] > (date.today() - timedelta(days=FRESH_DAYS)).isoformat()


def _deep(d: Dict[str, Any]) -> bool:
    """Whether the search behind a result looked for TOP rows (`depth`); before 2026-12-22 it kept 5. A symbol may still have fewer."""
    return (d.get('depth') or 0) >= TOP


def shallow(symbols: List[str]) -> Dict[str, List[str]]:
    """The symbols whose result on show was searched for 5 rows only: {'real': …, 'est': …}. For 🔄 Recalculate, which goes
    away by itself once both are empty."""
    est, real = _all('est'), _all('real')
    out: Dict[str, List[str]] = {'real': [], 'est': []}
    for s in symbols:
        kind = 'real' if (real.get(s) or {}).get('rows') else 'est'
        d = (real if kind == 'real' else est).get(s) or {}
        if d.get('rows') and not _deep(d):
            out[kind].append(s)
    return out


# ── the estimate scan (another process) ───────────────────────────────────────
def scan_pid() -> Optional[int]:
    """The running scan's process, checked by its command line: a pid is reused."""
    pid = (_read(_path('scan.json')) or {}).get('pid')
    if not pid:
        return None
    try:
        cmd = subprocess.run(['ps', '-o', 'command=', '-p', str(int(pid))], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    return int(pid) if 'renko_scan.py' in cmd else None


def job(symbols: List[Tuple[str, int, Optional[float]]], start: str, end: str, base: Dict[str, str], lots: int,
        again: bool) -> Dict[str, Any]:
    """What the scan is to do, filed as job.json. `symbols`: (name, lot, premium or None = ATM). A symbol with real prices is
    left out, as the popup never shows its estimate; `again` takes every symbol."""
    est, real = ({}, {}) if again else (_all('est'), _all('real'))
    todo = [x for x in symbols if not ((real.get(x[0]) or {}).get('rows') or _fresh(est.get(x[0]), start) and _deep(est[x[0]]))]
    j = {'symbols': todo, 'start': start, 'end': end, 'base': base, 'lots': lots, 'at': datetime.now().isoformat(timespec='seconds')}
    write(_path('job.json'), j)
    return j


def start_scan(*args, **kw) -> int:
    """Start the scan; returns how many symbols it has to do."""
    if scan_pid():
        raise ValueError('The scan is already running')
    if in_market():
        raise ValueError('The scan runs outside market hours only (before 09:14 or after 15:45)')
    j = job(*args, **kw)
    if j['symbols']:
        with open(_path('scan.log'), 'w') as log:
            subprocess.Popen([sys.executable, os.path.abspath(SCRIPT)], stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                             start_new_session=True)       # a restart of the app does not end it
    return len(j['symbols'])


def stop_scan() -> bool:
    pid = scan_pid()
    if pid:
        os.kill(pid, signal.SIGTERM)
    return bool(pid)


def scan_status() -> Dict[str, Any]:
    j = _read(_path('job.json')) or {}
    est = _all('est')
    todo = [x[0] for x in j.get('symbols') or []]
    done = sum(1 for s in todo if (est.get(s) or {}).get('at', '') >= j['at'])
    return {'running': bool(scan_pid()), 'done': done, 'total': len(todo), 'left': _minutes_left(
        [j['at']] + [a for a in ((est.get(s) or {}).get('at', '') for s in todo) if a >= j['at']], len(todo) - done) if done >= 6 else None}


def _minutes_left(times: List[str], left: int) -> int:
    """From the pace so far. A gap over 15 minutes counts as 15: the computer was asleep, or the market open."""
    at = sorted(datetime.fromisoformat(t) for t in times)
    spent = sum(min(15.0, (b - a).total_seconds() / 60) for a, b in zip(at, at[1:]))
    return round(spent / (len(at) - 1) * left)


def walk_apart(walk: Dict[str, Any], progress) -> Tuple:
    """renko_supertrend_engine.board_walk(**walk) in a process of its own (scripts/renko_walk.py). `progress` may raise to end it."""
    with tempfile.TemporaryDirectory() as d:
        asked, answer = os.path.join(d, 'in'), os.path.join(d, 'out')
        with open(asked, 'wb') as f:
            pickle.dump(walk, f)
        with open(os.path.join(d, 'err'), 'w+') as err, subprocess.Popen(
                [sys.executable, os.path.join(os.path.dirname(os.path.abspath(SCRIPT)), 'renko_walk.py'), asked, answer],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=err, text=True) as p:
            try:
                for line in p.stdout:
                    done, total, unit = line.rstrip('\n').split(' ', 2)
                    progress(int(done), int(total), unit)
                code = p.wait()
            finally:
                p.kill()
            if code:
                err.seek(0)
                raise RuntimeError(f'the search failed: {err.read()[-300:]}')
        with open(answer, 'rb') as f:
            return pickle.load(f)


# ── the real-price queue's order and request count ───────────────────────────────────
def used_today() -> int:
    """ICICI requests 💰 has made today, for the popup to show: a count, not a limit (the user, 2026-12-21 and 22)."""
    d = _read(_path('budget.json')) or {}
    return int(d.get('used') or 0) if d.get('day') == date.today().isoformat() else 0


def spend(n: int) -> None:
    write(_path('budget.json'), {'day': date.today().isoformat(), 'used': used_today() + int(n)})


def real_order(symbols: List[str], indices: List[str], start: str) -> List[str]:
    """Symbols still without a finished real result. Those never run come first (indices, then best estimate first), then those
    with prices still to fetch or fewer than TOP rows searched for, fewest unfinished rows first: one slow symbol cannot hold the front of the queue every day."""
    est, real = _all('est'), _all('real')
    best = lambda s: max([r.get('score') or 0 for r in (est.get(s) or {}).get('rows') or []] or [-1e9])
    kept = {s: _fresh(real.get(s), start) and books([s])[s] is not None for s in symbols}     # no saved trades: run it again
    run = kept.get
    left = [s for s in symbols if not run(s) or real[s].get('pending') or not _deep(real[s])]
    return sorted(left, key=lambda s: (run(s), real[s]['pending'] if run(s) else 0, s not in indices, -best(s), s))
