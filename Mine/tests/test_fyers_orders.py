"""Orders at Fyers (2027-01-01): address, static IP, own app, stop types, and orders Fyers refuses or rejects.
A made-up Fyers answers every request here; nothing can reach the real one."""
from datetime import datetime

import pytest
import requests

from trading_app.algo.st_bb_rsi import st_bb_rsi_algo as base
from trading_app.app.order_placement import op_signal_engine as ose
from trading_app.app.routes import api
from trading_app.app.utils.mine_order_store import MineOrderStore
from trading_app.app.utils.user_env import UserEnvManager
from trading_app.service import fyers_order_services as fos
from trading_app.service.fyers_order_services import FyersOrderService

SYM = 'NSE:NIFTY2710525000CE'


class Resp:
    def __init__(self, body, code=200):
        self.status_code, self.headers = code, {}
        self.text = __import__('json').dumps(body)


class Fyers:
    """An order book behind /orders/sync. `reject` = order types rejected after being accepted, `refuse` = at once."""

    def __init__(self):
        self.book, self.sent, self.net, self.n = [], [], 0, 0
        self.refuse, self.reject, self.rest, self.lose, self.no_cancel = set(), set(), set(), False, False
        self.refuse_side = None

    def request(self, method, url, headers=None, json=None, proxies=None, timeout=None):
        assert url.endswith('/api/v3/orders/sync')
        self.sent.append({'method': method, 'proxies': proxies, 'auth': headers['Authorization'], **json})
        if method == 'DELETE':
            if self.no_cancel:
                return Resp({'s': 'error', 'message': 'cannot cancel'}, 400)
            next(o for o in self.book if o['id'] == json['id'])['status'] = 1
            return Resp({'s': 'ok', 'id': json['id']})
        if method == 'PATCH':
            o = next(o for o in self.book if o['id'] == json['id'])
            o.update(type=json.get('type', o['type']), stopPrice=json.get('stopPrice'), limitPrice=json.get('limitPrice'))
            return Resp({'s': 'ok', 'id': json['id']})
        if json['type'] in self.refuse or json['side'] == self.refuse_side:
            return Resp({'s': 'error', 'code': -50, 'message': 'Order placement restricted'}, 400)
        self.n += 1
        status = 5 if json['type'] in self.reject else 6 if json['type'] in self.rest | {3, 4} else 2
        row = {'id': f'F{id(self)}-{self.n}', 'symbol': json['symbol'], 'side': json['side'], 'qty': json['qty'], 'type': json['type'],
               'status': status, 'filledQty': json['qty'] if status == 2 else 0, 'tradedPrice': 251.5 if status == 2 else 0,
               'message': 'RED:Margin Shortfall' if status == 5 else '', 'orderDateTime': datetime.now().strftime('%d-%b-%Y %H:%M:%S')}
        self.book.append(row)
        if status == 2:
            self.net += json['side'] * json['qty']
        if self.lose:
            raise requests.exceptions.ReadTimeout('no answer')
        return Resp({'s': 'ok', 'id': row['id']})

    def get(self, url, headers=None, timeout=None):
        if url.endswith('/orders'):
            return Resp({'s': 'ok', 'orderBook': self.book})
        assert url.endswith('/positions')
        return Resp({'s': 'ok', 'netPositions': [{'symbol': SYM, 'netQty': self.net, 'productType': 'INTRADAY'}]})


@pytest.fixture()
def fy(monkeypatch):
    f = Fyers()
    monkeypatch.setattr(fos.requests, 'request', f.request)
    monkeypatch.setattr(fos.requests, 'get', f.get)
    monkeypatch.setattr(fos.requests, 'post', lambda *a, **k: pytest.fail('an order left past _send_order'))
    clock = {'t': 0.0}
    monkeypatch.setattr(fos.time, 'sleep', lambda s: clock.__setitem__('t', clock['t'] + s))
    monkeypatch.setattr(fos.time, 'time', lambda: clock['t'])
    return f


