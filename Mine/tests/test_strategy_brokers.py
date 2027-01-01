"""The brokers decide paper or live (service/strategy_brokers.py, st_bb_rsi_algo.mode, 2026-12-08).

Every test writes a scratch env file — env/Mine.env is never read or written here, and nothing places an order."""

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(__file__))
from route_app import build_route_app  # noqa: E402

from trading_app.algo.simple_trader import simple_trader_algo as sb  # noqa: E402
from trading_app.app.utils.user_env import UserEnvManager  # noqa: E402
from trading_app.service import strategy_brokers as sbk  # noqa: E402

USER = 'sbk-test-user'
SIMPLE = list(range(168, 176))       # the Simple Trader tab (1-7 until 2026-12-31)
BASE = """BROKER_1_TYPE=zerodha
BROKER_1_NAME=Kite One
BROKER_1_ACTIVE=true
BROKER_2_TYPE=fyers
BROKER_2_NAME=Fyers Two
BROKER_2_ACTIVE=true
BROKER_5_TYPE=kotak
BROKER_5_ACTIVE=true
BROKER_7_TYPE=zerodha
BROKER_7_NAME=Kite Off
BROKER_7_ACTIVE=false
"""


@pytest.fixture
def env(tmp_path, monkeypatch):
    path = tmp_path / f'{USER}.env'
    path.write_text(BASE)
    monkeypatch.setattr(UserEnvManager, 'get_user_env_file', staticmethod(lambda u: str(path)))
    monkeypatch.setattr(sbk, '_today', lambda n: {})
    UserEnvManager.clear_cache()

    def write(extra=''):
        path.write_text(BASE + extra)
        UserEnvManager.clear_cache()
    yield path, write
    UserEnvManager.clear_cache()


def _mode(n):
    return sb.mode(USER, sb.PROFILES[n])


# ── the rule ────────────────────────────────────────────────────────────────
# One broker set per /algo tab since 2026-12-08: Simple Trader (168-175) shares BROKER_<i>_SIMPLE_*, the 🏆 tab BROKER_<i>_AR1_*,
# the ⭐ tab BROKER_<i>_BS1_*. The per-strategy BROKER_<i>_ST<n>_* flags are not read.

def test_no_broker_is_paper_even_with_the_old_mode_live(env):
    _, write = env
    write('ST168_MODE=live\n')
    assert _mode(168) == 'paper'


def test_one_zerodha_or_fyers_broker_is_live_for_the_whole_tab(env):
    _, write = env
    write('BROKER_2_SIMPLE_ACTIVE=true\nBROKER_2_SIMPLE_LOTS=2\n')
    assert all(_mode(n) == 'live' for n in SIMPLE)
    assert _mode(78) == 'paper' and _mode(115) == 'paper'            # other tabs are other sets
    assert [(a['instance'], a['lots']) for a in sb.accounts(USER, sb.PROFILES[170])] == [(2, 2)]


def test_the_old_per_strategy_flag_is_not_read(env):
    _, write = env
    write('BROKER_1_ST168_ACTIVE=true\nBROKER_1_ST168_LOTS=1\nBROKER_1_ST74_ACTIVE=true\nBROKER_1_ST74_LOTS=1\n')
    assert _mode(168) == 'paper' and _mode(78) == 'paper'


def test_an_unsupported_or_switched_off_broker_does_not_make_it_live(env):
    _, write = env
    write('BROKER_5_SIMPLE_ACTIVE=true\nBROKER_5_SIMPLE_LOTS=1\nBROKER_7_SIMPLE_ACTIVE=true\nBROKER_7_SIMPLE_LOTS=1\n')
    assert _mode(168) == 'paper'


def test_the_dispatcher_reads_the_tabs_flag():
    from trading_app.app.routes import api
    assert api._STBB_FLAGS['st168'] == api._STBB_FLAGS['st175'] == 'SIMPLE'
    assert api._STBB_FLAGS['st78'] == 'AR1' and api._STBB_FLAGS['st139'] == 'BS1'


