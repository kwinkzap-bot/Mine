"""Zerodha's live price stream, WATCH ONLY: would it give the live algos the same candles, and sooner?

Nothing here can reach an order, and no algo reads anything from here (a test holds both). One daemon thread,
started with the app:

* 09:00-15:31 on a trading day it keeps its own Kite socket on NIFTY, BANKNIFTY, SENSEX and the front NIFTY
  future, builds 1-minute candles from the ticks and appends each finished one to
  ``data/kite_stream/<date>.jsonl`` with the seconds after its close at which it was known to be complete.
* after 15:50 it runs every chassis strategy's OWN engine twice on that day, once on the candles live reads
  (Fyers first) and once with the stream's candles in their place, and writes ``report_<date>.json``.

``KITE_STREAM_WATCH=false`` turns it off, read every few seconds. Read the reports with
``scripts/stream_watch_report.py``.
"""
import json
import os
import threading
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from statistics import median
from typing import Any, Dict, List, Optional, Tuple

from trading_app.app.utils.logger import logger
from trading_app.service.kite_ticker_feed import KiteTickerFeed

DIR = Path(__file__).resolve().parents[1] / 'data' / 'kite_stream'
INDEX_TOKENS = {'NIFTY': 256265, 'BANKNIFTY': 260105, 'SENSEX': 265}
FUT = 'NIFTY-FUT'
OPEN, STOP, REPORT_AT = '09:00', '15:31', '15:50'
GAP_SECS = 10.0          # no tick for this long inside a minute: its high / low cannot be trusted
BAD_TOKEN_RETRY = 300.0  # the morning's login has not happened yet: ask again this much later


# ── candles out of ticks ─────────────────────────────────────────────────
class MinuteBuilder:
    """One instrument's 1-minute candles. `add` returns the candle the tick has just completed, else None."""

    def __init__(self, symbol: str):
        self.symbol = symbol
        self.cur: Optional[Dict[str, Any]] = None
        self._hi = self._lo = None      # the session's high / low as of the previous tick

    def add(self, price: float, ts: datetime, arrived: datetime, hi=None, lo=None) -> Optional[Dict[str, Any]]:
        if not price or price <= 0 or ts.date() != arrived.date():
            return None                 # the snapshot sent on connecting can carry yesterday's last price
        minute = ts.replace(second=0, microsecond=0)
        c, done = self.cur, None
        if c is not None and minute < c['t']:
            return None                 # a late tick of a minute already closed
        if c is None or minute > c['t']:
            done = self.close(arrived)
            c = self.cur = {'t': minute, 'o': price, 'h': price, 'l': price, 'c': price, 'n': 0,
                            'last': arrived, 'partial': ts.second > GAP_SECS}
        # A new session high / low happened since the previous tick, maybe between two ticks: the candle must have it.
        if c['n'] and hi and self._hi and hi > self._hi:
            c['h'] = max(c['h'], hi)
        if c['n'] and lo and self._lo and lo < self._lo:
            c['l'] = min(c['l'], lo)
        self._hi, self._lo = hi or self._hi, lo or self._lo
        if (arrived - c['last']).total_seconds() > GAP_SECS:
            c['partial'] = True
        c.update(h=max(c['h'], price), l=min(c['l'], price), c=price, n=c['n'] + 1, last=arrived)
        return done

    def close(self, at: datetime, ready: bool = True) -> Optional[Dict[str, Any]]:
        """End the candle being built. `ready=False`: no later tick proved it complete (the socket was stopped)."""
        c, self.cur = self.cur, None
        if c is None:
            return None
        end = c['t'] + timedelta(minutes=1)
        partial = c['partial'] or (min(at, end) - c['last']).total_seconds() > GAP_SECS
        return {'s': self.symbol, 't': c['t'].strftime('%H:%M'), 'o': c['o'], 'h': c['h'], 'l': c['l'], 'c': c['c'],
                'n': c['n'], 'ready': round((at - end).total_seconds(), 2) if ready else None, 'partial': bool(partial)}


