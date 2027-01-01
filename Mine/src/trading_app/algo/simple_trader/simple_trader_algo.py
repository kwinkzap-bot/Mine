"""Simple Trader (specs 168-175 since 2026-12-31; 1-7, which the notes below name, are retired) and the 🏆 / ⭐ / 📈 tabs:
the Backtest page's strategies as live index-options algos, one thread per strategy.

Each strategy is its own tab, thread, state and history files, Live/Paper toggle and flags:
``ST<n>_*`` settings and ``BROKER_N_ST<n>_ACTIVE`` / ``BROKER_N_ST<n>_LOTS`` per account (n = 1-7).
The rules, indicator numbers, candles, premium and stop-loss of each are the Backtest form's
(``service/simple_trader_live_engine.SPECS``); ``signals()`` is the backtest engine's own.

This is ``algo/st_bb_rsi`` with three differences, all of them what the backtest does and
the ST + BB + RSI tab does not:

* **A premium stop-loss and trailing stop.** The leg is stopped ``ST<n>_SL_PCT`` % under its
  fill and trails up ``ST<n>_TSL_Y`` % of entry for every ``ST<n>_TSL_X`` % the premium rises
  (``simple_trader_live_engine.stop_level``). As in the backtest, "entry" is the close of the
  option's minute BEFORE the entry minute and the stop is walked on its 1-minute candles (Kite,
  every 20 s) as well as on the polls — since 2026-11-02, when the fill and 5 s polls missed a
  trail step the backtest took. Live, an SL-M for the initial stop rests at the
  broker (the floor if this app is down) at that SAME level, never one measured from the fill
  (``_backstop_trigger``, ``_align_backstop``); the trail is watched here every poll and exits
  at market. After a stop the next candle that still signals re-enters, up to ``ST<n>_MAX_TRADES``.
* **Other candles.** 3- or 5-minute bars of the index (SENSEX for 6-7) or of the NIFTY FUTURE
  (4-5, as the backtest reads "Fields: Future").
* **Other exits.** SuperTrend against the trade (1, 3-7) or RSI back across 45 (2).

Everything about real money is the ST + BB + RSI algo's: paper by default (``ST<n>_MODE``,
read at each entry), zerodha/fyers only, an account without ``BROKER_N_ST<n>_LOTS`` is refused,
the books are the broker's fills. Paper day 1 of every strategy is the proof of the path.
"""

import json
import os
import threading
import time as _time
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional

import pandas as pd

from trading_app.algo.st_bb_rsi import st_bb_rsi_algo as base
from trading_app.algo.st_bb_rsi.st_bb_rsi_algo import (   # noqa: F401 — the route layer calls these by name
    StBbRsiAlgo, accounts, get_instance, load_history, mode, paper_lots, _flag, _hhmm, _now, _num, _uvar)
from trading_app.app.utils.logger import logger
from trading_app.service import simple_trader_live_engine as sim
from trading_app.service.shared_market_reads import SharedHistory, SharedKite, _Locks, own_book
from trading_app.service import hull_suite_live_engine as hsl
from trading_app.service import st_touch_break_live_engine as tb
from trading_app.service import triple_supertrend_live_engine as tsl

_DIR = os.path.dirname(__file__)
_NEAR_PCT = 0.1                    # ST Touch Break: within this % of the touch-stop line the index is polled every second
# ...and within this % of an open trade's premium stop so is the option. On stored 1-second prices (14,554 stops hit,
# 2024-26) the price read on the 5 s poll was 0.81 % past the stop on average, 0.48 % with this; 5 % or 8 % adds nothing.
_PREMIUM_NEAR_PCT = 3.0
_LADDER_MARGIN = 5                 # strikes quoted past the ladder on each side: the signal's close is not the index now
_MINUTE_TRIES = 10                # ST Touch Break: polls spent waiting for a closed minute the feed has not served yet
_OPTION_MINUTES_SECS = 20        # how often an open trade re-reads its option's 1-minute candles
_BACKSTOP_TRIES = 3               # moves of the resting SL-M onto the backtest's stop before it alerts and leaves it
# The intrabar kinds that arm a level and read every closed minute while it waits / a trade is open:
# Hull Suite (16-18) and 3 SuperTrend Touch (54-60). Same hooks, each its own engine module.
_INTRA = {'hs': hsl, 'tst': tsl}
_OPEN_RETRY_SECS = 3               # 3 SuperTrend: between two reads of a forming candle's open


_warmed: Dict[Any, Any] = {}
_warm_lock, _warm_run = threading.Lock(), threading.Lock()


def _warm(algo) -> None:
    """What an order needs and the first one of the day would otherwise download while it waits (the contract
    list, the strike step, the lot size), read once per index and day, off the algo's thread."""
    key, today = (algo.username, algo.p.symbol), _now().date()
    with _warm_lock:
        if _warmed.get(key) == today:
            return
        _warmed[key] = today

    def run():
        with _warm_run:                             # one download, not one per index
            try:
                from trading_app.app.routes.api import resolve_standard_lot
                from trading_app.service.kite_order_services import KiteService
                kite = base.StBbRsiAlgo._kite(algo)
                if kite:
                    KiteService(kite_instance=kite)
                algo._chain_step()
                resolve_standard_lot(algo.p.symbol)
            except Exception as e:
                logger.info(f'[{algo.p.tag}] warm-up skipped: {e}')
    threading.Thread(target=run, daemon=True, name='StWarm').start()


def _minute_before(hhmm) -> Optional[str]:
    """'09:20' → '09:19': the minute whose close the backtest takes as the entry premium."""
    try:
        return (datetime.strptime(str(hhmm)[:5], '%H:%M') - timedelta(minutes=1)).strftime('%H:%M')
    except (TypeError, ValueError):
        return None


# ── at most N trades open on a tab (sim.MAX_OPEN; ALGO_<KEY>_MAX_OPEN overrides) ───────────────────────────────────────
# The eight Simple Trader rows were chosen as one book that never holds more than 3 trades. A signal that finds the places
# taken buys nothing, but its strategy goes on as in the backtest: the trade is followed on paper (`skipped`), so the
# strategy stays busy until it would have ended, counts it, and is done for the day if it would have won. It never reaches a
# broker, a P&L figure, the trade history or an alert.
_slot_lock = threading.Lock()


def max_open(username, spec: sim.Spec) -> int:
    dflt = sim.MAX_OPEN.get(sim.set_of(spec), 0)
    return max(0, int(_num(username, f'ALGO_{sim.broker_key(spec)}_MAX_OPEN', dflt)))


def _set_trades(username, spec: sim.Spec, day: str) -> List[Dict[str, Any]]:
    """Today's trades of every strategy on the tab: the running threads' own, else what the state files say (just after a
    restart a strategy may hold a trade before its thread has read it)."""
    out: List[Dict[str, Any]] = []
    for p in PROFILES.values():
        if sim.set_of(p.spec) != sim.set_of(spec):
            continue
        inst = get_instance(username, p)
        state = getattr(inst, 'state', None) if inst else None
        if not state:
            try:
                with open(p.state_file()) as f:
                    state = json.load(f)
            except FileNotFoundError:
                continue
        d = (state or {}).get('day') or {}
        if d.get('date') == day:
            out += list(d.get('trades') or [])
    return out


