"""📈 Highest return #1 (specs 150-167, its own /algo tab and /backtest group, 2026-12-10): the ⚡ Optimize Highest return a
year #1 set of 🔎 All Best Params, replaced the same day by the 18 rows the user ticked there. Its rows are Find Best Params rows with numbers of their own, recovered by re-running the
boards offline; the table here is what those boards said. Scratch env only; no broker, no network."""
import os
import re
import sys

import pytest

sys.path.insert(0, os.path.dirname(__file__))
from route_app import build_route_app  # noqa: E402

from trading_app.algo.simple_trader import simple_trader_algo as algo  # noqa: E402
from trading_app.service import simple_trader_live_engine as sim  # noqa: E402
from trading_app.service import strategy_brokers as sbk  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HR1 = list(range(150, 168))
TB = ('st_period', 'st_mult', 'modes', 'stop', 'min_wick_pct', 'touch_tol_pct', 'min_body_pct', 'outside_bar', 'from', 'until',
      'off', 'day', 'vwap_side', 'be', 'lock', 'sl')
# n: (symbol, bar, direction, the board row)
TOUCH = {
    153: ('NIFTY', 3, 'long', (14, 3, 'through', 'close', 25, 0, 0, 'close', '10:30', '14:30', '15:15', 1, False, 0, 0, 20)),
    154: ('NIFTY', 5, 'long', (10, 3, 'through', 'close', 25, 0.02, 50, 'close', '10:30', '14:30', '15:15', 1, False, 0, 0, 20)),
    155: ('NIFTY', 3, 'short', (10, 3, 'through', 'close', 25, 0.02, 25, 'close', '09:30', '13:00', '15:00', 5, False, 0, 0, 20)),
    156: ('BANKNIFTY', 15, 'both', (7, 2, 'through', 'close', 25, 0, 0, 'first', '09:15', '14:30', '15:15', 5, False, 1, 0.25, 25)),
    157: ('BANKNIFTY', 15, 'long', (14, 3, 'bounce', 'close', 0, 0.05, 0, 'first', '09:15', '14:30', '15:15', 5, False, 1, 0, 25)),
    158: ('BANKNIFTY', 3, 'short', (7, 2.5, 'through', 'touch', 0, 0, 0, 'close', '09:30', '11:30', '15:15', 5, True, 2, 1, 0)),
    159: ('BANKNIFTY', 5, 'short', (10, 3, 'through', 'touch', 0, 0, 0, 'close', '09:15', '15:14', '15:15', 1, True, 0, 0, 25)),
    160: ('SENSEX', 15, 'both', (7, 1.5, 'bounce', 'touch', 25, 0, 0, 'first', '10:00', '15:14', '15:15', 1, False, 2, 1, 20)),
    161: ('SENSEX', 3, 'long', (7, 2, 'bounce', 'touch', 25, 0, 0, 'close', '09:30', '14:30', '15:15', 2, False, 2, 1, 30)),
    162: ('SENSEX', 15, 'short', (10, 2, 'bounce', 'close', 0, 0.05, 0, 'first', '10:00', '15:14', '15:15', 5, False, 1, 0.5, 0)),
}


def test_eighteen_specs_on_their_own_tab_and_the_others_unchanged():
    assert [n for n, _k, _p in sim.HR1_TABS] == HR1 and sim.PF_TABS['hr1'] == sim.HR1_TABS
    assert all(k == f'hr1-{n}' and p == f'hr{n}' for n, k, p in sim.HR1_TABS)
    assert [sim.pf_serial(n) for n in HR1] == list(range(1, 19))
    assert not any(n in sim.SPECS for n in range(140, 150))         # the first set's numbers are not reused
    assert all(sim.SPECS[n].source is None for n in HR1)
    assert [sim.family(sim.SPECS[n]) for n in HR1] == ['Simple Trader'] * 3 + ['ST Touch Break'] * 10 + ['Hull Suite'] + \
        ['ALL Indicators'] * 4
    assert len(sim.AR1_TABS) == 37 and len(sim.BS1_TABS) == 29 and all(n in sim.RETIRED for n in range(1, 8))
    # the originals keep their numbers (a portfolio row has its own params dict)
    assert sim.RETIRED[2].params['rsi_exit'] == 45 and sim.RETIRED[7].params['rsi_level'] == 68 and sim.RETIRED[5].params['cci_level'] == 280
    assert (sim.RETIRED[5].symbol, sim.RETIRED[5].data, sim.RETIRED[5].premium, sim.RETIRED[5].params['rsi_level']) == ('NIFTY', 'fut', 250, 78)


