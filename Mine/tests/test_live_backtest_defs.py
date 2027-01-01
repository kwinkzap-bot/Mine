"""The 🧪 Backtest button of every live strategy (service/live_backtest_defs.py, /api/algo/backtest-defs/<tab>): what the
popup sends must build the very engine the live strategy runs — every number, window, side and stop."""
import pandas as pd
import pytest

from tests.route_app import build_route_app
from trading_app.service import live_backtest_defs as lbd
from trading_app.service import simple_trader_live_engine as sim


@pytest.fixture
def env(monkeypatch):
    """No env file: every setting is the strategy's own, unless the test puts one in the dict."""
    over = {}
    from trading_app.app.utils.user_env import UserEnvManager
    monkeypatch.setattr(UserEnvManager, 'get_user_var', staticmethod(lambda user, name, default='': over.get(name, default)))
    return over


@pytest.fixture
def client(monkeypatch):
    import trading_app.app.routes.api as api
    monkeypatch.setattr(api, 'check_auth', lambda: None)
    monkeypatch.setattr(api, 'get_fyers_adapter', lambda *a, **k: object())
    app = build_route_app()
    app.secret_key = 'test'
    with app.test_client() as c:
        with c.session_transaction() as sess:
            sess['user_authenticated'] = True
            sess['username'] = 'test-user'
        yield c


def _settings(n):
    from trading_app.algo.simple_trader import simple_trader_algo as sb
    return sb.settings('test-user', sb.PROFILES[n])


def _rows(key='all'):
    keys = [k for k in sim.SETS] if key == 'all' else [key]
    return [r for k in keys for r in lbd.defs('test-user', k)['rows']]


def test_every_live_strategy_has_a_row_on_its_own_tab(env):
    rows = _rows()
    assert sorted(r['n'] for r in rows) == sorted(sim.SPECS)
    assert [r['n'] for r in lbd.defs('test-user', 'hr1')['rows']] == [n for n, _k, _p in sim.HR1_TABS]
    assert [r['name'].split('.')[0] for r in lbd.defs('test-user', 'ar1')['rows']] == [str(i) for i in range(1, len(sim.AR1_TABS) + 1)]
    assert len({r['id'] for r in rows}) == len(rows)
    assert not [r for r in rows if r['notes']], 'own settings need no note'


def test_every_row_runs_at_one_lot_as_the_capital_popup_assumes(env):
    """💰 Capital (static/js/algo_capital.js) runs each row once and books it at each account's lots itself, so a row sent
    at more than 1 lot, or one that compounds, would be counted twice over."""
    assert {r['body']['lots'] for r in _rows()} == {1}
    assert not [r['id'] for r in _rows() if r['body'].get('compounding') or r['body'].get('compound')]


def test_the_popups_brokerage_is_the_servers():
    import re
    from pathlib import Path
    from trading_app.Backtest.st_bb_rsi_engine import brokerage_for
    js = (Path(__file__).parent.parent / 'static/js/backtest_combined.js').read_text()
    line = next(x for x in js.splitlines() if x.startswith('window.BtBrokerage'))
    table = {int(k): int(v) for k, v in re.findall(r'(\d): (\d+)', line)}
    base, per_lot = map(int, re.search(r': (\d+) \+ \(Math\.floor\(lots\) - 5\) \* (\d+)', line).groups())
    assert {n: table.get(n, base + (n - 5) * per_lot) for n in range(1, 28)} == {n: brokerage_for(n) for n in range(1, 28)}


class _Stop(Exception):
    """Raised where the route would start walking the candles: the arguments are all the test wants."""


def _bars(minutes):
    idx = pd.date_range('2026-11-02 09:15', periods=375, freq='min')
    m = pd.DataFrame({'open': 100.0, 'high': 101.0, 'low': 99.0, 'close': 100.0, 'volume': 1}, index=idx)
    c = m.iloc[::minutes].reset_index(names='date')
    return m, c


def _capture(monkeypatch, client, row):
    """POST the row as the popup does; return the engine arguments the route built and the option pricing it would use."""
    import trading_app.app.routes.api as api
    import trading_app.Backtest.triple_supertrend_engine as tst
    sp, seen = sim.SPECS[row['n']], {}
    m, c = _bars(sp.bar)
    monkeypatch.setattr(api, '_sp_instrument_token', lambda *a, **k: 1)

    def load(_a, _t, symbol, start, end, interval, *args, **kw):
        seen.update(symbol=symbol, interval=interval)
        return m, c, 0, len(c)
    monkeypatch.setattr(api, '_sbr_load_bars', load)
    if sp.kind == 'tst':
        def run(bars, minutes, start, end, bar_minutes, excluded=None, **kw):
            seen.update(bar=bar_minutes, kw=kw)
            raise _Stop
        monkeypatch.setattr(tst, 'run_intraday', run)
    else:
        def init(self, *a, **kw):
            seen['kw'] = kw
            raise _Stop
        monkeypatch.setattr(sp.cls, '__init__', init)
    body = {'symbol': row['symbol'], 'interval': row['interval'], 'start_date': '2026-11-02', 'end_date': '2026-11-02', **row['body']}
    try:
        client.post('/api/backtest/' + row['ep'], json=body)
    except _Stop:
        pass
    return seen


