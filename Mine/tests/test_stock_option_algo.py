"""Stock Option live algo: the thread books the backtest's trades, the order path never doubles or oversells, the set store and routes."""
import json
import os
import sys
from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, os.path.dirname(__file__))
import stock_option_replay as R  # noqa: E402
from route_app import build_route_app  # noqa: E402
from trading_app.algo.stock_option import stock_option_algo as so  # noqa: E402
from trading_app.Backtest import cpr_stack_engine as cse  # noqa: E402
from trading_app.service import cpr_stack_live_engine as eng  # noqa: E402
from trading_app.service import stock_option_set as sos  # noqa: E402

P5 = dict(near_pct=0.6, narrow_pct=0.6, st_period=7, st_mult=2, rr=1.5, max_trades=2, exclude_more=False, entry_rule='break')
P60 = dict(P5, near_pct=3, narrow_pct=3, rr=2)


@pytest.fixture(autouse=True)
def plain(monkeypatch):
    """No env file, no account, no disk state between ticks."""
    monkeypatch.setattr(so, 'settings', lambda u, s='1': dict(so.DEFAULTS))
    monkeypatch.setattr(so, 'accounts', lambda u, s='1': [])


def walk(seed, days=110, start='2026-03-02'):
    """A quiet random walk, so CPRs stack often and break often."""
    rng = np.random.default_rng(seed)
    out, px = [], 1000.0
    for d in pd.bdate_range(start, periods=days):
        if not so.is_trading_day(d.date()):
            continue
        c = px * np.exp(np.cumsum(rng.normal(0, 0.00035, 375)))
        o = np.concatenate(([px], c[:-1]))
        out.append(pd.DataFrame({'open': o, 'high': np.maximum(o, c) * 1.0001, 'low': np.minimum(o, c) * 0.9999, 'close': c, 'volume': 1},
                                index=pd.date_range(f'{d.date()} 09:15', periods=375, freq='1min')))
        px = c[-1]
    return eng.frame(pd.concat(out))


def row(tf, **kw):
    return sos.clean({'symbol': 'ABC', 'timeframe': tf, 'label': 'ABC', 'params': {**(P5 if tf == '5minute' else P60), **kw}})


@pytest.mark.parametrize('seed', [1, 2])
def test_5_minute_replay_is_the_backtest(seed):
    m, r = walk(seed, 90), row('5minute')
    days = sorted(set(m.index.date))[70:]
    w = m[m.index >= pd.Timestamp(days[0]) - pd.Timedelta(days=eng.WARMUP_DAYS)]
    bt = cse.run(eng.candles(w, 5), w, str(days[0]), str(days[-1]), 5, **eng.params_of(r))
    live = R.replay(R.Algo({'ABC': m}, [r]), days)
    assert bt and [(t['signal_date'], t['direction']) for t in bt] == [(t['signal_candle'], t['side']) for t in live]
    for b, t in zip(bt, live):
        gap = abs((pd.Timestamp(b['exit_time'][:16]) - pd.Timestamp(t['exit_time'][:16])).total_seconds())
        assert gap <= 120, (b['exit_time'], b['exit_reason'], t['exit_time'], t['result'])
        assert t['mode'] == 'paper' and t['charges'] == 103 and t['option_type'] == ('CE' if t['side'] == 'BUY' else 'PE')
        assert t['net'] == pytest.approx((t['exit_premium'] - t['entry_premium']) * 100 - 103, abs=1.01)


def test_1_hour_trades_are_carried_and_mostly_the_backtests():
    m, r = walk(5, 150), row('60minute')
    days = sorted(set(m.index.date))[60:]
    w = m[m.index >= pd.Timestamp(days[0]) - pd.Timedelta(days=eng.WARMUP_DAYS)]
    bt = cse.run(eng.candles(w, 60), w, str(days[0]), str(days[-1]), 60, **eng.params_of(r))
    a = R.Algo({'ABC': m}, [r], expiries=[days[0] + timedelta(days=10 * k) for k in range(1, 20)])
    live = R.replay(a, days)
    keys = {(t['signal_candle'], t['side']) for t in live} | {(p['entry_candle'], p['side']) for p in a.state['positions'].values()}
    same = keys & {(t['signal_date'], t['direction']) for t in bt}
    assert len(bt) >= 3 and len(same) >= 0.6 * len(bt)               # the day's last candle is judged at 15:28, not on its final close
    carried = [t for t in live if t['entry_time'][:10] != t['exit_time'][:10]]
    assert carried


# ── the order path, against a made-up broker ──

