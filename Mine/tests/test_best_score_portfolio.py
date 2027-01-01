"""⭐ Best score #1 (specs 184-191 + 115-139, its own /algo tab, 2026-12-08; Simple Trader's eight replaced its old four on
2027-01-01): the strategies of the 🧩 All groups popup's
⚡ Optimize ⭐ Best score #1 set, built as 🏆 All-round #1's — a copy of the live spec, or of the backtest-only 🎓 ALL
Indicators row. Neither the original tabs nor 🏆 change. Scratch env only; no broker, no network."""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(__file__))
from route_app import build_route_app  # noqa: E402
from test_all_round_portfolio import _js_rows  # noqa: E402

from trading_app.algo.simple_trader import simple_trader_algo as algo  # noqa: E402
from trading_app.service import simple_trader_live_engine as sim  # noqa: E402
from trading_app.service import strategy_brokers as sbk  # noqa: E402

BS1 = list(range(184, 192)) + list(range(115, 140))
# the rows ticked on the popup, in its order: a live spec, or a /backtest 🎓 SAI_ROWS id
ROWS = (*range(168, 176), 10, 34, 37, 39, 19, 25, 29, 66, 58, 60, 70, 71, 'c2', 'c3',
        'b1', 'b3', 'd1', 'e2', 'e3', 'e4', 'g1', 's2', 's3', 's5', 's6')
# the popup's chip names (screenshot of 2026-12-08), family by family
CHIPS = ('BANKNIFTY - Both - 3m - #7', 'BANKNIFTY - Both - 5m - #7', 'BANKNIFTY - Both - 5m - #9', 'NIFTY - Both - 3m - #1',
         'NIFTY - Both - 3m - #11', 'NIFTY - Both - 3m - #5', 'NIFTY - Both - 3m - #7', 'SENSEX - Both - 3m - #5',
         'NIFTY - Sell - 5m - #9', 'BANKNIFTY - Buy - 15m - #1', 'BANKNIFTY - Buy - 3m - #10', 'BANKNIFTY - Sell - 3m - #1',
         'SENSEX - Both - 5m - #3', 'SENSEX - Sell - 5m - #1', 'SENSEX - Sell - 3m - #6',
         'BANKNIFTY - Sell - 3m - #29', 'SENSEX - Sell - 5m - #34', 'SENSEX - Sell - 5m - #40',
         'NIFTY - Buy - 1m - #1', 'NIFTY - Buy - 1m - #2', 'NIFTY - Buy - 3m - #2 · SL 12', 'NIFTY - Buy - 3m - #3 · SL 12',
         'BANKNIFTY - Buy - 1m - #1', 'BANKNIFTY - Buy - 1m - #3', 'BANKNIFTY - Buy - 2m - #1', 'BANKNIFTY - Buy - 3m - #2',
         'BANKNIFTY - Buy - 3m - #3', 'BANKNIFTY - Buy - 3m - #4', 'BANKNIFTY - Buy - 15m - #1',
         'SENSEX - Buy - 1m - #2', 'SENSEX - Buy - 1m - #3', 'SENSEX - Buy - 1m - #5', 'SENSEX - Buy - 1m - #6')
FIELDS = ('name', 'cls', 'kind', 'group', 'symbol', 'data', 'bar', 'side', 'premium', 'entry_start',
          'sl_pct', 'tsl_x', 'tsl_y', 'max_trades', 'params', 'fixed', 'rule')


def test_thirty_three_specs_on_their_own_tab_numbered_1_to_33():
    assert [n for n, _k, _p in sim.BS1_TABS] == BS1
    assert [sim.pf_serial(n) for n in BS1] == list(range(1, 34))
    assert all(sim.SPECS[n].portfolio == 'bs1' for n in BS1)
    assert all(k == f'bs1-{n}' and p == f'bs{n}' for n, k, p in sim.BS1_TABS)
    assert tuple(sim.SPECS[n].tab for n in BS1) == CHIPS
    assert sim.PORTFOLIOS['bs1'] == '⭐ Best score #1' and sim.PF_TABS['bs1'] == sim.BS1_TABS


def test_the_other_tabs_are_untouched():
    assert [n for n, _k, _p in sim.AR1_TABS] == [*range(176, 184), *range(78, 111)]
    assert sim.SAI_TABS == []                      # retired from /algo 2026-12-08; the copies stay
    assert all(not sim.SPECS[n].portfolio for n in sim.SPECS if n < 78)


@pytest.mark.parametrize('n,src', [(n, r) for n, r in zip(BS1, ROWS) if isinstance(r, int)])
def test_each_live_copy_is_its_source(n, src):
    c, o = sim.SPECS[n], sim.SPECS.get(src) or sim.RETIRED[src]
    assert c.source == src and c is not o and c.params is not o.params and c.fixed is not o.fixed
    for f in FIELDS:
        assert getattr(c, f) == getattr(o, f), f


