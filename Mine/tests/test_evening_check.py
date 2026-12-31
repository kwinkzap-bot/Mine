"""The evening check: the ⚖ Compare answers of every algo read into one message (2026-12-17). No broker, no network."""
from datetime import date, datetime

import pytest

from trading_app.service import evening_check as ec

DAY = date(2026, 12, 17)


def _t(**k):
    return {'side': 'BUY', 'status': 'closed', 'mode': 'paper', 'entry_time': '11:18', 'exit_time': '11:50',
            'entry_premium': 100.0, 'exit_premium': 110.0, 'index_entry': 1, 'index_exit': 2, **k}


def _b(**k):
    t = _t(**k)
    t.pop('mode'); t.pop('status')
    return t


def _r(*rows, **k):
    return {'basis': 'option', 'lot': 20, 'enabled': True, 'ran': True, 'mode': 'paper', 'warning': None,
            'rows': [{'diffs': [], 'live': a, 'backtest': b, 'status': s} for a, b, s in rows], **k}


def _read(*rows, key='st1', **k):
    return ec.read(key, 'Algo', _r(*rows, **k))


def test_the_same_trade_is_no_problem_and_its_rupees_are_counted():
    a = _read((_t(), _b(exit_premium=112.0), 'fill'), (_t(), _b(), 'match'))
    assert (a['trades'], a['same'], a['problems'], a['live'], a['backtest']) == (2, 2, [], 400.0, 440.0)


@pytest.mark.parametrize('live,bt,status,said', [
    (None, _b(), 'backtest_only', 'missed, the backtest entered at 11:18'),
    (_t(), None, 'live_only', 'live traded, the backtest did not'),
    (_t(status='missed', entry_time=None, reason='too far past'), _b(), 'differs', 'too far past'),
    (_t(status='failed', entry_time=None, reason='margin'), None, 'live_only', 'order failed: margin'),
    (_t(status='failed', entry_time=None, reason='margin'), _b(), 'differs', 'order failed: margin'),
])
def test_what_must_be_looked_at(live, bt, status, said):
    (p,) = _read((live, bt, status))['problems']
    assert said in p['what'] and not p['real']


@pytest.mark.parametrize('live,bt,status', [
    (_t(status='missed', entry_time=None, reason='expired'), None, 'live_only'),                    # neither side traded
    (_t(status='missed', entry_time=None, reason='RBI blackout (10:00-10:15)'), _b(), 'differs'),   # the user's own rule
    (None, _b(), 'not_running'),
])
def test_what_is_not_a_problem(live, bt, status):
    a = _read((live, bt, status))
    assert a['problems'] == [] and a['trades'] == 0


def test_a_late_order_counts_the_minutes_it_crossed_and_stock_option_has_its_own_limit():
    assert _read((_t(entry_lag=4), _b(), 'match'))['problems'] == []
    assert '11 s' in _read((_t(entry_lag=11), _b(), 'fill'))['problems'][0]['what']
    assert '63 s' in _read((_t(entry_lag=3, entry_time='11:19'), _b(), 'match'))['problems'][0]['what']
    assert _read((_t(entry_lag=14, sid='x'), _b(), 'match'), key='so1')['problems'] == []
    assert _read((_t(entry_lag=25, sid='x', entry_time='11:19'), _b(), 'match'), key='so1')['lags'][0][0] == 25


def test_open_or_unpriced_trades_stay_out_of_both_totals():
    a = _read((_t(status='open', exit_premium=None), _b(), 'match'), (_t(), _b(exit_premium=None), 'match'))
    assert (a['live'], a['backtest'], a['uncounted']) == (0.0, 0.0, 2)


def test_stock_and_stock_option_rupees():
    eq = _read((_t(side='SELL', index_entry=100, index_exit=98, qty=50), None, 'live_only'), key='tmf', basis='equity')
    so = _read((_t(lot=500, points=-1.5), None, 'live_only'), key='so1', lot=None)
    assert eq['live'] == 100 and so['live'] == -750


def test_an_algo_that_is_on_but_never_ran_is_named():
    assert 'did not run today' in _read(ran=False)['problems'][0]['what']
    assert _read(ran=False, enabled=False)['problems'] == []