class Broker(R.Algo):
    """Fills what `fill` says of each order: a share of it, 'reject', 'stuck' (never answers) or 'lost' (no order id)."""

    def __init__(self, fill=None, **kw):
        idx = pd.date_range('2026-06-10 09:15', periods=375, freq='1min')
        m = eng.frame(pd.DataFrame({'open': 1000.0, 'high': 1001.0, 'low': 999.0, 'close': 1000.0, 'volume': 1}, index=idx))
        super().__init__({'ABC': m}, [], expiries=[date(2026, 6, 30), date(2026, 7, 28)], **kw)
        self.now = datetime(2026, 6, 10, 11, 0, 5, tzinfo=so._IST)
        self.fills = list(fill or [])
        self.orders, self.net, self.sent = {}, {}, []
        self.ask = self.bid = 100.0
        self.book_ok = True

    def _quote(self, key):
        return {'last_price': self.bid, 'depth': {'buy': [{'price': self.bid, 'quantity': 1000}], 'sell': [{'price': self.ask, 'quantity': 1000}]}}

    def _send_order(self, inst, symbol, tsym, action, qty, price, tag):
        assert so.load_state()['positions'], 'the order must be on disk before it is sent'
        how = self.fills.pop(0) if self.fills else 1
        oid = f'O{len(self.orders) + 1}'
        done = 0 if how in ('reject', 'stuck') else 100 if how == 'lost' else int(qty * how)
        self.orders[oid] = {'tag': tag, 'how': how, 'done': done, 'px': price, 'cancelled': False, 'qty': qty}
        self.net[tsym] = self.net.get(tsym, 0) + (done if action == 'BUY' else -done)
        self.sent.append((action, tsym, qty, price))
        return {'success': False, 'error': 'timed out'} if how == 'lost' else {'success': True, 'order_id': oid}

    def _find_order(self, inst, tag):
        return (True, next((k for k, o in self.orders.items() if o['tag'] == tag), None)) if self.book_ok else (False, None)

    def _cancel(self, inst, oid):
        self.orders[oid]['cancelled'] = True

    def _order_state(self, inst, oid):
        o = self.orders[oid]
        if o['how'] == 'reject':
            return 'REJECTED', 0, 0.0
        if o['how'] == 'stuck' or (o['done'] < o['qty'] and not o['cancelled']):
            return 'PENDING', 0, 0.0
        return 'DONE', o['done'], o['px']

    def _broker_nets(self, inst):
        return dict(self.net)

    def enter(self, sid='1'):
        self._base['ABC'] = self.m['ABC']
        self.state.setdefault('day', {'date': '2026-06-10', 'taken': {}, 'seen': {}, 'busy': {}, 'notes': {}})
        self._enter({**row('5minute'), 'set': sid, 'set_name': 'Set ' + sid, 'id': sid + '-x'}, {'side': 'BUY', 'px': 1000.0, 'line': 990.0, 'target': 1015.0, 'level': 998.0, 'candle': '2026-06-10 10:55'}, self.now)
        return next((p for p in self.state['positions'].values() if p['set'] == sid), None)

    def leave(self, p):
        self._begin_exit(p['id'], p, 'ST stop', self.now)


@pytest.fixture
def live(monkeypatch):
    monkeypatch.setattr(so, 'settings', lambda u, s='1': {**so.DEFAULTS, 'mode': 'live'})
    monkeypatch.setattr(so, 'accounts', lambda u, s='1': [{'instance': 1, 'type': 'zerodha', 'lots': 2, 'active': True, 'tradable': True, 'why': None, 'name': 'Z1'}])


def held(p):
    return sum(p['accounts']['1']['held'].values())


def test_live_round_trip(live):
    a = Broker()
    p = a.enter()
    assert p['mode'] == 'live' and held(p) == 200 and a.sent == [('BUY', p['tsym'], 200, 100.0)] and p['expiry'] == '2026-06-30'
    a.bid = 110.0
    a.leave(p)
    t = so.load_history()[-1]
    assert a.net[p['tsym']] == 0 and not a.state['positions']
    assert (t['pnl'], t['charges'], t['net'], t['legs']['1']['exit']) == (2000.0, 158.0, 1842.0, 110.0)


def test_a_part_fill_is_topped_up_and_never_doubled(live):
    a = Broker([0.5, 1])
    p = a.enter()
    assert held(p) == 200 == a.net[p['tsym']] and [s[2] for s in a.sent] == [200, 100]


def test_a_buy_does_not_chase(live):
    a = Broker([0, 0, 0])
    q = a._quote
    a._quote = lambda k: (setattr(a, 'ask', a.ask * 1.02), q(k))[1]
    assert a.enter() is None and len(a.sent) == 2 and not a.net.get(a.sent[0][1])
    assert 'did not fill' in next(iter(a.state['day']['notes'].values()))


