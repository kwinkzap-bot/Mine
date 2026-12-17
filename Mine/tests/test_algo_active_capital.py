"""Active Trades on /algo: the Capital column and the Highest Capital Today card (the page's own code, run under node)."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

JS = (Path(__file__).resolve().parents[1] / 'static/js/algo.js').read_text(encoding='utf-8')
pytestmark = pytest.mark.skipif(not shutil.which('node'), reason='node is not installed')


def run(expr: str):
    block = re.search(r"const _CAP_LOT = .*?\n}\n", JS, re.S).group(0)
    stub = "const _activeIso = v => v || '';\n"
    out = subprocess.run(['node', '-e', f'{stub}{block}\nconsole.log(JSON.stringify({expr}))'], capture_output=True, text=True, check=True)
    return json.loads(out.stdout)


def test_peak_counts_only_trades_open_together():
    trades = "[{capital:100,entryTime:'T09:20',exitTime:'T10:00'},{capital:50,entryTime:'T09:30',exitTime:'T09:40'}]"
    assert run(f"_capPeak([{{capital:70,startIso:'T10:30'}}], {trades})") == {'peak': 150, 'at': 'T09:30', 'open': 2}


def test_money_from_a_sale_pays_for_a_buy_at_the_same_second():
    assert run("_capPeak([{capital:80,startIso:'T10:00'}], [{capital:100,entryTime:'T09:20',exitTime:'T10:00'}])")['peak'] == 100


def test_a_leg_sold_at_one_account_stops_counting():
    assert run("_capPeak([{capital:80,startIso:'T09:20',endIso:'T09:30'},{capital:60,startIso:'T10:00'}], [])")['peak'] == 80


def test_paper_leg_uses_its_index_lot_and_an_unknown_one_has_no_figure():
    assert run("[_capLeg({symbol:'SENSEX'},{entry:500,lots:2}), _capLeg({symbol:'NIFTY'},{entry:10,qty:130,lots:2}), _capLeg({},{entry:500,lots:1})]") == [20000, 1300, None]


def test_highest_per_day_carries_overnight_positions_and_keeps_paper_out_of_live():
    so = (Path(__file__).resolve().parents[1] / 'static/js/algo_stock_option.js').read_text(encoding='utf-8')
    fn = re.search(r"function _soCapDays\(\) \{.*?\n\}\n", so, re.S).group(0)
    leg = lambda px, a, b: {'a': {'entry': px, 'qty': 10, 'entry_time': a, 'exit_time': b}}
    trades = [{'mode': 'live', 'legs': leg(10, '2026-12-15 10:15:00', '2026-12-17 09:30:00')},
              {'mode': 'live', 'legs': leg(5, '2026-12-17 09:20:00', '2026-12-17 11:00:00')},
              {'mode': 'paper', 'legs': leg(999, '2026-12-17 09:20:00', '2026-12-17 11:00:00')}]
    pos = [{'mode': 'live', 'entry_premium': 2, 'entry_time': '2026-12-17 10:15:00', 'legs': [{'held': 10}]}]
    expr = f"""(() => {{ const _activeTodayStr = () => '2026-12-17', _soData = {{mode: 'live', positions: {json.dumps(pos)}}}, _soTrades = {json.dumps(trades)};
        {fn} return _soCapDays().map(c => [c.day, c.peak, c.at]); }})()"""
    assert run(expr) == [['2026-12-17', 150, '2026-12-17T09:20:00'], ['2026-12-15', 100, '2026-12-15T10:15:00']]
