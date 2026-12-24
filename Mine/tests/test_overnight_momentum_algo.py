"""🌙 Overnight Momentum live: the thread books the backtest's trades, the order path on a made-up broker, settings, routes, the two rows."""
import os
import sys
from datetime import date, datetime, timedelta

import pytest

sys.path.insert(0, os.path.dirname(__file__))
import overnight_replay as R  # noqa: E402
import test_stock_option_algo as T  # noqa: E402
from route_app import build_route_app  # noqa: E402
from trading_app.algo.overnight_momentum import overnight_momentum_algo as ov  # noqa: E402
from trading_app.Backtest import btst_momentum_engine as bme  # noqa: E402
from trading_app.service import btst_momentum_data as bmd  # noqa: E402
from trading_app.service.overnight_momentum_set import ROWS  # noqa: E402

D1, D2 = date(2026, 6, 10), date(2026, 6, 11)
Z1 = {'instance': 1, 'type': 'zerodha', 'lots': 2, 'active': True, 'tradable': True, 'why': None, 'name': 'Z1'}


@pytest.fixture(autouse=True)
def plain(monkeypatch, tmp_path):
    monkeypatch.setattr(ov, 'STATE_FILE', str(tmp_path / 'state.json'))
    monkeypatch.setattr(ov, 'HISTORY_FILE', str(tmp_path / 'history.json'))
    monkeypatch.setattr(ov, 'settings', lambda u: dict(ov.DEFAULTS))
    monkeypatch.setattr(ov, 'accounts', lambda u: [])
    monkeypatch.setattr(ov, 'is_trading_day', lambda d: True)
    monkeypatch.setattr('trading_app.app.utils.event_blackout.blocked', lambda *a: None)


def bars(px, n=75):
    """{'HH:MM': price from then on} → flat 5-minute bars."""
    out, now = [], None
    for i in range(n):
        m = bme.OPEN_MIN + 5 * i
        now = px.get(bme.hm(m), now)
        out.append((m, now, now, now, now))
    return out


def day(ce, morning=None, **kw):
    """One NIFTY day: a CE that costs 60 at 09:20 and a PE that never moves."""
    idx = {m: 100.0 for m in range(bme.OPEN_MIN, 930, 5)}
    marks = {'CE': bme.Marked(100, 60.0, bars(ce), bars(morning or {'09:15': 70})), 'PE': bme.Marked(100, 60.0, bars({'09:15': 60}), bars({'09:15': 60}))}
    return bme.DayData(**{**dict(day=D1, next_day=D2, expiry=date(2026, 6, 16), marked=marks, spot={D1: idx, D2: idx}, prev_high=100.5, prev_low=99.0, avg5=100.0,
                                 vix={m: 15.0 for m in idx}, vix_avg=15.0), **kw})


UP = {'09:15': 60, '09:40': 88, '09:41': 88, '09:45': 91}


def go(d, cls=R.Algo, days=(D1, D2)):
    a = cls({'NIFTY': [d]}, ROWS[:1])
    R.run(a, days)
    return a


def side(a, s='CE', symbol='NIFTY'):
    return a.state['day']['sides'][symbol][s]


def test_bought_at_50_pct_up_and_sold_next_morning():
    a = go(day(UP))
    t, = a.booked
    assert (t['entry_premium'], t['exit_premium'], t['result'], t['mode']) == (91, 70, 'Sold 09:20', 'paper')
    assert t['entry_time'][:16] == '2026-06-10 09:45' and t['exit_time'][:16] == '2026-06-11 09:20' and t['option_type'] == 'CE'
    assert not a.state['positions']


@pytest.mark.parametrize('ce, morning, why, on', [
    ({**UP, '13:00': 44}, None, 'Stop loss', '2026-06-10 13:00'),
    ({**UP, '15:00': 300}, None, 'Booked 15:25', '2026-06-10 15:25'),
    (UP, {'09:15': 30}, 'Stop loss', '2026-06-11 09:15')])
def test_the_ways_out(ce, morning, why, on):
    t, = go(day(ce, morning)).booked
    assert (t['result'], t['exit_time'][:16]) == (why, on)


@pytest.mark.parametrize('kw', [dict(prev_high=102.0), dict(avg5=101.0), dict(vix_avg=14.0)])
def test_each_filter_stops_the_buy_for_the_day(kw):
    a = go(day(UP, **kw), days=(D1,))
    assert not a.state['positions'] and side(a)['status'] == 'filtered' and side(a)['read_at_buy']


def test_a_filter_that_cannot_be_read_blocks_the_buy():
    a = go(day(UP, vix={}), days=(D1,))
    assert not a.state['positions'] and side(a)['status'] == 'missed' and 'VIX' in side(a)['why']


def test_expiry_day_is_skipped_on_nifty():
    a = go(day(UP, is_expiry=True), days=(D1,))
    assert not a.state['positions'] and side(a)['why'] == 'expiry day: no trade'