@pytest.fixture()
def env(monkeypatch):
    v = {'BROKER_3_TYPE': 'fyers', 'BROKER_3_ACTIVE': 'true', 'BROKER_3_BS1_ACTIVE': 'true', 'BROKER_3_BS1_LOTS': '1',
         'BROKER_3_APP_ID': 'DATA-100', 'BROKER_3_ACCESS_TOKEN': 'datatoken12'}
    monkeypatch.setattr(UserEnvManager, 'get_user_var', staticmethod(lambda u, k, d='': v.get(k, d)))
    for k, x in (('KEY', 'k'), ('SECRET', 's'), ('HOST', 'ip:443')):
        monkeypatch.setenv(f'STATIC_IP_{k}', x)
    return v


def _svc(**k):
    return FyersOrderService(app_id='A-200', access_token='token123456', **k)


def test_the_order_app_places_orders_and_the_data_app_is_never_its_stand_in(env):
    s = FyersOrderService.for_broker('u', 3, {'fyers_3_access_token': 'sessiontoken'})
    assert s.access_token == 'DATA-100:sessiontoken' and s.order_proxies['https'] == 'http://k:s@ip:443'
    env['BROKER_3_ORDER_APP_ID'] = 'ORD-200'
    assert FyersOrderService.for_broker('u', 3, {'fyers_3_access_token': 'sessiontoken'}) is None
    env['BROKER_3_ORDER_ACCESS_TOKEN'] = 'ORD-200:ordertoken1'
    assert FyersOrderService.for_broker('u', 3).access_token == 'ORD-200:ordertoken1'
    env.update(BROKER_3_STATIC_IP_KEY='own', BROKER_3_STATIC_IP_SECRET='sec')
    assert FyersOrderService.for_broker('u', 3).order_proxies['https'] == 'http://own:sec@ip:443'


def test_place_move_and_cancel_go_to_orders_sync_through_the_static_ip(fy):
    s = _svc(proxies={'https': 'P'})
    stop = s.place_stoploss_order(SYM, 200.03, 65)
    assert s.modify_stoploss_order(stop['order_id'], 210)['success'] and s.cancel_order(stop['order_id'])['success']
    assert [x['method'] for x in fy.sent] == ['POST', 'PATCH', 'DELETE'] and all(x['proxies'] == {'https': 'P'} for x in fy.sent)
    assert (fy.sent[0]['type'], fy.sent[0]['stopPrice'], fy.sent[0]['limitPrice']) == (3, 200.05, 0)
    assert fy.sent[1]['type'] == 3 and 'limitPrice' not in fy.sent[1]


@pytest.mark.parametrize('how', ['refuse', 'reject'])
def test_a_refused_sl_m_rests_as_a_stop_with_a_wide_limit_that_moves_with_it(fy, how):
    getattr(fy, how).add(3)
    s = _svc()
    stop = s.place_stoploss_order(SYM, 200, 65)
    assert stop['success'] and (fy.sent[-1]['type'], fy.sent[-1]['limitPrice']) == (4, 180.0)
    s.modify_stoploss_order(stop['order_id'], 220)
    assert (fy.sent[-1]['type'], fy.sent[-1]['stopPrice'], fy.sent[-1]['limitPrice']) == (4, 220.0, 198.0)


def test_a_lost_answer_is_looked_up_and_never_sent_twice(fy, monkeypatch):
    fy.lose = True
    r = _svc().place_order(SYM, 1, 65)
    assert r['success'] and r['order_id'] == fy.book[0]['id'] and len(fy.sent) == 1
    fy.book.clear()
    monkeypatch.setattr(fos.requests, "request", lambda *a, **k: (_ for _ in ()).throw(requests.exceptions.ProxyError("403 Domain Not Allowed")))
    assert not _svc().place_order(SYM, 1, 65)['success']


def test_a_lost_stop_is_not_followed_by_a_second_one(fy, monkeypatch):
    monkeypatch.setattr(fos.requests, 'request', lambda *a, **k: fy.sent.append(k['json']) or (_ for _ in ()).throw(requests.exceptions.ReadTimeout('x')))
    assert not _svc().place_stoploss_order(SYM, 200, 65)['success'] and len(fy.sent) == 1


# ── through the dispatcher and the strategy thread ───────────────────────────