def test_a_rejected_buy_leaves_nothing_behind(live):
    a = Broker(['reject'])
    assert a.enter() is None and len(a.sent) == 1 and any('rejected' in t for _c, t, _s in a.alerts)


def test_an_answer_lost_on_the_way_is_found_by_its_tag(live):
    a = Broker(['lost'])
    p = a.enter()
    assert held(p) == 100 == a.net[p['tsym']] and len(a.sent) == 1


def test_no_new_order_while_the_last_one_is_unknown(live):
    a = Broker(['lost'])
    a.book_ok = False
    p = a.enter()
    assert p and p['accounts']['1']['working'] and len(a.sent) == 1
    a.leave(p)
    assert len(a.sent) == 1 and a.state['positions']                 # nothing sold blind
    a.book_ok = True
    a._finish_exit(p['id'], p, a.now)
    assert a.net[p['tsym']] == 0 and not a.state['positions']


def test_yesterdays_unresolved_order_is_read_off_the_position(live):
    a = Broker(['lost'])
    a.book_ok = False
    p = a.enter()
    a.now += timedelta(days=1)
    a.leave(p)
    assert a.net[p['tsym']] == 0 and not a.state['positions']


def test_a_refused_exit_is_kept_and_retried(live):
    a = Broker([1, 'reject', 1])
    p = a.enter()
    a.leave(p)
    assert held(p) == 200 and a.state['positions'] and not so.load_history()
    a._finish_exit(p['id'], p, a.now)
    assert len(a.sent) == 2                                           # waits before it tries again
    p['accounts']['1']['hold_until'] = 0
    a._finish_exit(p['id'], p, a.now)
    assert a.net[p['tsym']] == 0 and len(so.load_history()) == 1


def test_a_position_closed_by_hand_is_never_sold_short(live, monkeypatch):
    a = Broker()
    p = a.enter()
    a.net[p['tsym']] = 0
    a.leave(p)
    assert a.state['positions'] and len(a.sent) == 1                  # one reading is not believed yet
    t0 = so._time.time()
    monkeypatch.setattr(so._time, 'time', lambda: t0 + 10)
    a._finish_exit(p['id'], p, a.now)
    assert not a.state['positions'] and len(a.sent) == 1 and a.net[p['tsym']] == 0
    assert so.load_history()[-1]['legs']['1']['unconfirmed']


def test_a_live_position_is_sold_at_its_broker_after_the_tab_goes_to_paper(live, monkeypatch):
    a = Broker()
    p = a.enter()
    monkeypatch.setattr(so, 'settings', lambda u, s='1': dict(so.DEFAULTS))
    monkeypatch.setattr(so, 'accounts', lambda u, s='1': [])
    a.leave(p)
    assert a.net[p['tsym']] == 0 and so.load_history()[-1]['mode'] == 'live'


def on_expiry(a, p):
    p['positional'], p['checked'] = True, '2026-06-30 14:15'
    a.now = datetime(2026, 6, 30, 15, 16, 5, tzinfo=so._IST)


def test_a_trade_still_on_at_expiry_moves_to_the_next_contract(live):
    a = Broker()
    p = a.enter()
    old, strike = p['tsym'], p['strike']
    on_expiry(a, p)
    a.now = a.now.replace(minute=15)
    a._rolls(a.now)
    assert p['tsym'] == old                                           # not before 15:16
    a.now = a.now.replace(minute=16)
    a.bid = a.ask = 120.0
    a._rolls(a.now)
    assert p['expiry'] == '2026-07-28' and p['strike'] == strike and p['rolls'] == 1
    assert [s[0] for s in a.sent] == ['BUY', 'SELL', 'BUY'] and a.net == {old: 0, p['tsym']: 200}
    a._rolls(a.now)
    assert len(a.sent) == 3
    a.bid = 130.0
    a.leave(p)
    t = so.load_history()[-1]
    assert t['pnl'] == 6000.0 and t['charges'] == 2 * 158 and t['contracts'] == [old, p['tsym']]


def test_a_roll_whose_sale_is_refused_buys_nothing(live):
    a = Broker([1, 'reject'])
    p = a.enter()
    on_expiry(a, p)
    a._rolls(a.now)
    assert len(a.sent) == 2 and held(p) == 200 and p['rolls'] == 0
    p['accounts']['1']['hold_until'] = 0
    a._rolls(a.now)
    assert p['rolls'] == 1 and held(p) == 200


def test_a_roll_whose_purchase_is_refused_ends_the_trade(live):
    a = Broker([1, 1, 'reject'])
    p = a.enter()
    on_expiry(a, p)
    a._rolls(a.now)
    assert not a.state['positions'] and not any(a.net.values()) and so.load_history()[-1]['result'] == 'Expiry (not rolled)'


