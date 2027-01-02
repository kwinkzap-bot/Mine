/* The combined book's report — cards, equity curve, P&L breakdown, month by month and the trade
 * history — drawn from normalised trade rows. Shared by the Simple Trader "Combined" popup below and
 * the Find Best Params "Combined" popup (backtest.js), so both read the same way.
 *
 *   BtCombinedReport({ box, rows() → trades in entry order, groups() → [{id, name, color}] present in
 *                      rows, basis() → 'gross' | 'net', empty() → html, meta() → text,
 *                      groupLabel: 'Strategy', csvName }) → { paint() }
 *
 * A trade row: {sid, sname, color, symbol, side, strike, entry, exit, ep, xp, lots, reason, gross, brok,
 * nb (net), slip (₹ slippage, BtSlip), net (gross or net, per basis, less slip)}.
 */
/* Slippage ₹ a trade (2026-12-08, the user: "allow option to keep slippage amount per trade"): one figure for every
 * Combined popup, kept in this browser. Taken off each trade's ₹ on either P&L basis (on top of brokerage), so every
 * card, the equity curve, the capital need and ⚡ Optimize read the book after it. 0 = none. */
window.BtSlip = function () { const v = Number(localStorage.getItem('bt_combined_slip_v1')); return isFinite(v) && v > 0 ? v : 0; };
window.BtSlipBox = function (id) {
    return `<label title="Slippage ₹ taken off EVERY trade (entry + exit together), on top of brokerage — the same figure in every Combined popup, kept in this browser. 0 = none">Slippage ₹/trade <input type="number" id="${id}" min="0" step="10" style="width:64px"></label>`;
};
window.BtSlipWire = function (el, onChange) {
    if (!el) return;
    el.value = window.BtSlip() || 0;
    el.addEventListener('change', () => {
        const v = Math.max(0, Number(el.value) || 0);
        el.value = v;
        localStorage.setItem('bt_combined_slip_v1', String(v));
        onChange();
    });
    // Another popup may have changed it: re-read when this one gets focus back.
    el.addEventListener('focus', () => { el.value = window.BtSlip() || 0; });
};

/* Order delay (2027-01-02): the Backtest page's box, in seconds. `of(endpoint)` = what a run there sends, {} when it is 0, or when the
 * endpoint does not price orders on candle closes (/algo has no box: its popups use the live algos' usual delay, window.LIVE_ORDER_DELAY). Part of the payload, so cached runs differ by it. */
window.BtDelay = (function () {
    const EPS = new Set(['st-bb-rsi', 'hilega-milega', 'st-touch-break', 'ma-htf', 'hull-suite', 'st-ema-rsi-cci', 'st-rsi-pp-bb', 'st-rsi-cpr-bb-sx',
        'st-rsi-cpr-bb-wr-sx', 'st-all-indicators', 'st-rsi-pp-bb-fut', 'st-rsi-cci-wr-pp-bb-fut', 'triple-supertrend', 'cpr-stack', 'renko-supertrend']);
    const box = () => document.getElementById('orderDelay');
    const secs = () => { const v = Number(box() ? box().value : window.LIVE_ORDER_DELAY); return isFinite(v) && v > 0 ? Math.min(30, v) : 0; };
    const has = (ep) => EPS.has(String(ep || '').replace('/api/backtest/', ''));
    const text = () => secs() ? `Order delay ${secs()} s` : '';
    document.addEventListener('change', (e) => { if (e.target === box()) document.querySelectorAll('.bt-delay-tag').forEach(el => { el.textContent = text(); }); });
    return { secs, has, text, of: (ep) => secs() && has(ep) ? { order_delay: secs() } : {} };
})();