def test_no_name_is_shared_with_another_tab():
    """🚀 Deploy finds a row by (family, index, name): a same-named older row has other numbers."""
    key = lambda sp: ('sai' if sp.group == 'sai' else sp.kind, sp.symbol, sp.tab.lower())
    other = {key(sp) for sp in [*sim.SPECS.values(), *sim.RETIRED.values()] if sp.portfolio != 'hr1'}
    mine = [key(sim.SPECS[n]) for n in HR1]
    assert len(set(mine)) == 18 and not set(mine) & other


def test_the_simple_trader_rows():
    a, b, c = (sim.SPECS[n] for n in (150, 151, 152))
    box = lambda sp: (sp.symbol, sp.data, sp.bar, sp.side, sp.premium, sp.sl_pct, sp.tsl_x, sp.tsl_y, sp.max_trades)
    assert a.params == dict(st_period=10, st_mult=1.5, ema_period=200, rsi_period=20, rsi_entry=30, rsi_exit=50, cci_period=20,
                            cci_level=-200, wr_period=14, wr_level=-85, bb_period=20, bb_mult=2, cpr_narrow=0.2)
    assert box(a) == ('NIFTY', 'spot', 3, 'short', 250, 15, 5, 5, 5)
    assert b.params == dict(st_period=14, st_mult=2, rsi_period=14, rsi_level=78, cci_period=20, cci_level=350, wr_period=14,
                            wr_level=-15, bb_period=15, bb_mult=2)
    assert box(b) == ('NIFTY', 'fut', 3, 'long', 250, 15, 0, 0, 5)           # strategy 5 on NIFTY reads the future, as its board
    assert c.params == dict(st_period=10, st_mult=1.5, rsi_period=14, rsi_level=72, rsi_cap=80, bb_period=15, bb_mult=2.5,
                            wr_period=14, wr_level=-10, cpr_narrow=0.2)
    assert box(c) == ('SENSEX', 'spot', 5, 'long', 500, 15, 15, 10, 5)


@pytest.mark.parametrize('n', TOUCH)
def test_the_touch_break_rows_and_the_live_engine_reads_every_number(n):
    import pandas as pd
    from trading_app.service import st_touch_break_live_engine as tb
    symbol, bar, direction, row = TOUCH[n]
    r, sp = dict(zip(TB, row)), sim.SPECS[n]
    assert (sp.symbol, sp.bar, sp.premium, sp.entry_start, sp.max_trades) == (symbol, bar, 250 if symbol == 'NIFTY' else 500, r['from'], r['day'])
    assert (sp.sl_pct, sp.tsl_x, sp.tsl_y, sp.fixed['entry_end'], sp.fixed['exit_cutoff']) == (r['sl'], 0, 0, r['until'], r['off'])
    ix = pd.date_range('2026-12-09 09:15', periods=25, freq=f'{bar}min')
    bars = pd.DataFrame({'date': ix, 'open': 100.0, 'high': 101.0, 'low': 99.0, 'close': 100.0})
    e = tb.engine_for(bars, {**sp.fixed, **sp.params, 'max_trades': sp.max_trades}, sp.bar)
    assert (e.st_period, e.st_mult, e.modes, e.stop_mode, e.outside_bar, e.direction, bool(e.vwap_side), e.breakeven_rr, e.lock_to_rr) == \
        (r['st_period'], r['st_mult'], r['modes'], r['stop'], r['outside_bar'], direction, r['vwap_side'], r['be'], r['lock'])
    assert (sp.params['min_wick_pct'], sp.params['touch_tol_pct'], sp.params['min_body_pct']) == \
        (r['min_wick_pct'], r['touch_tol_pct'], r['min_body_pct'])


