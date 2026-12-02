"""2nd 30-Sec Candle live order path (SC_MODE=live, since 2026-12-02).

Hermetic: the algo is built with __new__ (no thread, no provider), its files
live in tmp_path, and every sc_live call that would reach a broker is replaced
— nothing here can place a real order. The dispatcher test stubs get_kite.
"""
import json
import threading
from datetime import date

import pytest

import trading_app.algo.second_candle.second_candle_algo as mod
import trading_app.algo.second_candle.sc_live as live
from trading_app.algo.second_candle.second_candle_algo import SecondCandleAlgo

FYERS_SYM = 'NSE:NIFTY25DEC25800CE'


class _Provider:
    def __init__(self, ltp):
        self.ltp_value = ltp

    def ltp(self, symbols):
        return {s: {'last_price': self.ltp_value} for s in symbols}


def _make(tmp_path, monkeypatch, env):
    monkeypatch.setattr(mod, '_STATE_FILE', str(tmp_path / 'sc_state.json'))
    monkeypatch.setattr(mod, '_HISTORY_FILE', str(tmp_path / 'sc_trades_history.json'))
    monkeypatch.setattr(mod, '_ALL_HISTORY_FILE', str(tmp_path / 'sc_trades_all_history.json'))
    monkeypatch.setattr('trading_app.app.utils.user_env.UserEnvManager.get_user_var',
                        staticmethod(lambda u, k, d='': env.get(k, d)))
    a = SecondCandleAlgo.__new__(SecondCandleAlgo)
    a.username = 'test-user'
    a._state_lock = threading.Lock()
    a._expiry = date.today()
    a._lot_size = 65
    a._spot_fail_count = 0
    a._strike_mode = lambda: 'premium250'
    a._fetch_fyers_chain_deltas = lambda provider, spot, t: {}
    a._select_strike = lambda opt_type, spot, provider, deltas, **_kw: (
        25800.0, {'instrument_token': FYERS_SYM, 'tradingsymbol': 'NIFTY25DEC25800CE'})
    alerts = []
    monkeypatch.setattr(live, 'alert', lambda u, cat, title, summary, t=None: alerts.append((cat, title)))
    monkeypatch.setattr(live, 'settle', lambda u, legs, **k: True)
    a.alerts = alerts
    return a


def _leg(name, inst, qty, entry, **kw):
    return dict({'name': name, 'instance': inst, 'lots': qty // 65, 'qty': qty, 'entry': entry,
                 'open': True, 'entry_record': f'E{inst}', 'sl_record': f'S{inst}',
                 'entry_confirmed': True}, **kw)


def test_mode_defaults_to_paper_and_sends_nothing(tmp_path, monkeypatch):
    algo = _make(tmp_path, monkeypatch, {})
    monkeypatch.setattr(live, 'enter', lambda *a, **k: pytest.fail('paper entry reached a broker'))
    assert algo._mode() == 'paper'
    algo._enter_trade('BUY', 25810.0, 25790.0, 25860.0, _Provider(250.0), spot=25811.0)
    t = algo._load_state()['active_trade']
    assert t['mode'] == 'paper' and t['paper'] is True and 'legs' not in t


def test_live_entry_marks_the_day_traded_before_any_order(tmp_path, monkeypatch):
    algo = _make(tmp_path, monkeypatch, {'SC_MODE': 'live'})
    seen = {}

    def fake_enter(username, trade):
        # A crash here must not leave the day free for a second entry.
        st = json.load(open(mod._STATE_FILE))
        seen['traded'] = st['traded_today']
        seen['active'] = st['active_trade'] is not None
        return {'1': _leg('Kite A', 1, 325, 252.4), '2': {'name': 'Dhan', 'instance': 2, 'qty': 0,
                                                          'open': False, 'error': 'not zerodha/fyers'}}
    monkeypatch.setattr(live, 'enter', fake_enter)
    algo._enter_trade('BUY', 25810.0, 25790.0, 25860.0, _Provider(250.0), spot=25811.0)
    assert seen == {'traded': True, 'active': True}
    t = algo._load_state()['active_trade']
    assert t['mode'] == 'live' and t['paper'] is False
    assert t['total_quantity'] == 325 and t['live_entry'] == 252.4
    assert algo.alerts[0][0] == 'sc_fill'


