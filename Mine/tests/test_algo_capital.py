"""💰 Capital on /algo (static/js/algo_capital.js) counts every algo of the Option group. A tab added there without a backtest
row for the popup fails here, so it cannot be left out in silence."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from trading_app.service import live_backtest_defs as lbd
from trading_app.service import simple_trader_live_engine as sim

ROOT = Path(__file__).resolve().parent.parent
JS = ROOT / 'static' / 'js'


@pytest.fixture
def env(monkeypatch):
    over = {}
    from trading_app.app.utils.user_env import UserEnvManager
    monkeypatch.setattr(UserEnvManager, 'get_user_var', staticmethod(lambda user, name, default='': over.get(name, default)))
    return over


def _option_tabs():
    """The data-tb of every Option tab in algo.html, the portfolio loop written out."""
    tabs = re.findall(r'<button class="ag-tab[^>]*?data-grp="option"[^>]*', (ROOT / 'templates/algo.html').read_text(encoding='utf-8'))
    assert tabs and all('data-tb="' in t for t in tabs), 'every Option tab needs a data-tb'
    out = []
    for t in tabs:
        tb = re.search(r'data-tb="([^"]+)"', t).group(1)
        out += [f'set:{k}' for k in sim.PORTFOLIOS] if '{{' in tb else [tb]
    return out


def test_every_option_algo_has_rows_the_popup_can_count(env):
    tabs, ids = _option_tabs(), []
    assert 'ovn' in tabs and tabs.count('set:simple') == 1
    for tb in tabs:
        key = tb.removeprefix('set:')
        assert key in lbd.KEYS, f'{tb}: add it to live_backtest_defs'
        d = lbd.defs('test-user', key)
        assert d['rows'] and all(r['body'].get('lots') == 1 for r in d['rows']), f'{tb}: the popup books 1-lot runs at each account'
        if not tb.startswith('set:'):
            assert set(d['book']) == {'live', 'enabled', 'accounts'}, f'{tb}: which accounts does it trade at?'
        ids += [r['id'] for r in d['rows']]
    assert len(ids) == len(set(ids))


def test_overnight_momentum_gives_the_accounts_it_trades_at(env, monkeypatch):
    import trading_app.app.routes.api as api
    monkeypatch.setattr(api, 'is_broker_active', lambda *a, **k: True)
    env.update(BROKER_1_TYPE='zerodha', BROKER_1_NAME='A', BROKER_2_TYPE='zerodha', BROKER_2_NAME='B', BROKER_2_OVN_ACTIVE='true', BROKER_2_OVN_LOTS='3')
    account = [{'i': 2, 'name': 'B', 'lots': 3}]
    assert lbd.defs('test-user', 'ovn')['book'] == {'live': False, 'enabled': True, 'accounts': account}
    env.update(OVN_MODE='live', OVN_ENABLED='false')
    assert lbd.defs('test-user', 'ovn')['book'] == {'live': True, 'enabled': False, 'accounts': account}


@pytest.mark.skipif(not shutil.which('node'), reason='node is not installed')
def test_the_popup_reads_the_tab_bar_and_names_what_it_cannot_count():
    src = (JS / 'algo_capital.js').read_text(encoding='utf-8')
    code = '''
const tab = (tb, name) => ({ dataset: { tb }, childNodes: [{ nodeType: 3, textContent: name }] });
const document = { querySelectorAll: () => [tab('set:simple', 'Simple Trader '), tab('ovn', 'Overnight'), tab('new', 'Brand new')], getElementById: () => null };
const window = { StratBrokers: { load: async () => ({ strategies: [{ n: 1, mode: 'live', enabled: true, brokers: [{ usable: true, instance: 1, name: 'A', lots: 1 }] }] }) } };
const book = { live: false, enabled: true, accounts: [{ i: 2, name: 'B', lots: 3 }] };
const answers = { simple: { success: true, title: 'Simple Trader', rows: [{ n: 1 }] }, ovn: { success: true, title: 'Overnight', rows: [{ n: 1 }], book } };
const fetch = async (u) => ({ json: async () => answers[u.split('/').pop()] || { success: false, error: 'unknown tab' } });
''' + src.replace("    window.algoCapitalOpen = async", "    window.gather = gather;\n    window.algoCapitalOpen = async") + '''
window.gather().then(d => console.log(JSON.stringify(d)));
'''
    out = json.loads(subprocess.run(['node', '-e', code], capture_output=True, text=True, check=True).stdout)
    assert [t['key'] for t in out['tabs']] == ['simple', 'ovn']
    simple, ovn = (t['list'][0] for t in out['tabs'])
    assert simple['live'] and simple['accounts'][0]['name'] == 'A'
    # its number is 1 as well, but it is not Simple Trader 1: paper, at its own account
    assert not ovn['live'] and ovn['accounts'] == [{'i': 2, 'name': 'B', 'lots': 3}]
    assert [m['name'] for m in out['missing']] == ['Brand new'] and out['missing'][0]['why'] == 'unknown tab'


@pytest.mark.skipif(not shutil.which('node'), reason='node is not installed')
def test_the_drawdown_counts_slippage_as_the_profit_does():
    """Until 2027-01-01 the Slippage box came off the profit but not off ②, so the capital read too low."""
    combined = (JS / 'backtest_combined.js').read_text(encoding='utf-8')
    needer = ''.join(re.search(rf'window\.{f} = function.*?\n}};\n', combined, re.S).group(0) for f in ('BtCapitalNeeder', 'BtYearReturn', 'BtLast3Years'))
    src = (JS / 'algo_capital.js').read_text(encoding='utf-8')
    code = """