def test_the_hull_row_and_the_live_engine_reads_every_number():
    import pandas as pd
    from trading_app.service import hull_suite_live_engine as hsl
    sp = sim.SPECS[163]
    assert (sp.symbol, sp.bar, sp.premium, sp.sl_pct, sp.entry_start, sp.max_trades) == ('SENSEX', 15, 500, 25, '09:45', 2)
    assert sp.fixed == dict(direction='both', slow_slope=False, stop_mode='two_bar', entry_end='13:30', exit_cutoff='15:15')
    assert sp.params == dict(slow_len=200, medium_len=50, fast_len=20, pullback_bars=24, max_wait=3, rr=0, slope_bars=3,
                             pullback_pct=0.2, stop_buffer=5, max_risk=0, breakeven_rr=1.5, lock_to_rr=0.25, trail_atr=4)
    assert sp.rule.startswith('SENSEX 15-min') and '≈500 CE' in sp.rule
    ix = pd.date_range('2026-12-09 09:15', periods=25, freq='15min')
    bars = pd.DataFrame({'date': ix, 'open': 100.0, 'high': 101.0, 'low': 99.0, 'close': 100.0})
    e = hsl.engine_for(bars, {**sp.fixed, **sp.params, 'max_trades': 2, 'entry_start': '09:45'}, 15)
    assert (e.slow_len, e.medium_len, e.fast_len, bool(e.slow_slope), e.stop_mode, e.lock_to_rr, e.trail_atr) == \
        (200, 50, 20, False, 'two_bar', 0.25, 4)


def test_the_all_indicators_rows():
    on = lambda sp: {k[4:] for k, v in sp.fixed.items() if k.startswith('use_') and v}
    num = lambda sp: (sp.symbol, sp.bar, sp.premium, sp.params['st_period'], sp.params['st_mult'], sp.params['bb_period'], sp.params['bb_mult'],
                      sp.fixed['stop_mode'], sp.entry_start, sp.fixed['entry_end'], sp.fixed['exit_cutoff'],
                      sp.max_trades, sp.sl_pct, sp.tsl_x, sp.tsl_y)
    a, b, c, d = (sim.SPECS[n] for n in (164, 165, 166, 167))
    assert [on(x) for x in (a, b, c, d)] == [{'st', 'rsi', 'bb', 'cci', 'pivot'}, {'st', 'rsi', 'bb', 'pivot'},
                                             {'st', 'bb', 'pivot', 'cpr_narrow'}, {'st', 'bb', 'wr', 'cci', 'pivot', 'cpr_narrow'}]
    assert num(a) == ('BANKNIFTY', 2, 500, 7, 2, 15, 2.5, 'close', '09:15', '15:14', '15:00', 5, 15, 10, 5)
    assert num(b) == ('BANKNIFTY', 3, 500, 7, 1.5, 20, 2.5, 'touch', '10:00', '15:14', '15:00', 2, 15, 15, 10)
    assert num(c) == ('SENSEX', 1, 500, 7, 2.5, 20, 3.5, 'close', '09:15', '15:14', '15:14', 5, 15, 10, 5)
    assert num(d) == ('SENSEX', 1, 500, 7, 2.5, 20, 3.5, 'touch', '09:15', '15:14', '15:14', 5, 15, 10, 5)
    assert (a.params['rsi_level'], a.params['cci_level'], b.params['rsi_level']) == (70, 150, 70)
    assert (c.params['cpr_narrow'], d.params['cpr_narrow'], d.params['wr_level'], d.params['cci_level']) == (0.2, 0.2, -40, 0)


