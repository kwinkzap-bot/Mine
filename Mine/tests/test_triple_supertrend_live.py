"""3 SuperTrend live (specs 54-60 of the Simple Trader chassis, the /algo 3 SuperTrend tab): the live engine
takes the backtest's (triple_supertrend_engine.run_intraday) trades when it is fed the same minutes, and its
single decisions are the backtest's."""
import numpy as np
import pandas as pd
import pytest

from trading_app.Backtest.triple_supertrend_engine import run_intraday
from trading_app.service import simple_trader_live_engine as sim

# Retired from /algo on 2026-12-08 (sim.RETIRED); the engines still run as the 🏆 / ⭐ portfolio copies, so the
# live = backtest checks below keep holding them, on the specs as they were.
SPECS = {**sim.SPECS, **sim.RETIRED}


def _prof(n):
    from trading_app.algo.simple_trader import simple_trader_algo as a
    return a.PROFILES.get(n) or a.SimpleProfile(SPECS[n])


@pytest.fixture(autouse=True)
def _retired_specs_resolve(monkeypatch):
    """The live engine reads its spec back from SPECS by number; these tests run the retired specs as they were."""
    from trading_app.app.routes import api  # noqa: F401  the routes are made from SPECS as it loads: before the old ones are back
    for n, sp in sim.RETIRED.items():
        monkeypatch.setitem(sim.SPECS, n, sp)
from trading_app.service import triple_supertrend_live_engine as tsl

ANCHOR = pd.Timedelta(hours=9, minutes=15)
_DIR = {'both': 'both', 'long': 'buy', 'short': 'sell'}


def _minutes(days=30, seed=7):
    rng = np.random.default_rng(seed)
    out, px = [], 60000.0
    for d in pd.bdate_range('2026-03-02', periods=days):
        for k in range(375):
            o = px
            px = px + rng.normal(0, 14) + 4.0 * np.sin(k / 35.0 + d.day)
            hi, lo = max(o, px) + abs(rng.normal(0, 5)), min(o, px) - abs(rng.normal(0, 5))
            out.append((d + ANCHOR + pd.Timedelta(minutes=k), o, hi, lo, px))
    m = pd.DataFrame(out, columns=['date', 'open', 'high', 'low', 'close']).set_index('date')
    m['volume'] = 0
    return m


def _bars(m, bar):
    key = (m.index - ANCHOR).floor(f'{bar}min') + ANCHOR
    b = m.groupby(key).agg(open=('open', 'first'), high=('high', 'max'), low=('low', 'min'),
                           close=('close', 'last'), volume=('volume', 'sum'))
    b.index.name = 'date'
    return b


def _settings(n, **over):
    sp = SPECS[n]
    return dict(sp.fixed, **sp.params, max_trades=sp.max_trades, **over)


def _backtest(m, bars, s, bar, start, end):
    rr = float(s.get('rr') or 0)
    return [t for t in run_intraday(bars, m, start, end, bar, direction=_DIR[s['direction']], tol_pct=s['tol_pct'],
                                    min_wick_pct=s['min_wick_pct'], color=s['color'], confirm_days=s['confirm_days'],
                                    break_days=s['break_days'], buffer_pct=s['buffer_pct'], rr=rr if rr > 0 else None,
                                    vwap_side=bool(s.get('vwap_side')), min_adx=float(s.get('min_adx') or 0))
            if t['entry_time'][:10] >= start]