def test_a_wide_or_empty_book_is_not_entered(live):
    a = Broker()
    a.bid = 80.0
    assert a.enter() is None and not a.sent
    a = Broker()
    a._quote = lambda k: {'last_price': 100.0, 'depth': {}}
    assert a.enter() is None and not a.sent


def test_a_wide_book_is_asked_again_until_the_two_minutes_are_up(live):
    """2026-12-22: 4 entries were given up on one quote taken seconds after the candle's close."""
    r = {**row('5minute'), 'set': '1', 'set_name': 'Set 1', 'id': '1-x'}
    for narrows in (True, False):
        a = Broker()
        a._rows, a._enabled = [r], lambda rows: rows
        a.bid = 80.0
        assert a.enter() is None and '1-x' in a.state['day']['waiting'] and not a.state['day']['taken']
        a.now += timedelta(seconds=5)
        a.bid = 100.0
        a._retry_wide(a.now)
        assert not a.sent                                                   # not before _WIDE_SECS
        a.bid = 100.0 if narrows else 80.0
        for _ in range(14):
            a.now += timedelta(seconds=10)
            a._retry_wide(a.now)
        assert not a.state['day']['waiting'] and a.state['day']['taken'] == {'1-x': 1}
        assert len([x for x in a.sent if x[0] == 'BUY']) == (1 if narrows else 0)
        assert ('not taken' in a.state['day']['notes']['1-x']) is not narrows


def test_a_restart_in_the_middle_of_an_entry_keeps_what_filled(live):
    a = Broker()
    p = a.enter()
    saved = json.loads(json.dumps(a.state))
    saved['positions'][p['id']]['entering'] = True
    b = Broker()
    b.state, b.net, b.orders = saved, a.net, a.orders
    b._ltps = lambda keys: {k: 1000.0 if '|' not in k else 100.0 for k in keys}
    b._watch(b.now)
    q = b.state['positions'][p['id']]
    assert not q['entering'] and held(q) == 200 and not b.sent


# ── settings, the set, the routes ──

def test_live_needs_an_account(monkeypatch):
    monkeypatch.setattr(so, 'settings', lambda u, s='1': {**so.DEFAULTS, 'mode': 'live'})
    assert so.mode('T') == 'paper'
    monkeypatch.setattr(so, 'accounts', lambda u, s='1': [{'tradable': True}])
    assert so.mode('T') == 'live'


def test_settings_are_refused_not_clamped():
    assert so.clean_settings({'broker': 1, 'active': True, 'lots': 2}) == {'BROKER_1_SO_LOTS': '2', 'BROKER_1_SO_ACTIVE': 'true'}
    assert so.clean_settings({'mode': 'live', 'lots': 3, 'max_gap_pct': 5}) == {'SO_MODE': 'live', 'SO_LOTS': '3', 'SO_MAX_GAP_PCT': '5.0'}
    for bad in ({'mode': 'real'}, {'lots': 0}, {'lots': 1.5}, {'broker': 1, 'lots': 99}, {'max_gap_pct': 'x'}):
        with pytest.raises(ValueError):
            so.clean_settings(bad)


GOOD = {'symbol': 'sbin', 'timeframe': '5minute', 'params': P5}


def test_one_bad_strategy_refuses_the_whole_set():
    assert [r['symbol'] for r in sos.replace('T', '1', [GOOD, GOOD])['rows']] == ['SBIN']
    for bad in ({**GOOD, 'symbol': '../x'}, {**GOOD, 'timeframe': 'day'}, {**GOOD, 'params': {**P5, 'rr': 99}}, {**GOOD, 'params': {**P5, 'entry_end': '15:20'}}):
        with pytest.raises(ValueError):
            sos.replace('T', '1', [GOOD, bad])
    assert len(sos.get('T', '1')['rows']) == 1 and sos.rows('Other') == []


def test_sets_are_separate_and_an_id_is_never_given_out_twice():
    assert [(x['id'], x['rows']) for x in sos.sets('T')] == [('1', [])]
    with pytest.raises(ValueError):
        sos.remove('T', '1')
    sos.replace('T', '1', [GOOD])
    two = sos.add('T', ' Low  DD ', [GOOD, {**GOOD, 'symbol': 'OIL'}])
    assert (two['id'], two['name']) == ('2', 'Low DD')
    assert sorted(r['id'][:2] for r in sos.rows('T')) == ['1-', '2-', '2-'] and len({r['id'] for r in sos.rows('T')}) == 3
    for bad in ('low dd', '', 'x' * 41):
        with pytest.raises(ValueError):
            sos.add('T', bad, [GOOD])
    sos.rename('T', '2', 'Five')
    sos.remove('T', '2')
    assert sos.add('T', 'Again', [GOOD])['id'] == '3'
    with pytest.raises(ValueError):
        sos.replace('T', '2', [GOOD])


