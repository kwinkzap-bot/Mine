"""🧩 Combined — Simple Trader (static/js/backtest_simple_combined.js): the page's own code under node."""
import json
import re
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
console.log(JSON.stringify({{ ids: x.map(r => r.id), one: {{ ...x[0], r: 0 }}, trades: R.presetOf(x[0]), slip: {{ ...R.rowsOf('BANKNIFTY', {{ boards: {json.dumps(boards)} }}, 300)[0], r: 0 }} }}));'''
    out = subprocess.run(['node', '-e', code], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    got = json.loads(out.stdout)
    assert got['ids'] == [f'BANKNIFTY_3minute_{n}' for n in range(1, 16)] + [f'BANKNIFTY_5minute_{n}' for n in range(1, 16) if n != 2]
    assert (got['one']['worst'], got['one']['left'], got['one']['lot']) == (-753, 1, 30)
    assert got['one']['cap'] == (250 + 240) * 30 + 753                 # both open at once + the drawdown
    assert [(t['option_type'], t['entry_premium'], t['pnl_rupees']) for t in got['trades']] == [('CE', 250, 547), ('PE', 240, -753)]
    # ₹300 a trade off: 547 - 300, then -753 - 300
    slip = got['slip']
    assert (slip['net'], slip['dd'], slip['worst'], slip['win']) == (-806, 1053, -1053, 50) and slip['cap'] == (250 + 240) * 30 + 1053


@pytest.mark.skipif(not shutil.which('node'), reason='node is not installed')
def test_best_on_all_six_ranks_each_point_equally():
    """A set better on every point comes first; one that earns under 60 % of the most is not in it, however tidy."""
    src = (JS / 'backtest_combined.js').read_text(encoding='utf-8')
    code = src[src.index('window.BtSixPoints = '):]
    code = 'global.window = {};\n' + code[:code.index('\n};') + 3] + '''
const c = (id, net, cap, n, win, dd, worst) => ({ id, net, cap, n, wins: n * win, dd, worst });
const sets = [c('ticked', 900, 160, 2500, .33, 86, -33), c('better', 950, 126, 1460, .43, 42, -32), c('most', 1500, 195, 4000, .35, 110, -33), c('tiny', 500, 50, 300, .5, 12, -20)];
const r = window.BtSixPoints(sets, s => s.cap);
console.log(JSON.stringify([r.pool, r.rows.map(s => s.id), window.BtSixPoints([], s => s.cap), window.BtSixPoints([c('loss', -5, 1, 1, 0, 5, -5)], s => s.cap).rows.length]));'''
    out = subprocess.run(['node', '-e', code], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    got = json.loads(out.stdout)
    assert got[0] == 3 and got[1][0] == 'better' and 'tiny' not in got[1]
    assert got[2:] == [{'rows': [], 'pool': 0}, 0]


@pytest.mark.skipif(not shutil.which('node'), reason='node is not installed')
def test_target_sets_keep_to_the_capital_and_the_limit_on_open_trades():
    """Each set's figures equal a plain walk of its trades; sets that reach both boxes, by Score, else the highest net inside the capital."""
    src = (JS / 'backtest_combined.js').read_text(encoding='utf-8')
    code = src[src.index('window.BtTargets = '):]
    year = src[src.index('window.BtYearReturn = '):]
    code = 'global.window = {};\n' + code[:code.index('\n};') + 3] + '\n' + year[:year.index('\n};') + 3] + r'''
let sd = 5; const rnd = () => { sd = (Math.imul(sd, 1103515245) + 12345) >>> 0; return sd / 4294967296; };
const hm = (m) => String(9 + Math.floor(m / 60)).padStart(2, '0') + ':' + String(m % 60).padStart(2, '0');
const rows = Array.from({ length: 10 }, () => ({ trades: Array.from({ length: 80 }, () => {
    const d = new Date(Date.UTC(2025, 0, 1) + Math.floor(rnd() * 400) * 864e5).toISOString().slice(0, 10), m = 15 + Math.floor(rnd() * 200);
    return [`${d} ${hm(m)}`, Math.round((rnd() - 0.4) * 3000), `${d} ${hm(m + 1 + Math.floor(rnd() * 120))}`, 10000 + Math.floor(rnd() * 5000)]; }) }));
const last = ['2025-07-01', '2025-12-31'], yr = (c) => c.net3 / (184 / 365.25) / c.cap;
const walk = (c) => {
    let open = [], s = 0, late = 0, hi = 0, dd = 0, pk = 0, n = 0, w = 0;
    c.idx.flatMap(i => rows[i].trades.map(t => [i, t])).sort((a, b) => a[1][0] < b[1][0] ? -1 : a[1][0] > b[1][0] ? 1 : a[0] - b[0]).forEach(([, t]) => {
        open = open.filter(o => o[2] > t[0]);
        if (c.maxOpen && open.length >= c.maxOpen) return;
        open.push(t); pk = Math.max(pk, open.reduce((a, o) => a + o[3], 0));
        s += t[1]; n++; if (t[0].slice(0, 10) >= last[0] && t[0].slice(0, 10) <= last[1]) late += t[1]; if (t[1] > 0) w++; hi = Math.max(hi, s); dd = Math.max(dd, hi - s); });
    return [s, dd, n, w, pk + dd, late]; };