def take_slot(username, spec: sim.Spec, t: Dict[str, Any], day: str) -> bool:
    """Reserve one of the tab's places for `t` (kept through its retries; free again when the trade is no longer open)."""
    n = max_open(username, spec)
    if t.get('slot') or not n:
        return True
    with _slot_lock:
        try:
            # a sale the broker refused leaves its trade 'closed' with the leg still held: that is still money in the market
            held = sum(1 for x in _set_trades(username, spec, day) if x is not t and x.get('slot') and (
                x.get('status') == 'open' or any(l.get('open') for l in (x.get('legs') or {}).values())))
        except (OSError, ValueError) as e:             # cannot be counted: a limit that is not known to hold is not passed
            logger.error(f'[ST{spec.n}] open trades of the tab unreadable: {e}')
            held = n
        if held >= n:
            return False
        t['slot'] = True
        return True


def view(state: Dict[str, Any]) -> Dict[str, Any]:
    """The day state as the pages may read it: a trade not taken because of the limit is a missed one, without its paper leg."""
    day = (state or {}).get('day') or {}
    if not any(t.get('skipped') for t in day.get('trades') or []):
        return state
    trades = [t if not t.get('skipped') else
              dict({k: v for k, v in t.items() if k not in ('result', 'exit_time', 'index_exit', 'stop', 'stop_line')},
                   status='missed', legs={}, option=None, error=t['skipped']) for t in day['trades']]
    return dict(state, day=dict(day, trades=trades))


def _label(spec: sim.Spec) -> str:
    """The title on this algo's alerts. A Touch Break row carries the serial /algo and /backtest show for it:
    its place among its index's tabs (sim.mine_serial), not its spec number."""
    if spec.portfolio:                         # a copy on its own tab (🏆 All-round #1): that tab's serial
        return f'{sim.PORTFOLIOS[spec.portfolio]} · {sim.pf_serial(spec.n)}. {sim.family(spec)} · {spec.tab}'
    if spec.group == 'sai' or spec.kind in ('hs', 'tst', 'tb'):   # their own tabs were retired from /algo on 2026-12-08
        return f'{sim.family(spec)} · {spec.tab}'
    return f'Simple Trader {spec.n}'


_CANDLES_KEEP_SECS = 10.0


class _SharedCandles:
    """The candles built from one shared read (`SharedHistory` hands every thread the same list): the 1-minute
    rows are resampled once per candle size, and each thread gets its own copy of the frame."""
    _made: Dict[Any, Any] = {}
    _lock = threading.Lock()

    @classmethod
    def get(cls, raw, bar: int, now, build):
        key = (id(raw), bar, (now - timedelta(seconds=base._FEED_SECS)).strftime('%Y-%m-%d %H:%M'))
        with cls._lock:
            hit = cls._made.get(key)
            if hit is None or hit[0] is not raw:          # `raw` is held beside its frame, so its id stays its own
                at = _time.monotonic()
                for k in [k for k, v in cls._made.items() if at - v[2] > _CANDLES_KEEP_SECS]:
                    del cls._made[k]                      # ...and let go soon after: a read is ~5,000 rows
                hit = cls._made[key] = (raw, build(), at)
        return hit[1].copy()


class _SharedRunIn:
    """The long run-in (`_long_rows`) of the portfolio tabs: since 2027-01-01 four tabs hold the same eight Simple Trader
    strategies, each wanting 45 days. The days before today are read once per feed, index and length, and one joined list
    is handed to every thread that got the same read of today, so `_SharedCandles` resamples it once."""
    _prior: Dict[Any, Any] = {}
    _joined: Dict[Any, Any] = {}
    _locks = _Locks()
    _lock = threading.Lock()

    @classmethod
    def prior(cls, key, today: date, read):
        with cls._locks.of(key):
            hit = cls._prior.get(key)
            if hit is None:
                hit = read()
                if hit:                                   # an empty answer is asked for again
                    with cls._lock:
                        cls._prior = {k: v for k, v in cls._prior.items() if today in k}       # yesterday's go
                        cls._prior[key] = hit
            return hit

    @classmethod
    def join(cls, prior, todays):
        key = (id(prior), id(todays))
        with cls._lock:
            hit = cls._joined.get(key)
            if hit is None or hit[0] is not prior or hit[1] is not todays:
                at = _time.monotonic()
                cls._joined = {k: v for k, v in cls._joined.items() if at - v[3] <= _CANDLES_KEEP_SECS}
                hit = cls._joined[key] = (prior, todays, list(prior) + list(todays), at)
            return hit[2]


class SimpleProfile(base.Profile):
    """A Profile whose symbol is the option underlying and whose files are per strategy."""

    def __init__(self, spec: sim.Spec):
        super().__init__(spec.symbol, f'st{spec.n}', f'ST{spec.n}', spec.premium,
                         'BFO' if spec.symbol == 'SENSEX' else 'NFO',
                         f'ST{spec.n}', _label(spec))
        self.spec = spec
        self.rule = spec.rule
        self.bpfx = sim.broker_key(spec)       # one broker set per /algo tab: BROKER_<i>_SIMPLE|AR1|BS1_* (2026-12-08)

    def state_file(self) -> str:
        return os.path.join(_DIR, f'simple_trader_{self.spec.n}_state.json')

    def history_file(self) -> str:
        return os.path.join(_DIR, f'simple_trader_{self.spec.n}_trades_history.json')


PROFILES: Dict[int, SimpleProfile] = {n: SimpleProfile(sp) for n, sp in sim.SPECS.items()}


def _direction(username, p: SimpleProfile) -> str:
    """Seven strategies are one-sided by their rule. ST Touch Break (8) is the Mine group's and takes
    the tab's choice — long (BUY), short or both (the default) — read at each setup."""
    if p.spec.kind not in ('tb', 'hs', 'tst'):
        return p.spec.side
    dflt = p.spec.fixed.get('direction', p.spec.side)
    v = _uvar(username, f'{p.pfx}_DIRECTION', dflt).lower()
    return v if v in ('long', 'short', 'both') else dflt