def test_each_set_has_its_own_env_flags(monkeypatch):
    monkeypatch.undo()
    env = {'BROKER_1_TYPE': 'zerodha', 'BROKER_1_ACTIVE': 'true', 'SO2_MODE': 'live', 'BROKER_1_SO2_ACTIVE': 'true', 'BROKER_1_SO2_LOTS': '3', 'SO2_LOTS': '2'}
    monkeypatch.setattr(so, '_uvar', lambda u, n, d='': env.get(n, d))
    from trading_app.app.routes import api
    monkeypatch.setattr(api, 'is_broker_active', lambda u, i: True)
    assert (so.mode('T', '1'), so.mode('T', '2'), so.mode('T', '3')) == ('paper', 'live', 'paper')
    assert so.accounts('T', '2')[0]['lots'] == 3 and not so.accounts('T', '1')[0]['active'] and so.settings('T', '2')['lots'] == 2
    assert so.clean_settings({'mode': 'live', 'broker': 1, 'active': True}, '2') == {'SO2_MODE': 'live', 'BROKER_1_SO2_ACTIVE': 'true'}
    assert so.paper_flags('T', '2') == {'SO2_MODE': 'paper', 'SO2_ENABLED': 'true', 'BROKER_1_SO2_ACTIVE': 'false'}


def test_two_sets_hold_the_same_contract_apart(live):
    a = Broker()
    p, q = a.enter('1'), a.enter('2')
    assert p['tsym'] == q['tsym'] and a.net[p['tsym']] == 400
    a.leave(p)
    assert a.net[q['tsym']] == 200 and held(q) == 200 and list(a.state['positions'].values()) == [q]
    a.leave(q)
    assert a.net[q['tsym']] == 0 and [t['set'] for t in so.load_history()] == ['1', '2']


def test_yesterdays_lost_order_is_not_credited_with_the_other_sets_lots(live):
    a = Broker([1, 'lost'])
    p = a.enter('1')
    a.book_ok = False
    q = a.enter('2')
    a.now += timedelta(days=1)
    a.leave(q)
    assert q['accounts']['1']['fills'][0]['qty'] == 100 and a.net[p['tsym']] == 200 == held(p)


def test_a_stock_another_set_holds_can_be_skipped(live, monkeypatch):
    monkeypatch.setattr(so, 'settings', lambda u, s='1': {**so.DEFAULTS, 'mode': 'live', 'skip_held': s == '2'})
    a = Broker()
    assert a.enter('1') and a.enter('2') is None and a.enter('3')
    assert 'already holds' in a.state['day']['notes']['2-x']


def test_square_off_all_is_one_sets(live):
    a = Broker()
    p, q = a.enter('1'), a.enter('2')
    assert a.request_square_off(None, '2') == 1 and a._manual == {q['id']}
    assert a.request_square_off(None, '') == 0 and a.request_square_off(p['id']) == 1


def test_every_combined_strategy_can_be_sent():
    path = os.path.join(os.path.dirname(so.__file__), '..', '..', 'app', 'utils', 'bt_combined_strategies.json')
    if not os.path.exists(path):
        pytest.skip('no list')
    for user in json.load(open(path)).values():
        for it in user['items']:
            sent = sos.clean({'symbol': it['symbol'], 'timeframe': it['params']['timeframe'], 'params': it['params']})['params']
            for k, v in sent.items():
                assert k not in it['params'] or it['params'][k] in (None, v), (it['symbol'], k)


