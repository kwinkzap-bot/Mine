/* 🧩 Combined — Simple Trader (/backtest → ⛏️ Mine → 🎓 Simple Trader; 2026-12-31, the user: "Add button combined, if we click that in
 * popup list all best params of 15 each and load all data. Keep optimize and Capital needed and run again button").
 *
 * Find Best Params runs for NIFTY, BANKNIFTY and SENSEX, one after another, on the form's other boxes; the best 15 rows of each index's
 * 3-minute and 5-minute board are listed with tick boxes and open in the shared Combined popup (BtGroupCombined) with the trades
 * their board priced, so the report, 💰 Capital needed and ⚡ Optimize read them at once. Each index's result is kept in this browser
 * (BtCache): opening the popup runs only what is missing, Run again runs all three and overwrites. The popup is made afresh each
 * time a result comes in (its rows are fixed when it is made); the ticks are carried over.
 */
(function () {
    'use strict';
    const TOP = 15, TFS = [['3minute', '3 min'], ['5minute', '5 min']], SINCE = { SENSEX: '2024-05-27' };
    const SIDE = { long: 'CE', short: 'PE', BUY: 'CE', SELL: 'PE' }, HUE = { NIFTY: 205, BANKNIFTY: 28, SENSEX: 150 };
    const DATES = 'bt_simple_combined_dates_v1', TARGETS = 'bt_simple_combined_targets_v1';
    const targets = { cap: 100000, net: 1000000, ret: 2 };          // 🎯 ⚡ Optimize's boxes (the user, 2026-12-31)
    try { const t = JSON.parse(localStorage.getItem(TARGETS)); Object.keys(targets).forEach(k => { if (t && t[k] >= 0) targets[k] = t[k]; }); } catch (e) { /* none kept */ }
    const esc = (s) => String(s == null ? '' : s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
    const inr = (v) => (v < 0 ? '−₹' : '₹') + Math.abs(Math.round(v)).toLocaleString('en-IN');
    const today = () => { const d = new Date(); return d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0'); };
    const dmy = (iso) => String(iso).split('-').reverse().join('-');
    const okDate = (s) => /^20[12]\d-\d\d-\d\d$/.test(s);

    /** A Find Best Params answer → its rows, best 15 of each board, each with its trades. */
    function rowsOf(symbol, data, slip = 0) {
        const lot = (window.INDEX_LOTS || {})[symbol] || { NIFTY: 65, BANKNIFTY: 30, SENSEX: 20 }[symbol], out = [];
        TFS.forEach(([tf, label]) => {
            const b = (data.boards || {})[tf];
            (b ? b.results : []).slice(0, TOP).forEach((r, i) => {
                if (!r.book || !r.book.length) return;
                const need = window.BtCapitalNeeder([r.book.map(e => ({ entry: e[0], exit: e[1], prem: e[4], lots: e[6], lotSize: lot, nb: e[9] - slip }))]);
                out.push({ id: `${symbol}_${tf}_${i + 1}`, symbol, tf, label, n: i + 1, board: `${symbol} ${tf}`, lot, r, swept: b.swept || [],
                    trades: r.total_trades, cap: need([0]), left: r.unpriced || 0, ...figures(r.book, slip) });
            });
        });
        return out;
    }
    /** A row's figures after brokerage and `slip` ₹ a trade, as the report and ⚡ Optimize read them. */
    function figures(book, slip) {
        let net = 0, peak = 0, dd = 0, wins = 0, up = 0, down = 0, worst = 0;
        [...book].sort((a, b) => a[1] < b[1] ? -1 : a[1] > b[1] ? 1 : 0).forEach(e => {
            const v = e[9] - slip;
            net += v; peak = Math.max(peak, net); dd = Math.max(dd, peak - net); worst = Math.min(worst, v);
            if (v > 0) { wins++; up += v; } else down -= v;
        });
        const win = 100 * wins / book.length;
        return { net, dd, win, worst, pf: down ? up / down : 0, score: dd ? net / dd * win / 50 : 0 };
    }
    const presetOf = (x) => x.r.book.map(e => ({ entry_time: e[0], exit_time: e[1], option_type: SIDE[e[2]] || e[2], strike: e[3], entry_premium: e[4],
        exit_premium: e[5], lots: e[6], exit_reason: e[7], gross_pnl_rupees: e[8], pnl_rupees: e[9], pnl: e[9] }));

    // ── 🔭 Check on unseen years (2026-12-31, the user: "Add the check") ──
    // Find Best Params again with the last years kept from it (`later_from`), then ⚡ Optimize's own picks among those rows, then what
    // those very sets made in the years kept aside. Its rows are other rows than the list's: the list was chosen on every year.
    /** One account of trades [entry, ₹, exit, premium ₹], at most `limit` open at once (0 = any). */
    function walk(trades, limit) {
        let open = [], net = 0, hi = 0, dd = 0, peak = 0, n = 0, wins = 0, worst = 0;
        [...trades].sort((a, b) => a[0] < b[0] ? -1 : a[0] > b[0] ? 1 : 0).forEach(t => {
            open = open.filter(o => o[2] > t[0]);
            if (limit && open.length >= limit) return;
            open.push(t);
            peak = Math.max(peak, open.reduce((s, o) => s + o[3], 0));
            net += t[1]; n++; if (t[1] > 0) wins++;
            hi = Math.max(hi, net); dd = Math.max(dd, hi - net); worst = Math.min(worst, t[1]);
        });
        return { n, net, win: n ? 100 * wins / n : 0, dd, worst, cap: peak + dd };
    }
    /** answers = {index: its Find Best Params answer with `later` books}. want = the 🎯 boxes; its net is for `yrsAll` years. */
    async function unseen(answers, { from, cut, to, slip, want, onProgress }) {
        const before = new Date(Date.parse(cut) - 864e5).toISOString().slice(0, 10), day = 864e5 * 365.25, years = (a, b) => (Date.parse(b) - Date.parse(a) + 864e5) / day;
        const yE = years(from, before), yL = years(cut, to), from3 = new Date(Date.parse(cut) - 3 * day).toISOString().slice(0, 10), last = [from3 > from ? from3 : from, before];
        const rows = Object.keys(answers).flatMap(s => rowsOf(s, answers[s], slip)).sort((a, b) => a.id.localeCompare(b.id));
        rows.forEach(x => { const t = (b) => b.map(e => [e[0], e[9] - slip, e[1], e[4] * e[6] * x.lot]); x.early = t(x.r.book); x.late = t(x.r.later || []); x.lateNet = x.late.reduce((s, t) => s + t[1], 0); });
        const cand = rows.filter(x => x.net > 0), out = { rows: rows.length, yE, yL, cut, picks: [], boards: [], left: rows.reduce((s, x) => s + (x.r.later_unpriced || 0), 0) };
        Object.keys(answers).filter(k => rows.some(x => x.symbol === k)).forEach(symbol => {
            const r = rows.filter(x => x.symbol === symbol), mid = r.map(x => x.lateNet).sort((a, b) => a - b)[r.length >> 1];
            out.boards.push({ symbol, n: r.length, good: r.filter(x => x.lateNet > 0).length, mid: mid / yL });
        });
        if (!cand.length) return out;
        const need = window.BtCapitalNeeder(cand.map(x => x.r.book.map(e => ({ entry: e[0], exit: e[1], prem: e[4], lots: e[6], lotSize: x.lot, nb: e[9] - slip }))));
        const res = await window.BtCombSearch(cand.map(x => ({ group: x.board, trades: x.early.map(t => [t[0], t[1]]) })), { minWin: 0, onProgress: (k, of) => onProgress(k / of / 2) });
        const front = res.front.map(c => ({ ...c, worst: Math.min(...c.idx.flatMap(i => cand[i].early.map(t => t[1]))) })), caps = new Map(), capOf = (c) => { if (!caps.has(c)) caps.set(c, need(c.idx)); return caps.get(c); };
        const score = (c) => c.net / Math.max(c.dd, 1) * c.wins / c.n;
        const aim = await window.BtTargets(cand.map(x => ({ trades: x.early })), { cap: want.cap, net: want.net * yE / (yE + yL), ret: want.ret, last, onProgress: (x) => onProgress(0.5 + x / 2) });
        const add = (name, how, sets) => {
            const all = sets.map(c => ({ ids: c.idx.map(i => cand[i].id), maxOpen: c.maxOpen || 0, early: walk(c.idx.flatMap(i => cand[i].early), c.maxOpen), late: walk(c.idx.flatMap(i => cand[i].late), c.maxOpen) }));
            if (all.length) out.picks.push({ name, how, ...all[0], sets: all.length, good: all.filter(a => a.late.net > 0).length });
        };
        add('🎯 Your targets', aim.met ? 'reached on the early years' : 'closest on the early years', aim.rows);
        add('🏅 Best on all six', '', window.BtSixPoints(front, capOf).rows);
        add('⭐ Best score', '', [...front].sort((a, b) => score(b) - score(a)).slice(0, 5));
        add('🟰 Best row of each board', 'no search over sets', [{ idx: cand.map((x, i) => i).filter(i => cand[i].n === 1) }].filter(c => c.idx.length));
        return out;
    }
    window.SimpleCombinedRows = { rowsOf, presetOf, walk, unseen };       // the test reads them

    const settings = (x) => x.swept.filter(k => k !== 'timeframe' && k !== 'gates' && x.r[k] !== undefined && !(k.startsWith('prem_') && !+x.r.prem_be_pct)).map(k => `${NAME[k] || k} ${x.r[k]}`).join(' · ');
    const NAME = { st_period: 'SuperTrend', st_mult: '×', rsi_level: 'RSI', bb_period: 'BB', bb_mult: '×', wr_level: '%R', cci_level: 'CCI', cpr_narrow: 'CPR <',
        stop_mode: 'stop', sl_pct: 'SL %', tsl_x: 'TSL X', tsl_y: 'TSL Y', prem_be_pct: 'lock when up %', prem_lock_pct: 'lock at %', entry_start: 'from',
        entry_end: 'until', exit_cutoff: 'out', max_trades_per_day: 'a day' };

    let popup = null, P = '', made = 0, run = 0, busy = null, bad = [], ats = {}, boards = {}, list = [], off = new Set(), known = new Set(), bodies = {}, dates = null, form = '';
    let slip = 0, onePer = true, sort = ['', 1], drawn = null, drawnSlip = 0, asked = false;        // asked: the button was pressed, so the next one made is shown
    const $ = (k) => document.getElementById(P + k);
    const F = () => window.SimpleTraderForm;
    const bodyOf = (s) => { const from = dates.from > (SINCE[s] || '') ? dates.from : SINCE[s]; return { ...bodies[s], start_date: from, end_date: dates.to, slippage: slip }; };
    const keyOf = (s) => 'simplecomb|v2|' + JSON.stringify(bodyOf(s));

    function progressText(p) {
        const tf = (TFS.find(t => t[0] === (p.board || p.timeframe)) || [])[1], n = p.total ? `${p.done} of ${p.total}` : '';
        if (p.stage === 'pricing') return `${tf || ''} pricing row ${n}`;
        return p.total ? `${tf ? tf + ' ' : ''}${n} settings tried` : 'reading candles';
    }
    async function sweep(body, alive, said) {
        let d = await (await fetch('/api/backtest/st-bb-rsi/optimise', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })).json();
        if (!d.success || !d.task_id) throw new Error(d.error || 'Find Best Params did not start');
        const id = d.task_id;
        do {
            await new Promise(r => setTimeout(r, 1500));
            if (!alive()) return null;
            d = await (await fetch('/api/backtest/st-bb-rsi/optimise/status/' + id)).json();
            if (d.status === 'running') said(progressText(d.progress || {}));
        } while (d.status === 'running');
        if (d.success === false || !d.boards) throw new Error(d.error || 'Find Best Params failed');
        const slim = {};            // only what the popup reads: 15 rows a board, not the whole answer
        TFS.forEach(([tf]) => { const b = d.boards[tf]; if (b) slim[tf] = { swept: b.swept, option_error: b.option_error, results: (b.results || []).slice(0, TOP) }; });
        return { boards: slim };
    }

    /** The three results for the dates on show: the kept ones, and a run for each that is missing (`force`: for all). */
    async function load(force) {
        const my = ++run, syms = F().symbols, before = force ? { ...boards } : {};
        bad = []; busy = null; chk = null;
        if (!force) { boards = {}; ats = {}; }
        const kept = await window.BtCache.getMany(syms.map(keyOf));
        if (my !== run) return;
        const todo = syms.filter((s, i) => { if (!kept[i] || force) return true; boards[s] = kept[i].v; ats[s] = kept[i].at; return false; });
        if (todo.length) busy = { of: todo.length, done: 0, now: Object.fromEntries(todo.map(s => [s, 'starting'])) };
        await rebuild();
        let turn = Promise.resolve();       // the indexes run side by side; the popup is redrawn for one at a time
        await Promise.all(todo.map(async (s) => {
            try {
                if (bodyOf(s).start_date > dates.to) throw new Error(`option prices start on ${dmy(SINCE[s])}`);
                const d = await sweep(bodyOf(s), () => my === run, (t) => { busy.now[s] = t; paintBusy(); });
                if (!d) return;
                const err = Object.values(d.boards).map(b => b.option_error).find(Boolean);
                if (err) throw new Error(`the options could not be priced (${err})`);
                boards[s] = d; ats[s] = Date.now();
                await window.BtCache.put(keyOf(s), d);
            } catch (e) { if (my === run) bad.push(`${s}: ${e.message || e}${before[s] ? ' — the earlier result is shown' : ''}`); }
            if (my !== run) return;
            delete busy.now[s];
            if (++busy.done === todo.length) busy = null;
            await (turn = turn.then(() => my === run && rebuild()));
        }));
        if (my !== run) return;
        if (!bad.length) try { localStorage.setItem(DATES, JSON.stringify({ ...dates, slip })); } catch (e) { /* private window */ }
    }

    // The check: started by every ⚡ Optimize; its three searches are kept, so a second one takes only the search over sets.
    let chk = null, aside = 2;
    try { aside = +localStorage.getItem('bt_simple_combined_aside_v1') || 2; } catch (e) { /* private window */ }
    async function check(force) {
        if (busy || (chk && chk.now)) return;
        const my = run, used = slip, cut = new Date(Date.parse(dates.to)); cut.setUTCFullYear(cut.getUTCFullYear() - aside); cut.setUTCDate(cut.getUTCDate() + 1);
        const at = cut.toISOString().slice(0, 10), mine = chk = { now: {}, notes: [], aside };
        const alive = () => my === run && chk === mine, answers = {}, body = (s) => ({ ...bodyOf(s), later_from: at }), key = (s) => 'simplecheck|v1|' + JSON.stringify(body(s));
        paintCheck();
        try {
            const syms = F().symbols.filter(s => { const ok = bodyOf(s).start_date < at; if (!ok) mine.notes.push(`${s} is not in it: its option prices start on ${dmy(bodyOf(s).start_date)}, inside the years kept aside.`); return ok; });
            syms.forEach(s => { const m = Math.round((Date.parse(at) - Date.parse(bodyOf(s).start_date)) / 2.63e9); if (m < 12) mine.notes.push(`${s}'s rows were chosen on ${m} months only: its option prices start on ${dmy(bodyOf(s).start_date)}.`); });
            const kept = await window.BtCache.getMany(syms.map(key));
            await Promise.all(syms.map(async (s, i) => {
                if (kept[i] && !force) { answers[s] = kept[i].v; return; }
                mine.now[s] = 'starting'; paintCheck();
                const d = await sweep(body(s), alive, (t) => { mine.now[s] = t; paintCheck(); });
                if (!d) return;
                delete mine.now[s];
                const err = Object.values(d.boards).map(b => b.option_error).find(Boolean);
                if (err) throw new Error(`${s}: the options could not be priced (${err})`);
                if (!Object.values(d.boards).some(b => b.results.some(r => r.later))) throw new Error('the app needs a restart before it can do this check');
                answers[s] = d; await window.BtCache.put(key(s), d);
            }));
            if (!alive()) return;
            mine.now = { Sets: 'searching' }; paintCheck();
            mine.res = await unseen(Object.fromEntries(syms.map(s => [s, answers[s]])), { from: dates.from, cut: at, to: dates.to, slip: used, want: targets, onProgress: (x) => { if (alive()) { mine.now.Sets = `${Math.round(100 * x)} %`; paintCheck(); } } });
        } catch (e) { mine.error = e.message || String(e); }
        mine.now = null;
        if (alive()) paintCheck();
    }
    function paintCheck() {
        const box = popup && $('Check');
        if (!box) return;
        const yr = (n) => n.toFixed(1).replace(/\.0$/, '') + (n < 1.05 && n > 0.95 ? ' year' : ' years'), c = chk, r = c && c.res;
        const cells = (f, y) => `<td class="r">${f.n}</td><td class="r">${f.win.toFixed(1)}</td><td class="r ${f.net >= 0 ? 'bc-pos' : 'bc-neg'}">${inr(f.net / y)}</td><td class="r bc-neg">${inr(f.dd)}</td><td class="r">${inr(f.cap)}</td><td class="r ${f.net >= 0 ? 'bc-pos' : 'bc-neg'}">${f.cap ? (f.net / y / f.cap).toFixed(2) : '–'}×</td>`;
        const head = '<th class="r">Trades</th><th class="r">Win %</th><th class="r">Net ₹ a year</th><th class="r">Max DD ₹</th><th class="r">Capital ₹</th><th class="r">Return a year</th>';
        box.innerHTML = `<div class="bc-picks" style="margin:6px 0"><b style="font-size:13px">🔭 Check on unseen years</b>
            <label style="font-size:12px">Years kept aside <select data-aside>${[1, 2, 3].map(n => `<option${n === aside ? ' selected' : ''}>${n}</option>`).join('')}</select></label>
            <button type="button" class="bc-pick" data-check${busy || !list.length || (c && c.now) ? ' disabled' : ''}>${r ? 'Check again' : 'Check'}</button></div>`
            + (c && c.now ? `<div class="bc-load"><i class="bc-spin"></i><div class="bc-load-t"><b>Choosing settings without the last ${yr(c.aside)}</b><span>${esc(Object.entries(c.now).map(x => x.join(' ')).join(' · '))}</span></div></div>` : '')
            + (c && c.error ? `<div class="acap-note bc-neg">The check stopped: ${esc(c.error)}</div>` : '')
            + (r ? `<div class="bc-scroll"><table class="bc-tbl"><thead><tr><th>Set (#1 of each pick)</th><th>Years</th>${head}<th class="r" title="How many of the pick's best 5 sets made money in the unseen years">Best 5 up</th></tr></thead>
            <tbody>${r.picks.map(p => `<tr><td rowspan="2" title="${esc(p.ids.join('\n'))}"><b>${p.name}</b><br><span class="acap-dim">${p.ids.length} rows${p.maxOpen ? ` · max ${p.maxOpen} open` : ''}${p.how ? ' · ' + p.how : ''}</span></td><td class="acap-dim">Chosen on · ${yr(r.yE)}</td>${cells(p.early, r.yE)}<td></td></tr>
                <tr style="font-weight:600"><td>Unseen · ${yr(r.yL)}</td>${cells(p.late, r.yL)}<td class="r">${p.sets > 1 ? `${p.good} of ${p.sets}` : '–'}</td></tr>`).join('')
                || '<tr><td colspan="9">No row made a profit on the early years.</td></tr>'}</tbody></table></div>
            <div class="acap-note" style="margin:6px 0 10px">Single rows that made money in the unseen years: ${r.boards.map(b => `<b>${b.symbol}</b> ${b.good} of ${b.n} (middle row ${inr(b.mid)} a year)`).join(' · ')}.<br>
            Rows and sets here were chosen without the years from ${dmy(r.cut)} on, so the Unseen lines are closer to what to expect than the tables above. It can still flatter a little: the strategy's rules were written with all years in view.${r.left ? ` ${r.left} trades in the unseen years have no option price and are left out.` : ''}</div>` : '')
            + (c && c.notes.length ? `<div class="acap-note">${c.notes.map(esc).join('<br>')}</div>` : '');
    }

    // ── The popup ──
    async function rebuild() {
        const was = popup, open = !was || was.isOpen() || asked, capOpen = !was || $('CapBtn').classList.contains('on'), basis = was ? $('Basis').value : 'net';
        list = F().symbols.flatMap(s => boards[s] ? rowsOf(s, boards[s], window.BtSlip()) : []);
        list.forEach(x => { if (!known.has(x.id)) { known.add(x.id); if (x.n > 1) off.add(x.id); } });     // first shown: the best row of each board
        const defs = list.map(x => ({
            id: x.id, name: `${x.symbol} · ${x.label} #${x.n}`, symbol: x.symbol, interval: x.tf, lot: x.lot, side: 'CE', ep: 'st-all-indicators', board: x.board,
            color: `hsl(${HUE[x.symbol] + (x.tf === '5minute' ? 22 : 0)} 68% ${32 + x.n * 2}%)`, ...(SINCE[x.symbol] ? { minStart: SINCE[x.symbol] } : {}),
            build: () => { const { strategy, symbol, interval, start_date, end_date, ...p } = bodyOf(x.symbol); x.swept.concat(Object.keys(x.r).filter(k => k.startsWith('use_'))).forEach(k => { if (k !== 'timeframe' && k !== 'gates' && x.r[k] !== undefined) p[k] = x.r[k]; }); return p; },
            preset: presetOf(x), presetAt: ats[x.symbol],
        }));
        asked = false;
        P = 'scmb' + (++made); drawn = null;
        popup = window.BtGroupCombined({
            prefix: P, defs, selected: list.filter(x => !off.has(x.id)).map(x => x.id), title: '🧩 Combined — Simple Trader', basis, from: dates.from, to: dates.to,
            subtitle: 'The best 15 Find Best Params rows of each index and timeframe, merged into one account.',
            lazy: true, cache: true, deploy: false, hide: ['Run', 'Recalc', 'Rbi'], optGroupOf: (d) => onePer ? d.board : null, optScore: true, optSix: true, capSlip: true, onOptimize: () => check(false), targets, onTargets: (t) => { try { localStorage.setItem(TARGETS, JSON.stringify(t)); } catch (e) { /* private window */ } }, rulesKey: 'bt_simple_combined_rules_v1',
            empty: () => busy ? 'Results appear here as each index finishes.' : list.length ? 'No strategy is ticked. Tick one in the list above.' : 'No results yet. Press Run again.',
            csvName: 'combined_simple_trader.csv', top: draw,
        });
        popup.open();                      // built by opening; closed again when the user had closed it mid-run
        const again = document.createElement('button');
        again.type = 'button'; again.id = P + 'Again'; again.className = 'bc-run bc-run-alt rf-btn'; again.textContent = 'Run again';
        again.title = 'Run Find Best Params again for NIFTY, BANKNIFTY and SENSEX on these dates';
        again.onclick = () => { slip = window.BtSlip(); load(true); };
        $('CapBtn').after(again);
        if (capOpen) $('CapBtn').click();
        const box = document.createElement('div');
        box.id = P + 'Check';
        box.onclick = (e) => { if (e.target.closest('[data-check]')) check(!!(chk && chk.res)); };
        box.onchange = (e) => { if ('aside' in e.target.dataset) { aside = +e.target.value; try { localStorage.setItem('bt_simple_combined_aside_v1', aside); } catch (x) { /* private window */ } chk = null; check(false); } };
        $('Opt').after(box);
        let timer = 0;
        ['From', 'To'].forEach(k => $(k).addEventListener('change', () => { clearTimeout(timer); timer = setTimeout(() => {
            const from = $('From').value, to = $('To').value;
            if (okDate(from) && okDate(to) && from < to && (from !== dates.from || to !== dates.to)) { dates = { from, to }; load(false); }
        }, 900); }));
        paintBusy();
        if (was) await was.remove();
        document.body.style.overflow = open ? 'hidden' : '';
        if (!open) document.getElementById(P + 'Close').click();
    }
    function paintBusy() {
        if (!popup || !$('Busy')) return;
        $('Again').disabled = $('Best').disabled = !!busy;
        paintCheck();
        if (!busy && !list.length) $('Best').disabled = true;
        $('Busy').innerHTML = !busy ? '' : `<div class="bc-load"><i class="bc-spin"></i><div class="bc-load-t"><b>Finding the best settings · ${busy.done} of ${busy.of} finished</b><span>${esc(Object.entries(busy.now).map(x => x.join(' ')).join(' · '))}</span></div>
            <div class="bc-load-bar"><i style="width:${busy.done / busy.of * 100}%"></i></div></div>`;
    }

    const COLS = [['trades', 'Trades'], ['win', 'Win %'], ['pf', 'PF'], ['net', 'Net ₹'], ['dd', 'Max DD ₹'], ['worst', 'Worst trade'], ['score', 'Score'], ['cap', 'Capital ₹']];
    const PICKS = () => [['All', () => true], ['Best of each', x => x.n === 1], ...F().symbols.map(s => [s, x => x.symbol === s]), ...TFS.map(([tf, l]) => [l, x => x.tf === tf]), ['None', () => false]];
    function draw(el, ctx) {
        off = new Set(list.filter(x => !ctx.on(x.id)).map(x => x.id));
        if (drawn !== el) {
            drawn = el;
            el.innerHTML = `<div id="${P}Busy"></div><div id="${P}List"></div>`;
            el.addEventListener('change', (e) => {
                if ('one' in e.target.dataset) { onePer = e.target.checked; return; }
                const id = e.target.dataset.row;
                if (id) popup.tickOnly(list.filter(x => x.id === id ? e.target.checked : !off.has(x.id)).map(x => x.id));
            });
            el.addEventListener('click', (e) => {
                const t = e.target.closest('[data-pick],[data-sort],[data-use],[data-now],[data-again]');
                if (!t) return;
                if (t.dataset.pick) popup.tickOnly(list.filter(PICKS()[+t.dataset.pick][1]).map(x => x.id));
                else if ('again' in t.dataset) { slip = window.BtSlip(); load(false); }
                else if ('now' in t.dataset) { dates = { ...dates, to: today() }; load(false); }
                else if (t.dataset.use) {
                    const x = list.find(y => y.id === t.dataset.use);
                    $('Close').click();
                    F().apply(x.symbol, { ...x.r, timeframe: x.tf }, ['timeframe', ...x.swept.filter(k => k !== 'timeframe')], dates.from, dates.to);
                } else { sort = sort[0] === t.dataset.sort ? [sort[0], -sort[1]] : [t.dataset.sort, t.dataset.sort === 'dd' || t.dataset.sort === 'cap' ? 1 : -1]; drawList(); }
            });
        }
        const now = window.BtSlip();
        if (drawnSlip !== now) { drawnSlip = now; list = F().symbols.flatMap(s => boards[s] ? rowsOf(s, boards[s], now) : []); }
        drawList();
    }
    function drawList() {
        const box = $('List'), at = box.querySelector('.acap-list')?.scrollTop || 0, on = list.filter(x => !off.has(x.id));
        const notes = bad.map(b => `<span class="bc-neg">${esc(b)}</span>`);
        if (!busy && list.length && dates.to < today()) notes.push(`Results up to ${dmy(dates.to)}. <button type="button" class="bc-pick" data-now>Update to today</button>`);
        if (!busy && list.length && drawnSlip !== slip) notes.push(`These rows were searched with ₹${slip} slippage a trade; the box now says ₹${drawnSlip}. <button type="button" class="bc-pick" data-again>Search again</button>`);
        const short = list.filter(x => x.left > 0.05 * (x.trades + x.left));        // a few always have none
        if (short.length) notes.push(`${short.length} rows have over 5 % of their trades without an option price; those trades are left out. Run again may find more of them.`);
        const rows = sort[0] ? [...list].sort((a, b) => (a[sort[0]] - b[sort[0]]) * sort[1]) : list;
        const same = (f) => list.every(x => !!f(x) === !off.has(x.id));
        box.innerHTML = (notes.length ? `<div class="acap-note" style="margin:0 0 8px">${notes.join('<br>')}</div>` : '') + (!list.length ? '' : `
          <div class="bc-picks">${PICKS().map(([l, f], i) => `<button type="button" class="bc-pick${same(f) ? ' on' : ''}" data-pick="${i}">${l}${l === 'All' ? ' ' + list.length : ''}</button>`).join('')}
            <label style="margin-left:auto;font-size:12px" title="Rows of one index and timeframe share many of their trades. On: Optimize picks at most one of them, except in its 🎯 capital and net pick, where the Max open rule limits the size."><input type="checkbox" data-one${onePer ? ' checked' : ''}> Optimize: one row per index and timeframe</label></div>
          <div class="acap-list" style="max-height:340px;margin-bottom:10px"><table class="bc-tbl acap-tbl"><thead><tr><th></th><th>Index</th><th>Timeframe</th><th>Row</th>
            ${COLS.map(([k, l]) => `<th class="r" data-sort="${k}" style="cursor:pointer">${l}${sort[0] === k ? (sort[1] < 0 ? ' ▾' : ' ▴') : ''}</th>`).join('')}<th></th><th>Settings</th></tr></thead>
            <tbody>${rows.map(x => `<tr class="${off.has(x.id) ? 'off' : ''}"><td><input type="checkbox" data-row="${x.id}" aria-label="${x.symbol} ${x.label} row ${x.n}"${off.has(x.id) ? '' : ' checked'}></td>
              <td><b>${x.symbol}</b></td><td>${x.label}</td><td>#${x.n}</td><td class="r"${x.left ? ` title="${x.left} more have no option price"` : ''}>${x.trades}${short.includes(x) ? ` <span class="acap-dim">of ${x.trades + x.left}</span>` : ''}</td>
              <td class="r">${x.win.toFixed(1)}</td><td class="r">${(x.pf || 0).toFixed(2)}</td><td class="r ${x.net >= 0 ? 'bc-pos' : 'bc-neg'}">${inr(x.net)}</td><td class="r bc-neg">${inr(x.dd)}</td>
              <td class="r bc-neg">${inr(x.worst)}</td><td class="r">${x.score.toFixed(1)}</td><td class="r">${inr(x.cap)}</td><td><button type="button" class="acap-go" data-use="${x.id}" title="Put these settings in the form">USE</button></td>
              <td class="acap-dim">${esc(x.r.gates || '')} · ${esc(settings(x))}</td></tr>`).join('')}</tbody></table></div>
          <div class="acap-note" style="margin:0 0 10px">${on.length} of ${list.length} rows ticked, each at the form's lots. Every figure is after brokerage${drawnSlip ? ` and ₹${drawnSlip} slippage a trade` : ''}. Rows of one index and timeframe share many of their trades, so ticking several adds size more than safety.</div>`);
        const l = box.querySelector('.acap-list');
        if (l) l.scrollTop = at;
    }

    window.SimpleCombined = { async open() {
        let next;
        try { next = Object.fromEntries(F().symbols.map(s => [s, F().payload(s)])); }
        catch (e) { window.showNotification?.(`Combined could not open: ${e.message || e}`, 'error'); return; }
        Object.values(next).forEach(b => { delete b.slippage; });          // bodyOf adds the one searched with
        const p = next.NIFTY, sig = JSON.stringify(next);
        if (popup && (busy || form === sig)) { popup.open(); return; }          // the same form: as it was left, a run still going on
        bodies = next; form = sig;
        dates = { from: p.start_date, to: p.end_date };
        slip = window.BtSlip();
        // The last finished result opens at once when only the end date or the slippage has moved on; its notes offer the update.
        try {
            const last = JSON.parse(localStorage.getItem(DATES));
            if (last && last.from === dates.from && (last.to < dates.to || last.slip !== slip) && !(await window.BtCache.getMany(F().symbols.map(keyOf))).every(Boolean)) {
                const now = dates, at = slip;
                dates = { from: last.from, to: last.to };
                slip = last.slip || 0;
                if (!(await window.BtCache.getMany(F().symbols.map(keyOf))).every(Boolean)) { dates = now; slip = at; }
            }
        } catch (e) { /* none kept */ }
        asked = true;
        load(false);
    } };
})();