class WatchFeed(KiteTickerFeed):
    """The app's Kite socket class in FULL mode (its ticks carry the exchange's time), writing candles."""

    def __init__(self, api_key, access_token, tokens: Dict[str, int], ticker_factory=None):
        super().__init__(api_key, access_token, ticker_factory)
        self.refused = False
        self.last_tick = time.monotonic()
        self._names = {int(t): s for s, t in tokens.items()}
        self._subscribed = set(self._names)
        self._builders = {t: MinuteBuilder(s) for t, s in self._names.items()}

    @staticmethod
    def _on_reactor(fn) -> None:
        """Twisted is not thread-safe: once its loop runs, a new connection is made on its own thread."""
        from twisted.internet import reactor
        if reactor.running:
            reactor.callFromThread(fn)
        else:
            fn()

    def start(self) -> None:
        if self._factory is not None:
            return super().start()
        self._on_reactor(super().start)

    def stop(self) -> None:
        ticker = self._ticker
        if self._factory is not None or ticker is None:
            super().stop()
        else:
            self._on_reactor(super().stop)
        now = datetime.now()
        for b in self._builders.values():
            if b.cur and now >= b.cur['t'] + timedelta(minutes=1):
                write_minute(b.close(now, ready=False), now.date())

    @staticmethod
    def _subscribe(ws, tokens) -> None:
        ws.subscribe(list(tokens))
        ws.set_mode(ws.MODE_FULL, list(tokens))

    def _on_close(self, _ws, code=None, reason=None):
        super()._on_close(_ws, code, reason)
        self.refused = self.refused or 'upgrade failed (40' in str(reason)

    def _on_error(self, _ws, code=None, reason=None):
        super()._on_error(_ws, code, reason)
        self.refused = self.refused or 'upgrade failed (40' in str(reason)

    def _on_ticks(self, _ws, ticks):
        arrived = datetime.now()
        self.last_tick = time.monotonic()
        for t in ticks or ():
            try:
                b = self._builders.get(int(t.get('instrument_token') or 0))
                # a future's candle goes by its last TRADE, an index's by the exchange's own stamp
                ts = t.get('last_trade_time') or t.get('exchange_timestamp')
                if b is None or not isinstance(ts, datetime):
                    continue
                ohlc = t.get('ohlc') or {}
                done = b.add(float(t.get('last_price') or 0), ts, arrived, ohlc.get('high'), ohlc.get('low'))
                if done:
                    write_minute(done, arrived.date())
            except Exception as e:          # an exception here would close the socket
                logger.warning(f'[StreamWatch] tick skipped: {e}')


# ── the day's file ───────────────────────────────────────────────────────
def _path(day: date) -> Path:
    return DIR / f'{day.isoformat()}.jsonl'


def write_minute(row: Optional[Dict[str, Any]], day: date) -> None:
    if not row or not '09:15' <= row['t'] < '15:30':
        return
    DIR.mkdir(parents=True, exist_ok=True)
    with open(_path(day), 'a') as f:
        f.write(json.dumps(row) + '\n')


def read_minutes(day: date) -> Dict[str, Dict[str, Dict[str, Any]]]:
    """{symbol: {'HH:MM': row}}. A minute cut by a restart is there twice: the whole one wins, else it is partial."""
    out: Dict[str, Dict[str, Dict[str, Any]]] = {}
    try:
        lines = _path(day).read_text().splitlines()
    except FileNotFoundError:
        return out
    for line in lines:
        try:
            r = json.loads(line)
        except ValueError:
            continue
        have = out.setdefault(r['s'], {})
        if r['t'] not in have or (have[r['t']]['partial'] and not r['partial']):
            have[r['t']] = r
    return out


# ── the evening comparison ───────────────────────────────────────────────
def stream_frame(ref, rows: Dict[str, Dict[str, Any]], day: date) -> Tuple[Any, int]:
    """`ref` (the 1-minute frame live reads, run-in included) with `day`'s minutes replaced by the stream's whole
    ones, and how many were replaced. A minute the stream missed or only half saw keeps the reference's."""
    out, n = ref.copy(), 0
    for ts in out.index[out.index.strftime('%Y-%m-%d') == day.isoformat()]:
        r = rows.get(ts.strftime('%H:%M'))
        if r and not r['partial']:
            out.loc[ts, ['open', 'high', 'low', 'close']] = [r['o'], r['h'], r['l'], r['c']]
            n += 1
    return out, n


