"""🧩 Combined — NIFTY + SENSEX (static/js/backtest_btst_combined.js): the page's own code, run under node."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from test_btst_momentum_engine import client  # noqa: F401 — the signed-in route client

ROOT = Path(__file__).resolve().parent.parent
JS = ROOT / 'static' / 'js'


@pytest.mark.skipif(not shutil.which('node'), reason='node is not installed')
def test_both_together_is_one_account_not_two_added_up():
    shared = (JS / 'backtest_combined.js').read_text(encoding='utf-8')
    pick = lambda name: re.search(rf'^window\.{name} = function.*?^}};$', shared, re.S | re.M).group(0)
    code = 'global.window = {};\n' + pick('BtBookScore') + pick('BtCapitalNeeder') + (JS / 'backtest_btst_combined.js').read_text(encoding='utf-8') + '''
const t = (sid, entry, exit, net, prem) => ({ sid, entry, exit, net, nb: net + 999, prem, lots: 1, lotSize: 10 });
const n = [t('NIFTY', '2026-01-05 10:00:00', '2026-01-06 09:25:00', 1000, 100), t('NIFTY', '2026-02-05 10:00:00', '2026-02-06 09:25:00', -400, 100)];
const s = [t('SENSEX', '2026-01-05 11:00:00', '2026-01-06 09:25:00', -300, 50), t('SENSEX', '2026-02-05 11:00:00', '2026-02-06 09:25:00', 500, 50)];
console.log(JSON.stringify(window.BtstCombinedFigures([n, s])));
'''
    out = json.loads(subprocess.run(['node', '-e', code], capture_output=True, text=True, check=True).stdout)
    # in entry order: +1000 −300 −400 +500; both premiums are open overnight
    assert (out['n'], out['net'], out['dd'], out['peak'], out['cap']) == (4, 800, 700, 1500, 2200)
    assert out['win'] == 50 and out['worst'] == -400 and abs(out['pf'] - 1500 / 700) < 1e-9 and (out['up'], out['mo']) == (2, 2)


@pytest.mark.skipif(not shutil.which('node'), reason='node is not installed')
def test_an_optimize_pair_has_the_figures_of_its_two_backtests_together():
    """The search reads the boards' compact trades; the table above it reads the backtests'. Both must say the same."""
    from datetime import datetime, timedelta

    from test_btst_momentum_engine import _random_days
    from trading_app.Backtest import btst_momentum_engine as bme
    days, sides = _random_days(), []
    grid = {'rise_pct': (30.0, 50.0), 'sell_at': ('09:25',), 'buy_until': ('15:25',), 'side': ('both',), 'expiry_day': ('next',)}
    for symbol, qty in (('NIFTY', 65), ('SENSEX', 20)):
        p = {**bme.DEFAULTS, 'symbol': symbol}
        row = bme.sweep(days, p, qty, 103.0, grid=grid, books=True)['rows'][3 if qty == 65 else 0]
        q = bme.combo_params(row, p)
        full = [dict(sid=symbol, entry=t['entry_time'], exit=t['exit_time'], net=round(round(t['pnl'] * qty, 2) - 103.0, 2), prem=t['entry_premium'], lots=1, lotSize=qty)
                for t in bme.run_all(bme.days_for(days, q), q)['trades']]
        assert [str(datetime(1970, 1, 1) + timedelta(minutes=b[0])) for b in row['book']] == [t['entry'] for t in full]
        sides.append((row['book'], full))
    shared = (JS / 'backtest_combined.js').read_text(encoding='utf-8')
    pick = lambda name: re.search(rf'^window\.{name} = function.*?^}};$', shared, re.S | re.M).group(0)
    code = 'global.window = {};\n' + pick('BtBookScore') + pick('BtCapitalNeeder') + (JS / 'backtest_btst_combined.js').read_text(encoding='utf-8') + f'''
const [a, b] = {json.dumps(sides)}, S = window.BtstCombinedSearch;
console.log(JSON.stringify([S.pair(S.prepare(a[0], 0), S.prepare(b[0], 0), 0), window.BtstCombinedFigures([a[1], b[1]])]));
'''
    fast, slow = json.loads(subprocess.run(['node', '-'], input=code, capture_output=True, text=True, check=True).stdout)
    for k in ('n', 'net', 'dd', 'win', 'pf', 'worst', 'up', 'mo', 'sc', 'peak', 'cap'):
        assert fast[k] == pytest.approx(slow[k], abs=0.05), k


def test_the_page_loads_the_popup_after_the_shared_one():
    html = (ROOT / 'templates' / 'backtest.html').read_text(encoding='utf-8')
    assert 0 < html.index("js/backtest_combined.js'") < html.index("js/backtest_btst_combined.js'")


def test_the_optimise_route_sends_books_after_the_extra_cost(client, monkeypatch):
    import time

    from test_btst_momentum_engine import _random_days
    from trading_app.service import btst_momentum_data as bmd
    monkeypatch.setattr(bmd, 'load', lambda *a, **k: (_random_days(), {'sessions': 140, 'loaded': 140, 'missing_data': 0, 'requests': 0, 'budget': 9}))
    url = '/api/backtest/btst-momentum/optimise'
    assert client.post(url, json={'books': True, 'extra_cost': -5}).status_code == 400
    start = client.post(url, json={'books': True, 'both_sides': True, 'extra_cost': 300}).get_json()
    for _ in range(500):
        data = client.get(f"/api/backtest/triple-supertrend/status/{start['task_id']}").get_json()
        if data.get('status') != 'running':
            break
        time.sleep(0.05)
    assert 0 < len(data['rows']) <= 90
    for r in data['rows'][:10]:
        assert r['side'] == 'both' and len(r['book']) == r['trades'] and sum(b[2] for b in r['book']) == pytest.approx(r['net'], abs=0.05)
    free = client.post(url, json={}).get_json()
    for _ in range(500):
        plain = client.get(f"/api/backtest/triple-supertrend/status/{free['task_id']}").get_json()
        if plain.get('status') != 'running':
            break
        time.sleep(0.05)
    assert 'book' not in plain['rows'][0]
    keys = ('rise_pct', 'sl_pct', 'sell_at', 'buy_until', 'side', 'expiry_day', 'near_day_pct', 'avg5_pct', 'vix_rise_pct', 'book_pct')
    was = {tuple(r[k] for k in keys): r for r in plain['rows']}
    both = [(r, was[tuple(r[k] for k in keys)]) for r in data['rows'] if tuple(r[k] for k in keys) in was]
    assert both and all(r['net'] == pytest.approx(w['net'] - 300 * w['trades'], abs=0.05) for r, w in both)