def _replay(m, bars, s, bar, start):
    """The live algo, minute by minute: the poll sees an armed level (or a target) as it is crossed, each
    closed minute is read, then the candle it closes; 15:15 squares off."""
    live, busy_days = [], set()
    for d in sorted({x for x in m.index.normalize() if str(x.date()) >= start}):
        day = tsl.new_day(str(d.date()))
        dm = m[(m.index >= d) & (m.index < d + pd.Timedelta(days=1))]

        def act(evs, when):
            for ev in evs:
                t = ev['trade']
                if ev['event'] == 'entry':
                    t['entry_min'] = when
                if ev['event'] == 'exit' and t['status'] == 'open':
                    t.update(status='closed', result=ev['reason'], exit_min=when)
        for ts, row in dm.iterrows():
            tm = ts.strftime('%Y-%m-%d %H:%M:%S')
            hm = ts.strftime('%H:%M')
            first_of_candle = ((ts - d - ANCHOR).total_seconds() / 60) % bar == 0
            for t in list(day['trades']):
                lg = t['type'] == 'Long'
                if t['status'] == 'armed':
                    gap = first_of_candle and (row.open > t['level'] if lg else row.open < t['level'])
                    if not gap and (row.high > t['level'] if lg else row.low < t['level']):
                        px = t['level'] + (0.01 if lg else -0.01)
                        act(tsl.on_price(day, px, hm, s, bar), tm)
                elif t['status'] == 'open' and t.get('target') is not None:
                    if row.high >= t['target'] if lg else row.low <= t['target']:
                        act(tsl.on_price(day, t['target'], hm, s, bar), tm)
            act(tsl.on_minute(day, {'ts': tm, 'open': row.open, 'high': row.high, 'low': row.low,
                                    'close': row.close}, s, bar), tm)
            close_at = ts + pd.Timedelta(minutes=1)
            if ((close_at - d - ANCHOR).total_seconds() / 60) % bar == 0:
                act(tsl.on_bar(day, bars[bars.index <= close_at - pd.Timedelta(minutes=bar)].iloc[-1000:], s, bar),
                    close_at.strftime('%Y-%m-%d %H:%M:%S'))
            if close_at.strftime('%H:%M') >= s['exit_cutoff']:
                for t in day['trades']:
                    if t['status'] == 'open':
                        t.update(status='closed', result='Square-off 15:15',
                                 exit_min=close_at.strftime('%Y-%m-%d %H:%M:%S'))
        live += [t for t in day['trades'] if t['status'] == 'closed']
        if any('one at a time' in (t.get('error') or '') for t in day['trades']):
            busy_days.add(str(d.date()))
    return live, busy_days


@pytest.mark.parametrize('n', [54, 56, 59, 60, 61])
def test_live_takes_the_backtests_trades_on_the_same_minutes(n):
    """Each row's own rule: every backtest trade is entered live at the same minute and side and leaves for the
    same reason at the same minute. They may part only on a day two setups waited at once — the backtest walks
    them in signal order, live takes the first to break."""
    s = _settings(n)
    bar = SPECS[n].bar
    m = _minutes()
    bars = _bars(m, bar)
    start, end = '2026-03-09', '2026-04-30'
    bt = _backtest(m, bars, s, bar, start, end)
    live, busy = _replay(m, bars, s, bar, start)
    assert len(bt) >= 3
    key = lambda e, t: (e[:16], t['type'])                                   # noqa: E731
    bk = {key(t['entry_time'], t): t for t in bt if t['entry_time'][:10] not in busy}
    lk = {key(t['entry_min'], t): t for t in live if t['entry_min'][:10] not in busy}
    assert set(bk) == set(lk)
    for k in bk:
        assert bk[k]['exit_reason'] == lk[k]['result'], k
        assert bk[k]['exit_time'][:16] == lk[k]['exit_min'][:16], k


def _armed(rr=3.0, long=True, break_days=2):
    s = {'rr': rr, 'exit_cutoff': '15:15', 'entry_end': '15:00', 'max_trades': 10, 'direction': 'both',
         'break_days': break_days}
    day = tsl.new_day('2026-03-02')
    t = {'n': 1, 'type': 'Long' if long else 'Short', 'status': 'armed', 'signal_bar': '2026-03-02 10:00:00',
         'break_start': 605, 'break_end': 605 + 5 * break_days, 'level': 100.0 if long else 90.0,
         'stop_line': 90.0 if long else 100.0, 'risk': 10.0, 'rr': rr, 'signal': {'close': 99.0}}
    day['trades'].append(t)
    return day, t, s


def test_a_poll_through_the_level_enters_and_the_target_waits_for_the_next_candle():
    day, t, s = _armed(rr=3.0)
    assert tsl.on_price(day, 100.0, '10:06', s) == []                 # strictly through, as the backtest's `>`
    ev = tsl.on_price(day, 100.5, '10:06', s)
    assert [e['event'] for e in ev] == ['entry'] and t['status'] == 'open' and t['target'] == 130.0
    assert (t['entry_bar_start'], t['entry_bar_end']) == (605, 610)
    assert tsl.on_price(day, 131.0, '10:08', s) == []                 # the entry candle: no target yet
    ev = tsl.on_price(day, 130.0, '10:10', s)
    assert ev[0]['event'] == 'exit' and ev[0]['reason'] == 'Target' and day['busy_until'] == '2026-03-02 10:10:00'