window.BtCombinedReport = function (o) {
    'use strict';
    const box = o.box;
    const basis = o.basis || (() => 'net');
    o.groupLabel = o.groupLabel || 'Strategy';
    let equityChart = null, page = 0;
    // ▾ / ▸ on each section heading: a folded section stays folded across repaints (ticking rows, paging, sorting).
    const folded = new Set();
    const sec = (key, html) => `<div class="bc-sec bc-sec-fold" data-fold="${key}" title="Click to expand / collapse">`
        + `<span class="bc-caret">${folded.has(key) ? '▸' : '▾'}</span>${html}</div>`;
    const body = (key, html) => `<div class="bc-fold-body" data-body="${key}"${folded.has(key) ? ' style="display:none"' : ''}>${html}</div>`;
    const PAGE = 25;
    const inr = (v, sign) => (v < 0 ? '-' : (sign && v > 0 ? '+' : '')) + '₹' + Math.round(Math.abs(v)).toLocaleString('en-IN');
    // Compact ₹ for the breakdown panels: 2.53L, 12.4k, 850.
    const inrc = (v, sign) => {
        const a = Math.abs(v), sg = v < 0 ? '-' : (sign && v > 0 ? '+' : '');
        return sg + '₹' + (a >= 1e5 ? (a / 1e5).toFixed(2) + 'L' : a >= 1e3 ? (a / 1e3).toFixed(1) + 'k' : Math.round(a));
    };
    const esc = (s) => String(s == null ? '' : s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
    const cls = (v) => v > 0 ? 'bc-pos' : (v < 0 ? 'bc-neg' : '');

    // ── Book rules (2026-12-05): drawdown controls on the merged book, saved in this browser for every Combined popup.
    // pause:   a row that has lost `pause` trades in a row sits out until one of its own trades — counted on paper
    //          while it sits out, using only trades already closed at that entry — would have won.
    // maxOpen: a trade is skipped while `maxOpen` taken trades (any row) are still open at its entry.
    // Both use only what was known at each entry. 0 = off. On the Hull Suite boards (2020-26) a 4-loss pause cut a
    // 5-6 row book's max DD ~20 % for ~5 % of net; on 1-3 rows it did nothing. Max open trims DD and net alike.
    const RULES_KEY = o.rulesKey || 'bt_combined_rules_v1';
    const start = { maxOpen: o.maxOpen || 0 };        // a set that trades under a limit opens with it (until the box is changed)
    const rules = (() => { let r = start; try { r = JSON.parse(localStorage.getItem(RULES_KEY) || 'null') || start; } catch (e) { r = start; }
                           return { pause: Math.max(0, parseInt(r.pause, 10) || 0), maxOpen: Math.max(0, parseInt(r.maxOpen, 10) || 0) }; })();
    function applyRules(all) {
        if (!rules.pause && !rules.maxOpen) return all;
        const kept = [], seen = {};
        all.forEach(r => {
            const mine = seen[r.sid] || (seen[r.sid] = []);
            let ok = true;
            if (rules.pause) {
                let k = 0;
                for (let i = mine.length - 1; i >= 0; i--) {
                    if (mine[i].exit > r.entry) continue;          // still open at this entry: not known yet
                    if (mine[i].net < 0) k++; else break;
                }
                ok = k < rules.pause;
            }
            if (ok && rules.maxOpen && kept.filter(t => t.exit > r.entry).length >= rules.maxOpen) ok = false;
            if (ok) kept.push(r);
            mine.push(r);
        });
        return kept;
    }
    const allRows = () => applyRules(o.rows());
    const keepRules = () => { try { localStorage.setItem(RULES_KEY, JSON.stringify(rules)); } catch (e) { /* private mode */ } };
    function rulesBar(total, kept) {
        const skipped = total - kept;
        return `<div class="bc-meta bc-rules" style="display:flex;gap:14px;align-items:center;flex-wrap:wrap">
            <span title="Drawdown controls on this merged book; saved in this browser for every Combined popup">🛡 Book rules</span>
            <label title="A row that has lost this many trades in a row sits out until one of its own trades (followed on paper) would have won. 0 = off. 4 cut a 5-6 row Hull Suite book's max DD ~20 % for ~5 % of net.">Pause a row after
              <input type="number" data-rule="pause" value="${rules.pause}" min="0" max="20" step="1" style="width:52px"> losses</label>
            <label title="Skip a trade while this many trades (any row) are already open. 0 = no cap. Lowers drawdown and net roughly alike.">Max open
              <input type="number" data-rule="maxOpen" value="${rules.maxOpen}" min="0" max="50" step="1" style="width:52px"></label>
            ${skipped ? `<span>${skipped} of ${total} trades skipped by the rules</span>` : ''}
          </div>`;
    }

    function stats(rows) {
        const s = { n: rows.length, wins: 0, losses: 0, net: 0, gross: 0, brok: 0, slip: 0, gp: 0, gl: 0,
                    peak: 0, dd: 0, ddDays: 0, winStreak: 0, lossStreak: 0, best: null, worst: null };
        let w = 0, l = 0, cum = 0, peakIdx = -1, ddFrom = 0, ddTo = 0;
        rows.forEach((r, i) => {
            s.net += r.net; s.gross += r.gross; s.brok += r.brok; s.slip += r.slip || 0;
            if (r.net > 0) { s.wins++; s.gp += r.net; w++; l = 0; }
            else if (r.net < 0) { s.losses++; s.gl += -r.net; l++; w = 0; }
            else { w = l = 0; }
            s.winStreak = Math.max(s.winStreak, w); s.lossStreak = Math.max(s.lossStreak, l);
            cum += r.net;
            if (cum > s.peak) { s.peak = cum; peakIdx = i; }
            if (s.peak - cum > s.dd) {
                s.dd = s.peak - cum;
                ddFrom = peakIdx + 1; ddTo = i + 1;
            }
            if (!s.best || r.net > s.best.net) s.best = r;
            if (!s.worst || r.net < s.worst.net) s.worst = r;
        });
        s.ddDays = new Set(rows.slice(ddFrom, ddTo).map(x => x.entry.slice(0, 10))).size;     // once: per new low it froze 300k trades
        s.winRate = s.n ? s.wins / s.n * 100 : 0;
        s.pf = s.gl > 0 ? s.gp / s.gl : (s.gp > 0 ? Infinity : 0);
        s.avgWin = s.wins ? s.gp / s.wins : 0;
        s.avgLoss = s.losses ? -s.gl / s.losses : 0;
        return s;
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
            { k: 'net', label: basis() === 'gross' ? 'Gross' : 'Net', right: true, get: e => e.s.net,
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
        { k: 'strat', label: o.groupLabel, get: r => r.sname, html: r => `<i class="bc-dot" style="background:${r.color}"></i>${esc(r.sname)}` },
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

    function paint() {
        const raw = o.rows();
        const rows = applyRules(raw);
        if (!rows.length) {
            if (equityChart) { equityChart.destroy(); equityChart = null; }
            box.innerHTML = `<div class="bc-empty">${o.empty()}</div>`;
            return;
        }
        const s = stats(rows);
        const first = rows[0].entry.slice(0, 10), last = rows[rows.length - 1].entry.slice(0, 10);

        const dows = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'];
        const byDow = groupBy(rows, r => (new Date(r.entry.slice(0, 10) + 'T00:00:00').getDay() + 6) % 7);
        const dowEntries = dows.map((n, i) => byDow.has(i) ? { label: n, s: stats(byDow.get(i)) } : null).filter(Boolean);
        const byYear = [...groupBy(rows, r => r.entry.slice(0, 4))].sort().map(([k, v]) => ({ label: k, s: stats(v) }));
        const bySym = [...groupBy(rows, r => r.symbol)].map(([k, v]) => ({ label: k, s: stats(v) }));
        const bySide = [...groupBy(rows, r => / (sold|bought)$/.test(r.side) ? r.side : r.side === 'CE+PE' ? 'Straddle sold (CE + PE)' : r.side === 'PE' ? 'Put Option Long' : 'Call Option Long')].map(([k, v]) => ({ label: k, s: stats(v) }));
        const ofSid = groupBy(rows, r => r.sid);        // once, not one filter of every trade per strategy
        const byStrat = o.groups().map(g => ({ label: `<i class="bc-dot" style="background:${g.color}"></i>${esc(g.name)}`,
                                                plain: g.name, s: stats(ofSid.get(g.id) || []) }));
        const byWhy = [...groupBy(rows, r => r.reason || 'unknown')].map(([k, v]) => ({ label: esc(k), s: stats(v) }));

        const pages = Math.ceil(rows.length / PAGE);
        if (page >= pages) page = pages - 1;
        let cum = 0;
        rows.forEach((r, i) => { cum += r.net; r.no = i + 1; r.cum = cum; });
        const hist = sortRows('hist', HIST_COLS, rows, HIST_DEFAULT).slice(page * PAGE, page * PAGE + PAGE);

        box.innerHTML = `
          ${rulesBar(raw.length, rows.length)}
          <div class="bc-meta">${esc(first)} → ${esc(last)} · ${esc(o.meta())}</div>
          <div class="bc-cards">
            ${card(basis() === 'gross' ? 'Gross P&amp;L' : 'Net P&amp;L', inr(s.net, true), (basis() === 'gross' ? 'before brokerage (as Quantman)' : 'after brokerage') + (s.slip ? ' and slippage' : ''), cls(s.net))}
            ${card(basis() === 'gross' ? 'Net P&amp;L' : 'Gross P&amp;L', inr(basis() === 'gross' ? s.gross - s.brok - s.slip : s.gross, true), basis() === 'gross' ? 'after brokerage' + (s.slip ? ' and slippage' : '') : 'before brokerage and slippage')}
            ${card('Brokerage', inr(-s.brok), 'all trades')}
            ${s.slip ? card('Slippage', inr(-s.slip), s.n ? inr(s.slip / s.n) + ' a trade' : '') : ''}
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

          ${sec('month', 'Month by month')}
          ${body('month', `<section class="bc-panel bc-wide"><div class="bc-scroll">${heat(rows)}</div></section>`)}

          ${sec('eq', `Equity curve <small>combined ${basis() === 'gross' ? 'gross' : 'net'} ₹ by trade date; thin lines are ${o.maxLines && byStrat.length > o.maxLines ? `the ${o.maxLines} ${o.groupLabel.toLowerCase()}s with the largest P&amp;L` : `each ${o.groupLabel.toLowerCase()}`} alone</small>`)}
          ${body('eq', '<div class="bc-chart"><canvas class="bc-equity"></canvas></div>')}

          ${sec('pnl', 'P&amp;L breakdown')}
          ${body('pnl', `<div class="bc-grid3">
            <section class="bc-panel"><h4>By ${o.groupLabel.toLowerCase()}</h4>${breakdown('g-strat', byStrat, o.groupLabel)}</section>
            <section class="bc-panel"><h4>By year</h4>${breakdown('g-year', byYear, 'Year')}</section>
            <section class="bc-panel"><h4>By day of week (entry)</h4>${breakdown('g-dow', dowEntries, 'Day')}</section>
            <section class="bc-panel"><h4>By instrument</h4>${breakdown('g-sym', bySym, 'Instrument')}</section>
            <section class="bc-panel"><h4>By trade type</h4>${breakdown('g-side', bySide, 'Type')}</section>
            <section class="bc-panel"><h4>By exit reason</h4>${breakdown('g-why', byWhy, 'Reason')}</section>
          </div>
`)}

          ${sec('hist', `Trade history <small>${rows.length} trades · click a header to sort</small>
            <button type="button" class="bc-csv" data-csv="1">Download CSV</button>`)}
          ${body('hist', `<div class="bc-scroll"><table class="bc-tbl bc-hist">${gridHead('hist', HIST_COLS, HIST_DEFAULT)}<tbody>${
            hist.map(r => '<tr>' + HIST_COLS.map(c =>
                `<td class="${c.right ? 'r ' : ''}${c.cls ? c.cls(r) : ''}">${c.html(r)}</td>`).join('') + '</tr>').join('')
          }</tbody></table></div>
          <div class="bc-pager">${pager(page, pages)}</div>`)}`;

        drawEquity(rows, ofSid);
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

    function drawEquity(rows, ofSid) {
        const cv = box.querySelector('canvas.bc-equity');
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
        const datasets = [{
            label: 'Combined', data: series(rows), borderColor: '#16a34a', backgroundColor: 'rgba(22,163,74,.14)',
            fill: true, borderWidth: 2, pointRadius: 0, tension: 0.15, order: 0,
        }];
        // o.maxLines: a book of hundreds of rows draws only its biggest ones (each line is a point a day)
        const sums = o.maxLines ? new Map([...ofSid].map(([k, v]) => [k, Math.abs(v.reduce((t, r) => t + r.net, 0))])) : null;
        const lines = sums ? o.groups().sort((x, y) => (sums.get(y.id) || 0) - (sums.get(x.id) || 0)).slice(0, o.maxLines) : o.groups();
        lines.forEach(g => {
            datasets.push({ label: g.name, data: series(ofSid.get(g.id) || []), borderColor: g.color,
                borderWidth: 1, pointRadius: 0, fill: false, tension: 0.15, order: 1, hidden: false });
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
        const rows = allRows();
        const head = [o.groupLabel, 'Instrument', 'Type', 'Strike', 'Entry', 'Exit', 'Entry premium', 'Exit premium', 'Lots', 'Exit reason', 'Gross', 'Brokerage', 'Slippage', 'Net'];
        const q = (v) => '"' + String(v == null ? '' : v).replace(/"/g, '""') + '"';
        const csv = [head.map(q).join(',')].concat(rows.map(r => [r.sname, r.symbol, r.side, r.strike, r.entry, r.exit, r.ep, r.xp, r.lots,
            r.reason, r.gross.toFixed(2), r.brok.toFixed(2), (r.slip || 0).toFixed(2), (r.nb - (r.slip || 0)).toFixed(2)].map(q).join(','))).join('\n');
        const a = document.createElement('a');
        a.href = URL.createObjectURL(new Blob([csv], { type: 'text/csv' }));
        a.download = o.csvName || 'combined.csv';
        a.click();
        setTimeout(() => URL.revokeObjectURL(a.href), 1000);
    }

    box.addEventListener('change', (e) => {
        const el = e.target.closest('[data-rule]');
        if (!el) return;
        rules[el.dataset.rule] = Math.max(0, parseInt(el.value, 10) || 0);
        keepRules();
        page = 0;
        const sc = box.closest('.bt-modal-body') || box, top = sc.scrollTop;
        paint();
        sc.scrollTop = top;
        if (o.onRules) o.onRules();
    });
    box.addEventListener('click', (e) => {
        const pg = e.target.closest('[data-page]');
        if (pg) { page = parseInt(pg.dataset.page, 10); paint(); return; }
        if (e.target.closest('[data-csv]')) { downloadCsv(); return; }
        const fold = e.target.closest('[data-fold]');
        if (fold) {
            const k = fold.dataset.fold, b = box.querySelector(`[data-body="${k}"]`);
            folded.has(k) ? folded.delete(k) : folded.add(k);
            if (b) b.style.display = folded.has(k) ? 'none' : '';
            const c = fold.querySelector('.bc-caret');
            if (c) c.textContent = folded.has(k) ? '▸' : '▾';
            if (k === 'eq' && !folded.has(k) && equityChart) equityChart.resize();
            return;
        }
        const th = e.target.closest('th[data-grid]');
        if (th) {
            const id = th.dataset.grid, k = th.dataset.k;
            const cur = sorts[id] || (id === 'hist' ? HIST_DEFAULT : null);
            sorts[id] = { k, dir: cur && cur.k === k && cur.dir === 'desc' ? 'asc' : 'desc' };
            if (id === 'hist') page = 0;
            const sc = box.closest('.bt-modal-body') || box, top = sc.scrollTop;
            paint();
            sc.scrollTop = top;
        }
    });
    // rows: the trades the rules leave; setRules: a set of ⚡ Optimize brings its own Max open (cfg.targets)
    return { paint, resetPage: () => { page = 0; }, rows: allRows, maxOpen: () => rules.pause ? -1 : rules.maxOpen, setRules: (maxOpen) => { rules.pause = 0; rules.maxOpen = maxOpen; keepRules(); } };
};

/* Backtest page — "Combined" popups for the Simple Trader group and the 🧲 ST Touch Break group.
 *
 * Both are one popup, made twice (groupCombined): Simple Trader's chips are its seven strategies, ST Touch
 * Break's are its rows (window.MINE_LIVE_TABS — the /algo sub-tabs, each BACKTESTed with that row's own
 * timeframe and numbers, NIFTY, premium 250, no premium stop, exactly as picking the row fills the form).
 *
 * Runs every Simple Trader strategy (each on its own /api/backtest/* endpoint, with the
 * parameters on its own form — strategy 1 with its Quantman preset), then merges the trades into
 * one book: cards, equity curve, P&L breakdowns and the trade history. Ticking / unticking a
 * strategy re-aggregates at once. ₹ figures are the server's (pnl_rupees = net of brokerage,
 * gross_pnl_rupees before it); a run whose options could not be priced falls back to index
 * points × lot value, and says so.
 */
// ── BtCache: results kept in this browser (IndexedDB), for 🔎 All Best Params and its Combined popup (2026-12-09, the user:
// "cache the whole data … keep a recalculate button"). One record per input key — { k, at (ms), v (JSON text) }; ~100k trades
// are far past localStorage's 5 MB. Never throws: with no IndexedDB a get reads null and a put false, and everything runs
// as it did without a cache. Records not rewritten for KEEP_DAYS are dropped.
window.BtCache = window.BtCache || (function () {
    'use strict';
    const DB = 'bt_results_cache', STORE = 'r', KEEP_DAYS = 60;
    let dbp = null;
    const open = () => dbp || (dbp = new Promise((ok, no) => {
        const q = indexedDB.open(DB, 1);
        q.onupgradeneeded = () => q.result.createObjectStore(STORE, { keyPath: 'k' }).createIndex('at', 'at');
        q.onerror = () => no(q.error);
        q.onblocked = () => no(new Error('blocked'));
        q.onsuccess = () => {
            const db = q.result;
            db.onversionchange = () => db.close();
            try {       // old records out; a failure here costs only disk
                const c = db.transaction(STORE, 'readwrite').objectStore(STORE).index('at')
                    .openCursor(IDBKeyRange.upperBound(Date.now() - KEEP_DAYS * 864e5));
                c.onsuccess = () => { if (c.result) { c.result.delete(); c.result.continue(); } };
            } catch (e) { /* keep going */ }
            ok(db);
        };
    }).catch(e => { dbp = null; throw e; }));
    const tx = async (mode, fn) => {
        const db = await open();
        return new Promise((ok, no) => {
            const t = db.transaction(STORE, mode), out = fn(t.objectStore(STORE));
            t.oncomplete = () => ok(out); t.onerror = t.onabort = () => no(t.error || new Error('aborted'));
        });
    };
    const getMany = async (keys) => {       // → [{at, v} | null], in the keys' order
        if (!keys.length) return [];
        try {
            const qs = await tx('readonly', s => keys.map(k => s.get(k)));
            return qs.map(q => { try { return q.result ? { at: q.result.at, v: JSON.parse(q.result.v) } : null; } catch (e) { return null; } });
        } catch (e) { console.warn('[BtCache] read failed', e); return keys.map(() => null); }
    };
    const put = async (k, v) => {           // → the time it was stored, or 0 when it could not be
        const at = Date.now();
        try { await tx('readwrite', s => s.put({ k, at, v: JSON.stringify(v) })); return at; }
        catch (e) { console.warn('[BtCache] write failed', e); return 0; }
    };
    const del = async (k) => { try { await tx('readwrite', s => s.delete(k)); } catch (e) { /* nothing to drop */ } };
    const stamp = (at) => { const d = new Date(at), p = (n) => String(n).padStart(2, '0');
        return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`; };
    // "2026-12-09 14:30", or "<oldest> → <newest>" when the results were made at different times
    const span = (ats) => { const a = ats.filter(Boolean).sort((x, y) => x - y); if (!a.length) return '';
        const lo = stamp(a[0]), hi = stamp(a[a.length - 1]); return lo === hi ? lo : `${lo} → ${hi}`; };
    return { getMany, get: async (k) => (await getMany([k]))[0], put, del, stamp, span };
})();

(function () {
    'use strict';

    const btn = document.getElementById('btCombinedBtn');       // absent on /algo, which loads this file for BtGroupCombined alone

    const $ = (id) => document.getElementById(id);
    const val = (id, d) => { const el = $(id); return el && el.value !== '' ? el.value : d; };
    const num = (id, d) => { const v = parseFloat(val(id, NaN)); return Number.isFinite(v) ? v : d; };
    const chk = (id, d) => { const el = $(id); return el ? el.checked : d; };
    const lots = () => Math.max(1, parseInt(val('pcLots', 1), 10) || 1);

    // Fields every Simple Trader form shares, read off its own id prefix.
    function common(p, o) {
        return {
            premium: num(p + 'Premium', o.premium),
            price_options: chk(p + 'PriceOptions', true),
            direction: o.direction,
            sl_pct: num(p + 'SlPct', 0), tsl_x: num(p + 'TslX', 0), tsl_y: num(p + 'TslY', 0),
            entry_start: val(p + 'EntryStart', o.entryStart || '09:15'),
            entry_end: val(p + 'EntryEnd', '15:14'),
            exit_cutoff: val(p + 'ExitCutoff', '15:14'),
            max_trades_per_day: parseInt(val(p + 'MaxTrades', 5), 10),
            lots: lots(), lot_value: o.lot,
            compounding: chk(p + 'Compound', false),
            start_capital: num(p + 'Capital', 25000), per_lot: num(p + 'PerLot', 0),
        };
    }

    // One entry per Simple Trader strategy — keep in step with the strategy dropdown's 🎓 options.
    const IDX_LOT = { NIFTY: 65, BANKNIFTY: 30, SENSEX: 20, ...globalThis.INDEX_LOTS };      // today's lots, from the page
    const SIMPLE_DEFS = [
        { id: 'simpler_trader', name: '1. BB PP ST RSI WR', ep: 'st-bb-rsi', symbol: 'NIFTY', interval: '3minute', lot: 65, side: 'CE',
          // Quantman's run, fixed here exactly as applySimplerTraderPreset() sets the form.
          build: () => ({
              premium: 250, price_options: chk('sbrPriceOptions', true), direction: 'long', htf: 'off',
              use_rsi: true, use_bb: true, use_st: true, use_pivot: true, use_wr: true, require_green: false,
              rsi_level: 70, rsi_lower: 30, rsi_period: 14, st_period: 10, st_mult: 2,
              bb_period: 15, bb_mult: 3, bb_offset: 0, wr_period: 14, wr_level: -30,
              sl_pct: 13, tsl_x: 15, tsl_y: 10,
              entry_start: '09:15', entry_end: '15:14', exit_cutoff: '15:14', max_trades_per_day: 1,
              lots: lots(), lot_value: 65, compounding: false, start_capital: 25000, per_lot: 0,
          }) },
        { id: 'st_ema_rsi_cci', name: '2. ST EMA RSI CCI WR CPR BB', ep: 'st-ema-rsi-cci', symbol: 'NIFTY', interval: '3minute', lot: 65, side: 'PE',
          build: () => ({
              ...common('sec', { premium: 250, direction: val('secDirection', 'short'), lot: 65 }),
              st_period: num('secStLen', 10), st_mult: num('secStFactor', 2), ema_period: num('secEmaLen', 200),
              rsi_period: num('secRsiLen', 20), rsi_entry: num('secRsiEntry', 30), rsi_exit: num('secRsiExit', 45),
              cci_period: num('secCciLen', 20), cci_level: num('secCciLevel', -200),
              wr_period: num('secWrLen', 14), wr_level: num('secWrLevel', -85),
              bb_period: num('secBbLen', 20), bb_mult: num('secBbMult', 2),
              cpr_narrow: num('secCprNarrow', 0.2), use_cpr_narrow: chk('secUseCprNarrow', true),
          }) },
        { id: 'st_rsi_pp_bb', name: '3. ST RSI PP BB', ep: 'st-rsi-pp-bb', symbol: 'NIFTY', interval: '3minute', lot: 65, side: 'CE',
          build: () => ({
              ...common('srp', { premium: 250, direction: 'long', entryStart: '09:31', lot: 65 }),
              st_period: num('srpStLen', 10), st_mult: num('srpStFactor', 2.3),
              rsi_period: num('srpRsiLen', 14), rsi_level: num('srpRsiLevel', 70),
              bb_period: num('srpBbLen', 15), bb_mult: num('srpBbMult', 3),
          }) },
        { id: 'st_rsi_pp_bb_fut', name: '4. ST RSI PP BB Fut', ep: 'st-rsi-pp-bb-fut', symbol: 'NIFTY', interval: '5minute', lot: 65, side: 'CE',
          build: () => ({
              ...common('srf', { premium: 250, direction: 'long', lot: 65 }),
              require_green: chk('srfGreen', true),
              st_period: num('srfStLen', 10), st_mult: num('srfStFactor', 1.8),
              rsi_period: num('srfRsiLen', 20), rsi_level: num('srfRsiLevel', 68),
              bb_period: num('srfBbLen', 20), bb_mult: num('srfBbMult', 3.3),
          }) },
        { id: 'st_rsi_cci_wr_pp_bb_fut', name: '5. ST RSI CCI WR PP BB Fut', ep: 'st-rsi-cci-wr-pp-bb-fut', symbol: 'NIFTY', interval: '3minute', lot: 65, side: 'CE',
          build: () => ({
              ...common('scw', { premium: 250, direction: 'long', lot: 65 }),
              st_period: num('scwStLen', 10), st_mult: num('scwStFactor', 2),
              rsi_period: num('scwRsiLen', 14), rsi_level: num('scwRsiLevel', 78),
              cci_period: num('scwCciLen', 20), cci_level: num('scwCciLevel', 280),
              wr_period: num('scwWrLen', 14), wr_level: num('scwWrLevel', -15),
              bb_period: num('scwBbLen', 20), bb_mult: num('scwBbMult', 3),
          }) },
        { id: 'st_rsi_cpr_bb_sx', name: '6. ST RSI CPR BB Sensex', ep: 'st-rsi-cpr-bb-sx', symbol: 'SENSEX', interval: '5minute', lot: IDX_LOT.SENSEX, side: 'CE', minStart: '2023-10-24',
          build: () => ({
              ...common('scx', { premium: 500, direction: 'long', lot: IDX_LOT.SENSEX }),
              st_period: num('scxStLen', 10), st_mult: num('scxStFactor', 1.5),
              rsi_period: num('scxRsiLen', 14), rsi_level: num('scxRsiLevel', 70),
              bb_period: num('scxBbLen', 20), bb_mult: num('scxBbMult', 2.5),
              cpr_wide: num('scxCprWide', 0.35),
          }) },
        { id: 'st_rsi_cpr_bb_wr_sx', name: '7. ST RSI CPR BB WR SX2', ep: 'st-rsi-cpr-bb-wr-sx', symbol: 'SENSEX', interval: '5minute', lot: IDX_LOT.SENSEX, side: 'CE', minStart: '2023-10-24',
          build: () => ({
              ...common('swx', { premium: 500, direction: 'long', lot: IDX_LOT.SENSEX }),
              st_period: num('swxStLen', 10), st_mult: num('swxStFactor', 1.5),
              rsi_period: num('swxRsiLen', 14), rsi_level: num('swxRsiLevel', 68), rsi_cap: num('swxRsiCap', 80),
              wr_period: num('swxWrLen', 14), wr_level: num('swxWrLevel', -10),
              bb_period: num('swxBbLen', 20), bb_mult: num('swxBbMult', 2.5),
              cpr_narrow: num('swxCprNarrow', 0.2),
          }) },
    ];
    // Simple Trader 1-7 were live specs 1-7 until 2026-12-31; their copies on 🏆 / ⭐ are (🚀 Deploy maps a ⚡ Optimize set's rows to /algo through `live`).
    SIMPLE_DEFS.forEach((d, i) => { d.live = { spec: i + 1 }; });
    window.BtSimpleDefs = SIMPLE_DEFS;      // 🔎 All Best Params builds its Simple Trader sweeps on these payloads
    // One entry per 🧲 ST Touch Break row — the same list (and serial) as the strategy dropdown and /algo's sub-tabs.
    // The payload is what stbApplyRow() + the BACKTEST button send for that row; only OPT P&L and Lots are the page's.
    const stbDef = (t, i) => {
      const sx = t.symbol === 'SENSEX', lot = IDX_LOT[t.symbol] || 65;
      return {
        id: 'stb_' + t.n, name: `${t.serial || i + 1}. ${t.tab}`, ep: 'st-touch-break', symbol: t.symbol || 'NIFTY', live: { spec: t.n },
        interval: t.timeframe, lot, side: t.direction === 'short' ? 'PE' : 'CE', ...(sx ? { minStart: '2023-10-24' } : {}),
        build: () => ({
            direction: t.direction, modes: t.modes, stop_mode: t.stop_mode, outside_bar: t.outside_bar,
            st_period: t.st_period, st_mult: t.st_mult, touch_tol_pct: t.touch_tol_pct,
            min_wick_pct: t.min_wick_pct, min_body_pct: t.min_body_pct,
            entry_start: t.entry_start, entry_end: t.entry_end, exit_cutoff: t.exit_cutoff,
            max_trades_per_day: t.max_trades_per_day,
            vwap_side: !!t.vwap_side, breakeven_rr: t.breakeven_rr || 0, lock_to_rr: t.lock_to_rr || 0,
            premium: t.premium || 250, price_options: chk('stbPriceOptions', true), sl_pct: t.sl_pct || 0, tsl_x: 0, tsl_y: 0,
            lots: lots(), lot_value: lot, compounding: false, start_capital: 25000, per_lot: 0,
        }),
      };
    };
    const STB_DEFS = (window.MINE_LIVE_TABS || []).map(stbDef);

    const SENSEX_OPTIONS_FROM = '27 May 2024';
    const COLORS = ['#2563eb', '#dc2626', '#16a34a', '#d97706', '#7c3aed', '#0891b2', '#db2777', '#65a30d', '#ea580c', '#4f46e5', '#0d9488', '#be123c'];

    // cfg: { prefix (element ids), defs, title, subtitle, csvName, basis ('gross'|'net'), from (default From date) }
    // /algo's (2026-12-10): selected = ids ticked at first (default all) · picks = () => [{label, title, ids}] quick ticks
    // above the chips · about = (ticked defs) => html under them · hide = header buttons left out ('Best', 'CapBtn', 'Rbi')
    // · deploy false = no 🚀 in ⚡ Optimize · top = (el, ctx) => void draws the popup's own panel above everything, in place of the
    // chips (algo_capital.js); ctx: paintTop below. A def may carry sizes = [lots at each account] (its 1-lot run is booked at them) or adapt(trade) => trade | null (null = not counted), native
    // (its trades are option trades whatever the answer says) and warnOf(answer) => a data note.
    // /backtest's 🧩 Combined — CPR Stack (backtest_saved_combined.js): def.redoOf(answer) true = run again when cfg.redoNow(state)
    // says so (a run that found no option candles for some trades) · optGroups = [{label, ids}]: ⚡ Optimize searches each on its
    // own, one tab each, the last shown first · optRows(trades, all) => the trades Optimize counts, null = leave the row out (optSkip
    // says why) · dropUnticked = a run skips rows unticked since it began.
    // targets: { cap, net[, ret] }, a box each (ret: Return a year · last 3 yrs, in times the capital): 🎯 sets that need no more capital than that and earn at least that much (BtTargets), listed first and
    // ticked. Such a set may skip a trade while N are open: ticking it sets the report's Max open, which 💰 Capital then reads too. rulesKey: that rule is this popup's own.
    // optScore: ⚡ Optimize lists ⭐ Best score high up; optSix: 🏅 Best on all six (BtSixPoints) comes first and is ticked; capSlip: the
    // capital's drawdown buffer counts the Slippage ₹ too, as the Max drawdown card does (all three: backtest_simple_combined.js).
    // optGroupOf(def) => a key or null (backtest_simple_combined.js): a set ⚡ Optimize finds never holds two rows of one key.
    function groupCombined(cfg) {
    const P = cfg.prefix, DEFS = cfg.defs;
    DEFS.forEach((d, i) => { d.color = d.color || COLORS[i % COLORS.length]; });

    // id → {status:'idle'|'running'|'done'|'error', trades, msg, progress, warning, unpriced}
    const state = {};
    DEFS.forEach(d => { state[d.id] = { status: 'idle', trades: [] }; });
    const selected = new Set(cfg.selected || DEFS.map(d => d.id));
    let running = false, cancelled = false, queued = new Set(), through = 0;         // queued: the rows of the run in progress (or the last), through: how many are over
    // Simple Trader: Quantman books gross (before brokerage), so Gross is its default for comparing with it.
    let basis = cfg.basis || 'gross';
    const esc = (s) => String(s == null ? '' : s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
    let modal = null, report = null;
    // fetchRows (the Best Params popup's ⚖ vs Live rows) runs rows on ITS dates; the date boxes follow them.
    let rangeOverride = null, progressHook = null;

    const todayIso = () => { const d = new Date(); return d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0'); };

    // ₹ of slippage on one trade: cfg.slip(row)'s own figure, else the Slippage box's (each account's own trade slips)
    const slipOf = (def, r) => { const own = cfg.slip && cfg.slip(r); return own != null ? own : window.BtSlip() * (def.sizes ? def.sizes.length : 1); };
    // ── Normalise one server trade into the combined book's row ──────────────────────────────
    function norm(def, t) {
        const lot = def.lot || Number(t.lot_size) || 1, lv = lot * (t.lots || lots());       // no def.lot: each stock's own, off its trades
        let gross = t.gross_pnl_rupees != null ? Number(t.gross_pnl_rupees) : Number(t.pnl || 0) * lv;
        let net = t.pnl_rupees != null ? Number(t.pnl_rupees) : gross;
        let n = t.lots || lots();
        if (def.sizes) {        // 💰 Capital: the run is 1 lot; booked at the lots of every account it trades at, each paying its own brokerage
            const one = gross / n;
            n = def.sizes.reduce((a, x) => a + x, 0);
            gross = one * n; net = gross - def.sizes.reduce((a, x) => a + window.BtBrokerage(x), 0);
        }
        const row = {
            sid: def.id, sname: def.name, color: def.color, symbol: def.symbol,
            side: t.option_type || def.side || (t.side === 'SELL' || t.direction === 'SELL' ? 'PE' : 'CE'),
            strike: t.strike, entry: String(t.entry_time || ''), exit: String(t.exit_time || ''),
            ep: t.entry_premium, xp: t.exit_premium, lots: n, prem: t.entry_premium, lotSize: lot,
            gross, brok: gross - net, nb: net, slip: 0, net: 0, reason: t.exit_reason || '', est: !!t.est,      // est: the option prices are the popup's estimate (def.adapt)
        };
        row.slip = slipOf(def, row); row.net = (basis === 'gross' ? gross : net) - row.slip;
        return row;
    }

    function applyBasis() {
        DEFS.forEach(d => { state[d.id].trades.forEach(r => { r.slip = slipOf(d, r); r.net = (basis === 'gross' ? r.gross : r.nb) - r.slip; }); });
    }

    function book() {
        applyBasis();
        const rows = [];
        DEFS.forEach(d => { if (selected.has(d.id)) state[d.id].trades.forEach(r => rows.push(r)); });
        rows.sort((a, b) => a.entry.localeCompare(b.entry) || a.sid.localeCompare(b.sid));
        return rows;
    }

    // A row may arrive already run (🔎 All Find Best Params: the trades its board priced on the option): `preset` =
    // server-shaped trades over cfg.from → cfg.to. It counts as done for those dates, so ⚡ Optimize and the report read
    // it at once; Run on the same dates (every ticked row already done) BACKTESTs all of them again for real.
    DEFS.forEach(d => {
        if (!Array.isArray(d.preset)) return;
        const st = state[d.id];
        st.trades = d.preset.filter(t => t.pnl != null).map(t => norm(d, t));
        st.excluded = []; st.warning = d.presetNote || ''; st.unpriced = false;
        st.from = cfg.from; st.range = (cfg.from || '') + '|' + (cfg.to || todayIso()) + (window.BtDelay.has(d.ep) && window.BtDelay.secs() ? '|d' + window.BtDelay.secs() : '');
        st.status = 'done'; st.src = 'board'; st.at = d.presetAt || 0;
    });

    // ── cfg.cache (🔎 All Find Best Params): each row's BACKTEST is kept in BtCache on its endpoint + full payload, so a
    // row already backtested on these dates and numbers is read back instead of run; Recalculate runs and overwrites.
    const rangeKey = (from, to) => from + '|' + to + (DEFS.some(d => window.BtDelay.has(d.ep)) && window.BtDelay.secs() ? '|d' + window.BtDelay.secs() : '');      // what a finished row ran on
    const payloadOf = (def, from, to) => ({ symbol: def.symbol, interval: def.interval,
        start_date: def.minStart && from < def.minStart ? def.minStart : from, end_date: to, ...def.build(), ...window.BtDelay.of(def.ep) });
    const cacheKey = (def, from, to) => `bt|v1|${def.ep}|${JSON.stringify(payloadOf(def, from, to))}`;
    const TRADE_KEYS = ['entry_time', 'exit_time', 'option_type', 'side', 'direction', 'strike', 'entry_premium', 'exit_premium',
                        'lots', 'lot_size', 'exit_reason', 'gross_pnl_rupees', 'pnl_rupees', 'pnl', 'est'];       // what norm() reads
    const slim = (t) => { const o = {}; TRADE_KEYS.forEach(k => { if (t[k] != null) o[k] = t[k]; }); return o; };
    // cfg.slip(row) => ₹ is that trade's own slippage in place of the Slippage box (null = the box; cfg.slipKey names the rule in use).
    // cfg.keep(row) => false leaves a trade out of every figure, table and search; `all` still holds it, for refilter().
    const kept = (all) => ({ all, trades: cfg.keep ? all.filter(cfg.keep) : all });
    function refilter() {           // cfg.keep or cfg.slip answers differently now: the last search was on other trades, so it goes
        DEFS.forEach(d => { if (state[d.id].all) Object.assign(state[d.id], kept(state[d.id].all)); });
        applyBasis();
        optSets = []; optFront = []; optTop = []; optScale = null; optPick = null; bestNote = '';
        allRound = { rows: [], all: true, pool: 0 }; six = { rows: [], pool: 0 }; aimed = null;
        if (modal) { report.resetPage(); paintStatus(); paintResults(); paintOpt(); }
    }
    function fill(def, r, from, to, at) {
        Object.assign(state[def.id], {
            status: 'done', src: 'run', at, msg: '', progress: null, ...kept(r.trades.map(t => norm(def, t))),
            excluded: r.excluded.map(t => ({ ...t, strategy: def.name, color: def.color })),
            warning: r.warning, unpriced: r.unpriced, redo: !!r.redo, from: r.from, range: rangeKey(from, to),
        });
    }
    const again = (d) => !!(state[d.id].redo && cfg.redoNow && cfg.redoNow(state[d.id]));
    const isRun = (d, key) => { const s = state[d.id]; return s.status === 'done' && s.src === 'run' && s.range === key && !again(d); };
    async function hydrate(defs, from, to) {
        const want = defs.filter(d => !isRun(d, rangeKey(from, to)));
        const got = await window.BtCache.getMany(want.map(d => cacheKey(d, from, to)));
        want.forEach((d, i) => { if (got[i]) fill(d, got[i].v, from, to, got[i].at); });
    }

    // ── Running ─────────────────────────────────────────────────────────────────────────────
    async function runOne(def, from, to) {
        const st = state[def.id], prev = { ...st };
        st.status = 'running'; st.trades = []; st.msg = ''; st.progress = null; st.warning = ''; st.excluded = [];
        paintStatus();
        const payload = payloadOf(def, from, to), key = cfg.cache ? cacheKey(def, from, to) : '';
        try {
            const res = await fetch('/api/backtest/' + def.ep, {
                method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) });
            let data = await res.json();
            if (data.success && data.task_id) {
                let wait = cfg.poll || 2000;        // cfg.poll: a first wait for runs that take under a second, doubling up to 2 s
                while (!cancelled) {
                    await new Promise(r => setTimeout(r, wait)); wait = Math.min(2000, wait * 2);
                    const p = await (await fetch('/api/backtest/' + (def.statusEp || 'st-bb-rsi/status') + '/' + data.task_id)).json();
                    if (p.status === 'running') {
                        st.progress = p.progress || null; paintStatus();
                        if (progressHook) progressHook(def, st.progress);
                        continue;
                    }
                    data = p; break;
                }
                if (cancelled) {        // a stopped re-run keeps what the row had
                    if (cfg.cache && prev.status === 'done') Object.assign(st, prev); else st.status = 'idle';
                    return;
                }
            }
            if (!data.success) throw new Error(data.error || 'Backtest failed');
            const r = {
                trades: (data.trades || []).filter(t => t.pnl != null).map(t => def.adapt ? def.adapt(t) : t).filter(Boolean).map(t => cfg.cache ? slim(t) : t),
                // 📅 trades the RBI-day windows left out of this strategy's backtest (Backtest/event_blackout_filter.py)
                excluded: data.event_excluded || [], warning: data.warning || (def.warnOf && def.warnOf(data)) || '', from: payload.start_date,
                ...(def.redoOf && def.redoOf(data) ? { redo: true } : {}),
                unpriced: !(def.native || data.option || (data.summary && data.summary.pnl_basis === 'option')),
            };
            fill(def, r, from, to, Date.now());
            // A run with no option premiums (no ICICI login…) is shown but not kept: the next one may price it.
            if (cfg.cache && !r.unpriced) await window.BtCache.put(key, r);
        } catch (e) {
            const msg = e.message || String(e);
            if (cfg.cache && prev.status === 'done' && prev.range === rangeKey(from, to)) {
                Object.assign(st, prev, { warning: `re-run failed (${msg}) — showing the result from ${window.BtCache.stamp(prev.at)}` });
            } else { st.status = 'error'; st.msg = msg; }
        }
        paintStatus(); if (cfg.cache || cfg.loading) paintSoon(); else paintResults();
    }

    // Drawing ~100k merged trades takes over a second, so with hundreds of rows running (cfg.cache) the report is redrawn
    // at most once per ten times what the last draw took; runAll draws the finished one.
    let paintedAt = 0, paintCost = 0;
    function paintSoon() {
        const t = performance.now();
        if (t - paintedAt < paintCost * 10) return;
        paintResults();
        paintedAt = performance.now(); paintCost = paintedAt - t;
    }

    async function runAll(list, force) {
        if (running) return false;
        running = true; cancelled = false;
        if (window.BtRbi) window.BtRbi.quiet(true);
        const from = $(P + 'From').value || cfg.from || '2020-01-01', to = $(P + 'To').value || todayIso();
        $(P + 'Run').textContent = 'Stop'; $(P + 'Best').disabled = true;
        if (cfg.cache) $(P + 'Recalc').disabled = true;
        const key = rangeKey(from, to);
        let todo = list || DEFS.filter(d => selected.has(d.id));
        if (cfg.cache) {
            if (!force) {       // cached rows first, then only what is missing is run
                await hydrate(DEFS, from, to);
                todo = todo.filter(d => list ? !(state[d.id].status === 'done' && state[d.id].range === key && !again(d)) : !isRun(d, key));
                if (todo.length) { paintStatus(); paintResults(); }     // else the paint below is enough
            }
        } else if (!list && cfg.lazy) {
            const fresh = todo.filter(d => !(state[d.id].status === 'done' && state[d.id].range === key));
            if (fresh.length) todo = fresh;
        }
        queued = new Set(todo.map(d => d.id)); through = 0;
        for (const d of todo) {
            if (cancelled) break;
            if (cfg.dropUnticked && !selected.has(d.id)) { queued.delete(d.id); continue; }
            // the same strategy can be on several tabs (cfg.twins): what this run has just worked out for one is read back for the next
            if (cfg.twins && !force) await hydrate([d], from, to);
            if (!(cfg.twins && !force && isRun(d, key))) await runOne(d, from, to);
            else { paintStatus(); paintSoon(); }
            through++;
        }
        running = false;
        if (window.BtRbi) window.BtRbi.quiet(false);
        $(P + 'Run').textContent = cfg.cache ? cfg.runLabel : 'Run again'; $(P + 'Best').disabled = false;
        if (cfg.cache) { $(P + 'Recalc').disabled = false; paintResults(); }
        else if (cfg.loading || !book().length) paintResults();       // every one failed or was empty: do not leave "Running…" up
        paintStatus();
        return !cancelled;
    }

    // ⚡ Optimize: every strategy not yet run is run, then the Combined — Best Params search (BtCombSearch: the
    // combinations not beaten on net, drawdown, win % and positive months together) and a grid of the best 5 for each
    // pick — 🎯 Balanced, ⭐ Best score, 💰 Highest net, 🗓 Most months + (2026-12-07, the user: "display best of 5 for all
    // option"; 🛡 Lowest DD and 🏹 Highest win % dropped 2026-12-08 — single small rows, not sets). The 🎯 Balanced #1 is ticked; Tick these ticks another.
    let bestNote = '', optFront = [], notesOpen = false;
    // The last search's Balance scale, for the 💰 panel's card: good only for the dates, P&L basis and slippage it ran on.
    let optScale = null;
    const optStamp = () => [$(P + 'From').value, $(P + 'To').value, basis, window.BtSlip(), cfg.slipKey ? cfg.slipKey() : ''].join('|');
    const ticksAre = (c) => (!cfg.targets || (c.maxOpen || 0) === report.maxOpen()) && c.list.length === selected.size && c.list.every(d => selected.has(d.id));
    function balanceNow(s) {
        if (!optScale || !optFront.length || optScale.at !== optStamp()) return null;
        const hit = optFront.find(ticksAre);
        return { bal: hit ? hit.bal : optScale.of(s, true), of: optFront.length, listed: !!hit };
    }
    // cfg.minReturn (🔎 All Find Best Params only; 2026-12-10, the user: "Return a year should be more than 2.5"): the Min
    // return a year box. Every set ⚡ Optimize lists must earn that many times its Capital ₹ a year (Avg return a year);
    // when none does, only the highest-return sets are listed, and the note says so. 0 = no minimum.
    // cfg.bestReturn (🧩 Combined — CPR Stack; 2026-12-16, the user: "Highest percentage of Net profit a year"): no minimum, but a
    // search of its own that grows sets on that return alone, listed as the 📈 Highest return a year pick (retTop).
    const MINRET_KEY = 'bt_all_bestparams_minret_v1';
    let optRet = 0, optTop = [];            // the last search's minimum, and its highest-return sets
    const minRetNow = () => { if (!cfg.minReturn) return 0; const v = parseFloat($(P + 'MinRet').value); return v > 0 ? v : 0; };
    const yrOf = (c) => { const r = window.BtYearReturn(c.net, capOf(c), $(P + 'From').value, $(P + 'To').value); return r ? r.x : 0; };
    const retOk = (c) => !optRet || yrOf(c) >= optRet - 1e-6;
    // the best 5 of a pick; under a minimum, each one's return is checked on the very Capital ₹ shown
    const best5 = (list, cmp) => { const out = []; for (const c of [...list].sort(cmp)) { if (retOk(c) && (optRet || !c.extra)) out.push(c); if (out.length === 5) break; } return out; };
    // cfg.optGroups: one finished search each; the shown one's figures are in the variables above (optShow).
    let optSets = [], optTab = 0, optPick = null;
    const optKeep = () => ({ optFront, optScale, optTop, optRet, allRound, capLists, capNeed, bestNote, optPick, cap: optPick ? capOf(optPick) : 0 });
    function optShow(i, tick) {
        optTab = i;
        ({ optFront, optScale, optTop, optRet, allRound, capLists, capNeed, bestNote, optPick } = optSets[i]);
        if (tick && optPick) { selected.clear(); optPick.list.forEach(d => selected.add(d.id)); if (cfg.targets) report.setRules(optPick.maxOpen || 0); }
        report.resetPage(); paintStatus(); paintResults(); paintOpt();
    }
    async function findBest() {
        const from = $(P + 'From').value || cfg.from || '2020-01-01', to = $(P + 'To').value || todayIso();
        const key = rangeKey(from, to);
        if (!(await runAll(DEFS.filter(d => !(state[d.id].status === 'done' && state[d.id].range === key))))) return;
        applyBasis();
        const groups = cfg.optGroups || [{ label: '', ids: DEFS.map(d => d.id) }], found = [];
        optSets = [];
        $(P + 'Best').disabled = true;
        try { for (const g of groups) { await searchSets(g, from, to, key); found.push(optKeep()); } }
        finally { $(P + 'Best').disabled = false; }
        optSets = found; optTab = found.length - 1;
        optShow(optTab, true);
        if (cfg.optGroups) $(P + 'Opt').scrollIntoView({ behavior: 'smooth', block: 'start' });
        if (cfg.onOptimize) cfg.onOptimize();
    }
    async function searchSets(group, from, to, key) {
        const inG = new Set(group.ids), ran = DEFS.filter(d => inG.has(d.id) && state[d.id].status === 'done' && state[d.id].trades.length);
        const counted = new Map(ran.map(d => [d.id, cfg.optRows ? cfg.optRows(state[d.id].trades, state[d.id].all) : state[d.id].trades]));
        const done = ran.filter(d => counted.get(d.id)), skip = ran.length - done.length;
        const skipNote = skip ? ` ${skip} of ${ran.length} strategies not searched: ${cfg.optSkip}.` : '', tag = group.label ? `${group.label}: ` : '';
        const minRet = minRetNow(), yrs = minRet || cfg.bestReturn ? (window.BtYearReturn(1, 1, from, to) || { yrs: 0 }).yrs : 0;
        const withCost = (r) => [r.entry, Number(r.net) || 0, r.exit, (Number(r.prem) || 0) * Math.max(1, Number(r.lots) || 1) * (r.lotSize || 1)];
        const cand = done.map(d => ({ d, group: cfg.optGroupOf ? cfg.optGroupOf(d) ?? undefined : undefined, trades: counted.get(d.id).map(r => minRet ? withCost(r) : [r.entry, Number(r.net) || 0]) }))
            .filter(c => c.trades.reduce((a, x) => a + x[1], 0) > 0);
        const stamp = optStamp();
        optFront = []; optScale = null; optTop = []; optRet = minRet; capLists = cand.map(c => forCap(counted.get(c.d.id))); capNeed = null; six = { rows: [], pool: 0 }; aimed = null;
        allRound = { rows: [], all: true, pool: 0 }; optPick = null;
        if (!cand.length) { bestNote = `${tag}${done.length ? 'No strategy made a profit' : 'No strategy to search'} — nothing to combine.${skipNote}`; return; }
        // The search over hundreds of rows is slow, so its answer is kept too — on every candidate's every trade (a
        // hash), hence never stale: other trades, slippage or P&L basis are another key.
        let optKey = '', res = null, optAt = 0;
        if (cfg.cache) {
            let h1 = 0x811c9dc5, h2 = 5381;
            const eat = (s) => { for (let i = 0; i < s.length; i++) { const c = s.charCodeAt(i); h1 = Math.imul(h1 ^ c, 16777619); h2 = Math.imul(h2, 33) + c | 0; } };
            cand.forEach(c => { eat(c.d.id); if (c.group !== undefined) eat('g' + c.group); c.trades.forEach(x => eat(x[0] + '|' + x[1] + (minRet ? '|' + x[2] + '|' + x[3] : '') + ';')); });
            optKey = `opt|${minRet ? `v2|min${minRet}` : 'v1'}${cfg.capSlip ? '|capslip' : ''}|${key}|${cand.length}|${h1 >>> 0}|${h2 >>> 0}`;
            const hit = await window.BtCache.get(optKey);
            if (hit) { res = hit.v; optAt = hit.at; }
        }
        if (!res) res = await window.BtCombSearch(cand, { minWin: 0, minRet, yrs, onProgress: (k, of) => {
            $(P + 'Note').textContent = `⚡ ${tag}Searching ${cand.length} strategies… ${Math.round(k / of * 100)} %`;
        } });
        if (cfg.bestReturn && !minRet) res = { ...res, top: await retTop(cand.map(c => ({ trades: counted.get(c.d.id).map(withCost) })), yrs, key, tag) };
        const score = (c) => (c.dd > 0 ? c.net / c.dd : 1e9) * (c.wins / c.n * 100) / 50;
        const full = (c) => ({ ...c, list: c.idx.map(j => cand[j].d), win: c.wins / c.n * 100, sc: score(c) });
        const nFront = res.front.length, seen = new Set(res.front.map(c => c.idx.join()));
        // res.top (the highest returns met) holds the front's own best too, so only those sets' capital is worked out here
        const high = new Set((res.top || []).map(c => c.idx.join()));
        optFront = res.front.map(full).concat((res.top || []).filter(c => !seen.has(c.idx.join())).map(c => ({ ...full(c), extra: true })));
        optTop = minRet || cfg.bestReturn ? optFront.filter(c => high.has(c.idx.join())).sort((a, b) => yrOf(b) - yrOf(a)).slice(0, 5) : [];
        const met = !minRet || (nFront > 0 && optTop.length > 0 && yrOf(optTop[0]) >= minRet - 1e-6);
        const balOf = window.BtBalance(minRet ? optFront : optFront.slice(0, nFront));
        optFront.forEach(c => { c.bal = balOf(c, !minRet && c.extra); });
        optScale = { at: stamp, of: balOf };
        // Net of the last 3 years (entries inside BtLast3Years) — each row's, summed over the set.
        const w3 = window.BtLast3Years(from, to);
        const net3Of = cand.map(c => w3 ? c.trades.reduce((t, x) => String(x[0]).slice(0, 10) >= w3[0] && String(x[0]).slice(0, 10) <= w3[1] ? t + x[1] : t, 0) : 0);
        optFront.forEach(c => { c.net3 = c.idx.reduce((t, j) => t + net3Of[j], 0); });
        // A merged book's worst trade is the worst of its rows' worst trades.
        if (cfg.optRows) {          // how many of the set's trades have a real option price, not an estimate
            const realOf = cand.map(c => counted.get(c.d.id).filter(r => !r.est).length);
            optFront.forEach(c => { c.real = c.idx.reduce((t, j) => t + realOf[j], 0); });
        }
        const worstOf = cand.map(c => Math.min(...c.trades.map(x => x[1])));
        optFront.forEach(c => { c.worst = Math.min(...c.idx.map(j => worstOf[j])); });
        allRound = met ? pickAllRound(from, to) : { rows: [], all: true, pool: 0 };
        if (cfg.optSix) six = window.BtSixPoints(optFront.filter(c => !c.extra), capOf);
        if (cfg.targets) {
            // in book()'s order: of two trades starting in one minute with one place left, both must take the same one
            const inBook = cand.map((c, j) => j).sort((a, b) => cand[a].d.id.localeCompare(cand[b].d.id));
            const want = targetsNow(), k = `targets|v3|${want.cap}|${want.net}|${want.ret || 0}|${w3}|${optKey}`, hit = optKey && await window.BtCache.get(k);
            aimed = hit ? hit.v : await window.BtTargets(inBook.map(j => ({ trades: counted.get(cand[j].d.id).map(withCost) })), { ...want, last: w3, onProgress: (x) => {
                $(P + 'Note').textContent = `⚡ Searching sets up to ₹${want.cap.toLocaleString('en-IN')} of capital… ${Math.round(x * 100)} %`; } });
            if (optKey && !hit) await window.BtCache.put(k, aimed);
            aimed = { ...aimed, want, rows: aimed.rows.map(c => { const x = { ...full({ ...c, idx: c.idx.map(j => inBook[j]) }), extra: true }; x.net3 = c.net3; x.bal = balOf(x, true); return x; }) };
            optFront = optFront.concat(aimed.rows);
        }
        const slimC = (c) => ({ idx: c.idx, net: c.net, dd: c.dd, up: c.up, mo: c.mo, upPct: c.upPct, n: c.n, wins: c.wins, cap: c.cap });
        if (optKey && !optAt) await window.BtCache.put(optKey, { exhaustive: res.exhaustive, combos: res.combos, evals: res.evals,
            front: optFront.slice(0, nFront).map(slimC), top: minRet ? optFront.filter(c => high.has(c.idx.join())).map(slimC) : [] });
        const top = !met ? optTop[0] : aimed && aimed.met ? aimed.rows[0] : six.rows[0] ? six.rows[0] : cfg.optScore ? best5(optFront, (a, b) => b.sc - a.sc)[0] : allRound.rows[0] || best5(optFront, (a, b) => b.bal - a.bal)[0];
        optPick = top;
        bestNote = `⚡ ${tag}Optimize ${res.exhaustive ? `checked all ${res.combos.toLocaleString('en-IN')} combinations of`
                : `searched (beam) ${res.evals.toLocaleString('en-IN')} combinations of`} ${cand.length} profitable strategies`
            + ` (${done.length - cand.length} losing left out): ` + (met
                ? `${nFront} ${minRet ? `earning ${minRet}× or more a year ` : ''}are not beaten on net, drawdown, win % and positive months together. The best 5 of each pick are below; ticked: ${aimed && aimed.met ? '🎯 Your targets' : six.rows[0] ? '🏅 Best on all six' : cfg.optScore ? '⭐ Best score' : allRound.rows[0] ? '🏆 All-round' : '🎯 Balanced'}`
                : `NO set found earns ${minRet}× its capital a year — the highest is ${yrOf(optTop[0]).toFixed(2)}×. Only the 5 highest are below (lower Min return a year for the other picks); ticked: 📈 Highest return`)
            + ` #1 (${top.list.length} strateg${top.list.length > 1 ? 'ies' : 'y'}).`
            + skipNote + (optAt ? ` 💾 Search cached ${window.BtCache.stamp(optAt)}.` : '');
    }
    // The sets with the highest net a year ÷ capital: a minimum nothing can reach makes BtCombSearch climb on the return alone.
    async function retTop(rows, yrs, key, tag) {
        let k = '';
        if (cfg.cache) {
            let h1 = 0x811c9dc5, h2 = 5381;
            rows.forEach((r, j) => r.trades.forEach(x => { const s = j + '|' + x.join('|') + ';'; for (let i = 0; i < s.length; i++) { const c = s.charCodeAt(i); h1 = Math.imul(h1 ^ c, 16777619); h2 = Math.imul(h2, 33) + c | 0; } }));
            k = `optret|v2|${key}|${rows.length}|${h1 >>> 0}|${h2 >>> 0}`;
            const hit = await window.BtCache.get(k);
            if (hit) return hit.v;
        }
        const found = (await window.BtCombSearch(rows, { minWin: 0, minRet: 1e9, yrs, onProgress: (i, of) => {
            $(P + 'Note').textContent = `⚡ ${tag}Searching the highest return a year… ${Math.round(i / of * 100)} %`;
        } })).top;
        const top = await window.BtRetPolish(rows, yrs, found);
        if (k) await window.BtCache.put(k, top);
        return top;
    }
    let capLists = [], capNeed = null;      // the last search's candidates' trades; their capital reader, built when first asked
    const capOf = (c) => {
        if (c.cap === undefined) {
            if (!capNeed) capNeed = window.BtCapitalNeeder(capLists);
            c.cap = capNeed(c.idx);
        }
        return c.cap;
    };
    const forCap = (rows) => cfg.capSlip ? rows.map(r => ({ ...r, nb: r.nb - (r.slip || 0) })) : rows;
    let allRound = { rows: [], all: true, pool: 0 }, six = { rows: [], pool: 0 }, aimed = null;
    const targetsNow = () => Object.fromEntries(Object.keys(cfg.targets).map(k => [k, Math.max(0, parseFloat($(P + 'T' + k).value) || 0)]));
    const pickAllRound = (from, to) => window.BtAllRound(optFront.filter(c => !c.extra), capOf, c => { const r = window.BtYearReturn(c.net, capOf(c), from, to); return r ? r.x : 0; }, optRet);
    const BY_SCORE = ['⭐ Best score', 'net ÷ max DD × win % ÷ 50', (a, b) => b.sc - a.sc];
    const OPT_PICKS = [
        ['🎯 Balanced', 'net, drawdown, win % and months positive, each scaled 0-1 and averaged', (a, b) => b.bal - a.bal],
        ...(cfg.optScore ? [] : [BY_SCORE]),
        ['💰 Highest net', 'net ₹', (a, b) => b.net - a.net],
        ['🗓 Most months +', 'share of months positive, then score', (a, b) => (b.upPct || 0) - (a.upPct || 0) || b.sc - a.sc],
    ];
    // 📋 a set as text: each strategy's BACKTEST endpoint + full payload, with the trades / net it was searched on
    async function copySet(c) {
        const from = $(P + 'From').value, to = $(P + 'To').value;
        const text = JSON.stringify({ set: cfg.title, from, to, rows: c.list.length, trades: c.n, net: Math.round(c.net), dd: Math.round(c.dd), list: c.list.map(d => {
            const t = (state[d.id] || {}).trades || [];
            return { name: d.name, ep: d.ep, trades: t.length, net: Math.round(t.reduce((a, x) => a + x.net, 0)), payload: payloadOf(d, from, to) };
        }) });
        try { await navigator.clipboard.writeText(text); }
        catch (e) {             // no clipboard API off https / localhost
            const ta = document.createElement('textarea');
            ta.value = text; modal.appendChild(ta); ta.select();
            const ok = document.execCommand('copy'); ta.remove();
            if (!ok) { window.prompt('Copy this text:', text); return; }
        }
        window.showNotification?.(`Copied ${c.list.length} strategies' settings`, 'success');
    }
    function paintOpt() {
        const box = modal && $(P + 'Opt');
        if (!box) return;
        const inr0 = (v) => (v < 0 ? '−₹' : '₹') + Math.abs(Math.round(v)).toLocaleString('en-IN');
        const tabs = !cfg.optGroups || !optSets.length ? '' : `<div class="bc-optabs" role="tablist">${cfg.optGroups.map((g, i) => {
            const c = optSets[i].optPick;
            return `<button type="button" role="tab" aria-selected="${i === optTab}" class="${i === optTab ? 'on' : ''}" data-optab="${i}" title="Show the best ${esc(g.label)} sets and tick the first"><b>${esc(g.label)}</b>${
                c ? `<span>${c.list.length} strateg${c.list.length > 1 ? 'ies' : 'y'} · capital ${inr0(optSets[i].cap)}</span><span>net ${inr0(c.net)} · max DD ${inr0(c.dd)}</span>` : '<span>nothing to combine yet</span>'}</button>`;
        }).join('')}</div>`;
        if (!optFront.length) { box.innerHTML = tabs; return; }
        const same = ticksAre;
        const from = $(P + 'From').value, to = $(P + 'To').value;
        const yrCell = (c) => {
            const r = window.BtYearReturn(c.net, capOf(c), from, to);
            return r ? `<span title="${inr0(r.perYear)} a year (net ÷ ${r.yrs.toFixed(1)} yrs) ÷ capital ${inr0(capOf(c))}">${r.x.toFixed(2)}× · ${(r.x * 100).toFixed(0)} %</span>` : '–';
        };
        const w3 = window.BtLast3Years(from, to);
        const yr3Cell = (c) => {
            const r = w3 && window.BtYearReturn(c.net3 || 0, capOf(c), w3[0], w3[1]);
            return r ? `<span title="${inr0(c.net3 || 0)} net from ${w3[0]} to ${w3[1]} = ${inr0(r.perYear)} a year (÷ ${r.yrs.toFixed(1)} yrs) ÷ capital ${inr0(capOf(c))}">${r.x.toFixed(2)}× · ${(r.x * 100).toFixed(0)} %</span>` : '–';
        };
        const row = (c, i) => `<tr${same(c) ? ' style="font-weight:600;background:rgba(22,163,74,.08)"' : ''}>
            <td>#${i + 1}${same(c) ? ' ✔' : ''}</td>
            <td title="${esc(c.list.map(d => d.name).join('\n'))}" style="cursor:help">${c.list.length}${c.maxOpen ? ` · max ${c.maxOpen} open` : ''}</td>
            <td>${c.n}</td>${cfg.optRows ? `<td title="${c.real} of ${c.n} trades have a real option price; the others are estimated">${(c.real / c.n * 100).toFixed(0)} %</td>` : ''}<td>${c.win.toFixed(1)}</td><td class="bc-pos">${inr0(c.net)}</td><td class="bc-neg">${inr0(c.dd)}</td>
            <td class="bc-neg">${inr0(c.worst)}</td><td>${inr0(capOf(c))}</td><td>${yrCell(c)}</td><td>${yr3Cell(c)}</td><td>${c.dd > 0 ? (c.net / c.dd).toFixed(2) : '∞'}</td><td>${c.dd > 0 ? c.sc.toFixed(2) : '∞'}</td>
            <td title="${c.up} of ${c.mo} months">${c.mo ? `${c.up}/${c.mo} · ${(c.upPct || 0).toFixed(0)} %` : '–'}</td><td>${c.bal.toFixed(0)}</td>
            <td style="white-space:nowrap"><button type="button" class="bc-run" data-opt="${optFront.indexOf(c)}">Tick these</button>${window.StratBrokers && cfg.deploy !== false
                ? `<button type="button" class="bc-run bc-run-alt" style="margin-left:4px" data-deploy="${optFront.indexOf(c)}" title="Trade these strategies LIVE at a broker you pick (rows that are backtest-only are listed and skipped)">🚀 Deploy</button>` : ''}${cfg.cache
                ? `<button type="button" class="bc-run bc-run-alt" style="margin-left:4px" data-copyset="${optFront.indexOf(c)}" title="Copy every strategy of this set with its full BACKTEST settings, trades and net ₹, as text to paste">📋 Copy settings</button>` : ''}</td></tr>`;
        const pickRows = ([name, how, cmp]) => `<tr><td colspan="16" style="font-weight:700;padding-top:10px" title="${esc(how)}">${name}
                <span style="font-weight:400;opacity:.65">— best 5 by ${esc(how)}</span></td></tr>` + best5(optFront, cmp).map(row).join('');
        box.innerHTML = tabs + `<div class="bc-scroll" style="margin:0 0 10px"><table class="bc-tbl">
            <thead><tr><th></th><th title="How many strategies the set ticks — hover a count for their names">Rows</th><th>Trades</th>${cfg.optRows ? '<th title="Share of the trades with a real option price. The rest are estimated, so the lower this is the less sure the row">Real price</th>' : ''}<th>Win %</th><th>Net ₹</th><th>Max DD ₹</th><th title="The worst single trade of the set">Worst trade</th>
            <th title="💰 Total capital needed: the most premium open at once + the drawdown buffer (as 💰 Capital needed)">Capital ₹</th><th title="Net ÷ the years From → To = P&amp;L a year, ÷ Capital ₹ — as the 💰 panel's Avg return a year card">Avg return a year</th><th title="The same on the last 3 years only (as of today): net of the trades entered since then ÷ those years ÷ Capital ₹">Return a year · last 3 yrs</th><th>Net ÷ DD</th>
            <th title="Net ÷ max DD × win % ÷ 50">Score</th><th title="Months with a positive net, of the months the book traded in">Months +</th>
            <th title="Net, max DD, win % and months positive each scaled 0-1 across the combinations, averaged">Balance</th><th></th></tr></thead>
            <tbody>${aimed ? `<tr><td colspan="16" style="font-weight:700;padding-top:10px" title="Max N open: a new trade is skipped while N trades of the set are still open. Ticking the set puts N in the Max open box below.">🎯 Capital up to ${inr0(aimed.want.cap)}, net at least ${inr0(aimed.want.net)}${aimed.want.ret ? `, last 3 years at least ${aimed.want.ret}× a year` : ''}
                <span style="font-weight:400;opacity:.65">— ${!aimed.rows.length ? 'no set needs that little capital' : (aimed.met ? `best 5 that reach ${aimed.want.ret ? 'all three' : 'both'}, by Score` : aimed.want.ret ? 'NO set reaches all three: the closest found' : 'NO set reaches both: the highest net within that capital')}</span></td></tr>` + aimed.rows.map(row).join('') : ''}${six.rows.length ? `<tr><td colspan="16" style="font-weight:700;padding-top:10px" title="Sets earning at least 60 % of the highest net found, each point a rank among them, equal weight">🏅 Best on all six
                <span style="font-weight:400;opacity:.65">— best 5 of ${six.pool} sets: high net, low capital, fewer trades, high win %, low max DD, small worst trade, all counted equally</span></td></tr>` + six.rows.map(row).join('') : ''}${cfg.optScore ? pickRows(BY_SCORE) : ''}${allRound.rows.length ? `<tr><td colspan="16" style="font-weight:700;padding-top:10px" title="Every month positive first, then net ↑, capital ↓, max DD ↓, avg return a year ↑, worst trade ↓, win % ↑ and trades at or under the median — each a rank among the candidates, equal weight">🏆 All-round
                <span style="font-weight:400;opacity:.65">— best 5 of ${allRound.pool} set${allRound.pool > 1 ? 's' : ''} with ${allRound.all ? 'EVERY month positive'
                : 'the most months positive (none has every month positive)'}: high net, low capital, low DD, high return a year, small worst trade, high win %, fewer trades</span></td></tr>`
                + allRound.rows.map(row).join('') : ''}${optTop.length ? `<tr><td colspan="16" style="font-weight:700;padding-top:10px">📈 Highest return a year
                <span style="font-weight:400;opacity:.65">— best 5 by net a year ÷ Capital ₹${yrOf(optTop[0]) >= optRet - 1e-6 ? '' : ` (none reaches ${optRet}×)`}</span></td></tr>` + optTop.map(row).join('') : ''}${(optRet && !(optTop.length && yrOf(optTop[0]) >= optRet - 1e-6) ? [] : OPT_PICKS).map(pickRows).join('')}</tbody></table></div>`;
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
                <div class="bt-modal-title" title="${esc(cfg.subtitle)}">${esc(cfg.title)}</div>
              </div>
              <div class="bc-dates">
                <label>From <input type="date" id="${P}From"></label>
                <label>To <input type="date" id="${P}To"></label>
                <label>P&amp;L <select id="${P}Basis"><option value="gross"${basis === 'gross' ? ' selected' : ''}>Gross</option><option value="net"${basis === 'net' ? ' selected' : ''}>Net of brokerage</option></select></label>
                ${window.BtSlipBox(P + 'Slip')}
                ${DEFS.some(d => window.BtDelay.has(d.ep)) ? `<span class="bt-delay-tag" title="Buys and sells decided at a candle close are priced this many seconds later, as live orders go out. On the Backtest page: its Order Delay box; rows already run keep their figures until you press Run.">${window.BtDelay.text()}</span>` : ''}
                ${cfg.targets ? [['cap', 'Capital up to ₹', 'most capital a 🎯 set may need: the most premium open at once + the worst drawdown'], ['net', 'Net at least ₹', 'net a 🎯 set must earn over From → To'],
                    ['ret', 'Last 3 yrs at least ×', 'least Return a year · last 3 yrs of a 🎯 set, in times its capital: 2 = 200 % a year. 0 = no minimum']].filter(([k]) => k in cfg.targets)
                    .map(([k, l, t]) => `<label title="⚡ Optimize: the ${t}. Press ⚡ Optimize after changing it.">${l} <input type="number" id="${P}T${k}" min="0" step="${k === 'ret' ? 0.1 : 10000}" style="width:${k === 'ret' ? 56 : 96}px" value="${cfg.targets[k]}"></label>`).join('') : ''}
                ${cfg.minReturn ? `<label title="⚡ Optimize lists only sets whose Avg return a year (net a year ÷ Capital ₹) is at least this many times the capital: 2.5 = 250 % a year. 0 = no minimum. Press ⚡ Optimize after changing it.">Min return a year <input type="number" id="${P}MinRet" min="0" step="0.1" style="width:56px"> ×</label>` : ''}
                <button type="button" id="${P}Rbi" class="bc-run bc-run-alt" title="Trades of the ticked strategies left out because they entered inside an RBI policy window (from the open to 30 min after the statement) — as the live algos skip them">📅 RBI</button>
                <button type="button" id="${P}Best" class="bc-run" title="Run every strategy, then search the combinations and list the best 5 of each pick (balanced, score, net, months positive); the balanced best is ticked">⚡ Optimize</button>
                <button type="button" id="${P}CapBtn" class="bc-run bc-run-alt" title="The money needed to run the ticked strategies live: the most premium ever open at once, plus the combined book's worst drawdown — and why">💰 Capital needed</button>
                <button type="button" id="${P}Run" class="bc-run"${cfg.runTitle ? ` title="${esc(cfg.runTitle)}"` : ''}>${esc(cfg.runLabel || 'Run combined')}</button>
                ${cfg.cache ? `<button type="button" id="${P}Recalc" class="bc-run bc-run-alt rf-btn" title="BACKTEST every ticked row again, ignoring the cached results, and overwrite them — after new candles, changed RBI dates or an updated strategy">Recalculate</button>` : ''}
              </div>
              <button class="bt-modal-close" id="${P}Close" type="button">✕</button>
            </div>
            <div class="bt-modal-body bc-body">
              ${cfg.top ? `<div id="${P}Load" class="bc-load" role="status" style="display:none"></div><div id="${P}Top"></div>` : ''}
              ${cfg.picks ? `<div class="bc-picks" id="${P}Picks"></div>` : ''}
              <div class="bc-strats${cfg.compact ? ' bc-compact' : ''}" id="${P}Strats"></div>
              ${cfg.loading && !cfg.top ? `<div id="${P}Load" class="bc-load" role="status" style="display:none"></div>` : ''}
              ${cfg.about ? `<div id="${P}About" class="bc-about"></div>` : ''}
              ${cfg.cache ? `<div id="${P}Age" style="font-size:12px;opacity:.75;margin-bottom:6px"></div>` : ''}
              <div id="${P}Note" class="bc-note"></div>
              <div id="${P}Opt"></div>
              <div id="${P}Cap" class="bc-cap" style="display:none"></div>
              <div id="${P}Results"></div>
            </div>
          </div>`;
        document.body.appendChild(modal);
        $(P + 'From').value = rangeOverride ? rangeOverride[0] : (cfg.from || '2020-01-01');
        $(P + 'To').value = rangeOverride ? rangeOverride[1] : (cfg.to || todayIso());
        $(P + 'Close').addEventListener('click', close);
        if (cfg.targets) Object.keys(cfg.targets).forEach(k => $(P + 'T' + k).addEventListener('change', () => { cfg.targets[k] = targetsNow()[k]; if (cfg.onTargets) cfg.onTargets(cfg.targets); }));
        if (cfg.minReturn) {
            let v = null; try { v = localStorage.getItem(MINRET_KEY); } catch (e) { /* private mode */ }
            $(P + 'MinRet').value = v === null ? cfg.minReturn : v;
            $(P + 'MinRet').addEventListener('change', () => { try { localStorage.setItem(MINRET_KEY, String(minRetNow())); } catch (e) { /* private mode */ } });
        }
        report = window.BtCombinedReport({
            box: $(P + 'Results'), rows: book, basis: () => basis, csvName: cfg.csvName, rulesKey: cfg.rulesKey, maxOpen: cfg.maxOpen, onRules: cfg.targets ? (() => { paintCap(); paintOpt(); }) : cfg.maxOpen ? paintCap : undefined,
            groups: () => DEFS.filter(d => selected.has(d.id) && state[d.id].trades.length),
            meta: () => `${selected.size} of ${DEFS.length} strategies`,
            empty: () => cfg.empty ? cfg.empty() : running ? 'Running the strategies — results appear as each one finishes…'
                : DEFS.some(d => selected.has(d.id) && state[d.id].status === 'error') ? 'No trades to show — the message above says why.'
                : (DEFS.some(d => state[d.id].status === 'done') ? 'No trades for the selected strategies — tick rows that have run, or press Run combined.' : 'Pick strategies above and press Run combined.'),
        });
        $(P + 'Basis').addEventListener('change', (e) => { basis = e.target.value; applyBasis(); report.resetPage(); paintResults(); });
        window.BtSlipWire($(P + 'Slip'), () => { applyBasis(); report.resetPage(); paintResults(); });
        modal.addEventListener('click', (e) => { if (e.target === modal) close(); });
        document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && modal.style.display !== 'none') close(); });
        $(P + 'Run').addEventListener('click', () => {
            if (running) { cancelled = true; $(P + 'Run').textContent = 'Stopping…'; paintStatus(); return; }
            runAll();
        });
        if (cfg.cache) $(P + 'Recalc').addEventListener('click', () => {
            if (!selected.size) { window.showNotification?.('Tick at least one row first', 'warning'); return; }
            runAll(null, true);
        });
        $(P + 'Strats').addEventListener('change', (e) => {
            const grp = e.target.dataset && e.target.dataset.grp;
            const id = e.target.dataset && e.target.dataset.sid;
            const sym = e.target.dataset && e.target.dataset.sym;
            if (grp || sym) DEFS.filter(d => (!grp || d.group === grp) && (!sym || d.symbol === sym)).forEach(d => e.target.checked ? selected.add(d.id) : selected.delete(d.id));
            else if (!id) return;
            else e.target.checked ? selected.add(id) : selected.delete(id);
            bestNote = '';
            report.resetPage(); paintStatus(); paintResults(); paintOpt();
        });
        if (cfg.top) {
            $(P + 'Strats').style.display = 'none';
            ['From', 'To'].forEach(k => $(P + k).addEventListener('change', paintTop));
        }
        $(P + 'Best').addEventListener('click', cfg.optimize || findBest);       // cfg.optimize: the popup's own search (backtest_btst_combined.js)
        if (cfg.capital) $(P + 'CapBtn').style.display = 'none';
        (cfg.hide || []).forEach(k => { const el = $(P + k); (el.closest('label') || el).style.display = 'none'; });
        if (cfg.picks) $(P + 'Picks').addEventListener('click', (e) => {
            if (e.target.closest('[data-fold]')) { chipsOpen = !chipsOpen; paintStatus(); return; }
            const b = e.target.closest('[data-pick]'), p = b && cfg.picks()[+b.dataset.pick];
            if (p) tickOnly(p.ids);
        });
        $(P + 'Note').addEventListener('toggle', (e) => { if (e.target.classList.contains('bc-datanotes')) notesOpen = e.target.open; }, true);
        $(P + 'Opt').addEventListener('click', (e) => {
            const tab = e.target.closest('[data-optab]');
            if (tab) { optShow(+tab.dataset.optab, true); return; }
            const cpy = e.target.closest('[data-copyset]'), cc = cpy && optFront[+cpy.dataset.copyset];
            if (cc) { copySet(cc); return; }
            const dep = e.target.closest('[data-deploy]'), dc = dep && optFront[+dep.dataset.deploy];
            if (dc) {           // 🚀 Deploy: this set's rows → their live /algo strategies → one broker (strategy_brokers.js)
                window.StratBrokers.deploy(dc.list.map(d => ({ name: d.name, ...(d.live || {}) })),
                    `${cfg.title.replace(/^Combined — /, '')} · ${dc.list.length} rows · ${(dc.net < 0 ? '−₹' : '₹') + Math.abs(Math.round(dc.net)).toLocaleString('en-IN')}`);
                return;
            }
            const b = e.target.closest('[data-opt]'), c = b && optFront[+b.dataset.opt];
            if (!c) return;
            selected.clear(); c.list.forEach(d => selected.add(d.id));
            if (cfg.targets) report.setRules(c.maxOpen || 0);
            report.resetPage(); paintStatus(); paintResults(); paintOpt();
        });
        $(P + 'Rbi').addEventListener('click', () => window.BtRbi && window.BtRbi.show(rbiRows(), cfg.title));
        $(P + 'CapBtn').addEventListener('click', () => {
            capOpen = !capOpen;
            $(P + 'CapBtn').classList.toggle('on', capOpen);
            $(P + 'Cap').style.display = capOpen ? '' : 'none';
            paintCap();
        });
        paintStatus(); paintResults();
    }

    let opened = false, capOpen = !!cfg.capital, capMore = false, chipsOpen = false;      // cfg.capital: the 💰 panel is always there, with no button; cfg.picks: the chips are folded until asked for, so the figures come first
    function paintCap() {
        if (!capOpen || !modal) return;
        const list = DEFS.filter(d => selected.has(d.id) && state[d.id].trades.length), taken = cfg.targets || cfg.maxOpen ? new Set(report.rows()) : null;
        if (taken) list.sort((a, b) => a.id.localeCompare(b.id));       // book()'s order within one minute, so the drawdown is the report's
        if (cfg.capital) $(P + 'Cap').style.display = list.length ? '' : 'none';        // nothing to say until a row has run
        window.BtCombinedCapital($(P + 'Cap'), list
            .map(d => ({ name: d.name, color: d.color, rows: forCap(taken ? state[d.id].trades.filter(r => taken.has(r)) : state[d.id].trades) })), { from: $(P + 'From').value, to: $(P + 'To').value, balance: balanceNow, slip: cfg.capSlip && window.BtSlip() > 0 });
        if (!cfg.capital || !list.length) return;
        // always on show, so only its cards: the reasoning and the day table fold under one line, the book's figures stay in view
        const box = $(P + 'Cap'), cards = box.querySelector('.bc-cards'), more = document.createElement('details');
        more.open = capMore;
        more.innerHTML = '<summary style="cursor:pointer">How this is worked out, and trades a day</summary>';
        while (cards.nextSibling) more.appendChild(cards.nextSibling);
        more.addEventListener('toggle', () => { capMore = more.open; });
        box.appendChild(more);
    }
    function paintResults() { if (report) report.paint(); paintCap(); paintTop(); }
    function paintTop() {
        if (!cfg.top || !modal) return;
        const from = $(P + 'From').value || cfg.from, to = $(P + 'To').value || todayIso(), key = rangeKey(from, to);
        const ran = (id) => state[id].status === 'done' && state[id].range === key;      // run, and on the dates shown
        cfg.top($(P + 'Top'), {
            from, to, running, on: (id) => selected.has(id),
            status: (id) => state[id].status === 'done' && !ran(id) ? 'idle' : state[id].status,
            rows: (id) => ran(id) ? state[id].trades : [], all: (id) => ran(id) ? state[id].all || state[id].trades : [], since: (id) => state[id].from || from,
            unpriced: (id) => !!state[id].unpriced, msg: (id) => state[id].msg || '',
        });
    }

    function open() {
        if (!modal) build();
        modal.style.display = 'flex';
        document.body.style.overflow = 'hidden';
        // First open runs the combined book; afterwards the finished one is just shown. cfg.autoRun: the same, but rows a
        // Best Params popup has already fetched are kept and only the others run.
        if (cfg.autoRun) {
            if (!opened && !running) { opened = true; openOn([...selected]); }
        } else if (!cfg.lazy && !running && DEFS.every(d => state[d.id].status === 'idle')) runAll();
    }
    // Tick exactly these rows; what has run stays on their chips.
    function tickOnly(ids) {
        selected.clear(); ids.forEach(id => selected.add(id));
        bestNote = '';
        if (modal) { report.resetPage(); paintStatus(); paintResults(); paintOpt(); }
    }
    // /algo's Backtest button: open with these rows ticked and BACKTEST the ones not yet run on the dates shown. A run still
    // going on these rows (the popup was closed on it) carries on; one on others is stopped first.
    async function openOn(ids) {
        tickOnly(ids);
        if (!modal) build();
        modal.style.display = 'flex';
        document.body.style.overflow = 'hidden';
        if (running) {
            if (!cancelled && ids.every(id => queued.has(id) || state[id].status === 'done')) return;      // reopened mid-run: let it go on
            cancelled = true;
            while (running) await new Promise(r => setTimeout(r, 200));
        }
        const key = rangeKey($(P + 'From').value || cfg.from, $(P + 'To').value || todayIso());
        const todo = DEFS.filter(d => selected.has(d.id) && !(state[d.id].status === 'done' && state[d.id].range === key && !again(d)));
        if (!todo.length) return;
        const run = runAll(todo);
        paintResults();         // "Running the strategies…", not the last empty message
        await run;
    }
    const isOpen = () => !!modal && modal.style.display !== 'none';
    function close() {
        modal.style.display = 'none';
        document.body.style.overflow = '';
    }
    // Taken off the page once a run still going has stopped (runAll writes to its buttons as it ends).
    async function remove() {
        if (!modal) return;
        cancelled = true; close();
        while (running) await new Promise(r => setTimeout(r, 200));
        modal.remove();
    }

    // 📅 the ticked strategies' RBI-window trades, oldest first, and the header button's count
    function rbiRows() {
        const out = [];
        DEFS.forEach(d => { if (selected.has(d.id)) (state[d.id].excluded || []).forEach(t => out.push(t)); });
        return out.sort((a, b) => String(a.entry_time).localeCompare(String(b.entry_time)));
    }
    function rbiLabel() {
        const b = $(P + 'Rbi');
        if (!b) return;
        const ran = DEFS.some(d => selected.has(d.id) && state[d.id].status === 'done');
        b.textContent = ran ? `📅 RBI · ${rbiRows().length}` : '📅 RBI';
    }

    // cfg.loading: the spinner line of a run in progress — which strategy, how many are through, and its option pricing
    function paintLoading() {
        const el = $(P + 'Load'), rows = DEFS.filter(d => queued.has(d.id) && (!cfg.dropUnticked || selected.has(d.id) || state[d.id].status === 'done' || state[d.id].status === 'error'));
        el.style.display = running && rows.length ? '' : 'none';
        if (!running || !rows.length) return;
        const past = through;
        const now = rows.find(d => state[d.id].status === 'running'), pr = now && state[now.id].progress;
        const text = `<b>${cancelled ? 'Stopping…' : `Running backtests · ${past} of ${rows.length} finished`}</b>`
            + (now ? `<span>${esc(now.name)}${pr && pr.total ? ` — pricing ${pr.done} of ${pr.total}` : ''}</span>` : '');
        // the spinner element is kept, or it would jump back to its start on every repaint
        if (!el.firstChild) el.innerHTML = '<i class="bc-spin"></i><div class="bc-load-t"></div><div class="bc-load-bar"><i></i></div>';
        el.querySelector('.bc-load-t').innerHTML = text;
        el.querySelector('.bc-load-bar i').style.width = (past / rows.length * 100) + '%';
    }

    function paintStatus() {
        if (!modal) return;
        rbiLabel();
        paintTop();
        if (cfg.loading) paintLoading();
        if (cfg.cache) {
            const of = (src) => DEFS.filter(d => state[d.id].status === 'done' && state[d.id].src === src).map(d => state[d.id].at);
            const run = of('run'), board = of('board');
            $(P + 'Age').textContent = [run.length && `💾 ${run.length} row${run.length > 1 ? 's' : ''} BACKTESTed, cached ${window.BtCache.span(run)}`,
                board.length && `${board.length} on the trades their Find Best Params board priced, cached ${window.BtCache.span(board)}`].filter(Boolean).join(' · ');
        }
        const chip = d => {
            const s = state[d.id];
            let tag = '';
            if (s.status === 'running') tag = s.progress ? `pricing ${s.progress.done}/${s.progress.total}` : 'running…';
            else if (s.status === 'done') tag = s.trades.length + ' trades';
            else if (s.status === 'error') tag = 'failed';
            else tag = cfg.picks && !selected.has(d.id) ? 'not run' : 'waiting';
            // `d.chip` (🔎 All Best Params): a short label on the chip, the full name on hover
            const tip = d.chip ? d.name + (s.msg || s.warning ? ' — ' + (s.msg || s.warning) : '') : (s.msg || s.warning || d.symbol + ' ' + d.side);
            return `<label class="bc-chip ${s.status}" title="${esc(tip)}">
                <input type="checkbox" data-sid="${d.id}" ${selected.has(d.id) ? 'checked' : ''}>
                <i style="background:${d.color}"></i><b>${esc(d.chip || d.name)}</b><span>${esc(tag)}</span></label>`;
        };
        // One sub-section per index (NIFTY → BANKNIFTY → SENSEX, any other after), each with its own tick box (all /
        // none) and how many of its rows are ticked / run. The 🧩 All groups popup nests them under one section per
        // backtest group, which has its own tick box too.
        const SYM_ORDER = ['NIFTY', 'BANKNIFTY', 'SENSEX'];
        const symRank = s => { const i = SYM_ORDER.indexOf(s); return i < 0 ? SYM_ORDER.length : i; };
        const head = (ds, attrs, label, cls) => {
            const on = ds.filter(d => selected.has(d.id)).length;
            const done = ds.filter(d => state[d.id].status === 'done');
            const trades = done.reduce((a, d) => a + state[d.id].trades.length, 0);
            return `<label class="${cls}"><input type="checkbox" ${attrs} ${on === ds.length ? 'checked' : ''}${on && on < ds.length ? ' data-mixed="1"' : ''}>
                <b>${esc(label)}</b><span>${on} of ${ds.length} ticked · ${done.length} run${done.length ? ' · ' + trades + ' trades' : ''}</span></label>`;
        };
        const bySymbol = (ds, g) => [...new Set(ds.map(d => d.symbol))]
            .sort((a, b) => symRank(a) - symRank(b) || a.localeCompare(b))
            .map(sym => {
                const ss = ds.filter(d => d.symbol === sym);
                return `<div class="bc-sub${g == null ? ' bc-sub-top' : ''}">${head(ss, `${g == null ? '' : `data-grp="${esc(g)}" `}data-sym="${esc(sym)}"`, sym, 'bc-sub-h')}
                    <div class="bc-strats">${ss.map(chip).join('')}</div></div>`;
            }).join('');
        if (cfg.top) { /* its panel lists the rows */ }
        else if (!cfg.grouped) $(P + 'Strats').innerHTML = bySymbol(DEFS);
        else {
            const groups = [...new Set(DEFS.map(d => d.group))];
            $(P + 'Strats').innerHTML = groups.map(g => {
                const ds = DEFS.filter(d => d.group === g);
                return `<div class="bc-grp">${head(ds, `data-grp="${esc(g)}"`, g, 'bc-grp-h')}${bySymbol(ds, g)}</div>`;
            }).join('');
        }
        $(P + 'Strats').querySelectorAll('input[data-mixed]').forEach(el => { el.indeterminate = true; });
        if (cfg.picks) {
            const picks = cfg.picks();
            $(P + 'Picks').innerHTML = picks.map((p, i) => {
                const on = p.ids.length === selected.size && p.ids.every(id => selected.has(id));
                return `<button type="button" class="bc-pick${on ? ' on' : ''}" data-pick="${i}" title="${esc(p.title || '')}">${esc(p.label)}</button>`;
            }).join('') + (DEFS.length > 1 ? `<button type="button" class="bc-pick" data-fold title="Show or hide the strategies: tick any to merge them into the figures">`
                + `${chipsOpen ? '▾' : '▸'} Choose strategies · ${selected.size} of ${DEFS.length} ticked</button>` : '');
            $(P + 'Strats').style.display = chipsOpen || DEFS.length === 1 ? '' : 'none';
        }
        if (cfg.about) $(P + 'About').innerHTML = cfg.about(DEFS.filter(d => selected.has(d.id)));
        const notes = [], dataNotes = [];
        if (bestNote) notes.push(`<b>${esc(bestNote)}</b>`);
        DEFS.forEach(d => {
            const s = state[d.id];
            if (s.status === 'error') { if (!cfg.top) notes.push(`<b>${esc(d.name)}</b>: ${esc(s.msg)}`); }      // cfg.top says it itself
            else if (s.status === 'done' && s.unpriced) dataNotes.push(`<b>${esc(d.name)}</b>: option premiums unavailable — showing index points × lot value.`);
            else if (s.status === 'done' && s.warning) dataNotes.push(`<b>${esc(d.name)}</b>: ${esc(s.warning)}`);
        });
        // Each strategy's data note (signals with no option candles, the last day not loaded…) is one line per row — with
        // dozens of rows they filled the popup (2026-12-08, the user). Folded into one line; errors stay in view.
        if (dataNotes.length) notes.push(`<details class="bc-datanotes"${notesOpen ? ' open' : ''}><summary style="cursor:pointer">`
            + `ⓘ ${dataNotes.length} strateg${dataNotes.length > 1 ? 'ies have' : 'y has'} data notes (unpriced signals, last day not loaded…) — click to read</summary>`
            + `<div style="max-height:180px;overflow:auto;margin-top:4px">${dataNotes.join('<br>')}</div></details>`);
        // ICICI Breeze serves no SENSEX (BFO) option candles before this date, at any interval, so those
        // signals cannot be priced and are left out of the totals rather than guessed.
        const sx = DEFS.filter(d => d.symbol === 'SENSEX' && d.minStart && selected.has(d.id) && state[d.id].status === 'done');
        if (sx.length) {
            notes.unshift(`<span class="bc-warn">SENSEX trades before ${SENSEX_OPTIONS_FROM} are excluded: no option data exists for them `
                + `(the broker feed serves SENSEX option candles only from ${SENSEX_OPTIONS_FROM}). `
                + `${cfg.top ? `The ${sx.length} SENSEX strateg${sx.length > 1 ? 'ies' : 'y'}` : `${sx.length > 1 ? 'Strategies' : 'Strategy'} ${esc(sx.map(d => d.name.split('.')[0]).join(' and '))}`} therefore cover that date onwards only, so the combined totals are lower than a full-history run would be.</span>`);
        }
        $(P + 'Note').innerHTML = notes.join('<br>');
    }

    // ⚖ The Best Params popup's comparison: backtest the rows `pred` keeps on from → to (a row already run on those
    // dates is reused) and hand back their trades. onStatus(i, n, def, progress) while it runs.
    async function fetchRows(pred, from, to, onStatus) {
        if (running) throw new Error(`${cfg.title} is already running — let it finish or press Stop there first`);
        const defs = DEFS.filter(pred);
        running = true; cancelled = false; queued = new Set(defs.map(d => d.id)); through = 0;
        rangeOverride = [from, to];
        if (modal) { $(P + 'From').value = from; $(P + 'To').value = to; }
        const key = rangeKey(from, to);
        try {
            for (let i = 0; i < defs.length; i++) {
                const d = defs[i];
                through = i;
                if (state[d.id].status === 'done' && state[d.id].range === key) continue;
                if (onStatus) onStatus(i, defs.length, d, null);
                progressHook = (def, prog) => { if (onStatus) onStatus(i, defs.length, def, prog); };
                await runOne(d, from, to);
            }
        } finally { running = false; progressHook = null; paintStatus(); if (modal && cfg.loading) paintResults(); }
        return defs.map(d => ({ id: d.id, name: d.name, symbol: d.symbol, group: d.group, status: state[d.id].status,
                                msg: state[d.id].msg || '', from: state[d.id].from, rows: state[d.id].trades }));
    }

    return { open, openOn, tickOnly, isTicked: (id) => selected.has(id), forget: (ids) => ids.forEach(id => { state[id] = { status: 'idle', trades: [] }; }), refilter, remove, isOpen, fetchRows, run: () => runAll(), optimize: () => findBest(), busy: () => running };
    }
    window.BtGroupCombined = groupCombined;
    if (!btn) return;       // /algo's Backtest buttons (algo_backtest_popup.js): the rest is the Backtest page's own popups

    // This page's popups laid out as /algo's 🧪 Backtest one (2026-12-10, the user: "in all group also should be like Backtest
    // popup from algo"): they run on first opening, under the spinner line, the rows folded, 💰 always on show.
    const likeAlgo = (defs, of) => ({
        capital: true, loading: true, autoRun: true,
        picks: () => [{ label: of ? `All ${defs.length} of ${of}` : `All ${defs.length} strategies`, title: 'Tick every strategy', ids: defs.map(d => d.id) }],
    });

    const simple = groupCombined({
        ...likeAlgo(SIMPLE_DEFS, 'Simple Trader'), prefix: 'bc', defs: SIMPLE_DEFS, title: 'Combined — Simple Trader', basis: 'gross', from: '2020-01-01',
        subtitle: 'All selected strategies merged into one book. ₹ = premium points × lots × lot size, net of brokerage.',
        csvName: 'combined_simpler_trader.csv',
    });
    const stb = STB_DEFS.length ? groupCombined({
        ...likeAlgo(STB_DEFS, 'ST Touch Break'), prefix: 'bcs', defs: STB_DEFS, title: 'Combined — ST Touch Break', basis: 'net', from: '2026-11-01',
        subtitle: 'Every ticked ST Touch Break row merged into one book, each BACKTESTed with its own timeframe and numbers (NIFTY, premium ≈250, no premium stop). ₹ = premium points × lots × lot size.',
        csvName: 'combined_st_touch_break.csv',
    }) : null;

    // 🌀 Hull Suite ★ and 🟢 3 SuperTrend ★: their rows (window.BT_HS_ROWS / BT_TST_ROWS) are set by backtest.js on
    // DOMContentLoaded, after this file runs, so each popup is built on its first click. The payload is what picking the
    // row (hsApplyRow / tstApplyRow) + BACKTEST send; only OPT P&L and Lots are the page's.
    const hsDef = (t, i) => ({
        id: 'hs_' + t.n, name: `${i + 1}. Hull · ${t.tab}`, ep: 'hull-suite', symbol: t.symbol || 'NIFTY', interval: t.timeframe, lot: IDX_LOT[t.symbol] || 65,
        live: t.backtestOnly ? null : { kind: 'hs', symbol: 'NIFTY', tab: t.tab },
        side: t.direction === 'long' ? 'CE' : t.direction === 'short' ? 'PE' : null,
        build: () => ({
            premium: t.premium || 250, price_options: chk('hsPriceOptions', true), direction: t.direction,
            slow_len: t.slow_len, medium_len: t.medium_len, fast_len: t.fast_len, slope_bars: t.slope_bars,
            slow_slope: t.slow_slope, pullback_bars: t.pullback_bars, pullback_pct: t.pullback_pct, max_wait: t.max_wait,
            stop_mode: t.stop_mode, stop_buffer: t.stop_buffer, max_risk: t.max_risk, rr: t.rr, breakeven_rr: t.breakeven_rr,
            lock_to_rr: t.lock_to_rr || 0, trail_atr: t.trail_atr || 0, sl_pct: t.sl_pct || 0,
            prem_be_pct: t.prem_be_pct || 0, prem_lock_pct: t.prem_lock_pct || 0,
            prev_range: t.prev_range || 0, today_range: t.today_range || 0, vix_rise: t.vix_rise || 0,
            entry_start: t.entry_start, entry_end: t.entry_end, exit_cutoff: t.exit_cutoff,
            max_trades_per_day: t.max_trades_per_day,
            lots: lots(), lot_value: IDX_LOT[t.symbol] || 65, compounding: false, start_capital: 25000, per_lot: 25000,
        }),
    });
    const hsDefs = () => (window.BT_HS_ROWS || []).map(hsDef);
    // 3 SuperTrend's route takes `timeframe` and polls on its own status route. A row's index, timeframe and trend
    // filters default to SENSEX 5m, filters off (tstApplyRow's defaults); each index numbers its own rows. Lots from its box.
    const tstDefs = () => {
        const rows = window.BT_TST_ROWS || [];
        const sym = t => t.symbol || 'SENSEX';
        return rows.map(t => ({
        id: 'tst_' + t.n, name: `${sym(t)} ${rows.filter(r => sym(r) === sym(t)).indexOf(t) + 1}. ${t.tab}`,
        ep: 'triple-supertrend', statusEp: 'triple-supertrend/status', live: t.backtestOnly ? null : { kind: 'tst', symbol: sym(t), tab: t.tab },
        symbol: sym(t), interval: t.timeframe || '5minute', lot: IDX_LOT[sym(t)] || 65,
        side: t.direction === 'sell' ? 'PE' : t.direction === 'buy' ? 'CE' : null,
        build: () => ({
            timeframe: t.timeframe || '5minute', direction: t.direction, tol_pct: t.tol_pct, min_wick_pct: t.min_wick_pct,
            entry: 'break', gap: 'skip', buffer_pct: t.buffer_pct, break_days: t.break_days, color: t.color,
            confirm_days: t.confirm_days, rr: t.rr === 'none' ? null : t.rr,
            vwap_side: !!t.vwap_side, min_adx: t.min_adx || 0, square_off: t.square_off || '15:15',
            capital: 10000, max_open: 0, compound: false,
            lots: Math.max(1, parseInt(val('tstLots', 1), 10) || 1),
        }),
        }));
    };
    // 🎓 ALL Indicators ★ (window.BT_SAI_ROWS, set by backtest.js like the two above): the payload is what picking the row
    // (saiApplyRow) + BACKTEST send — the row's gates and numbers, the page's for what it does not set, ≈250 CE, premium SL
    // 15 % + trail 15 / 10 unless the row carries its own (the 2026-12-07 rows). All intraday (the 1-hour / 1-day rows were removed on 2026-12-07).
    const SAI_GATE = { st: 'ST', rsi: 'RSI', bb: 'BB', wr: '%R', cci: 'CCI', ema: 'EMA', pivot: 'PP' };
    const SAI_DFLT = { st_period: 10, st_mult: 2, bb_period: 20, bb_mult: 2, rsi_level: 60, wr_level: -30, cci_level: 100,
        cpr_narrow: 0.2, stop_mode: 'close', entry_start: '09:15', entry_end: '15:14', exit_cutoff: '15:14', max_trades_per_day: 5 };
    const saiDef = (t, i) => {
        const g = String(t.gates || '').split('+');
        const v = k => (t[k] ?? SAI_DFLT[k]);
        return {
            id: 'sai_' + t.n, name: `${i + 1}. ALL Ind · ${t.tab}`, ep: 'st-all-indicators', symbol: t.symbol || 'NIFTY',
            // a backtest-only row has no tab of its own, but a portfolio tab (🏆 All-round #1) may hold it: `own: false`
            live: { kind: 'sai', symbol: t.symbol || 'NIFTY', tab: t.tab, own: !t.backtestOnly },
            interval: t.timeframe, lot: IDX_LOT[t.symbol] || 65, side: 'CE',
            build: () => ({
                premium: t.premium || 250, price_options: true, direction: 'long',
                st_period: v('st_period'), st_mult: v('st_mult'), rsi_period: 14, rsi_level: v('rsi_level'), rsi_cap: 85,
                wr_period: 14, wr_level: v('wr_level'), bb_period: v('bb_period'), bb_mult: v('bb_mult'),
                cci_period: 20, cci_level: v('cci_level'), ema_period: 200,
                ...Object.fromEntries(Object.entries(SAI_GATE).map(([k, lbl]) => ['use_' + k, g.includes(lbl)])),
                cpr_narrow: g.includes('CPR') ? v('cpr_narrow') : 0, stop_mode: v('stop_mode'),
                sl_pct: t.sl_pct ?? 15, tsl_x: t.tsl_x ?? 15, tsl_y: t.tsl_y ?? 10,      // the row's own stop
                entry_start: v('entry_start'), entry_end: v('entry_end'), exit_cutoff: v('exit_cutoff'),
                max_trades_per_day: v('max_trades_per_day'),
                lots: lots(), lot_value: IDX_LOT[t.symbol] || 65, compounding: false, start_capital: 25000, per_lot: 0,
            }),
        };
    };
    const saiDefs = () => (window.BT_SAI_ROWS || []).map(saiDef);
    // A row with numbers of its own (📈 Highest return #1, window.PF_OWN): the def of its family built on those numbers.
    const ownDef = (r) => {
        const t = { ...r.t, lot: IDX_LOT[r.t.symbol] || 65 };
        const live = { kind: r.spec_kind, symbol: t.symbol, tab: t.tab, own: false };      // 🚀 Deploy finds it on its own tab
        if (r.kind === 'stb') return { ...stbDef(t, 0), live };
        if (r.kind === 'sai') return { ...saiDef(t, 0), live };
        if (r.kind === 'stf') {         // 🎓 Simple Trader: ALL Indicators' request plus its own boxes, both sides
            const d = saiDef(t, 0), more = Object.fromEntries(['full', 'direction', 'exit_on', 'avg5', 'stop_after_win', 'max_prev_range', 'min_ema_atr',
                'prem_be_pct', 'prem_lock_pct'].map(k => [k, t[k]]));
            return { ...d, live, side: null, ...(t.symbol === 'SENSEX' ? { minStart: '2024-05-27' } : {}), build: () => ({ ...d.build(), ...more }) };
        }
        if (r.kind === 'hs') return { ...hsDef(t, 0), live };
        const base = SIMPLE_DEFS[r.st - 1], own = { ...t };
        ['n', 'tab', 'symbol', 'timeframe', 'lot', 'start'].forEach(k => delete own[k]);
        return { ...base, symbol: t.symbol, interval: t.timeframe, lot: t.lot, live, side: t.direction === 'short' ? 'PE' : 'CE',
                 build: () => ({ ...base.build(), ...own, price_options: true, lots: lots(), lot_value: t.lot,
                                 compounding: false, start_capital: 25000, per_lot: 0 }) };
    };
    let hs = null, tst = null;
    const hsGroup = () => hs || (hs = (defs => groupCombined({
        ...likeAlgo(defs, 'Hull Suite'), prefix: 'bch', defs, title: 'Combined — Hull Suite', basis: 'net', from: '2020-01-01',
        subtitle: 'Every ticked 🌀 Hull Suite ★ row merged into one book, each BACKTESTed with its own timeframe and numbers (NIFTY, premium ≈250, no premium stop). ₹ = premium points × lots × lot size.',
        csvName: 'combined_hull_suite.csv',
    }))(hsDefs()));
    const tstGroup = () => tst || (tst = (defs => groupCombined({
        ...likeAlgo(defs, '3 SuperTrend'), prefix: 'bct', defs, title: 'Combined — 3 SuperTrend', basis: 'net', from: '2020-01-01',
        subtitle: 'Every ticked 🟢 3 SuperTrend ★ row merged into one book, each BACKTESTed with its own index, timeframe, numbers and trend filters (premium ≈500 SENSEX / ≈250 NIFTY). ₹ = premium points × lots × lot size.',
        csvName: 'combined_3_supertrend.csv',
    }))(tstDefs()));

    // 🧩 All groups: every row of every group that has its own Combined popup — 🎓 Simple Trader, 🧲 ST Touch
    // Break, 🌀 Hull Suite ★, 🟢 3 SuperTrend ★, 🎓 ALL Indicators ★ — in one popup, one section (with its own tick box) per group. The defs
    // are copies (groupCombined colours them), so the group popups keep their own colours and runs. The first
    // opening runs every row; Run again backtests the ticked rows not yet run for the dates, then all of them again once every one has.
    // ⚖ vs Live rows (backtest.js, the Best Params popup): the live rows of a board's own group and index, backtested
    // on the board's dates. strategy = the board's (st_touch_break · hull_suite · triple_st); null = no live group.
    window.BtLiveRows = function (strategy, symbol) {
        const g = strategy === 'st_touch_break' ? stb : strategy === 'hull_suite' ? hsGroup()
                : strategy === 'triple_st' ? tstGroup() : null;
        if (!g) return null;
        const name = { st_touch_break: '🧲 ST Touch Break', hull_suite: '🌀 Hull Suite ★', triple_st: '🟢 3 SuperTrend ★' }[strategy];
        return { name, fetch: (from, to, onStatus) => g.fetchRows(d => d.symbol === symbol, from, to, onStatus) };
    };

    let all = null;
    const allGroup = () => all || (all = (() => {
        const eight = (((window.PF_OWN || {}).simple || {}).rows || []).map((r, i) => ({ ...ownDef(r), id: `simple_${i + 1}`, name: `${i + 1}. ${r.t.symbol} ${r.t.tab}` }));
        const sets = [['🎓 Simple Trader', eight.length ? eight : SIMPLE_DEFS], ['🧲 ST Touch Break', STB_DEFS], ['🌀 Hull Suite ★', hsDefs()], ['🟢 3 SuperTrend ★', tstDefs()],
                      ['🎓 ALL Indicators ★', saiDefs()]];
        const defs = [];
        sets.forEach(([g, ds]) => ds.forEach(d => defs.push({ ...d, group: g, name: (g === '🎓 Simple Trader' ? 'ST ' : '') + d.name })));
        defs.forEach((d, i) => { d.color = `hsl(${Math.round(i * 137.508) % 360} 68% 44%)`; });
        return groupCombined({
            ...likeAlgo(defs, ''), prefix: 'bca', defs, title: 'Combined — All groups', basis: 'net', from: '2020-01-01', lazy: true, grouped: true,
            subtitle: 'Every row of 🎓 Simple Trader, 🧲 ST Touch Break, 🌀 Hull Suite ★, 🟢 3 SuperTrend ★ and 🎓 ALL Indicators ★ — tick rows or whole groups, press Run combined; each row is BACKTESTed with its own index, timeframe and numbers and merged into one book. ₹ = premium points × lots × lot size.',
            csvName: 'combined_all_groups.csv',
        });
    })());
    // 🏆 All-round #1 / ⭐ Best score #1 (2026-12-09, the user: "Yes, add Combined"): the /backtest group of that name as one
    // Combined popup — its rows in the /algo tab's serial order, each the very def the All groups popup runs for the entry
    // the copy came from (window.BT_PF_SETS, backtest.js), sectioned by family. The first opening BACKTESTs them all, ⚡ Optimize as every group popup.
    const pfPopups = {};
    const pfGroup = id => pfPopups[id] || (pfPopups[id] = (() => {
        const set = (window.BT_PF_SETS || {})[id], ST = window.BT_PF_ST || [];
        const pool = {};
        SIMPLE_DEFS.forEach(d => { pool[d.id] = d; });
        [...STB_DEFS, ...tstDefs(), ...saiDefs()].forEach(d => { pool[d.id] = d; });
        const fam = { st: '🎓 Simple Trader', stb: '🧲 ST Touch Break', hs: '〰️ Hull Suite', tst: '🟢 3 SuperTrend', sai: '🎓 ALL Indicators' };
        const defs = [];
        (set ? set.rows : []).forEach((r, i) => {
            if (r.own) {
                const k = r.own.kind;
                defs.push({ ...ownDef(r.own), id: `${id}_${i + 1}`, group: fam[k] || (r.own.family === 'Simple Trader' ? fam.st : r.own.family), name: `${i + 1}. ${r.own.t.tab}` });
                return;
            }
            const k = Object.keys(fam).find(x => r[x] != null);
            const d = pool[k === 'st' ? ST[r.st] : `${k}_${r[k]}`];
            if (!d) { console.warn('[combined]', id, i + 1, 'no def for', r); return; }
            defs.push({ ...d, id: `${id}_${i + 1}`, group: fam[k], name: `${i + 1}. ${d.name.replace(/^\d+\.\s*/, '')}` });
        });
        defs.forEach((d, i) => { d.color = `hsl(${Math.round(i * 137.508) % 360} 68% 44%)`; });
        const title = set ? set.title : id;
        return groupCombined({
            ...likeAlgo(defs, title), ...(set && set.maxOpen ? { maxOpen: set.maxOpen, capSlip: true, rulesKey: `bt_rules_${id}_${set.maxOpen}` } : {}), prefix: 'bcp' + id, defs, title: 'Combined — ' + title, basis: 'net', from: '2020-01-01', lazy: true, grouped: true,
            subtitle: `The ${defs.length} rows of ${title} (the /algo tab of that name), in its order — tick rows or whole families, press Run combined; each row is BACKTESTed with its own index, timeframe and numbers and merged into one book. ₹ = premium points × lots × lot size.`,
            csvName: `combined_${id}.csv`,
        });
    })());

    // 🧩 + All groups (backtest.js, the Best Params popup): every row of every group above, backtested on the board's
    // dates through the All groups popup (a row it has already run on those dates is reused) — each carries its group.
    window.BtAllGroupRows = {
        groups: ['🎓 Simple Trader', '🧲 ST Touch Break', '🌀 Hull Suite ★', '🟢 3 SuperTrend ★', '🎓 ALL Indicators ★'],
        fetch: (from, to, onStatus) => allGroup().fetchRows(() => true, from, to, onStatus),
    };
    const allBtn = btn.cloneNode(false);
    allBtn.id = 'btCombinedAllBtn';
    allBtn.textContent = '🧩 All groups';
    allBtn.title = 'Every backtest group\'s rows (Simple Trader, ST Touch Break, Hull Suite ★, 3 SuperTrend ★, ALL Indicators ★) in one Combined popup — tick what to merge';
    allBtn.style.display = '';
    btn.after(allBtn);
    allBtn.addEventListener('click', () => allGroup().open());

    // ── Header button: Simple Trader, ST Touch Break, Hull Suite ★, 3 SuperTrend ★, and Candle Breakout (its Best Params rows) ──
    const group = $('strategyStatusSelect'), strat = $('strategySelect');
    const isSc = () => !!strat && strat.value === 'second_candle';
    const isCs = () => !!strat && strat.value === 'cpr_stack';          // its own copy of the 🔖 Saved rows (backtest_saved_combined.js)
    const isBm = () => !!strat && strat.value === 'btst_momentum';      // NIFTY + SENSEX (backtest_btst_combined.js)
    const isMsc = () => !!strat && strat.value === 'one_min_scalp';     // the live tab's pair (algo_backtest_popup.js); its Best Params popup opens from the board
    const isOne = () => !!(window.SimpleTraderForm && window.SimpleTraderForm.on());       // ⛏️ Mine → 🎓 Simple Trader (backtest_simple_combined.js)
    const isStb = () => !!stb && !!group && group.value === 'success' && !!strat && strat.value === 'st_touch_break';   // listed in ✅ Success since 2026-12-17
    const isHs = () => !!group && group.value === 'hull_suite_rows';
    const isTst = () => !!group && group.value === 'triple_st_rows';
    // 🏆 pf_ar1 · ⭐ pf_bs1 · 📈 pf_hr1 · 🎓 Simple Trader ('simpler')
    const pfId = () => !group ? null : /^pf_/.test(group.value) ? group.value.slice(3) : group.value === 'simpler' && (window.BT_PF_SETS || {}).simple ? 'simple' : null;
    function syncVisibility() {
        btn.style.display = !group || isOne() || group.value === 'simpler' || isStb() || isHs() || isTst() || pfId() || isSc() || isCs() || isBm() || isMsc() ? '' : 'none';
        btn.title = isOne() ? 'The best 15 Find Best Params rows of NIFTY, BANKNIFTY and SENSEX on 3 and 5 minutes, together as one account'
                  : isSc() ? 'Merge Candle Breakout Best Params rows into one book — and find the set that combines best'
                  : isCs() ? 'List every saved CPR Stack strategy, backtest them all (5 min and 1 hour) and see the total capital they need'
                  : isBm() ? 'Backtest NIFTY and SENSEX, each on its own settings, and see them as one book'
                  : isMsc() ? 'Backtest the NIFTY and SENSEX strategies of the live tab and see them as one account'
                  : isStb() ? 'Run every ST Touch Break row and see them merged into one book'
                  : isHs() ? 'Run every Hull Suite ★ row and see them merged into one book'
                  : isTst() ? 'Run every 3 SuperTrend ★ row and see them merged into one book'
                  : pfId() ? `Run every ${((window.BT_PF_SETS || {})[pfId()] || {}).title || ''} row and see them merged into one book`
                           : 'Run every Simple Trader strategy and see them merged into one book';
    }
    // The group change re-fills the strategy list in its own handler, so read it a tick later.
    if (group) group.addEventListener('change', () => setTimeout(syncVisibility, 0));
    if (strat) strat.addEventListener('change', () => setTimeout(syncVisibility, 0));
    syncVisibility();
    btn.addEventListener('click', () => (isOne() && window.SimpleCombined ? window.SimpleCombined.open() : isSc() && window.BtScCombined ? window.BtScCombined.open()
        : isCs() && window.BtSavedCombined ? window.BtSavedCombined.open()
        : isBm() && window.BtstCombined ? window.BtstCombined.open()
        : isMsc() && window.algoBacktestOpen ? window.algoBacktestOpen('scp')
        : pfId() ? pfGroup(pfId()).open() : isStb() ? stb.open() : isHs() ? hsGroup().open() : isTst() ? tstGroup().open() : simple.open()));
})();

/* ⚡ Optimize for a Combined popup — the same search as the ⚡ Optimize of "Combined — Best Params"
 * (backtest.js, wireSbrCombined → optimize): the books merged trade by trade in entry order, always on
 * NET ₹ (whatever the P&L box shows); start from the best single profitable book by net ÷ max drawdown,
 * keep adding the one that raises net ÷ max drawdown most, stop when none does.
 *
 *   BtCombinedOptimize(items) → { ids, net, dd, score, single } | { ids: [], msg }
 *     items: [{id, rows: [{entry, nb}]}] — every candidate's finished trades (nb = net ₹)
 *   BtCombinedOptimize.note(result, n, noun) → the line the popup shows, worded as backtest.js words it.
 */
window.BtCombinedOptimize = function (items) {
    'use strict';
    const books = items.map(it => it.rows.map(r => ({ e: r.entry, n: Number.isFinite(r.nb) ? r.nb : 0 })));
    function bookStats(ks) {
        const all = [].concat(...ks.map(k => books[k])).sort((a, b) => a.e < b.e ? -1 : a.e > b.e ? 1 : 0);
        let cum = 0, peak = 0, dd = 0;
        all.forEach(x => { cum += x.n; peak = Math.max(peak, cum); dd = Math.max(dd, peak - cum); });
        return { net: cum, dd, score: dd > 0 ? cum / dd : (cum > 0 ? Infinity : 0) };
    }
    let chosen = [], best = null;
    items.forEach((it, k) => { const st = bookStats([k]); if (st.net > 0 && (!best || st.score > best.score)) { best = st; chosen = [k]; } });
    if (!best) return { ids: [], msg: 'No row made a net profit — nothing to combine.' };
    const single = best;
    for (;;) {
        let step = null;
        items.forEach((it, k) => {
            if (chosen.includes(k)) return;
            const st = bookStats([...chosen, k]);
            if (st.score > (step ? step.st.score : best.score) + 1e-9) step = { k, st };
        });
        if (!step) break;
        chosen.push(step.k); best = step.st;
    }
    return { ids: chosen.map(k => items[k].id), ...best, single };
};
window.BtCombinedOptimize.note = function (r, n, noun) {
    if (!r.ids.length) return r.msg;
    const inr0 = (v) => '₹' + Math.round(v).toLocaleString('en-IN');
    const c = r.ids.length;
    return `⚡ Optimize searched ${n} ${noun}s: ${c} ${noun}${c > 1 ? 's' : ''} `
        + `give net ${inr0(r.net)} on a max drawdown of ${inr0(r.dd)} (net ÷ DD ${isFinite(r.score) ? r.score.toFixed(2) : '∞'}`
        + (c > 1 ? `; the best single ${noun} alone: ${isFinite(r.single.score) ? r.single.score.toFixed(2) : '∞'}` : `; no ${noun} added to it improved that`)
        + '). Only those are ticked.';
};

/* Round-trip brokerage of an option trade by lots — the server's brokerage_for (st_bb_rsi_engine.py). */
window.BtBrokerage = (lots) => lots <= 5 ? ({ 1: 103, 2: 158, 3: 213, 4: 268, 5: 330 }[Math.max(1, Math.floor(lots))] || 103) : 330 + (Math.floor(lots) - 5) * 62;

/* 📈 Avg return a year — the 💰 panel's card (2026-12-08, the user): net P&L ÷ the years backtested (From → To) = P&L a
 * year, ÷ the total capital needed = how many times the capital the book makes in a year (1× = doubles it). */
window.BtYearReturn = function (net, total, from, to) {
    const d0 = Date.parse(String(from || '').slice(0, 10)), d1 = Date.parse(String(to || '').slice(0, 10));
    const yrs = d1 > d0 ? (d1 - d0 + 864e5) / (365.25 * 864e5) : 0;
    if (!(yrs > 0) || !(total > 0)) return null;
    return { yrs, perYear: net / yrs, x: net / yrs / total };
};
// The last 3 years as of today, inside the run's From → To: [from, to] ISO dates (2026-12-08, the user).
window.BtLast3Years = function (from, to) {
    const now = new Date(), today = now.toISOString().slice(0, 10);
    const cut = new Date(Date.UTC(now.getUTCFullYear() - 3, now.getUTCMonth(), now.getUTCDate() + 1)).toISOString().slice(0, 10);
    const f = from && from > cut ? from : cut, t = to && to < today ? to : today;
    return t >= f ? [f, t] : null;
};
window.BtYearReturnCard = function (card, inr, net, total, from, to) {
    const r = window.BtYearReturn(net, total, from, to);
    if (!r) return card('Avg return a year', '—', 'needs a date range and capital');
    return card('Avg return a year', window.BtYearReturnX(r.x),
        `${inr(r.perYear)} a year (net ÷ ${r.yrs.toFixed(1)} yrs) ÷ capital ${inr(total)}`);
};
window.BtYearReturnX = (x) => `<span class="${x >= 0 ? 'bc-pos' : 'bc-neg'}">${x.toFixed(2)}× <small style="font-size:12px">(${(x * 100).toFixed(0)} %)</small></span>`;
/* 📈 Return a year · last 3 yrs — the same card on the last 3 years only (2026-12-10, the user), ⚡ Optimize's column:
 * net of the trades ENTERED inside BtLast3Years ÷ those years ÷ the book's full capital needed. net3: ([from, to]) => ₹. */
window.BtLast3YearsCard = function (card, inr, net3, total, from, to) {
    const label = 'Return a year · last 3 yrs', w3 = window.BtLast3Years(from, to);
    const net = w3 ? net3(w3) : 0, r = w3 && window.BtYearReturn(net, total, w3[0], w3[1]);
    if (!r) return card(label, '—', 'no date of the range falls in the last 3 years');
    return card(label, window.BtYearReturnX(r.x),
        `${inr(net)} from ${w3[0]} to ${w3[1]} = ${inr(r.perYear)} a year (÷ ${r.yrs.toFixed(1)} yrs) ÷ capital ${inr(total)}`);
};

/* ⚡ Optimize's last four columns as 💰 panel cards (2026-12-10, the user): Net ÷ DD, Score, Months +, Balance.
 * BtBookScore: a merged book's figures exactly as the search counts them — trades = [[entry, ₹], …] in entry order. */
window.BtBookScore = function (trades) {
    const months = new Map();
    let net = 0, hi = 0, dd = 0, wins = 0, up = 0;
    trades.forEach(([t, v]) => {
        net += v; if (v > 0) wins++;
        if (net > hi) hi = net; else if (hi - net > dd) dd = hi - net;
        const k = String(t).slice(0, 7);
        months.set(k, (months.get(k) || 0) + v);
    });
    months.forEach(v => { if (v > 1e-9) up++; });
    const n = trades.length, mo = months.size, win = n ? wins / n * 100 : 0;
    return { net, dd, n, wins, win, up, mo, upPct: mo ? up / mo * 100 : 0,
             ratio: dd > 0 ? net / dd : Infinity, sc: dd > 0 ? net / dd * win / 50 : Infinity };
};
/* 🎯 Balance (0-100): net ↑, max DD ↓, win % ↑ and months positive ↑, each scaled 0 → 1 across `sets` and averaged. Returns
 * (set) => balance; `clamp` keeps a set that is not one of them (ticked by hand) inside 0-100. */
window.BtBalance = function (sets) {
    const span = (f) => { const v = sets.map(f); return [Math.min(...v), Math.max(...v)]; };
    const up = (c) => c.upPct || 0;
    const sn = span(c => c.net), sd = span(c => c.dd), sw = span(c => c.win), su = span(up);
    return (c, clamp) => {
        const part = (v, [lo, hi]) => { const p = hi > lo ? (v - lo) / (hi - lo) : 1; return clamp ? Math.max(0, Math.min(1, p)) : p; };
        return (part(c.net, sn) + 1 - part(c.dd, sd) + part(c.win, sw) + part(up(c), su)) / 4 * 100;
    };
};
/* The cards. s = BtBookScore's. balance: undefined = this popup's Optimize has no Balance (no card), null = not searched
 * yet on these dates and figures, else { bal, of: sets compared, listed: the ticked set is one of them }. */
window.BtScoreCards = function (card, inr, s, balance) {
    const num = (v) => isFinite(v) ? v.toFixed(2) : '∞', lost = s.mo - s.up;
    return card('Net ÷ DD', num(s.ratio), `${inr(s.net)} ÷ max drawdown ${inr(s.dd)}`)
        + card('Score', num(s.sc), `net ÷ DD × win ${s.win.toFixed(1)} % ÷ 50`)
        + card('Months +', s.mo ? `${s.up}/${s.mo} <small style="font-size:12px">(${s.upPct.toFixed(0)} %)</small>` : '—',
               lost ? `${lost} month${lost > 1 ? 's' : ''} without a profit` : 'every month traded made a profit')
        + (balance === undefined ? '' : !balance ? card('Balance', '—', 'press ⚡ Optimize: it ranks these rows against the other combinations')
            : card('Balance', `${balance.bal.toFixed(0)} <small style="font-size:12px">/ 100</small>`,
                   `net, DD, win % and months + against ⚡ Optimize's ${balance.of} set${balance.of > 1 ? 's' : ''}${balance.listed ? '' : ' (these rows are not one of them)'}`));
};

/* 💰 The capital a set needs, as one number — BtCombinedCapital's "Total capital needed": the most premium open at
 * once (entry premium × lots × lot size, an exit freeing its premium before an entry at the same stamp) + the merged
 * NET book's worst drawdown. ⚡ Optimize asks it for hundreds of sets of the same rows, so every row's events are sorted
 * once and a set is one walk over them. lists: one array of {entry, exit, prem, lots, lotSize, nb} per row →
 * (idx: the set's row indexes) => ₹. */
window.BtCapitalNeeder = function (lists) {
    const ev = [], tr = [];
    lists.forEach((rows, i) => rows.forEach(e => {
        tr.push([e.entry, i, Number(e.nb) || 0]);
        const ep = Number(e.prem);
        if (!(ep > 0) || !e.entry) return;
        const cost = ep * Math.max(1, Number(e.lots) || 1) * (e.lotSize || 1);
        ev.push([e.entry, i, cost], [e.exit || e.entry, i, -cost]);
    }));
    ev.sort((a, b) => a[0] < b[0] ? -1 : a[0] > b[0] ? 1 : (a[2] > 0) - (b[2] > 0));
    tr.sort((a, b) => a[0] < b[0] ? -1 : a[0] > b[0] ? 1 : 0);
    const er = Uint16Array.from(ev, x => x[1]), ed = Float64Array.from(ev, x => x[2]);
    const rr = Uint16Array.from(tr, x => x[1]), rv = Float64Array.from(tr, x => x[2]);
    const sel = new Uint8Array(lists.length);
    const parts = (idx) => {
        sel.fill(0); idx.forEach(j => { sel[j] = 1; });
        let cur = 0, peak = 0, at = '', cum = 0, hi = 0, dd = 0;
        for (let k = 0; k < ed.length; k++) if (sel[er[k]]) { cur += ed[k]; if (cur > peak + 1e-6) { peak = cur; at = ev[k][0]; } }
        for (let k = 0; k < rv.length; k++) if (sel[rr[k]]) { cum += rv[k]; if (cum > hi) hi = cum; else if (hi - cum > dd) dd = hi - cum; }
        return { peak, at, dd, net: cum };
    };
    const need = (idx) => { const r = parts(idx); return r.peak + r.dd; };
    need.parts = parts;         // ① premium open at once (and when), ② drawdown buffer, and the book's net
    return need;
};

/* 💰 Capital needed for a Combined popup — the same reading as "Combined — Best Params"
 * (backtest.js, wireSbrCombined → capitalNeeded / paintCapital): an option BUY is paid in full, and every
 * ticked row runs as its own algo, so overlapping trades hold their premiums together. Need = the most
 * premium ever open at once (entry premium × lots × lot size) + the merged NET book's worst drawdown.
 * The one difference: each trade carries its own lot size (`lotSize`), since a popup may mix NIFTY and
 * SENSEX rows; that popup reads one Lot value box for all.
 *
 *   BtCombinedCapital(box, list, {from, to, balance}) — list: [{name, color, rows: [{entry, exit, prem, lots, lotSize, nb, net}]}]
 * The return-a-year and score cards read `net` (the P&L box's basis, less slippage), as ⚡ Optimize's columns do.
 * balance: (BtBookScore) => BtScoreCards' balance; left out by a popup whose Optimize has none (Candle Breakout).
 */
window.BtCombinedCapital = function (box, list, range) {
    'use strict';
    const esc = (s) => String(s == null ? '' : s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
    if (!box) return;
    if (!list.length) { box.innerHTML = '<div class="bc-meta">Tick at least one row to see the capital it needs.</div>'; return; }
    const ev = [], perRow = [], days = new Map();
    let unpriced = 0;
    list.forEach(it => {
        let max = 0, maxLots = 0;
        const mine = new Map();
        it.rows.forEach(e => {
            const ep = Number(e.prem), lots = Math.max(1, Number(e.lots) || 1);
            if (!(ep > 0) || !e.entry) { unpriced++; return; }
            const cost = ep * lots * (e.lotSize || 1);
            max = Math.max(max, cost); maxLots = Math.max(maxLots, lots);
            ev.push({ t: e.entry, d: cost, it, open: true });
            ev.push({ t: e.exit || e.entry, d: -cost, it, open: false });
            const day = String(e.entry).slice(0, 10);
            mine.set(day, (mine.get(day) || 0) + 1);
            const dd = days.get(day) || { n: 0, rows: new Map() };
            dd.n++; dd.rows.set(it, (dd.rows.get(it) || 0) + 1);
            days.set(day, dd);
        });
        let rowDay = 0, rowDayAt = '';
        mine.forEach((n, d) => { if (n > rowDay) { rowDay = n; rowDayAt = d; } });
        perRow.push({ it, max, maxLots, trades: [...mine.values()].reduce((a, n) => a + n, 0), days: mine.size, rowDay, rowDayAt });
    });
    const hist = [0, 0, 0, 0];
    let busy = null;
    days.forEach((v, d) => {
        hist[Math.min(v.n, 4) - 1]++;
        if (!busy || v.n > busy.n || (v.n === busy.n && d > busy.day)) busy = { day: d, ...v };
    });
    const pd = { days: days.size, trades: [...days.values()].reduce((a, v) => a + v.n, 0), hist, busy,
                 multi: [...days.values()].filter(v => v.rows.size > 1).length };
    // At one minute an exit settles before an entry: the sale's premium is usable again intraday.
    ev.sort((a, b) => a.t < b.t ? -1 : a.t > b.t ? 1 : (a.open === b.open ? 0 : a.open ? 1 : -1));
    const open = new Map();
    let cur = 0, peak = 0, at = '', who = [], nOpen = 0, maxOpen = 0, maxOpenAt = '';
    ev.forEach(x => {
        cur += x.d;
        nOpen += x.open ? 1 : -1;
        if (nOpen > maxOpen) { maxOpen = nOpen; maxOpenAt = x.t; }
        open.set(x.it, (open.get(x.it) || 0) + (x.open ? 1 : -1));
        if (x.open && cur > peak + 1e-6) { peak = cur; at = x.t; who = [...open].filter(([, n]) => n > 0).map(([k]) => k); }
    });
    // The merged book on NET ₹, in entry order.
    const all = [].concat(...list.map(it => it.rows)).sort((a, b) => a.entry < b.entry ? -1 : a.entry > b.entry ? 1 : 0);
    let cum = 0, hi = 0, ddv = 0;
    all.forEach(e => { cum += Number(e.nb) || 0; hi = Math.max(hi, cum); ddv = Math.max(ddv, hi - cum); });

    const netOf = (e) => Number(e.net != null ? e.net : e.nb) || 0;
    const bookNet = (rows) => rows.reduce((a, e) => a + netOf(e), 0);
    const score = window.BtBookScore(all.map(e => [e.entry, netOf(e)]));
    const yrFrom = (range && range.from) || (all[0] && all[0].entry);
    const yrTo = (range && range.to) || (all.length && (all[all.length - 1].exit || all[all.length - 1].entry));
    const inr = (v) => (v < 0 ? '−₹' : '₹') + Math.abs(Math.round(v)).toLocaleString('en-IN');
    const total = peak + ddv;
    const sumMax = perRow.reduce((a, p) => a + p.max, 0);
    const stamp = at ? String(at).replace('T', ' ') : '—';
    const grows = perRow.some(p => p.maxLots > 1);
    const sizes = [...new Set([].concat(...list.map(it => it.rows.map(e => e.lotSize))).filter(Boolean))];
    const card = (l, v, sub, cls = '') => `<div class="bc-card ${cls}"><div class="bc-card-l">${l}</div>`
        + `<div class="bc-card-v">${v}</div><div class="bc-card-s">${sub}</div></div>`;
    box.innerHTML = `<h4>💰 Capital needed to run these ${list.length} row${list.length > 1 ? 's' : ''} live</h4>
        <div class="bc-cards">
            ${card('Total capital needed', inr(total), 'premium peak + drawdown buffer', 'bc-total')}
            ${card('① Premium open at once (peak)', inr(peak), `${esc(stamp)} · ${who.length} position${who.length === 1 ? '' : 's'} open`)}
            ${card('② Drawdown buffer', inr(ddv), 'worst fall of the merged net book')}
            ${card('Net P&L of the book', `<span class="${cum >= 0 ? 'bc-pos' : 'bc-neg'}">${inr(cum)}</span>`,
                   total > 0 ? `${(cum / total * 100).toFixed(0)} % on the capital needed` : '')}
            ${window.BtYearReturnCard(card, inr, score.net, total, yrFrom, yrTo)}
            ${window.BtLast3YearsCard(card, inr, ([f, t]) => bookNet(all.filter(e => { const d = String(e.entry).slice(0, 10); return d >= f && d <= t; })),
                   total, yrFrom, yrTo)}
            ${window.BtScoreCards(card, inr, score, range && range.balance ? range.balance(score) : undefined)}
            ${card('Days with a trade', pd.days.toLocaleString('en-IN'), `${pd.trades.toLocaleString('en-IN')} trades · ${pd.days ? (pd.trades / pd.days).toFixed(2) : '0'} a day on average`)}
            ${card('Busiest day', pd.busy ? `${pd.busy.n} trades` : '—', pd.busy ? esc(pd.busy.day) : '')}
            ${card('Most open at once', `${maxOpen}`, maxOpenAt ? esc(String(maxOpenAt).replace('T', ' ')) : '')}
            ${card('Days 2+ rows traded', pd.multi.toLocaleString('en-IN'), pd.days ? `${(pd.multi / pd.days * 100).toFixed(0)} % of trading days` : '')}
        </div>
        ${unpriced ? `<div class="bc-note" style="margin-top:8px">${unpriced} trade${unpriced > 1 ? 's have' : ' has'} no option premium (index points only), so ${unpriced > 1 ? 'they are' : 'it is'} left out of ①. Tick OPT P&amp;L and run again for the full figure.</div>` : ''}
        <ul class="bc-cap-why">
            <li><b>Why ①:</b> an option buy is paid in full when it is placed — the broker blocks the whole premium
                (entry premium × lots × lot size ${esc(sizes.join(' / ') || '—')}). Each ticked row runs as its own algo, so when their trades
                overlap they all hold premium together. Replaying every trade of the ticked rows, the most open at one
                moment was <b>${inr(peak)}</b> at ${esc(stamp)}${who.length ? ` (${who.map(it => esc(it.name)).join(', ')})` : ''}.
                Without that much free cash one of those entries is rejected for margin and the live book is no longer the backtest's.</li>
            <li><b>Why ②:</b> the merged book once fell <b>${inr(ddv)}</b> from a high before recovering (net of brokerage${range && range.slip ? ' and slippage' : ''}).
                Money lost in that run is money no longer in the account, so the peak premium must still be affordable
                after it — hence ① + ②.</li>
            <li><b>Not just the sum:</b> the largest single trade of every ticked row added together is ${inr(sumMax)};
                ① is ${sumMax > peak ? 'smaller because those rows never all held their biggest trade at the same moment'
                : 'the same because those trades did overlap'}.</li>
            <li><b>Assumes</b> today's lot size${sizes.length > 1 ? 's' : ''} (${esc(sizes.join(' / ') || '—')}) and the lots each trade was booked with${grows
                ? ' — some rows were booked with more than 1 lot, and those trades are counted at their booked size' : ' (1 lot)'};
                a brokerage/charges allowance is already inside ② as the book is net. Option buying needs no SPAN margin
                beyond the premium.</li>
        </ul>
        <div class="bc-scroll" style="margin-top:8px"><table class="bc-tbl">
            <thead><tr><th>Trades that day</th><th>Days</th><th>Share of days</th></tr></thead>
            <tbody>${['1', '2', '3', '4 or more'].map((l, i) => `<tr><td>${l}</td><td>${pd.hist[i].toLocaleString('en-IN')}</td>`
                + `<td>${pd.days ? (pd.hist[i] / pd.days * 100).toFixed(1) : '0'} %</td></tr>`).join('')}</tbody>
        </table></div>`;
    window.BtFoldH4(box);
};

/* ▾ / ▸ on every <h4> of a panel (💰 Capital needed, 📅 Trades on the same day): each heading folds what follows it, up
 * to the next <h4>. Default open; a folded heading (keyed by its text without numbers) stays folded across repaints. */
window.BtFoldH4 = (function () {
    'use strict';
    const folded = new Set();
    const keyOf = (h) => h.textContent.replace(/[▾▸]/g, '').replace(/[\d,]+/g, '#').trim();
    return function (box) {
        if (!box) return;
        [...box.querySelectorAll(':scope > h4')].forEach(h => {
            const key = keyOf(h);
            const wrap = document.createElement('div');
            wrap.className = 'bc-fold-body';
            while (h.nextSibling && !(h.nextSibling.nodeType === 1 && h.nextSibling.tagName === 'H4')) wrap.appendChild(h.nextSibling);
            h.after(wrap);
            const caret = document.createElement('span');
            caret.className = 'bc-caret';
            h.prepend(caret);
            h.classList.add('bc-sec-fold');
            h.title = 'Click to expand / collapse';
            const sync = () => { caret.textContent = folded.has(key) ? '▸ ' : '▾ '; wrap.style.display = folded.has(key) ? 'none' : ''; };
            h.addEventListener('click', () => { folded.has(key) ? folded.delete(key) : folded.add(key); sync(); });
            sync();
        });
    };
})();

/* Backtest page — "Combined" popup for Candle Breakout (🔴 Live group).
 *
 * Its chips are the rows of the ⚡ Candle Breakout Best Params boards (30s / 1m / 2m / 3m / 5m).
 * Each ticked row is BACKTESTed on its own (/api/backtest/second-candle, that row's timeframe,
 * candle, direction and SL:Target, the page's exit time, OPT P&L and Lots), and the trades are
 * merged into one book. So the 1m-5m rows are booked on real option candles here, not on the
 * board's Black-Scholes premiums, and their figures can differ from the board.
 * ⚡ Optimize backtests every row still missing, then ticks the set the Combined — Best Params search picks.
 */
(function () {
    'use strict';
    const $ = (id) => document.getElementById(id);
    const esc = (s) => String(s == null ? '' : s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
    const inr = (v, sign) => (v < 0 ? '-' : (sign && v > 0 ? '+' : '')) + '₹' + Math.round(Math.abs(v)).toLocaleString('en-IN');
    const brokerage = window.BtBrokerage;
    const COLORS = ['#2563eb', '#dc2626', '#16a34a', '#d97706', '#7c3aed', '#0891b2', '#db2777', '#65a30d', '#ea580c', '#4f46e5', '#0d9488', '#be123c'];
    const DIRS = { both: [true, true], long: [true, false], short: [false, true] };

    let defs = [], boardKey = '';          // one per board row
    const state = {};                       // def id → {status, trades, msg, progress, warning, unpriced}
    const selected = new Set();
    let running = false, cancelled = false, basis = 'net', modal = null, report = null, bestNote = '';

    const lots = () => Math.max(1, parseInt(($('scLots') || {}).value || 1, 10) || 1);
    const lotValue = () => Math.max(1, parseFloat(($('scLotValue') || {}).value || 65) || 65);
    const optionPnl = () => !!($('scOptionPnl') && $('scOptionPnl').checked);

    // ── Board → chip definitions ──────────────────────────────────────────────────────────
    function syncDefs() {
        const b = window.BtScBoard;
        if (!b || !b.data) return false;
        const key = JSON.stringify([b.data.symbol, b.data.cached_at, (b.data.timeframes || []).map(g => (g.results || []).length)]);
        if (key === boardKey) return true;
        boardKey = key;
        defs = [];
        (b.data.timeframes || []).forEach(g => (g.results || []).forEach((r, i) => {
            defs.push({
                id: `${g.tf_label}|${r.candle_index}|${r.direction}|${r.rr_ratio}`,
                tf: g.tf_label, rank: i + 1, interval: r.interval, candle: r.candle_index, dir: r.direction, rr: r.rr_ratio,
                name: `${g.tf_label} · C${r.candle_index} · ${r.direction} · 1:${r.rr_ratio}`,
                symbol: b.data.symbol || 'NIFTY',
            });
        }));
        defs.forEach((d, i) => { d.color = COLORS[i % COLORS.length]; if (!state[d.id]) state[d.id] = { status: 'idle', trades: [] }; });
        selected.clear();
        // Start with each board's leader ticked.
        defs.filter(d => d.rank === 1).forEach(d => selected.add(d.id));
        bestNote = '';
        return true;
    }

    function norm(def, t) {
        const n = t.lots || lots();
        let gross, net;
        if (t.gross_pnl_rupees != null) { gross = Number(t.gross_pnl_rupees); net = t.pnl_rupees != null ? Number(t.pnl_rupees) : gross; }
        else { gross = Number(t.pnl || 0) * lotValue() * n; net = gross - brokerage(n); }
        return {
            sid: def.id, sname: def.name, color: def.color, symbol: def.symbol,
            side: t.option_type || (t.type === 'Short' ? 'PE' : 'CE'), strike: t.strike,
            entry: String(t.entry_time || ''), exit: String(t.exit_time || ''),
            ep: t.entry_premium != null ? t.entry_premium : t.entry_price, xp: t.exit_premium != null ? t.exit_premium : t.exit_price,
            lots: n, prem: t.entry_premium, lotSize: lotValue(),
            gross, brok: gross - net, nb: net, slip: window.BtSlip(), net: (basis === 'gross' ? gross : net) - window.BtSlip(), reason: t.exit_reason || '',
        };
    }
    function applyBasis() { const sl = window.BtSlip(); defs.forEach(d => state[d.id].trades.forEach(r => { r.slip = sl; r.net = (basis === 'gross' ? r.gross : r.nb) - sl; })); }
    function book() {
        applyBasis();
        const rows = [];
        defs.forEach(d => { if (selected.has(d.id)) state[d.id].trades.forEach(r => rows.push(r)); });
        rows.sort((a, b) => a.entry.localeCompare(b.entry) || a.sid.localeCompare(b.sid));
        return rows;
    }

    // ── Running ───────────────────────────────────────────────────────────────────────────
    async function runOne(def, from, to) {
        const st = state[def.id];
        st.status = 'running'; st.trades = []; st.msg = ''; st.progress = null; st.warning = ''; st.excluded = [];
        paintStatus();
        const exit = (window.BtScBoard && window.BtScBoard.exit || '15:25').split(':');
        const [el, es] = DIRS[def.dir] || DIRS.both;
        const payload = {
            symbol: def.symbol, interval: def.interval, start_date: from, end_date: to,
            candle_index: def.candle, rr_ratio: def.rr, exit_hour: parseInt(exit[0] || 15, 10), exit_minute: parseInt(exit[1] || 25, 10),
            enable_long: el, enable_short: es, option_pnl: optionPnl(), premium: 250,
            lots: lots(), lot_value: lotValue(), compounding: false,
        };
        try {
            const res = await fetch('/api/backtest/second-candle', {
                method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) });
            let data = await res.json();
            if (data.success && data.task_id) {
                while (!cancelled) {
                    await new Promise(r => setTimeout(r, 2000));
                    const p = await (await fetch('/api/backtest/st-bb-rsi/status/' + data.task_id)).json();
                    if (p.status === 'running') { st.progress = p.progress || null; paintStatus(); continue; }
                    data = p; break;
                }
                if (cancelled) { st.status = 'idle'; paintStatus(); return; }
            }
            if (!data.success) throw new Error(data.error || 'Backtest failed');
            st.trades = (data.trades || []).filter(t => t.pnl != null).map(t => norm(def, t));
            // 📅 trades the RBI-day windows left out of this strategy's backtest (Backtest/event_blackout_filter.py)
            st.excluded = (data.event_excluded || []).map(t => ({ ...t, strategy: def.name, color: def.color }));
            st.warning = data.warning || '';
            st.unpriced = optionPnl() && !(data.option || (data.summary && data.summary.pnl_basis === 'option'));
            st.range = from + '|' + to + '|' + optionPnl() + '|' + lots() + '|' + lotValue();
            st.status = 'done';
        } catch (e) {
            st.status = 'error'; st.msg = e.message || String(e);
        }
        paintStatus(); paintResults();
    }

    // Rows already run on these dates/settings are kept; the rest are run, one at a time.
    async function runSet(list) {
        if (running) return false;
        running = true; cancelled = false;
        if (window.BtRbi) window.BtRbi.quiet(true);
        const from = $('bccFrom').value, to = $('bccTo').value;
        const key = from + '|' + to + '|' + optionPnl() + '|' + lots() + '|' + lotValue();
        setButtons();
        for (const d of list) {
            if (cancelled) break;
            if (state[d.id].status === 'done' && state[d.id].range === key) continue;
            await runOne(d, from, to);
        }
        running = false;
        if (window.BtRbi) window.BtRbi.quiet(false);
        setButtons(); paintStatus();
        return !cancelled;
    }

    async function findBest() {
        const ok = await runSet(defs);
        if (!ok) return;
        applyBasis();
        const items = defs.filter(d => state[d.id].status === 'done').map(d => ({ id: d.id, rows: state[d.id].trades }));
        if (!items.length) { bestNote = 'No row finished, so nothing to search.'; paintStatus(); return; }
        const best = window.BtCombinedOptimize(items);
        bestNote = window.BtCombinedOptimize.note(best, items.length, 'row');
        if (best.ids.length) { selected.clear(); best.ids.forEach(id => selected.add(id)); }
        report.resetPage(); paintStatus(); paintResults();
    }

    // ── DOM ───────────────────────────────────────────────────────────────────────────────
    function setButtons() {
        if (!modal) return;
        $('bccRun').textContent = running ? 'Stop' : 'Run combined';
        $('bccBest').disabled = running;
    }

    function build() {
        modal = document.createElement('div');
        modal.className = 'bt-modal-overlay bc-overlay';
        modal.style.display = 'none';
        modal.innerHTML = `
          <div class="bt-modal-box bc-box">
            <div class="bt-modal-hdr">
              <div class="bt-modal-hdr-text">
                <div class="bt-modal-title">Combined — Candle Breakout</div>
                <div class="bt-modal-subtitle">Ticked Best Params rows merged into one book, each BACKTESTed on its own timeframe. ₹ = premium points × lots × lot size.</div>
              </div>
              <div class="bc-dates">
                <label>From <input type="date" id="bccFrom"></label>
                <label>To <input type="date" id="bccTo"></label>
                <label>P&amp;L <select id="bccBasis"><option value="net">Net of brokerage</option><option value="gross">Gross</option></select></label>
                ${window.BtSlipBox('bccSlip')}
                <button type="button" id="bccRbi" class="bc-run bc-run-alt" title="Trades of the ticked strategies left out because they entered inside an RBI policy window (from the open to 30 min after the statement) — as the live algos skip them">📅 RBI</button>
                <button type="button" id="bccBest" class="bc-run" title="Backtest every row, then search for the set whose combined book has the best net P&amp;L ÷ max drawdown, and tick only those">⚡ Optimize</button>
                <button type="button" id="bccCapBtn" class="bc-run bc-run-alt" title="The money needed to run the ticked rows live: the most premium ever open at once, plus the combined book's worst drawdown — and why">💰 Capital needed</button>
                <button type="button" id="bccRun" class="bc-run">Run combined</button>
              </div>
              <button class="bt-modal-close" id="bccClose" type="button">✕</button>
            </div>
            <div class="bt-modal-body bc-body">
              <div id="bccStrats"></div>
              <div id="bccNote" class="bc-note"></div>
              <div id="bccCap" class="bc-cap" style="display:none"></div>
              <div id="bccResults"></div>
            </div>
          </div>`;
        document.body.appendChild(modal);
        const b = window.BtScBoard || {};
        $('bccFrom').value = ($('startDate') || {}).value || b.start || '2020-01-01';
        $('bccTo').value = ($('endDate') || {}).value || b.end || '';
        $('bccClose').addEventListener('click', close);
        report = window.BtCombinedReport({
            box: $('bccResults'), rows: book, basis: () => basis, csvName: 'combined_candle_breakout.csv', groupLabel: 'Row',
            groups: () => defs.filter(d => selected.has(d.id) && state[d.id].trades.length),
            meta: () => `${selected.size} of ${defs.length} board rows · ${optionPnl() ? 'option P&L (real candles)' : 'index points × lot value'} · ${lots()} lot each`,
            empty: () => running ? 'Running the ticked rows — results appear as each one finishes…'
                : 'Tick rows above and press Run combined, or ⚡ Optimize to pick the set for you.',
        });
        $('bccBasis').addEventListener('change', (e) => { basis = e.target.value; applyBasis(); report.resetPage(); paintResults(); });
        window.BtSlipWire($('bccSlip'), () => { applyBasis(); report.resetPage(); paintResults(); });
        modal.addEventListener('click', (e) => { if (e.target === modal) close(); });
        document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && modal.style.display !== 'none') close(); });
        $('bccRun').addEventListener('click', () => {
            if (running) { cancelled = true; $('bccRun').textContent = 'Stopping…'; return; }
            runSet(defs.filter(d => selected.has(d.id)));
        });
        $('bccBest').addEventListener('click', () => {
            const todo = defs.filter(d => state[d.id].status !== 'done').length;
            if (todo > 12 && !confirm(`⚡ Optimize backtests every board row first: ${todo} still to run, one at a time` +
                (optionPnl() ? ', each pricing its option legs on Breeze (cached after)' : '') + '. Carry on?')) return;
            findBest();
        });
        $('bccRbi').addEventListener('click', () => window.BtRbi && window.BtRbi.show(rbiRows(), 'Combined — Candle Breakout'));
        $('bccCapBtn').addEventListener('click', () => {
            capOpen = !capOpen;
            $('bccCapBtn').classList.toggle('on', capOpen);
            $('bccCap').style.display = capOpen ? '' : 'none';
            paintCap();
        });
        $('bccStrats').addEventListener('change', (e) => {
            const id = e.target.dataset && e.target.dataset.sid;
            if (id) { e.target.checked ? selected.add(id) : selected.delete(id); }
            const tf = e.target.dataset && e.target.dataset.tf;
            if (tf) defs.filter(d => d.tf === tf).forEach(d => { e.target.checked ? selected.add(d.id) : selected.delete(d.id); });
            bestNote = '';
            report.resetPage(); paintStatus(); paintResults();
        });
    }

    let capOpen = false;
    function paintCap() {
        if (!capOpen || !modal) return;
        window.BtCombinedCapital($('bccCap'), defs.filter(d => selected.has(d.id) && state[d.id].trades.length)
            .map(d => ({ name: d.name, color: d.color, rows: state[d.id].trades })), { from: $('bccFrom').value, to: $('bccTo').value });
    }
    function paintResults() { if (report) report.paint(); paintCap(); }

    function rbiRows() {
        const out = [];
        defs.forEach(d => { if (selected.has(d.id)) (state[d.id].excluded || []).forEach(t => out.push(t)); });
        return out.sort((a, b) => String(a.entry_time).localeCompare(String(b.entry_time)));
    }
    function rbiLabel() {
        const b = $('bccRbi');
        if (!b) return;
        const ran = defs.some(d => selected.has(d.id) && state[d.id].status === 'done');
        b.textContent = ran ? `📅 RBI · ${rbiRows().length}` : '📅 RBI';
    }

    function paintStatus() {
        if (!modal) return;
        rbiLabel();
        const tfs = [...new Set(defs.map(d => d.tf))];
        $('bccStrats').innerHTML = tfs.map(tf => {
            const rows = defs.filter(d => d.tf === tf);
            const allOn = rows.every(d => selected.has(d.id));
            return `<div class="bc-strats"><label class="bc-chip" title="Tick or untick every ${esc(tf)} row"><input type="checkbox" data-tf="${esc(tf)}" ${allOn ? 'checked' : ''}><b>${esc(tf)}</b></label>` +
                rows.map(d => {
                    const s = state[d.id];
                    let tag = '';
                    if (s.status === 'running') tag = s.progress ? `pricing ${s.progress.done}/${s.progress.total}` : 'running…';
                    else if (s.status === 'done') tag = s.trades.length + ' trades';
                    else if (s.status === 'error') tag = 'failed';
                    else tag = '#' + d.rank;
                    return `<label class="bc-chip ${s.status}" title="${esc(s.msg || s.warning || 'Board row #' + d.rank + ' · ' + d.interval)}">
                        <input type="checkbox" data-sid="${esc(d.id)}" ${selected.has(d.id) ? 'checked' : ''}>
                        <i style="background:${d.color}"></i><b>${esc(d.name.slice(d.tf.length + 3))}</b><span>${esc(tag)}</span></label>`;
                }).join('') + '</div>';
        }).join('');
        const notes = [];
        if (bestNote) notes.push(`<b>${esc(bestNote)}</b>`);
        defs.forEach(d => {
            const s = state[d.id];
            if (s.status === 'error') notes.push(`<b>${esc(d.name)}</b>: ${esc(s.msg)}`);
            else if (s.status === 'done' && s.unpriced) notes.push(`<b>${esc(d.name)}</b>: option premiums unavailable — index points × lot value.`);
            else if (s.status === 'done' && s.warning && selected.has(d.id)) notes.push(`<b>${esc(d.name)}</b>: ${esc(s.warning)}`);
        });
        $('bccNote').innerHTML = notes.join('<br>');
    }

    function open() {
        if (!syncDefs()) {
            if (window.showNotification) window.showNotification('Run ⚡ Find Best Params first — Combined merges the rows of its boards.', 'warning');
            return;
        }
        if (!modal) build();
        setButtons(); paintStatus(); paintResults();
        modal.style.display = 'flex';
        document.body.style.overflow = 'hidden';
    }
    function close() {
        modal.style.display = 'none';
        document.body.style.overflow = '';
    }

    window.BtScCombined = { open };
})();

// ⚡ The Combined popup's Optimize search. `rows` = [{ trades: [[entryIso, pnl], …] }, …] (one per
// candidate row); `minWin` = the Win % box. A merged book is every picked row's trades in entry order —
// the same book BtCombinedReport draws — and a trade wins when its pnl > 0, as the report counts it.
// Returns the Pareto front of the combinations that reach minWin: none of them is beaten on net (higher), max
// drawdown (lower), win rate AND the share of positive months (higher; 2026-12-07, the user: "find the best score
// that contains max month should be in positive") together by another qualifying combination. A month counts when
// the book has a trade in it (as the Month by month table), positive when its net > 0: `up` of `mo` months.
//   Every combination is checked when 2^rows × trades is small enough (`exhaustive: true`); past that
//   it is a beam search (all singles, then the best `beam` sets each grown by every other row).
//   The beam (2026-12-10; 628 rows / 312k trades took hours, every trade replayed for every set): a set of up to
//   EXACT_TRADES trades is walked trade for trade (its base's trades merged with the new row's); a bigger one is first
//   SCREENED on daily closes (~1,700 steps), and the leaders of each aim are then replayed trade for trade. Only exact
//   figures are ever kept, offered or shown. Past GROW_FROM rows a step adds the base's best few rows by one aim at
//   once (size ÷ 32), not one. The work runs in Web Workers, so the
//   page stays alive; without them (or in a test) the same code runs in the page.
window.BtCombCore = function () {
    let m, grp, T, D, M, ri, val, mo, dayCum, mNetOf, mHitOf, nT, nW, h1, h2, minWin, exactTrades, sel, mN, mH, pos, front = [];
    // minRet > 0: a set qualifies only when net ÷ yrs ÷ (most premium open at once + max DD) reaches it. er / ed = every
    // buy (+premium ₹) and sale (−) in time order, dayP = each row's most open on each day. `top` = the best by return.
    const END = 2147483647, TOP = 25;
    let minRet, yrs, er, ed, dayP, epos, top = [];
    function init(d) {
        ({ m, grp, T, D, M, ri, val, mo, dayCum, mNetOf, mHitOf, nT, nW, h1, h2, minWin, exactTrades, minRet, yrs, er, ed, dayP } = d);
        front = []; top = [];
        if (minRet > 0) {
            const cnt = new Int32Array(m), z = new Int32Array(m);
            for (let k = 0; k < er.length; k++) cnt[er[k]]++;
            epos = Array.from({ length: m }, (_, j) => new Int32Array(cnt[j]));
            for (let k = 0; k < er.length; k++) epos[er[k]][z[er[k]]++] = k;
        }
        pos = Array.from({ length: m }, (_, j) => new Int32Array(nT[j]));       // each row's places in the merged book
        const at = new Int32Array(m);
        for (let k = 0; k < T; k++) pos[ri[k]][at[ri[k]]++] = k;
        sel = new Uint8Array(m); mN = new Float64Array(M); mH = new Uint8Array(M);
    }
    const okOf = (w, n) => n > 0 && w * 100 >= minWin * n - 1e-9;
    const retOf = (net, peak, dd) => peak + dd > 0 ? net / yrs / (peak + dd) : 0;
    const retOk = (ret) => !(minRet > 0) || ret >= minRet - 1e-9;
    function offerTop(ret, net, n, make) {
        if (!(net > 0) || (top.length >= TOP && ret <= top[top.length - 1].ret)) return;
        const idx = make(), id = idx.join();
        if (top.some(x => x.id === id)) return;
        top.push({ ret, id, idx }); top.sort((a, b) => b.ret - a.ret); top.length = Math.min(top.length, TOP);
    }
    // A quarter of the beam is the best net ÷ DD, a quarter the highest net, a quarter the highest win rate and a
    // quarter the most positive months (then net ÷ DD), so every aim is grown.
    // Under a minimum return, a set short of it is worth only its return: the beam climbs to the bar first, then grows
    // the four aims among the sets that clear it.
    function key(a, net, dd, up, mos, n, w, ret) {
        const ok = okOf(w, n);
        if (ok && !retOk(ret)) return ret * 1e6;
        if (a === 0) return ok ? 1e12 + (dd > 0 ? net / dd : net * 1e3) : w / n * 1e6 + net / 1e6;
        if (a === 1) return ok ? 1e12 + net : w / n * 1e6 + net / 1e6;
        if (a === 2) return (ok ? 1e12 : 0) + w / n * 1e6 + net / 1e6;
        return (ok ? 1e12 : 0) + (mos ? up / mos : 0) * 1e6 + (dd > 0 ? Math.min(net / dd, 999) : 999);
    }
    // The set's own book, every trade in entry order: the figures that are kept and shown.
    function exact(idx) {
        sel.fill(0); mN.fill(0); mH.fill(0);
        let n = 0, wins = 0, cum = 0, peak = 0, dd = 0, up = 0, months = 0;
        for (const j of idx) { sel[j] = 1; n += nT[j]; wins += nW[j]; }
        for (let k = 0; k < T; k++) {
            if (!sel[ri[k]]) continue;
            const v = val[k];
            cum += v; mN[mo[k]] += v; mH[mo[k]] = 1;
            if (cum > peak) peak = cum; else if (peak - cum > dd) dd = peak - cum;
        }
        for (let j = 0; j < M; j++) if (mH[j]) { months++; if (mN[j] > 1e-9) up++; }
        let ret = 0;
        if (minRet > 0) {
            let cur = 0, pk = 0;
            for (let k = 0; k < ed.length; k++) if (sel[er[k]]) { cur += ed[k]; if (cur > pk) pk = cur; }
            ret = retOf(cum, pk, dd);
            if (okOf(wins, n)) offerTop(ret, cum, n, () => [...idx].sort((x, y) => x - y));
        }
        return { idx, net: cum, dd, up, mo: months, n, wins, ret, ok: okOf(wins, n) && retOk(ret) };
    }
    // The sets met while scanning on exact trades that nothing else met here beats on all four aims; handed over at the
    // end. The last one that beat a newcomer is tried first, so most newcomers cost one look.
    function offer(net, dd, up, mos, n, w, make) {
        if (!(net > 0) || !okOf(w, n)) return;
        const win = w / n * 100, pc = mos ? up / mos * 100 : 0;
        for (let i = 0; i < front.length; i++) {
            const a = front[i];
            if (a.net >= net - 1e-6 && a.dd <= dd + 1e-6 && a.win >= win - 1e-9 && a.upPct >= pc - 1e-9) {
                if (i) { front[i] = front[i >> 1]; front[i >> 1] = a; }
                return;
            }
        }
        let k = 0;
        for (const a of front) if (!(net >= a.net && dd <= a.dd && win >= a.win && pc >= a.upPct)) front[k++] = a;
        front.length = k;
        front.push({ idx: make(), net, dd, up, mo: mos, n, wins: w, win, upPct: pc });
    }
    // Every base grown by every other row → this part's `want` best new sets of each aim. The same set is reached from
    // several bases: one id per set (a sum of its rows' random numbers), whatever the order it was built in.
    function scan(bases, grow, want) {
        const B = new Float64Array(D), K = [0, 1, 2, 3].map(() => new Float64Array(m)), inB = new Uint8Array(m), inG = new Uint8Array(grp ? m : 0);
        const tops = [0, 1, 2, 3].map(() => ({ l: [], floor: -Infinity }));
        const trim = (t) => {
            const by = new Map();
            t.l.forEach(x => by.set(x.id, x));
            t.l = [...by.values()].sort((x, y) => y.k - x.k).slice(0, want);
            if (t.l.length === want) t.floor = t.l[want - 1].k;
        };
        const put = (a, k, id, idx, add, c) => {
            const t = tops[a];
            if (k <= t.floor) return;
            t.l.push({ k, id, idx, add, c });
            if (t.l.length >= want * 4) trim(t);
        };
        let evals = 0;
        for (const idx of bases) {
            B.fill(0); mN.fill(0); mH.fill(0); inB.fill(0);
            if (grp) {      // the rows of a group the set already holds are out, as the set's own are
                inG.fill(0);
                for (const j of idx) inG[grp[j]] = 1;
                for (let j = 0; j < m; j++) if (inG[grp[j]]) inB[j] = 1;
            }
            let n = 0, w = 0, net0 = 0, a1 = 0, a2 = 0;
            for (const j of idx) {
                inB[j] = 1; n += nT[j]; w += nW[j]; a1 = (a1 + h1[j]) >>> 0; a2 = (a2 + h2[j]) >>> 0;
                net0 += dayCum[j * D + D - 1];
                const q = j * M;
                for (let x = 0; x < M; x++) { mN[x] += mNetOf[q + x]; mH[x] |= mHitOf[q + x]; }
            }
            const exactly = n <= exactTrades, capped = minRet > 0;
            let eb, ev, pk0 = 0, ub0 = 0, PB;
            if (capped) {           // the base's own buys and sales, and the most it holds at once
                let ne = 0, z = 0, cur = 0;
                for (const j of idx) ne += epos[j].length;
                eb = new Int32Array(ne + 1); ev = new Float64Array(ne);
                for (const j of idx) { eb.set(epos[j], z); z += epos[j].length; }
                eb[ne] = END; eb.sort();
                for (let i = 0; i < ne; i++) { cur += ev[i] = ed[eb[i]]; if (cur > pk0) pk0 = cur; }
                if (!exactly) {
                    PB = new Float64Array(D);
                    for (const j of idx) for (let d = 0, o = j * D; d < D; d++) PB[d] += dayP[o + d];
                    for (let d = 0; d < D; d++) if (PB[d] > ub0) ub0 = PB[d];
                }
            }
            let bp, bv;
            if (exactly) {
                bp = new Int32Array(n + 1); bv = new Float64Array(n);
                let z = 0;
                for (const j of idx) { bp.set(pos[j], z); z += nT[j]; }
                bp[n] = 2147483647; bp.sort();
                for (let i = 0; i < n; i++) bv[i] = val[bp[i]];
            } else for (const j of idx) { const o = j * D; for (let d = 0; d < D; d++) B[d] += dayCum[o + d]; }
            for (let j = 0; j < m; j++) {
                if (inB[j]) continue;
                const q = j * M;
                let peak = 0, dd = 0, up = 0, months = 0, c = 0;
                if (exactly) {
                    const pj = pos[j];
                    let i = 0;
                    for (let r = 0; r <= pj.length; r++) {
                        const stop = r < pj.length ? pj[r] : 2147483647;
                        for (; bp[i] < stop; i++) { c += bv[i]; if (c > peak) peak = c; else if (peak - c > dd) dd = peak - c; }
                        if (r < pj.length) { c += val[stop]; if (c > peak) peak = c; else if (peak - c > dd) dd = peak - c; }
                    }
                } else {
                    const o = j * D;
                    for (let d = 0; d < D; d++) {
                        c = B[d] + dayCum[o + d];
                        if (c > peak) peak = c; else if (peak - c > dd) dd = peak - c;
                    }
                }
                for (let x = 0; x < M; x++) if (mH[x] | mHitOf[q + x]) { months++; if (mN[x] + mNetOf[q + x] > 1e-9) up++; }
                const net = exactly ? c : net0 + dayCum[j * D + D - 1], n1 = n + nT[j], w1 = w + nW[j];
                evals++;
                let ret = 0;
                if (capped) {
                    let pk = pk0;
                    if (exactly) {
                        // short of the bar (and of the best returns) even on the base's own premium: no need to merge
                        const most = retOf(net, pk0, dd);
                        if (most >= minRet || top.length < TOP || most > top[top.length - 1].ret || grow === 1) {
                            const ej = epos[j];
                            let i = 0, cur = 0;
                            for (let r = 0; r <= ej.length; r++) {
                                const stop = r < ej.length ? ej[r] : END;
                                for (; eb[i] < stop; i++) { cur += ev[i]; if (cur > pk) pk = cur; }
                                if (r < ej.length) { cur += ed[stop]; if (cur > pk) pk = cur; }
                            }
                        }
                    } else {        // each day's most-open summed over the rows overstates alike for the base and the new set
                        let ub = 0;
                        for (let d = 0, o = j * D; d < D; d++) { const v = PB[d] + dayP[o + d]; if (v > ub) ub = v; }
                        pk = ub0 > 0 ? pk0 * ub / ub0 : ub;
                    }
                    ret = retOf(net, pk, dd);
                    if (exactly && okOf(w1, n1)) offerTop(ret, net, n1, () => idx.concat(j).sort((x, y) => x - y));
                }
                if (exactly && retOk(ret)) offer(net, dd, up, months, n1, w1, () => idx.concat(j).sort((x, y) => x - y));
                if (grow > 1) { for (let a = 0; a < 4; a++) K[a][j] = key(a, net, dd, up, months, n1, w1, ret); continue; }
                const id = ((a1 + h1[j]) >>> 0) * 2097152 + (((a2 + h2[j]) >>> 0) & 2097151);
                for (let a = 0; a < 4; a++) {
                    const k = key(a, net, dd, up, months, n1, w1, ret);
                    if (k > tops[a].floor) put(a, k, id, idx, [j], exactly ? { net, dd, up, mo: months, n: n1, wins: w1, ret, ok: okOf(w1, n1) && retOk(ret) } : null);
                }
            }
            if (grow > 1) for (let a = 0; a < 4; a++) {
                const add = [];
                for (let j = 0; j < m; j++) if (!inB[j]) add.push(j);
                add.sort((x, y) => K[a][y] - K[a][x]);
                if (grp) {
                    const had = new Set();
                    let z = 0;
                    for (let i = 0; i < add.length && z < grow; i++) if (!had.has(grp[add[i]])) { had.add(grp[add[i]]); add[z++] = add[i]; }
                    add.length = z;
                } else add.length = Math.min(add.length, grow);
                if (!add.length) continue;
                let i1 = a1, i2 = a2;
                for (const j of add) { i1 = (i1 + h1[j]) >>> 0; i2 = (i2 + h2[j]) >>> 0; }
                put(a, K[a][add[0]], i1 * 2097152 + (i2 & 2097151), idx, add, null);
            }
        }
        const out = tops.map(t => { trim(t); return t.l.map(x => ({ k: x.k, id: x.id, c: x.c, idx: x.idx.concat(x.add).sort((p, q) => p - q) })); });
        return { out, evals };
    }
    return { init, key, run: (msg) => msg.init ? init(msg.init) : msg.front ? { front, top } : msg.scan ? scan(msg.scan, msg.grow, msg.want) : msg.sets.map(exact) };
};
// The search's workers: one BtCombCore each, all but two of the machine's cores (the live app may share it), 8 at most.
window.BtCombPool = function (data) {
    const here = () => {
        const core = window.BtCombCore(); core.init(data);
        return { end() {}, all: async (body) => [core.run(body)], async map(list, msg) {           // no workers: in the page, a little at a time
            const out = [];
            for (let i = 0; i < list.length; i += 5) {
                out.push(core.run(msg(list.slice(i, i + 5))));
                await new Promise(r => setTimeout(r, 0));
            }
            return out;
        } };
    };
    if (typeof Worker === 'undefined' || typeof Blob === 'undefined') return here();
    let ws = [], spare = null;
    const url = URL.createObjectURL(new Blob([`const core = (${window.BtCombCore.toString()})();
        onmessage = (e) => { const r = core.run(e.data); if (!e.data.init) postMessage(r); };`], { type: 'text/javascript' }));
    const end = () => { ws.forEach(w => w.terminate()); ws = []; URL.revokeObjectURL(url); };
    try {
        const n = Math.max(1, Math.min(8, (navigator.hardwareConcurrency || 4) - 2));
        for (let i = 0; i < n; i++) { const w = new Worker(url); ws.push(w); w.postMessage({ init: data }); }
    } catch (e) { end(); return here(); }
    const ask = (w, body) => new Promise((ok, bad) => {
        w.onmessage = (e) => ok(e.data);
        w.onerror = (e) => { if (e.preventDefault) e.preventDefault(); bad(new Error(e.message || 'worker failed')); };
        w.postMessage(body);
    });
    return { end, all: (body) => spare ? spare.all(body) : Promise.all(ws.map(w => ask(w, body))), async map(list, msg) {
        if (spare) return spare.map(list, msg);
        const out = [], size = Math.max(1, Math.ceil(list.length / (ws.length * 3)));    // small parts: an idle worker takes the next
        let at = 0;
        try {
            await Promise.all(ws.map(async (w) => {
                while (at < list.length) { const i = at; at += size; out[i / size] = await ask(w, msg(list.slice(i, i + size))); }
            }));
            return out;
        } catch (e) { console.warn('⚡ Optimize workers unavailable, searching in the page:', e); end(); spare = here(); return spare.map(list, msg); }
    } };
};
// The highest-return sets BtCombSearch found, improved until no strategy added, dropped or swapped for another raises the best
// (2026-12-16: on 399 strategies two swaps still took 1,474 % a year to 1,487 %). Every set met on the way can join the 25
// returned, each with its full figures. rows = [{ trades: [[entry, pnl, exit, premium ₹], …] }], yrs = From → To in years.
window.BtRetPolish = async function (rows, yrs, top, maxMs = 20000) {
    const m = rows.length, ev = [], pe = [], KEEP = 25, t0 = performance.now();
    if (!top.length || !(yrs > 0)) return top;
    rows.forEach((r, i) => r.trades.forEach(([t, v, x, c]) => { ev.push([t, i, Number(v) || 0]); if (c > 0 && t) pe.push([t, i, c], [x || t, i, -c]); }));
    ev.sort((a, b) => a[0] < b[0] ? -1 : a[0] > b[0] ? 1 : a[1] - b[1]);
    pe.sort((a, b) => a[0] < b[0] ? -1 : a[0] > b[0] ? 1 : (a[2] > 0) - (b[2] > 0));
    const ei = Uint16Array.from(ev, x => x[1]), e = Float64Array.from(ev, x => x[2]), pi = Uint16Array.from(pe, x => x[1]), p = Float64Array.from(pe, x => x[2]);
    const s = new Uint8Array(m), best = new Map();
    let floor = -Infinity;
    const ids = () => { const o = []; for (let i = 0; i < m; i++) if (s[i]) o.push(i); return o; };
    const ret = () => {
        let c = 0, hi = 0, dd = 0, open = 0, pk = 0;
        for (let k = 0; k < e.length; k++) if (s[ei[k]]) { c += e[k]; if (c > hi) hi = c; else if (hi - c > dd) dd = hi - c; }
        if (!(c > 0)) return 0;
        for (let k = 0; k < p.length; k++) if (s[pi[k]]) { open += p[k]; if (open > pk) pk = open; }
        const v = pk + dd > 0 ? c / yrs / (pk + dd) : 0;
        if (v > floor) {
            const idx = ids();
            best.set(idx.join(), { idx, ret: v });
            if (best.size > KEEP * 3) {
                const l = [...best].sort((a, b) => b[1].ret - a[1].ret).slice(0, KEEP);
                best.clear(); l.forEach(([q, x]) => best.set(q, x)); floor = l[l.length - 1][1].ret;
            }
        }
        return v;
    };
    for (const from of top.slice(0, 5)) {
        s.fill(0); from.idx.forEach(i => { s[i] = 1; });
        let b = ret(), better = true;
        while (better && performance.now() - t0 < maxMs) {
            better = false;
            for (let i = 0; i < m; i++) { s[i] ^= 1; const v = ret(); if (v > b + 1e-9) { b = v; better = true; } else s[i] ^= 1; }
            for (let i = 0; i < m && !better; i++) {
                if (!s[i]) continue;
                s[i] = 0;
                for (let j = 0; j < m; j++) {
                    if (s[j] || j === i) continue;
                    s[j] = 1;
                    const v = ret();
                    if (v > b + 1e-9) { b = v; better = true; break; }
                    s[j] = 0;
                }
                if (!better) s[i] = 1;
                if ((i & 7) === 0) await new Promise(r => setTimeout(r, 0));
            }
        }
    }
    top.forEach(x => best.set(x.idx.join(), x));
    return [...best.values()].sort((a, b) => b.ret - a.ret).slice(0, KEEP).map(x => {
        s.fill(0); x.idx.forEach(i => { s[i] = 1; });
        const months = new Map();
        let c = 0, hi = 0, dd = 0, n = 0, wins = 0;
        ev.forEach(([t, i, v]) => {
            if (!s[i]) return;
            n++; if (v > 0) wins++;
            c += v; if (c > hi) hi = c; else if (hi - c > dd) dd = hi - c;
            const k = String(t).slice(0, 7); months.set(k, (months.get(k) || 0) + v);
        });
        const mo = months.size, up = [...months.values()].filter(v => v > 1e-9).length;
        return { idx: x.idx, ret: x.ret, net: c, dd, up, mo, n, wins, upPct: mo ? up / mo * 100 : 0 };
    });
};
// 🏆 All-round (2026-12-08, the user): EVERY month positive first (a set with a losing month is not a candidate; if no
// set has one, the sets with the most months positive), then ranked on seven aims with equal weight, each a rank
// percentile among those candidates (1 = best): net ₹ high, total capital needed low, max DD low, avg return a year
// high, worst trade small, win % high, and trades "less or medium" — at or under the candidates' median scores 1,
// above it falls with its rank. Capital needs a replay of each set, so a big pool is first cut to the best 250 on the
// cheap aims (net, DD, worst, win %, trades).
// front = the search's sets with their `worst` trade; capOf(set) → ₹, yrOf(set) → net a year ÷ capital. Sets c.yr and c.ar on those ranked.
// 🎯 The sets that need at most `cap` ₹ of capital and earn at least `net` ₹ (2026-12-31, the user: "max capital below 1L and P&L above 10L").
// rows[i] = { trades: [entry, pnl ₹, exit, premium ₹] }. A set is some of the rows and a limit on trades open at once
// (0 = none): while that many are open a new trade is skipped, as the report's Max open does. Capital = most premium open at
// once + max drawdown, on the trades taken. Climbs from many random starts (always the same ones): first to both targets, then on Score
// among the sets that keep to them. ret (with last = [from, to]): also the least BtYearReturn of the trades entered in `last`. Any rows may go together, also several of one index and timeframe: Max open is what limits the size.
window.BtTargets = async function (rows, { cap, net, ret = 0, last = null, limits = [0, 4, 3, 2], evals = 90000, onProgress = () => {} }) {
    const ev = [];
    rows.forEach((r, i) => r.trades.forEach(([t, v, x, c]) => ev.push([t, x || t, i, Number(v) || 0, Number(c) || 0])));
    ev.sort((a, b) => a[0] < b[0] ? -1 : a[0] > b[0] ? 1 : a[2] - b[2]);
    const rank = new Map([...new Set(ev.flatMap(e => [e[0], e[1]]))].sort().map((t, i) => [t, i])), months = [...new Set(ev.map(e => e[0].slice(0, 7)))], mAt = new Map(months.map((m, i) => [m, i]));
    const T = ev.length, N = rows.length, at = Int32Array.from(ev, e => rank.get(e[0])), out = Int32Array.from(ev, e => rank.get(e[1])), who = Uint16Array.from(ev, e => e[2]), late = Uint8Array.from(ev, e => last && e[0].slice(0, 10) >= last[0] && e[0].slice(0, 10) <= last[1] ? 1 : 0), val = Float64Array.from(ev, e => e[3]),
        cost = Float64Array.from(ev, e => e[4]), mon = Uint16Array.from(ev, e => mAt.get(e[0].slice(0, 7))), sel = new Uint8Array(N), ox = new Int32Array(T), oc = new Float64Array(T);
    const read = (idx, limit, each) => {
        sel.fill(0); idx.forEach(i => { sel[i] = 1; });
        let open = 0, held = 0, peak = 0, sum = 0, hi = 0, dd = 0, n = 0, wins = 0, net3 = 0;
        for (let k = 0; k < T; k++) {
            if (!sel[who[k]]) continue;
            for (let j = 0; j < open;) if (ox[j] <= at[k]) { held -= oc[j]; open--; ox[j] = ox[open]; oc[j] = oc[open]; } else j++;
            if (limit && open >= limit) continue;
            ox[open] = out[k]; oc[open++] = cost[k]; held += cost[k];
            if (held > peak) peak = held;
            sum += val[k]; n++; if (val[k] > 0) wins++;
            if (late[k]) net3 += val[k];
            if (sum > hi) hi = sum; else if (hi - sum > dd) dd = hi - sum;
            if (each) each(k);
        }
        return { net: sum, dd, n, wins, net3, cap: peak + dd };
    };
    const yr3 = (c) => { const y = last && window.BtYearReturn(c.net3, c.cap, last[0], last[1]); return y ? y.x : 0; }, need = last ? ret : 0;
    const ok = (c) => c.cap <= cap && c.net >= net && yr3(c) >= need, score = (c) => c.net / Math.max(c.dd, 1) * c.wins / Math.max(c.n, 1);
    const worth = (c) => ok(c) ? 1e12 + score(c) : need ? Math.min(1, c.net / Math.max(net, 1)) + Math.min(1, yr3(c) / need) - 4 * Math.max(0, c.cap / Math.max(cap, 1) - 1) : c.net - 40 * Math.max(0, c.cap - cap);
    let seed = 7;
    const rnd = (n) => { seed = (Math.imul(seed, 1103515245) + 12345) >>> 0; return Math.floor(seed / 4294967296 * n); };
    const mix = (a) => { for (let i = a.length - 1; i > 0; i--) { const j = rnd(i + 1); [a[i], a[j]] = [a[j], a[i]]; } return a; };
    const found = new Map();
    let done = 0;
    const look = async (idx, limit) => {
        if (++done % 1500 === 0) { onProgress(Math.min(1, done / evals)); await new Promise(r => setTimeout(r, 0)); }
        const c = read(idx, limit);
        if (c.cap <= cap && c.net > 0) { const s = [...idx].sort((a, b) => a - b); found.set(limit + '|' + s.join(), { idx: s, maxOpen: limit, ...c }); }
        return worth(c);
    };
    for (let turn = 0; done < evals; turn++) {
        const limit = limits[turn % limits.length], stop = done + evals / limits.length;       // no climb eats the others' share
        let idx = [rnd(N)], now = await look(idx, limit), better = true;
        while (better && done < Math.min(evals, stop)) {
            better = false;
            const moves = [];
            for (let i = 0; i < N; i++) if (!idx.includes(i)) {
                moves.push([...idx, i]);
                idx.forEach(j => moves.push(idx.map(x => x === j ? i : x)));
            }
            if (idx.length > 1) idx.forEach(j => moves.push(idx.filter(x => x !== j)));
            for (const m of mix(moves)) {
                if (done >= evals) break;
                const v = await look(m, limit);
                if (v > now + 1e-9) { idx = m; now = v; better = true; break; }
            }
        }
    }
    const all = [...found.values()];
    const met = all.some(ok);
    const top = all.filter(c => !met || ok(c)).sort((a, b) => met ? score(b) - score(a) : worth(b) - worth(a)).slice(0, 5);
    return { met, rows: top.map(c => {         // the rest of the grid's figures, on the trades taken
        const by = new Map(); let worst = 0;
        read(c.idx, c.maxOpen, k => { by.set(mon[k], (by.get(mon[k]) || 0) + val[k]); worst = Math.min(worst, val[k]); });
        const up = [...by.values()].filter(v => v > 1e-9).length;
        return { ...c, worst, up, mo: by.size, upPct: up / by.size * 100 };
    }) };
};

// 🏅 Best on all six (2026-12-31, the user: "low capital, high Net P&L, less trades, high win rate, low max DD, low worst trade"): the
// sets that earn at least 60 % of the highest net found (else one small row wins on five of the six), ranked on the six points
// with equal weight, each a rank among those sets. No month rule: 🏆 All-round keeps only the sets with the most months
// positive, and those were large, with the drawdown and capital that go with it.
window.BtSixPoints = function (front, capOf) {
    const floor = 0.6 * Math.max(...front.map(c => c.net)), pool = front.filter(c => c.net >= floor);
    if (!pool.length || !(floor > 0)) return { rows: [], pool: 0 };
    const total = new Map(pool.map(c => [c, 0]));
    [c => c.net, c => -capOf(c), c => -c.n, c => c.wins / c.n, c => -c.dd, c => c.worst].forEach(f => {
        const v = pool.map(f).sort((a, b) => a - b), below = new Map();       // equal values share a rank
        v.forEach((x, i) => { if (!below.has(x)) below.set(x, i); });
        pool.forEach(c => total.set(c, total.get(c) + below.get(f(c))));
    });
    return { rows: [...pool].sort((a, b) => total.get(b) - total.get(a) || b.net - a.net).slice(0, 5), pool: pool.length };
};

window.BtAllRound = function (front, capOf, yrOf, minRet) {
    const traded = front.filter(c => c.mo > 0);
    if (!traded.length) return { rows: [], all: true, pool: 0 };
    let pool = traded.filter(c => c.up === c.mo);
    const all = pool.length > 0;
    if (!all) { const best = Math.max(...traded.map(c => c.upPct || 0)); pool = traded.filter(c => (c.upPct || 0) >= best - 1e-9); }
    const n0 = pool.length;
    const pr = (list, f) => {                       // rank percentile, higher f = better = 1
        const m = new Map(), srt = [...list].sort((a, b) => f(a) - f(b));
        srt.forEach((c, i) => m.set(c, list.length > 1 ? i / (list.length - 1) : 1));
        return m;
    };
    const tradeAim = (list) => {
        const med = [...list.map(c => c.n)].sort((a, b) => a - b)[Math.floor((list.length - 1) / 2)];
        const r = pr(list, c => -c.n);
        return (c) => c.n <= med ? 1 : r.get(c);
    };
    const cheap = (list) => {
        const a = [pr(list, c => c.net), pr(list, c => -c.dd), pr(list, c => c.worst), pr(list, c => c.win)], t = tradeAim(list);
        return (c) => (a.reduce((s, m) => s + m.get(c), 0) + t(c)) / 5;
    };
    if (pool.length > 250) { const f = cheap(pool); pool = [...pool].sort((a, b) => f(b) - f(a)).slice(0, 250); }
    pool.forEach(c => { c.yr = yrOf(c); });
    if (minRet) pool = pool.filter(c => c.yr >= minRet - 1e-6);
    const aims = [pr(pool, c => c.net), pr(pool, c => -capOf(c)), pr(pool, c => -c.dd), pr(pool, c => c.yr),
                  pr(pool, c => c.worst), pr(pool, c => c.win)];
    const t = tradeAim(pool);
    pool.forEach(c => { c.ar = (aims.reduce((s, m) => s + m.get(c), 0) + t(c)) / 7 * 100; });
    return { rows: [...pool].sort((a, b) => b.ar - a.ar).slice(0, 5), all, pool: n0 };
};

// rows[i].group (2026-12-21, 🏆 All symbols of Renko SuperTrend): a set never holds two rows of one group.
window.BtCombSearch = async function (rows, opts = {}) {
    const names = new Map(), grp = rows.some(r => r.group != null) ? Uint16Array.from(rows, (r, i) => { const g = r.group ?? '#' + i; if (!names.has(g)) names.set(g, names.size); return names.get(g); }) : null;
    const most = grp ? names.size : rows.length;                // rows a set can hold
    const minWin = Number(opts.minWin) || 0, W = opts.beam || 150;
    const budget = opts.budget || 1.5e9, onProgress = opts.onProgress || (() => {});
    const m = rows.length;
    // minRet (with yrs): only sets whose net a year ÷ capital (BtCapitalNeeder's: most premium open at once + max DD) reaches it.
    // Its trades are [entry, pnl, exit, premium ₹]. `top` = the 25 highest returns met, whether or not they reach it.
    const minRet = opts.yrs > 0 ? Number(opts.minRet) || 0 : 0, yrs = opts.yrs || 0, tops = new Map();
    const ev = [], pe = [];
    if (minRet > 0) {
        rows.forEach((r, i) => r.trades.forEach(([t, , x, cost]) => { if (cost > 0 && t) pe.push([t, i, cost], [x || t, i, -cost]); }));
        pe.sort((a, b) => a[0] < b[0] ? -1 : a[0] > b[0] ? 1 : (a[2] > 0) - (b[2] > 0));
    }
    const er = Uint16Array.from(pe, x => x[1]), ed = Float64Array.from(pe, x => x[2]);
    const offerTop = (x) => { const k = x.idx.join(); if (!tops.has(k)) tops.set(k, x); };
    rows.forEach((r, i) => r.trades.forEach(([t, v]) => ev.push([t, i, Number(v) || 0])));
    ev.sort((a, b) => a[0] < b[0] ? -1 : a[0] > b[0] ? 1 : a[1] - b[1]);
    const T = ev.length, ri = new Uint16Array(T), val = new Float64Array(T);
    ev.forEach((e, k) => { ri[k] = e[1]; val[k] = e[2]; });
    // Month of each trade (its entry's YYYY-MM), as an index, for the positive-months count.
    const monthKeys = [...new Set(ev.map(e => String(e[0]).slice(0, 7)))].sort();
    const mIdx = new Map(monthKeys.map((k, i) => [k, i]));
    const mo = new Uint16Array(T), M = monthKeys.length;
    ev.forEach((e, k) => { mo[k] = mIdx.get(String(e[0]).slice(0, 7)); });
    const mNet = new Float64Array(M), mHit = new Uint8Array(M);
    const nT = rows.map(r => r.trades.length);
    const nW = rows.map(r => r.trades.filter(x => Number(x[1]) > 0).length);
    const sel = new Uint8Array(m);
    let evals = 0;
    const combPool = window.BtCombPool;
    const ddOf = () => {
        evals++;
        let cum = 0, peak = 0, dd = 0;
        mNet.fill(0); mHit.fill(0);
        for (let k = 0; k < T; k++) {
            if (!sel[ri[k]]) continue;
            cum += val[k];
            mNet[mo[k]] += val[k]; mHit[mo[k]] = 1;
            if (cum > peak) peak = cum; else if (peak - cum > dd) dd = peak - cum;
        }
        let up = 0, months = 0;
        for (let j = 0; j < M; j++) if (mHit[j]) { months++; if (mNet[j] > 1e-9) up++; }
        return { net: cum, dd, up, mo: months };
    };
    const ok = (w, n) => n > 0 && w * 100 >= minWin * n - 1e-9;
    const front = [];
    const offer = (c) => {
        // Four aims: more net, less drawdown, a higher win rate, more of its months positive. Kept unless another
        // combination is at least as good on all four.
        if (!(c.net > 0)) return;
        c.win = c.n ? c.wins / c.n * 100 : 0;
        c.upPct = c.mo ? c.up / c.mo * 100 : 0;
        for (const a of front)
            if (a.net >= c.net - 1e-6 && a.dd <= c.dd + 1e-6 && a.win >= c.win - 1e-9 && a.upPct >= c.upPct - 1e-9) return;
        for (let i = front.length - 1; i >= 0; i--)
            if (c.net >= front[i].net && c.dd <= front[i].dd && c.win >= front[i].win && c.upPct >= front[i].upPct) front.splice(i, 1);
        front.push(c);
    };
    let tick = performance.now();
    const breathe = async (done, of) => {
        if (performance.now() - tick < 40) return;
        onProgress(done, of);
        await new Promise(r => setTimeout(r, 0));
        tick = performance.now();
    };
    const exhaustive = m <= 24 && Math.pow(2, m) * Math.max(T, 1) <= budget;
    if (exhaustive) {
        const peakOf = () => { let cur = 0, pk = 0; for (let k = 0; k < ed.length; k++) if (sel[er[k]]) { cur += ed[k]; if (cur > pk) pk = cur; } return pk; };
        const single = rows.map((r, i) => { sel.fill(0); sel[i] = 1; return peakOf(); });
        sel.fill(0);
        let best = [];
        // Gray code: each step flips one row, so the trade/win counts are kept in O(1) and only the
        // combinations that reach the Win % box pay for a drawdown walk.
        const N = Math.pow(2, m), held = new Uint16Array(m);
        let w = 0, n = 0, twice = 0;               // twice: groups holding two rows or more
        for (let g = 1; g < N; g++) {
            const i = 31 - Math.clz32(g & -g);
            sel[i] ^= 1;
            const s = sel[i] ? 1 : -1;
            w += s * nW[i]; n += s * nT[i];
            if (grp) { const q = held[grp[i]] += s; if (s > 0 ? q === 2 : q === 1) twice += s; }
            if (!twice && ok(w, n)) {
                const r = ddOf();
                if (r.net > 0) {
                    const idx = [];
                    for (let j = 0; j < m; j++) if (sel[j]) idx.push(j);
                    if (minRet > 0) {
                        const floor = best.length < 25 ? 0 : best[best.length - 1].ret, reach = (pk) => pk + r.dd > 0 ? r.net / yrs / (pk + r.dd) : 0;
                        if (reach(Math.max(...idx.map(j => single[j]))) < Math.min(minRet, floor)) continue;     // cannot get there
                        const ret = reach(peakOf());
                        if (ret > floor) { best.push({ ret, idx }); best.sort((a, b) => b.ret - a.ret); best.length = Math.min(best.length, 25); }
                        if (ret < minRet - 1e-9) continue;
                    }
                    offer({ idx, net: r.net, dd: r.dd, up: r.up, mo: r.mo, n, wins: w });
                }
            }
            if ((g & 1023) === 0) await breathe(g, N);
        }
        best.forEach(offerTop);
    } else {
        // Each row's running net at every session's close, and its net and trades by month.
        const dayKeys = ev.map(e => String(e[0]).slice(0, 10)), days = new Map();
        dayKeys.forEach(k => { if (!days.has(k)) days.set(k, days.size); });
        const D = days.size, dayCum = new Float64Array(m * D), mNetOf = new Float64Array(m * M), mHitOf = new Uint8Array(m * M);
        for (let k = 0; k < T; k++) {
            dayCum[ri[k] * D + days.get(dayKeys[k])] += val[k];
            mNetOf[ri[k] * M + mo[k]] += val[k]; mHitOf[ri[k] * M + mo[k]] = 1;
        }
        for (let j = 0; j < m; j++) for (let d = 1; d < D; d++) dayCum[j * D + d] += dayCum[j * D + d - 1];
        const dayP = new Float64Array(minRet > 0 ? m * D : 0), open = new Float64Array(m);
        pe.forEach(([t, j, c]) => { open[j] += c; const d = days.get(String(t).slice(0, 10)); if (d !== undefined && open[j] > dayP[j * D + d]) dayP[j * D + d] = open[j]; });
        let sd = 1;                                     // a fixed seed: the same rows always give the same answer
        const rnd = () => { sd = (Math.imul(sd, 1664525) + 1013904223) >>> 0; return (Math.imul(sd ^ (sd >>> 15), 2246822519) ^ (sd >>> 7)) >>> 0; };
        const h1 = Uint32Array.from(rows, rnd), h2 = Uint32Array.from(rows, rnd);
        const data = { minRet, yrs, er, ed, dayP, m, grp, T, D, M, ri, val, mo, dayCum, mNetOf, mHitOf, nT, nW, h1, h2, minWin, exactTrades: opts.exactTrades || (m > 200 ? 4000 : 12000) };
        const pool = combPool(data), core = window.BtCombCore();
        core.init(data);
        const Q = Math.ceil(W / 4), GROW_FROM = opts.growFrom || 64;
        const growAt = (size) => size < GROW_FROM ? 1 : Math.ceil(size / 32);
        let steps = 1, step = 0;
        for (let z = 1; z < most; z += growAt(z)) steps++;
        const keyOf = (a, c) => core.key(a, c.net, c.dd, c.up, c.mo, c.n, c.wins, c.ret);
        const keep = (list) => {
            const out = [], inOut = new Set();
            for (let a = 0; a < 4; a++)
                list.map(c => [keyOf(a, c), c]).sort((x, y) => y[0] - x[0]).filter(x => !inOut.has(x[1])).slice(0, Q)
                    .forEach(x => { inOut.add(x[1]); out.push(x[1]); });
            return out;
        };
        try {
            const replay = async (sets) => {
                const got = (await pool.map(sets, (part) => ({ sets: part }))).flat();
                evals += got.length;
                got.forEach(c => { if (c.ok) offer(c); });
                return got;
            };
            let beam = keep(await replay(rows.map((r, j) => [j])));
            let best = Math.max(0, ...beam.map(c => keyOf(0, c))), bestNet = Math.max(0, ...beam.map(c => keyOf(1, c))), stale = 0;
            for (let size = 1; size < most && beam.length && stale < 4;) {
                const grow = growAt(size), want = W;
                const parts = await pool.map(beam.map(c => c.idx), (part) => ({ scan: part, grow, want }));
                const pick = new Map(), known = [];
                parts.forEach(p => { evals += p.evals; });
                for (let a = 0; a < 4; a++) {
                    const l = new Map();
                    parts.forEach(p => p.out[a].forEach(x => l.set(x.id, x)));
                    // figures read on every trade are final; of the screened ones twice the beam is replayed
                    let z = 0;
                    for (const x of [...l.values()].sort((p, q) => q.k - p.k).slice(0, want)) if (x.c || ++z <= Q * 2) pick.set(x.id, x);
                }
                pick.forEach((x, id) => { if (x.c) { known.push({ ...x.c, idx: x.idx }); pick.delete(id); } });
                beam = keep(known.concat(await replay([...pick.values()].map(x => x.idx))));
                const top = Math.max(0, ...beam.map(c => keyOf(0, c))), topNet = Math.max(0, ...beam.map(c => keyOf(1, c)));
                if (top > best + 1e-9 || topNet > bestNet + 1e-9) { best = Math.max(best, top); bestNet = Math.max(bestNet, topNet); stale = 0; }
                else stale++;
                size += grow;
                onProgress(++step, steps);
            }
            (await pool.all({ front: true })).forEach(x => { x.front.forEach(offer); x.top.forEach(offerTop); });
        } finally { pool.end(); }
    }
    front.sort((a, b) => a.dd - b.dd || b.net - a.net);
    const top = [...tops.values()].sort((a, b) => b.ret - a.ret).slice(0, 25).map(x => {      // each with its full figures
        sel.fill(0); let n = 0, w = 0;
        x.idx.forEach(j => { sel[j] = 1; n += nT[j]; w += nW[j]; });
        const r = ddOf();
        return { idx: x.idx, ret: x.ret, net: r.net, dd: r.dd, up: r.up, mo: r.mo, n, wins: w, upPct: r.mo ? r.up / r.mo * 100 : 0 };
    });
    return { front, top, exhaustive, evals, combos: exhaustive ? Math.pow(2, m) - 1 : evals, trades: T,
             maxWin: Math.max(0, ...rows.map((r, i) => nT[i] ? nW[i] / nT[i] * 100 : 0)) };
};