def test_live_entry_with_nothing_filled_alerts_and_books_no_rupees(tmp_path, monkeypatch):
    algo = _make(tmp_path, monkeypatch, {'SC_MODE': 'live'})

    def fake_enter(username, trade):
        trade['live_error'] = 'no account has BROKER_N_SC_ACTIVE=true'
        return {}
    monkeypatch.setattr(live, 'enter', fake_enter)
    monkeypatch.setattr(live, 'exit_leg', lambda *a, **k: pytest.fail('nothing to sell'))
    algo._enter_trade('BUY', 25810.0, 25790.0, 25860.0, _Provider(250.0), spot=25811.0)
    assert algo.alerts[0][0] == 'sc_order_failed'
    algo._provider = _Provider(270.0)
    assert algo._exit_trade('TARGET', 25860.0) is True
    rec = json.load(open(mod._HISTORY_FILE))[0]
    assert rec['mode'] == 'live' and rec['opt_pnl_inr'] is None
    assert rec['live_error'].startswith('no account')


def _live_trade(algo, legs, mode='live'):
    st = algo._load_state()
    st['active_trade'] = {
        'mode': mode, 'direction': 'BUY', 'entry_spot': 25810.0, 'entry_time': date.today().isoformat() + 'T09:17:05',
        'sl_level': 25790.0, 'target_level': 25860.0, 'strike': 25800, 'option_type': 'CE',
        'lot_size': 65, 'expiry': str(date.today()), 'fyers_sym': FYERS_SYM, 'opt_entry_price': 250.0,
        'paper': mode == 'paper', 'broker_entries': [], 'legs': legs,
    }
    st['traded_today'] = True
    algo._save_state(st)


def test_live_exit_sells_every_leg_and_books_the_real_fills(tmp_path, monkeypatch):
    algo = _make(tmp_path, monkeypatch, {})
    _live_trade(algo, {'1': _leg('Kite A', 1, 325, 252.4), '3': _leg('Fyers B', 3, 130, 253.0)})
    fills = {1: 290.1, 3: 289.5}
    sold = []

    def fake_exit(username, trade, leg, quote):
        sold.append((leg['name'], leg['qty']))
        return {'open': False, 'exit': fills[leg['instance']], 'exit_record': f"X{leg['instance']}"}
    monkeypatch.setattr(live, 'exit_leg', fake_exit)
    algo._provider = _Provider(291.0)
    assert algo._exit_trade('TARGET', 25860.0) is True
    assert sold == [('Kite A', 325), ('Fyers B', 130)]
    assert algo._load_state()['active_trade'] is None
    rec = json.load(open(mod._ALL_HISTORY_FILE))[0]
    pnl = round((290.1 - 252.4) * 325 + (289.5 - 253.0) * 130, 2)
    assert rec['mode'] == 'live' and rec['paper'] is False
    assert rec['opt_pnl_inr'] == pnl and rec['lot_size'] == 455
    assert rec['opt_entry_price'] == round((252.4 * 325 + 253.0 * 130) / 455, 2)
    assert rec['quoted_exit'] == 291.0
    assert algo.alerts[-1][0] == 'sc_exit'