def test_a_short_breaks_below_and_a_run_past_the_level_is_not_chased():
    day, t, s = _armed(long=False)
    ev = tsl.on_price(day, 89.9, '10:07', s, candle_open=91.0)
    assert ev[0]['event'] == 'entry' and t['target'] == 60.0
    day, t, s = _armed()
    tsl.on_price(day, 106.0, '10:06', s, candle_open=99.0)                              # 6 pts past a 10-pt risk
    assert t['status'] == 'missed'


def test_a_break_candle_opening_past_the_level_is_a_gap_and_not_taken():
    day, t, s = _armed()
    tsl.on_minute(day, {'ts': '2026-03-02 10:05:00', 'open': 101.0, 'high': 102, 'low': 100.5, 'close': 101.5}, s)
    assert t['status'] == 'expired' and 'gap' in t['error']


def test_a_first_poll_past_the_level_asks_for_the_candles_open():
    """SENSEX 2026-12-22: the 09:20 candle opened 83,005.40 under an 83,019.09 level; the poll at 09:20:01 read that as the
    break and five rows sold on a gap the backtest skips."""
    def short():
        day, t, s = _armed(long=False)
        return day, t, s
    day, t, s = short()
    assert tsl.needs_open(day, 89.0, '10:05') and tsl.on_price(day, 89.0, '10:05', s) == [] and t['status'] == 'armed'
    tsl.on_price(day, 89.0, '10:05', s, candle_open=89.5)                       # it opened past the level: a gap
    assert t['status'] == 'expired' and 'gap' in t['error']
    day, t, s = short()
    assert tsl.on_price(day, 89.0, '10:05', s, candle_open=90.5)[0]['event'] == 'entry'    # a real break, seconds in
    day, t, s = short()
    tsl.on_price(day, 90.4, '10:05', s)                                         # seen on the near side first
    assert not tsl.needs_open(day, 89.9, '10:05') and tsl.on_price(day, 89.9, '10:05', s)[0]['event'] == 'entry'
    day, t, s = short()                                                         # the open never came: the closed minute settles it
    tsl.on_price(day, 89.0, '10:05', s)
    tsl.on_minute(day, {'ts': '2026-03-02 10:05:00', 'open': 89.5, 'high': 89.6, 'low': 88.8, 'close': 89.0}, s)
    assert t['status'] == 'expired'
    day, t, s = short()
    tsl.on_price(day, 90.4, '10:05', s)
    assert tsl.needs_open(day, 89.0, '10:10')                                   # each candle's open is its own question


def test_the_thread_reads_the_forming_candles_open(paper54):
    a = _FakeAlgo('u', _prof(54), _minutes(days=1))
    a.now = pd.Timestamp('2026-03-02 09:20:02').tz_localize(IST).to_pydatetime()
    rows = [{'date': pd.Timestamp('2026-03-02 09:19').tz_localize(IST), 'open': 5.0}]
    asked = []
    a._today_minutes = lambda d: asked.append(1) or rows
    assert a._candle_open(a.now) is None and a._candle_open(a.now) is None and len(asked) == 1     # not served yet; not hammered
    a._open_read = (*a._open_read[:2], a._open_read[2] - 60)
    rows.append({'date': pd.Timestamp('2026-03-02 09:20').tz_localize(IST), 'open': 7.0})
    assert a._candle_open(a.now) == 7.0 and a._candle_open(a.now) == 7.0 and len(asked) == 2


def test_the_window_runs_out_and_nothing_enters_after_it():
    day, t, s = _armed(break_days=1)
    assert tsl.on_price(day, 101.0, '10:10', s) == []
    assert t['status'] == 'armed'


def _trend_bars(n=60):
    """A steady up-move: all three SuperTrends green under the price."""
    idx = pd.date_range('2026-03-02 09:15', periods=n, freq='5min')
    c = 60000 + np.arange(n) * 10.0
    return pd.DataFrame({'open': c - 3, 'high': c + 4, 'low': c - 6, 'close': c, 'volume': 0}, index=idx)