def candle_gaps(ref, rows: Dict[str, Dict[str, Any]], day: date) -> Dict[str, Any]:
    """How far the stream's candles are from the ones live reads, in points, and when they were ready."""
    today = ref[ref.index.strftime('%Y-%m-%d') == day.isoformat()]
    diffs: Dict[str, List[float]] = {k: [] for k in ('open', 'high', 'low', 'close')}
    whole = 0
    for ts, r in today.iterrows():
        s = rows.get(ts.strftime('%H:%M'))
        if not s or s['partial']:
            continue
        whole += 1
        for k in diffs:
            diffs[k].append(abs(float(r[k]) - float(s[k[0]])))
    ready = sorted(s['ready'] for s in rows.values() if s.get('ready') is not None and not s['partial'])
    return {'minutes': len(today), 'stream': whole,
            'diff': {k: {'median': round(median(v), 2), 'max': round(max(v), 2)} for k, v in diffs.items() if v},
            'ready': {'median': round(median(ready), 2), 'p90': round(ready[int(0.9 * (len(ready) - 1))], 2),
                      'max': ready[-1]} if ready else None}


def _sig(t: Dict[str, Any]) -> Dict[str, Any]:
    return {'side': t.get('type'), 'in': str(t['entry_time'])[11:16], 'out': str(t.get('exit_time') or '')[11:16]}


