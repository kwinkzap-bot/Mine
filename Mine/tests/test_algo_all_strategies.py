"""A /algo tab opens on All strategies: the page's own algo_stbb.js run under node on two made-up strategies."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
JS = (ROOT / 'static/js/algo_stbb.js').read_text(encoding='utf-8')
pytestmark = pytest.mark.skipif(not shutil.which('node'), reason='node is not installed')

STUB = """
global.window = {PF_SETS: [{id: 'ar1', title: 'T', tabs: [
  {key: 'ar1-1', p: 'ar1', n: 74, serial: 1, tab: 'A', symbol: 'NIFTY'}, {key: 'ar1-2', p: 'ar2', n: 75, serial: 2, tab: 'B', symbol: 'BANKNIFTY'}]}]};
global.document = {getElementById: () => null, querySelector: () => null};
global.algoSwitch = () => {};
"""
SETUP = """
const D = '2026-12-24', keys = _stbbMembers('ar1');
_STBB['ar1-1'].strat = '1. A'; _STBB['ar1-2'].strat = '2. B';
_STBB['ar1-1'].day = {date: '2026-12-23', trades: [{n: 1, status: 'closed', entry_time: '10:00'}]};
_STBB['ar1-2'].day = {date: D, trades: [{n: 2, status: 'closed', entry_time: '12:48', option: {strike: 63000, type: 'CE'},
  legs: {paper: {name: 'Paper', lots: 1, entry: 516.65, exit: 443, pnl: -2209.5}}}, {n: 1, status: 'missed', signal_bar: D + ' 10:15:00'}, {n: 3, status: 'expired'}]};
_STBB['ar1-1'].history = [{date: '2026-12-18', exit_time: '11:00'}];
_STBB['ar1-2'].history = [{date: D, exit_time: '12:51'}, {date: '2026-12-11', exit_time: '14:31'}];
"""


def run(expr: str):
    out = subprocess.run(['node', '-e', f'{STUB}{JS}\n{SETUP}\nconsole.log(JSON.stringify({expr}))'],
                         capture_output=True, text=True, check=True)
    return json.loads(out.stdout)


def test_today_lists_every_strategys_trades_of_today_only():
    rows = run('_stbbAllToday(keys, D).map(r => [r.strat, r.status, r.leg, r.pnl_inr])')
    assert rows == [['2. B', 'missed', '—', None], ['2. B', 'closed', 'BANKNIFTY 63000 CE', -2312.5]]


def test_history_is_every_strategys_newest_first():
    assert run('_stbbAllHistory(keys).map(t => [t.strat, t.date])') == [
        ['2. B', '2026-12-24'], ['1. A', '2026-12-18'], ['2. B', '2026-12-11']]


def test_a_tab_opens_on_all_and_a_picked_strategy_is_shown_alone():
    assert run("[_stbbIsAll('ar1-1'), _stbbIsAll('ar1-2'), (_stbbShowOne('ar1-1'), _stbbIsAll('ar1-1')), (_stbbShowAll('ar1-2'), _stbbIsAll('ar1-1'))]") == [
        True, False, False, True]
