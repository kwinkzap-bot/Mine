"""🧩 Combined — Simple Trader (static/js/backtest_simple_combined.js): the page's own code under node."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

JS = Path(__file__).resolve().parent.parent / 'static' / 'js'


@pytest.mark.skipif(not shutil.which('node'), reason='node is not installed')
def test_the_best_15_of_each_board_with_their_trades():
    book = [['2026-01-02 10:00', '2026-01-02 11:00', 'long', 25000, 250.0, 260.0, 1, 'ST', 650.0, 547.0],
            ['2026-01-02 10:30', '2026-01-02 11:30', 'short', 25000, 240.0, 230.0, 1, 'SL', -650.0, -753.0]]
    row = lambda n: dict(total_trades=2, win_rate=50.0, profit_factor=0.7, net_rs=-206.0, max_dd_rs=753.0, score=float(n), unpriced=1, book=book)
    boards = {tf: {'swept': ['st_period'], 'results': [row(n) for n in range(20)]} for tf in ('3minute', '5minute')}
    boards['5minute']['results'][1]['book'] = []                       # nothing priced: not a row to merge
    shared = (JS / 'backtest_combined.js').read_text(encoding='utf-8')
    needer = shared[shared.index('window.BtCapitalNeeder = '):]
    needer = needer[:needer.index('\n};') + 3]
    code = 'global.window = {};\n' + needer + (JS / 'backtest_simple_combined.js').read_text(encoding='utf-8') + f'''
const R = window.SimpleCombinedRows, x = R.rowsOf('BANKNIFTY', {{ boards: {json.dumps(boards)} }});
console.log(JSON.stringify({{ ids: x.map(r => r.id), one: {{ ...x[0], r: 0 }}, trades: R.presetOf(x[0]) }}));'''
    out = subprocess.run(['node', '-e', code], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    got = json.loads(out.stdout)
    assert got['ids'] == [f'BANKNIFTY_3minute_{n}' for n in range(1, 16)] + [f'BANKNIFTY_5minute_{n}' for n in range(1, 16) if n != 2]
    assert (got['one']['worst'], got['one']['left'], got['one']['lot']) == (-753, 1, 30)
    assert got['one']['cap'] == (250 + 240) * 30 + 753                 # both open at once + the drawdown
    assert [(t['option_type'], t['entry_premium'], t['pnl_rupees']) for t in got['trades']] == [('CE', 250, 547), ('PE', 240, -753)]
