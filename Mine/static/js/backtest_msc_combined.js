/* 🧩 Combined — 1-Min Scalping (/backtest, 2026-12-26, the user: "display the All best params of Nifty and Sensex. it should have
 * optimize button"). Find Best Params runs for NIFTY and for SENSEX on the form's other boxes; every row of both boards is listed with a tick
 * box, the ticked rows are merged into one account, and ⚡ Optimize tries every NIFTY row with every SENSEX row (and each alone).
 * The figures and the pair search are backtest_btst_combined.js's; the report is the shared BtCombinedReport. The boards are kept
 * in this browser (BtCache); Recalculate runs them again.
 */
(function () {
    'use strict';
    const SYMBOLS = ['NIFTY', 'SENSEX'], SINCE = { NIFTY: '2020-01-01', SENSEX: '2024-05-27' }, COLORS = { NIFTY: '#0b73b8', SENSEX: '#d97706' };
    const esc = (s) => String(s == null ? '' : s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
    const inr = (v) => (v < 0 ? '−₹' : '₹') + Math.abs(Math.round(v)).toLocaleString('en-IN');
    const tone = (v) => v > 0 ? 'bc-pos' : v < 0 ? 'bc-neg' : '';
    const r2 = (v) => Math.round((v + Number.EPSILON * Math.sign(v)) * 100) / 100;
    const stamp = (m) => new Date(m * 60000).toISOString().slice(0, 19).replace('T', ' ');
    const dmy = (iso) => iso.split('-').reverse().join('-');

    /** A board row's trades as the shared report reads them. A sold option blocks the margin box, a bought one its price. */
    function tradesOf(data, row, sid, body) {
        const out = [], b = row.book || [];
        for (let i = 0; i < b.length; i += 4) {
            const [symbol, act, type, strike, at, ep] = data.sales[b[i]], xp = b[i + 2], qty = data.qty[symbol];
            const gross = r2(r2(act === 'SELL' ? ep - xp : xp - ep) * qty), net = r2(gross - data.brokerage);
            const cap = act === 'SELL' ? body.capital_per_lot * body.lots : ep * qty;
            out.push({ sid, sname: sid, color: COLORS[symbol], symbol, side: `${type} ${act === 'SELL' ? 'sold' : 'bought'}`, strike, entry: stamp(at), exit: stamp(b[i + 1]), ep, xp,
                lots: body.lots, lotSize: qty / body.lots, prem: cap / qty, cap, gross, brok: data.brokerage, nb: net, net, slip: 0, reason: data.reasons[b[i + 3]], at, out: b[i + 1] });
        }
        return out;
    }
    window.MscCombinedTrades = tradesOf;          // the test reads it

    const SIDE = (r) => r.action === 'both' ? { both: 'All', pe: 'Above SMA', ce: 'Below SMA' }[r.side]
        : r.side === 'both' ? 'PE + CE' : (r.side === 'pe') === (r.action !== 'buy') ? 'PE' : 'CE';
    const ACT = { sell: 'Sell', buy: 'Buy', both: 'Sell + Buy' };
    const off = (v, t) => +v ? t : 'off';
    const short = (r) => `${ACT[r.action]} ${SIDE(r)} · RSI ${r.rsi_lo} / ${r.rsi_hi}${r.trigger === 'cross' ? ' new cross' : ''} · stop ${off(r.sl_pct, r.sl_pct + ' %')} · target ${off(r.target_pct, r.target_pct + ' %')} · cost ${off(r.lock_pct, r.lock_pct + ' %')}`;
    const filters = (r) => [+r.adx_min ? `ADX > ${r.adx_min}` : '', +r.trail_pct ? `trail ${r.trail_pct} %` : '', +r.max_loss_pts ? `max ${r.max_loss_pts} pts` : '', +r.min_gap_pct ? `SMA > ${r.min_gap_pct} %` : '',
        +r.min_range ? `range > ${r.min_range} ×` : '', +r.cooldown ? `wait ${r.cooldown} min` : '', +r.vix_mins ? `VIX ${r.vix_mins} min` : ''].filter(Boolean).join(' · ') || 'none';

    let modal = null, report = null, boards = {}, body = null, ticked = new Set(), tab = 'all', opt = null, busy = '', run = 0, shownKey = '', bothSides = true;
    const enough = (m) => m.loaded >= m.sessions * 0.98;        // the running weekly is often missing
    const $ = (k) => document.getElementById('msc_c' + k);
    const all = () => SYMBOLS.flatMap(s => boards[s] ? boards[s].list : []);
    const byId = (id) => all().find(x => x.id === id);

    function payload(symbol) {
        const p = window.MscForm.payload();
        const from = $('From').value > SINCE[symbol] ? $('From').value : SINCE[symbol];
        return { ...p, symbol, action: $('Act').value, slippage_pct: Math.max(0, parseFloat($('Slip').value) || 0), start_date: from, end_date: $('To').value, books: true };
    }
    const keyOf = (p) => 'msccomb|v1|' + JSON.stringify(p);

    async function sweep(symbol, p, my) {
        let d = await (await fetch('/api/backtest/one-min-scalp/optimise', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(p) })).json();
        if (!d.success || !d.task_id) throw new Error(d.error || 'the search failed');
        const id = d.task_id;
        do {
            await new Promise(r => setTimeout(r, 1000));
            if (my !== run) return null;
            d = await (await fetch('/api/backtest/triple-supertrend/status/' + id)).json();
            if (d.status === 'running') { const g = d.progress || {}; say(`${symbol}: ${g.done || 0} of ${g.total || 0} ${g.unit || ''}`); }
        } while (d.status === 'running');
        if (!d.success || d.status === 'error') throw new Error(d.error || 'the search failed');
        if (!d.sales) throw new Error('the app has to be restarted once to load this feature');
        return { rows: d.rows, star: d.star, sales: d.sales, qty: d.qty, brokerage: d.brokerage, reasons: d.reasons, meta: d.meta, combos: d.combos };
    }
    function say(text) { busy = text; paintBusy(); }
    function paintBusy() {
        if (!modal) return;
        $('Load').style.display = busy ? '' : 'none';
        $('Load').innerHTML = busy ? `<i class="bc-spin"></i><div class="bc-load-t"><b>Running Find Best Params for NIFTY and SENSEX</b><span>${esc(busy)}</span></div>` : '';
        $('Best').disabled = !!busy;
        $('Recalc').disabled = !!busy;
    }
    const settingsKey = () => SYMBOLS.map(s => keyOf(payload(s))).join();

    /** Both boards for the boxes above: the kept ones, and a new search for what is missing (`force`: for both). */
    async function load(force) {
        const my = ++run, bad = [];
        boards = {}; opt = null; ticked = new Set(); shownKey = settingsKey();
        body = payload('NIFTY');
        say('Looking for saved results…');
        paint();
        for (const s of SYMBOLS) {
            const p = payload(s), key = keyOf(p);
            try {
                const kept = force ? null : await window.BtCache.get(key);
                if (my !== run) return;
                let data = kept && kept.v, at = kept ? kept.at : 0;
                if (!data) {
                    if (p.start_date > p.end_date) throw new Error(`${s} option prices start on ${dmy(SINCE[s])}`);
                    say(`${s}: starting…`);
                    data = await sweep(s, p, my);
                    if (!data) return;
                    if (enough(data.meta)) window.BtCache.put(key, data);         // a part-read board is not kept: the next run reads more
                }
                boards[s] = { data, at, list: [data.star, ...data.rows].filter(r => r && r.book && r.book.length).map(r => {
                    const n = data.rows.indexOf(r) + 1, id = `${s} ${n ? '#' + n : '★ Page'}`;
                    return { id, symbol: s, n, r, trades: null, get rows() { return this.trades || (this.trades = tradesOf(data, r, id, body)); } };
                }) };
                const first = boards[s].list.find(x => x.n === 1) || boards[s].list[0];
                if (first) ticked.add(first.id);
            } catch (e) { bad.push(`${s}: ${e.message || e}`); }
            if (my !== run) return;
            boards.bad = bad;
            paint();
        }
        say('');
        paint();
    }

    // ── ⚡ Optimize ──
    async function optimize() {
        if (busy) return;
        if (!all().length || shownKey !== settingsKey()) { await load(); if (busy || !all().length) return; }
        opt = { busy: true };
        paintOpt();
        await new Promise(r => setTimeout(r, 30));                       // let the page draw first
        const from = $('From').value, to = $('To').value, t0 = Math.max(Date.parse(from), Date.parse(SINCE.SENSEX));
        const half = Math.floor((t0 + Date.parse(to)) / 2 / 864e5) * 1440;
        // the last one of each list trades nothing, so a pair may also be one index alone
        const side = (s) => (boards[s] ? boards[s].list : []).filter(x => !bothSides || !x.n || x.r.side === 'both').map(x => ({ x, book: x.rows.map(t => [t.at, t.out, t.net, t.cap]) })).concat({ x: null, book: [] });
        const N = side('NIFTY'), S = side('SENSEX'), found = window.BtstCombinedSearch.search(N, S, 0, half, from, to);
        const star = (L) => L.find(a => a.x && !a.x.n), a = star(N), b = star(S), P = window.BtstCombinedSearch;
        const page = a && b ? Object.assign(P.pair(P.prepare(a.book, 0), P.prepare(b.book, 0), half), { nifty: a, sensex: b }) : null;
        if (page) page.yr = (window.BtYearReturn(page.net, page.cap, from, to) || { x: 0 }).x;
        opt = { ...found, page, half };
        if (found.picks.length) tickSet(found.picks[0].rows[0]); else paint();
        $('Opt').scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    }
    function tickSet(c) {
        ticked = new Set([c.nifty.x, c.sensex.x].filter(Boolean).map(x => x.id));
        paint();
    }
    function paintOpt() {
        const el = $('Opt');
        const pick = `<label class="acap-dim" title="On: only settings that trade both above and below the SMA. A setting for one side leads when the market has mostly gone one way."><input type="checkbox" data-bothsides${bothSides ? ' checked' : ''}> Only settings that trade both sides (PE and CE)</label>`;
        if (!opt) { el.innerHTML = all().length && !busy ? `<div class="acap-note">⚡ Optimize finds the NIFTY setting and the SENSEX setting that work best together. ${pick}</div>` : ''; return; }
        if (opt.busy) { el.innerHTML = '<div class="bc-load"><i class="bc-spin"></i><div class="bc-load-t"><b>Trying every NIFTY setting with every SENSEX setting…</b></div></div>'; return; }
        const day = new Date(opt.half * 60000).toISOString().slice(0, 10), money = (v) => `<td class="r ${tone(v)}">${inr(v)}</td>`;
        const cell = (u) => u.x ? `<td title="${esc(short(u.x.r) + ' · filters: ' + filters(u.x.r))}">${u.x.n ? '#' + u.x.n : '★'} ${esc(ACT[u.x.r.action] + ' ' + SIDE(u.x.r))}, stop ${off(u.x.r.sl_pct, u.x.r.sl_pct + ' %')}</td>` : '<td class="acap-dim">not traded</td>';
        const on = (c) => { const ids = [c.nifty.x, c.sensex.x].filter(Boolean).map(x => x.id); return ids.length === ticked.size && ids.every(i => ticked.has(i)); };
        const line = (c, name, go) => `<tr${on(c) ? ' style="background:rgba(22,163,74,.08)"' : ''}><td>${name}${on(c) ? ' ✔' : ''}</td>${cell(c.nifty)}${cell(c.sensex)}
            <td class="r">${c.sc.toFixed(1)}</td>${money(c.net)}<td class="r">${inr(c.dd)}</td><td class="r">${c.win.toFixed(1)}</td><td class="r">${c.pf == null ? '—' : c.pf.toFixed(2)}</td><td class="r">${inr(c.worst)}</td><td class="r">${c.n}</td>
            <td class="r">${c.up} of ${c.mo}</td><td class="r">${inr(c.cap)}</td><td class="r">${(c.yr * 100).toFixed(0)} %</td>${money(c.h1)}${money(c.h2)}<td><button type="button" class="acap-go" data-tick="${go}">Tick these</button></td></tr>`;
        const head = (t) => `<tr><td colspan="16" style="padding-top:10px">${t}</td></tr>`;
        el.innerHTML = `<div class="acap-h"><h4>⚡ Best together <small>${opt.pairs.toLocaleString('en-IN')} combinations tried: one NIFTY setting with one SENSEX setting, or one index alone</small></h4><span>${pick}</span></div>
            ${opt.picks.length ? `<div class="bc-scroll acap-list"><table class="bc-tbl acap-tbl"><thead><tr><th></th><th>NIFTY</th><th>SENSEX</th><th class="r">Score</th><th class="r">Net ₹</th><th class="r">Max drawdown ₹</th><th class="r">Win %</th><th class="r">Profit factor</th><th class="r">Worst trade ₹</th><th class="r">Trades</th><th class="r">Months +</th><th class="r" title="The most money blocked at one moment + the max drawdown">Capital ₹</th><th class="r">Return a year</th><th class="r" title="Trades before ${day}">1st half ₹</th><th class="r" title="Trades from ${day}">2nd half ₹</th><th></th></tr></thead><tbody>
            ${opt.page ? head('<b>★ The page’s settings</b> <span class="acap-dim">on both, to compare with</span>') + line(opt.page, '★', 'page') : ''}
            ${opt.picks.map((p, g) => head(`<b>${p.name}</b> <span class="acap-dim">by ${esc(p.how)}</span>`) + p.rows.map((c, i) => line(c, '#' + (i + 1), g + ':' + i)).join('')).join('')}</tbody></table></div>` : '<div class="acap-note">Nothing made money on these dates.</div>'}
            <div class="acap-note">These are picked knowing the past, so expect less later. On NIFTY, the 20 best settings of 2020–23 went on to make about ₹74,000 each in 2024–26, and the page’s own settings ₹2.21 lakh.</div>`;
    }

    // ── The ticked rows as one account ──
    function paintBook() {
        const on = all().filter(x => ticked.has(x.id)), F = window.BtstCombinedFigures, to = $('To').value;
        const cells = (f, from) => {
            const y = window.BtYearReturn(f.net, f.cap, from, to);
            return `<td class="r">${f.n}</td><td class="r">${f.win.toFixed(1)}</td><td class="r ${tone(f.net)}"><b>${inr(f.net)}</b></td><td class="r">${f.pf == null ? '—' : f.pf.toFixed(2)}</td><td class="r">${inr(f.dd)}</td><td class="r">${inr(f.worst)}</td>
                <td class="r">${f.sc == null ? '—' : f.sc.toFixed(1)}</td><td class="r">${f.up} of ${f.mo}</td><td class="r">${inr(f.cap)}</td><td class="r ${y ? tone(y.x) : ''}">${y ? (y.x * 100).toFixed(0) + ' %' : '—'}</td>`;
        };
        const late = (s) => SINCE[s] > $('From').value ? SINCE[s] : $('From').value;
        const line = (s) => {
            const mine = on.filter(x => x.symbol === s);
            return `<tr class="${mine.length ? '' : 'off'}"><td><i class="bc-dot" style="background:${COLORS[s]}"></i> ${s} <span class="acap-dim">${mine.map(x => esc(x.id.slice(s.length + 1))).join(', ').slice(0, 60)}</span></td>${mine.length ? cells(F(mine.map(x => x.rows)), late(s)) : `<td colspan="10">${busy ? 'Waiting…' : 'No row ticked'}</td>`}</tr>`;
        };
        const both = SYMBOLS.every(s => on.some(x => x.symbol === s));
        const many = SYMBOLS.filter(s => on.filter(x => x.symbol === s).length > 1);
        $('Book').innerHTML = `<div class="bc-scroll"><table class="bc-tbl acap-tbl"><thead><tr><th>Ticked rows</th><th class="r">Trades</th><th class="r">Win %</th><th class="r">Net ₹</th><th class="r">Profit factor</th><th class="r">Max drawdown ₹</th><th class="r">Worst trade ₹</th><th class="r">Score</th><th class="r">Months +</th>
                <th class="r" title="The most money blocked at one moment (margin for a sold option, the price of a bought one) + the max drawdown">Capital ₹</th><th class="r">Return a year</th></tr></thead><tbody>${SYMBOLS.map(line).join('')}
                <tr style="border-top:2px solid var(--oip-border)"><td><b>Together</b></td>${both ? cells(F(on.map(x => x.rows)), $('From').value) : '<td colspan="10">Tick a row of each index to combine them</td>'}</tr></tbody></table></div>
            ${many.length ? `<div class="acap-note">More than one ${many.join(' and ')} row is ticked. Rows of one index mostly take the same trades, so this is close to trading more lots.</div>` : ''}`;
    }

    function paintList() {
        const list = all().filter(x => tab === 'all' || x.symbol === tab).sort((a, b) => (a.n ? 1 : 0) - (b.n ? 1 : 0) || b.r.score - a.r.score);
        const money = (v) => `<td class="r ${tone(v)}">${inr(v)}</td>`;
        const tabs = [['all', 'All Best Params'], ...SYMBOLS.map(s => [s, s])].map(([k, l]) => `<button type="button" role="tab" aria-selected="${k === tab}" class="${k === tab ? 'on' : ''}" data-tab="${k}"><b>${l}</b><span>${all().filter(x => (k === 'all' || x.symbol === k) && x.n).length} settings</span></button>`).join('');
        $('List').innerHTML = `<div class="acap-h"><div class="bc-optabs" role="tablist">${tabs}</div><span><button type="button" class="acap-go" data-clear>Untick all</button></span></div>
            ${list.length ? `<div class="bc-scroll acap-list"><table class="bc-tbl acap-tbl"><thead><tr><th></th><th>Setting</th><th>Action</th><th>Option</th><th>RSI</th><th>Again</th><th>Stop</th><th>Target</th><th>To cost at</th><th>Filters</th><th class="r">Score</th><th class="r">Net ₹</th><th class="r">Max drawdown ₹</th><th class="r">Win %</th><th class="r">Profit factor</th><th class="r">Worst trade ₹</th><th class="r">Trades</th><th class="r">Capital ₹</th><th class="r">Return a year</th><th class="r">1st half ₹</th><th class="r">2nd half ₹</th><th></th></tr></thead><tbody>
            ${list.map(({ id, symbol, n, r }) => `<tr><td><input type="checkbox" aria-label="${esc(id)}" data-id="${esc(id)}"${ticked.has(id) ? ' checked' : ''}></td><td><i class="bc-dot" style="background:${COLORS[symbol]}"></i> ${symbol} ${n ? '#' + n : '★ Page settings'}</td><td>${ACT[r.action]}</td><td>${SIDE(r)}</td><td>${r.rsi_lo} / ${r.rsi_hi}</td><td>${r.trigger === 'cross' ? 'New cross' : 'At once'}</td><td>${off(r.sl_pct, r.sl_pct + ' %')}</td><td>${off(r.target_pct, r.target_pct + ' %')}</td><td>${off(r.lock_pct, r.lock_pct + ' %')}</td><td>${esc(filters(r))}</td>
                <td class="r"><b>${r.score.toFixed(1)}</b></td>${money(r.net)}<td class="r">${inr(r.dd)}</td><td class="r">${r.win.toFixed(1)}</td><td class="r">${r.pf == null ? '—' : r.pf.toFixed(2)}</td><td class="r">${inr(r.worst)}</td><td class="r">${r.trades}</td><td class="r">${inr(r.cap_peak + r.dd)}</td><td class="r">${r.year_return} %</td>${money(r.h1)}${money(r.h2)}<td><button type="button" class="acap-go" data-use="${esc(id)}" title="Put these settings in the form">USE</button></td></tr>`).join('')}</tbody></table></div>`
                : busy ? '' : '<div class="acap-note">No setting had enough trades on these dates.</div>'}`;
    }
    function paintNotes() {
        const n = (boards.bad || []).map(t => `<div class="bc-warn">${esc(t)}</div>`);
        const info = SYMBOLS.filter(s => boards[s]).map(s => {
            const { meta: m, combos } = boards[s].data, at = boards[s].at;
            if (!enough(m)) n.push(`<div class="bc-warn">⚠ ${s}: only ${m.loaded} of ${m.sessions} days are in this result, because the other days’ option prices are not saved yet. The days that are saved are not a fair sample, so do not rely on these figures. Press Recalculate to read more.</div>`);
            return `${s} ${dmy(m.start)} → ${dmy(m.end)}, ${m.loaded} of ${m.sessions} days, ${combos.toLocaleString('en-IN')} settings tried${at ? `, saved ${new Date(at).toLocaleString('en-IN', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })}` : ''}`;
        });
        if ($('From').value < SINCE.SENSEX && boards.NIFTY) n.push(`<div class="bc-warn">SENSEX option prices start on ${dmy(SINCE.SENSEX)}, so the days before that hold NIFTY trades only.</div>`);
        if (!busy && all().length && shownKey !== settingsKey()) n.unshift('<div class="bc-warn">The boxes above have changed. Press Recalculate or ⚡ Optimize to use them.</div>');
        $('Notes').innerHTML = n.join('') + (info.length ? `<div class="acap-note">${info.join(' · ')}. ₹ after brokerage, ${body.lots} lot${body.lots > 1 ? 's' : ''}${+body.slippage_pct ? `, ${body.slippage_pct} % slippage each side` : ', no slippage'}.</div>` : '');
    }
    function paint() {
        if (!modal) return;
        paintNotes(); paintBook(); paintOpt(); paintList();
        $('Report').style.display = all().some(x => ticked.has(x.id)) ? '' : 'none';
        report.resetPage?.();
        report.paint();
    }

    function build() {
        modal = document.createElement('div');
        modal.className = 'bt-modal-overlay bc-overlay';
        modal.style.display = 'none';
        modal.innerHTML = `<div class="bt-modal-box bc-box"><div class="bt-modal-hdr"><div class="bt-modal-hdr-text"><div class="bt-modal-title">🧩 Combined — 1-Min Scalping, NIFTY + SENSEX</div></div>
              <div class="bc-dates">
                <label>From <input type="date" id="msc_cFrom"></label><label>To <input type="date" id="msc_cTo"></label>
                <label>Action <select id="msc_cAct"><option value="sell">Sell</option><option value="buy">Buy</option><option value="both">Sell + Buy</option></select></label>
                <label title="Lost on the way in and again on the way out, as a % of the option’s price">Slippage % <input type="number" id="msc_cSlip" min="0" max="10" step="0.05" style="width:64px"></label>
                <button type="button" id="msc_cBest" class="bc-run" title="Find the NIFTY setting and the SENSEX setting that work best together, as one account">⚡ Optimize</button>
                <button type="button" id="msc_cRecalc" class="bc-run bc-run-alt rf-btn" title="Run Find Best Params again for both, instead of the saved results">Recalculate</button>
              </div><button class="bt-modal-close" id="msc_cClose" type="button" aria-label="Close">✕</button></div>
            <div class="bt-modal-body bc-body"><div id="msc_cLoad" class="bc-load" role="status" style="display:none"></div><div id="msc_cNotes"></div><div id="msc_cBook"></div><div id="msc_cOpt"></div><div id="msc_cList" style="margin-top:12px"></div><div id="msc_cReport"></div></div></div>`;
        document.body.appendChild(modal);
        report = window.BtCombinedReport({ box: $('Report'), maxLines: 10, csvName: 'combined_1min_scalping.csv', groupLabel: 'Setting',
            rows: () => all().filter(x => ticked.has(x.id)).flatMap(x => x.rows).sort((a, b) => a.at - b.at || a.sid.localeCompare(b.sid)),
            groups: () => all().filter(x => ticked.has(x.id)).map(x => ({ id: x.id, name: x.id, color: COLORS[x.symbol] })),
            meta: () => `${ticked.size} setting${ticked.size === 1 ? '' : 's'}`, empty: () => 'Tick a row in the list above.' });
        const close = () => { modal.style.display = 'none'; document.body.style.overflow = ''; };
        $('Close').onclick = close;
        modal.addEventListener('mousedown', e => { if (e.target === modal) close(); });
        document.addEventListener('keydown', e => { if (e.key === 'Escape' && modal.style.display !== 'none') close(); });
        $('Best').onclick = optimize;
        $('Recalc').onclick = () => load(true);
        ['From', 'To', 'Act', 'Slip'].forEach(k => { $(k).onchange = () => paintNotes(); });
        $('Opt').addEventListener('change', e => { if ('bothsides' in e.target.dataset) { bothSides = e.target.checked; if (opt) optimize(); } });
        $('List').addEventListener('change', e => { const id = e.target.dataset.id; if (!id) return; if (e.target.checked) ticked.add(id); else ticked.delete(id); const at = $('List').querySelector('.acap-list').scrollTop; paint(); $('List').querySelector('.acap-list').scrollTop = at; });
        modal.addEventListener('click', e => {
            const t = e.target.closest('[data-tab],[data-clear],[data-use],[data-tick]');
            if (!t) return;
            if (t.dataset.tab) { tab = t.dataset.tab; paintList(); }
            else if ('clear' in t.dataset) { ticked.clear(); paint(); }
            else if (t.dataset.use) { const x = byId(t.dataset.use); close(); window.MscForm.apply(x.symbol, x.r, { slippage_pct: body.slippage_pct }); }
            else { const [g, i] = t.dataset.tick.split(':'); tickSet(g === 'page' ? opt.page : opt.picks[g].rows[+i]); }
        });
    }
    window.MscCombined = { open() {
        const p = window.MscForm.payload(), first = !modal;
        if (first) build();
        if (!busy && (first || modal.dataset.form !== JSON.stringify(p))) {       // the form's boxes, once changed, start the popup afresh
            modal.dataset.form = JSON.stringify(p);
            if (first) $('From').value = SINCE.SENSEX;                            // both indices over the same days
            $('To').value = p.end_date; $('Act').value = p.action; $('Slip').value = p.slippage_pct;
            load(false);
        }
        modal.style.display = 'flex';
        document.body.style.overflow = 'hidden';
    } };
})();
