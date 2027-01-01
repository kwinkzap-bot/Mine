"""🏆 All-round #1 (specs 176-183 + 78-110, its own /algo tab, 2026-12-08; Simple Trader's eight replaced its old four on
2027-01-01): the strategies of the 🧩 All groups popup's
⚡ Optimize All-round #1 set, each a spec of its own — a copy of the live spec it came from, or the backtest-only
🎓 ALL Indicators row itself. The original tabs must be exactly as they were. Scratch env only; no broker, no network."""
import json
import os
import re
import sys

import pytest

sys.path.insert(0, os.path.dirname(__file__))
from route_app import build_route_app  # noqa: E402

from trading_app.algo.simple_trader import simple_trader_algo as algo  # noqa: E402
from trading_app.app.utils.user_env import UserEnvManager  # noqa: E402
from trading_app.service import simple_trader_live_engine as sim  # noqa: E402
from trading_app.service import strategy_brokers as sbk  # noqa: E402

EIGHT = list(range(176, 184))                 # Simple Trader 168-175
AR1 = EIGHT + list(range(78, 111))
SOURCES = tuple(range(168, 176)) + (10, 14, 34, 35, 37, 38, 39, 40, 19, 25, 29, 66, 57, 58, 60, 70, 71)
# the /backtest 🎓 rows (SAI_ROWS in backtest.js) that were backtest-only, in the order of specs 95-110
NEW_ROWS = ('m3', 'c2', 'c5', 'b3', 'b4', 'd1', 'd3', 'e2', 'e3', 'e4', 'g1', 's1', 's2', 's5', 's6', 'w1')
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _js_rows():
    src = open(os.path.join(ROOT, 'static', 'js', 'backtest.js'), encoding='utf-8').read()
    body = src[src.index('const SAI_ROWS = ['):]
    body = body[body.index('[') + 1:]
    depth, out, cur = 0, [], ''
    for ch in body:
        if ch == ']' and depth == 0:
            break
        if ch == '{':
            depth += 1
        if depth:
            cur += ch
        if ch == '}':
            depth -= 1
            if not depth:
                out.append(cur)
                cur = ''
    rows = {}
    for o in out:
        o = re.sub(r'//[^\n]*', '', o)
        o = re.sub(r"'([^']*)'", lambda m: json.dumps(m.group(1)), o)
        o = re.sub(r'([{,]\s*)(\w+):', r'\1"\2":', o)
        o = re.sub(r',\s*}', '}', o)
        r = json.loads(o)
        rows[r['n']] = r
    return rows


# ── the specs ───────────────────────────────────────────────────────────────

def test_forty_one_specs_on_their_own_tab_numbered_1_to_41():
    assert [n for n, _k, _p in sim.AR1_TABS] == AR1
    assert [sim.ar1_serial(n) for n in AR1] == list(range(1, 42))
    assert all(sim.SPECS[n].portfolio == 'ar1' for n in AR1)
    assert all(k == f'ar1-{n}' and p == f'ar{n}' for n, k, p in sim.AR1_TABS)


def test_the_original_tabs_are_untouched():
    # ST Touch Break / Hull Suite / 3 SuperTrend / ALL Indicators' own tabs were retired on 2026-12-08; their copies here stay
    assert sim.HULL_TABS == sim.TST_TABS == sim.SAI_TABS == []
    assert all(n in sim.RETIRED and not sim.RETIRED[n].portfolio for n, _k, _p in sim.MINE_TABS)   # /backtest's 🧲 list
    assert not [n for n in sim.SPECS if n < 78] and all(n in sim.RETIRED for n in range(1, 8))      # Simple Trader 1-7: 2026-12-31
    assert all(n not in sim.SPECS for n in (*range(111, 115), *range(140, 153)))                    # left; never reused
    assert all(sim.SPECS[n].portfolio == ('bs1' if n < 140 else 'hr1' if n < 168 else 'simple') for n in sim.SPECS if 110 < n < 176)
    assert algo._label(sim.RETIRED[70]) == 'ALL Indicators · NIFTY - Buy - 1m - #1'


@pytest.mark.parametrize('n,src', list(zip(AR1, SOURCES)))
def test_each_copy_is_its_source(n, src):
    c, o = sim.SPECS[n], sim.SPECS.get(src) or sim.RETIRED[src]   # a retired source still templates its copy
    assert c.source == src and c is not o
    for f in ('name', 'cls', 'kind', 'group', 'symbol', 'data', 'bar', 'side', 'premium', 'entry_start',
              'sl_pct', 'tsl_x', 'tsl_y', 'max_trades', 'params', 'fixed', 'rule'):
        assert getattr(c, f) == getattr(o, f), f
    assert c.params is not o.params and c.fixed is not o.fixed
    assert c.tab == (f'{o.symbol} - {o.tab}' if o.group == 'stf' else o.tab)
    assert sim.engine_kwargs(c, {}) == sim.engine_kwargs(o, {}) if c.kind in ('st', 'ema') else True


