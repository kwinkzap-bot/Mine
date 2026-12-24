"""The 🌙 Overnight Momentum tab's Today table: the page's own algo_overnight.js run under node on made-up trades."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
JS = (ROOT / 'static/js/algo_overnight.js').read_text(encoding='utf-8')
pytestmark = pytest.mark.skipif(not shutil.which('node'), reason='node is not installed')

SETUP = """
const _soN = v => String(v), _stbbCharges = n => 103 * n, D = '2026-12-24', Y = '2026-12-23';
const pos = (id, sym, right, on) => ({ id, symbol: sym, right, strike: 100, mode: 'paper', px: 1, entry_premium: 90, sl: 45, sell_at: '09:20', mark: 100, entry_time: on + ' 09:45:02',
  legs: [{ name: 'Paper', lots: 1, held: 10, cash: -900 }] });
const trade = (sym, right, inn, out) => ({ symbol: sym, option_type: right, strike: 100, mode: 'paper', entry_time: inn + ' 09:45:02', exit_time: out + ' 09:20:03', result: 'Sold 09:20',
  legs: { paper: { name: 'Paper', lots: 1, entry: 90, exit: 80, entry_time: inn + ' 09:45:02', exit_time: out + ' 09:20:03', pnl: -100, charges: 103 } } });
const d = { positions: [pos('a', 'NIFTY', 'CE', D), pos('b', 'SENSEX', 'PE', Y)], rows: [
  { symbol: 'NIFTY', params: {}, sides: { CE: { status: 'bought', strike: 100, trigger: 90 }, PE: { status: 'waiting', strike: 90, trigger: 95, price: 63, now: 70 } } },
  { symbol: 'SENSEX', params: {}, sides: { CE: { status: 'filtered', trigger: 230, why: 'a filter said no' } } }] };
const trades = [trade('NIFTY', 'CE', Y, D), trade('SENSEX', 'CE', '2026-12-22', Y)];
"""


def test_today_has_open_sold_and_watched_sides_once_each():
    out = subprocess.run(['node', '-e', f'{SETUP}\n{JS}\nconsole.log(JSON.stringify(_ovnTodayRows(d, trades, D).map(r => [r.symbol, r.side, r.status, r.net])))'],
                         capture_output=True, text=True, check=True)
    assert json.loads(out.stdout) == [
        ['NIFTY', 'Long', 'closed', -203],           # bought yesterday, sold this morning
        ['NIFTY', 'Short', 'waiting', None],
        ['NIFTY', 'Long', 'open', -3],               # its 'bought' side is this row, not a second one
        ['SENSEX', 'Short', 'open', -3],             # carried from yesterday
        ['SENSEX', 'Long', 'filtered', None]]
