"""⚡ Optimize's search with `group` (🏆 All symbols of Renko SuperTrend): a set never holds two rows of one symbol, and the
answer is the best of the sets that keep to that. Runs the page's own code under node."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

JS = Path(__file__).resolve().parents[1] / 'static/js/backtest_combined.js'
pytestmark = pytest.mark.skipif(not shutil.which('node'), reason='node is not installed')

HARNESS = r"""
global.window = {}; const performance = require('perf_hooks').performance;
let sd = 7; const rnd = () => { sd = (Math.imul(sd, 1103515245) + 12345) >>> 0; return sd / 4294967296; };
const make = (m, per, n) => Array.from({ length: m }, (_, i) => ({ group: 'S' + Math.floor(i / per), trades: Array.from({ length: n }, () => {
    const d = new Date(Date.UTC(2020, 0, 1) + Math.floor(rnd() * 700) * 864e5).toISOString().slice(0, 10);
    return [`${d} ${10 + Math.floor(rnd() * 5)}:${10 + Math.floor(rnd() * 49)}`, Math.round((rnd() - 0.42) * 2000)]; }).sort((a, b) => a[0] < b[0] ? -1 : 1) }));
const twice = (rows, c) => new Set(c.idx.map(i => rows[i].group)).size !== c.idx.length;
"""


def _node(body):
    src = JS.read_text()
    parts = [re.search(r'^window\.%s = .*?^};$' % n, src, re.S | re.M).group(0) for n in ('BtCombCore', 'BtCombPool', 'BtCombSearch')]
    out = subprocess.run(['node', '-e', HARNESS + '\n'.join(parts) + '\n(async () => {' + body + '})();'],
                         capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_every_combination_with_one_row_a_group():
    got = _node(r"""
        const rows = make(12, 3, 40), all = [];
        for (let g = 1; g < 4096; g++) {
            const idx = []; for (let j = 0; j < 12; j++) if (g >> j & 1) idx.push(j);
            if (twice(rows, { idx })) continue;
            const ev = idx.flatMap(i => rows[i].trades.map(t => [t[0], i, t[1]])).sort((a, b) => a[0] < b[0] ? -1 : a[0] > b[0] ? 1 : a[1] - b[1]);
            let c = 0, p = 0, dd = 0, w = 0; const mo = {};
            ev.forEach(e => { c += e[2]; p = Math.max(p, c); dd = Math.max(dd, p - c); if (e[2] > 0) w++; mo[e[0].slice(0, 7)] = (mo[e[0].slice(0, 7)] || 0) + e[2]; });
            const v = Object.values(mo);
            if (c > 0) all.push([c, -dd, w / ev.length, v.filter(x => x > 0).length / v.length, idx.join()]);
        }
        const best = all.filter(a => !all.some(b => b !== a && b[0] >= a[0] && b[1] >= a[1] && b[2] >= a[2] - 1e-12 && b[3] >= a[3] - 1e-12 && (b[0] > a[0] || b[1] > a[1] || b[2] > a[2] + 1e-12 || b[3] > a[3] + 1e-12)));
        const r = await window.BtCombSearch(rows, {});
        console.log(JSON.stringify([r.exhaustive, r.front.map(c => c.idx.join()).sort(), best.map(a => a[4]).sort()]));""")
    assert got[0] is True
    assert got[1] == got[2] and got[1]


def test_the_large_search_also_keeps_one_row_a_group():
    got = _node(r"""
        const rows = make(400, 4, 25), r = await window.BtCombSearch(rows, { beam: 24, growFrom: 16 });
        console.log(JSON.stringify([r.exhaustive, r.front.length, r.front.filter(c => twice(rows, c)).length, Math.max(...r.front.map(c => c.idx.length))]));""")
    assert got[0] is False and got[1] > 0
    assert got[2] == 0
    assert 20 < got[3] <= 100