def test_the_entry_candle_closing_under_a_line_is_invalid_and_a_later_close_under_the_far_line_is_the_stop():
    bars = _trend_bars()
    s = {'rr': 0, 'exit_cutoff': '15:15', 'entry_end': '15:00', 'max_trades': 10, 'direction': 'both',
         'tol_pct': 0, 'min_wick_pct': 0, 'color': 'any', 'confirm_days': 0, 'break_days': 1, 'buffer_pct': 0}
    day = tsl.new_day('2026-03-02')
    last = bars.index[-1]
    t = {'n': 1, 'type': 'Long', 'status': 'open', 'signal_bar': '2026-03-02 13:00:00', 'level': 1.0,
         'risk': 1.0, 'rr': None, 'target': None, 'entry_bar_start': last.hour * 60 + last.minute,
         'entry_bar_end': last.hour * 60 + last.minute + 5, 'signal': {}}
    day['trades'].append(t)
    day['last_minute'] = '2026-03-02 23:59:00'                          # its minutes were read
    crash = bars.copy()
    crash.iloc[-1, crash.columns.get_loc('close')] = 50000.0
    crash.iloc[-1, crash.columns.get_loc('low')] = 49990.0
    ev = tsl.on_bar(day, crash, s, 5)
    assert ev[0]['event'] == 'exit' and ev[0]['reason'] == 'Invalid (same day)'
    day = tsl.new_day('2026-03-02')
    t = {k: v for k, v in t.items() if k != 'exit_decided'}
    t.update(entry_bar_start=t['entry_bar_start'] - 5, status='open')
    day['trades'].append(t)
    day['last_minute'] = '2026-03-02 23:59:00'
    ev = tsl.on_bar(day, crash, s, 5)
    assert ev[0]['reason'] == 'ST stop' and day['busy_until'] == last.strftime('%Y-%m-%d %H:%M:%S')


def test_specs_54_to_60_are_the_seven_ticked_rows():
    assert sim.TST_TABS == []
    assert all(n in sim.RETIRED for n in range(54, 67))   # off /algo since 2026-12-08 (test_simple_trader_live)
    assert [SPECS[n].tab for n in range(54, 61)] == [
        'SENSEX - Both - 5m - #2', 'SENSEX - Both - 5m - #21', 'SENSEX - Both - 5m - #24', 'SENSEX - Sell - 5m - #31',
        'SENSEX - Sell - 5m - #34', 'SENSEX - Sell - 5m - #37', 'SENSEX - Sell - 5m - #40']
    rows = {n: (SPECS[n].fixed['direction'], SPECS[n].params['tol_pct'], SPECS[n].params['min_wick_pct'],
                SPECS[n].fixed['color'], SPECS[n].params['confirm_days'], SPECS[n].params['break_days'],
                SPECS[n].params['buffer_pct'], SPECS[n].params['rr']) for n in range(54, 61)}
    assert rows == {54: ('both', 0.1, 0.0, 'match', 1, 1, 0.02, 0.0), 55: ('both', 0.0, 0.0, 'match', 0, 2, 0.05, 3.0),
                    56: ('both', 0.0, 40.0, 'any', 0, 2, 0.05, 3.0), 57: ('short', 0.0, 0.0, 'match', 0, 2, 0.0, 0.0),
                    58: ('short', 0.0, 0.0, 'match', 0, 1, 0.0, 0.0), 59: ('short', 0.0, 0.0, 'match', 0, 2, 0.05, 3.0),
                    60: ('short', 0.0, 0.0, 'match', 0, 1, 0.0, 3.0)}
    for n in range(54, 61):
        sp = SPECS[n]
        assert (sp.symbol, sp.bar, sp.premium, sp.sl_pct, sp.kind) == ('SENSEX', 5, 500, 0, 'tst')
        assert (sp.fixed['entry_end'], sp.fixed['exit_cutoff']) == ('15:00', '15:15')
        assert (sp.fixed['vwap_side'], sp.fixed['min_adx']) == (False, 0)      # priced without the trend filters


def test_spec_61_is_the_nifty_boards_row_2_with_the_trend_filters():
    """2026-12-03: the NIFTY board's row #2, 3-minute, VWAP side + ADX > 20 on (re-run equal to its 1,855 trades;
    2,980 with the filters off — they are part of the row)."""
    sp = SPECS[61]
    assert (sp.symbol, sp.bar, sp.premium, sp.kind, sp.tab) == ('NIFTY', 3, 250, 'tst', 'NIFTY - Both - 3m - #2')
    assert (sp.fixed['direction'], sp.fixed['color'], sp.fixed['vwap_side'], sp.fixed['min_adx']) == ('both', 'match', True, 20)
    assert {k: sp.params[k] for k in ('tol_pct', 'min_wick_pct', 'confirm_days', 'break_days', 'buffer_pct', 'rr')} == \
        {'tol_pct': 0.1, 'min_wick_pct': 0.0, 'confirm_days': 0, 'break_days': 2, 'buffer_pct': 0.02, 'rr': 3.0}
    assert 'VWAP' in sp.rule and 'ADX(14) above 20' in sp.rule


