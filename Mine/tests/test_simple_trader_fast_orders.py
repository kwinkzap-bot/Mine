"""One price request per entry, every account at once, and the sale before the price reads (2026-12-16).
Fake brokers only: nothing here can reach a real one."""
import threading
import time
from datetime import datetime, timedelta

import pytest

from trading_app.algo.simple_trader import simple_trader_algo as algo
from trading_app.app.order_placement import op_signal_engine as ose
from trading_app.app.routes import api
from trading_app.app.utils.mine_order_store import MineOrderStore
from trading_app.service import kite_order_services as kos
from trading_app.service.shared_market_reads import SharedKite

pytestmark = pytest.mark.usefixtures('retired_specs')         # 1-7 left /algo on 2026-12-31; the chassis is tested on them

NOW = datetime(2026, 12, 17, 10, 0, 2, tzinfo=algo.base.IST if hasattr(algo.base, 'IST') else None)


class Kite:
    """NIFTY at `spot`; a CE is worth 250 at 25,000 and falls half a point a point. Token = strike."""
    access_token = api_key = 'x'

    def __init__(self, spot=25010.0, closes=None, limit=False):
        self.spot, self.closes, self.limit, self.asked = spot, closes or {}, limit, []

    def ltp(self, keys):
        self.asked.append(list(keys))
        if self.limit and len(self.asked) > 1:
            raise Exception('Too many requests')
        out = {}
        for k in keys:
            if k == 'NSE:NIFTY 50':
                out[k] = {'last_price': self.spot, 'instrument_token': 1}
            elif int(k[-7:-2]) != 25100:                          # one strike without a quote, as Kite leaves it out
                s = int(k[-7:-2])
                out[k] = {'last_price': round(max(250 - 0.5 * (s - 25000), 1), 2), 'instrument_token': s}
        return out

    def historical_data(self, token, a, b, interval):
        c = self.closes.get(token)
        return [{'date': datetime(2026, 12, 17, 9, 59), 'close': c}] if c else []


@pytest.fixture()
def env(monkeypatch):
    class Svc:
        def __init__(self, kite_instance=None):
            pass

        def get_option_symbol(self, name, strike, typ):
            return f'{name}26DEC{int(strike)}{typ}'

    monkeypatch.setattr(kos, 'KiteService', Svc)
    monkeypatch.setattr(algo, '_now', lambda: NOW)
    monkeypatch.setattr(algo.base, '_now', lambda: NOW)
    monkeypatch.setattr(algo.SimpleTraderAlgo, '_chain_step', lambda self: 50)
    monkeypatch.setattr(algo.SimpleTraderAlgo, '_alert', lambda self, *a, **k: self.__dict__.setdefault('alerts', []).append(a))
    monkeypatch.setattr(algo.base, 'mode', lambda u, p=None: 'paper')
    monkeypatch.setattr(algo.base, 'accounts', lambda u, p=None: [])
    monkeypatch.setattr(algo.base, 'paper_lots', lambda u, p=None: 1)
    SharedKite._books.clear()


def _algo(monkeypatch, n, kite):
    monkeypatch.setattr(algo.base.StBbRsiAlgo, '_kite', lambda self: kite)
    a = algo.SimpleTraderAlgo('u', algo.PROFILES[n])
    a.state = {'day': {'date': '2026-12-17', 'trades': []}, 'log': []}
    return a


def _trade(close=25000.0):
    return {'n': 1, 'type': 'Long', 'status': 'open', 'signal_bar': '2026-12-17 09:57', 'signal': {'close': close, 'rsi': 70}}


PAPER_NIFTY = next(n for n, p in algo.PROFILES.items() if p.spec.portfolio and p.spec.symbol == 'NIFTY' and p.spec.kind == 'st')


@pytest.mark.parametrize('n', [1, PAPER_NIFTY])
def test_the_entry_asks_kite_once_until_the_strike_is_chosen(env, monkeypatch, n):
    kite = Kite(closes={25000: 249.0, 25050: 226.0})
    a = _algo(monkeypatch, n, kite)
    seen = []
    monkeypatch.setattr(a, '_enter_paper', lambda t, s: seen.append(len(kite.asked)) or {'paper': {'name': 'P', 'lots': 1, 'entry': 1, 'open': True}})
    a._enter(_trade(), NOW, {'premium': 250})
    assert seen == [1]
    assert a._entry_kite is None