def test_routes(monkeypatch):
    monkeypatch.setattr(so, 'ensure_running', lambda *a, **k: False)
    app = build_route_app()
    app.secret_key = 't'
    c = app.test_client()
    url = '/api/algo/stock-option/'
    assert c.get(url + 'status').status_code == 401
    with c.session_transaction() as s:
        s['user_authenticated'], s['username'] = True, 'T'
    from trading_app.app.utils.user_env import UserEnvManager
    saved = {}
    monkeypatch.setattr(UserEnvManager, 'save_user_vars', staticmethod(lambda u, d: saved.update(d) or True))
    monkeypatch.setattr(UserEnvManager, 'save_user_var', staticmethod(lambda u, k, v: saved.update({k: v}) or True))
    rows = [{'symbol': 'SBIN', 'timeframe': '60minute', 'params': P60, 'bt': {'trades': 9, 'win': 60, 'net': 5000}}]
    post = lambda path, **b: c.post(url + path, json=b)
    assert post('set', rows=rows).status_code == 400                  # a page from before the sub-tabs
    assert post('set', action='replace', set='1', rows=rows).get_json()['mode'] == 'paper'
    r = post('set', action='new', name='Low DD', rows=rows).get_json()
    assert r['set'] == '2' and saved['SO2_MODE'] == 'paper'
    d = c.get(url + 'status?set=2').get_json()
    assert d['name'] == 'Low DD' and d['rows'][0]['bt']['net'] == 5000 and d['rows'][0]['id'].startswith('2-') and not d['running']
    assert [x['name'] for x in c.get(url + 'status').get_json()['sets']] == [sos.FIRST, 'Low DD']
    assert c.get(url + 'status?set=9').status_code == 404
    assert post('settings', set='2', lots=2).status_code == 200 and saved['SO2_LOTS'] == '2' and 'SO_LOTS' not in saved
    assert post('settings', lots=2).status_code == 400 and post('settings', set='2', mode='x').status_code == 400
    assert post('stop', set='2').status_code == 200 and saved['SO2_ENABLED'] == 'false' and post('stop').status_code == 400
    assert post('square-off').status_code == 400 and post('square-off', all=True).status_code == 400
    assert post('square-off', set='2', all=True).status_code == 409
    so._write_json(so.STATE_FILE, {'positions': {'x': {'set': '2'}}})
    assert post('set', action='remove', set='2').status_code == 400   # it holds something
    so._write_json(so.STATE_FILE, {})
    assert post('set', action='rename', set='2', name='Two').get_json()['name'] == 'Two'
    assert post('set', action='remove', set='2').status_code == 200 and len(sos.sets('T')) == 1
    x = sos.get('T', '1')
    cap = {'from': '2023-01-01', 'to': '2026-12-16', 'all': dict(count=1, trades=9, priced=4, peak=8000, dd=2000.456, net=5000, sum=8000, at='2025-01-01 09:20')}
    figs = {f"1-{x['rows'][0]['id']}": {'cap': 8000, 'dd': 900, 'est': 1, 'net': 1}}
    assert post('set', action='capital', set='1', sent_at='old', capital=cap, bt=figs).status_code == 400      # replaced meanwhile
    assert post('set', action='capital', set='1', sent_at=x['sent_at'], capital=cap, bt=figs).status_code == 200
    d = c.get(url + 'status?set=1').get_json()
    assert d['capital']['all']['dd'] == 2000.46 and d['rows'][0]['bt'] == {'trades': 9, 'win': 60, 'net': 5000, 'cap': 8000, 'dd': 900, 'est': 1}
    assert post('set', action='replace', set='1', rows=rows, capital={'all': {'peak': 'x'}}).status_code == 400
    assert post('set', action='replace', set='1', rows=rows, capital=cap).status_code == 200 and sos.get('T', '1')['capital']['to'] == '2026-12-16'
    post('set', action='replace', set='1', rows=rows)
    assert sos.get('T', '1')['capital'] is None
    so._write_json(so.HISTORY_FILE, [{'set': '1', 'set_name': 'old', 'net': 1}, {'set': '2', 'set_name': 'Two', 'net': 2}])
    assert [t['set_name'] for t in c.get(url + 'history').get_json()['trades']] == ['Two', sos.FIRST]
    assert len(c.get(url + 'history?set=1').get_json()['trades']) == 1


def test_the_event_blackout_group(monkeypatch):
    from trading_app.app.utils import event_blackout as eb
    assert eb.group_of('StockOption') == 'so' and 'so' in dict(eb.GROUPS)
    monkeypatch.setattr(eb, 'blocked', lambda now, who: 'RBI')
    a = Broker()
    assert a.enter() is None and not a.state['day']['taken']         # takes no slot, as in the backtest


def test_the_last_look_waits_for_the_1527_minute_before_taking_a_thin_feed():
    """INDHOTEL 2026-12-18: the 15:28 look went ahead 12 s in on minutes only to ~15:23 and missed a stop that the
    15:24-15:27 minutes made. A last look now waits up to 90 s (15:29:30) for the 15:27 minute; other candles 12 s."""
    from datetime import datetime
    import pandas as pd
    from trading_app.algo.stock_option import stock_option_algo as so
    eng = so.eng
    idx = pd.date_range('2026-12-17 09:15', '2026-12-17 15:29', freq='1min')
    base = pd.DataFrame({'open': 100.0, 'high': 101.0, 'low': 99.0, 'close': 100.0, 'volume': 0.0}, index=idx)
    today = base.copy()
    today.index = today.index + pd.Timedelta(days=1)
    late = eng.View(base, today[today.index <= '2026-12-18 15:23'], '60minute', datetime(2026, 12, 18, 15, 28, 13))
    k = late.closed - 1
    assert late.last_look and not late.complete(k, today[today.index <= '2026-12-18 15:23'])
    assert so._thin_after(late) == 90 and so._thin_after(late) > 13       # 13 s in: keep asking, not decide
    assert late.complete(k, today[today.index <= '2026-12-18 15:27'])
    hour = eng.View(base, today[today.index <= '2026-12-18 12:14'], '60minute', datetime(2026, 12, 18, 12, 15, 13))
    five = eng.View(base, today[today.index <= '2026-12-18 15:28'], '5minute', datetime(2026, 12, 18, 15, 28, 13))
    assert so._thin_after(hour) == so._thin_after(five) == so._THIN_SECS == 12