def test_paper_until_a_broker_is_assigned_and_one_set_for_the_tab(monkeypatch, tmp_path):
    from trading_app.app.routes import api
    from trading_app.app.utils.user_env import UserEnvManager
    path = tmp_path / 'hr1.env'
    path.write_text('BROKER_1_TYPE=zerodha\nBROKER_1_NAME=Kite One\nBROKER_1_ACTIVE=true\nBROKER_1_AR1_ACTIVE=true\nBROKER_1_AR1_LOTS=1\n')
    monkeypatch.setattr(UserEnvManager, 'get_user_env_file', staticmethod(lambda u: str(path)))
    monkeypatch.setattr(sbk, '_today', lambda n: {})
    UserEnvManager.clear_cache()
    try:
        for i, n in enumerate(HR1):
            p = algo.PROFILES[n]
            assert p.bpfx == 'HR1' and api._STBB_FLAGS[f'st{n}'] == 'HR1' and p.state_file().endswith(f'simple_trader_{n}_state.json')
            assert p.label.startswith(f'📈 Highest return #1 · {i + 1}. ')
            assert algo.mode('u', p) == 'paper'                  # another tab's broker does not reach this one
        by = {s['n']: s for s in sbk.overview('u')['strategies']}
        assert by[150]['set'] == 'hr1' and by[150]['set_title'] == '📈 Highest return #1'
        sbk.assign('u', HR1, 1, 1)
        assert 'BROKER_1_HR1_ACTIVE=true' in path.read_text()
    finally:
        UserEnvManager.clear_cache()


def test_routes_deploy_and_the_page_tab_list():
    rules = {r.rule for r in build_route_app().url_map.iter_rules()}
    assert all(f'/api/algo/simple-trader-{n}/{leaf}' in rules for n in HR1 for leaf in ('status', 'settings', 'history', 'start', 'stop'))
    rows = [{'name': sim.SPECS[n].tab, 'kind': 'sai' if sim.SPECS[n].group == 'sai' else sim.SPECS[n].kind,
             'symbol': sim.SPECS[n].symbol, 'tab': sim.SPECS[n].tab, 'own': False} for n in HR1]
    r = sbk.resolve(rows)
    assert [p['id'] for p in r['portfolios']] == ['hr1'] and [f['n'] for f in r['portfolios'][0]['found']] == HR1
    js = open(os.path.join(ROOT, 'static/js/algo.js')).read()
    assert '_pfPrefix(tab)' in js and '_pfPrefix(t)' in js       # any portfolio id switches; no list to extend


def test_the_backtest_group_carries_the_live_numbers():
    from trading_app.app.routes.pages import _pf_own_rows
    own = _pf_own_rows()
    assert list(own) == ['simple', 'hr1'] and own['hr1']['title'] == '📈 Highest return #1'
    rows = own['hr1']['rows']
    assert [r['t']['n'] for r in rows] == HR1 and [r['kind'] for r in rows] == \
        ['st'] * 3 + ['stb'] * 10 + ['hs'] + ['sai'] * 4
    assert [r['st'] for r in rows] == [2, 5, 7] + [None] * 15
    assert [r['t']['timeframe'] for r in rows] == \
        ['3minute', '3minute', '5minute', '3minute', '5minute', '3minute', '15minute', '15minute', '3minute', '5minute', '15minute', '3minute',
         '15minute', '15minute', '2minute', '3minute', 'minute', 'minute']
    for r in rows:
        sp, t = sim.SPECS[r['t']['n']], r['t']
        assert (t['symbol'], t['premium'], t['sl_pct'], t['max_trades_per_day'], t['start']) == \
            (sp.symbol, sp.premium, sp.sl_pct, sp.max_trades, '2020-01-01')
        if r['kind'] != 'stb':
            assert all(t[k] == v for k, v in sp.params.items())
    assert [r['t']['gates'] for r in rows[14:]] == ['ST+RSI+BB+CCI+PP', 'ST+RSI+BB+PP', 'ST+BB+PP+CPR', 'ST+BB+%R+CCI+PP+CPR']
    assert (rows[13]['t']['direction'], rows[13]['t']['slow_slope'], rows[13]['t']['stop_mode']) == ('both', False, 'two_bar')
    js = open(os.path.join(ROOT, 'static/js/backtest.js')).read()
    form = js[js.index('const PF_OWN_ST = {'):js.index('function pfOwnOrReset')]
    for st in (2, 5, 7):
        assert re.search(rf'\b{st}: {{ p:', form), st          # each Simple Trader row has a form to fill
