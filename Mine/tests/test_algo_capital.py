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