def with_closing_session(m):
    """The minutes as the Fyers store keeps them: each day's 15:30-15:39 too."""
    late = [m[m.index.date == d].iloc[[-1]].set_axis([pd.Timestamp(f'{d} 15:{k}')]) for d in sorted(set(m.index.date)) for k in range(30, 40)]
    return eng.frame(pd.concat([m, *late]))


@pytest.mark.parametrize('tf, n', [('5minute', 5), ('60minute', 60)])
def test_the_closing_session_in_the_store_changes_nothing(tf, n):
    """2026-12-21: the stored 15:30-15:39 minutes were counted as candles and every 5-minute strategy crashed all day."""
    m = walk(1, 75)
    day = max(m.index.date)
    now = datetime(day.year, day.month, day.day, 12, 20, 5)
    base, today = m[m.index < str(day)], eng.today_minutes(m[m.index >= str(day)], now)
    a, b = eng.View(base, today, tf, now), eng.View(with_closing_session(base), today, tf, now)
    assert b.newest() is not None and b.start(b.newest()) == a.start(a.newest()) and len(b.pr.idx) == b.closed + 1
    assert np.array_equal(a.pr.c, b.pr.c)


def test_a_replay_on_the_store_as_kept_is_the_same():
    m, r = walk(1, 90), row('5minute')
    days = sorted(set(m.index.date))[70:]
    n0 = len(so.load_history())
    want = [(t['signal_candle'], t['side'], t['exit_time']) for t in R.replay(R.Algo({'ABC': m}, [r]), days)[n0:]]
    n1 = len(so.load_history())
    got = [(t['signal_candle'], t['side'], t['exit_time']) for t in R.replay(R.Algo({'ABC': with_closing_session(m)}, [r]), days)[n1:]]
    assert want and got == want


def test_one_failing_strategy_does_not_stop_the_others_and_is_told_once(monkeypatch):
    m = walk(1, 90)
    rows = [{**row('5minute'), 'symbol': s, 'id': s} for s in ('BAD', 'ABC')]
    days = sorted(set(m.index.date))[70:]
    a = R.Algo({'BAD': m, 'ABC': m}, rows)
    a._failed = lambda what, e: so.StockOptionAlgo._failed(a, what, e)
    read = a._read
    n = len(so.load_history())
    # BAD's view breaks, ABC's does not
    monkeypatch.setattr(a, '_read', lambda syms, now: {**read(syms, now), **({'BAD': 'broken'} if 'BAD' in syms else {})})
    t = R.replay(a, days)[n:]
    assert t and {x['symbol'] for x in t} == {'ABC'}
    told = [x for x in a.alerts if 'BAD' in x[1]]
    assert told and len(told) <= len(days)


def test_a_stop_only_the_final_close_shows_is_sold_at_the_next_open():
    """INDHOTEL 2026-12-18: the 15:28 look held, the final close was a stop, and the next morning waited until 10:15
    because the look had marked the candle as read."""
    m = walk(5, 40)
    days = sorted(set(m.index.date))
    day = days[-1]
    a = R.Algo({'ABC': m}, [])
    a.now = datetime(day.year, day.month, day.day, 9, 15, 6, tzinfo=so._IST)
    base = a._load_base('ABC', day)
    v = eng.View(base, eng.frame([]), '60minute', a.now)
    r = eng.params_of(row('60minute'))
    k = v.closed - 1
    side = 'SELL' if v.pr.c[k] > v.pr.line(r['st_period'], r['st_mult'])[k] else 'BUY'     # beyond the line at the final close
    key, before = v.start(k), v.start(k - 1)
    assert key.endswith('15:15')
    a._base['ABC'] = base
    a.state = {'day': {'date': str(day), 'taken': {}, 'seen': {}, 'busy': {}, 'notes': {}},
               'positions': {'p': {'id': 'p', 'sid': 'x', 'set': '1', 'set_name': 'HR', 'symbol': 'ABC', 'timeframe': '60minute', 'side': side, 'params': r,
                                   'positional': True, 'target': None, 'target_from': key, 'entry_candle': before, 'checked': before, 'looked': key}}}
    out = []
    a._begin_exit = lambda pid, p, reason, now, candle=None: out.append((pid, reason, candle))
    a._at_candles(a.now)
    assert out == [('p', 'ST stop', key)]