@pytest.fixture()
def chassis(fy, env, monkeypatch):
    from trading_app.service import kite_order_services as kos
    monkeypatch.setattr(kos, 'KiteService', type('K', (), {'__init__': lambda s, kite_instance=None: None,
                                                           'get_option_symbol': lambda s, *a: 'NIFTY2710525000CE'}))
    monkeypatch.setattr(api, 'get_kite', lambda *a, **k: object())
    monkeypatch.setattr(api, 'get_data_provider', lambda *a, **k: type('P', (), {'get_lot_size': lambda s, x: 65})())
    monkeypatch.setattr(api, 'resolve_standard_lot', lambda s: 65)
    monkeypatch.setattr(api, 'is_broker_active', lambda u, i: i == 3)
    monkeypatch.setattr(api, '_reconcile_open_orders', lambda *a, **k: None)
    from trading_app.app.utils.order_tracker import BotOrderTracker
    monkeypatch.setattr(BotOrderTracker, 'add_symbol', staticmethod(lambda *a, **k: None))
    monkeypatch.setattr(ose, '_session', lambda u: {})
    store = {}
    monkeypatch.setattr(MineOrderStore, 'add_order', staticmethod(lambda o: store.setdefault(f'r{len(store)}', {**o, 'id': f'r{len(store)}'})))
    monkeypatch.setattr(MineOrderStore, 'get_order', staticmethod(lambda i: store.get(i)))
    monkeypatch.setattr(MineOrderStore, 'get_today_orders', staticmethod(lambda: list(store.values())))
    monkeypatch.setattr(MineOrderStore, 'cancel_order', staticmethod(lambda i: store[i].update(status='CANCELLED')))
    from trading_app.algo.simple_trader import simple_trader_algo as sta
    p = next(x for x in sta.PROFILES.values() if x.spec.portfolio == 'bs1' and x.spec.symbol == 'NIFTY')
    a = base.StBbRsiAlgo('u', p)
    a.state = {'day': {'date': '2027-01-04', 'trades': []}, 'log': []}
    a.alerts = []
    monkeypatch.setattr(a, '_alert', lambda c, title, *r: a.alerts.append(title))
    monkeypatch.setattr(a, '_premium', lambda *x: 240.0)
    monkeypatch.setattr(a, '_spot', lambda: 25000.0)
    monkeypatch.setattr(base, '_append_history', lambda row, p: a.state.setdefault('hist', []).append(row))

    def buy():
        t = {'n': 1, 'type': 'Long', 'status': 'open', 'mode': 'live', 'signal_bar': '', 'option': {'strike': 25000, 'type': 'CE'}}
        t['legs'] = a._enter_live(t, {'backstop_pct': 15})
        a.state['day']['trades'] = [t]
        return t

    def tick():
        a.state['_synced_at'] = -999
        a._sync_live_legs(base._now())
    a.buy, a.tick, a.leave = buy, tick, lambda t: a._leave(t, {'reason': 'x'}, base._now())
    return a


def test_a_buy_its_stop_and_its_sale(chassis, fy):
    t = chassis.buy()
    leg = t['legs']['3']
    assert leg['open'] and leg['entry'] == 251.5 and leg['qty'] == 65 and leg['sl_record']
    chassis.leave(t)
    assert not leg['open'] and fy.net == 0 and [o['status'] for o in fy.book] == [2, 1, 2]
    chassis.tick()
    assert len(chassis.state['hist']) == 1 and not chassis.alerts[1:]


@pytest.mark.parametrize('sym, qty, out', [(SYM, 65, [65]), ('NSE:BANKNIFTY27JAN60000CE', 30, [30]),
                                           ('BSE:SENSEX2710785000PE', 20, [20]), (SYM, 30 * 65, [27 * 65, 3 * 65])])
def test_a_sale_is_split_in_whole_lots(sym, qty, out):
    assert api.split_quantity_by_freeze_limit(sym, qty, _svc()) == out


def test_a_buy_rejected_after_it_was_accepted_is_no_position_and_gets_no_stop(chassis, fy):
    fy.reject.add(2)
    leg = chassis.buy()['legs']['3']
    assert not leg['open'] and leg['qty'] == 0 and 'Margin Shortfall' in leg['error'] and len(fy.book) == 1