# ── assign / remove ─────────────────────────────────────────────────────────

def test_assign_writes_one_pair_of_flags_for_the_tab(env):
    path, _ = env
    r = sbk.assign(USER, [169], 1, 3)
    assert r['assigned'] == SIMPLE and r['sets'] == ['SIMPLE'] and r['lots'] == 3
    text = path.read_text()
    assert 'BROKER_1_SIMPLE_ACTIVE=true' in text and 'BROKER_1_SIMPLE_LOTS=3' in text and '_ST169_' not in text
    assert all(_mode(n) == 'live' for n in SIMPLE) and _mode(78) == 'paper'
    a = sbk.assignments(USER)
    assert all([(x['instance'], x['lots']) for x in a[n]] == [(1, 3)] for n in SIMPLE)


def test_two_brokers_each_keep_their_own_lots(env):
    sbk.assign(USER, [168], 1, 1)
    sbk.assign(USER, [168], 2, 4)
    got = {x['instance']: x['lots'] for x in sbk.assignments(USER)[172]}
    assert got == {1: 1, 2: 4}
    acc = {a['instance']: a['lots'] for a in sb.accounts(USER, sb.PROFILES[173])}
    assert acc == {1: 1, 2: 4}


def test_removing_the_last_broker_is_paper_and_keeps_the_lots(env):
    path, _ = env
    sbk.assign(USER, [168], 1, 2)
    r = sbk.unassign(USER, [171], 1)
    assert r['removed'] == SIMPLE
    assert all(_mode(n) == 'paper' for n in SIMPLE)
    assert 'BROKER_1_SIMPLE_LOTS=2' in path.read_text()


def test_a_set_on_two_tabs_writes_both(env):
    r = sbk.assign(USER, [168, 78], 2, 1)
    assert r['sets'] == ['SIMPLE', 'AR1'] and len(r['assigned']) == 8 + 41
    assert _mode(115) == 'paper'
    assert sbk.unassign(USER, [78], 2)['sets'] == ['AR1'] and _mode(168) == 'live' and _mode(78) == 'paper'


@pytest.mark.parametrize('args, msg', [
    (([168], 5, 1), 'zerodha / fyers'),
    (([168], 9, 1), 'not configured'),
    (([999], 1, 1), 'unknown strategy'),
    (([8], 1, 1), 'unknown strategy'),            # ST Touch Break left /algo on 2026-12-08
    (([1], 1, 1), 'unknown strategy'),            # the old Simple Trader 1-7 on 2026-12-31
    (([168], 1, 0), 'lots'),
    (([168], 1, 28), 'lots'),
    (([], 1, 1), 'no strategy'),
])
def test_assign_refuses_bad_input(env, args, msg):
    with pytest.raises(sbk.BrokerError, match=msg):
        sbk.assign(USER, *args)


def test_overview_lists_each_tab_as_one_set(env):
    sbk.assign(USER, [168], 2, 1)
    d = sbk.overview(USER)
    by = {s['n']: s for s in d['strategies']}
    assert by[168]['mode'] == by[175]['mode'] == 'live' and by[78]['mode'] == 'paper'
    assert [b['instance'] for b in d['brokers'] if b['eligible']] == [1, 2, 7]
    assert (by[168]['set'], by[168]['set_title'], by[78]['set'], by[115]['set']) == ('simple', 'Simple Trader', 'ar1', 'bs1')
    assert by[168]['group'] == 'Simple Trader' and 8 not in by and 16 not in by   # the other own tabs left /algo 2026-12-08


# ── ⚡ Optimize rows → live strategies ───────────────────────────────────────