@pytest.mark.parametrize('spot, close', [(25010, 25000), (25190, 25000), (26900, 25000), (25010, 0), (24700, 24760)])
@pytest.mark.parametrize('closes', [{}, {25000: 200.0, 25050: 251.0}, {24950: 270.0, 25000: 249.0}])
def test_the_strike_is_the_one_bought_before(env, monkeypatch, spot, close, closes):
    """Index near the signal, far past the ladder's margin, or a signal with no price: the same strike and premium."""
    def run(one_go):
        a = _algo(monkeypatch, 1, Kite(spot=float(spot), closes=closes))
        if not one_go:
            monkeypatch.setattr(a, '_entry_prices', lambda t: None)
        t = _trade(close)
        a._enter(t, NOW, {'premium': 250})
        return t['option'], t['index_entry'], t.get('ref_quote'), t['legs']['paper']['entry']
    assert run(True) == run(False)


def test_a_refused_quote_limit_no_longer_costs_the_entry_its_ladder(env, monkeypatch):
    """Kite refusing every request after the first: the strike is still chosen off the whole ladder."""
    kite = Kite(limit=True)
    a = _algo(monkeypatch, 1, kite)
    monkeypatch.setattr(a, '_enter_paper', lambda t, s: {'paper': {'name': 'P', 'lots': 1, 'entry': 1, 'open': True}})
    t = _trade()
    a._enter(t, NOW, {'premium': 250})
    assert t['option']['strike'] == 25000 and len(kite.asked) == 1


def test_prices_after_the_order_are_read_afresh(env, monkeypatch):
    kite = Kite()
    a = _algo(monkeypatch, 1, kite)
    a._enter(_trade(), NOW, {'premium': 250})
    assert len(kite.asked) == 2 and kite.asked[1] == ['NFO:NIFTY26DEC25000CE']        # the paper fill


def _accounts(monkeypatch, n=2):
    accts = [{'instance': i, 'type': 'zerodha', 'lots': i, 'stoppable': True, 'name': f'A{i}'} for i in range(1, n + 1)]
    monkeypatch.setattr(algo.base, 'accounts', lambda u, p=None: accts)
    monkeypatch.setattr(algo.base, 'mode', lambda u, p=None: 'live')
    monkeypatch.setattr(api, 'resolve_standard_lot', lambda s: 65)
    monkeypatch.setattr(ose, '_session', lambda u: {})
    records, lock = [], threading.Lock()

    def add(o):
        with lock:
            records.append({**o, 'id': f"r{len(records)}"})
            return records[-1]
    monkeypatch.setattr(MineOrderStore, 'add_order', staticmethod(add))
    return records


def _dispatch(calls, delay=0.3, fail=(), boom=()):
    lock = threading.Lock()

    def f(symbol, strike, option_type, action, strategy, username, session_data, lots_for=None, gate=None):
        i = next(k for k in (1, 2, 3) if gate(k, 'zerodha'))
        with lock:
            calls.append((i, strike, action, lots_for(i)))
        time.sleep(delay)
        ok = i not in fail
        return {'success': ok, 'summary': [{'broker': f'zerodha_{i}', 'instance': i, 'quantity': lots_for(i) * 65 if ok else 0,
                                           'result': {'success': ok, 'price': 251.0, 'error': None if ok else 'margin'}}]}
    return f


def test_every_account_buys_at_once_and_only_its_own_lots(env, monkeypatch):
    records, calls, stops = _accounts(monkeypatch, 3), [], []
    monkeypatch.setattr(api, '_dispatch_order_to_brokers', _dispatch(calls, fail=(2,)))
    monkeypatch.setattr(ose, '_place_stop_leg', lambda sig, inst, lots, trig, *a, **k: stops.append((inst, lots, trig)) or f'sl{inst}')
    a = _algo(monkeypatch, 1, Kite())
    t = _trade()
    started = time.time()
    a._enter(t, NOW, {'premium': 250, 'backstop_pct': 15})
    assert time.time() - started < 0.75                             # three orders of 0.3 s each
    assert sorted(calls) == [(1, 25000, 'BUY', 1), (2, 25000, 'BUY', 2), (3, 25000, 'BUY', 3)]
    assert list(t['legs']) == ['1', '2', '3']
    assert [(l['open'], l['qty']) for l in t['legs'].values()] == [(True, 65), (False, 0), (True, 195)]
    assert t['legs']['2']['error'] == 'margin' and sorted(s[:2] for s in stops) == [(1, 1), (3, 3)]
    assert t['legs']['1']['sl_record'] == 'sl1' and t['legs']['3']['sl_record'] == 'sl3' and len(records) == 3