def settings(username, p: SimpleProfile) -> Dict[str, Any]:
    """Every setting, read where used and never cached. The indicator numbers are the
    Backtest form's defaults unless ``ST<n>_<NAME>`` (e.g. ST4_RSI_LEVEL) says otherwise."""
    sp = p.spec
    s: Dict[str, Any] = {
        'spec': sp.n,
        'mode': mode(username, p),
        'premium': _num(username, f'{p.pfx}_PREMIUM', sp.premium),
        'direction': _direction(username, p),
        'max_trades': max(1, int(_num(username, f'{p.pfx}_MAX_TRADES', sp.max_trades))),
        'sl_pct': max(0.0, _num(username, f'{p.pfx}_SL_PCT', sp.sl_pct)),
        'tsl_x': max(0.0, _num(username, f'{p.pfx}_TSL_X', sp.tsl_x)),
        'tsl_y': max(0.0, _num(username, f'{p.pfx}_TSL_Y', sp.tsl_y)),
        'enabled': _uvar(username, f'{p.pfx}_ENABLED', 'true').lower() != 'false',
    }
    s['backstop_pct'] = s['sl_pct']            # the broker-side SL-M rests at the initial stop
    if sp.kind == 'tb':                        # an outside break candle: the side it closes on, or the first crossed
        v = _uvar(username, f'{p.pfx}_OUTSIDE_BAR', sp.fixed.get('outside_bar', 'first')).lower()
        s['outside_bar'] = v if v in ('close', 'first') else sp.fixed.get('outside_bar', 'first')
        # what the tab's rule line shows: candles and the entry window are the row's, not settings
        s.update(bar=sp.bar, entry_start=sp.entry_start, entry_end=sp.fixed.get('entry_end', '15:14'),
                 exit_cutoff=sp.fixed.get('exit_cutoff', '15:14'), modes=sp.fixed.get('modes', 'bounce'), tab=sp.tab,
                 # the touch candle on the trade's side of the session VWAP (ST<n>_VWAP_SIDE true/false)
                 vwap_side=_uvar(username, f'{p.pfx}_VWAP_SIDE', str(sp.fixed.get('vwap_side', False))).lower()
                 in ('1', 'true', 'yes'))
    if sim.MAX_OPEN.get(sim.set_of(sp)):
        s['max_open'] = max_open(username, sp)
    if sp.group in ('sai', 'stf'):             # ALL Indicators, Simple Trader: the row's candles, window and SuperTrend exit
        s.update(bar=sp.bar, entry_start=sp.entry_start, entry_end=sp.fixed.get('entry_end', '15:14'),
                 exit_cutoff=sp.fixed.get('exit_cutoff', '15:14'), stop_mode=sp.fixed.get('stop_mode', 'close'),
                 stop_touch=1 if sim.touch_stop(sp) else 0, tab=sp.tab)
    if sp.kind == 'hs':                        # Hull Suite: the row's candles, window and its two non-numeric settings
        s.update(bar=sp.bar, entry_start=sp.entry_start, entry_end=sp.fixed.get('entry_end', '14:30'),
                 exit_cutoff=sp.fixed.get('exit_cutoff', '15:15'), slow_slope=sp.fixed.get('slow_slope', True),
                 stop_mode=sp.fixed.get('stop_mode', 'signal'), tab=sp.tab)
    if sp.kind == 'tst':                       # 3 SuperTrend: the row's candles and window; colour is ST<n>_COLOR
        v = _uvar(username, f'{p.pfx}_COLOR', sp.fixed.get('color', 'any')).lower()
        s.update(bar=sp.bar, entry_start=sp.entry_start, entry_end=sp.fixed.get('entry_end', '15:00'),
                 exit_cutoff=sp.fixed.get('exit_cutoff', '15:15'), tab=sp.tab,
                 color=v if v in ('any', 'match') else sp.fixed.get('color', 'any'),
                 # the row's trend filters (ST<n>_VWAP_SIDE true/false, ST<n>_MIN_ADX; 0 = off)
                 vwap_side=_uvar(username, f'{p.pfx}_VWAP_SIDE', str(sp.fixed.get('vwap_side', False))).lower()
                 in ('1', 'true', 'yes'),
                 min_adx=max(0.0, _num(username, f'{p.pfx}_MIN_ADX', sp.fixed.get('min_adx', 0))))
    for k, v in sp.params.items():
        n = _num(username, f'{p.pfx}_{k.upper()}', v)
        s[k] = int(n) if isinstance(v, int) and not isinstance(v, bool) else n
    return s