const document = { querySelectorAll: () => [], querySelector: () => null, getElementById: () => null };
let slip = 0, cfg = null;
const window = { BtSlip: () => slip, BtBrokerage: (l) => 100 * l, algoBacktestDef: (r) => r, BtGroupCombined: (c) => { cfg = c; return {}; } };
""" + needer + src.replace('    window.algoCapitalOpen = async', '    window.make = make;\n    window.algoCapitalOpen = async') + """
const day = (d, gross) => ({ entry: `2026-01-0${d} 10:00`, exit: `2026-01-0${d} 11:00`, prem: 100, lots: 1, lotSize: 10, gross });
const rows = [day(1, 1100), day(2, -400), day(3, -400)];
window.make({ missing: [], tabs: [{ key: 'x', title: 'X', maxOpen: 0, list: [{ r: { id: 'a', n: 1, name: 'A', about: '' }, accounts: [{ i: 1, name: 'Acc', lots: 2 }], live: true }] }] });
const ctx = { rows: () => rows, on: () => true, status: () => 'done', unpriced: () => false, since: () => '2026-01-01', msg: () => '', from: '2026-01-01', to: '2026-01-31' };
const out = {};
for (slip of [0, 300]) {
    const el = { dataset: { wired: '1' }, querySelector: () => null, querySelectorAll: () => [] };
    cfg.top(el, ctx);
    out[slip] = [...el.innerHTML.split('By tab')[0].matchAll(/acap-t?v ?">([^<]*)/g)].map(m => m[1]);
}
console.log(JSON.stringify(out));
"""
    out = json.loads(subprocess.run(['node', '-e', code], capture_output=True, text=True, check=True).stdout)
    # 2 lots: premium 100 × 10 × 2; two losers of 800 + 200 brokerage each, and 300 more each with slippage
    assert out['0'] == ['₹4,000', '₹2,000', '₹2,000']
    assert out['300'][:3] == ['₹4,600', '₹2,000', '₹2,600']


@pytest.mark.skipif(not shutil.which('node'), reason='node is not installed')
def test_the_last_3_years_return_is_beside_the_return_a_year():
    combined = (JS / 'backtest_combined.js').read_text(encoding='utf-8')
    fns = ''.join(re.search(rf'window\.{f} = function.*?\n}};\n', combined, re.S).group(0) for f in ('BtCapitalNeeder', 'BtYearReturn', 'BtLast3Years'))
    src = (JS / 'algo_capital.js').read_text(encoding='utf-8')
    code = """
const document = { querySelectorAll: () => [], querySelector: () => null, getElementById: () => null };
let cfg = null;
const window = { BtSlip: () => 0, BtBrokerage: () => 0, algoBacktestDef: (r) => r, BtGroupCombined: (c) => { cfg = c; return {}; } };
""" + fns + src.replace('    window.algoCapitalOpen = async', '    window.make = make;\n    window.algoCapitalOpen = async') + """
const at = (yearsAgo, gross) => { const d = new Date(); d.setUTCFullYear(d.getUTCFullYear() - yearsAgo); const s = d.toISOString().slice(0, 10);
    return { entry: s + ' 10:00', exit: s + ' 11:00', prem: 100, lots: 1, lotSize: 10, gross }; };
const rows = [at(5, 6000), at(2, 3000)], day = (y) => at(y, 0).entry.slice(0, 10);
window.make({ missing: [], tabs: [{ key: 'x', title: 'X', maxOpen: 0, list: [{ r: { id: 'a', n: 1, name: 'A', about: '' }, accounts: [{ i: 1, name: 'Acc', lots: 1 }], live: true }] }] });
const ctx = { rows: () => rows, on: () => true, status: () => 'done', unpriced: () => false, since: () => day(6), msg: () => '', from: day(6), to: day(0) };
const el = { dataset: { wired: '1' }, querySelector: () => null, querySelectorAll: () => [] };
cfg.top(el, ctx);
console.log(JSON.stringify({ html: el.innerHTML, cells: [...el.innerHTML.matchAll(/<td class="r bc-pos"[^>]*>([^<]*)/g)].map(m => m[1]) }));
"""
    out = json.loads(subprocess.run(['node', '-e', code], capture_output=True, text=True, check=True).stdout)
    # capital 1,000: 9,000 over 6 years = 1,500 a year; 3,000 of it in the last 3 = 1,000 a year. The tab's row, then the strategy's.
    assert out['cells'] == ['₹1,500', '₹1,000', '150 %', '100 %'] * 2
    assert 'Last 3 years, a year' in out['html'] and out['html'].count('Return a year · last 3 yrs</') >= 1
