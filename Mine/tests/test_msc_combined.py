"""🧩 Combined — 1-Min Scalping (static/js/backtest_msc_combined.js): a board row's trades are BACKTEST's, in the page's own code."""
import json
import re
import shutil
import subprocess
from datetime import timedelta
from pathlib import Path

import numpy as np
import pytest

from test_one_min_scalp_engine import P, WED, day
from trading_app.Backtest import one_min_scalp_engine as ose

ROOT = Path(__file__).resolve().parent.parent
JS = ROOT / 'static' / 'js'
QTY = {'NIFTY': 65, 'SENSEX': 20}
GRID = dict(rsi_hi=(65.0, 70.0), adx_min=(0.0,), side=ose.SIDES, trigger=ose.TRIGGERS, sl_pct=(10.0, 20.0), target_pct=(40.0,), lock_pct=(0.0, 10.0), cooldown=(0, 15))


def _days():
    rng, days = np.random.default_rng(5), []
    for n in range(12):
        d = day(rsi=50)
        d.day = WED + timedelta(days=n)
        d.rsi[:] = rng.uniform(20, 80, ose.N_MIN)
        d.close[:] = 25000 + np.cumsum(rng.normal(0, 4, ose.N_MIN))
        days.append(d)
    return days


def _reader():
    book = {}

    def read(c, when):
        if (c, when) not in book:
            r = np.random.default_rng([c[1], ord(c[2][0]), when.toordinal()])
            k = 150 + np.cumsum(r.normal(0, 3, ose.N_MIN))
            o = np.concatenate(([150], k[:-1]))
            book[c, when] = np.maximum(np.array([o, np.maximum(o, k) + 1, np.minimum(o, k) - 1, k]), 5)
        return book[c, when]
    return read


@pytest.mark.skipif(not shutil.which('node'), reason='node is not installed')
@pytest.mark.parametrize('action', ['sell', 'buy', 'both'])
def test_a_row_in_the_popup_holds_its_backtests_trades(action):
    days, read, p = _days(), _reader(), {**P, 'action': action, 'slippage_pct': 0.25}
    res = ose.sweep(days, p, read, QTY, 103.0, grid=GRID, min_trades=5, books=True)
    plain = ose.sweep(days, p, read, QTY, 103.0, grid=GRID, min_trades=5)
    assert [{k: v for k, v in r.items() if k != 'book'} for r in res['rows']] == plain['rows'] and 'sales' not in plain
    page = [t for d in days for t in ose.run_day(d, p, read)[0]]                             # the ★ row, added by the route
    star = {'action': action, 'book': ose.book_of(page, res['sales'])}
    rows = res['rows'][::9]
    data = {'sales': res['sales'], 'reasons': ose.REASONS, 'brokerage': 103.0, 'qty': QTY}
    shared = (JS / 'backtest_btst_combined.js').read_text(encoding='utf-8')
    code = 'global.window = {};\n' + shared + (JS / 'backtest_msc_combined.js').read_text(encoding='utf-8') + f'''
const data = {json.dumps(data)}, rows = {json.dumps(rows + [star])};
console.log(JSON.stringify(rows.map(r => window.MscCombinedTrades(data, r, 'x', {{ lots: 1, capital_per_lot: 200000 }}))));
'''
    got = json.loads(subprocess.run(['node', '-'], input=code, capture_output=True, text=True, check=True).stdout)
    for r, mine in zip(rows + [None], got):
        want = page if r is None else [t for d in days for t in ose.run_day(d, {**p, **{k: r[k] for k in ose.SWEPT}}, read)[0]]
        assert len(mine) == len(want) > 0
        for a, b in zip(mine, want):
            assert (a['entry'], a['exit'], a['ep'], a['xp'], a['reason'], a['strike']) == (b['entry_time'], b['exit_time'], b['entry_premium'], b['exit_premium'], b['exit_reason'], b['strike'])
            assert a['side'] == f"{b['option_type']} {'sold' if b['action'] == 'SELL' else 'bought'}"
            assert a['net'] == pytest.approx(round(b['pnl'] * 65, 2) - 103, abs=0.011)
            assert a['cap'] == (200000 if b['action'] == 'SELL' else pytest.approx(b['entry_premium'] * 65))
        if r is not None:
            assert sum(a['net'] for a in mine) == pytest.approx(r['net'], abs=0.5)


def test_the_page_has_the_button_and_loads_the_popup_after_what_it_uses():
    html = (ROOT / 'templates' / 'backtest.html').read_text(encoding='utf-8')
    order = [html.index(f"js/{f}.js'") for f in ('backtest_combined', 'backtest_btst_combined', 'backtest_msc_combined')]
    assert order == sorted(order)
    shared = (JS / 'backtest_combined.js').read_text(encoding='utf-8')
    assert "isMsc() && window.algoBacktestOpen ? window.algoBacktestOpen('scp')" in shared and re.search(r"btn\.style\.display = .*isMsc\(\)", shared)
    assert 'window.MscForm = ' in (JS / 'backtest.js').read_text(encoding='utf-8')
