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
    for memory in ('_clients', '_can', '_served'):
        monkeypatch.setattr(pk, memory, {})
    SharedKite._books.clear()
    seen, fail = [], {}

    def request(self, route, method, url_args=None, params=None, is_json=False, query_params=None):
        way = 'proxy' if self.proxies else 'direct'
        seen.append((method, route, way, self.timeout))
        for k in (way, self.access_token):
            if k in fail:
                raise fail[k]
        return {'NSE:A': {'last_price': 5.0, 'instrument_token': 1}}
    monkeypatch.setattr(KiteConnect, '_request', request)
    net.seen, net.fail = seen, fail
    return net


def _login(token='t'):
    k = KiteConnect(api_key='k', access_token=token, timeout=30)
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


def test_when_the_proxy_fails_too_direct_is_asked_once_more(net, monkeypatch):
    """1 Jan 2027, 11:21: a dropped connection sent the reads to the proxy, which timed out, while Kite itself answered."""
    clock = {'t': 100.0}
    monkeypatch.setattr(pk.time, 'monotonic', lambda: clock['t'])
    p = pk.PriceKite.of(_login())
    net.fail['direct'] = requests.exceptions.ConnectionError()
    p.ltp(['NSE:A'])                                                 # the blip: direct fails, the proxy is asked first now
    net.seen.clear(); net.fail.clear()
    net.fail['proxy'] = requests.exceptions.ReadTimeout()
    assert p.ltp(['NSE:A'])['NSE:A']['last_price'] == 5.0
    assert [s[2] for s in net.seen] == ['proxy', 'direct']
    net.seen.clear()
    p.ltp(['NSE:A'])
    assert [s[2] for s in net.seen] == ['direct']                    # and the next read does not wait on the proxy


@pytest.mark.parametrize('took, ways', [(0.0, ['direct', 'proxy', 'direct']), (2.5, ['direct', 'proxy'])])
def test_a_direct_read_that_was_slow_is_not_waited_for_twice(net, monkeypatch, took, ways):
    clock = {'t': 100.0}
    monkeypatch.setattr(pk.time, 'monotonic', lambda: clock['t'])
    net.fail.update(direct=requests.exceptions.ConnectionError(), proxy=requests.exceptions.ProxyError())
    inner = KiteConnect._request

    def request(self, *a, **k):
        clock['t'] += took
        return inner(self, *a, **k)
    monkeypatch.setattr(KiteConnect, '_request', request)
    with pytest.raises(requests.exceptions.ProxyError):
        pk.PriceKite.of(_login()).ltp(['NSE:A'])
    assert [s[2] for s in net.seen] == ways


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


@pytest.mark.usefixtures('retired_specs')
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


NO = kex.PermissionException('Insufficient permission for that call.')


def test_a_login_kite_refuses_prices_to_is_passed_over_and_asked_again_later(net, monkeypatch):
    """31 Dec 2026: broker 2 was put on the 📈 tab, and every price its algos asked for was refused."""
    clock = {'t': 100.0}
    monkeypatch.setattr(pk.time, 'monotonic', lambda: clock['t'])
    net.fail['two'] = NO
    two, one = _login('two'), _login('one')
    assert pk.choose([None, two, one]) is one
    asked = len(net.seen)
    assert pk.choose([two, one]) is one and len(net.seen) == asked         # known: not asked at every price
    net.fail.clear(); clock['t'] += pk.REFUSED_SECS + 1
    assert pk.choose([two, one]) is two


def test_a_login_that_stops_reading_prices_is_left_at_its_next_read(net):
    two, one = _login('two'), _login('one')
    assert pk.choose([two, one]) is two
    net.fail['two'] = kex.TokenException('expired')
    with pytest.raises(kex.TokenException):
        pk.PriceKite.of(two).ltp(['NSE:A'])
    assert pk.choose([two, one]) is one


def test_with_the_network_down_or_no_login_that_reads_the_first_one_stands(net):
    two, one = _login('two'), _login('one')
    net.fail.update(two=requests.exceptions.ConnectionError(), one=NO)
    assert pk.choose([two, one]) is two                                    # could not be asked: not held against it
    net.fail['three'] = NO
    three = _login('three')
    assert pk.choose([three, one]) is three and pk.choose([]) is None


@pytest.mark.usefixtures('retired_specs')
def test_every_algo_reads_prices_from_a_login_that_may(net, monkeypatch):
    from trading_app.algo.simple_trader import simple_trader_algo as algo
    from trading_app.algo.stock_option import stock_option_algo as so
    from trading_app.algo.straddle import straddle_algo as sd
    from trading_app.app.routes import api
    net.fail['t2'] = NO
    logins = {i: _login(f't{i}') for i in (1, 2, 3)}
    asked = []
    monkeypatch.setattr(api, 'get_kite', lambda user=None, instance=None: asked.append(instance) or logins.get(instance))
    monkeypatch.setattr(algo.base, '_uvar', lambda u, name, default='': '')
    flagged = [{'instance': 3, 'type': 'fyers', 'stoppable': True}, {'instance': 2, 'type': 'zerodha', 'stoppable': True}]
    monkeypatch.setattr(algo.base, 'accounts', lambda u, p=None: flagged)
    a = algo.SimpleTraderAlgo('u', algo.PROFILES[1])
    assert a._kite().access_token == 't1' and 3 not in asked               # a Fyers account is no Kite login

    class Svc:
        def __init__(self, i):
            self.kite = logins[i]
    rows = [{'instance': i, 'type': 'zerodha', 'tradable': i == 2} for i in (1, 2)]
    for mod, cls in ((so, so.StockOptionAlgo), (sd, sd.StraddleAlgo)):
        monkeypatch.setattr(mod, 'accounts', lambda u, *a: list(reversed(rows)))
        monkeypatch.setattr(mod, '_uvar', lambda u, name, default='': '')
        x = cls.__new__(cls)
        x.username = 'u'
        monkeypatch.setattr(x, '_svc', Svc, raising=False)
        assert x._quote_svc().kite is logins[1], mod.__name__


def test_an_order_path_whose_account_may_not_read_prices_is_answered_by_one_that_does(net):
    net.fail['two'] = NO
    two = _login('two')
    with pytest.raises(kex.PermissionException):
        pk.ltp_for(two, 'NSE:A')                                           # nobody has answered yet: as before
    pk.PriceKite.of(_login('one')).ltp(['NSE:A'])
    assert pk.ltp_for(two, 'NSE:A')['NSE:A']['last_price'] == 5.0
    assert not any('order' in s[0] for s in net.seen)
