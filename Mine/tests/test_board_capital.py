"""Capital ₹ on the Find Best Params boards: the most money open at once + max drawdown, as the 💰 panel reads it."""
import json
import os
import random
import re
import shutil
import subprocess

import pytest

from trading_app.Backtest.optimise_common import cap_peak, option_estimate

JS = os.path.join(os.path.dirname(__file__), '..', 'static', 'js')
read = lambda name: open(os.path.join(JS, name), encoding='utf-8').read()
node = pytest.mark.skipif(not shutil.which('node'), reason='node is not installed')


def _run(code):
    return json.loads(subprocess.run(['node', '-'], input=code, capture_output=True, text=True, check=True).stdout)


def _block(js, start, end):
    return js[js.index(start):js.index(end, js.index(start))]


def test_a_sale_frees_its_money_before_a_buy_at_the_same_minute():
    t = lambda a, b, c: {'entry_time': a, 'exit_time': b, 'c': c}
    cost = lambda x: x['c']
    assert cap_peak([], cost) == 0
    assert cap_peak([t('09:20', '10:00', 100), t('10:00', '11:00', 120)], cost) == 120
    assert cap_peak([t('09:20', '10:01', 100), t('10:00', '11:00', 120)], cost) == 220


@node
def test_a_rows_own_trades_and_the_servers_figure_give_the_same_capital():
    rnd = random.Random(4)
    book = []
    for i in range(300):
        a = rnd.randrange(0, 5000)
        book.append([f'2026-01-{1 + a // 400:02d} {9 + a % 400 // 60:02d}:{a % 60:02d}', None, 'CE', 1, round(rnd.uniform(50, 400), 2), 1, 2, 'x', 0,
                     round(rnd.uniform(-900, 1000))])
        book[-1][1] = book[-1][0][:11] + '15:59'
    book.sort(key=lambda e: e[0])
    peak = cap_peak([{'entry_time': e[0], 'exit_time': e[1], 'p': e[4]} for e in book], lambda t: t['p'] * 2 * 65)
    page, comb = read('backtest.js'), read('backtest_combined.js')
    got = _run('globalThis.window = globalThis;\n' + _block(comb, 'window.BtCapitalNeeder = ', '\n};') + '\n};\n'
               + _block(page, "    const _CAP_TITLE =", '    // ── 30-Sec Option Breakout — Find Best Params')
               + f'''const book = {json.dumps(book)}, a = _capNeed({{ book }}, 65, 1, 0);
               const col = _CAP_COL(r => _capNeed(r, 65, 2, r.dd));
               console.log(JSON.stringify([a.peak, a.dd, _capNeed({{ cap_peak: {peak} }}, 1, 1, -a.dd).cap, _capNeed({{ prem_peak: 10 }}, 65, 2, 7).cap,
                   col.fmt({{}}).includes('—'), col.sortValue({{}}), col.sortValue({{ prem_peak: 10, dd: 7 }}), a.cap]));''')
    assert got[0] == pytest.approx(peak, abs=0.1) and got[2] == pytest.approx(got[7], abs=0.1) and got[1] > 0
    assert got[3:7] == [1307, True, -1, 1307]


@node
def test_the_estimated_option_price_is_the_combined_popups():
    js = read('backtest_saved_combined.js')
    days = ['2024-02-01', '2025-08-28', '2025-08-29', '2025-09-30', '2025-12-31', '2026-11-24', '2026-12-25']
    got = _run(_block(js, 'const PER_DAY', '    function defOf(x)')
               + f'console.log(JSON.stringify({json.dumps(days)}.flatMap(d => ["5minute", "60minute"].map(tf => '
                 'estimate({ symbol: "ABC", entry_price: 1000, qty: 1, entry_time: d, pnl: 1 }, tf).entry_premium))))')
    want = [option_estimate('ABC', 1000, d, n) for d in days for n in (0, 7)]
    assert got == pytest.approx(want) and option_estimate('SENSEX', 85000, days[0]) == 500


def test_every_option_board_has_the_column():
    js = read('backtest.js')
    assert js.index('const _CAP_COL = ') < min(m.start() for m in re.finditer(r'_CAP_COL\(r', js))    # the boards' columns are built as the page loads
    for name in ('OB_OPT_COLS', 'SC_OPT_COLS', 'TMF_OPT_COLS', 'TST_OPT_COLS', 'OM_OPT_COLS'):
        assert '_CAP_COL(' in _block(js, f'const {name} = [', '\n    ];'), name
    for name in ('renderCsBoard', 'renderRvBoard', 'renderHrbBoard', 'renderIctBoard'):
        assert '_capGridCol(' in _block(js, f'function {name}(', '\n    }\n'), name
    assert '_CAP_COL(' in _block(js, 'function hsOptCols(', '\n    }\n') and '_CAP_COL(' in _block(js, 'const rsCols =', '];')
    assert re.search(r"lots: g\.tst \? e\[6\] / LOT\[sym\]", read('backtest_all_bestparams.js'))     # a 3 SuperTrend book holds the quantity