def test_a_refused_exit_stays_open_and_is_retried_on_its_first_decision(tmp_path, monkeypatch):
    algo = _make(tmp_path, monkeypatch, {})
    _live_trade(algo, {'1': _leg('Kite A', 1, 325, 252.4)})
    answers = [{'open': True, 'exit_error': 'margin'}, {'open': False, 'exit': 240.0, 'exit_record': 'X1'}]
    monkeypatch.setattr(live, 'exit_leg', lambda *a, **k: answers.pop(0))
    algo._provider = _Provider(241.0)
    assert algo._exit_trade('SL', 25790.0) is False
    t = algo._load_state()['active_trade']
    assert t['exit_pending']['reason'] == 'SL' and t['legs']['1']['open'] is True
    assert algo.alerts[-1][0] == 'sc_order_failed'
    # Whatever later call finishes it, the booked reason is the first decision.
    assert algo._exit_trade('MANUAL', 25700.0) is True
    rec = json.load(open(mod._HISTORY_FILE))[0]
    assert rec['reason'] == 'SL' and rec['exit_spot'] == 25790.0
    assert rec['opt_pnl_inr'] == round((240.0 - 252.4) * 325, 2)
    assert sum(1 for c, _ in algo.alerts if c == 'sc_order_failed') == 1


def test_the_leg_decides_not_the_flag(tmp_path, monkeypatch):
    """Switched back to Paper after a live entry: the position is still sold at the broker."""
    algo = _make(tmp_path, monkeypatch, {'SC_MODE': 'paper'})
    _live_trade(algo, {'1': _leg('Kite A', 1, 65, 250.0)})
    sold = []
    monkeypatch.setattr(live, 'exit_leg', lambda u, t, leg, q: sold.append(leg['name']) or
                        {'open': False, 'exit': 260.0, 'exit_record': 'X1'})
    algo._provider = _Provider(260.0)
    algo._exit_trade('TIME_EXIT', 25830.0)
    assert sold == ['Kite A']


def test_a_backstop_filled_at_the_broker_books_the_trade_at_its_fill(tmp_path, monkeypatch):
    algo = _make(tmp_path, monkeypatch, {})
    _live_trade(algo, {'1': _leg('Kite A', 1, 65, 252.4, backstop=222.4)})
    monkeypatch.setattr(live, 'backstop_filled', lambda u, leg: 221.9)
    monkeypatch.setattr(live, 'exit_leg', lambda *a, **k: pytest.fail('already flat — nothing to sell'))
    algo._provider = _Provider(222.0)
    algo._exit_reference_spot = lambda provider, trade: 25770.0
    algo._sync_backstops()
    assert algo._load_state()['active_trade'] is None
    rec = json.load(open(mod._HISTORY_FILE))[0]
    assert rec['reason'] == 'BACKSTOP' and rec['opt_exit_price'] == 221.9
    assert rec['opt_pnl_inr'] == round((221.9 - 252.4) * 65, 2)


# ── sc_live itself ─────────────────────────────────────────────────────────

ENV = {'BROKER_1_TYPE': 'zerodha', 'BROKER_1_ACTIVE': 'true', 'BROKER_1_SC_ACTIVE': 'true', 'BROKER_1_SC_LOTS': '2',
       'BROKER_2_TYPE': 'dhan', 'BROKER_2_ACTIVE': 'true', 'BROKER_2_SC_ACTIVE': 'true', 'BROKER_2_SC_LOTS': '1',
       'BROKER_3_TYPE': 'fyers', 'BROKER_3_ACTIVE': 'true', 'BROKER_3_SC_ACTIVE': 'true',
       'BROKER_4_TYPE': 'zerodha', 'BROKER_4_ACTIVE': 'true'}


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setattr('trading_app.app.utils.user_env.UserEnvManager.get_user_var',
                        staticmethod(lambda u, k, d='': ENV.get(k, d)))
    from trading_app.app.routes import api
    monkeypatch.setattr(api, 'is_broker_active', lambda u, i: ENV.get(f'BROKER_{i}_ACTIVE') == 'true')
    return api


def test_accounts_are_the_sc_flagged_ones_and_unsized_is_refused(env):
    accts = {a['instance']: a for a in live.accounts('u')}
    assert set(accts) == {1, 2, 3}                        # 4 has no SC flag
    assert accts[1]['lots'] == 2 and accts[1]['stoppable']
    assert not accts[2]['stoppable']                       # dhan
    assert accts[3]['lots'] is None                        # BROKER_3_SC_LOTS unset


