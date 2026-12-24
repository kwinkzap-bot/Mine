/* 🧩 Combined — Overnight Option Momentum (/backtest, 2026-12-24, the user: "combined popup for show the combine of both
 * NIFTY and SENSEX"). Two strategies, one book: each index BACKTESTs on ITS settings (window.BmSettings, backtest.js: the form
 * keeps one set for each index), and the shared Combined popup (BtGroupCombined) merges the trades. The table on top is this
 * file's: each index alone and both together, with tick boxes. From starts on SENSEX's first day with option prices, so
 * both cover the same days; an earlier From adds years that only NIFTY has.
 */
(function () {
    'use strict';
    const SYMBOLS = ['NIFTY', 'SENSEX'], COLORS = { NIFTY: '#0b73b8', SENSEX: '#d97706' };
    const esc = (s) => String(s == null ? '' : s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
    const inr = (v) => (v < 0 ? '−₹' : '₹') + Math.abs(Math.round(v)).toLocaleString('en-IN');
    const tone = (v) => v > 0 ? 'bc-pos' : v < 0 ? 'bc-neg' : '';
    const dmy = (iso) => iso.split('-').reverse().join('-');

    /** lists: one array of the popup's trade rows per index → the figures of all of them as one account. */
    function figures(lists) {
        const rows = lists.flat().sort((a, b) => a.entry.localeCompare(b.entry) || a.sid.localeCompare(b.sid));
        const s = window.BtBookScore(rows.map(r => [r.entry, r.net]));
        // `net` is after brokerage and the Slippage box; the capital's drawdown is read on the same
        const p = window.BtCapitalNeeder(lists.map(l => l.map(r => ({ ...r, nb: r.net })))).parts(lists.map((_, i) => i));
        let won = 0, lost = 0, worst = 0;
        rows.forEach(r => { if (r.net > 0) won += r.net; else lost -= r.net; worst = Math.min(worst, r.net); });
        return { ...s, dd: p.dd, sc: p.dd > 0 ? s.net / p.dd * s.win / 50 : null, pf: lost ? won / lost : null, worst, peak: p.peak, cap: p.peak + p.dd };
    }
    window.BtstCombinedFigures = figures;       // the test reads it

    // ── ⚡ Optimize: every NIFTY row × every SENSEX row of their two boards, each pair as one account ──
    /** A board row's `book` ([bought, sold, ₹, premium], minutes since 1970) made ready to merge. `slip` ₹ comes off each trade. */
    function prepare(book, slip) {
        const month = book.map(t => { const d = new Date(t[0] * 60000); return d.getUTCFullYear() * 12 + d.getUTCMonth(); });
        const ev = [];
        book.forEach(t => { ev.push([t[0], 1, t[3]], [t[1], 0, -t[3]]); });
        ev.sort((a, b) => a[0] - b[0] || a[1] - b[1]);           // a sale frees its money before a buy at the same minute
        return { at: book.map(t => t[0]), v: book.map(t => t[2] - slip), month, ev };
    }
    /** Two prepared books as one account: the same figures as `figures` above. `half`: the minute the second half starts. */
    function pair(a, b, half) {
        let i = 0, j = 0, net = 0, hi = 0, dd = 0, wins = 0, won = 0, lost = 0, worst = 0, h2 = 0, up = 0, mo = 0, m = -1, inMonth = 0;
        const n = a.v.length + b.v.length;
        while (i < a.v.length || j < b.v.length) {
            const first = j >= b.v.length || i < a.v.length && a.at[i] <= b.at[j], s = first ? a : b, k = first ? i++ : j++, v = s.v[k];
            if (s.month[k] !== m) { if (m >= 0 && inMonth > 1e-9) up++; m = s.month[k]; mo++; inMonth = 0; }
            inMonth += v; net += v;
            if (v > 0) { wins++; won += v; } else lost -= v;
            if (v < worst) worst = v;
            if (net > hi) hi = net; else if (hi - net > dd) dd = hi - net;
            if (s.at[k] >= half) h2 += v;
        }
        if (inMonth > 1e-9) up++;
        let cur = 0, peak = 0;
        for (i = 0, j = 0; i < a.ev.length || j < b.ev.length;) {
            const x = a.ev[i], y = b.ev[j], first = !y || x && (x[0] < y[0] || x[0] === y[0] && x[1] <= y[1]);
            cur += (first ? x : y)[2]; if (first) i++; else j++;
            if (cur > peak) peak = cur;
        }
        const win = n ? wins / n * 100 : 0;
        return { n, net, dd, win, pf: lost ? won / lost : null, worst, up, mo, upPct: mo ? up / mo * 100 : 0, sc: dd > 0 ? net / dd * win / 50 : 0, peak, cap: peak + dd, h1: net - h2, h2 };
    }
    /** The five picks of the other Combined popups over every profitable pair: [{name, how, rows}]. */
    function search(nifty, sensex, slip, half, from, to) {
        const N = nifty.map(r => prepare(r.book, slip)), S = sensex.map(r => prepare(r.book, slip)), all = [];
        N.forEach((a, i) => S.forEach((b, j) => { const f = pair(a, b, half); if (f.net > 0) all.push(Object.assign(f, { nifty: nifty[i], sensex: sensex[j] })); }));
        if (!all.length) return { pairs: N.length * S.length, picks: [] };
        const yr = (c) => (window.BtYearReturn(c.net, c.cap, from, to) || { x: 0 }).x, bal = window.BtBalance(all);
        all.forEach(c => { c.yr = yr(c); c.bal = bal(c); });
        const best = (f) => all.slice().sort((a, b) => f(b) - f(a) || b.net - a.net).slice(0, 5);
        return { pairs: N.length * S.length, picks: [
            { name: '⭐ Best score', how: 'net ÷ max drawdown × win %', rows: best(c => c.sc) },
            { name: '🏆 All-round', how: 'most months in profit, then net, capital, drawdown, return, worst trade, win % and fewer trades', rows: window.BtAllRound(all, c => c.cap, yr).rows.slice(0, 5) },
            { name: '🎯 Balanced', how: 'net, drawdown, win % and months in profit, equally', rows: best(c => c.bal) },
            { name: '💰 Highest net', how: 'net ₹', rows: best(c => c.net) },
            { name: '📈 Highest return a year', how: 'net a year ÷ capital', rows: best(c => c.yr) },
        ] };
    }
    window.BtstCombinedSearch = { prepare, pair, search };

    const rule = (b) => [`buy when up ${b.rise_pct} %`, +b.sl_pct ? `stop ${b.sl_pct} %` : 'no stop', `sell ${b.sell_at}`, `buy until ${b.buy_until}`,
        { both: 'CE + PE', ce: 'CE only', pe: 'PE only' }[b.side], `premium ₹${b.premium_min}-${b.premium_max}`,
        { next: '', skip: 'no trade on expiry day', same: 'expiring option on expiry day' }[b.expiry_day],
        +b.near_day_pct ? `yesterday's high / low ≤ ${b.near_day_pct} %` : '', +b.avg5_pct ? `5-day average ≤ ${b.avg5_pct} %` : '',
        +b.vix_rise_pct ? `VIX ≤ +${b.vix_rise_pct} %` : 'VIX limit off', +b.book_pct ? `sell at 15:25 if up ${b.book_pct} %` : '',
        `${b.lots} lot${+b.lots > 1 ? 's' : ''}`].filter(Boolean).join(' · ');

    let seq = 0, made = null;
    function make(settings, since) {
        const defs = SYMBOLS.map(s => ({
            id: s, name: s, symbol: s, color: COLORS[s], ep: 'btst-momentum', statusEp: 'triple-supertrend/status', native: true,
            build: () => settings[s], adapt: (t) => ({ ...t, lots: t.qty / t.lot_size }), warnOf: (d) => (d.summary && d.summary.warning) || '',
        }));
        let popup = null, el = null, how = false;
        let bothSides = true, opt = null, asked = 0, tab = 'pairs';            // opt: {busy} | {error} | {pairs, picks, lists, half, key}; tab: pairs | NIFTY | SENSEX
        const prefix = 'btc' + (++seq), $ = (k) => document.getElementById(prefix + k);
        const optKey = () => [$('From').value, $('To').value, window.BtSlip(), bothSides].join('|');

        async function board(s, slip, say) {
            const body = { ...settings[s], start_date: $('From').value > since[s] ? $('From').value : since[s], end_date: $('To').value, books: true, both_sides: bothSides, extra_cost: slip };
            let d = await (await fetch('/api/backtest/btst-momentum/optimise', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })).json();
            if (!d.success || !d.task_id) throw new Error(`${s}: ${d.error || 'the search failed'}`);
            const id = d.task_id;
            do {
                await new Promise(r => setTimeout(r, 1000));
                d = await (await fetch('/api/backtest/triple-supertrend/status/' + id)).json();
                if (d.status === 'running') { const p = d.progress || {}; say(`${s}: ${p.done || 0} of ${p.total || 0} ${p.unit || ''}`); }
            } while (d.status === 'running');
            if (!d.success || d.status === 'error') throw new Error(`${s}: ${d.error || 'the search failed'}`);
            const rows = d.rows || [];
            if (!rows.length) throw new Error(`${s}: no setting had at least ${d.min_trades || 30} trades. Try a longer range`);
            if (!rows[0].book) throw new Error('the app has to be restarted once to load this feature');
            return rows;
        }
        async function optimize() {
            if (opt && opt.busy) return;
            const my = ++asked, key = optKey(), from = $('From').value, to = $('To').value, slip = window.BtSlip();
            const show = (o) => { if (my === asked) { opt = o; paintOptimize(); } };
            show({ busy: 'Starting…' });
            try {
                const got = {};
                for (const s of SYMBOLS) got[s] = await board(s, slip, t => show({ busy: t }));       // one after the other: each reads thousands of saved prices
                // halves of the days BOTH traded, or an early From would leave SENSEX out of the first
                const t0 = Math.max(Date.parse(from), Date.parse(since.SENSEX)), half = Math.floor((t0 + Date.parse(to)) / 2 / 864e5) * 1440;
                show({ ...search(got.NIFTY, got.SENSEX, 0, half, from, to), lists: got, half, key });
            } catch (e) { show({ error: e.message || String(e) }); }
        }
        // rows: {NIFTY: row} and / or {SENSEX: row}; an index left out keeps its settings and its finished backtest
        async function useThese(rows) {
            const which = Object.keys(rows);
            which.forEach(s => window.BmApply(s, rows[s]));
            Object.assign(settings, window.BmSettings().settings);
            made.sig = sigOf(settings);
            popup.forget(which);
            popup.openOn(SYMBOLS);
            box0.scrollTop = 0;
            window.showNotification?.(`${which.join(' and ')} setting${which.length > 1 ? 's' : ''} filled: running the backtest`, 'success');
        }
        let box0 = null, ctx0 = null;
        const late = (s) => since[s] > ctx0.from ? since[s] : ctx0.from;
        const SWEPT = (b) => [`${b.rise_pct} / ${+b.sl_pct || 'no'} stop`, b.sell_at, `until ${b.buy_until}`, { both: 'CE + PE', ce: 'CE', pe: 'PE' }[b.side]].join(' · ');
        function paintOptimize() {
            const at = el && el.querySelector('[data-opt]'), btn = $('Best');
            if (!at) return;
            btn.disabled = !!(opt && opt.busy);
            const pick = `<label class="acap-dim" title="On: only settings that buy both CE and PE. Settings that buy one side lead when the market goes one way, and have not lasted."><input type="checkbox" data-bothsides${bothSides ? ' checked' : ''}> Only settings that buy CE and PE</label>`;
            if (!opt) { at.innerHTML = `<div class="acap-note">⚡ Optimize runs Find Best Params for NIFTY and for SENSEX, then finds the two settings that work best together. ${pick}</div>`; return; }
            if (opt.busy) { at.innerHTML = `<div class="bc-load"><i class="bc-spin"></i><div class="bc-load-t"><b>Running Find Best Params for both</b><span>${esc(opt.busy)}</span></div></div>`; return; }
            if (opt.error) { at.innerHTML = `<div class="bc-warn">Optimize failed: ${esc(opt.error)}</div>${pick}`; return; }
            const day = new Date(opt.half * 60000).toISOString().slice(0, 10);
            const sameOne = (s, r) => ['rise_pct', 'sl_pct', 'near_day_pct', 'avg5_pct', 'vix_rise_pct', 'book_pct'].every(k => +r[k] === +settings[s][k])
                && ['sell_at', 'buy_until', 'side', 'expiry_day'].every(k => r[k] === settings[s][k]);
            const same = (c) => SYMBOLS.every(s => sameOne(s, c[s.toLowerCase()]));
            const money = (v) => `<td class="r ${tone(v)}">${inr(v)}</td>`;
            const full = (s, c) => esc(rule({ ...settings[s], ...c[s.toLowerCase()] }));
            const row = (c, g, i) => `<tr${same(c) ? ' style="background:rgba(22,163,74,.08)"' : ''}><td>#${i + 1}${same(c) ? ' ✔' : ''}</td><td title="${full('NIFTY', c)}">${esc(SWEPT(c.nifty))}</td><td title="${full('SENSEX', c)}">${esc(SWEPT(c.sensex))}</td>
                <td class="r">${c.sc.toFixed(1)}</td>${money(c.net)}<td class="r">${inr(c.dd)}</td><td class="r">${c.win.toFixed(1)}</td><td class="r">${c.pf == null ? '—' : c.pf.toFixed(2)}</td><td class="r">${inr(c.worst)}</td><td class="r">${c.n}</td>
                <td class="r">${c.up} of ${c.mo}</td><td class="r">${inr(c.cap)}</td><td class="r">${(c.yr * 100).toFixed(0)} %</td>${money(c.h1)}${money(c.h2)}<td><button type="button" class="acap-go" data-use="${g}:${i}">USE</button></td></tr>`;
            const OFF = (v, t) => +v ? t : 'off';
            const list = (s) => `<div class="bc-scroll acap-list"><table class="bc-tbl acap-tbl"><thead><tr><th></th><th>Buy when up</th><th>Stop</th><th>Sell at</th><th>Buy until</th><th>Buy</th><th title="The entry filters: distance from yesterday's high / low, 5-day average, VIX over its 10-day average, and the sale at 15:25">Filters</th><th class="r">Score</th><th class="r">Net ₹</th><th class="r">Max drawdown ₹</th><th class="r">Win %</th><th class="r">Profit factor</th><th class="r">Worst trade ₹</th><th class="r">Trades</th><th class="r">Capital ₹</th><th class="r">Return a year</th><th class="r">1st half ₹</th><th class="r">2nd half ₹</th><th class="r">Last year ₹</th><th></th></tr></thead><tbody>${
                opt.lists[s].map((r, i) => {
                    const y = window.BtYearReturn(r.net, r.capital, late(s), ctx0.to);
                    return `<tr${sameOne(s, r) ? ' style="background:rgba(22,163,74,.08)"' : ''} title="${esc(rule({ ...settings[s], ...r }))}"><td>#${i + 1}${sameOne(s, r) ? ' ✔' : ''}</td><td>${r.rise_pct} %</td><td>${OFF(r.sl_pct, r.sl_pct + ' %')}</td><td>${r.sell_at}</td><td>${r.buy_until}</td><td>${{ both: 'CE + PE', ce: 'CE', pe: 'PE' }[r.side]}${r.expiry_day === 'skip' ? ', not on expiry day' : ''}</td>
                        <td>${OFF(r.near_day_pct, '≤ ' + r.near_day_pct)} · ${OFF(r.avg5_pct, '≤ ' + r.avg5_pct)} · ${OFF(r.vix_rise_pct, '≤ +' + r.vix_rise_pct)} · ${OFF(r.book_pct, 'up ' + r.book_pct)}</td>
                        <td class="r">${r.score.toFixed(1)}</td>${money(r.net)}<td class="r">${inr(r.dd)}</td><td class="r">${r.win.toFixed(1)}</td><td class="r">${r.pf.toFixed(2)}</td><td class="r">${inr(r.worst)}</td><td class="r">${r.trades}</td><td class="r">${inr(r.capital)}</td><td class="r">${y ? (y.x * 100).toFixed(0) + ' %' : '—'}</td>${money(r.h1)}${money(r.h2)}${money(r.last_year)}
                        <td><button type="button" class="acap-go" data-one="${s}:${i}">USE</button></td></tr>`;
                }).join('')}</tbody></table></div>`;
            const tabs = [['pairs', '⚡ Best pairs', `${opt.pairs.toLocaleString('en-IN')} pairs tried`], ...SYMBOLS.map(s => [s, `${s} Best Params`, `best ${opt.lists[s].length} settings`])];
            at.innerHTML = `<div class="acap-h"><div class="bc-optabs" role="tablist">${tabs.map(([k, l, n]) => `<button type="button" role="tab" aria-selected="${k === tab}" class="${k === tab ? 'on' : ''}" data-tab="${k}"><b>${l}</b><span>${n}</span></button>`).join('')}</div><span>${pick}</span></div>
                <div class="acap-note" style="margin:0 0 8px">${tab === 'pairs' ? 'Each row is one NIFTY setting and one SENSEX setting, judged as one account. USE fills both.' : `USE fills the ${tab} setting only and keeps the other index as it is; the table on top then shows the two together.`}${window.BtSlip() ? ` After ₹${window.BtSlip()} slippage a trade.` : ''}</div>
                ${opt.key !== optKey() ? '<div class="bc-warn">The dates, slippage or tick box have changed since this search. Press ⚡ Optimize again.</div>' : ''}
                <div class="bc-warn">⚠ These settings are chosen knowing the past, so expect far less. Tested on 24 Dec 2026: the best pair chosen on prices up to August 2025 had a Score of 28 there and 1.6 after it, no better than the starting settings (2.2).</div>
                ${tab !== 'pairs' ? list(tab) : opt.picks.length ? `<div class="bc-scroll acap-list"><table class="bc-tbl acap-tbl"><thead><tr><th></th><th title="Buy when up % / stop % · sold at · bought until · side. Point at a cell for all of it">NIFTY setting</th><th title="Buy when up % / stop % · sold at · bought until · side. Point at a cell for all of it">SENSEX setting</th><th class="r">Score</th><th class="r">Net ₹</th><th class="r">Max drawdown ₹</th><th class="r">Win %</th><th class="r">Profit factor</th><th class="r">Worst trade ₹</th><th class="r">Trades</th><th class="r">Months +</th><th class="r">Capital ₹</th><th class="r">Return a year</th><th class="r" title="Trades before ${day}">1st half ₹</th><th class="r" title="Trades from ${day}">2nd half ₹</th><th></th></tr></thead>
                <tbody>${opt.picks.map((p, g) => `<tr><td colspan="16" style="padding-top:10px"><b>${p.name}</b> <span class="acap-dim">by ${esc(p.how)}</span></td></tr>` + p.rows.map((c, i) => row(c, g, i)).join('')).join('')}</tbody></table></div>`
                    : '<div class="acap-note">No pair made money on these dates.</div>'}`;
        }
        function top(box, ctx) {
            el = box; ctx0 = ctx;
            const on = SYMBOLS.filter(ctx.on), ready = on.filter(s => ctx.status(s) === 'done');
            const cells = (f, from) => {
                const y = window.BtYearReturn(f.net, f.cap, from, ctx.to);
                return `<td class="r">${f.n}</td><td class="r">${f.win.toFixed(1)} %</td><td class="r ${tone(f.net)}"><b>${inr(f.net)}</b></td><td class="r">${f.pf == null ? '—' : f.pf.toFixed(2)}</td>
                    <td class="r">${inr(f.dd)}</td><td class="r">${inr(f.worst)}</td><td class="r">${f.sc == null ? '—' : f.sc.toFixed(1)}</td><td class="r">${f.up} of ${f.mo}</td>
                    <td class="r">${inr(f.cap)}</td><td class="r ${y ? tone(y.x) : ''}">${y ? (y.x * 100).toFixed(0) + ' %' : '—'}</td>`;
            };
            const own = {};
            const line = (s) => {
                const st = ctx.status(s), rows = ctx.rows(s);
                const body = st === 'done' && rows.length ? cells(own[s] = figures([rows]), late(s))
                    : `<td colspan="10">${st === 'done' ? 'No trades on these dates' : st === 'running' ? 'Running…' : st === 'error' ? `<span class="bc-neg">Failed: ${esc(ctx.msg(s))}</span>` : ctx.running ? 'Waiting…' : 'Not run for these dates: press ▶ Run'}</td>`;
                return `<tr class="${ctx.on(s) ? '' : 'off'}"><td><label title="${esc(rule(settings[s]))}"><input type="checkbox" data-sym="${s}"${ctx.on(s) ? ' checked' : ''}> <i class="bc-dot" style="background:${COLORS[s]}"></i>${s}</label></td>${body}</tr>`;
            };
            const lines = SYMBOLS.map(line).join('');
            const both = on.length === 2 && ready.length === 2 && own.NIFTY && own.SENSEX ? figures(SYMBOLS.map(s => ctx.rows(s))) : null;
            const lone = SYMBOLS.filter(s => on.includes(s) && since[s] > ctx.from);
            box.innerHTML = `<div class="bc-scroll"><table class="bc-tbl acap-tbl"><thead><tr><th>Index</th><th class="r">Trades</th><th class="r">Win %</th><th class="r">Net ₹</th><th class="r">Profit factor</th>
                    <th class="r">Max drawdown ₹</th><th class="r">Worst trade ₹</th><th class="r">Score</th><th class="r">Months +</th><th class="r" title="The most premium open at one moment + the max drawdown">Capital ₹</th><th class="r" title="Net ₹ a year ÷ capital">Return a year</th></tr></thead>
                <tbody>${lines}<tr style="border-top:2px solid var(--oip-border)"><td><b>Both together</b></td>${both ? cells(both, ctx.from) : `<td colspan="10">${on.length < 2 ? 'Tick both to combine them' : ctx.running ? 'After both have run' : '—'}</td>`}</tr></tbody></table></div>
                ${both ? `<div class="acap-note">Drawdown: ${inr(own.NIFTY.dd)} + ${inr(own.SENSEX.dd)} would be ${inr(own.NIFTY.dd + own.SENSEX.dd)} if both fell at the same time. Together it was <b>${inr(both.dd)}</b>.</div>` : ''}
                ${lone.length ? `<div class="bc-warn">${lone.map(s => `${s} option prices start on ${dmy(since[s])}`).join(' and ')}, so the days before that hold ${SYMBOLS.filter(s => !lone.includes(s)).join('') || 'no'} trades only. For a fair comparison set From to ${dmy(since.SENSEX)}.</div>` : ''}
                <details class="acap-how"${how ? ' open' : ''}><summary>Settings used</summary><ul>${SYMBOLS.map(s => `<li><b>${s}:</b> ${esc(rule(settings[s]))}</li>`).join('')}</ul>
                    To change one, close this popup, pick that index on the form, edit its boxes or press USE on a Find Best Params row, then open Combined again. Or press ⚡ Optimize.
                    The ${esc(settings.NIFTY.slippage_pct)} % slippage on each side is already in these figures; the Slippage box above takes off more.</details><div data-opt></div>`;
            paintOptimize();
        }
        popup = window.BtGroupCombined({
            prefix, defs, optimize, title: '🧩 Combined — NIFTY + SENSEX', basis: 'net', from: since.SENSEX,
            subtitle: 'Both indices BACKTESTed on their own settings and merged into one book, net of brokerage.',
            lazy: true, loading: true, deploy: false, hide: ['Basis', 'CapBtn', 'Rbi'], runLabel: '▶ Run', csvName: 'combined_overnight_option_momentum.csv', top,
        });
        return { popup, wire() {
            if (!el || el.dataset.wired) return;
            el.dataset.wired = '1';
            box0 = el.closest('.bc-body');
            $('Best').title = 'Find the NIFTY setting and the SENSEX setting that work best together, as one account';
            el.addEventListener('click', e => {
                const b = e.target.closest('[data-use]');
                if (b) { const [g, i] = b.dataset.use.split(':'); const c = opt.picks[g].rows[i]; useThese({ NIFTY: c.nifty, SENSEX: c.sensex }); return; }
                const one = e.target.closest('[data-one]');
                if (one) { const [s, i] = one.dataset.one.split(':'); useThese({ [s]: opt.lists[s][i] }); return; }
                const t = e.target.closest('[data-tab]');
                if (t) { tab = t.dataset.tab; paintOptimize(); }
            });
            el.addEventListener('toggle', e => { if (e.target.classList.contains('acap-how')) how = e.target.open; }, true);
            el.addEventListener('change', e => {
                if ('bothsides' in e.target.dataset) { bothSides = e.target.checked; paintOptimize(); return; }
                const s = e.target.dataset.sym;
                if (s) popup.tickOnly(SYMBOLS.filter(x => el.querySelector(`[data-sym="${x}"]`).checked));
            });
        } };
    }

    const sigOf = (settings) => JSON.stringify(settings) + new Date().toDateString();
    let opening = false;
    window.BtstCombined = { async open() {
        if (opening || !window.BmSettings) return;
        opening = true;
        try {
            const { settings, since } = window.BmSettings(), sig = sigOf(settings);
            if (!made || made.sig !== sig) {            // a changed setting starts afresh; else what has run is shown
                if (made) await made.popup.remove();
                made = { sig, ...make(settings, since) };
            }
        } finally { opening = false; }
        made.popup.openOn(made.ran ? SYMBOLS.filter(s => made.popup.isTicked(s)) : SYMBOLS);
        made.ran = true; made.wire();
    } };
})();
