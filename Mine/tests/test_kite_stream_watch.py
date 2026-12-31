"""Zerodha's stream, watch only: candles from ticks, the evening comparison, and that nothing can reach an order."""
import ast
import json
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd
import pytest

from trading_app.service import kite_stream_watch as k

SRC = Path(k.__file__).resolve().parents[1]
DAY = date(2026, 12, 17)


def at(hms, ms=0):
    return datetime.strptime(f'{DAY} {hms}', '%Y-%m-%d %H:%M:%S') + timedelta(milliseconds=ms)


@pytest.fixture(autouse=True)
def scratch(monkeypatch, tmp_path):
    monkeypatch.setattr(k, 'DIR', tmp_path / 'ks')


def test_no_algo_reads_it_and_it_cannot_order():
    users = [str(p.relative_to(SRC)) for p in SRC.rglob('*.py')
             if 'kite_stream_watch' in p.read_text(errors='ignore') and p.name != 'kite_stream_watch.py']
    assert users == ['app/scheduler.py']
    tree = ast.parse(Path(k.__file__).read_text())
    called = {getattr(n.func, 'attr', getattr(n.func, 'id', '')) for n in ast.walk(tree) if isinstance(n, ast.Call)}
    assert not [c for c in called if 'order' in c or c in ('_enter', '_leave', 'ensure_running')]


def _feed_minute(b, hhmm, prices):
    out = []
    for i, p in enumerate(prices):
        s = int(i * 60 / len(prices))
        out.append(b.add(p, at(f'{hhmm}:{s:02d}'), at(f'{hhmm}:{s:02d}', 300)))
    return [o for o in out if o]


def test_ticks_become_a_candle_and_the_next_minute_proves_it_complete():
    b = k.MinuteBuilder('NIFTY')
    assert _feed_minute(b, '10:00', [100, 103, 98, 101, 102, 102, 101, 101.5, 100, 100.5]) == []
    done = b.add(105, at('10:01:00'), at('10:01:00', 400))
    assert done == {'s': 'NIFTY', 't': '10:00', 'o': 100, 'h': 103, 'l': 98, 'c': 100.5, 'n': 10,
                    'ready': 0.4, 'partial': False}


def test_a_spike_between_two_ticks_is_in_the_candle():
    b = k.MinuteBuilder('NIFTY')
    b.add(100, at('10:00:00'), at('10:00:00'), 110, 90)
    b.add(101, at('10:00:05'), at('10:00:05'), 112, 90)          # the session's high moved to 112 in between
    c = b.close(at('10:01:00'))
    assert (c['h'], c['l']) == (112, 100)


def test_a_minute_seen_in_part_is_marked():
    b = k.MinuteBuilder('NIFTY')
    b.add(100, at('10:00:30'), at('10:00:30'))                    # connected half way through
    assert b.close(at('10:01:00'))['partial']
    b.add(100, at('10:01:00'), at('10:01:00'))
    b.add(100, at('10:01:40'), at('10:01:40'))                    # 40 s without a tick
    assert b.add(100, at('10:02:00'), at('10:02:00'))['partial']


def test_yesterdays_price_and_late_ticks_are_not_candles():
    b = k.MinuteBuilder('NIFTY')
    assert b.add(99, at('15:29:59') - timedelta(days=1), at('09:01:00')) is None and b.cur is None
    b.add(100, at('10:01:00'), at('10:01:00'))
    b.add(50, at('10:00:59'), at('10:01:01'))
    assert b.cur['l'] == 100


class _Ticker:
    MODE_FULL = 'full'

    def __init__(self, *a):
        self.modes = []

    def connect(self, threaded=False):
        pass

    def close(self):
        pass

    def subscribe(self, t):
        pass

    def set_mode(self, m, t):
        self.modes.append((m, list(t)))


def test_the_feed_asks_for_full_ticks_and_survives_a_bad_one():
    f = k.WatchFeed('key', 'tok', {'NIFTY': 11}, ticker_factory=_Ticker)
    f.start()
    f._on_connect(f._ticker)
    assert f._ticker.modes == [('full', [11])]
    f._on_ticks(None, [{'instrument_token': 11, 'last_price': 'x', 'exchange_timestamp': datetime.now()}, {}])
    assert not f.refused
    f._on_error(None, 1006, 'connection was closed uncleanly (WebSocket connection upgrade failed (403 - Forbidden))')
    assert f.refused


def _row(t, c=100.0, partial=False, ready=0.5, s='NIFTY'):
    return {'s': s, 't': t, 'o': c, 'h': c, 'l': c, 'c': c, 'n': 9, 'ready': ready, 'partial': partial}


def test_only_session_minutes_are_kept_and_a_whole_one_beats_a_cut_one():
    for r in (_row('09:07'), _row('15:30'), _row('10:00', 1, partial=True), _row('10:00', 2), _row('10:00', 3, partial=True)):
        k.write_minute(r, DAY)
    with open(k._path(DAY), 'a') as f:
        f.write('{"s": "NIF')                                     # the app died mid-line
    got = k.read_minutes(DAY)
    assert list(got['NIFTY']) == ['10:00'] and got['NIFTY']['10:00']['c'] == 2


def _ref():
    idx = pd.to_datetime([f'{DAY - timedelta(days=1)} 10:00', f'{DAY} 10:00', f'{DAY} 10:01', f'{DAY} 10:02'])
    return pd.DataFrame({**{c: [10.0, 100.0, 101.0, 102.0] for c in ('open', 'high', 'low', 'close')},
                         'volume': [0.0] * 4}, index=idx)