def _expected(sp, s):
    """The arguments the live strategy's own engine is built with (as ⚖ Compare: live_vs_backtest.backtest_simple)."""
    window = {'entry_start': sp.entry_start, 'entry_end': sp.fixed.get('entry_end', '15:14'), 'exit_cutoff': sp.fixed.get('exit_cutoff', '15:14')}
    if sp.kind == 'tst':
        rr = float(s.get('rr') or 0)
        return dict(direction={'long': 'buy', 'short': 'sell'}.get(s['direction'], 'both'), tol_pct=s['tol_pct'], min_wick_pct=s['min_wick_pct'],
                    color=s['color'], confirm_days=s['confirm_days'], break_days=s['break_days'], buffer_pct=s['buffer_pct'],
                    rr=rr if rr > 0 else None, square_off=window['exit_cutoff'], vwap_side=s['vwap_side'], min_adx=s['min_adx'])
    if sp.kind == 'tb':
        out = {k: v for k, v in s.items() if k in sp.params and k != 'stop_touch'}
        return dict(out, stop_mode='touch' if s['stop_touch'] else 'close', modes=s['modes'], outside_bar=s['outside_bar'],
                    direction=s['direction'], vwap_side=s['vwap_side'], max_trades_per_day=s['max_trades'], **window)
    if sp.kind == 'hs':
        from trading_app.service import hull_suite_live_engine as hsl
        return dict({k: s[k] for k in hsl.ENGINE_KEYS if k in s}, max_trades_per_day=s['max_trades'], **window)
    return sim.engine_kwargs(sp, {**s, **window})


@pytest.mark.parametrize('n', sorted(sim.SPECS))
def test_the_request_builds_the_live_engine(env, client, monkeypatch, n):
    sp = sim.SPECS[n]
    if sp.data == 'fut':
        pytest.skip('reads the NIFTY future: test_the_future_strategies_send_their_numbers')
    row = next(r for r in _rows(sim.set_of(sp)) if r['n'] == n)
    seen = _capture(monkeypatch, client, row)
    assert 'kw' in seen, 'the route refused the request before it built the engine'
    assert seen['symbol'] == sp.symbol
    assert seen['interval'] == row['interval'] == ('minute' if sp.bar == 1 else f'{sp.bar}minute')
    want, got = _expected(sp, _settings(n)), seen['kw']
    off = {'cpr_narrow'} if want.get('use_cpr_narrow') is False else set()          # a gate that is off: its number is not read
    diff = {k: (got.get(k, 'absent'), v) for k, v in want.items() if k not in off and got.get(k, 'absent') != v}
    assert not diff, f'{row["name"]}: (backtest, live) {diff}'


def test_the_future_strategies_send_their_numbers(env):
    """Simple Trader 4 / 5 and their copies read the NIFTY future, their routes' default source."""
    for r in _rows():
        sp = sim.SPECS[r['n']]
        if sp.data != 'fut':
            continue
        assert r['ep'] == lbd.SIMPLE_EP[sp.strategy] and r['symbol'] == 'NIFTY' and 'use_future' not in r['body']
        for k, v in sim.engine_kwargs(sp, _settings(sp.n)).items():
            assert r['body'][k] == v, k


def test_the_premium_stop_and_size_are_the_live_ones(env):
    for r in _rows():
        sp, b = sim.SPECS[r['n']], r['body']
        assert b['lots'] == 1
        if sp.kind != 'tst':
            assert (b['premium'], b['sl_pct'], b['tsl_x'], b['tsl_y']) == (sp.premium, sp.sl_pct, sp.tsl_x, sp.tsl_y)
            assert b['price_options'] is True and b['compounding'] is False
        assert r['lot'] == {'NIFTY': 65, 'BANKNIFTY': 30, 'SENSEX': 20}[sp.symbol]


def test_an_edited_live_setting_is_sent_and_named(env):
    env.update(ST195_RSI_LEVEL='55', ST195_PREMIUM='200')
    r = next(r for r in _rows('hr1') if r['n'] == 195)
    assert r['body']['rsi_level'] == 55 and r['body']['premium'] == 200
    assert 'premium 200 (its own 250)' in r['notes'][0] and f"rsi level 55 (its own {sim.SPECS[195].params['rsi_level']:g})" in r['notes'][0]


def test_a_setting_the_route_cannot_take_is_said(env):
    n = next(n for n, sp in sim.SPECS.items() if sp.kind == 'tst')
    env.update({f'ST{n}_PREMIUM': '300', f'ST{n}_RR': '2.5'})
    notes = ' | '.join(next(r for r in _rows(sim.set_of(sim.SPECS[n])) if r['n'] == n)['notes'])
    assert 'the backtest buys the ≈' in notes and 'target in R 2.5' in notes


def test_the_straddle_sends_its_boxes(env):
    from trading_app.algo.straddle import straddle_algo as sa
    from trading_app.app.routes.api import _os_parse
    env.update(STR_STOP_PCT='20', STR_PER_LOT='300000')
    row = lbd.defs('test-user', 'straddle')['rows'][0]
    s = sa.settings('test-user')
    _a, _b, p, lots, _c = _os_parse({'start_date': '2026-01-01', 'end_date': '2026-11-30', **row['body']})
    assert p['stop_pct'] == 20 and p['capital_per_lot'] == 300000 and lots == s['lots']
    for k in ('cadence', 'entry_day', 'skip_one_night', 'target_pct', 'adjust', 'adjust_pts', 'max_adjust', 'wings', 'lock_at', 'lock_to',
              'compounding', 'start_capital'):
        assert p[k] == s[k], k
    assert '%d:%02d' % p['entry_hm'] == s['entry_time']


def test_the_route(env, client):
    d = client.get('/api/algo/backtest-defs/hr1').get_json()
    assert d['success'] and d['title'] == sim.PORTFOLIOS['hr1'] and len(d['rows']) == len(sim.HR1_TABS)
    assert client.get('/api/algo/backtest-defs/straddle').get_json()['rows'][0]['ep'] == 'option-selling'
    assert client.get('/api/algo/backtest-defs/nope').status_code == 404
