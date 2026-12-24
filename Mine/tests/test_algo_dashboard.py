"""📊 Dashboard on /algo: its pure readings, run as the page's own code under node."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
JS = (ROOT / 'static/js/algo_dashboard.js').read_text(encoding='utf-8')
pytestmark = pytest.mark.skipif(not shutil.which('node'), reason='node is not installed')


def run(expr: str):
    stub = "global.window = {}; global.document = {readyState: 'complete', getElementById: () => null};\n"
    out = subprocess.run(['node', '-e', f'{stub}{JS}\nconst A = window.AlgoDash; console.log(JSON.stringify({expr}))'],
                         capture_output=True, text=True, check=True)
    return json.loads(out.stdout)


def test_a_bare_clock_is_put_on_the_trades_own_day_not_on_today():
    assert run("[A.stamp('09:20','2026-12-15'), A.stamp('9:20:04','2026-12-15'), A.stamp('2026-12-18 10:15:10','2026-12-23'), A.stamp(null,'x')]") == [
        '2026-12-15T09:20:00', '2026-12-15T09:20:04', '2026-12-18T10:15:10', '']


def test_gauge_reads_the_room_to_stop_and_target_either_way():
    assert run("A.gauge({direction:'BUY',entrySpot:100,liveSpot:110,sl:90,target:130})") == {'room': 20, 'toTarget': 20, 'at': 0.5}
    assert run("A.gauge({direction:'SELL',entrySpot:100,liveSpot:80,sl:95,target:75})") == {'room': 15, 'toTarget': 5, 'at': 0.75}


def test_gauge_past_the_stop_and_without_target_or_stop():
    assert run("A.gauge({direction:'BUY',entryPx:100,ltp:85,sl:90,target:120})") == {'room': -5, 'toTarget': 35, 'at': 0}
    assert run("A.gauge({direction:'SELL',entryPx:100,ltp:95,sl:104})") == {'room': 9, 'toTarget': None, 'at': None}
    assert run("[A.gauge({direction:'BUY',entryPx:100,ltp:85}), A.gauge({direction:'BUY',entrySpot:100,sl:90})]") == [None, None]


def test_history_adds_up_by_day():
    h = run("A.history([{day:'2026-12-03',net:-50},{day:'2026-12-01',net:100},{day:'2026-12-02',net:-80},{day:'2026-12-01',net:20}])")
    assert [(d['day'], d['net']) for d in h['days']] == [('2026-12-01', 120), ('2026-12-02', -80), ('2026-12-03', -50)]
    assert (h['net'], h['n'], h['won'], h['green']) == (-10, 4, 2, 1)
    assert (h['best']['day'], h['worst']['day']) == ('2026-12-01', '2026-12-02')


def test_near_stop_is_the_last_tenth_of_the_way_or_past_it():
    assert run("[A.nearStop({direction:'BUY',entryPx:100,ltp:92,sl:90,target:130}), A.nearStop({direction:'BUY',entryPx:100,ltp:97,sl:90,target:130})]") == [True, False]
    assert run("[A.nearStop({direction:'SELL',entryPx:100,ltp:109.5,sl:110}), A.nearStop({direction:'SELL',entryPx:100,ltp:104,sl:110})]") == [True, False]
    assert run("[A.nearStop({direction:'BUY',entryPx:100,ltp:80,sl:90}), A.nearStop({direction:'BUY',entryPx:100,ltp:80})]") == [True, False]


def test_its_grids_are_the_active_trades_tabs_own():
    algo = (ROOT / 'static/js/algo.js').read_text(encoding='utf-8')
    for grid in ('_activeOpenGrid', '_activeDoneGrid'):
        assert f'function {grid}(rows)' in algo and f'body.innerHTML = {grid}(_activeByTab(' in algo and f'{grid}(' in JS
    assert '<table' not in JS


def test_it_opens_on_real_money_and_paper_together():
    assert "pref('money', 'all')" in JS


def test_stock_is_unticked_until_the_user_ticks_it():
    assert "pref('groups', 'option,selling,sopt')" in JS


def test_every_element_the_script_fills_is_in_the_template():
    import re
    html = (ROOT / 'templates/algo_dashboard.html').read_text(encoding='utf-8')
    assert set(re.findall(r"\$\('(adb\w+)'\)", JS)) <= set(re.findall(r'id="(\w+)"', html))