def test_the_streams_candles_take_the_place_of_todays_whole_ones():
    rows = {'10:00': _row('10:00', 100.5), '10:01': _row('10:01', 500, partial=True)}
    out, n = k.stream_frame(_ref(), rows, DAY)
    assert n == 1 and list(out['close']) == [10.0, 100.5, 101.0, 102.0]       # yesterday, the cut and the missed stay
    g = k.candle_gaps(_ref(), rows, DAY)
    assert (g['minutes'], g['stream']) == (3, 1) and g['diff']['close'] == {'median': 0.5, 'max': 0.5}
    assert g['ready']['median'] == 0.5


def _t(side, i, o='14:00'):
    return {'type': side, 'entry_time': f'{DAY} {i}', 'exit_time': f'{DAY} {o}'}


def test_trades_are_paired_by_side_and_time():
    rows = k.pair([_t('Long', '10:00'), _t('Short', '11:00'), _t('Long', '12:00'), _t('Long', '13:00')],
                  [_t('Long', '10:00'), _t('Short', '11:03'), _t('Long', '12:00', '14:03'), _t('Short', '13:00')])
    assert [r['status'] for r in rows] == ['same', 'entry differs', 'exit differs', 'missing', 'extra']


def _watcher(monkeypatch, token='tok', on=True):
    from trading_app.app.utils import trading_calendar as tc
    from trading_app.service import provider_logic as pl
    made = []

    class Kite:
        api_key = 'key'
        access_token = token

    class Feed(k.WatchFeed):
        def __init__(self, *a):
            super().__init__(*a, ticker_factory=_Ticker)
            made.append(self)

    kite = Kite()
    monkeypatch.setattr(pl, 'get_kite', lambda user=None, instance=None: kite)
    monkeypatch.setattr(tc, 'is_trading_day', lambda d: d.weekday() < 5)
    monkeypatch.setattr(k, '_tokens', lambda kt: {'NIFTY': 11})
    monkeypatch.setattr(k, 'enabled', lambda user='Mine': on)
    return k.Watcher(feed_cls=Feed), made, kite


def test_the_socket_is_up_only_in_the_session(monkeypatch):
    w, made, _ = _watcher(monkeypatch)
    for hms, up in (('08:59:00', False), ('09:00:00', True), ('12:00:00', True), ('15:31:00', False)):
        w.step(at(hms))
        assert (w.feed is not None) is up
    assert len(made) == 1
    w.step(at('10:00:00') + timedelta(days=2))                    # Saturday
    assert w.feed is None


def test_a_refused_login_waits_for_a_new_one(monkeypatch):
    w, made, kite = _watcher(monkeypatch)
    w.step(at('09:00:00'))
    made[0].refused = True
    w.step(at('09:00:05'))
    w.step(at('09:00:10'))
    assert w.feed is None and len(made) == 1
    kite.access_token = 'today'
    w.step(at('09:05:00'))
    assert w.feed is made[1]


def test_switched_off_it_does_nothing(monkeypatch):
    w, made, _ = _watcher(monkeypatch, on=False)
    k.write_minute(_row('10:00'), DAY)
    monkeypatch.setattr(k, 'save_report', lambda *a: pytest.fail('reported'))
    w.step(at('10:00:00'))
    w.step(at('16:00:00'))
    assert not made


def test_the_comparison_runs_once_in_the_evening(monkeypatch):
    w, _, _ = _watcher(monkeypatch)
    ran = []
    monkeypatch.setattr(k, 'save_report', lambda d, u: ran.append(d))
    w.step(at('15:55:00'))
    assert ran == []                                              # nothing was recorded that day
    k.write_minute(_row('10:00'), DAY)
    for hms in ('15:40:00', '15:50:00', '15:50:05', '18:00:00'):
        w.step(at(hms))
    assert ran == [DAY]


@pytest.mark.usefixtures('retired_specs')
def test_the_report_runs_the_strategies_own_engine_on_both(monkeypatch, tmp_path):
    from trading_app.algo.simple_trader import simple_trader_algo as sta
    from trading_app.service import live_vs_backtest as lvb
    monkeypatch.setattr(sta, 'PROFILES', {n: sta.PROFILES[n] for n in (1, 2, 4)})
    monkeypatch.setattr(k, '_live_delays', lambda d, day: {1: [{'decided': 3.0, 'bought': 4.0}]})
    seen = []

    def run(spec, s, minutes, candles, day, price=True):
        assert price is False                                     # no option is priced, no broker is asked
        c = float(minutes['close'].iloc[1])
        seen.append((spec.n, c))
        return {'trades': [_t('Long', '10:00' if c == 100 else '10:03')]}

    monkeypatch.setattr(lvb, 'backtest_simple', run)
    for t in ('10:00', '10:01', '10:02'):
        k.write_minute(_row(t, 100.5), DAY)
    r = k.report(DAY, reference=lambda *a: _ref())
    assert seen == [(1, 100.0), (1, 100.5), (2, 100.0), (2, 100.5)]
    assert r['signals'] == {'entry differs': 2} and r['live'] == {'entries': 1, 'decided': 3.0, 'bought': 4.0}
    assert r['errors'] == ['4: no stream candles for NIFTY-FUT']
    assert '0 of 2 trades the same' in k.headline(r) and json.dumps(r)


def test_live_delays_are_read_from_that_days_own_log(tmp_path):
    for n, d in ((3, DAY), (87, DAY - timedelta(days=1))):
        (tmp_path / f'simple_trader_{n}_state.json').write_text(json.dumps({
            'day': {'date': d.isoformat()},
            'log': [{'t': '10:00', 'text': '#1: bought 5.0 s after the 10:00 close (decided at 1.6 s)'}]}))
    assert k._live_delays(tmp_path, DAY) == {3: [{'decided': 1.6, 'bought': 5.0}]}