def _build(answers):
    return ec.build(DAY, 'u', [(k, k.upper()) for k in answers], lambda k, u: _raise(answers[k]))


def _raise(x):
    if isinstance(x, Exception):
        raise x
    return x


def test_the_message_for_a_good_day_a_quiet_day_and_a_bad_one():
    assert _build({'st1': _r((_t(), _b(), 'match'))})['title'] == '✅ Evening check 17 Dec: all 1 trades match the backtest'
    assert 'no trades' in _build({'st1': _r()})['title']
    r = _build({'st1': _r((None, _b(), 'backtest_only')), 'st2': _r((_t(mode='live'), None, 'live_only'), mode='live'),
                'st3': LookupError('Fyers is not logged in'), 'st4': LookupError('Fyers is not logged in')})
    assert r['title'] == '⚠️ Evening check 17 Dec: 2 to look at, 2 algos not checked'
    body = r['text'].split('\n')
    first = next(l for l in body if l.startswith(('🔴', '•')))
    assert first.startswith('🔴 REAL MONEY ST2')                     # real money before paper
    assert 'Not checked: ST3, ST4 (Fyers is not logged in)' in r['text'] and 'Real money: 1 trade, live +₹200, backtest +₹0' in body


def test_a_missed_trade_of_an_algo_that_is_live_now_is_real_money():
    assert _read((None, _b(), 'backtest_only'), mode='live')['problems'][0]['real']


def test_once_a_day_again_only_after_errors_and_no_second_message_for_the_same_words(monkeypatch, tmp_path):
    from trading_app.app.routes import api
    sent, answer = [], {'x': LookupError('login')}
    monkeypatch.setattr(ec, 'DIR', tmp_path)
    monkeypatch.setattr(ec, 'enabled', lambda u: True)
    monkeypatch.setattr(ec, 'algos', lambda u: [('st1', 'A')])
    monkeypatch.setattr(ec, 'send', lambda u, r: sent.append(r['title']))
    monkeypatch.setattr(api, '_compare_today', lambda k, u: _raise(answer['x']))
    ec.run_once('u', DAY); ec.run_once('u', DAY)
    assert len(sent) == 1 and 'not checked' in sent[0]
    answer['x'] = _r((_t(), _b(), 'match'))
    assert ec.run_once('u', DAY) and len(sent) == 2
    assert ec.run_once('u', DAY) is None and len(sent) == 2
    monkeypatch.setattr(ec, 'enabled', lambda u: False)
    assert ec.run_once('u', date(2026, 12, 18)) is None


def test_the_comparison_needs_no_web_request(monkeypatch):
    """The page and the check share api._compare_today; the check has no Flask session to ask for the user."""
    from trading_app.app.routes import api
    from trading_app.service import multichart_service as mc
    asked = []

    class Feed:
        def historical_data(self, *a, **k):
            return []
    monkeypatch.setattr(mc, 'algo_provider', lambda ctx, user: asked.append(user) or Feed())
    assert api._compare_live_feed_today('algo_st8', 'NIFTY', '2026-12-17', 'u') is None and asked == ['u']
    assert api._compare_today('nope', 'u') is None


def test_it_can_not_order():
    src = open(ec.__file__).read()
    for word in ('place_order', '_dispatch_order', 'get_kite', 'modify_order', 'cancel_order'):
        assert word not in src


@pytest.mark.parametrize('day, runs', [((2026, 12, 25), 0), ((2026, 12, 24), 1), ((2026, 12, 26), 0)])
def test_it_does_not_run_on_a_market_holiday(monkeypatch, day, runs):
    """Christmas 2026 is a Friday: the check named 42 algos as not run."""
    from trading_app.app import scheduler as sch
    ran = []

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(*day, 16, 5)
    monkeypatch.setattr(sch, 'datetime', Clock)
    monkeypatch.setattr(ec, 'run_once', lambda user: ran.append(user))
    s = sch.MarketScheduler.__new__(sch.MarketScheduler)
    s._algo_username = lambda: 'u'
    s._run_evening_check()
    assert len(ran) == runs