class SimpleTraderAlgo(StBbRsiAlgo):
    """One thread per user per strategy."""

    def __init__(self, username: str, profile: SimpleProfile):
        super().__init__(username, profile)
        self.spec = profile.spec

    # ── the hooks ──────────────────────────────────────────────────────

    def _feed(self, adapter):
        """The portfolio tabs' threads share one read of the same candles (service/shared_market_reads.py);
        every other tab reads for itself."""
        return SharedHistory(adapter) if self.spec.portfolio and adapter is not None else adapter

    def _kite(self):
        """...and one read of the same prices. Orders never go through this session. Simple Trader 1-7 read for
        themselves until they hold something: from then on the prices watched every second near the stop are the
        shared ones too, because Kite answers one quote request a second for everybody."""
        if getattr(self, '_entry_kite', None) is not None:
            return self._entry_kite                     # an entry's prices, already read in one request
        kite = super()._kite()
        return SharedKite.of(kite) if kite and (self.spec.portfolio or self._holding()) else kite

    def _holding(self) -> bool:
        """Is a bought leg open? (A trade is 'open' before its strike is picked; its legs come with the order.)"""
        return any(l.get('open') for t in ((getattr(self, 'state', None) or {}).get('day') or {}).get('trades') or []
                   if t.get('status') == 'open' for l in (t.get('legs') or {}).values())

    def _near_premium_stop(self) -> bool:
        """Is an open trade's option within _PREMIUM_NEAR_PCT of its premium stop (`_after_mark` sets both)?
        15 Dec 2026, spec 154: 185.6 was the stop, and the 5 s poll that found it broken read 178.95."""
        if self._settings()['sl_pct'] <= 0:
            return False
        for t in self.state['day']['trades']:
            stop = float(t.get('stop') or 0)
            if t['status'] != 'open' or not t.get('ref_entry') or stop <= 0:
                continue
            if any(l.get('open') and l.get('ltp') and float(l['ltp']) - stop <= _PREMIUM_NEAR_PCT / 100.0 * float(l['ltp'])
                   for l in (t.get('legs') or {}).values()):
                return True
        return False

    def _candles(self, raw, now):
        if not self.spec.portfolio or self.spec.kind == 'hs':
            return super()._candles(raw, now)
        return _SharedCandles.get(raw, self.spec.bar, now, lambda: super(SimpleTraderAlgo, self)._candles(raw, now))

    def _history_rows(self, adapter, today: date) -> List[Dict[str, Any]]:
        adapter = self._feed(adapter)
        if self.spec.kind == 'hs':
            return self._long_rows(adapter, today, hsl.warmup_days(self._settings(), self.spec.bar))
        if self.spec.group == 'stf':
            return self._long_rows(adapter, today, sim.STF_WARMUP_DAYS)
        if self.spec.data != 'fut':
            return super()._history_rows(adapter, today)
        from datetime import timedelta
        from trading_app.service import multichart_service as mc
        sym = mc.future_symbol(adapter, self.spec.symbol)          # the front-month NIFTY future
        if not sym:
            logger.warning(f'[{self.p.tag}] no futures contract resolved for {self.spec.symbol}')
            return []
        return adapter.historical_data(sym, (today - timedelta(days=base._PRIOR_DAYS)).isoformat(),
                                       today.isoformat(), 'minute', use_cache=False) or []

    def _long_rows(self, adapter, today: date, days: int) -> List[Dict[str, Any]]:
        """Hull Suite's slow HMA (300 on 15 minutes = ~13 sessions) and Simple Trader's 10-session range need more
        run-in than the 14 days the others read: `days` of 1-minute bars. The days before today are fetched once a
        day and kept; each candle read fetches today alone."""
        from trading_app.service import multichart_service as mc
        sym = mc.resolve_symbol(self.p.symbol)
        cached = getattr(self, '_hs_prior', None)
        if not cached or cached[0] != (today, days):
            def read():
                return adapter.historical_data(sym, (today - timedelta(days=days)).isoformat(),
                                               (today - timedelta(days=1)).isoformat(), 'minute', use_cache=False) or []
            shared = isinstance(adapter, SharedHistory)
            prior = _SharedRunIn.prior((adapter._feed(), sym, today, days), today, read) if shared else read()
            if not prior:
                logger.warning(f'[{self.p.tag}] no prior 1-minute history — the indicators cannot be drawn yet')
                return []
            self._hs_prior = cached = ((today, days), prior)
        todays = adapter.historical_data(sym, today.isoformat(), today.isoformat(), 'minute', use_cache=False) or []
        if isinstance(adapter, SharedHistory):
            return _SharedRunIn.join(cached[1], todays)
        return list(cached[1]) + list(todays)

    def _bar_minutes(self) -> int:
        return self.spec.bar

    def _settings(self) -> Dict[str, Any]:
        return settings(self.username, self.p)

    def _window(self) -> Dict[str, str]:
        f = self.spec.fixed                 # the Mine rows carry their own entry window
        return {'entry_start': self.spec.entry_start, 'entry_end': f.get('entry_end', '15:14'),
                'exit_cutoff': f.get('exit_cutoff', '15:14')}

    def _loop(self) -> None:
        _warm(self)
        super()._loop()

    def tick(self, now) -> None:
        self._tick_now = now                 # the clock _decide reads (the tick's own, not a second wall-clock read)
        super().tick(now)

    def _decide(self, day, bars, s):
        events = self._decide_candle(day, bars, s)
        if len(bars):
            end = bars.index[-1] + pd.Timedelta(minutes=self.spec.bar)
            read_s = (_now().replace(tzinfo=None) - end).total_seconds()
            for ev in events:
                if ev['event'] == 'entry' and 'minute' not in ev:
                    self._closed_at = (ev['trade'].get('n'), end, read_s)
        return events

    def _decide_candle(self, day, bars, s):
        if self.spec.kind in _INTRA and len(bars):
            # the candle's last minute is read first, as the backtest walks it before the next signal: a level,
            # stop or target in that minute is decided on the minute, not on the whole candle
            end = bars.index[-1] + pd.Timedelta(minutes=self.spec.bar)
            now = getattr(self, '_tick_now', None) or _now()
            if (now.replace(tzinfo=None) - end).total_seconds() < base._STALE_SECS:
                return self._minute_events(day, now, s) + sim.on_bar(day, bars, s)
        return sim.on_bar(day, bars, s)

    def _clock_exits(self, day, hhmm: str, cutoff: str):
        return sim.time_exits(day, hhmm, cutoff)

    def _price_events(self, day, now, s):
        """ST Touch Break (8) is entered INTRABAR: the index price is read only while a setup's break
        candle is running (or a 'touch' stop is armed), and never for the other seven strategies."""
        if self.spec.kind in _INTRA:
            mod = _INTRA[self.spec.kind]
            if not mod.watching(day, _hhmm(now), s, self.spec.bar):
                return []
            events = self._minute_events(day, now, s)
            spot = self._spot()
            if spot is None:
                return events
            self.state['spot'] = spot
            if mod is tsl and tsl.needs_open(day, spot, _hhmm(now), self.spec.bar):
                return events + mod.on_price(day, spot, _hhmm(now), s, self.spec.bar, candle_open=self._candle_open(now))
            return events + mod.on_price(day, spot, _hhmm(now), s, self.spec.bar)
        if not self._touch_kind() or not tb.watching(day, _hhmm(now), s, self.spec.bar):
            return []
        events = self._minute_events(day, now, s)
        if any(ev['event'] == 'exit' for ev in events):
            return events
        spot = self._spot()
        if spot is None:
            return events
        self.state['spot'] = spot
        return events + tb.on_price(day, spot, _hhmm(now), s, self.spec.bar)

    def _candle_open(self, now) -> Optional[float]:
        """The forming candle's open, off its first 1-minute bar, or None while the feed has not served it (asked at
        most every _OPEN_RETRY_SECS; the closed minute then settles it)."""
        start = pd.Timestamp(now.replace(tzinfo=None)).normalize() + pd.Timedelta(
            minutes=tsl.candle_start(now.hour * 60 + now.minute, self.spec.bar))
        had = getattr(self, '_open_read', None)
        if had and had[0] == start and (had[1] is not None or _time.monotonic() - had[2] < _OPEN_RETRY_SECS):
            return had[1]
        px = None
        try:
            for r in self._today_minutes(now.date()):
                stamp = pd.Timestamp(r.get('date'))
                if (stamp.tz_localize(None) if stamp.tzinfo is not None else stamp) == start and r.get('open'):
                    px = float(r['open'])
        except Exception as e:                           # noqa: BLE001 — the closed minute still settles it
            logger.debug(f'[{self.p.tag}] candle open read failed: {e}')
        self._open_read = (start, px, _time.monotonic())
        return px

    def _minute_events(self, day, now, s) -> List[Dict[str, Any]]:
        """With an open trade under a 'touch' stop, each 1-minute index bar is read once it has closed
        (tried each poll for _MINUTE_TRIES polls while the feed is late) and its low/high checked against
        the line — the dip the 1 s poll is too coarse to see. See tb.on_minute."""
        hull = self.spec.kind in _INTRA          # Hull Suite / 3 SuperTrend: every minute while armed or open
        mod = _INTRA.get(self.spec.kind, tb)
        if hull:
            if not mod.watching(day, _hhmm(now), s, self.spec.bar):
                return []
        elif not tb.minute_watch(day, s):           # the touch stop's line, or an armed breakeven / lock
            return []
        n = now.replace(tzinfo=None)
        want = (n - timedelta(minutes=1, seconds=base._FEED_SECS)).replace(second=0, microsecond=0)
        want_s = want.strftime('%Y-%m-%d %H:%M:%S')
        if want_s[:10] != day['date'] or want_s <= (day.get('last_minute') or ''):
            return []
        tried = getattr(self, '_minute_tries', None)
        if tried and tried[0] == want_s and tried[1] >= _MINUTE_TRIES:
            return []
        self._minute_tries = (want_s, (tried[1] + 1) if tried and tried[0] == want_s else 1)
        try:
            rows = self._today_minutes(n.date())
        except Exception as e:                           # noqa: BLE001 — the poll and on_bar still guard the stop
            logger.debug(f'[{self.p.tag}] 1-minute read failed: {e}')
            return []
        events: List[Dict[str, Any]] = []
        for r in rows:
            try:
                stamp = pd.Timestamp(r.get('date'))
            except (TypeError, ValueError):
                continue
            if stamp.tzinfo is not None:               # as _bars: the feed's wall-clock (IST) time
                stamp = stamp.tz_localize(None)
            ts = stamp.strftime('%Y-%m-%d %H:%M:%S')
            if ts[:10] != day['date'] or ts > want_s or ts <= (day.get('last_minute') or ''):
                continue
            for ev in mod.on_minute(day, {'ts': ts, 'open': r.get('open'), 'high': r.get('high'), 'low': r.get('low'),
                                          'close': r.get('close')}, s, self.spec.bar):
                ev['minute'] = ts
                events.append(ev)
            if events and not hull:          # Hull Suite reads every minute in order: none may be skipped
                break
        return events

    def _touch_kind(self) -> bool:
        """ST Touch Break, or a candle-signal row with the touch stop (ALL Indicators): an index stop between candles,
        watched on the poll and each closed minute by st_touch_break_live_engine's on_price / on_minute."""
        return self.spec.kind == 'tb' or sim.touch_stop(self.spec)

    def _today_minutes(self, today: date) -> List[Dict[str, Any]]:
        """Today's 1-minute bars of the series the candles are built from (the same provider chain)."""
        from trading_app.service import multichart_service as mc
        adapter = self._feed(mc.algo_provider(f'algo_{self.p.key}', self.username))
        sym = (mc.future_symbol(adapter, self.spec.symbol) if self.spec.data == 'fut'
               else mc.resolve_symbol(self.p.symbol))
        if not sym:
            return []
        rows = adapter.historical_data(sym, today.isoformat(), today.isoformat(), 'minute', use_cache=False) or []
        return sorted(rows, key=lambda r: str(r.get('date')))

    def _poll_wait(self, now) -> float:
        """ST Touch Break's touch stop (and an intrabar break level) is watched on the polled index:
        within _NEAR_PCT of the line the poll runs every second, not every 5 s. On 2 Nov 2026 (#4
        Short, line 23,247.81) the index went above it only by 2 pts, late in the 13:57 minute, and the
        exit's 239 fill came at 13:57:56 — a premium that fell 249 → 239.25 inside that minute.
        Every strategy with a premium stop is read every second near that stop too."""
        wait = super()._poll_wait(now)
        if wait > 1.0 and self.state and self._holding() and self._near_premium_stop():
            return 1.0
        if not (self.spec.kind in ('hs', 'tst') or self._touch_kind()) or not self.state:
            return wait
        spot = self.state.get('spot')
        if not spot:
            return wait
        if self.spec.kind in _INTRA:
            levels = _INTRA[self.spec.kind].levels(self.state['day'])
            near = any(abs(float(spot) - float(v)) <= _NEAR_PCT / 100.0 * float(spot) for v in levels)
            return min(wait, 1.0) if near else wait
        for t in self.state['day']['trades']:
            lvls = [t.get('stop_line'), t.get('lock_stop')] if t['status'] == 'open' else (
                [t.get('level')] if t['status'] == 'armed' and not t.get('confirm') else [])
            if any(v and abs(float(spot) - float(v)) <= _NEAR_PCT / 100.0 * float(spot) for v in lvls):
                return min(wait, 1.0)
        return wait

    def _act(self, ev, now, s) -> None:
        t, kind = ev['trade'], ev['event']
        if self.spec.kind == 'tst':
            up = t['type'] == 'Long'
            if kind == 'armed':
                sg = t.get('signal') or {}
                self._note(f"#{t['n']} {t['type']}: signal candle {t['signal_bar'][11:16]} (touched {sg.get('touched')}, "
                           f"wick {sg.get('wick_pct')} %); waiting for the index to trade {'above' if up else 'below'} "
                           f"{t['level']:,.1f} until {t['break_end'] // 60:02d}:{t['break_end'] % 60:02d} "
                           f"(the (10,4) line {t['stop_line']:,.1f})")
                return
            if kind in ('expired', 'missed'):
                self._note(f"#{t['n']} {t['type']}: {t.get('error') or 'setup dropped'}")
                return
            if kind == 'entry' and ev.get('stale'):
                t.update(status='missed', legs={}, error='the level was crossed while the algo was not watching — not chased')
                self._note(f"#{t['n']} {t['type']}: {t['error']}")
                return
            if kind == 'exit' and ev.get('level') is not None:
                self._note(f"#{t['n']} {t['type']}: {ev['reason']} — index {ev['index_close']:,.1f} vs {ev['level']:,.1f}")
            super()._act(ev, now, s)
            return
        if self.spec.kind == 'hs':
            up = t['type'] == 'Long'
            if kind == 'armed':
                self._note(f"#{t['n']} {t['type']}: signal candle {t['signal_bar'][11:16]} — HMA {t['signal'].get('slow')} / "
                           f"{t['signal'].get('medium')} / {t['signal'].get('fast')}; waiting for the index to trade "
                           f"{'above' if up else 'below'} {t['level']:,.1f} (stop {t['stop']:,.1f}, risk {t['risk']:,.1f}) "
                           f"until {t['break_end'] // 60:02d}:{t['break_end'] % 60:02d}")
                return
            if kind in ('expired', 'missed'):
                self._note(f"#{t['n']} {t['type']}: {t.get('error') or 'setup dropped'}")
                return
            if kind == 'breakeven':
                lock = min(float(t.get('lock_rr') or 0), float(t['be_rr']))
                self._note(f"#{t['n']} {t['type']}: {t['be_rr']:g} R reached — stop moved to "
                           + (f"{lock:g} R past the fill (profit lock)" if lock else 'cost') + f" {t['cur_stop']:,.1f}"
                           + (f"; from here it trails {t['trail_gap']:,.1f} pts behind the best price" if t.get('trail_gap') else ''))
                return
            if kind == 'entry' and ev.get('stale'):
                t.update(status='missed', legs={}, error='the level was crossed while the algo was not watching — not chased')
                self._note(f"#{t['n']} {t['type']}: {t['error']}")
                return
            if kind == 'exit' and ev.get('level') is not None:
                self._note(f"#{t['n']} {t['type']}: index through the {ev['reason'].lower()} at {ev['level']:,.1f}")
            super()._act(ev, now, s)
            return
        if self.spec.kind == 'tb' and kind == 'lock':
            self._note(f"#{t['n']} {t['type']}: the index reached {t['be_at']:,.1f} — {t.get('lock_reason', 'Breakeven').lower()}"
                       f" stop at {t['lock_stop']:,.1f} from the next candle")
            return
        if self.spec.kind == 'tb' and kind in ('armed', 'expired', 'missed'):
            sg = t.get('signal') or {}
            up = t['type'] == 'Long'
            if kind == 'armed':
                self._note(f"#{t['n']} {t['type']}: touch candle {t['signal_bar'][11:16]} — SuperTrend {sg.get('supertrend')}, "
                           + (f"waiting for the next candle to close {'above' if up else 'below'} {t['level']:,.1f} "
                              f"(body ≥ {s.get('min_body_pct', 0):g}% of its range, the way it broke)" if t.get('confirm') else
                              f"waiting for the index to trade {'above' if up else 'below'} {t['level']:,.1f} in the next candle"))
            elif kind == 'expired':
                self._note(f"#{t['n']} {t['type']}: {t['error']} — setup dropped" if t.get('error') else
                           f"#{t['n']} {t['type']}: the {t['level']:,.1f} level was not crossed in the break candle — setup dropped")
            else:
                self._note(f"#{t['n']} {t['type']}: {t.get('error')}")
            return
        if self.spec.kind == 'tb' and kind == 'entry' and ev.get('stale'):
            # confirmed at a close a restart is only now catching up on: the break is minutes old, not chased
            t.update(status='missed', legs={}, error='the break candle closed while the algo was not watching — not chased')
            self._note(f"#{t['n']} {t['type']}: {t['error']}")
            return
        super()._act(ev, now, s)

    def _signal_text(self, t) -> str:
        if self.spec.kind == 'tst':
            return f"signal {t['signal_bar'][11:16]}, level {t['level']:,.1f}, (10,4) line {t['stop_line']:,.1f}" + (
                f", target {t['target']:,.1f}" if t.get('target') else '')
        if self.spec.kind == 'hs':
            return f"signal {t['signal_bar'][11:16]}, level {t['level']:,.1f}, stop {t['stop']:,.1f}" + (
                f", target {t['target']:,.1f}" if t.get('target') else '')
        if self.spec.kind != 'tb':
            return super()._signal_text(t)
        sg = t.get('signal') or {}
        return f"touch {t['signal_bar'][11:16]}, level {sg.get('level')}"

    # ── the option's own stop ──────────────────────────────────────────

    def _intrabar(self, t) -> bool:
        """Was this trade bought inside a candle, at a level, rather than at a candle's close? The backtest prices the two
        differently. 31 Dec 2026, spec 160 (Touch Break, no close confirmation): bought at 478.00, its 20 % stop was set
        off the 436.00 close of the minute before (348.80, i.e. 27 % under the fill); the backtest's is off the entry."""
        return self.spec.kind in _INTRA or (self.spec.kind == 'tb' and not t.get('confirm'))

    def _after_mark(self, t: Dict[str, Any], px: float) -> bool:
        legs = t.get('legs') or {}
        fill = next((l['entry'] for l in legs.values() if l.get('open') and l.get('entry')), None)
        s = self._settings()
        if fill is None or s['sl_pct'] <= 0:
            return False
        changed = False
        # The backtest's stop and trail are measured from the close of the minute BEFORE the entry
        # minute and walked on the option's 1-minute candles (cpr_option_service._premium_stop).
        # Measured instead from the fill and from 5 s polls, 2 Nov 2026 (ST4, 23050 CE) never saw
        # the 312.00 high of 10:54 (polls peaked at 310.45) and, from the 249.6 fill, 312 was one
        # 13 % step, not two: the backtest's trail at 264.60 took it out at 11:43, live rode to the
        # SuperTrend exit at 255.25. So the same candles are read here, as the backtest reads them.
        bars = self._option_minutes(t)
        intra = self._intrabar(t)
        if t.get('ref_entry') is None and intra:
            # An intrabar entry (Hull Suite, 3 SuperTrend, a Touch Break bought at its level): the backtest's premium stop is measured from the leg's entry — the
            # option read where the index crossed inside the entry minute, i.e. the fill — and walked from the
            # minute AFTER it (cpr_option_service.legs_at → _premium_stop(bars, leg['entry'], t_in, …)).
            t['ref_entry'] = round(float(fill), 2)
            changed = True
        elif t.get('ref_entry') is None and bars:
            before = _minute_before(t.get('entry_time'))
            ref = next((b['close'] for b in bars if b['time'] == before), None)
            if ref:
                t['ref_entry'] = round(float(ref), 2)
                changed = True
        entry = float(t.get('ref_entry') or fill)
        st, hit = self._candle_stop(t, bars, entry, s)
        # The stop is read against the peak BEFORE this poll's price, as the backtest checks a
        # bar's low against the stop the earlier bars' highs set, then lets this bar's high lift it.
        peak = max(float(t.get('peak') or entry), float(entry))
        polled = sim.stop_level(entry, peak, s['sl_pct'], s['tsl_x'], s['tsl_y'])
        if polled['stop'] > st['stop']:
            st = polled
        if t.get('stop') != st['stop']:
            t['stop'] = st['stop']
            changed = True
        if hit:
            # a closed minute's low went through the stop between two polls: the backtest's exit,
            # taken now at market
            self._note(f"#{t['n']} {t['type']}: the {hit['time']} candle's low reached the {hit['kind']} at "
                       f"{hit['price']} (entry {entry}) — exiting")
            self._leave(t, {'reason': hit['kind'], 'index_close': None}, _now())
            return True
        if px <= st['stop']:
            self._note(f"#{t['n']} {t['type']}: premium {px} through the {st['kind']} at {st['stop']} "
                       f"(entry {entry}, peak {peak}) — exiting")
            self._leave(t, {'reason': st['kind'], 'index_close': None}, _now())
            return True
        if t.get('ref_entry') and self._align_backstop(t, st['base']):
            changed = True
        if px > peak:
            t['peak'] = px
            nxt = sim.stop_level(entry, px, s['sl_pct'], s['tsl_x'], s['tsl_y'])
            if nxt['stop'] > t['stop']:
                t['stop'] = nxt['stop']
            changed = True
        return changed

    def _backstop_trigger(self, t, entry, s) -> Optional[float]:
        """The SL-M rests at the backtest's initial stop, measured from the minute-before close like
        the rest of the stop. Measured from the fill it sits ABOVE the stop this algo watches whenever
        the fill is above that close: 5 Nov 2026 (ST4, 24150 CE) filled 270.25 on a 265.70 close, so
        the SL-M rested at 235.3 against a 231.2 stop; the 09:32 low of 232.05 filled it (−₹2,275),
        and the backtest held to its 284.35 trail (+₹1,212). With no close to hand yet it starts from
        the fill and `_align_backstop` moves it as soon as the close is read."""
        pct = float(s.get('backstop_pct') or 0)
        ref = t.get('ref_quote') or entry
        return sim.stop_level(float(ref), float(ref), pct, 0, 0)['base'] if pct > 0 and ref else None

    def _align_backstop(self, t, trigger: float) -> bool:
        """Move a resting SL-M onto `trigger` once the settled minute close is known (a close read at
        the entry second can still change: 265.5 at 09:20:02 was 265.7 settled). A modify, never a
        cancel and re-place, so the position is never without it. True when a leg changed."""
        changed = False
        for leg in (t.get('legs') or {}).values():
            if (not leg.get('open') or not leg.get('sl_record') or leg.get('backstop') is None
                    or abs(float(leg['backstop']) - float(trigger)) < 0.01):
                continue
            tries = int(leg.get('backstop_tries') or 0)
            if tries >= _BACKSTOP_TRIES:
                continue
            leg['backstop_tries'] = tries + 1
            changed = True
            r = self._modify_backstop(leg['sl_record'], trigger)
            if r.get('success'):
                self._note(f"#{t['n']} {leg['name']}: backstop SL-M moved {leg['backstop']} → {trigger} (the backtest's stop)")
                leg['backstop'] = trigger
            elif tries + 1 >= _BACKSTOP_TRIES:
                self._alert('stbb_order_failed', f"{self.p.label} — backstop not moved at {leg['name']}",
                            f"the SL-M stays at {leg['backstop']}, the stop is {trigger}: {r.get('error') or 'refused'}", t)
        return changed

    def _modify_backstop(self, record_id, trigger: float) -> Dict[str, Any]:
        from trading_app.app.order_placement.op_signal_engine import _session
        from trading_app.app.routes.api import _modify_order_at_brokers
        from trading_app.app.utils.mine_order_store import MineOrderStore
        try:
            rec = MineOrderStore.get_order(record_id)
            if not rec:
                return {'success': False, 'error': 'SL record not found'}
            r = _modify_order_at_brokers(rec.get('broker_order_ids'), self.username, _session(self.username),
                                         trigger_price=trigger)
            if r.get('success'):
                MineOrderStore.update_order(record_id, {'price': trigger, 'trigger_price': trigger})
            return r
        except Exception as e:
            logger.error(f'[{self.p.tag}] backstop modify failed: {e}', exc_info=True)
            return {'success': False, 'error': str(e)}

    def _candle_stop(self, t, bars, entry: float, s) -> tuple:
        """(stop, hit) from the option's closed 1-minute candles since the entry minute, walked
        exactly as the backtest walks them: hit is the first candle whose low reached the stop
        the earlier candles' highs had set, else None."""
        base_st = sim.stop_level(entry, entry, s['sl_pct'], s['tsl_x'], s['tsl_y'])
        # intrabar kinds walk from the minute after the entry minute, the rest from the entry minute (after the one before)
        before = (str(t.get('entry_time') or '')[:5] or None) if self._intrabar(t) else _minute_before(t.get('entry_time'))
        if not bars or not before:
            return base_st, None
        from trading_app.service.cpr_option_service import _premium_stop
        carry: Dict[str, float] = {}
        hit = _premium_stop(bars, entry, before, '23:59', s['sl_pct'], s['tsl_x'], s['tsl_y'], carry=carry)
        if hit:
            return {'stop': hit['price'], 'kind': hit['kind'], 'base': base_st['base']}, hit
        st = round(float(carry.get('stop') or base_st['stop']), 2)
        peak = max([float(b['high']) for b in bars if b['time'] > before] or [entry])
        if peak > float(t.get('peak') or 0):
            t['peak'] = peak
        return {'stop': st, 'kind': 'Trailing SL' if st > base_st['base'] else 'Stop Loss',
                'base': base_st['base']}, None

    def _option_minutes(self, t) -> List[Dict[str, Any]]:
        """Today's CLOSED 1-minute candles of the trade's option, oldest first, as
        {'time': 'HH:MM', open, high, low, close} — from Kite, at most every 20 s per trade.
        [] when Kite cannot answer (the poll-only trail then still runs)."""
        opt = t.get('option') or {}
        if not opt.get('strike'):
            return []
        key = (t.get('n'), opt['strike'], opt['type'])
        cache = self.__dict__.setdefault('_om_cache', {})
        hit = cache.get(key)
        if hit and _time.time() - hit[0] < _OPTION_MINUTES_SECS:
            return hit[1]
        bars: List[Dict[str, Any]] = []
        kite = self._kite()
        if kite:
            try:
                token = opt.get('token')
                if not token:
                    from trading_app.service.kite_order_services import KiteService
                    sym = KiteService(kite_instance=kite).get_option_symbol(self.p.symbol, int(opt['strike']), opt['type'])
                    k = f"{'BFO' if self.p.symbol == 'SENSEX' else 'NFO'}:{sym}"
                    token = ((kite.ltp([k]) or {}).get(k) or {}).get('instrument_token') if sym else None
                    if token:
                        opt['token'] = int(token)
                if token:
                    now = _now()
                    raw = kite.historical_data(int(token), now.strftime('%Y-%m-%d 09:15:00'),
                                               now.strftime('%Y-%m-%d %H:%M:%S'), 'minute') or []
                    cut = _hhmm(now)                         # the minute still forming is not a candle yet
                    for b in raw:
                        hm = b['date'].strftime('%H:%M')
                        if hm < cut:
                            bars.append({'time': hm, 'open': float(b['open']), 'high': float(b['high']),
                                         'low': float(b['low']), 'close': float(b['close'])})
            except Exception as e:
                logger.debug(f'[{self.p.tag}] option minutes unavailable: {e}')
        cache[key] = (_time.time(), bars)
        return bars

    def _pick_strike(self, t, opt_type, s):
        """The backtest picks the strike nearest the premium on each strike's close of the minute
        BEFORE the entry minute (attach_option_legs → legs_at → pick_strike); the live ladder is a
        second later. On a near-tie that second flips it: 3 Nov 2026 (ST6, ≈500) the 09:19 closes
        had 76000 CE at 526.60 nearer than 76100 CE at 470.15, but at 09:20:01 76100 quoted 473.65
        and live bought it while the backtest bought 76000. So the live pick and its neighbour across
        the target are settled on those same minute closes. An intrabar entry (ST Touch Break with
        no close confirmation) is priced on the forming minute and keeps the live pick."""
        try:
            return self._settled_strike(t, opt_type, s)
        finally:
            self._entry_kite = None                 # from the order on every price is read afresh
            self._picked_at = _now()

    def _settled_strike(self, t, opt_type, s):
        pick = super()._pick_strike(t, opt_type, s)
        if not pick or self._intrabar(t):
            return pick
        step = self._chain_step()
        cheaper = step if opt_type == 'CE' else -step
        other = pick['strike'] + (cheaper if pick['premium'] > s['premium'] else -cheaper)
        before = _minute_before(t.get('entry_time'))
        closes = self._minute_closes([pick['strike'], other], opt_type, before) if before else {}
        if len(closes) < 2:
            return pick
        best = min(closes, key=lambda k: abs(closes[k] - s['premium']))
        t['ref_quote'] = closes[best]           # where the broker's SL-M is measured from (_backstop_trigger)
        if best != pick['strike']:
            ladder = getattr(self, '_last_ladder', None) or {}
            quoted = ladder.get(best) or self._premium(best, opt_type)
            if quoted:
                self._note(f"#{t['n']}: {before} closes {pick['strike']} {closes[pick['strike']]} / "
                           f"{best} {closes[best]} — {best} {opt_type} is the ≈{s['premium']:g} the backtest takes")
                return {'strike': best, 'premium': quoted}
            t.pop('ref_quote', None)            # that strike has no quote: the pick stands, and this close is not its
        return pick

    def _minute_closes(self, strikes, opt_type, hhmm, timeout: float = 1.5) -> Dict[int, float]:
        """{strike: close of today's ``hhmm`` 1-minute candle} from Kite, the strikes read in
        parallel and given up after ``timeout`` s (the order is waiting). Missing ones are left out."""
        kite = self._kite()
        if not kite:
            return {}
        try:
            from concurrent.futures import ThreadPoolExecutor, wait
            from trading_app.service.kite_order_services import KiteService
            svc = KiteService(kite_instance=kite)
            ex = 'BFO' if self.p.symbol == 'SENSEX' else 'NFO'
            keys = {}
            for k in strikes:
                sym = svc.get_option_symbol(self.p.symbol, int(k), opt_type)
                if sym:
                    keys[f'{ex}:{sym}'] = int(k)
            got = (kite.ltp(list(keys)) or {}) if keys else {}
            tokens = {k: (got.get(key) or {}).get('instrument_token') for key, k in keys.items()}
            day = _now().strftime('%Y-%m-%d')

            def close(token):
                raw = kite.historical_data(int(token), f'{day} {hhmm}:00', f'{day} {hhmm}:59', 'minute') or []
                hit = [b for b in raw if b['date'].strftime('%H:%M') == hhmm]
                return float(hit[0]['close']) if hit else None

            pool = ThreadPoolExecutor(max_workers=len(tokens) or 1)
            futs = {k: pool.submit(close, tok) for k, tok in tokens.items() if tok}
            wait(list(futs.values()), timeout=timeout)
            pool.shutdown(wait=False)
            out = {}
            for k, f in futs.items():
                if f.done() and not f.exception() and f.result():
                    out[k] = f.result()
            return out
        except Exception as e:
            logger.debug(f'[{self.p.tag}] option minute closes unavailable: {e}')
            return {}

    def _entry_prices(self, t) -> Any:
        """The index and the whole strike ladder in ONE Kite request, as a session that answers the entry's own
        reads from it for a second. The entry asked three times in a row (index, ladder, the two nearest strikes)
        and Kite allows about one quote request a second, so the order could wait on the limit. The ladder is drawn
        around the signal's own close with a margin; a strike or index outside it is simply asked for as before.
        None (read as before) when anything here fails: this only saves time, it decides nothing."""
        try:
            from trading_app.service.kite_order_services import KiteService
            from trading_app.service.live_strike import ladder_width
            from trading_app.service.strategy_signal_service import SYMBOL_CONFIG
            near = float((t.get('signal') or {}).get('close') or t.get('level') or 0)
            index = (SYMBOL_CONFIG.get(self.p.symbol) or {}).get('kite_key')
            kite = self._kite()
            if not (near and index and kite):
                return None
            step, opt_type = self._chain_step(), sim.option_type(t)
            atm, width = int(round(near / step) * step), ladder_width(near, step) + _LADDER_MARGIN
            svc = KiteService(kite_instance=kite)
            ex = 'BFO' if self.p.symbol == 'SENSEX' else 'NFO'
            syms = [svc.get_option_symbol(self.p.symbol, atm + i * step, opt_type) for i in range(-width, width + 1)]
            session = kite if isinstance(kite, SharedKite) else own_book(kite)
            session.ltp([index] + [f'{ex}:{x}' for x in syms if x])
            return session
        except Exception as e:
            logger.info(f'[{self.p.tag}] entry prices not read in one go ({e}) — one by one')
            return None

    def _mode_for(self, t) -> str:
        return 'paper' if t.get('skipped') else super()._mode_for(t)

    def _alert(self, category, title, summary, t=None) -> None:
        if not (t or {}).get('skipped'):
            super()._alert(category, title, summary, t)

    def _enter(self, t, now, s) -> None:
        if not t.get('skipped') and not take_slot(self.username, self.spec, t, self.state['day']['date']):
            t['skipped'] = f"not taken: {max_open(self.username, self.spec)} trades of this tab are already open"
            self._note(f"#{t['n']} {t['type']}: {t['skipped']}; followed on paper only, no order")
        self._picked_at = None
        self._entry_kite = self._entry_prices(t)
        try:
            super()._enter(t, now, s)
        finally:
            self._entry_kite = None
        closed = getattr(self, '_closed_at', None)
        if closed and closed[0] == t.get('n') and t['status'] == 'open' and not t.get('pending_entry'):
            # The backtest buys at that candle's close, so these seconds are most of a "Fill differs" in ⚖ Compare.
            self._closed_at = None
            late = (_now().replace(tzinfo=None) - closed[1]).total_seconds()
            if late < base._STALE_SECS:
                self._note(f"#{t['n']}: bought {late:.1f} s after the {closed[1]:%H:%M} close (decided at {closed[2]:.1f} s"
                           + (f", strike at {(self._picked_at.replace(tzinfo=None) - closed[1]).total_seconds():.1f} s)"
                              if self._picked_at else ')'))
        # 4-5 decide on the NIFTY FUTURE, and the backtest's "Entry Price" is the future's (the signal
        # candle's close); the strike was picked off the index above, which is what the option prices on.
        if self.spec.data == 'fut' and t.get('index_entry') is not None:
            t['spot_entry'] = t['index_entry']
            t['index_entry'] = t['signal']['close']

    def _leave(self, t, ev, now) -> None:
        super()._leave(t, ev, now)
        if self.spec.data == 'fut':
            t['spot_exit'] = t.get('index_exit')
            t['index_exit'] = ev.get('index_close') or self._future_px() or t.get('index_exit')

    def _future_px(self) -> Optional[float]:
        """The front NIFTY future's last closed minute, for an exit no candle close decided."""
        try:
            from trading_app.service import multichart_service as mc
            rows = self._history_rows(mc.algo_provider(f'algo_{self.p.key}', self.username), _now().date())
            return round(float(rows[-1]['close']), 2) if rows else None
        except Exception as e:
            logger.debug(f'[{self.p.tag}] future price unavailable: {e}')
            return None

    def _book_if_settled(self, t) -> bool:
        if t.get('skipped'):                    # never bought: no history row, no P&L
            t['booked'] = True
            return False
        # A live leg whose broker SL-M filled leaves the trade 'open' with every leg flat: that is
        # the stop-loss, and the trade is over so the next candle's signal can re-enter.
        if t['status'] == 'open' and self._all_flat(t) and 'paper' not in (t.get('legs') or {}):
            spot = self._spot()
            # 4-5 read the NIFTY FUTURE, as `_leave` books them; the row keeps the spot beside it
            under = (self._future_px() or spot) if self.spec.data == 'fut' else spot
            t.update(status='closed', result=t.get('result') or 'Stop Loss', exit_time=_hhmm(_now()),
                     index_exit=under or t.get('index_exit'), pending_entry=False)
            if self.spec.data == 'fut':
                t['spot_exit'] = spot
            self._note(f"#{t['n']}: flat at the broker (stop-loss) — the trade is over")
        return super()._book_if_settled(t)


def ensure_running(username: str, source: str = '', p: SimpleProfile = None) -> bool:
    """Start the thread for the session if it is enabled and not running."""
    if not settings(username, p)['enabled']:
        return False
    now = _now()
    mins = now.hour * 60 + now.minute
    if now.weekday() >= 5 or not (9 * 60 <= mins < base._HARD_STOP_MIN):
        return False
    inst = get_instance(username, p)
    if inst and inst.is_running():
        return False
    logger.info(f'[{p.tag} {source}] starting thread for {username}')
    SimpleTraderAlgo(username, p).start()
    return True