def test_enter_buys_each_account_and_rests_a_backstop(env, monkeypatch):
    sent, stops, records = [], [], []
    monkeypatch.setattr(live, 'order_contract_matches', lambda t: None)
    monkeypatch.setattr(env, 'resolve_standard_lot', lambda s: 65)

    def fake_dispatch(**kw):
        inst = next(i for i in range(1, 5) if kw['gate'](i, 'x'))
        sent.append((inst, kw['strategy'], kw['lots_for'](inst)))
        return {'success': True, 'summary': [{'instance': inst, 'quantity': kw['lots_for'](inst) * 65,
                                              'result': {'success': True, 'price': 251.0}}]}
    monkeypatch.setattr(env, '_dispatch_order_to_brokers', fake_dispatch)
    from trading_app.app.order_placement import op_signal_engine as ose
    monkeypatch.setattr(ose, '_place_stop_leg', lambda sig, inst, lots, trig, *a, **k: stops.append((inst, lots, trig)) or 'S1')
    monkeypatch.setattr(ose, '_session', lambda u: {})
    from trading_app.app.utils.mine_order_store import MineOrderStore
    monkeypatch.setattr(MineOrderStore, 'add_order', staticmethod(lambda r: records.append(r) or {**r, 'id': f'R{len(records)}'}))
    trade = {'strike': 25800, 'option_type': 'CE', 'entry_spot': 25810.0, 'sl_level': 25790.0,
             'entry_time': '2026-12-03T09:17:05', 'opt_entry_price': 250.0}
    legs = live.enter('u', trade)
    assert sent == [(1, 'sc', 2)]                          # dhan and the unsized fyers send nothing
    assert legs['1']['qty'] == 130 and legs['1']['open'] and legs['1']['sl_record'] == 'S1'
    assert stops == [(1, 2, round(251.0 - 1.5 * 20.0, 1))]
    assert legs['2']['error'] == 'not zerodha/fyers' and legs['3']['error'] == 'BROKER_N_SC_LOTS unset'
    assert records[0]['source'] == 'sc' and records[0]['strategy'] == 'op' and records[0]['signal_id'] == 'sc-2026-12-03'


def test_enter_sends_nothing_when_the_contract_disagrees(env, monkeypatch):
    monkeypatch.setattr(live, 'order_contract_matches', lambda t: "Kite's X expires 2026-12-09")
    monkeypatch.setattr(env, '_dispatch_order_to_brokers', lambda **kw: pytest.fail('order sent'))
    trade = {'strike': 25800, 'option_type': 'CE', 'entry_spot': 1.0, 'sl_level': 0.0}
    assert live.enter('u', trade) == {} and 'expires' in trade['live_error']


def test_sc_orders_route_on_their_own_flag_and_carry_no_automatic_stop(monkeypatch):
    import inspect
    from trading_app.app.routes import api
    assert "_auto_sl = _auto_sl and strategy != 'sc'" in inspect.getsource(api._dispatch_order_to_brokers)
    env = {'BROKER_1_TYPE': 'zerodha', 'BROKER_1_ACTIVE': 'true', 'BROKER_1_SC_ACTIVE': 'true',
           'BROKER_2_TYPE': 'zerodha', 'BROKER_2_ACTIVE': 'true', 'BROKER_2_CPR_ACTIVE': 'true'}
    monkeypatch.setattr('trading_app.app.utils.user_env.UserEnvManager.get_user_var',
                        staticmethod(lambda u, k, d='': env.get(k, d)))
    tried = []
    monkeypatch.setattr(api, 'get_kite', lambda instance=None, **k: tried.append(instance))
    res = api._dispatch_order_to_brokers(symbol='NIFTY', strike=25800, option_type='CE', action='BUY',
                                         strategy='sc', username='u', session_data={}, lots_for=lambda i: 1)
    assert res['brokers_targeted'] == 1 and tried == [1]
    unsized = api._dispatch_order_to_brokers(symbol='NIFTY', strike=25800, option_type='CE', action='BUY',
                                             strategy='sc', username='u', session_data={})
    assert 'sized by the caller' in unsized['summary'][0]['result']['error']