@pytest.mark.parametrize('n,row', list(zip(range(95, 111), NEW_ROWS)))
def test_each_new_all_indicators_spec_is_its_backtest_row(n, row):
    r, sp = _js_rows()[row], sim.SPECS[n]
    assert r.get('backtestOnly') and sp.source is None and sp.group == 'sai' and sp.kind == 'st'
    tf = {'minute': 1, '2minute': 2, '3minute': 3, '5minute': 5, '15minute': 15}[r['timeframe']]
    assert (sp.tab, sp.bar, sp.symbol) == (r['tab'], tf, r.get('symbol', 'NIFTY'))
    assert sp.premium == r.get('premium', 250)
    assert (sp.sl_pct, sp.tsl_x, sp.tsl_y) == (r.get('sl_pct', 15), r.get('tsl_x', 15), r.get('tsl_y', 10))
    assert (sp.entry_start, sp.fixed['entry_end'], sp.fixed['exit_cutoff'], sp.max_trades) == \
        (r['entry_start'], r['entry_end'], r['exit_cutoff'], r['max_trades_per_day'])
    assert sp.fixed['stop_mode'] == r['stop_mode']
    gates = set(r['gates'].split('+'))
    for g, lab in (('st', 'ST'), ('rsi', 'RSI'), ('bb', 'BB'), ('wr', '%R'), ('cci', 'CCI'), ('ema', 'EMA'), ('pivot', 'PP')):
        assert sp.fixed['use_' + g] == (lab in gates), g
    assert sp.fixed['use_cpr_narrow'] == ('CPR' in gates)
    p = sp.params
    if 'ST' in gates:
        assert (p['st_period'], p['st_mult']) == (r['st_period'], r['st_mult'])
    if 'BB' in gates:
        assert (p['bb_period'], p['bb_mult']) == (r['bb_period'], r['bb_mult'])
    for key, lab in (('rsi_level', 'RSI'), ('wr_level', '%R'), ('cci_level', 'CCI'), ('cpr_narrow', 'CPR')):
        if lab in gates:
            assert p[key] == r[key], key


# ── the threads ─────────────────────────────────────────────────────────────

def test_own_flags_files_labels_and_paper_by_default(monkeypatch):
    from trading_app.app.routes import api
    env = {}
    monkeypatch.setattr(algo, '_uvar', lambda u, name, default='': env.get(name, default))
    monkeypatch.setattr(algo.base, '_uvar', lambda u, name, default='': env.get(name, default))
    monkeypatch.setattr(algo.base, '_accts', lambda u, p=None: [])
    for n in AR1:
        p = algo.PROFILES[n]
        assert p.pfx == f'ST{n}' and p.bpfx == 'AR1' and api._STBB_FLAGS[f'st{n}'] == 'AR1'   # one broker set for the tab
        assert p.state_file().endswith(f'simple_trader_{n}_state.json')
        assert p.label.startswith(f'🏆 All-round #1 · {AR1.index(n) + 1}. ')
        assert algo.mode('u', p) == 'paper'
    assert algo.PROFILES[95].label == '🏆 All-round #1 · 26. ALL Indicators · NIFTY - Buy - 1m - #3'
    assert algo.PROFILES[179].label == '🏆 All-round #1 · 4. Simple Trader · NIFTY - Both - 3m - #1'


def test_the_event_blackout_group_is_the_familys():
    from trading_app.app.utils import event_blackout as eb
    assert [eb.group_of(f'ST{n}') for n in (176, 78, 89, 93, 95)] == ['ar1'] * 5   # the tab, whatever the family


def test_portfolio_threads_share_one_read_and_the_others_do_not(monkeypatch):
    calls = []

    class Feed:
        def historical_data(self, *a, **k):
            calls.append(a)
            return [{'date': '2026-12-08 09:15:00', 'open': 1, 'high': 1, 'low': 1, 'close': 1, 'volume': 0}]

    algo.SharedHistory._cache.clear()
    from datetime import date
    feed, day = Feed(), date(2026, 12, 8)
    for n in (93, 94, 95):            # three NIFTY 1-minute portfolio rows: one read
        algo.SimpleTraderAlgo('u', algo.PROFILES[n])._history_rows(feed, day)
    assert len(calls) == 1
    algo.SimpleTraderAlgo('u', algo.SimpleProfile(sim.RETIRED[70]))._history_rows(feed, day)   # not a portfolio's: reads as before
    algo.SimpleTraderAlgo('u', algo.SimpleProfile(sim.RETIRED[71]))._history_rows(feed, day)
    assert len(calls) == 3
    algo.SharedHistory._cache.clear()