(async () => {
    const run = (cap, net, ret) => window.BtTargets(rows, { cap, net, ret, last, evals: 4000 });
    const a = await run(60000, 60000), again = await run(60000, 60000), b = await run(60000, 9e9), none = await run(10, 1);
    const plain = Math.min(...a.rows.map(yr)), want = plain + 0.2, c3 = await run(60000, 60000, want), far = await run(60000, 60000, 99);
    const all = a.rows.concat(b.rows, c3.rows, far.rows);
    console.log(JSON.stringify({ met: [a.met, b.met, none.met], none: none.rows.length, n: a.rows.length, same: JSON.stringify(a) === JSON.stringify(again),
        fits: all.every(c => c.cap <= 60000) && a.rows.every(c => c.net >= 60000), figures: all.every(c => walk(c).join() === [c.net, c.dd, c.n, c.wins, c.cap, c.net3].join()),
        order: b.rows.every((c, i) => !i || b.rows[i - 1].net >= c.net), limited: all.some(c => c.maxOpen),
        ret: [c3.met, c3.rows.every(c => yr(c) >= want && c.net >= 60000), far.met, far.rows.length] }));
})();'''
    out = subprocess.run(['node', '-e', code], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout) == dict(met=[True, False, False], none=0, n=5, same=True, fits=True, figures=True, order=True, limited=True, ret=[True, True, False, 5])


@pytest.mark.skipif(not shutil.which('node'), reason='node is not installed')
def test_the_unseen_years_never_reach_the_choice():
    """🔭 The sets are the same whatever their later trades made; the right side is those trades, walked as one account."""
    src = (JS / 'backtest_combined.js').read_text(encoding='utf-8')
    parts = [re.search(r'^window\.' + n + r' = .*?^};$', src, re.S | re.M).group(0) for n in ('BtCombCore', 'BtCombPool', 'BtCombSearch', 'BtCapitalNeeder', 'BtTargets', 'BtYearReturn', 'BtSixPoints')]
    code = 'global.window = { INDEX_LOTS: {} }; const performance = require("perf_hooks").performance;\n' + '\n'.join(parts) + (JS / 'backtest_simple_combined.js').read_text(encoding='utf-8') + r'''
let sd = 9; const rnd = () => { sd = (Math.imul(sd, 1103515245) + 12345) >>> 0; return sd / 4294967296; };
const book = (y0, days, lean) => Array.from({ length: 60 }, () => { const d = new Date(Date.UTC(y0, 0, 1) + Math.floor(rnd() * days) * 864e5).toISOString().slice(0, 10), v = Math.round((rnd() - lean) * 4000);
    return [d + ' 10:' + (10 + Math.floor(rnd() * 40)), d + ' 11:30', 'long', 25000, 250, 251, 1, 'x', v + 103, v]; });
const answers = (sign) => { sd = 9; return Object.fromEntries(['NIFTY', 'BANKNIFTY'].map(s => [s, { boards: Object.fromEntries(['3minute', '5minute'].map(tf => [tf, { swept: [], results: Array.from({ length: 4 }, () => {
    const early = book(2020, 1800, 0.35), later = book(2025, 700, 0.35).map(e => [...e.slice(0, 9), sign * e[9]]); return { total_trades: 60, book: early, later, later_unpriced: 1 }; }) }])) }])); };
(async () => {
    const ask = { from: '2020-01-01', cut: '2025-01-01', to: '2026-12-31', slip: 300, want: { cap: 100000, net: 100000, ret: 0 }, onProgress: () => {} }, U = window.SimpleCombinedRows;
    const a = await U.unseen(answers(1), ask), b = await U.unseen(answers(-1), ask), A = answers(1);
    const late = (p) => U.walk(p.ids.flatMap(id => { const [s, tf, n] = id.split('_'), lot = { NIFTY: 65, BANKNIFTY: 30 }[s]; return A[s].boards[tf].results[n - 1].later.map(e => [e[0], e[9] - 300, e[1], 250 * lot]); }), p.maxOpen);
    const strip = (r) => r.picks.map(p => [p.name, p.ids, p.maxOpen, p.early]);
    console.log(JSON.stringify({ same: JSON.stringify(strip(a)) === JSON.stringify(strip(b)), differs: a.picks[0].late.net !== b.picks[0].late.net, names: a.picks.length,
        late: a.picks.every(p => JSON.stringify(late(p)) === JSON.stringify(p.late)), left: a.left, years: [a.yE.toFixed(1), a.yL.toFixed(1)], boards: a.boards.map(x => [x.symbol, x.n]),
        none: (await U.unseen({}, ask)).picks.length }));
    process.exit(0);
})();'''
    out = subprocess.run(['node', '-e', code], capture_output=True, text=True, timeout=100)
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout) == dict(same=True, differs=True, names=4, late=True, left=16, years=['5.0', '2.0'], boards=[['NIFTY', 8], ['BANKNIFTY', 8]], none=0)