def test_specs_62_to_66_are_the_banknifty_boards_ticked_rows():
    """2026-12-04: the five rows ticked on the BANKNIFTY board (VWAP side + ADX > 20, square-off 14:15): #12 is
    all five 3-minute. Entries stop at the square-off, as the backtest's entry_end = min(15:00, square-off)."""
    assert [SPECS[n].tab for n in range(62, 67)] == [
        'BANKNIFTY - Both - 3m - #12', 'BANKNIFTY - Sell - 3m - #25', 'BANKNIFTY - Sell - 3m - #26',
        'BANKNIFTY - Sell - 3m - #27', 'BANKNIFTY - Sell - 3m - #29']
    rows = {n: (SPECS[n].bar, SPECS[n].fixed['direction'], SPECS[n].params['tol_pct'],
                SPECS[n].params['min_wick_pct'], SPECS[n].fixed['color'], SPECS[n].params['confirm_days'],
                SPECS[n].params['break_days'], SPECS[n].params['buffer_pct'], SPECS[n].params['rr'])
            for n in range(62, 67)}
    assert rows == {62: (3, 'both', 0.1, 0.0, 'match', 2, 1, 0.02, 3.0), 63: (3, 'short', 0.1, 40.0, 'any', 2, 1, 0.05, 3.0),
                    64: (3, 'short', 0.1, 40.0, 'any', 1, 1, 0.05, 3.0), 65: (3, 'short', 0.1, 25.0, 'any', 1, 1, 0.05, 3.0),
                    66: (3, 'short', 0.1, 40.0, 'any', 2, 1, 0.05, 2.0)}
    for n in range(62, 67):
        sp = SPECS[n]
        assert (sp.symbol, sp.premium, sp.sl_pct, sp.kind) == ('BANKNIFTY', 500, 0, 'tst')
        assert (sp.fixed['entry_end'], sp.fixed['exit_cutoff']) == ('14:15', '14:15')
        assert (sp.fixed['vwap_side'], sp.fixed['min_adx']) == (True, 20)
        assert '14:15' in sp.rule and '15:15' not in sp.rule
    assert SPECS[54].fixed['exit_cutoff'] == '15:15'                   # the earlier rows keep 15:15


def test_a_signal_the_trend_filters_drop_arms_nothing():
    """The same candles with the filters off arm setups the filters (VWAP side, ADX above 99) refuse."""
    s = _settings(54)
    m = _minutes()
    bars = _bars(m, 5)
    armed = {True: 0, False: 0}
    for filt in (False, True):
        ss = dict(s, vwap_side=filt, min_adx=99 if filt else 0)
        for d in sorted({x for x in bars.index.normalize() if str(x.date()) >= '2026-03-09'})[:10]:
            day = tsl.new_day(str(d.date()))
            for ts in bars.index[(bars.index >= d) & (bars.index < d + pd.Timedelta(days=1))]:
                armed[filt] += sum(e['event'] == 'armed' for e in tsl.on_bar(day, bars[bars.index <= ts], ss, 5))
            if filt:
                assert all(t['status'] != 'armed' for t in day['trades'])
    assert armed[False] > 0 and armed[True] == 0


def test_the_settings_label_and_flags_of_a_tst_tab(monkeypatch):
    from trading_app.algo.simple_trader import simple_trader_algo as algo
    from trading_app.app.routes import api
    monkeypatch.setattr(algo, '_uvar', lambda u, name, default='': {'ST56_COLOR': 'match'}.get(name, default))
    monkeypatch.setattr(algo.base, '_uvar', lambda u, name, default='': default)
    s = algo.settings('u', _prof(56))
    assert s['mode'] == 'paper' and s['direction'] == 'both' and s['bar'] == 5 and s['color'] == 'match'
    assert s['confirm_days'] == 0 and isinstance(s['break_days'], int) and s['rr'] == 3.0
    assert _prof(54).label == '3 SuperTrend · SENSEX - Both - 5m - #2'
    assert _prof(60).instrument == 'BFO' and _prof(60).pfx == 'ST60'
    assert _prof(66).label == '3 SuperTrend · BANKNIFTY - Sell - 3m - #29' and _prof(66).instrument == 'NFO'
    s66 = algo.settings('u', _prof(66))
    assert s66['entry_end'] == s66['exit_cutoff'] == '14:15' and s66['vwap_side'] is True and s66['premium'] == 500
    assert _prof(61).label == '3 SuperTrend · NIFTY - Both - 3m - #2' and _prof(61).instrument == 'NFO'
    s61 = algo.settings('u', _prof(61))
    assert s61['bar'] == 3 and s61['vwap_side'] is True and s61['min_adx'] == 20 and s61['premium'] == 250
    assert s['vwap_side'] is False and s['min_adx'] == 0


