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

def test_no_broker_is_paper_even_with_the_old_mode_live(env):
    _, write = env
    write('ST8_MODE=live\n')
    assert _mode(8) == 'paper'


def test_one_zerodha_or_fyers_broker_is_live(env):
    _, write = env
    write('BROKER_2_ST8_ACTIVE=true\nBROKER_2_ST8_LOTS=2\n')
    assert _mode(8) == 'live'
    assert _mode(9) == 'paper'


def test_an_unsupported_or_switched_off_broker_does_not_make_it_live(env):
    _, write = env
    write('BROKER_5_ST8_ACTIVE=true\nBROKER_5_ST8_LOTS=1\nBROKER_7_ST8_ACTIVE=true\nBROKER_7_ST8_LOTS=1\n')
    assert _mode(8) == 'paper'


# ── assign / remove ─────────────────────────────────────────────────────────

def test_assign_writes_active_and_lots_and_goes_live(env):
    path, _ = env
    r = sbk.assign(USER, [8, 1], 1, 3)
    assert r['assigned'] == [8, 1] and r['lots'] == 3
    text = path.read_text()
    for n in (8, 1):
        assert f'BROKER_1_ST{n}_ACTIVE=true' in text and f'BROKER_1_ST{n}_LOTS=3' in text
    assert _mode(8) == 'live' and _mode(1) == 'live'
    a = sbk.assignments(USER)
    assert [(x['instance'], x['lots']) for x in a[8]] == [(1, 3)]


def test_two_brokers_each_keep_their_own_lots(env):
    sbk.assign(USER, [8], 1, 1)
    sbk.assign(USER, [8], 2, 4)
    got = {x['instance']: x['lots'] for x in sbk.assignments(USER)[8]}
    assert got == {1: 1, 2: 4}
    acc = {a['instance']: a['lots'] for a in sb.accounts(USER, sb.PROFILES[8])}
    assert acc == {1: 1, 2: 4}


def test_removing_the_last_broker_is_paper_and_keeps_the_lots(env):
    path, _ = env
    sbk.assign(USER, [8], 1, 2)
    r = sbk.unassign(USER, [8], 1)
    assert r['removed'] == [8]
    assert _mode(8) == 'paper'
    assert 'BROKER_1_ST8_LOTS=2' in path.read_text()


def test_replace_takes_the_broker_off_every_other_strategy(env):
    sbk.assign(USER, [8, 9, 10], 1, 1)
    sbk.assign(USER, [10], 2, 1)
    r = sbk.assign(USER, [10, 1], 1, 2, replace=True)
    assert sorted(r['removed']) == [8, 9]
    on1 = sorted(n for n, rows in sbk.assignments(USER).items() if any(x['instance'] == 1 for x in rows))
    assert on1 == [1, 10]
    assert [x['instance'] for x in sbk.assignments(USER)[10]] == [1, 2]       # broker 2 untouched


@pytest.mark.parametrize('args, msg', [
    (([8], 5, 1), 'zerodha / fyers'),
    (([8], 9, 1), 'not configured'),
    (([999], 1, 1), 'unknown strategy'),
    (([8], 1, 0), 'lots'),
    (([8], 1, 28), 'lots'),
    (([], 1, 1), 'no strategy'),
])
def test_assign_refuses_bad_input(env, args, msg):
    with pytest.raises(sbk.BrokerError, match=msg):
        sbk.assign(USER, *args)


def test_overview_lists_paper_and_live(env):
    sbk.assign(USER, [8], 2, 1)
    d = sbk.overview(USER)
    by = {s['n']: s for s in d['strategies']}
    assert by[8]['mode'] == 'live' and by[9]['mode'] == 'paper'
    assert [b['instance'] for b in d['brokers'] if b['eligible']] == [1, 2, 7]
    assert by[8]['group'] == 'ST Touch Break' and 16 not in by   # Hull Suite's own tabs retired 2026-12-08


# ── ⚡ Optimize rows → live strategies ───────────────────────────────────────

def test_resolve_maps_specs_and_tabs_and_lists_backtest_only_rows():
    from trading_app.service import simple_trader_live_engine as sim
    # Hull Suite / 3 SuperTrend / ALL Indicators have no tab of their own since 2026-12-08: such a row is missing here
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
    assert [f['n'] for f in r['found']] == [1, 8]
    assert r['missing'] == ['Hull', '3ST', 'SAI', 'backtest only', 'wrong index']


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
    r = client.post('/api/algo/strategy-brokers/assign', json={'specs': [8], 'instance': 1, 'lots': 2})
    assert r.status_code == 200 and r.get_json()['assigned'] == [8]
    d = client.get('/api/algo/strategy-brokers').get_json()
    assert next(s for s in d['strategies'] if s['n'] == 8)['mode'] == 'live'
    r = client.post('/api/algo/strategy-brokers/remove', json={'specs': [8], 'instance': 1})
    assert r.get_json()['removed'] == [8]
    r = client.post('/api/algo/strategy-brokers/assign', json={'specs': [8], 'instance': 5, 'lots': 1})
    assert r.status_code == 400


def test_the_tab_can_no_longer_set_mode(client):
    r = client.post('/api/algo/simple-trader-8/settings', json={'mode': 'live'})
    assert r.status_code == 400 and 'brokers' in r.get_json()['error']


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