def test_one_account_breaking_off_keeps_the_others_and_is_never_bought_again(env, monkeypatch):
    _accounts(monkeypatch)
    calls = []
    monkeypatch.setattr(api, '_dispatch_order_to_brokers', _dispatch(calls, delay=0))
    add = MineOrderStore.add_order

    def broken(o):
        if o['broker_order_ids'][0]['instance'] == 1:
            raise OSError('disk full')
        return add(o)
    monkeypatch.setattr(MineOrderStore, 'add_order', staticmethod(broken))
    a = _algo(monkeypatch, 1, Kite())
    t = _trade()
    a._enter(t, NOW, {'premium': 250})
    assert t['legs']['2']['open'] and not t['legs']['1']['open'] and not t['pending_entry'] and len(calls) == 2
    assert any('CHECK A1 BY HAND' in x[1] for x in a.alerts)


def _open_trade(n=2):
    t = _trade()
    t.update(option={'symbol': 'NIFTY', 'strike': 25000, 'type': 'CE'}, entry_time='09:58',
             legs={str(i): {'name': f'A{i}', 'instance': i, 'qty': 65, 'lots': 1, 'entry': 240.0, 'open': True, 'entry_record': f'e{i}'}
                   for i in range(1, n + 1)})
    return t


def test_the_sale_does_not_wait_for_the_prices(env, monkeypatch):
    a = _algo(monkeypatch, 1, Kite())
    order = []
    both = threading.Barrier(2, timeout=2)

    def sell(t, leg, px):
        order.append('sell')
        both.wait()                                                  # passes only with both accounts selling together
        return {'exit': px, 'open': False, 'exit_record': 'x'}
    monkeypatch.setattr(a, '_exit_live', sell)
    monkeypatch.setattr(a, '_spot', lambda: time.sleep(0.2) or order.append('spot') or 25010.0)
    monkeypatch.setattr(a, '_premium', lambda k, o: order.append('premium') or 250.0)
    t = _open_trade()
    a._leave(t, {'reason': 'Stop Loss', 'index_close': None}, NOW)
    assert order == ['sell', 'sell', 'spot', 'premium']
    assert t['status'] == 'closed' and t['index_exit'] == 25010.0
    assert [(l['open'], l['exit'], l['pnl']) for l in t['legs'].values()] == [(False, 250.0, 650.0)] * 2


def test_an_exit_goes_out_even_when_no_price_can_be_read(env, monkeypatch):
    a = _algo(monkeypatch, 1, Kite())

    def down():
        raise OSError('no network')
    monkeypatch.setattr(a, '_spot', down)
    monkeypatch.setattr(a, '_exit_live', lambda t, l, px: {'exit': px, 'open': False, 'exit_record': 'x'})
    t = _open_trade(1)
    a._leave(t, {'reason': 'Stop Loss', 'index_close': 24990.0}, NOW)
    assert t['status'] == 'closed' and t['index_exit'] == 24990.0 and t['legs']['1']['open'] is False


def test_a_failed_exit_stays_open_and_the_confirmed_fill_is_kept(env, monkeypatch):
    a = _algo(monkeypatch, 1, Kite())

    def sell(t, leg, px):
        if leg['instance'] == 1:
            raise RuntimeError('boom')
        return {'exit': 233.0, 'open': False, 'exit_confirmed': True}
    monkeypatch.setattr(a, '_exit_live', sell)
    t = _open_trade()
    a._leave(t, {'reason': 'Stop Loss', 'index_close': None}, NOW)
    assert t['legs']['1']['open'] and t['legs']['1']['exit_error'] == 'boom'
    assert t['legs']['2']['exit'] == 233.0 and any('EXIT FAILED at A1' in x[1] for x in a.alerts)


def test_the_days_first_order_finds_everything_loaded_once(env, monkeypatch):
    algo._warmed.clear()
    got = []
    monkeypatch.setattr(api, 'resolve_standard_lot', lambda s: got.append(s))
    a, b = _algo(monkeypatch, 1, Kite()), _algo(monkeypatch, 2, Kite())
    for x in (a, a, b):
        algo._warm(x)
    end = time.time() + 3
    while not got and time.time() < end:
        time.sleep(0.01)
    time.sleep(0.1)
    assert got == ['NIFTY']


def test_accounts_buying_together_never_lose_a_tracked_symbol(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from trading_app.app.utils.order_tracker import BotOrderTracker
    monkeypatch.setattr(BotOrderTracker, '_STORAGE_FILE', str(tmp_path / 'bot.json'))
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda i: BotOrderTracker.add_symbol('u', f'S{i}'), range(60)))
    assert sorted(BotOrderTracker.get_symbols('u')) == sorted(f'S{i}' for i in range(60))