def test_resolve_maps_specs_and_tabs_and_lists_backtest_only_rows():
    from trading_app.service import simple_trader_live_engine as sim
    # ST Touch Break / Hull Suite / 3 SuperTrend / ALL Indicators have no tab of their own since 2026-12-08: such a row is missing here
    # (a portfolio copy of it is still found, under r['portfolios'])
    hs = next(n for n, s in sim.RETIRED.items() if s.kind == 'hs')
    tst = next(n for n, s in sim.RETIRED.items() if s.kind == 'tst' and s.symbol == 'BANKNIFTY')
    sai = next(n for n, s in sim.RETIRED.items() if s.group == 'sai')
    rows = [
        {'name': 'ST 1', 'spec': 1},
        {'name': 'Touch', 'spec': 8},
        {'name': 'Hull', 'kind': 'hs', 'symbol': 'NIFTY', 'tab': sim.RETIRED[hs].tab},
        {'name': '3ST', 'kind': 'tst', 'symbol': 'BANKNIFTY', 'tab': '  ' + sim.RETIRED[tst].tab.upper()},
        {'name': 'SAI', 'kind': 'sai', 'symbol': 'NIFTY', 'tab': sim.RETIRED[sai].tab},
        {'name': 'backtest only'},
        {'name': 'wrong index', 'kind': 'sai', 'symbol': 'SENSEX', 'tab': sim.RETIRED[sai].tab},
        {'name': 'dup', 'spec': 8},
    ]
    r = sbk.resolve(rows)
    assert r['found'] == []                           # every own tab is gone (Simple Trader 1-7 on 2026-12-31)
    assert r['missing'] == ['ST 1', 'Touch', 'Hull', '3ST', 'SAI', 'backtest only', 'wrong index', 'dup']


def test_deploy_finds_the_eight_rows_on_their_tab():
    from trading_app.service import simple_trader_live_engine as sim
    rows = [{'name': sim.SPECS[n].tab, 'kind': 'stf', 'symbol': sim.SPECS[n].symbol, 'tab': sim.SPECS[n].tab, 'own': False} for n in SIMPLE]
    pf = [p for p in sbk.resolve(rows)['portfolios'] if p['id'] == 'simple']
    assert [f['n'] for f in pf[0]['found']] == SIMPLE and not pf[0]['missing'] and pf[0]['size'] == 8


# ── routes ──────────────────────────────────────────────────────────────────

@pytest.fixture
def client(env):
    app = build_route_app()
    app.secret_key = 'test'
    with app.test_client() as c:
        with c.session_transaction() as sess:
            sess['username'] = USER
            sess['user_authenticated'] = True
        yield c


def test_routes_assign_list_remove(client):
    r = client.post('/api/algo/strategy-brokers/assign', json={'specs': [170], 'instance': 1, 'lots': 2})
    assert r.status_code == 200 and r.get_json()['assigned'] == SIMPLE
    d = client.get('/api/algo/strategy-brokers').get_json()
    assert next(s for s in d['strategies'] if s['n'] == 172)['mode'] == 'live'
    r = client.post('/api/algo/strategy-brokers/remove', json={'specs': [170], 'instance': 1})
    assert r.get_json()['removed'] == SIMPLE
    r = client.post('/api/algo/strategy-brokers/assign', json={'specs': [170], 'instance': 5, 'lots': 1})
    assert r.status_code == 400


def test_the_tab_can_no_longer_set_mode(client):
    r = client.post('/api/algo/simple-trader-168/settings', json={'mode': 'live'})
    assert r.status_code == 400 and 'brokers' in r.get_json()['error']



# ── the tab's Live / Paper toggle (ALGO_<set>_SWITCH, 2026-12-08 night) ─────────────────────────────────────

def test_the_toggle_on_paper_keeps_the_brokers_but_sends_no_order(env):
    _, write = env
    write('BROKER_1_SIMPLE_ACTIVE=true\nBROKER_1_SIMPLE_LOTS=1\nALGO_SIMPLE_SWITCH=paper\n')
    assert all(_mode(n) == 'paper' for n in SIMPLE)
    assert [a['instance'] for a in sb.accounts(USER, sb.PROFILES[168])] == [1]   # still assigned: open legs still exit there