# ── brokers ─────────────────────────────────────────────────────────────────

def _set_rows():
    rows = [{'name': sim.SPECS[n].tab, 'kind': 'stf', 'symbol': sim.SPECS[n].symbol, 'tab': sim.SPECS[n].tab} for n in SOURCES[:8]]
    rows += [{'name': f'st{n}', 'spec': n} for n in SOURCES[8:19]]
    old = sim.RETIRED                   # ST Touch Break / 3 SuperTrend / ALL Indicators: own tabs retired 2026-12-08
    rows += [{'name': old[n].tab, 'kind': 'tst', 'symbol': old[n].symbol, 'tab': old[n].tab} for n in (66, 57, 58, 60)]
    rows += [{'name': old[n].tab, 'kind': 'sai', 'symbol': old[n].symbol, 'tab': old[n].tab} for n in (70, 71)]
    rows += [{'name': sim.SPECS[n].tab, 'kind': 'sai', 'symbol': sim.SPECS[n].symbol, 'tab': sim.SPECS[n].tab,
              'own': False} for n in range(95, 111)]
    return rows


def test_the_set_resolves_to_its_own_tabs_and_to_the_portfolio():
    r = sbk.resolve(_set_rows())
    assert r['found'] == [] and len(r['missing']) == 41                 # no strategy keeps an own tab; 🎓 is a portfolio tab itself
    pf = next(p for p in r['portfolios'] if p['id'] == 'ar1')
    assert pf['id'] == 'ar1' and pf['size'] == 41 and not pf['missing']
    assert [f['n'] for f in pf['found']] == AR1


def test_a_copy_is_never_mistaken_for_its_original():
    sp = sim.SPECS[90]                 # the copy of 57 — same kind, symbol and tab
    r = sbk.resolve([{'name': 'x', 'kind': 'tst', 'symbol': sp.symbol, 'tab': sp.tab}, {'name': 'y', 'spec': 90}])
    assert r['found'] == [] and r['missing'] == ['x', 'y']        # 57's own tab was retired 2026-12-08


BASE = """BROKER_1_TYPE=zerodha
BROKER_1_NAME=Kite One
BROKER_1_ACTIVE=true
"""


@pytest.fixture
def env(tmp_path, monkeypatch):
    path = tmp_path / 'ar1.env'
    path.write_text(BASE + 'BROKER_1_ST8_ACTIVE=true\nBROKER_1_ST8_LOTS=1\nBROKER_1_ST80_ACTIVE=true\nBROKER_1_ST80_LOTS=1\n')
    monkeypatch.setattr(UserEnvManager, 'get_user_env_file', staticmethod(lambda u: str(path)))
    monkeypatch.setattr(sbk, '_today', lambda n: {})
    UserEnvManager.clear_cache()
    yield path
    UserEnvManager.clear_cache()


def test_a_broker_on_the_tab_is_one_flag_for_all_and_leaves_simple_trader_alone(env):
    # one broker set per tab (2026-12-08): the old per-strategy ST8 / ST80 lines are left, and not read
    r = sbk.assign('u', [176, 78], 1, 2, replace=True)
    assert sorted(r['assigned']) == sorted(AR1) and r['sets'] == ['AR1'] and r['removed'] == []
    text = env.read_text()
    assert 'BROKER_1_AR1_ACTIVE=true' in text and 'BROKER_1_AR1_LOTS=2' in text and 'BROKER_1_SIMPLE_ACTIVE' not in text
    assert all(algo.mode('u', algo.PROFILES[n]) == 'live' for n in AR1)
    assert algo.mode('u', algo.PROFILES[168]) == 'paper' and algo.mode('u', algo.PROFILES[115]) == 'paper'


def test_overview_marks_the_portfolio(env):
    d = sbk.overview('u')
    by = {s['n']: s for s in d['strategies']}
    assert by[95]['portfolio'] == by[95]['set'] == 'ar1' and by[95]['group'] == '🏆 All-round #1' and by[168]['portfolio'] == 'simple'
    assert 8 not in by and 70 not in by


def test_each_portfolio_spec_has_its_routes():
    app = build_route_app()
    rules = {r.rule for r in app.url_map.iter_rules()}
    for n in AR1:
        for leaf in ('status', 'settings', 'history', 'start', 'stop'):
            assert f'/api/algo/simple-trader-{n}/{leaf}' in rules


# ── ▶ Start all / ■ Stop all ────────────────────────────────────────────────

class _Thread:
    def __init__(self):
        self.alive = True

    def is_running(self):
        return self.alive

    def stop(self):
        self.alive = False