def test_no_buy_in_an_event_window(monkeypatch):
    monkeypatch.setattr('trading_app.app.utils.event_blackout.blocked', lambda now, who: 'RBI policy')
    a = go(day(UP), days=(D1,))
    assert not a.state['positions'] and side(a)['why'] == 'RBI policy'


def test_no_rise_by_1030_ends_the_day():
    a = go(day({'09:15': 60, '10:30': 95}), days=(D1,))
    assert not a.state['positions'] and side(a)['status'] == 'none' and 'no rise' in side(a)['why']


def test_a_price_far_past_the_buy_price_is_not_chased():
    a = go(day({'09:15': 60, '09:45': 120}), days=(D1,))
    assert not a.state['positions'] and side(a)['status'] == 'missed'


def at(a, hhmm, sec=3, d=D1):
    a.now = datetime.combine(d, datetime.strptime(hhmm, '%H:%M').time(), R.IST) + timedelta(seconds=sec)
    a.tick(a.now)


def test_started_after_the_rise_it_is_missed_not_bought_late():
    a = R.Algo({'NIFTY': [day(UP)]}, ROWS[:1])
    for i in range(20):
        at(a, '10:05', 3 + 3 * i)
    assert not a.state['positions'] and side(a)['status'] == 'missed'


def test_a_rise_and_a_stop_between_two_polls_are_found_in_the_minute_candles():
    a = R.Algo({'NIFTY': [day({'09:15': 60})]}, ROWS[:1])
    for i in range(12):
        at(a, '09:20', 3 + 5 * i)
    t = side(a)['tsym']
    a.opt[t][D1][9 * 60 + 22] = (60, 92, 60, 60)                      # up and back inside 09:22, never seen by a poll
    for i in range(4):
        at(a, '09:23', 3 + 5 * i)
    p, = a.state['positions'].values()
    assert p['tsym'] == t and p['sl'] == 45.0
    a.opt[t][D1][9 * 60 + 25] = (60, 60, 44, 60)
    at(a, '09:25')
    assert a.state['positions']
    for i in range(4):
        at(a, '09:26', 3 + 5 * i)
    assert not a.state['positions'] and a.booked[0]['result'] == 'Stop loss'


# ── live orders, against a made-up broker ──

class Live(R.Algo):
    def __init__(self, days, rows, fill=None):
        super().__init__(days, rows)
        self.fills, self.orders, self.net, self.sent, self.book_ok = list(fill or []), {}, {}, [], True

    _save_state = ov.OvernightMomentumAlgo._save_state
    _find_order, _cancel, _order_state, _broker_nets = T.Broker._find_order, T.Broker._cancel, T.Broker._order_state, T.Broker._broker_nets

    def _send_order(self, inst, symbol, tsym, action, qty, price, tag):
        assert ov.load_state()['positions'], 'the order must be on disk before it is sent'
        how = self.fills.pop(0) if self.fills else 1
        oid, done = f'O{len(self.orders) + 1}', 0 if self.fills is None or how in ('reject', 'stuck') else 20 if how == 'lost' else int(qty * how)
        self.orders[oid] = {'tag': tag, 'how': how, 'done': done, 'px': price, 'cancelled': False, 'qty': qty}
        self.net[tsym] = self.net.get(tsym, 0) + (done if action == 'BUY' else -done)
        self.sent.append((action, qty, price))
        return {'success': False, 'error': 'timed out'} if how == 'lost' else {'success': True, 'order_id': oid}


@pytest.fixture
def live(monkeypatch):
    monkeypatch.setattr(ov, 'settings', lambda u: {**ov.DEFAULTS, 'mode': 'live'})
    monkeypatch.setattr(ov, 'accounts', lambda u: [Z1])


def test_live_round_trip(live):
    a = go(day(UP), Live)
    t, = a.booked
    assert t['mode'] == 'live' and a.sent == [('BUY', 20, 91), ('SELL', 20, 70)] and not any(a.net.values())
    assert t['legs']['1']['exit'] == 70 and t['pnl'] == -420


def test_a_rejected_buy_is_not_tried_again(live):
    a = go(day(UP), lambda d, r: Live(d, r, ['reject']), days=(D1,))
    assert len(a.sent) == 1 and not a.state['positions'] and side(a)['status'] == 'missed'


def test_a_refused_sale_is_retried_until_flat(live, monkeypatch):
    monkeypatch.setattr(ov.so, '_REFUSED_SECS', 0)
    a = go(day(UP), lambda d, r: Live(d, r, [1, 'reject', 1]))
    assert [s[0] for s in a.sent] == ['BUY', 'SELL', 'SELL'] and not any(a.net.values()) and len(a.booked) == 1


def test_a_live_position_is_sold_at_its_broker_after_the_tab_goes_to_paper(live, monkeypatch):
    a = Live({'NIFTY': [day(UP)]}, ROWS[:1])
    R.run(a, (D1,))
    monkeypatch.setattr(ov, 'settings', lambda u: {**ov.DEFAULTS, 'enabled': False})
    monkeypatch.setattr(ov, 'accounts', lambda u: [])
    R.run(a, (D2,))
    assert a.sent[-1][0] == 'SELL' and not any(a.net.values()) and not a.state['positions']