@pytest.mark.parametrize('n,row', [(n, r) for n, r in zip(BS1, ROWS) if isinstance(r, str)])
def test_each_backtest_only_row_is_its_backtest_row(n, row):
    r, sp = _js_rows()[row], sim.SPECS[n]
    assert r.get('backtestOnly') and sp.source is None and sp.group == 'sai' and sp.kind == 'st'
    tf = {'minute': 1, '2minute': 2, '3minute': 3, '5minute': 5, '15minute': 15}[r['timeframe']]
    assert (sp.tab, sp.bar, sp.symbol, sp.premium) == (r['tab'], tf, r.get('symbol', 'NIFTY'), r.get('premium', 250))
    assert (sp.sl_pct, sp.tsl_x, sp.tsl_y) == (r.get('sl_pct', 15), r.get('tsl_x', 15), r.get('tsl_y', 10))
    assert (sp.entry_start, sp.fixed['entry_end'], sp.fixed['exit_cutoff'], sp.max_trades, sp.fixed['stop_mode']) == \
        (r['entry_start'], r['entry_end'], r['exit_cutoff'], r['max_trades_per_day'], r['stop_mode'])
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


def test_a_row_also_on_all_round_is_a_separate_copy():
    a = next(n for n in range(95, 111) if sim.SPECS[n].tab == 'NIFTY - Buy - 3m - #2 · SL 12')
    b = BS1[ROWS.index('c2')]
    assert sim.SPECS[a] is not sim.SPECS[b] and sim.SPECS[a].params is not sim.SPECS[b].params
    assert all(getattr(sim.SPECS[a], f) == getattr(sim.SPECS[b], f) for f in FIELDS)


def test_own_flags_files_labels_and_paper_by_default(monkeypatch):
    from trading_app.app.routes import api
    from trading_app.app.utils import event_blackout as eb
    env = {}
    monkeypatch.setattr(algo, '_uvar', lambda u, name, default='': env.get(name, default))
    monkeypatch.setattr(algo.base, '_uvar', lambda u, name, default='': env.get(name, default))
    monkeypatch.setattr(algo.base, '_accts', lambda u, p=None: [])
    for i, n in enumerate(BS1):
        p = algo.PROFILES[n]
        assert p.pfx == f'ST{n}' and p.bpfx == 'BS1' and api._STBB_FLAGS[f'st{n}'] == 'BS1'   # one broker set for the tab
        assert p.state_file().endswith(f'simple_trader_{n}_state.json')
        assert p.label.startswith(f'⭐ Best score #1 · {i + 1}. ')
        assert algo.mode('u', p) == 'paper'
    assert algo.PROFILES[137].label == '⭐ Best score #1 · 31. ALL Indicators · SENSEX - Buy - 1m - #3'
    assert [eb.group_of(f'ST{n}') for n in (184, 115, 122, 125, 129)] == ['bs1'] * 5   # the tab, whatever the family


def test_each_spec_has_its_routes():
    rules = {r.rule for r in build_route_app().url_map.iter_rules()}
    for n in BS1:
        for leaf in ('status', 'settings', 'history', 'start', 'stop'):
            assert f'/api/algo/simple-trader-{n}/{leaf}' in rules


def test_deploy_offers_this_tab_whole():
    rows = [{'name': sim.SPECS[r].tab, 'kind': 'stf', 'symbol': sim.SPECS[r].symbol, 'tab': sim.SPECS[r].tab} for r in ROWS[:8]]
    rows += [{'name': f'st{r}', 'spec': r} for r in ROWS[8:15]]
    rows += [{'name': sim.RETIRED[r].tab, 'kind': 'tst', 'symbol': sim.RETIRED[r].symbol, 'tab': sim.RETIRED[r].tab} for r in (66, 58, 60)]
    rows += [{'name': sim.SPECS[n].tab, 'kind': 'sai', 'symbol': sim.SPECS[n].symbol, 'tab': sim.SPECS[n].tab,
              'own': sim.SPECS[n].source is not None} for n in BS1[18:]]
    r = sbk.resolve(rows)
    pf = {p['id']: p for p in r['portfolios']}
    assert pf['bs1']['size'] == 33 and not pf['bs1']['missing'] and [f['n'] for f in pf['bs1']['found']] == BS1
    assert len(pf['ar1']['missing']) == 3                     # c3, b1, s3 are not on 🏆
    assert r['found'] == [] and [f['n'] for f in pf['simple']['found']] == list(range(168, 176))


def test_overview_groups_it_under_its_title(tmp_path, monkeypatch):
    from trading_app.app.utils.user_env import UserEnvManager
    path = tmp_path / 'bs1.env'
    path.write_text('BROKER_1_TYPE=zerodha\nBROKER_1_NAME=Kite One\nBROKER_1_ACTIVE=true\n')
    monkeypatch.setattr(UserEnvManager, 'get_user_env_file', staticmethod(lambda u: str(path)))
    monkeypatch.setattr(sbk, '_today', lambda n: {})
    UserEnvManager.clear_cache()
    try:
        by = {s['n']: s for s in sbk.overview('u')['strategies']}
        assert by[184]['portfolio'] == 'bs1' and by[184]['group'] == '⭐ Best score #1'
        r = sbk.assign('u', BS1, 1, 2, replace=True)
        assert not r.get('removed')
        assert 'BROKER_1_ST74_ACTIVE' not in path.read_text() and 'BROKER_1_ST2_ACTIVE' not in path.read_text()
    finally:
        UserEnvManager.clear_cache()
