/* Algo page — "Combined" popups for the Simple Trader tabs (1-7) and the Mine tabs (ST Touch
 * Break, 8-15).
 *
 * The same board as the Backtest page's Combined popup (cards, equity curve, P&L breakdowns,
 * month heat-map, trade history), but over what the LIVE algos actually booked: every row
 * of /api/algo/simple-trader-<n>/history, paper and live, merged into one book. ₹ are the algos'
 * own (premium points × qty, with the round-trip charges), so Gross / Net are real booked figures.
 * One popup per group (makeCombined); its ids are looked up inside its own modal, so both can be
 * built on the page at once. Styled by backtest_combined.css (the bc-* classes).
 */
(function () {
    'use strict';

    const COLORS = ['#2563eb', '#dc2626', '#16a34a', '#d97706', '#7c3aed', '#0891b2', '#db2777', '#65a30d'];

    // cfg: {title, subtitle, csvName, defs:[{n, name, symbol, side}]}
    function makeCombined(cfg) {
    let modal = null;
    const $ = (id) => modal && modal.querySelector('#' + id);
    // A def may bring its own `api` and `adapt` (history row → the Simple Trader row shape norm()
    // reads), and a `group` heading for the chip list — the all-algos popup on Active Trade does.
    const DEFS = cfg.defs.map((d, i) => ({
        id: d.id || 's' + d.n, n: d.n, name: d.name, color: COLORS[i % COLORS.length], symbol: d.symbol,
        side: d.side, api: d.api || '/api/algo/simple-trader-' + d.n + '/history', adapt: d.adapt, group: d.group,
    }));

    // id → {status:'idle'|'loading'|'done'|'error', raw:[history rows], trades:[book rows], msg}
    const state = {};
    DEFS.forEach(d => { state[d.id] = { status: 'idle', raw: [], trades: [] }; });
    const selected = new Set(DEFS.map(d => d.id));
    let basis = 'net', bookFilter = 'all', acctFilter = 'all';
    let equityChart = null, page = 0;
    const PAGE = 25;

    const inr = (v, sign) => (v < 0 ? '-' : (sign && v > 0 ? '+' : '')) + '₹' + Math.round(Math.abs(v)).toLocaleString('en-IN');
    const inrc = (v, sign) => {
        const a = Math.abs(v), sg = v < 0 ? '-' : (sign && v > 0 ? '+' : '');
        return sg + '₹' + (a >= 1e5 ? (a / 1e5).toFixed(2) + 'L' : a >= 1e3 ? (a / 1e3).toFixed(1) + 'k' : Math.round(a));
    };
    const esc = (s) => String(s == null ? '' : s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
    const cls = (v) => v > 0 ? 'bc-pos' : (v < 0 ? 'bc-neg' : '');

    // ── One booked history row → one row per ACCOUNT ────────────────────────────────────────
    // Two brokers are two orders, each with its own fill, qty and charges (the tab's Trade History
    // shows them as two rows), so a trade with named legs is split per leg; the legs' P&L add up to
    // the trade's. A row whose legs carry no P&L of their own (adapted algos) stays one row.
    function perAccount(t) {
        const legs = Object.values(t.legs || {}).filter(l => l && l.entry != null);
        const acct = (l) => (l && l.name) || ((t.mode || 'paper') === 'paper' ? 'Paper' : '—');
        if (legs.length <= 1 || legs.some(l => l.pnl == null)) {
            return [Object.assign({}, t, { account: acct(legs[0]) })];
        }
        return legs.map(l => {
            const gross = Number(l.pnl), charges = l.charges != null ? Number(l.charges) : 0;
            return Object.assign({}, t, {
                account: acct(l), legs: { a: l }, pnl: gross, charges,
                net: l.net != null ? Number(l.net) : gross - charges,
                exit_at: l.exit_time && !t.exit_at ? `${t.date} ${l.exit_time}` : t.exit_at,
            });
        });
    }

    function accounts() {
        const set = new Set();
        DEFS.forEach(d => state[d.id].raw.forEach(t => perAccount(t).forEach(r => set.add(r.account))));
        return [...set].sort((a, b) => (a === 'Paper') - (b === 'Paper') || a.localeCompare(b));
    }

    // ── One booked (per-account) row → the book's row ───────────────────────────────────────
    function norm(def, t) {
        const legs = Object.values(t.legs || {});
        const lots = legs.reduce((a, l) => a + (Number(l.lots) || 0), 0) || 1;
        const avg = (k) => {
            const v = legs.map(l => l[k]).filter(x => x != null);
            return v.length ? v.reduce((a, b) => a + Number(b), 0) / v.length : null;
        };
        const gross = Number(t.pnl || 0), charges = Number(t.charges || 0);
        const net = t.net != null ? Number(t.net) : gross - charges;
        return {
            sid: def.id, sname: def.name, color: def.color, symbol: t.symbol || def.symbol, side: t.option_type || def.side,
            strike: t.strike, entry: t.entry_at || `${t.date} ${t.entry_time || '00:00'}`,
            exit: t.exit_at || `${t.date} ${t.exit_time || ''}`,
            ep: avg('entry'), xp: avg('exit'), lots, mode: t.mode || 'paper', account: t.account || '—',
            gross, brok: charges, nb: net, net: basis === 'gross' ? gross : net, reason: t.result || '',
        };
    }

    function rebuild() {
        const from = $('bcFrom') && $('bcFrom').value, to = $('bcTo') && $('bcTo').value;
        DEFS.forEach(d => {
            state[d.id].trades = state[d.id].raw
                .filter(t => (bookFilter === 'all' || (t.mode || 'paper') === bookFilter)
                    && (!from || t.date >= from) && (!to || t.date <= to))
                .flatMap(perAccount)
                .filter(t => acctFilter === 'all' || t.account === acctFilter)
                .map(t => norm(d, t));
        });
    }

    function applyBasis() {
        DEFS.forEach(d => state[d.id].trades.forEach(r => { r.net = basis === 'gross' ? r.gross : r.nb; }));
    }

    function book() {
        const rows = [];
        DEFS.forEach(d => { if (selected.has(d.id)) state[d.id].trades.forEach(r => rows.push(r)); });
        rows.sort((a, b) => a.entry.localeCompare(b.entry) || a.sid.localeCompare(b.sid) || a.account.localeCompare(b.account));
        return rows;
    }

    function stats(rows) {
        const s = { n: rows.length, wins: 0, losses: 0, net: 0, gross: 0, brok: 0, gp: 0, gl: 0,
                    peak: 0, dd: 0, ddDays: 0, winStreak: 0, lossStreak: 0, best: null, worst: null };
        let w = 0, l = 0, cum = 0, peakIdx = -1;
        rows.forEach((r, i) => {
            s.net += r.net; s.gross += r.gross; s.brok += r.brok;
            if (r.net > 0) { s.wins++; s.gp += r.net; w++; l = 0; }
            else if (r.net < 0) { s.losses++; s.gl += -r.net; l++; w = 0; }
            else { w = l = 0; }
            s.winStreak = Math.max(s.winStreak, w); s.lossStreak = Math.max(s.lossStreak, l);
            cum += r.net;
            if (cum > s.peak) { s.peak = cum; peakIdx = i; }
            if (s.peak - cum > s.dd) {
                s.dd = s.peak - cum;
                s.ddDays = new Set(rows.slice(peakIdx + 1, i + 1).map(x => x.entry.slice(0, 10))).size;
            }
            if (!s.best || r.net > s.best.net) s.best = r;
            if (!s.worst || r.net < s.worst.net) s.worst = r;
        });
        s.winRate = s.n ? s.wins / s.n * 100 : 0;
        s.pf = s.gl > 0 ? s.gp / s.gl : (s.gp > 0 ? Infinity : 0);
        s.avgWin = s.wins ? s.gp / s.wins : 0;
        s.avgLoss = s.losses ? -s.gl / s.losses : 0;
        return s;
    }

    // ── Loading ─────────────────────────────────────────────────────────────────────────────
    async function loadAll() {
        $('bcRun').disabled = true;
        await Promise.all(DEFS.map(async d => {
            const st = state[d.id];
            st.status = 'loading'; st.msg = '';
            try {
                const data = await (await fetch(d.api)).json();
                if (!data.success) throw new Error(data.error || 'failed');
                st.raw = (data.trades || []).map(t => d.adapt ? d.adapt(t) : t).filter(t => t && t.pnl != null);
                st.status = 'done';
            } catch (e) { st.status = 'error'; st.msg = e.message || String(e); }
        }));
        paintAccounts(); rebuild(); applyBasis();
        $('bcRun').disabled = false;
        page = 0; paintStatus(); paintResults();
    }

    // ── DOM ─────────────────────────────────────────────────────────────────────────────────
    function build() {
        modal = document.createElement('div');
        modal.className = 'bt-modal-overlay bc-overlay';
        modal.style.display = 'none';
        modal.innerHTML = `
          <div class="bt-modal-box bc-box">
            <div class="bt-modal-hdr">
              <div class="bt-modal-hdr-text">
                <div class="bt-modal-title">${esc(cfg.title)}</div>
                <div class="bt-modal-subtitle">${esc(cfg.subtitle)} ₹ = the algos' own booked P&amp;L (premium × qty), with the round-trip charges.</div>
              </div>
              <div class="bc-dates">
                <label>From <input type="date" id="bcFrom"></label>
                <label>To <input type="date" id="bcTo"></label>
                <label>Book <select id="bcBook"><option value="all">Paper + Live</option><option value="paper">Paper only</option><option value="live">Live only</option></select></label>
                <label>Account <select id="bcAcct"><option value="all">All accounts</option></select></label>
                <label>P&amp;L <select id="bcBasis"><option value="net">Net of charges</option><option value="gross">Gross</option></select></label>
                <button type="button" id="bcRun" class="bc-run rf-btn" title="Refresh" aria-label="Refresh"></button>
              </div>
              <button class="bt-modal-close" id="bcClose" type="button">✕</button>
            </div>
            <div class="bt-modal-body bc-body">
              <div class="bc-strats" id="bcStrats"></div>
              <div id="bcNote" class="bc-note"></div>
              <div id="bcResults"></div>
            </div>
          </div>`;
        document.body.appendChild(modal);
        $('bcClose').addEventListener('click', close);
        const refilter = () => { rebuild(); applyBasis(); page = 0; paintStatus(); paintResults(); };
        $('bcBasis').addEventListener('change', (e) => { basis = e.target.value; refilter(); });
        $('bcBook').addEventListener('change', (e) => { bookFilter = e.target.value; refilter(); });
        $('bcAcct').addEventListener('change', (e) => { acctFilter = e.target.value; refilter(); });
        $('bcFrom').addEventListener('change', refilter);
        $('bcTo').addEventListener('change', refilter);
        modal.addEventListener('click', (e) => { if (e.target === modal) close(); });
        document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && modal.style.display !== 'none') close(); });
        $('bcRun').addEventListener('click', loadAll);
        $('bcStrats').addEventListener('change', (e) => {
            const ds = e.target.dataset || {};
            if (ds.group != null || ds.sym != null) {   // a group / index heading ticks / unticks its rows
                DEFS.filter(d => (ds.group == null || (d.group || '') === ds.group) && (ds.sym == null || (d.symbol || '') === ds.sym)).forEach(d =>
                    e.target.checked ? selected.add(d.id) : selected.delete(d.id));
                page = 0; paintStatus(); paintResults();
                return;
            }
            if (!ds.sid) return;
            e.target.checked ? selected.add(ds.sid) : selected.delete(ds.sid);
            page = 0; paintStatus(); paintResults();
        });
        $('bcStrats').addEventListener('click', (e) => {
            const b = e.target.closest('[data-pick]');
            if (!b) return;
            selected.clear();
            if (b.dataset.pick === 'all') DEFS.forEach(d => selected.add(d.id));
            page = 0; paintStatus(); paintResults();
        });
        $('bcResults').addEventListener('click', (e) => {
            const pg = e.target.closest('[data-page]');
            if (pg) { page = parseInt(pg.dataset.page, 10); paintResults(true); return; }
            if (e.target.id === 'bcCsv') { downloadCsv(); return; }
            const th = e.target.closest('th[data-grid]');
            if (th) {
                const id = th.dataset.grid, k = th.dataset.k;
                const cur = sorts[id] || (id === 'hist' ? HIST_DEFAULT : null);
                sorts[id] = { k, dir: cur && cur.k === k && cur.dir === 'desc' ? 'asc' : 'desc' };
                if (id === 'hist') page = 0;
                const body = modal.querySelector('.bc-body'), top = body.scrollTop;
                paintResults();
                body.scrollTop = top;
            }
        });
        paintStatus(); paintResults();
    }

    function open() {
        if (!modal) build();
        modal.style.display = 'flex';
        document.body.style.overflow = 'hidden';
        loadAll();                       // always fresh: the algos book trades all day
    }
    function close() {
        modal.style.display = 'none';
        document.body.style.overflow = '';
    }

    // The Account dropdown lists every account any loaded algo has booked under (Paper last).
    function paintAccounts() {
        const sel = $('bcAcct');
        if (!sel) return;
        const list = accounts();
        if (acctFilter !== 'all' && !list.includes(acctFilter)) acctFilter = 'all';
        sel.innerHTML = '<option value="all">All accounts</option>' +
            list.map(a => `<option value="${esc(a)}"${a === acctFilter ? ' selected' : ''}>${esc(a)}</option>`).join('');
        sel.value = acctFilter;
    }

    function paintStatus() {
        if (!modal) return;
        const chip = d => {
            const s = state[d.id];
            const tag = s.status === 'loading' ? 'loading…' : s.status === 'error' ? 'failed' : s.status === 'done' ? s.trades.length + ' trades' : 'waiting';
            return `<label class="bc-chip ${s.status}" title="${esc(s.msg || d.symbol + ' ' + d.side)}">
                <input type="checkbox" data-sid="${d.id}" ${selected.has(d.id) ? 'checked' : ''}>
                <i style="background:${d.color}"></i><b>${esc(d.name)}</b><span>${esc(tag)}</span></label>`;
        };
        const picks = `<div class="bc-picks"><b>${selected.size} of ${DEFS.length} selected</b>
            <button type="button" data-pick="all">Select all</button><button type="button" data-pick="none">Clear</button></div>`;
        // Chips are split by index (NIFTY → BANKNIFTY → SENSEX, any other after), under a group heading when the
        // defs carry one (the all-algos popup); each heading ticks / unticks its own rows.
        const SYM_ORDER = ['NIFTY', 'BANKNIFTY', 'SENSEX'];
        const symRank = s => { const i = SYM_ORDER.indexOf(s); return i < 0 ? SYM_ORDER.length : i; };
        const box = (ds, attrs, label, cls) => {
            const on = ds.filter(d => selected.has(d.id)).length;
            return `<label class="${cls}"><input type="checkbox" ${attrs}
                ${on === ds.length ? 'checked' : ''} ${on && on < ds.length ? 'data-mixed="1"' : ''}>${esc(label)}
                <span>${on}/${ds.length}</span></label>`;
        };
        const bySymbol = (ds, g) => [...new Set(ds.map(d => d.symbol || ''))]
            .sort((a, b) => symRank(a) - symRank(b) || a.localeCompare(b))
            .map(sym => {
                const ss = ds.filter(d => (d.symbol || '') === sym);
                return `<div class="bc-group bc-sym">${box(ss, `${g == null ? '' : `data-group="${esc(g)}" `}data-sym="${esc(sym)}"`, sym || 'Other', 'bc-group-hd bc-sym-hd')}
                    <div class="bc-group-chips">${ss.map(chip).join('')}</div></div>`;
            }).join('');
        const groups = [...new Set(DEFS.map(d => d.group || ''))];
        $('bcStrats').innerHTML = picks + (groups.length > 1 || groups[0]
            ? groups.map(g => {
                const ds = DEFS.filter(d => (d.group || '') === g);
                return `<div class="bc-group">${box(ds, `data-group="${esc(g)}"`, g || 'Other', 'bc-group-hd')}
                    <div class="bc-sym-wrap">${bySymbol(ds, g)}</div></div>`;
            }).join('')
            : bySymbol(DEFS));
        $('bcStrats').querySelectorAll('[data-mixed]').forEach(el => { el.indeterminate = true; });
        const notes = DEFS.filter(d => state[d.id].status === 'error').map(d => `<b>${esc(d.name)}</b>: ${esc(state[d.id].msg)}`);
        notes.push('A trade appears here once it is booked (closed and its fills settled); an open position is not counted until then.');
        $('bcNote').innerHTML = notes.join('<br>');
    }

    // ── Results ─────────────────────────────────────────────────────────────────────────────
    function card(label, value, sub, c) {
        return `<div class="bc-card"><div class="bc-card-l">${label}</div><div class="bc-card-v ${c || ''}">${value}</div>${sub ? `<div class="bc-card-s">${sub}</div>` : ''}</div>`;
    }

    function groupBy(rows, keyFn) {
        const m = new Map();
        rows.forEach(r => {
            const k = keyFn(r);
            if (!m.has(k)) m.set(k, []);
            m.get(k).push(r);
        });
        return m;
    }

    // ── Sortable grid: one renderer for every table in the popup ──────────────────────────
    // cols: {k, label, get(row) → sort value, html(row) → cell html, cls(row)?, right?}
    const sorts = {};      // grid id → {k, dir}
    function sortRows(id, cols, data, dflt) {
        const so = sorts[id] || dflt;
        const col = so && cols.find(c => c.k === so.k);
        if (!col) return data;
        const sgn = so.dir === 'asc' ? 1 : -1;
        return data.slice().sort((x, y) => {
            const a = col.get(x), b = col.get(y);
            return (typeof a === 'string' || typeof b === 'string'
                ? String(a).localeCompare(String(b), undefined, { numeric: true })
                : (a - b)) * sgn;
        });
    }
    function gridHead(id, cols, dflt) {
        const so = sorts[id] || dflt || {};
        return '<thead><tr>' + cols.map(c => {
            const on = so.k === c.k;
            return `<th class="bc-sortable${c.right ? ' r' : ''}${on ? ' on ' + so.dir : ''}" data-grid="${id}" data-k="${c.k}">${c.label}<em></em></th>`;
        }).join('') + '</tr></thead>';
    }

    function breakdown(id, entries, firstCol) {
        const max = Math.max(1, ...entries.map(e => Math.abs(e.s.net)));
        const cols = [
            { k: 'name', label: firstCol, get: e => e.plain || e.label, html: e => e.label },
            { k: 'n', label: 'Trades', right: true, get: e => e.s.n, html: e => e.s.n },
            { k: 'win', label: 'Win%', right: true, get: e => e.s.winRate, html: e => e.s.winRate.toFixed(0) + '%' },
            { k: 'net', label: basis === 'gross' ? 'Gross' : 'Net', right: true, get: e => e.s.net,
              html: e => `${inrc(e.s.net, true)}<span class="bc-bar ${e.s.net < 0 ? 'neg' : ''}" style="width:${Math.abs(e.s.net) / max * 100}%"></span>`,
              cls: e => cls(e.s.net) },
            { k: 'avg', label: 'Avg', right: true, get: e => e.s.n ? e.s.net / e.s.n : 0, html: e => inrc(e.s.n ? e.s.net / e.s.n : 0, true), cls: e => cls(e.s.net) },
        ];
        const body = sortRows(id, cols, entries).map(e => '<tr>' + cols.map(c =>
            `<td class="${c.right ? 'r ' : ''}${c.cls ? c.cls(e) : ''}">${c.html(e)}</td>`).join('') + '</tr>').join('');
        return `<table class="bc-tbl">${gridHead(id, cols)}<tbody>${body}</tbody></table>`;
    }

    const HIST_COLS = [
        { k: 'no', label: '#', get: r => r.no, html: r => r.no },
        { k: 'strat', label: 'Strategy', get: r => r.sname, html: r => `<i class="bc-dot" style="background:${r.color}"></i>${esc(r.sname)}` },
        { k: 'acct', label: 'Account', get: r => r.account, html: r => esc(r.account) },
        { k: 'inst', label: 'Instrument', get: r => r.symbol + r.side, html: r => esc(r.symbol) + ' ' + esc(r.side) },
        { k: 'entry', label: 'Entry', get: r => r.entry, html: r => esc(r.entry.slice(0, 16)) },
        { k: 'exit', label: 'Exit', get: r => r.exit, html: r => esc(r.exit.slice(0, 16)) },
        { k: 'strike', label: 'Strike', right: true, get: r => Number(r.strike) || 0, html: r => esc(r.strike ?? '—') },
        { k: 'ep', label: 'Entry ₹', right: true, get: r => Number(r.ep) || 0, html: r => r.ep != null ? Number(r.ep).toFixed(2) : '—' },
        { k: 'xp', label: 'Exit ₹', right: true, get: r => Number(r.xp) || 0, html: r => r.xp != null ? Number(r.xp).toFixed(2) : '—' },
        { k: 'lots', label: 'Lots', right: true, get: r => r.lots, html: r => r.lots },
        { k: 'why', label: 'Exit reason', get: r => r.reason, html: r => esc(r.reason) },
        { k: 'net', label: 'P&amp;L', right: true, get: r => r.net, html: r => inr(r.net, true), cls: r => cls(r.net) },
        { k: 'cum', label: 'Cumulative', right: true, get: r => r.cum, html: r => inr(r.cum) },
    ];
    const HIST_DEFAULT = { k: 'no', dir: 'desc' };

    function heat(rows) {
        const byYm = groupBy(rows, r => r.entry.slice(0, 7));
        const years = [...new Set(rows.map(r => r.entry.slice(0, 4)))].sort();
        let max = 1;
        byYm.forEach(v => { max = Math.max(max, Math.abs(v.reduce((a, r) => a + r.net, 0))); });
        const mon = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
        let h = '<table class="bc-heat"><thead><tr><th></th>' + mon.map(m => `<th>${m}</th>`).join('') + '<th>Year</th></tr></thead><tbody>';
        years.forEach(y => {
            let yt = 0;
            h += `<tr><th>${y}</th>`;
            for (let m = 1; m <= 12; m++) {
                const v = byYm.get(y + '-' + String(m).padStart(2, '0'));
                if (!v) { h += '<td></td>'; continue; }
                const t = v.reduce((a, r) => a + r.net, 0); yt += t;
                const a = 0.15 + 0.75 * Math.min(1, Math.abs(t) / max);
                h += `<td style="background:${t >= 0 ? `rgba(22,163,74,${a})` : `rgba(220,38,38,${a})`}" title="${inr(t, true)} · ${v.length} trades">${Math.abs(t) >= 1000 ? (t / 1000).toFixed(1) + 'k' : Math.round(t)}</td>`;
            }
            h += `<td class="${cls(yt)}"><b>${inr(yt, true)}</b></td></tr>`;
        });
        return h + '</tbody></table>';
    }

    function paintResults(keepChart) {
        if (!modal) return;
        const rows = book();
        const box = $('bcResults');
        const anyDone = DEFS.some(d => state[d.id].status === 'done');
        if (!rows.length) {
            if (equityChart) { equityChart.destroy(); equityChart = null; }
            box.innerHTML = `<div class="bc-empty">${DEFS.some(d => state[d.id].status === 'loading') ? 'Loading…' : (anyDone ? 'No trades for the selected strategies.' : 'No booked trades yet — the live algos write a row here when each trade closes.')}</div>`;
            return;
        }
        const s = stats(rows);
        const first = rows[0].entry.slice(0, 10), last = rows[rows.length - 1].entry.slice(0, 10);

        const dows = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'];
        const byDow = groupBy(rows, r => (new Date(r.entry.slice(0, 10) + 'T00:00:00').getDay() + 6) % 7);
        const dowEntries = dows.map((n, i) => byDow.has(i) ? { label: n, s: stats(byDow.get(i)) } : null).filter(Boolean);
        const byYear = [...groupBy(rows, r => r.entry.slice(0, 4))].sort().map(([k, v]) => ({ label: k, s: stats(v) }));
        const bySym = [...groupBy(rows, r => r.symbol)].map(([k, v]) => ({ label: k, s: stats(v) }));
        const bySide = [...groupBy(rows, r => r.side === 'PE' ? 'Put Option Long' : r.side === 'CE' ? 'Call Option Long' : (r.side || 'Other'))].map(([k, v]) => ({ label: k, s: stats(v) }));
        const byStrat = DEFS.filter(d => selected.has(d.id) && state[d.id].trades.length)
            .map(d => ({ label: `<i class="bc-dot" style="background:${d.color}"></i>${esc(d.name)}`, plain: d.name, s: stats(state[d.id].trades) }));
        const byAcct = [...groupBy(rows, r => r.account)].map(([k, v]) => ({ label: esc(k), plain: k, s: stats(v) }));
        const byWhy = [...groupBy(rows, r => r.reason || 'unknown')].map(([k, v]) => ({ label: esc(k), s: stats(v) }));

        const pages = Math.ceil(rows.length / PAGE);
        if (page >= pages) page = pages - 1;
        let cum = 0;
        rows.forEach((r, i) => { cum += r.net; r.no = i + 1; r.cum = cum; });
        const hist = sortRows('hist', HIST_COLS, rows, HIST_DEFAULT).slice(page * PAGE, page * PAGE + PAGE);

        box.innerHTML = `
          <div class="bc-meta">${esc(first)} → ${esc(last)} · ${selected.size} of ${DEFS.length} strategies · ${acctFilter === 'all' ? 'all accounts' : esc(acctFilter)} · one row per account a trade was placed at</div>
          <div class="bc-cards">
            ${card(basis === 'gross' ? 'Gross P&amp;L' : 'Net P&amp;L', inr(s.net, true), basis === 'gross' ? 'before charges' : 'after charges', cls(s.net))}
            ${card(basis === 'gross' ? 'Net P&amp;L' : 'Gross P&amp;L', inr(basis === 'gross' ? s.gross - s.brok : s.gross, true), basis === 'gross' ? 'after charges' : 'before charges')}
            ${card('Charges', inr(-s.brok), 'all trades')}
            ${card('Trades', s.n, s.wins + ' wins · ' + s.losses + ' losses')}
            ${card('Win rate', s.winRate.toFixed(2) + '%', 'win:loss ' + s.wins + ':' + s.losses)}
            ${card('Profit factor', isFinite(s.pf) ? s.pf.toFixed(2) : '∞', 'gross win ÷ gross loss')}
            ${card('Max drawdown', inr(-s.dd), s.ddDays + ' drawdown day' + (s.ddDays === 1 ? '' : 's'), 'bc-neg')}
            ${card('Avg win / loss', inr(s.avgWin, true) + ' / ' + inr(s.avgLoss), 'per trade')}
            ${card('Streak', s.winStreak + ' W / ' + s.lossStreak + ' L', 'unbroken, best / worst')}
            ${card('Best trade', inr(s.best.net, true), esc(s.best.entry.slice(0, 10)) + ' · ' + esc(s.best.sname), 'bc-pos')}
            ${card('Worst trade', inr(s.worst.net), esc(s.worst.entry.slice(0, 10)) + ' · ' + esc(s.worst.sname), 'bc-neg')}
            ${card('Return / drawdown', s.dd > 0 ? (s.net / s.dd).toFixed(2) : '—', 'P&amp;L ÷ max drawdown')}
          </div>

          <div class="bc-sec">Equity curve <small>combined net ₹ by trade date; click a strategy in the legend to show its own line</small></div>
          <div class="bc-chart"><canvas id="bcEquity"></canvas></div>

          <div class="bc-sec">P&amp;L breakdown</div>
          <div class="bc-grid3">
            <section class="bc-panel"><h4>By strategy</h4>${breakdown('g-strat', byStrat, 'Strategy')}</section>
            <section class="bc-panel"><h4>By account</h4>${breakdown('g-acct', byAcct, 'Account')}</section>
            <section class="bc-panel"><h4>By year</h4>${breakdown('g-year', byYear, 'Year')}</section>
            <section class="bc-panel"><h4>By day of week (entry)</h4>${breakdown('g-dow', dowEntries, 'Day')}</section>
            <section class="bc-panel"><h4>By instrument</h4>${breakdown('g-sym', bySym, 'Instrument')}</section>
            <section class="bc-panel"><h4>By trade type</h4>${breakdown('g-side', bySide, 'Type')}</section>
            <section class="bc-panel"><h4>By exit reason</h4>${breakdown('g-why', byWhy, 'Reason')}</section>
          </div>
          <section class="bc-panel bc-wide"><h4>Month by month</h4>
          <div class="bc-scroll">${heat(rows)}</div></section>

          <div class="bc-sec">Trade history <small>${rows.length} trades · click a header to sort</small>
            <button type="button" id="bcCsv" class="bc-csv">Download CSV</button></div>
          <div class="bc-scroll"><table class="bc-tbl bc-hist">${gridHead('hist', HIST_COLS, HIST_DEFAULT)}<tbody>${
            hist.map(r => '<tr>' + HIST_COLS.map(c =>
                `<td class="${c.right ? 'r ' : ''}${c.cls ? c.cls(r) : ''}">${c.html(r)}</td>`).join('') + '</tr>').join('')
          }</tbody></table></div>
          <div class="bc-pager">${pager(page, pages)}</div>`;

        drawEquity(rows);
    }

    function pager(p, n) {
        if (n <= 1) return '';
        const set = new Set([0, 1, p - 1, p, p + 1, n - 2, n - 1].filter(x => x >= 0 && x < n));
        let out = '', prev = -1;
        [...set].sort((a, b) => a - b).forEach(x => {
            if (prev >= 0 && x - prev > 1) out += '<span>…</span>';
            out += `<button type="button" data-page="${x}" class="${x === p ? 'on' : ''}">${x + 1}</button>`;
            prev = x;
        });
        return out;
    }

    function drawEquity(rows) {
        const cv = $('bcEquity');
        if (!cv || typeof Chart === 'undefined') return;
        if (equityChart) { equityChart.destroy(); equityChart = null; }
        const days = [...new Set(rows.map(r => r.entry.slice(0, 10)))].sort();
        const series = (list) => {
            const perDay = new Map();
            list.forEach(r => { const d = r.entry.slice(0, 10); perDay.set(d, (perDay.get(d) || 0) + r.net); });
            let c = 0;
            return days.map(d => { c += perDay.get(d) || 0; return Math.round(c); });
        };
        const css = getComputedStyle(document.documentElement);
        const grid = css.getPropertyValue('--oip-border').trim() || '#e5e7eb';
        // Green above ₹0, red below: the fill splits at the zero line, and the line itself changes
        // colour exactly where it crosses it (a vertical gradient with a hard stop at y = 0).
        const UP = '#16a34a', DOWN = '#dc2626';
        const zeroSplit = (ctx) => {
            const { chart } = ctx, area = chart.chartArea, y = chart.scales.y;
            if (!area || !y) return UP;
            const span = area.bottom - area.top;
            const at = span > 0 ? Math.min(1, Math.max(0, (y.getPixelForValue(0) - area.top) / span)) : 1;
            const g = chart.ctx.createLinearGradient(0, area.top, 0, area.bottom);
            g.addColorStop(0, UP); g.addColorStop(at, UP);
            g.addColorStop(at, DOWN); g.addColorStop(1, DOWN);
            return g;
        };
        const datasets = [{
            label: 'Combined', data: series(rows), borderColor: zeroSplit, backgroundColor: UP,
            fill: { target: { value: 0 }, above: 'rgba(22,163,74,.14)', below: 'rgba(220,38,38,.14)' },
            borderWidth: 2, pointRadius: 0, tension: 0.15, order: 0,
        }];
        DEFS.forEach(d => {
            if (!selected.has(d.id) || !state[d.id].trades.length) return;
            datasets.push({ label: d.name, data: series(rows.filter(r => r.sid === d.id)), borderColor: d.color,
                borderWidth: 1, pointRadius: 0, fill: false, tension: 0.15, order: 1, hidden: true });   // click its legend entry to show it
        });
        equityChart = new Chart(cv, {
            type: 'line', data: { labels: days, datasets },
            options: {
                responsive: true, maintainAspectRatio: false, animation: false,
                interaction: { mode: 'index', intersect: false },
                plugins: { legend: { position: 'bottom', labels: { boxWidth: 10, font: { size: 11 } } },
                           tooltip: { callbacks: { label: (c) => `${c.dataset.label}: ${inr(c.parsed.y, true)}` } } },
                scales: {
                    x: { ticks: { maxTicksLimit: 10, font: { size: 10 } }, grid: { display: false } },
                    y: { ticks: { callback: v => inr(v), font: { size: 10 } }, grid: { color: grid } },
                },
            },
        });
    }

    function downloadCsv() {
        const rows = book();
        const head = ['Strategy', 'Account', 'Book', 'Instrument', 'Type', 'Strike', 'Entry', 'Exit', 'Entry premium', 'Exit premium', 'Lots', 'Exit reason', 'Gross', 'Charges', 'Net'];
        const q = (v) => '"' + String(v == null ? '' : v).replace(/"/g, '""') + '"';
        const csv = [head.map(q).join(',')].concat(rows.map(r => [r.sname, r.account, r.mode, r.symbol, r.side, r.strike, r.entry, r.exit, r.ep, r.xp, r.lots,
            r.reason, r.gross.toFixed(2), r.brok.toFixed(2), r.nb.toFixed(2)].map(q).join(','))).join('\n');
        const a = document.createElement('a');
        a.href = URL.createObjectURL(new Blob([csv], { type: 'text/csv' }));
        a.download = cfg.csvName;
        a.click();
        setTimeout(() => URL.revokeObjectURL(a.href), 1000);
    }

    return open;
    }

    const NAMES = {
        1: 'BB PP ST RSI WR', 2: 'ST EMA RSI CCI WR CPR BB', 3: 'ST RSI PP BB', 4: 'ST RSI PP BB Fut',
        5: 'ST RSI CCI WR PP BB Fut', 6: 'ST RSI CPR BB Sensex', 7: 'ST RSI CPR BB WR SX2',
    };
    window.simpleCombinedOpen = makeCombined({
        title: 'Combined — Simple Trader (Live Algos)',
        subtitle: 'Every booked trade of the seven live algos merged into one book.',
        csvName: 'combined_simple_trader_live.csv',
        defs: [1, 2, 3, 4, 5, 6, 7].map(n => ({
            n, name: n + '. ' + NAMES[n], symbol: n > 5 ? 'SENSEX' : 'NIFTY', side: n === 2 ? 'PE' : 'CE',
        })),
    });

    // Mine: tabs = the page's mine_tabs ({n, tab}), passed by the button so the list is the server's.
    const mineOpen = {};
    // `tabs` are the sub-tabs to merge: one index's, or (the strategy list's 🧩 Combined, 2026-12-08) every index's,
    // the popup's chips split by index as it always does. One popup per set of indexes.
    const symsOf = (tabs, dflt) => [...new Set(tabs.map(t => t.symbol || dflt))];
    window.mineCombinedOpen = function (tabs) {
        const syms = symsOf(tabs, 'NIFTY'), k = syms.join('+'), one = syms.length === 1;
        if (!mineOpen[k]) {
            mineOpen[k] = makeCombined({
                title: `Combined — ST Touch Break${one ? ' ' + syms[0] : ''} (Live Algos)`,
                subtitle: `Every booked trade of the ${tabs.length} ST Touch Break sub-tabs${one ? '' : ' (' + syms.join(', ') + ')'} merged into one book.`,
                csvName: `combined_mine_live_${syms.join('_').toLowerCase()}.csv`,
                defs: tabs.map((t, i) => ({
                    n: t.n, name: (t.serial || i + 1) + '. ' + t.tab, symbol: t.symbol || 'NIFTY',
                    side: / - Sell - /.test(t.tab) ? 'PE' : 'CE',      // a Both tab's rows carry their own option_type
                })),
            });
        }
        mineOpen[k]();
    };

    // Hull Suite: tabs = the page's hull_tabs ({n, tab}); both directions, so each row carries its own option_type.
    let hullOpen = null;
    window.hullCombinedOpen = function (tabs) {
        if (!hullOpen) {
            hullOpen = makeCombined({
                title: 'Combined — Hull Suite (Live Algos)',
                subtitle: `Every booked trade of the ${tabs.length} Hull Suite sub-tabs merged into one book.`,
                csvName: 'combined_hull_live.csv',
                defs: tabs.map((t, i) => ({ n: t.n, name: (i + 1) + '. ' + t.tab, symbol: 'NIFTY', side: 'CE' })),
            });
        }
        hullOpen();
    };

    // ALL Indicators: tabs = the page's sai_tabs ({n, tab}); long only (CE).
    let saiOpen = null;
    window.saiCombinedOpen = function (tabs) {
        if (!saiOpen) {
            saiOpen = makeCombined({
                title: 'Combined — ALL Indicators (Live Algos)',
                subtitle: `Every booked trade of the ${tabs.length} ALL Indicators sub-tabs merged into one book.`,
                csvName: 'combined_sai_live.csv',
                defs: tabs.map((t, i) => ({ n: t.n, name: (i + 1) + '. ' + t.tab, symbol: 'NIFTY', side: 'CE' })),
            });
        }
        saiOpen();
    };

    // Portfolio tabs (🏆 All-round #1, ⭐ Best score #1): tabs = the set's sub-tabs ({n, tab, symbol, family, side}) —
    // every family in one book; a Both row's trades carry their own option_type. One popup per tab.
    const pfOpen = {};
    const pfDefs = tabs => tabs.map(t => ({ n: t.n, name: t.serial + '. ' + t.tab, symbol: t.symbol || 'NIFTY',
                                            side: t.side === 'short' ? 'PE' : 'CE', group: t.family }));
    window.pfCombinedOpen = function (pf, title, tabs) {
        if (!pfOpen[pf]) {
            pfOpen[pf] = makeCombined({
                title: `Combined — ${title} (Live Algos)`,
                subtitle: `Every booked trade of the ${tabs.length} ${title} sub-tabs merged into one book.`,
                csvName: `combined_${pf}_live.csv`,
                defs: pfDefs(tabs),
            });
        }
        pfOpen[pf]();
    };

    // 🌙 Overnight Momentum: one history, split by index.
    let ovnOpen = null;
    window.ovnCombinedOpen = function () {
        ovnOpen = ovnOpen || makeCombined({
            title: 'Combined — 🌙 Overnight Momentum (Live Algos)', subtitle: 'Every booked trade of the 2 strategies merged into one book.', csvName: 'combined_overnight_live.csv',
            defs: ['NIFTY', 'SENSEX'].map((sym, i) => ({ id: 'ovn-' + sym, n: i + 1, name: `${i + 1}. ${sym}`, symbol: sym, side: 'CE', group: 'Overnight',
                                                         api: '/api/algo/overnight-momentum/history', adapt: t => t.symbol === sym ? t : null })),
        });
        ovnOpen();
    };

    // ⚡ 1-Min Scalping: the same, options sold.
    const scpRow = t => ({ ...t, option_type: t.option_type + ' sold' });
    let scpOpen = null;
    window.scpCombinedOpen = function () {
        scpOpen = scpOpen || makeCombined({
            title: 'Combined — ⚡ 1-Min Scalping (Live Algos)', subtitle: 'Every booked trade of the 2 strategies merged into one book.', csvName: 'combined_scalping_live.csv',
            defs: ['NIFTY', 'SENSEX'].map((sym, i) => ({ id: 'scp-' + sym, n: i + 1, name: `${i + 1}. ${sym}`, symbol: sym, side: 'CE sold', group: '1-Min Scalping',
                                                         api: '/api/algo/one-min-scalp/history', adapt: t => t.symbol === sym ? scpRow(t) : null })),
        });
        scpOpen();
    };

    // 3 SuperTrend: tabs = the page's tst_tabs ({n, tab, symbol}); a Both tab's rows carry their own option_type.
    // One index's or every index's (the strategy list's 🧩 Combined), as ST Touch Break's.
    const tstOpen = {};
    window.tstCombinedOpen = function (tabs) {
        const syms = symsOf(tabs, 'SENSEX'), k = syms.join('+'), one = syms.length === 1;
        if (!tstOpen[k]) {
            tstOpen[k] = makeCombined({
                title: `Combined — 3 SuperTrend${one ? ' ' + syms[0] : ''} (Live Algos)`,
                subtitle: `Every booked trade of the ${tabs.length} 3 SuperTrend sub-tabs${one ? '' : ' (' + syms.join(', ') + ')'} merged into one book.`,
                csvName: `combined_tst_live_${syms.join('_').toLowerCase()}.csv`,
                defs: tabs.map((t, i) => ({ n: t.n, name: (t.serial || i + 1) + '. ' + t.tab, symbol: t.symbol || 'SENSEX',
                                            side: / - Sell - /.test(t.tab) ? 'PE' : 'CE' })),
            });
        }
        tstOpen[k]();
    };

    // ── Every live algo in one book (the Active Trade tab's 🧩 Combined) ──────────────────────
    // Each algo keeps its history in its own shape; `adapt` turns a row into the Simple Trader
    // row norm() reads ({date, entry_time | entry_at, exit_at, mode, pnl = gross, charges, net,
    // legs: {entry, exit, lots}, option_type, strike, symbol, result}). Charges are the algo's own
    // when it books them, else Zerodha's (algo_charges.js) on the booked fills.
    const hms = v => (v ? String(v).replace('T', ' ').slice(11, 19) : '');
    const at = v => (v ? String(v).replace('T', ' ').slice(0, 19) : '');
    const chg = (segment, entry, exit, qty, short) => {
        if (entry == null || exit == null || !qty || typeof ZerodhaCharges === 'undefined') return 0;
        const p = ZerodhaCharges.breakdownForTrade({ segment, entry: Number(entry), exit: Number(exit), qty: Number(qty), short: !!short });
        return p ? p.total : 0;
    };
    const isShort = d => /^(sell|short)$/i.test(String(d || ''));

    const ADAPT = {
        // 30-Min Fakeout: cash stocks, MIS; `lots` is the share count.
        tmf: t => ({
            date: t.date || at(t.entry_time).slice(0, 10), entry_at: at(t.entry_time), exit_at: at(t.exit_time),
            mode: t.mode || 'live', symbol: t.symbol, option_type: isShort(t.direction) ? 'Stock Short' : 'Stock Long',
            pnl: t.pnl, charges: chg('equity_intraday', t.entry_price, t.exit_price, t.qty, isShort(t.direction)),
            legs: { a: { entry: t.entry_price, exit: t.exit_price, lots: t.qty } }, result: t.reason,
        }),
        // ATM Straddle: a short straddle held overnight; ₹ per account, summed.
        str: t => {
            const acc = Object.values(t.accounts || {});
            const gross = acc.reduce((a, x) => a + Number(x.gross || 0), 0);
            const brok = acc.reduce((a, x) => a + Number(x.brokerage || 0), 0);
            return {
                date: t.date, entry_at: at(t.entry_time), exit_at: at(t.exit_time), mode: t.mode || 'paper',
                symbol: 'NIFTY', option_type: 'Short Straddle', strike: t.strike,
                pnl: acc.length ? gross : t.pnl, charges: acc.length ? brok : 0, net: t.pnl,
                legs: { a: { entry: t.premium, exit: t.premium != null && t.points != null ? t.premium - t.points : null,
                             lots: acc.reduce((a, x) => a + (Number(x.lots) || 0), 0) || 1 } },
                result: t.reason,
            };
        },
        // EMA Confluence: futures swing, carried overnight; `lots` = qty ÷ lot size.
        ema: t => ({
            date: at(t.entry_time).slice(0, 10) || t.date, entry_at: at(t.entry_time), exit_at: at(t.exit_time),
            mode: t.mode || 'live', symbol: t.symbol, option_type: isShort(t.direction) ? 'Future Short' : 'Future Long',
            pnl: t.pnl, charges: chg('future', t.entry_price, t.exit_price, t.qty, isShort(t.direction)),
            legs: { a: { entry: t.entry_price, exit: t.exit_price, lots: t.lot_size ? Math.round(t.qty / t.lot_size) : 1 } },
            result: t.reason,
        }),
    };

    // One book per Option / Stock / Option Selling group (algo.js `_algoGroup`): the Stock tab's
    // Active Trade merges 30-Min Fakeout + EMA Confluence, Option Selling the ATM Straddle, Option
    // every other algo.
    const GROUP_OF = { tmf: 'stock', ema: 'stock', str: 'selling', scp: 'selling' };
    const WORD = { option: 'Option', stock: 'Stock', selling: 'Option Selling', sopt: 'Stock Option' };
    const allOpen = {};
    window.allAlgosCombinedOpen = function () {
        const grp = (typeof _algoGroup !== 'undefined' && WORD[_algoGroup]) ? _algoGroup : 'option';
        if (!allOpen[grp]) {
            const mine = window.MINE_TABS || [], hull = window.HULL_TABS || [], tst = window.TST_TABS || [], sai = window.SAI_TABS || [];
            const defs = [
                { id: 'tmf', name: '30-Min Fakeout', symbol: 'Stocks', side: 'Stock Long', group: 'Intraday',
                  api: '/api/algo/thirty-min-fakeout/history', adapt: ADAPT.tmf },
                { id: 'str', name: 'ATM Straddle', symbol: 'NIFTY', side: 'Short Straddle', group: 'Positional',
                  api: '/api/algo/straddle/history', adapt: ADAPT.str },
                ...(window.SO_SETS || []).map(x => ({ id: 'so-' + x.id, so: 1, name: x.name, symbol: 'Stocks', side: 'CE', group: 'Stock Option', api: '/api/algo/stock-option/history?set=' + x.id })),
                { id: 'scp', name: '1-Min Scalping', symbol: 'NIFTY + SENSEX', side: 'CE sold', group: '⚡ 1-Min Scalping', api: '/api/algo/one-min-scalp/history', adapt: scpRow },
                { id: 'ovn', name: 'Overnight Momentum', symbol: 'NIFTY + SENSEX', side: 'CE', group: '🌙 Overnight Momentum', api: '/api/algo/overnight-momentum/history' },
                { id: 'ema', name: 'EMA Confluence', symbol: 'Futures', side: 'Future Long', group: 'Positional',
                  api: '/api/algo/ema-confluence/history', adapt: ADAPT.ema },
                ...[1, 2, 3, 4, 5, 6, 7].map(n => ({ n, name: 'ST ' + n + '. ' + NAMES[n], symbol: n > 5 ? 'SENSEX' : 'NIFTY',
                    side: n === 2 ? 'PE' : 'CE', group: 'Simple Trader' })),
                ...mine.map((t, i) => ({ n: t.n, name: (t.serial || i + 1) + '. ' + t.tab, symbol: t.symbol || 'NIFTY',
                    side: / - Sell - /.test(t.tab) ? 'PE' : 'CE', group: 'ST Touch Break · ' + (t.symbol || 'NIFTY') })),
                ...hull.map((t, i) => ({ n: t.n, name: (i + 1) + '. ' + t.tab, symbol: 'NIFTY', side: 'CE', group: 'Hull Suite' })),
                ...tst.map((t, i) => ({ n: t.n, name: (t.serial || i + 1) + '. ' + t.tab, symbol: t.symbol || 'SENSEX',
                    side: / - Sell - /.test(t.tab) ? 'PE' : 'CE', group: '3 SuperTrend · ' + (t.symbol || 'SENSEX') })),
                ...sai.map((t, i) => ({ n: t.n, name: (i + 1) + '. ' + t.tab, symbol: 'NIFTY', side: 'CE', group: 'ALL Indicators' })),
                ...(window.PF_SETS || []).flatMap(st => pfDefs(st.tabs).map(d => Object.assign(d, { name: d.group + ' · ' + d.name, group: st.title }))),
            ];
            const mineDefs = defs.filter(d => (d.so ? 'sopt' : GROUP_OF[d.id] || 'option') === grp);
            const word = WORD[grp];
            allOpen[grp] = makeCombined({
                title: `Combined — ${word} Live Algos`,
                subtitle: `Every booked trade of the ${mineDefs.length} ${word.toLowerCase()} algos on this page merged into one book; untick an algo (or a whole group) to leave it out.`,
                csvName: `combined_${grp}_live_algos.csv`,
                defs: mineDefs,
            });
        }
        allOpen[grp]();
    };
})();