def test_the_toggle_unset_or_live_leaves_it_to_the_brokers(env):
    _, write = env
    write('BROKER_1_SIMPLE_ACTIVE=true\nBROKER_1_SIMPLE_LOTS=1\n')
    assert _mode(168) == 'live'
    write('BROKER_1_SIMPLE_ACTIVE=true\nBROKER_1_SIMPLE_LOTS=1\nALGO_SIMPLE_SWITCH=live\n')
    assert _mode(168) == 'live'
    write('ALGO_SIMPLE_SWITCH=live\n')                                          # Live with no broker is still paper
    assert _mode(168) == 'paper'


def test_the_toggle_is_per_tab(env):
    _, write = env
    write('BROKER_1_SIMPLE_ACTIVE=true\nBROKER_1_SIMPLE_LOTS=1\nBROKER_1_AR1_ACTIVE=true\nBROKER_1_AR1_LOTS=1\n'
          'ALGO_AR1_SWITCH=paper\n')
    assert _mode(168) == 'live' and _mode(78) == 'paper' and _mode(110) == 'paper'


def test_set_switch_writes_one_flag_and_the_overview_shows_it(env):
    path, _ = env
    path.write_text(BASE + 'BROKER_1_BS1_ACTIVE=true\nBROKER_1_BS1_LOTS=1\n'); UserEnvManager.clear_cache()
    out = sbk.set_switch(USER, [115], 'paper')
    assert out['sets'] == ['BS1'] and out['switch'] == 'paper'
    assert 'ALGO_BS1_SWITCH=paper' in path.read_text()
    rows = {s['n']: s for s in sbk.overview(USER)['strategies']}
    assert rows[120]['switch'] == 'paper' and rows[120]['mode'] == 'paper' and rows[120]['brokers']
    with pytest.raises(ValueError):
        sbk.set_switch(USER, [115], 'maybe')


def test_route_mode_toggles_the_tab(client):
    client.post('/api/algo/strategy-brokers/assign', json={'specs': [168], 'instance': 1, 'lots': 1})
    r = client.post('/api/algo/strategy-brokers/mode', json={'specs': [169], 'mode': 'paper'})
    assert r.status_code == 200 and r.get_json()['sets'] == ['SIMPLE']
    d = client.get('/api/algo/strategy-brokers').get_json()
    assert {s['mode'] for s in d['strategies'] if s['n'] in SIMPLE} == {'paper'}
    client.post('/api/algo/strategy-brokers/mode', json={'specs': [169], 'mode': 'live'})
    d = client.get('/api/algo/strategy-brokers').get_json()
    assert {s['mode'] for s in d['strategies'] if s['n'] in SIMPLE} == {'live'}
    assert client.post('/api/algo/strategy-brokers/mode', json={'specs': [169], 'mode': 'x'}).status_code == 400

# ── the one-time env reset ──────────────────────────────────────────────────

def test_reset_script_clears_every_flag_and_comments_the_mode():
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(__file__)), 'scripts'))
    import strategy_brokers_reset as rs
    out, changes = rs.plan(['BROKER_1_ST8_ACTIVE=true\n', 'BROKER_1_ST8_LOTS=5\n', 'BROKER_2_ST9_ACTIVE=false\n',
                            'ST8_MODE=live\n', 'BROKER_1_TG_ACTIVE=true\n', 'SC_MODE=paper\n'])
    assert out == ['BROKER_1_ST8_ACTIVE=false\n', 'BROKER_1_ST8_LOTS=5\n', 'BROKER_2_ST9_ACTIVE=false\n',
                   '# ST8_MODE=live   # unread since 2026-12-08: the brokers decide paper / live\n',
                   'BROKER_1_TG_ACTIVE=true\n', 'SC_MODE=paper\n']
    assert len(changes) == 2