# ── a target touched between two polls (2026-12-24, TATAPOWER) ──

TATA = {'09:55': (317.25, 317.4, 317.0, 317.15), '09:56': (317.15, 317.15, 316.65, 316.85), '09:57': (316.95, 316.95, 316.55, 316.65),
        '09:58': (316.55, 316.65, 316.05, 316.4), '09:59': (316.25, 316.7, 316.25, 316.35), '10:00': (316.4, 316.4, 316.0, 316.1)}


def tata(tf='60minute', side='SELL', **kw):
    """Today's real minutes of the stock (a BUY is the same day mirrored), a trade on, and what the 5 s poll reads: each minute's close."""
    bars = pd.DataFrame.from_dict(TATA, orient='index', columns=['open', 'high', 'low', 'close'])
    target = 316.09
    if side == 'BUY':
        bars = (632.18 - bars).rename(columns={'high': 'low', 'low': 'high'})
    bars.index = pd.to_datetime(['2026-12-24 ' + t for t in bars.index])
    a = R.Algo({'ABC': eng.frame(bars.assign(volume=1))}, [])
    a.px = lambda s: float(bars['close'].asof(pd.Timestamp(a.now.replace(tzinfo=None))))
    a._base['ABC'] = eng.frame(pd.DataFrame({'open': 320.0, 'high': 320.0, 'low': 320.0, 'close': 320.0, 'volume': 1},
                                            index=pd.date_range('2026-12-23 09:15', periods=375, freq='1min')))
    before = '2026-12-24 09:45' if tf == '5minute' else '2026-12-22 15:15'
    p = {'id': 'x', 'sid': '1-x', 'set_name': 'S', 'symbol': 'ABC', 'tsym': 'ABC|2027-01-25|320|PE', 'timeframe': tf, 'side': side,
         'target': target, 'target_from': '2026-12-24 09:50' if tf == '5minute' else '2026-12-22 16:15', 'entry_candle': before,
         'checked': '2026-12-24 09:50' if tf == '5minute' else '2026-12-23 15:15', 'positional': tf != '5minute',
         'swept': '2026-12-24 09:50', 'params': row(tf)['params'], 'expiry': '2027-01-25', 'accounts': {}, 'entry_time': '2026-12-24 09:50:03', **kw}
    a.state = {'positions': {'x': p}, 'day': {'date': '2026-12-24', 'taken': {}, 'seen': {}, 'busy': {}, 'notes': {}}}
    a._drop_empty = lambda *k: False
    a.ended, a.reads = [], []
    a._finish_exit = lambda pid, p, now: a.ended.append((now.strftime('%H:%M:%S'), p['exit']['reason']))
    real = a._minutes_today
    a._minutes_today = lambda s, d: a.reads.append(a.now.strftime('%H:%M:%S')) or real(s, d)
    return a, p


def polls(a, start, end, every=5):
    t = datetime.fromisoformat(f'2026-12-24T{start}').replace(tzinfo=so._IST)
    while t.strftime('%H:%M:%S') <= end and not a.ended:
        a.now = t
        a._read_at.clear()
        a._watch(t)
        a._at_candles(t)
        t += timedelta(seconds=every)


@pytest.mark.parametrize('side', ['SELL', 'BUY'])
@pytest.mark.parametrize('tf', ['60minute', '5minute'])
def test_a_target_touched_between_two_polls_is_sold_when_the_minute_closes(tf, side):
    a, p = tata(tf, side)
    polls(a, '09:55:12', '10:00:20')
    assert a.ended == [('09:59:02', 'Target')]
    assert a.state['day']['busy']['1-x'] == ('2026-12-24 09:55' if tf == '5minute' else '2026-12-24 09:15')     # the candle it ended on
    assert all(r[-2:] == '02' for r in a.reads if r > '09:55:12') and len(a.reads) <= 5      # one read a minute


def test_minutes_far_from_a_target_are_not_read():
    a, p = tata(target=300.0)
    polls(a, '09:55:12', '09:59:57')
    assert not a.reads and not a.ended


def test_a_late_or_failed_read_is_asked_again_only_for_a_few_seconds():
    a, p = tata()
    a._minutes_today = lambda s, d: a.reads.append(a.now.strftime('%H:%M:%S')) or []
    polls(a, '09:57:32', '09:58:57')
    assert a.reads == ['09:58:02', '09:58:07', '09:58:12'] and p['near'] == ['2026-12-24 09:58'] * 2
    a, p = tata(near=['2026-12-23 15:29'] * 2, target=300.0)                       # yesterday's is not carried over
    polls(a, '09:57:32', '09:58:57')
    assert not a.reads