# ── the thread, in paper mode (Simple Trader chassis, profile 54) ─────────────────────────────

from datetime import timedelta, timezone  # noqa: E402

from trading_app.algo.simple_trader import simple_trader_algo as algo  # noqa: E402

IST = timezone(timedelta(hours=5, minutes=30))


class _FakeAlgo(algo.SimpleTraderAlgo):
    def __init__(self, username, profile, minutes):
        super().__init__(username, profile)
        self.m, self.now, self.alerts = minutes, None, []

    def _closed(self):
        return self.m[self.m.index < pd.Timestamp(self.now.replace(tzinfo=None)).floor('min')]

    def _today_minutes(self, today):
        c = self._closed()
        c = c[c.index.date == today]
        return [{'date': ts.tz_localize(IST), 'open': r.open, 'high': r.high, 'low': r.low, 'close': r.close}
                for ts, r in c.iterrows()]

    def _bars(self, today, now):
        c = self._closed()
        c = c[c.index >= pd.Timestamp(today) - pd.Timedelta(days=14)]
        b = _bars(c, self.spec.bar)
        return b[b.index + pd.Timedelta(minutes=self.spec.bar) <= pd.Timestamp(now.replace(tzinfo=None)).floor('min')]

    def _spot(self):
        c = self._closed()
        return float(c['close'].iloc[-1]) if len(c) else None

    def _premium(self, strike, option_type):
        return 500.0

    def _chain_step(self):
        return 100

    def _kite_premiums(self, strikes, option_type):
        return {}

    def _alert(self, *a, **k):
        self.alerts.append(a)


@pytest.fixture()
def paper54(tmp_path, monkeypatch):
    monkeypatch.setattr(algo, '_DIR', str(tmp_path))
    env = {'ST54_MODE': 'paper'}
    fake = lambda u, name, default='': env.get(name, default)          # noqa: E731
    monkeypatch.setattr(algo, '_uvar', fake)
    monkeypatch.setattr(algo.base, '_uvar', fake)
    monkeypatch.setattr(algo.base, 'accounts', lambda u, p=None: [])
    monkeypatch.setattr(algo.base, '_flag', lambda u, name, default='false': False)
    return env


def test_the_paper_thread_takes_the_backtests_trades_minute_by_minute(paper54):
    """The real tick loop (candles, the minute reads, the poll, the paper legs, the history) over whole days,
    ticked a few seconds after every minute: every trade the backtest takes on those days is taken, in paper,
    off the same signal candle and side, ends for the same reason, and is booked."""
    m = _minutes(days=24, seed=3)
    pr = _prof(54)
    s = dict(pr.spec.fixed, **algo.settings('u', pr))
    days = sorted({str(d.date()) for d in m.index})[-8:]
    bt = _backtest(m, _bars(m, 5), s, 5, days[0], days[-1])
    a = _FakeAlgo('u', pr, m)
    taken, busy = [], set()
    for d in days:
        for k in range(1, 376):
            a.now = (pd.Timestamp(f'{d} 09:15') + pd.Timedelta(minutes=k, seconds=3)).to_pydatetime().replace(tzinfo=IST)
            a.tick(a.now)
        taken += [t for t in a.state['day']['trades'] if t['status'] == 'closed']
        busy |= {d for t in a.state['day']['trades'] if 'one at a time' in (t.get('error') or '')}
    reason = {'Square-off 15:15': 'Time Exit'}
    want = {(t['signal_date'][:16], t['type'], reason.get(t['exit_reason'], t['exit_reason']))
            for t in bt if t['entry_time'][:10] not in busy}
    got = {(t['signal_bar'][:16], t['type'], t['result']) for t in taken if t['signal_bar'][:10] not in busy}
    assert want and want == got
    assert all(t['legs']['paper']['entry'] == 500.0 and t['mode'] == 'paper' for t in taken)
    assert len(algo.load_history(pr)) >= len(want)