def test_live_needs_an_account(monkeypatch):
    monkeypatch.setattr(ov, 'settings', lambda u: {**ov.DEFAULTS, 'mode': 'live'})
    assert ov.mode('x') == 'paper'
    monkeypatch.setattr(ov, 'accounts', lambda u: [Z1])
    assert ov.mode('x') == 'live'


def test_settings_are_refused_not_clamped():
    assert ov.clean_settings({'broker': 1, 'active': True, 'lots': 2}) == {'BROKER_1_OVN_ACTIVE': 'true', 'BROKER_1_OVN_LOTS': '2'}
    assert ov.clean_settings({'mode': 'live'}) == {'OVN_MODE': 'live'} and ov.clean_settings({'lots': 3}) == {'OVN_LOTS': '3'}
    for bad in ({'mode': 'x'}, {'lots': 0}, {'lots': 99}, {'lots': 'x'}, {'broker': 0, 'active': True}, {'broker': 1, 'lots': 1.5}):
        with pytest.raises(ValueError):
            ov.clean_settings(bad)


def test_an_unreadable_state_file_raises_instead_of_forgetting_a_position():
    with open(ov.STATE_FILE, 'w') as f:
        f.write('{"positions": {')
    with pytest.raises(ValueError):
        ov.load_state()


def test_yesterdays_figures_are_the_backtests(monkeypatch):
    """before() / vix_before() on a day whose own candles are not in the store yet = what the backtest later reads for it."""
    days = [date(2026, 5, 4) + timedelta(days=i) for i in range(30) if (date(2026, 5, 4) + timedelta(days=i)).weekday() < 5]
    import pandas as pd
    rows = [(datetime(d.year, d.month, d.day, 9, 15) + timedelta(minutes=5 * j), 100 + i + j / 10) for i, d in enumerate(days) for j in range(75)]
    m = pd.DataFrame([{'open': v, 'high': v + 1, 'low': v - 1, 'close': v} for _, v in rows], index=pd.DatetimeIndex([t for t, _ in rows]))
    m.index.name = 'date'
    from trading_app.Backtest import minute_candle_store as store
    cut = [None]
    monkeypatch.setattr(store, '_load_disk', lambda key: {'df': m if cut[0] is None else m[m.index.date < cut[0]]})
    want, vix = bmd._index_days('NIFTY'), bmd._vix_days(days[0], days[-1])
    for i, d in enumerate(days[12:], 12):
        cut[0] = d
        last, *got = bmd.before('NIFTY', d)
        assert last == days[i - 1] and got == pytest.approx(list(want[d]))
        assert bmd.vix_before(d) == (days[i - 1], pytest.approx(vix[d][1]))


def test_the_two_rows_are_valid_backtest_settings():
    assert [r['symbol'] for r in ROWS] == ['NIFTY', 'SENSEX'] and all(set(r['params']) <= set(bme.DEFAULTS) for r in ROWS)


def test_the_event_group():
    from trading_app.app.utils import event_blackout as eb
    assert eb.group_of('Overnight') == 'ovn' and 'ovn' in dict(eb.GROUPS)


def test_routes(monkeypatch):
    monkeypatch.setattr(ov, 'ensure_running', lambda *a, **k: False)
    from trading_app.app.utils.user_env import UserEnvManager
    saved = {}
    monkeypatch.setattr(UserEnvManager, 'save_user_vars', staticmethod(lambda u, d: saved.update(d) or True))
    app = build_route_app()
    app.secret_key = 't'
    c, url = app.test_client(), '/api/algo/overnight-momentum/'
    assert c.get(url + 'status').status_code == 401
    with c.session_transaction() as s:
        s['user_authenticated'], s['username'] = True, 'T'
    a = R.Algo({'NIFTY': [day(UP)]}, ROWS[:1])
    R.run(a, (D1,))
    ov.so._write_json(ov.STATE_FILE, a.state)
    d = c.get(url + 'status').get_json()
    assert d['success'] and not d['running'] and d['mode'] == 'paper' and [r['id'] for r in d['rows']] == ['NIFTY', 'SENSEX']
    assert d['positions'][0]['entry_premium'] == 91 and d['positions'][0]['pnl'] == 0
    post = lambda path, **b: c.post(url + path, json=b)
    assert post('settings', lots=2).status_code == 200 and saved == {'OVN_LOTS': '2'} and post('settings', mode='x').status_code == 400
    assert '1 open' in post('stop').get_json()['message'] and saved['OVN_ENABLED'] == 'false'
    assert post('start').status_code == 200 and saved['OVN_ENABLED'] == 'true'
    assert post('square-off').status_code == 400 and post('square-off', all=True).status_code == 400          # not running
    ov.so._write_json(ov.HISTORY_FILE, [{'net': 1}, {'net': 2}])
    assert [t['net'] for t in c.get(url + 'history').get_json()['trades']] == [2, 1]
    r = c.get('/api/algo/backtest-defs/ovn').get_json()
    assert [x['body']['sell_at'] for x in r['rows']] == ['09:20', '11:15']
