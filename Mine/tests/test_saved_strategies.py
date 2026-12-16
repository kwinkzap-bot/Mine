"""The 🔖 Saved list on the server: no browser's rows are lost, no removed row comes back."""
import json
import os
import shutil
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.dirname(__file__))
from route_app import build_route_app  # noqa: E402
from trading_app.service import saved_strategies as ss  # noqa: E402

URL = '/api/backtest/saved'
ROOT = os.path.join(os.path.dirname(__file__), '..')


def row(key, at='2026-12-14T10:00:00.000Z', **kw):
    return {'key': key, 'id': 's' + key, 'strategy': 'cpr_stack', 'saved_at': at, 'params': {'net_rs': 1.5}, **kw}


def keys(rows):
    return [r['key'] for r in rows]


def test_two_addresses_holding_different_rows_end_with_both():
    ss.sync('Mine', [row('BANKINDIA', '2026-12-15T02:50:00.000Z')])
    got = ss.sync('Mine', [row('ABB'), row('ALKEM', '2026-12-14T13:00:00.000Z')])
    assert keys(got) == ['BANKINDIA', 'ALKEM', 'ABB'] == keys(ss.rows('Mine'))
    assert ss.sync('Mine', []) == got                   # an empty browser removes nothing
    assert ss.rows('Other') == []


def test_a_removed_row_stays_removed_until_it_is_saved_again():
    ss.sync('Mine', [row('A'), row('B')])
    assert keys(ss.sync('Mine', [row('B')], {'A': '2026-12-15T01:00:00.000Z'})) == ['B']
    assert keys(ss.sync('Mine', [row('A'), row('B')])) == ['B']         # a stale copy elsewhere
    assert keys(ss.sync('Mine', [row('A', '2026-12-15T02:00:00.000Z')])) == ['A', 'B']


def test_a_bad_request_or_an_unreadable_file_changes_nothing():
    ss.sync('Mine', [row('A')])
    for bad in (None, [{'id': 'x'}], [1]):
        with pytest.raises(ValueError):
            ss.sync('Mine', bad)
    assert keys(ss.rows('Mine')) == ['A']
    with open(ss.PATH, 'w') as f:
        f.write('{"Mine": ')
    with pytest.raises(ValueError):
        ss.sync('Mine', [row('B')])
    assert open(ss.PATH).read() == '{"Mine": '


def test_route():
    app = build_route_app()
    app.secret_key = 't'
    c = app.test_client()
    assert c.get(URL).status_code == 401
    with c.session_transaction() as s:
        s['user_authenticated'], s['username'] = True, 'Mine'
    assert keys(c.post(URL, json={'items': [row('A')], 'removed': {}}).get_json()['items']) == ['A']
    assert keys(c.get(URL).get_json()['items']) == ['A']
    assert c.post(URL, json={'items': [{}]}).status_code == 400
    assert c.post(URL, json={}).status_code == 400


JS = r"""
const fs = require('fs');
const src = fs.readFileSync(process.argv[2], 'utf8');
const i = src.indexOf('(function wireBtSaved()'), j = src.indexOf('    })();', i);
const code = src.slice(i, j) + '})();';
const server = { rows: [], gone: {}, up: true };
function browser(initial, quota) {
    const ls = { bt_saved_strategies_v1: JSON.stringify(initial) };
    const window = { addEventListener() {}, notes: [], showNotification(m) { this.notes.push(m); } };
    const localStorage = { getItem: k => ls[k] ?? null, setItem(k, v) { if (quota) throw new Error('quota'); ls[k] = v; } };
    const document = { getElementById: () => null };
    const fetch = async (u, o) => {
        const b = JSON.parse(o.body);
        await new Promise(r => setTimeout(r, 5));
        if (!server.up) return { ok: false, status: 404, json: async () => { throw new Error('html'); } };
        Object.assign(server.gone, b.removed);
        const m = new Map([...server.rows, ...b.items].map(x => [x.key, x]));
        server.rows = [...m.values()].filter(x => !(server.gone[x.key] >= x.saved_at));
        return { ok: true, status: 200, json: async () => ({ success: true, items: server.rows }) };
    };
    new Function('window', 'localStorage', 'document', 'fetch', 'console', code)(window, localStorage, document, fetch, { warn() {} });
    return { S: window.BtSaved, window, rows: () => JSON.parse(ls.bt_saved_strategies_v1).map(x => x.key).sort().join() };
}
const wait = () => new Promise(r => setTimeout(r, 60));
const old = k => ({ key: k, id: k, saved_at: '2026-12-14T10:00:00.000Z' });
const eq = (a, b, m) => { if (a !== b) { console.error(m, 'got', a, 'want', b); process.exit(1); } };
(async () => {
    server.up = false;                                  // before the restart: nothing is lost, the list still works
    const a = browser([old('A'), old('B')]); await wait();
    eq(a.rows(), 'A,B', 'server down'); eq(a.window.notes.length, 0, 'quiet on load');
    a.S.toggle({ key: 'C' }); await wait();
    eq(a.rows(), 'A,B,C', 'saved with server down'); eq(a.window.notes.length, 1, 'says so');
    server.up = true;
    const b = browser([old('D')]); await wait();        // the other address
    a.S.toggle({ key: 'E' }); await wait();
    eq(a.rows(), 'A,B,C,D,E', 'merged');
    a.S.toggle({ key: 'F' }); a.S.toggle({ key: 'G' }); a.S.toggle({ key: 'A' }); await wait();   // changes during a sync
    eq(a.rows(), 'B,C,D,E,F,G', 'mid-sync');
    const c = browser([old('A')]); await wait();        // a stale copy of the removed row
    eq(c.rows(), 'B,C,D,E,F,G', 'stale copy');
    const day = (n, end, k = 'cpr|' + n + '|2023-01-01|' + end) => ({ key: k, end_date: end });   // saved again on a later day
    const d = browser([]); await wait();
    d.S.toggle(day('X', '2026-12-14')); d.S.toggle(day('Y', '2026-12-14')); await wait();
    const stale = browser(JSON.parse(JSON.stringify(server.rows))); await wait();
    eq(d.S.has(day('X', '2026-12-15').key), false, 'a new To date is not saved yet');
    eq(d.S.toggle(day('X', '2026-12-15')), true, 'saved again'); await wait();
    const want = 'B,C,D,E,F,G,cpr|X|2023-01-01|2026-12-15,cpr|Y|2023-01-01|2026-12-14';
    eq(d.rows(), want, 'one row per settings');
    stale.S.toggle({ key: 'Z' }); await wait(); stale.S.toggle({ key: 'Z' }); await wait();
    eq(stale.rows(), want, 'a stale copy does not bring the old date back');
    eq(d.S.toggle(day('X', '2026-12-15')), false, 'a second click still removes'); await wait();
    eq(d.rows(), 'B,C,D,E,F,G,cpr|Y|2023-01-01|2026-12-14', 'removed');
    const q = browser([], true); q.S.toggle({ key: 'Q' }); await wait();   // a browser that refuses to store
    eq(q.S.has('Q') && q.S.has('B'), true, 'quota'); eq(server.rows.some(x => x.key === 'Q'), true, 'quota reached server');
})();
"""


@pytest.mark.skipif(not shutil.which('node'), reason='needs node')
def test_the_page_side(tmp_path):
    f = tmp_path / 't.js'
    f.write_text(JS)
    r = subprocess.run(['node', str(f), os.path.join(ROOT, 'static/js/backtest.js')], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