def test_a_buy_that_rests_is_taken_back(chassis, fy):
    fy.rest.add(2)
    leg = chassis.buy()['legs']['3']
    assert not leg['open'] and fy.book[0]['status'] == 1 and len(fy.book) == 1


@pytest.mark.parametrize('how', ['refused', 'rejected', 'resting'])
def test_a_sale_that_did_not_happen_is_sent_again_until_it_does(chassis, fy, how):
    t = chassis.buy()
    leg = t['legs']['3']
    fy.refuse_side = -1 if how == 'refused' else None
    fy.reject, fy.rest = ({2} if how == 'rejected' else set()), ({2} if how == 'resting' else set())
    chassis.leave(t)
    chassis.tick()
    assert leg['open'] and leg['exit_error'] and fy.net == 65 and not chassis.state.get('hist')
    fy.refuse_side, fy.reject, fy.rest = None, set(), set()
    chassis.tick()
    assert not leg['open'] and 'exit_error' not in leg and fy.net == 0
    chassis.tick()
    assert fy.net == 0 and len(chassis.state['hist']) == 1


def test_a_position_closed_by_hand_is_not_sold_again(chassis, fy):
    t = chassis.buy()
    fy.refuse_side = -1
    chassis.leave(t)
    fy.refuse_side, fy.net, n = None, 0, len(fy.sent)
    chassis.tick()
    assert fy.net == 0 and not t['legs']['3']['open'] and not [x for x in fy.sent[n:] if x['method'] == 'POST']


def test_a_stop_left_resting_after_the_sale_is_cancelled_later(chassis, fy):
    t = chassis.buy()
    leg, fy.no_cancel = t['legs']['3'], True
    chassis.leave(t)
    assert not leg['open'] and leg['stop_left'] and fy.net == 0 and any('STILL RESTING' in x for x in chassis.alerts)
    fy.no_cancel = False
    chassis.tick()
    assert 'stop_left' not in leg and fy.book[1]['status'] == 1


def test_zerodha_legs_are_not_retried(chassis, monkeypatch):
    monkeypatch.setattr(chassis, '_exit_live', lambda *a, **k: pytest.fail('retried'))
    assert chassis._retry_exit({'status': 'closed', 'n': 1}, {'broker': 'zerodha', 'open': True, 'exit_error': 'x'}) is False


# ── login ────────────────────────────────────────────────────────────────────

def test_one_click_logs_in_to_both_apps_and_keeps_their_tokens_apart(env, monkeypatch):
    from tests.route_app import build_route_app
    env.update(FYERS_APP_ID='DATA-100', FYERS_SECRET_KEY='ds', BROKER_3_ORDER_APP_ID='ORD-200', BROKER_3_ORDER_SECRET_KEY='os')
    saved = {}
    monkeypatch.setattr(UserEnvManager, 'save_user_vars', staticmethod(lambda u, v: saved.update(v) or True))
    monkeypatch.setattr(UserEnvManager, 'load_user_env', staticmethod(lambda u: True))
    monkeypatch.setattr(FyersOrderService, '_save_token', lambda self, t: None)
    monkeypatch.setenv('FYERS_ACCESS_TOKEN', '')
    monkeypatch.setattr(fos.requests, 'post', lambda url, json=None, timeout=None: Resp({'s': 'ok', 'access_token': 'tok-' + json['code']}))
    app = build_route_app()
    app.secret_key = 'x'
    app.before_request_funcs.clear()
    c = app.test_client()
    with c.session_transaction() as s:
        s['username'] = 'u'
    assert 'client_id=DATA-100' in c.get('/auth/login/fyers').location
    r = c.get('/auth/login/fyers/callback?auth_code=one&state=security_state_token')
    assert r.location.endswith('/auth/login/fyers?app=order')
    there = c.get(r.location).location
    assert 'client_id=ORD-200' in there and 'state=fyers_order_app' in there
    c.get('/auth/login/fyers/callback?auth_code=two&state=fyers_order_app')
    assert saved == {'BROKER_3_ACCESS_TOKEN': 'DATA-100:tok-one', 'BROKER_3_ORDER_ACCESS_TOKEN': 'ORD-200:tok-two'}
    with c.session_transaction() as s:
        assert s['fyers_access_token'] == 'DATA-100:tok-one'