def test_start_all_is_one_env_write_and_starts_each_thread(env, monkeypatch):
    started, writes = [], []
    real = UserEnvManager.save_user_vars
    monkeypatch.setattr(UserEnvManager, 'save_user_vars', staticmethod(lambda u, v: writes.append(dict(v)) or real(u, v)))
    monkeypatch.setattr(algo, 'ensure_running', lambda u, source='', p=None: started.append(p.spec.n) or True)
    monkeypatch.setattr(algo, 'get_instance', lambda u, p=None: None)
    r = sbk.set_running('u', AR1, True)
    assert len(writes) == 1 and writes[0] == {f'ST{n}_ENABLED': 'true' for n in AR1}
    assert started == AR1 and r['started'] == AR1 and r['enabled'] is True


def test_stop_all_disables_every_one_and_stops_the_running_threads(env, monkeypatch):
    threads = {n: _Thread() for n in AR1[:5]}
    monkeypatch.setattr(algo, 'get_instance', lambda u, p=None: threads.get(p.spec.n))
    monkeypatch.setattr(algo, 'ensure_running', lambda *a, **k: pytest.fail('stop must not start anything'))
    r = sbk.set_running('u', AR1, False)
    assert r['stopped'] == AR1[:5] and not r['running']
    assert all(f'ST{n}_ENABLED=false' in env.read_text() for n in AR1)
    assert 'ST8_ENABLED' not in env.read_text()          # the original tabs are not touched


def test_the_route_takes_start_and_stop(env, monkeypatch):
    monkeypatch.setattr(algo, 'ensure_running', lambda u, source='', p=None: False)
    monkeypatch.setattr(algo, 'get_instance', lambda u, p=None: None)
    app = build_route_app()
    app.secret_key = 'test'
    c = app.test_client()
    with c.session_transaction() as s:
        s['user_authenticated'], s['username'] = True, 'u'
    r = c.post('/api/algo/strategy-brokers/stop', json={'specs': AR1})
    assert r.status_code == 200 and r.get_json()['enabled'] is False
    assert sbk.overview('u')['strategies'][0].get('running') is False


# ── shared reads (2026-12-11) ───────────────────────────────────────────────

def _bars_1m(n=60):
    from datetime import datetime, timedelta
    t0 = datetime(2026, 12, 11, 9, 15)
    return [{'date': t0 + timedelta(minutes=i), 'open': 100 + i, 'high': 101 + i, 'low': 99 + i, 'close': 100.5 + i,
             'volume': 1} for i in range(n)]


def test_portfolio_threads_share_the_candles_but_not_the_frame():
    from datetime import datetime
    now, raw = datetime(2026, 12, 11, 10, 15, 4), _bars_1m()
    algo._SharedCandles._made.clear()
    a, b = (algo.SimpleTraderAlgo('u', algo.PROFILES[n]) for n in (89, 100))                # two 3-minute rows
    alone = algo.StBbRsiAlgo._candles(a, raw, now)
    one = a._candles(raw, now)
    assert one.equals(alone) and len(one)                           # the same candles as the thread would build itself
    one.iloc[0, 0] = -1.0                                           # a thread may write on its own copy
    assert a._candles(raw, now).equals(alone)
    assert algo._SharedCandles.get(raw, a.spec.bar, now, lambda: 1 / 0).equals(alone)     # built once
    later = datetime(2026, 12, 11, 10, 16, 4)
    assert a._candles(raw, later).equals(algo.StBbRsiAlgo._candles(a, raw, later))        # never across a minute
    algo._SharedCandles._made.clear()
    assert b.spec.portfolio


@pytest.mark.usefixtures('retired_specs')
def test_only_the_portfolio_threads_use_the_shared_kite_session(monkeypatch):
    kite = type('Kite', (), {'access_token': 'tok'})()
    monkeypatch.setattr(algo.StBbRsiAlgo, '_kite', lambda self: kite)
    algo.SharedKite._books.clear()
    assert isinstance(algo.SimpleTraderAlgo('u', algo.PROFILES[78])._kite(), algo.SharedKite)
    own = algo.SimpleTraderAlgo('u', algo.PROFILES[2])
    assert own._kite() is kite
    trade = {'n': 1, 'status': 'open'}                 # entered, strike not picked yet: the entry still reads for itself
    own.state = {'day': {'trades': [trade]}}
    assert own._kite() is kite
    trade['legs'] = {'1': {'open': True, 'entry': 250.0}}                                  # held: watched together
    assert isinstance(own._kite(), algo.SharedKite)
    trade['legs']['1']['open'] = False
    assert own._kite() is kite
    algo.SharedKite._books.clear()
    monkeypatch.setattr(algo.StBbRsiAlgo, '_kite', lambda self: None)
    assert algo.SimpleTraderAlgo('u', algo.PROFILES[78])._kite() is None