def pair(a: List[Dict[str, Any]], b: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Each trade on live's candles (`fyers`) beside the same side's nearest one on the stream's, within 15 minutes."""
    def m(s):
        return int(s[:2]) * 60 + int(s[3:])
    left, rows = [_sig(t) for t in b], []
    for x in (_sig(t) for t in a):
        near = [y for y in left if y['side'] == x['side'] and abs(m(y['in']) - m(x['in'])) <= 15]
        y = min(near, key=lambda y: abs(m(y['in']) - m(x['in']))) if near else None
        if y:
            left.remove(y)
        rows.append({'fyers': x, 'stream': y, 'status': 'same' if x == y else 'missing' if y is None else
                     'entry differs' if x['in'] != y['in'] else 'exit differs'})
    return rows + [{'fyers': None, 'stream': y, 'status': 'extra'} for y in left]


def _frame(rows, day: date):
    """Candle rows as the algos clean them: naive IST, one per minute, 09:15-15:29, no closing-minute junk."""
    import pandas as pd
    m = pd.DataFrame(rows)
    m['date'] = pd.to_datetime(m['date'])
    m = m.set_index('date').sort_index()
    if getattr(m.index, 'tz', None) is not None:
        m.index = m.index.tz_localize(None)
    m = m[~m.index.duplicated(keep='last')]
    mins = m.index.hour * 60 + m.index.minute
    m = m[(mins >= 555) & (mins < 930) & (m.index < pd.Timestamp(day) + pd.Timedelta(days=1))]
    late = (m.index.hour * 60 + m.index.minute) >= 915
    m = m[~(late & ((m['high'] - m['low']) > 0.003 * m['close']))]
    if 'volume' not in m.columns:
        m['volume'] = 0
    return m[['open', 'high', 'low', 'close', 'volume']].astype(float)


def _reference(spec, s, day: date, user: str):
    """The 1-minute candles `spec` decides on (its own broker order and run-in), read in the charts' Fyers lane."""
    from trading_app.algo.st_bb_rsi import st_bb_rsi_algo as base
    from trading_app.service import multichart_service as mc
    from trading_app.service.fyers_data_service import PRIORITY_CHART
    adapter = mc.algo_provider(f'algo_st{spec.n}', user)
    sym = mc.future_symbol(adapter, spec.symbol) if spec.data == 'fut' else mc.resolve_symbol(spec.symbol)
    days = base._PRIOR_DAYS
    if spec.kind == 'hs':
        from trading_app.service import hull_suite_live_engine as hsl
        days = hsl.warmup_days(s, spec.bar)
    elif spec.group == 'stf':
        from trading_app.service.simple_trader_live_engine import STF_WARMUP_DAYS as days
    rows = adapter.historical_data(sym, (day - timedelta(days=days)).isoformat(), day.isoformat(), 'minute',
                                   priority=PRIORITY_CHART) if sym else None
    return _frame(rows, day) if rows else None


def _live_delays(algo_dir: Path, day: date) -> Dict[int, List[Dict[str, float]]]:
    """{spec: [{'decided', 'bought'}]} in seconds after the candle's close, from each algo's own log of that day."""
    import re
    out: Dict[int, List[Dict[str, float]]] = {}
    for f in algo_dir.glob('simple_trader_*_state.json'):
        try:
            d = json.loads(f.read_text())
            if (d.get('day') or {}).get('date') != day.isoformat():
                continue
            for line in d.get('log') or []:
                got = re.search(r'bought ([\d.]+) s after .* \(decided at ([\d.]+) s', line.get('text', ''))
                if got:
                    out.setdefault(int(f.name.split('_')[2]), []).append(
                        {'decided': float(got.group(2)), 'bought': float(got.group(1))})
        except Exception:
            continue
    return out


def report(day: date, user: str = 'Mine', reference=_reference) -> Optional[Dict[str, Any]]:
    """Every strategy's trades of `day` on live's candles and on the stream's. None when nothing was recorded."""
    from trading_app.algo.simple_trader import simple_trader_algo as sta
    from trading_app.app.routes.api import _sbr_bars
    from trading_app.service import live_vs_backtest as lvb
    rec = read_minutes(day)
    if not rec:
        return None
    iso, refs, done = day.isoformat(), {}, {}
    candles, strategies, errors = {}, [], []
    for n, p in sorted(sta.PROFILES.items()):
        spec = p.spec
        name = FUT if spec.data == 'fut' else spec.symbol
        try:
            s = sta.settings(user, p)
            # A portfolio copy of a strategy already run decides the same: once is enough.
            key = json.dumps([spec.kind, name, spec.bar, spec.entry_start, spec.fixed,
                              {k: v for k, v in s.items() if k not in ('spec', 'mode', 'enabled')}], sort_keys=True, default=str)
            if key in done:
                done[key]['also'].append(n)
                continue
            rk = (name, spec.kind == 'hs', spec.group == 'stf')
            if rk not in refs:
                refs[rk] = reference(spec, s, day, user)
            ref = refs[rk]
            if ref is None or not (ref.index.strftime('%Y-%m-%d') == iso).any() or name not in rec:
                raise LookupError(f'no {"live" if name in rec else "stream"} candles for {name}')
            if name not in candles:
                candles[name] = candle_gaps(ref, rec[name], day)
            st, _n = stream_frame(ref, rec[name], day)
            trades = [lvb.backtest_simple(spec, s, m, _sbr_bars(m, f'{spec.bar}minute', iso)[0], iso, price=False)['trades']
                      for m in (ref, st)]
            row = {'n': n, 'also': [], 'title': p.label, 'rows': pair(*trades)}
            strategies.append(row)
            done[key] = row
        except Exception as e:
            errors.append(f'{n}: {e}')
    delays = _live_delays(Path(sta.__file__).resolve().parent, day)
    every = [d for v in delays.values() for d in v]
    count: Dict[str, int] = {}
    for x in strategies:
        for r in x['rows']:
            count[r['status']] = count.get(r['status'], 0) + 1
    return {'date': iso, 'made': datetime.now().isoformat(timespec='seconds'), 'candles': candles, 'signals': count,
            'strategies': strategies, 'errors': errors,
            'live': {'entries': len(every), 'decided': round(median(d['decided'] for d in every), 2),
                     'bought': round(median(d['bought'] for d in every), 2)} if every else None}


def report_path(day: date) -> Path:
    return DIR / f'report_{day.isoformat()}.json'


def save_report(day: date, user: str = 'Mine') -> Optional[Dict[str, Any]]:
    r = report(day, user)
    if r:
        tmp = report_path(day).with_suffix('.tmp')
        tmp.write_text(json.dumps(r, indent=1))
        os.replace(tmp, report_path(day))
        logger.info('[StreamWatch] ' + headline(r))
    return r


def headline(r: Dict[str, Any]) -> str:
    n = sum(r['signals'].values())
    ready = [c['ready']['median'] for c in r['candles'].values() if c.get('ready')]
    got = ', '.join(f"{k} {c['stream']}/{c['minutes']}" for k, c in r['candles'].items())
    return (f"{r['date']}: {r['signals'].get('same', 0)} of {n} trades the same; candles {got}; "
            f"ready {max(ready) if ready else '?'} s after the close, live decided at {(r['live'] or {}).get('decided', '?')} s"
            + (f"; {len(r['errors'])} strategies not compared" if r['errors'] else ''))


# ── the thread ───────────────────────────────────────────────────────────
_thread: Optional[threading.Thread] = None
_thread_lock = threading.Lock()


def enabled(user: str = 'Mine') -> bool:
    from trading_app.app.utils.user_env import UserEnvManager
    v = str(UserEnvManager.get_user_var(user, 'KITE_STREAM_WATCH', '') or '').split('#', 1)[0].strip().lower()
    return v not in ('0', 'false', 'no', 'off')


def _tokens(kite) -> Dict[str, int]:
    out = dict(INDEX_TOKENS)
    try:
        from trading_app.service.kite_order_services import KiteService
        svc, today = KiteService(kite_instance=kite), date.today()
        futs = []
        for o in svc.get_nfo_instruments('NIFTY'):
            exp = o.get('expiry')
            exp = exp.date() if isinstance(exp, datetime) else exp
            if o.get('instrument_type') == 'FUT' and o.get('instrument_token') and exp and exp >= today:
                futs.append((exp, int(o['instrument_token'])))
        if futs:
            out[FUT] = min(futs)[1]
    except Exception as e:
        logger.warning(f'[StreamWatch] NIFTY future not found, watching the indices only: {e}')
    return out


class Watcher:
    """One step every few seconds: the socket up in the session, the comparison once after it."""

    def __init__(self, user: str = 'Mine', feed_cls=WatchFeed):
        self.user, self.feed_cls = user, feed_cls
        self.feed: Optional[WatchFeed] = None
        self._key = None                        # the access token the socket is on
        self._bad: Tuple[Any, float] = (None, 0.0)
        self._tried: Optional[date] = None

    def stop(self) -> None:
        feed, self.feed = self.feed, None
        if feed is not None:
            feed.stop()

    def step(self, now: datetime) -> None:
        from trading_app.app.utils.trading_calendar import is_trading_day
        hhmm = now.strftime('%H:%M')
        if not enabled(self.user) or not is_trading_day(now.date()) or not OPEN <= hhmm < STOP:
            self.stop()
            if (enabled(self.user) and hhmm >= REPORT_AT and self._tried != now.date()
                    and _path(now.date()).exists() and not report_path(now.date()).exists()):
                self._tried = now.date()
                save_report(now.date(), self.user)
            return
        from trading_app.service.provider_logic import get_kite
        kite = get_kite(user=self.user, instance=1)
        key = getattr(kite, 'access_token', None)
        if self.feed is not None:
            if self.feed.refused:               # yesterday's login: Kite answers 403 until today's
                logger.info('[StreamWatch] Zerodha refused the stream (not logged in today?), trying again later')
                self._bad = (self._key, time.monotonic())
                self.stop()
            elif key != self._key or (hhmm >= '09:16' and time.monotonic() - self.feed.last_tick > 120):
                self.stop()                     # a new login, or a socket that went quiet
        if self.feed is None and key and not (key == self._bad[0] and time.monotonic() - self._bad[1] < BAD_TOKEN_RETRY):
            self._key = key
            self.feed = self.feed_cls(kite.api_key, key, _tokens(kite))
            self.feed.start()
            logger.info(f'[StreamWatch] watching {", ".join(self.feed._names.values())} (no order is sent from here)')


def _loop(user: str) -> None:
    w = Watcher(user)
    while True:
        try:
            w.step(datetime.now())
        except Exception as e:
            logger.warning(f'[StreamWatch] {e}')
        time.sleep(5)


def start(user: str = 'Mine') -> None:
    """Called once when the app starts; a second call does nothing."""
    global _thread
    with _thread_lock:
        if _thread is None or not _thread.is_alive():
            _thread = threading.Thread(target=_loop, args=(user,), name='kite-stream-watch', daemon=True)
            _thread.start()
