"""Algo price reads go straight to Kite with a short wait; orders never do (2026-12-17). No network here."""
import pytest
import requests
from kiteconnect import KiteConnect
from kiteconnect import exceptions as kex

from trading_app.service import price_kite as pk
from trading_app.service.kite_order_services import KiteService
from trading_app.service.shared_market_reads import SharedKite

PROXY = {'http': 'http://p', 'https': 'http://p'}


@pytest.fixture()
def net(monkeypatch):
    """Every HTTP request any Kite client makes: (method, path, proxied, timeout); `fail` decides what breaks."""
    monkeypatch.setattr(pk, '_clients', {})
    SharedKite._books.clear()
    seen, fail = [], {}

    def request(self, route, method, url_args=None, params=None, is_json=False, query_params=None):
        way = 'proxy' if self.proxies else 'direct'
        seen.append((method, route, way, self.timeout))
        if way in fail:
            raise fail[way]
        return {'NSE:A': {'last_price': 5.0, 'instrument_token': 1}}
    monkeypatch.setattr(KiteConnect, '_request', request)
    net.seen, net.fail = seen, fail
    return net


def _login():
    k = KiteConnect(api_key='k', access_token='t', timeout=30)
    k.proxies = dict(PROXY)
    return k


def test_prices_go_direct_with_a_short_wait_and_the_login_is_untouched(net):
    kite = _login()
    p = pk.PriceKite.of(kite)
    assert p.ltp(['NSE:A'])['NSE:A']['last_price'] == 5.0 and p.quote(['NSE:A'])
    assert [(s[2], s[3]) for s in net.seen] == [('direct', pk.DIRECT_WAIT)] * 2
    assert kite.proxies == PROXY and kite.timeout == 30
    kite._post('order.place', params={})
    assert net.seen[-1][2:] == ('proxy', 30)                         # an order: the proxy and the long wait, as before


@pytest.mark.parametrize('name', ['place_order', 'modify_order', 'cancel_order', 'exit_order', 'place_gtt', 'delete_gtt',
                                  'convert_position', '_post', '_put', '_delete', '_request', 'place_mf_order'])
def test_no_order_can_leave_through_it(net, name):
    for s in (pk.PriceKite.of(_login()), SharedKite.of(pk.PriceKite.of(_login()))):
        with pytest.raises(AttributeError):
            getattr(s, name)
    assert net.seen == []


@pytest.mark.parametrize('error', [requests.exceptions.ReadTimeout(), requests.exceptions.ConnectionError(), kex.DataException('html'),
                                   kex.PermissionException('address')])
def test_a_failed_direct_read_is_asked_through_the_proxy_then_direct_again_later(net, monkeypatch, error):
    clock = {'t': 100.0}
    monkeypatch.setattr(pk.time, 'monotonic', lambda: clock['t'])
    p = pk.PriceKite.of(_login())
    net.fail['direct'] = error
    assert p.ltp(['NSE:A']) and [s[2] for s in net.seen] == ['direct', 'proxy']
    net.seen.clear()
    p.ltp(['NSE:A'])
    assert [s[2] for s in net.seen] == ['proxy']                     # not waiting on a dead line every time
    net.fail.clear(); net.seen.clear(); clock['t'] += pk.SKIP_SECS + 1
    p.ltp(['NSE:A'])
    assert [s[2] for s in net.seen] == ['direct']


@pytest.mark.parametrize('error', [kex.NetworkException('Too many requests'), kex.TokenException('expired')])
def test_kites_own_answer_is_not_asked_twice(net, error):
    net.fail['direct'] = error
    with pytest.raises(type(error)):
        pk.PriceKite.of(_login()).ltp(['NSE:A'])
    assert len(net.seen) == 1


def test_both_ways_down_raises_as_before(net):
    net.fail.update(direct=requests.exceptions.ReadTimeout(), proxy=requests.exceptions.ProxyError())
    with pytest.raises(requests.exceptions.ProxyError):
        pk.PriceKite.of(_login()).ltp(['NSE:A'])


def test_kite_service_does_not_put_the_proxy_back(net, monkeypatch):
    for k in ('STATIC_IP_KEY', 'STATIC_IP_SECRET', 'STATIC_IP_HOST'):
        monkeypatch.setenv(k, 'x')
    monkeypatch.setattr(KiteService, '_load_instruments_from_cache_or_api', lambda self: None)
    p = pk.PriceKite.of(_login())
    KiteService(kite_instance=p)
    p.ltp(['NSE:A'])
    assert net.seen[-1][2] == 'direct'


def test_the_switch_and_other_sessions(net, monkeypatch):
    other = object()
    assert pk.PriceKite.of(other) is other and pk.PriceKite.of(None) is None
    monkeypatch.setenv('ALGO_PRICE_DIRECT', 'false')
    kite = _login()
    assert pk.PriceKite.of(kite) is kite


def test_the_algos_read_direct_and_their_order_sessions_are_the_real_logins(net, monkeypatch):
    from trading_app.algo.simple_trader import simple_trader_algo as algo
    from trading_app.algo.stock_option import stock_option_algo as so
    from trading_app.app.routes import api
    monkeypatch.setattr(api, 'get_kite', lambda user=None, instance=None: _login())
    monkeypatch.setattr(algo.base, 'accounts', lambda u, p=None: [])
    a = algo.SimpleTraderAlgo('u', algo.PROFILES[1])
    a._kite().ltp(['NSE:A'])
    assert net.seen[-1][2] == 'direct'

    class Svc:
        kite = _login()
    s = so.StockOptionAlgo.__new__(so.StockOptionAlgo)
    monkeypatch.setattr(s, '_quote_svc', lambda: Svc, raising=False)
    SharedKite._books.clear()
    assert s._ltps(['NSE:A']) == {'NSE:A': 5.0} and net.seen[-1][2] == 'direct'
    assert s._quote('NSE:A') and net.seen[-1][2] == 'direct'
    assert Svc.kite.proxies == PROXY and isinstance(Svc.kite, KiteConnect)
