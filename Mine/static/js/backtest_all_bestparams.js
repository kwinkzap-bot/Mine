/* 🔎 All Find Best Params (2026-12-08, the user: "add one button … list the backtest group with checkbox (ST Touch Break,
 * Hull Suite, 3 SuperTrend, All Indicators), default selected all … hit the Find Best Params logic for all the groups and
 * list for NIFTY, BANKNIFTY and SENSEX … run backtest for all the rows and display the data. Keep optimize button also").
 *
 * One popup beside 🧩 All groups on /backtest:
 *   1. tick groups and indices, press ⚡ Find Best Params — each (group, index) is that group's own Find Best Params
 *      (the same POST the page's button sends, its payload read off the page's own boxes for that strategy, with the
 *      index's premium and lot), run one after another on the server;
 *   2. every board's best N rows (the ones that carry their option-priced trades) are listed with trades, win %, net,
 *      max DD, worst trade and Score — tick which to carry on;
 *   3. ▶ Backtest rows / ⚡ Optimize open them in a Combined popup (backtest_combined.js's groupCombined, as 🧩 All groups,
 *      one section per group → index). Each row arrives with the trades its board priced, so the report and ⚡ Optimize
 *      read at once; ▶ BACKTESTs every ticked row again for real, each with its own index, timeframe and numbers.
 * Kept across reloads (2026-12-09, the user: "cache the whole data … keep a recalculate button"): each finished Find Best
 * Params is saved as it finishes in this browser (window.BtCache, IndexedDB) on its endpoint + the whole body it posted
 * (index, dates, lots, the strategy's boxes), with the rows that carry a book; hand-set ticks beside it; the popup's own
 * boxes in localStorage. Opening the popup, or changing a box, shows what is cached for those inputs at once; ⚡ Find Best
 * Params runs only what is missing; Recalculate runs everything ticked again and overwrites. The Combined popup keeps
 * each row's BACKTEST the same way (cfg.cache). The server's boards are the same for the same body until candles, RBI
 * dates or engine code change — that is what 🔄 is for.
 *
 * 🎓 Simple Trader (added the next day, the user: "include Simple Trader group also") is seven strategies, each its own
 * Find Best Params: the payload is the 🧩 Combined popup's for that strategy (window.BtSimpleDefs) with the index's premium
 * and lot; strategy 1 is the `mode: 'simple'` sweep, 2-7 post `strategy`. A strategy row under the groups picks which.
 */
(function () {
    'use strict';

    const anchor = document.getElementById('btCombinedAllBtn') || document.getElementById('btCombinedBtn');
    if (!anchor || typeof window.BtGroupCombined !== 'function') return;

    const $ = (id) => document.getElementById(id);
    const val = (id, d) => { const el = $(id); return el && el.value !== '' ? el.value : d; };
    const num = (id, d) => { const v = parseFloat(val(id, NaN)); return Number.isFinite(v) ? v : d; };
    const chk = (id, d) => { const el = $(id); return el ? !!el.checked : d; };
    const esc = (s) => String(s == null ? '' : s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
    const inr0 = (v) => (v < 0 ? '−₹' : '₹') + Math.abs(Math.round(v || 0)).toLocaleString('en-IN');
    const todayIso = () => { const d = new Date(); return d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0'); };
    const sleep = (ms) => new Promise(r => setTimeout(r, ms));

    const SYMBOLS = ['NIFTY', 'BANKNIFTY', 'SENSEX'];
    const LOT = { NIFTY: 65, BANKNIFTY: 30, SENSEX: 20, ...globalThis.INDEX_LOTS };
    const PREMIUM = { NIFTY: 250, BANKNIFTY: 500, SENSEX: 500 };
    const TF = { minute: '1m', '2minute': '2m', '3minute': '3m', '5minute': '5m', '15minute': '15m', '30minute': '30m', '60minute': '1h', day: '1d' };
    const tfLabel = (tf) => TF[tf] || tf;
    const lotsBox = () => Math.max(1, parseInt(val('bafLots', val('pcLots', 1)), 10) || 1);

    // ── The four groups: the Find Best Params POST each one's own button sends, and the BACKTEST its rows go to ──
    // Every payload reads the strategy's own boxes on the page (hidden or not), as its run does; the index sets
    // symbol, premium (≈250 NIFTY, ≈500 BANKNIFTY / SENSEX) and lot size.
    // 🎓 Simple Trader: one sweep per strategy (`sub`), its payload the Combined popup's (BtSimpleDefs) for the index.
    const SIMPLE = window.BtSimpleDefs || [];
    const SIMPLE1_KEYS = ['rsi_level', 'st_period', 'st_mult', 'bb_period', 'bb_mult', 'wr_level', 'entry_start'];
    const simpleBase = (sym, sub) => {
        const p = { ...sub.build(), interval: sub.interval, premium: PREMIUM[sym], lots: lotsBox(), lot_value: LOT[sym],
                    compounding: false, per_lot: 0 };
        return sub.id === 'simpler_trader' ? { ...p, mode: 'simple' } : { ...p, strategy: sub.id };
    };
    const GROUPS = [
        ...(SIMPLE.length ? [{ key: 'st', name: '🎓 Simple Trader', short: 'ST', subs: SIMPLE, base: simpleBase }] : []),
        { key: 'stb', name: '🧲 ST Touch Break', short: 'STB', strategy: 'st_touch_break', bt: 'st-touch-break',
          base: (sym) => ({
              interval: '3minute', direction: val('stbDirection', 'both'), modes: val('stbModes', 'bounce'),
              stop_mode: val('stbStopMode', 'close'), outside_bar: val('stbOutside', 'close'),
              st_period: num('stbStLen', 10), st_mult: num('stbStFactor', 2), touch_tol_pct: num('stbTouchTol', 0),
              min_wick_pct: num('stbMinWick', 0), min_body_pct: num('stbMinBody', 0),
              entry_start: val('stbEntryStart', '09:15'), entry_end: val('stbEntryEnd', '15:14'),
              exit_cutoff: val('stbExitCutoff', '15:15'), max_trades_per_day: num('stbMaxTrades', 5),
              vwap_side: chk('stbVwap', false), min_adx: num('stbMinAdx', 0), target_rr: num('stbTargetRr', 0),
              breakeven_rr: num('stbBe', 0), lock_to_rr: num('stbLock', 0), trail_atr: num('stbTrail', 0),
              premium: PREMIUM[sym], price_options: true, sl_pct: num('stbSlPct', 0), max_loss: num('stbMaxLoss', 5000),
              tsl_x: num('stbTslX', 0), tsl_y: num('stbTslY', 0), compounding: false,
              start_capital: num('stbCapital', 25000), per_lot: 0, lots: lotsBox(), lot_value: LOT[sym],
          }) },
        { key: 'hs', name: '〰️ Hull Suite', short: 'Hull', strategy: 'hull_suite', bt: 'hull-suite',
          base: (sym) => ({
              interval: '5minute', premium: PREMIUM[sym], price_options: true, direction: val('hsDirection', 'both'),
              slow_len: num('hsSlow', 200), medium_len: num('hsMedium', 100), fast_len: num('hsFast', 50),
              slope_bars: num('hsSlope', 2), slow_slope: chk('hsSlowSlope', true), pullback_bars: num('hsPbBars', 12),
              pullback_pct: num('hsPbPct', 0.1), max_wait: num('hsMaxWait', 3), stop_mode: val('hsStopMode', 'signal'),
              stop_buffer: num('hsStopBuf', 0), max_risk: num('hsMaxRisk', 0), rr: num('hsRr', 1.5),
              breakeven_rr: num('hsBe', 0), lock_to_rr: num('hsLock', 0), trail_atr: num('hsTrail', 0),
              sl_pct: num('hsSlPct', 0), prem_be_pct: num('hsPremBe', 0), prem_lock_pct: num('hsPremLock', 0),
              prev_range: num('hsPrevRange', 0), today_range: num('hsTodayRange', 0), vix_rise: num('hsVixRise', 0), entry_start: val('hsEntryStart', '09:20'), entry_end: val('hsEntryEnd', '14:30'),
              exit_cutoff: val('hsExitCutoff', '15:15'), max_trades_per_day: num('hsMaxTrades', 2),
              lots: lotsBox(), lot_value: LOT[sym], compounding: false, start_capital: 25000, per_lot: 0,
          }) },
        { key: 'tst', name: '🟢 3 SuperTrend Touch', short: '3ST', tst: true, bt: 'triple-supertrend', btStatus: 'triple-supertrend/status',
          base: (sym) => ({
              timeframe: '5minute', capital: 10000, max_open: 0, compound: false, lots: lotsBox(),
              vwap_side: val('tstVwap', 'true') === 'true', min_adx: Math.max(0, num('tstMinAdx', 20)),
              // the page's BANKNIFTY default (picking BANKNIFTY sets 14:15); the others 15:15
              square_off: sym === 'BANKNIFTY' ? '14:15' : '15:15',
          }) },
        { key: 'sai', name: '🎓 ALL Indicators', short: 'ALL Ind', strategy: 'st_all_indicators', bt: 'st-all-indicators',
          base: (sym) => ({
              interval: '3minute', premium: PREMIUM[sym], price_options: true, direction: 'long',
              st_period: num('saiStLen', 10), st_mult: num('saiStFactor', 2), rsi_period: num('saiRsiLen', 14),
              rsi_level: num('saiRsiLevel', 60), rsi_cap: num('saiRsiCap', 85), wr_period: num('saiWrLen', 14),
              wr_level: num('saiWrLevel', -30), bb_period: num('saiBbLen', 20), bb_mult: num('saiBbMult', 2),
              cci_period: num('saiCciLen', 20), cci_level: num('saiCciLevel', 100), ema_period: num('saiEmaLen', 200),
              ...Object.fromEntries(['St', 'Rsi', 'Bb', 'Wr', 'Cci', 'Ema', 'Pivot'].map(k => ['use_' + k.toLowerCase(), chk('saiUse' + k, true)])),
              cpr_narrow: num('saiCprNarrow', 0.2), stop_mode: val('saiStopMode', 'close'),
              sl_pct: num('saiSlPct', 0), tsl_x: num('saiTslX', 0), tsl_y: num('saiTslY', 0),
              entry_start: val('saiEntryStart', '09:15'), entry_end: val('saiEntryEnd', '15:14'),
              exit_cutoff: val('saiExitCutoff', '15:14'), max_trades_per_day: num('saiMaxTrades', 5),
              lots: lotsBox(), lot_value: LOT[sym], compounding: false, start_capital: 25000, per_lot: 0,
          }) },
    ];
    const TST_KEYS = ['timeframe', 'direction', 'tol_pct', 'min_wick_pct', 'color', 'confirm_days', 'break_days', 'buffer_pct', 'rr'];
    const DIR = { both: 'Both', long: 'BUY', short: 'SELL' };

    // ── State ──
    let jobs = [];          // [{g, sub, sym, body, key, ticks, status, msg, progress, elapsed, boards, at, cached}]
    let shownSig = null, loadSeq = 0;       // the inputs on show (their keys), and the latest cache read
    const UI_KEY = 'bt_all_bestparams_ui_v1';
    const cache = window.BtCache;
    let rows = [];          // [{id, g, sym, board, tag, label, r, book, stats, base, dir}]
    const picked = new Set();
    let running = false, cancelled = false, sortKey = 'score', sortDir = -1, modal = null, combined = null, combinedN = 0;

    // ── Running one Find Best Params ──
    async function sweep(job) {
        const { g, body } = job;
        const startEp = g.tst ? '/api/backtest/triple-supertrend/optimise' : '/api/backtest/st-bb-rsi/optimise';
        const statusEp = g.tst ? '/api/backtest/triple-supertrend/status/' : '/api/backtest/st-bb-rsi/optimise/status/';
        job.status = 'running'; job.msg = ''; job.progress = null; paintJobs();
        const t0 = Date.now();
        try {
            let data = await (await fetch(startEp, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })).json();
            if (!data.success || !data.task_id) throw new Error(data.error || 'Find Best Params failed to start');
            const id = data.task_id;
            for (;;) {
                await sleep(2000);
                if (cancelled) { job.status = 'stopped'; paintJobs(); return; }
                data = await (await fetch(statusEp + id)).json();
                if (data.status !== 'running') break;
                job.progress = data.progress || null; job.elapsed = data.elapsed || Math.round((Date.now() - t0) / 1000);
                paintJobs();
            }
            if (data.success === false || data.status === 'error') throw new Error(data.error || 'Find Best Params failed');
            const left = (data.option_cache && data.option_cache.left) || data.unpriced || 0;
            const rec = {
                boards: boardsOf(g, data, job.sub).map(({ name, dir, tf, swept, rows }) => ({ name, dir, tf, swept, rows })),
                start_date: data.start_date, elapsed: data.elapsed || Math.round((Date.now() - t0) / 1000),
                note: data.option_error ? `option pricing unavailable: ${data.option_error}`
                    : left ? `${left.toLocaleString('en-IN')} trades had no option candles yet — Recalculate carries on` : '',
            };
            job.ticks = {};
            show(job, rec, Date.now(), false);
            // Not kept when the option could not be priced (no ICICI login…): the next run may price it.
            if (!data.option_error) {
                await cache.del('ticks|' + job.key);        // its "#3" may be another row now
                if (!(await cache.put(job.key, rec))) job.note = [job.note, 'could not be cached in this browser'].filter(Boolean).join(' · ');
            }
        } catch (e) {
            job.status = 'error'; job.msg = e.message || String(e);
        }
        paintJobs();
    }

    // ── The cache ──
    function show(job, rec, at, cached) {
        Object.assign(job, { status: 'done', boards: rec.boards, start_date: rec.start_date, elapsed: rec.elapsed, note: rec.note, at, cached });
    }
    async function readCache(list) {        // fills job.hit / job.ticks
        const got = await cache.getMany(list.map(j => j.key).concat(list.map(j => 'ticks|' + j.key)));
        list.forEach((j, i) => { j.hit = got[i]; j.ticks = got[list.length + i]?.v || {}; });
    }
    function readUi() { try { return JSON.parse(localStorage.getItem(UI_KEY)) || null; } catch (e) { return null; } }
    function saveUi() {
        const on = (a) => [...modal.querySelectorAll(`[data-${a}]`)].filter(el => el.checked).map(el => el.dataset[a]);
        try {
            localStorage.setItem(UI_KEY, JSON.stringify({ from: val('bafFrom', ''), to: val('bafTo', ''), lots: lotsBox(),
                top: val('bafTop', '5'), g: on('g'), sub: on('sub'), s: on('s') }));
        } catch (e) { /* private window */ }
    }
    function restoreUi() {                  // the boxes of the last result shown, so its cache is what opens
        const u = readUi();
        if (!u) return;
        if (u.from) $('bafFrom').value = u.from;
        if (u.to) $('bafTo').value = u.to;
        if (u.lots) $('bafLots').value = u.lots;
        if (u.top) $('bafTop').value = u.top;
        ['g', 'sub', 's'].forEach(a => Array.isArray(u[a]) && modal.querySelectorAll(`[data-${a}]`).forEach(el => { el.checked = u[a].includes(el.dataset[a]); }));
    }
    // What is cached for the boxes as they stand. Nothing is run; what is already on show is left alone.
    async function loadCached() {
        if (running) return;
        const list = selectedJobs(), sig = list.map(j => j.key).join('\n');
        if (sig === shownSig) return;
        const seq = ++loadSeq;
        await readCache(list);
        if (seq !== loadSeq || running) return;
        shownSig = sig;
        list.forEach(j => { if (j.hit) show(j, j.hit.v, j.hit.at, true); else j.status = 'none'; j.hit = null; });
        const n = list.filter(j => j.status === 'done').length;
        jobs = n ? list : [];
        collect();
        const to = val('bafTo', '');
        $('bafNote').innerHTML = !list.length ? '' : !n
            ? 'Nothing cached for these dates and settings yet — press ⚡ Find Best Params. (Each strategy\'s own boxes on the page are part of the settings.)'
            : `${n} of ${list.length} Find Best Params from the cache · ${rows.length} rows listed (${picked.size} ticked).`
              + (n < list.length ? ` ⚡ Find Best Params runs only the ${list.length - n} missing.` : '')
              + (to && to < todayIso() ? ` Dates end ${to}, as last run — set To to today for a fresh one.` : '');
        if (n) saveUi();
        paintJobs(); paintRows();
    }

    // A response's boards, each with the rows that carry their option-priced trades (in the board's own ranking).
    function boardsOf(g, data, sub) {
        const list = [];
        const swept = (b) => (b.swept || data.swept || (g.tst ? TST_KEYS : sub && sub.id === 'simpler_trader' ? SIMPLE1_KEYS : []));
        if (data.direction_boards && data.boards) {
            data.direction_boards.forEach(d => data.boards[d] && list.push({ name: DIR[d] || d, dir: d, b: data.boards[d], swept: swept(data.boards[d]) }));
        } else if (data.board_order && data.boards) {
            data.board_order.forEach(tf => data.boards[tf] && list.push({ name: tfLabel(tf), tf, b: data.boards[tf], swept: swept(data.boards[tf]) }));
        } else if (Array.isArray(data.tf_boards)) {
            data.tf_boards.forEach(b => list.push({ name: tfLabel(b.timeframe), tf: b.timeframe, b, swept: swept(b) }));
        } else {
            list.push({ name: g.tst ? 'All TF' : sub ? tfLabel(data.interval || sub.interval) : 'Board', tf: sub ? (data.interval || sub.interval) : undefined, b: data, swept: swept(data) });
        }
        return list.map(x => {
            const out = [];
            const res = (x.b.results || []);
            res.forEach((r, i) => { if (Array.isArray(r.book) && r.book.length) out.push({ r, tag: '#' + (i + 1) }); });
            const cur = x.b.current;
            const twin = cur && res.some(r => Array.isArray(r.book) && Array.isArray(cur.book) && r.book.length === cur.book.length
                && r.net_rs === cur.net_rs && r.book[0][0] === cur.book[0][0]);
            if (cur && Array.isArray(cur.book) && cur.book.length && !twin) out.push({ r: cur, tag: '★' });
            return { ...x, rows: out };
        });
    }

    function statsOf(book, lot) {
        let n = 0, wins = 0, net = 0, peak = 0, dd = 0, worst = 0, gross = 0;
        [...book].sort((a, b) => String(a[0]).localeCompare(String(b[0]))).forEach(e => {
            const v = Number(e[9]) || 0;
            n++; net += v; gross += Number(e[8]) || 0;
            if (v > 0) wins++;
            if (v < worst) worst = v;
            if (net > peak) peak = net; else if (peak - net > dd) dd = peak - net;
        });
        const win = n ? wins / n * 100 : 0;
        const need = window.BtCapitalNeeder([book.map(e => ({ entry: e[0], exit: e[1], prem: e[4], lots: e[6], lotSize: lot, nb: e[9] }))]).parts([0]);
        return { n, win, net, gross, dd, worst, score: dd > 0 ? net / dd * win / 50 : (net > 0 ? 1e9 : 0), cap: need.peak + need.dd, peak: need.peak };
    }

    function labelOf(r, swept) {
        return swept.filter(k => r[k] !== undefined && k !== 'gates')
            .map(k => k === 'timeframe' ? tfLabel(r[k]) : typeof r[k] === 'boolean' ? (r[k] ? k.replace(/_.*/, '') : '') : r[k])
            .filter(v => v !== '').join(' / ') + (r.gates ? ` · ${r.gates}` : '');
    }

    // Collect the listed rows: each board's best `topN` (★ = the page's own settings, kept when it is not a ranked row).
    function collect() {
        const topN = val('bafTop', '5');
        rows = [];
        jobs.filter(j => j.status === 'done').forEach(j => j.boards.forEach(bd => {
            const ranked = bd.rows.filter(x => x.tag !== '★');
            const keep = topN === 'all' ? ranked : ranked.slice(0, parseInt(topN, 10) || 5);
            keep.forEach(({ r, tag }) => {
                const tf = r.timeframe || bd.tf;
                rows.push({ job: j, id: `${j.g.key}${j.sub ? '_' + j.sub.id : ''}_${j.sym}_${bd.dir || bd.tf || 'x'}_${tag.replace('#', '')}`, g: j.g, sub: j.sub, sym: j.sym,
                            board: bd.name, dir: bd.dir, tf, tag, r, swept: bd.swept,
                            label: labelOf(r, bd.swept), stats: statsOf(r.book, j.g.tst ? 1 : LOT[j.sym]), from: j.start_date });
            });
        }));
        picked.clear();
        // a losing row is listed but not ticked, unless it was ticked by hand (kept with the cache)
        rows.forEach(x => { if (x.job.ticks[x.id] ?? x.stats.net > 0) picked.add(x.id); });
    }
    function setTick(list, on) {
        const touched = new Set();
        list.forEach(x => { on ? picked.add(x.id) : picked.delete(x.id); x.job.ticks[x.id] = on; touched.add(x.job); });
        touched.forEach(j => cache.put('ticks|' + j.key, j.ticks));
    }

    // ── A row → the BACKTEST it is (what USE + BACKTEST would post) and the trades its board priced ──
    const SIDE = { BUY: 'CE', SELL: 'PE', long: 'CE', short: 'PE' };
    function defOf(x) {
        const { g, sym, r, sub } = x;
        const base = x.job.base;        // the boxes as they were for this sweep
        let build;
        if (g.tst) {
            build = () => ({ ...base, timeframe: r.timeframe || base.timeframe, direction: r.direction, tol_pct: r.tol_pct,
                min_wick_pct: r.min_wick_pct, entry: 'break', gap: r.gap || 'skip', buffer_pct: r.buffer_pct,
                break_days: r.break_days, color: r.color, confirm_days: r.confirm_days, rr: r.rr === 'none' ? null : r.rr,
                vwap_side: r.vwap_side ?? base.vwap_side, min_adx: r.min_adx ?? base.min_adx, square_off: r.square_off || base.square_off });
        } else {
            const own = {};
            x.swept.forEach(k => { if (k !== 'timeframe' && k !== 'gates' && r[k] !== undefined) own[k] = r[k]; });
            Object.keys(r).forEach(k => { if (k.startsWith('use_')) own[k] = r[k]; });
            ['sl_pct', 'tsl_x', 'tsl_y'].forEach(k => { if (r[k] !== undefined) own[k] = r[k]; });
            if (x.dir) own.direction = x.dir;
            const p = { ...base, ...own };
            delete p.interval; delete p.strategy; delete p.mode;
            build = () => ({ ...p });
        }
        const dirSide = x.dir ? SIDE[x.dir] : (r.direction ? SIDE[r.direction] : sub ? sub.side : null);
        return {
            id: 'baf_' + x.id, group: g.name, symbol: sym, ep: sub ? sub.ep : g.bt, statusEp: g.btStatus,
            name: `${g.short}${sub ? ' ' + sub.name.split('.')[0] : ''} ${sym} · ${x.board} ${x.tag}${x.label ? ' · ' + x.label : ''}`,
            chip: `${sub ? sub.name.split('.')[0] + ' · ' : ''}${x.board} ${x.tag}`,     // group + index are the section headers
            interval: x.tf || base.interval || '5minute', lot: LOT[sym], side: dirSide || null, live: null,
            ...(sym === 'SENSEX' && sub ? { minStart: '2023-10-24' } : {}),
            build, presetAt: x.job.at,
            // a 3 SuperTrend book holds the quantity where the others hold lots
            preset: x.r.book.map(e => ({
                entry_time: e[0], exit_time: e[1], option_type: SIDE[e[2]] || e[2], strike: e[3],
                entry_premium: e[4], exit_premium: e[5], lots: g.tst ? e[6] / LOT[sym] : e[6], exit_reason: e[7],
                gross_pnl_rupees: e[8], pnl_rupees: e[9], pnl: e[9],
            })),
        };
    }

    function openCombined(then) {
        const list = rows.filter(x => picked.has(x.id));
        if (!list.length) { window.showNotification?.('Tick at least one row first', 'warning'); return; }
        if (combined && combined.busy()) {      // replacing it would cut its run short
            combined.open();
            window.showNotification?.('This Combined popup is still running — let it finish or press Stop first', 'warning');
            return;
        }
        // A fresh Combined popup for this set of rows (the previous one is dropped from the page).
        if (combined) document.getElementById(`bcf${combinedN}Strats`)?.closest('.bc-overlay')?.remove();
        combinedN++;
        const from = val('bafFrom', '2020-01-01'), to = val('bafTo', todayIso());
        const defs = list.map(defOf);
        defs.forEach((d, i) => { d.color = `hsl(${Math.round(i * 137.508) % 360} 68% 44%)`; });
        combined = window.BtGroupCombined({
            prefix: 'bcf' + combinedN, defs, title: 'Combined — All Find Best Params', basis: 'net', from, to,
            lazy: true, grouped: true, compact: true, cache: true, minReturn: 2.5, runLabel: '▶ Backtest all rows',
            runTitle: 'BACKTEST every ticked row on these dates, each with its own index, timeframe and numbers — a row already backtested on them is read from the cache (the others open with the trades their Find Best Params board priced)',
            subtitle: 'The best rows of every Find Best Params board (🎓 Simple Trader 1-7 and ✅ Success: ST Touch Break, Hull Suite, 3 SuperTrend Touch, ALL Indicators × NIFTY, BANKNIFTY, SENSEX). Each row opens with the trades its board priced on the option; ▶ Backtest all rows runs each as BACKTEST (kept in this browser; Recalculate runs them again). ₹ = premium points × lots × lot size.',
            csvName: 'combined_all_find_best_params.csv',
        });
        combined.open();
        if (then === 'run') combined.run();
        else if (then === 'opt') combined.optimize();
    }

    // ── DOM ──
    function build() {
        modal = document.createElement('div');
        modal.className = 'bt-modal-overlay bc-overlay';
        modal.style.display = 'none';
        const y5 = new Date(); y5.setFullYear(y5.getFullYear() - 5);
        modal.innerHTML = `
          <div class="bt-modal-box bc-box">
            <div class="bt-modal-hdr">
              <div class="bt-modal-hdr-text">
                <div class="bt-modal-title" title="Find Best Params for every ticked strategy on every ticked index, then backtest and optimize the rows together">🔎 All Find Best Params</div>
              </div>
              <div class="bc-dates">
                <label>From <input type="date" id="bafFrom" value="2020-01-01"></label>
                <label>To <input type="date" id="bafTo" value="${todayIso()}"></label>
                <label title="Lots every sweep and backtest is priced at">Lots <input type="number" id="bafLots" min="1" max="27" value="${Math.max(1, parseInt(val('pcLots', 1), 10) || 1)}" style="width:52px"></label>
                <label title="How many of each board's best rows to list (a board = one direction / timeframe of one group on one index)">Rows / board
                  <select id="bafTop"><option value="3">3</option><option value="5" selected>5</option><option value="10">10</option><option value="all">All</option></select></label>
                <button type="button" id="bafFind" class="bc-run" title="Run each ticked strategy's Find Best Params on each ticked index, one after another — those already cached for these dates and settings are not run again">⚡ Find Best Params</button>
                <button type="button" id="bafRecalc" class="bc-run bc-run-alt rf-btn" title="Run every ticked Find Best Params again, ignoring the cache, and overwrite it as each finishes — after new candles, changed RBI dates or an updated strategy">Recalculate</button>
                <button type="button" id="bafRun" class="bc-run bc-run-alt" disabled title="Open the ticked rows in one Combined popup and BACKTEST each of them again">▶ Backtest rows</button>
                <button type="button" id="bafOpt" class="bc-run bc-run-alt" disabled title="Open the ticked rows in one Combined popup and search the combinations that merge best (best 5 of each pick)">⚡ Optimize</button>
              </div>
              <button class="bt-modal-close" id="bafClose" type="button">✕</button>
            </div>
            <div class="bt-modal-body bc-body">
              <div style="display:flex;flex-wrap:wrap;gap:18px;align-items:flex-start;margin-bottom:10px">
                ${SIMPLE.length ? `<div id="bafSubsWrap"><b style="font-size:12px;opacity:.7">🎓 SIMPLE TRADER</b><div id="bafSubs" style="display:flex;flex-wrap:wrap;gap:6px;margin-top:4px">
                  <label class="bc-chip done" title="Every ticked Simple Trader strategy below"><input type="checkbox" data-g="st" checked><b>All</b></label>
                  ${SIMPLE.map(d => `<label class="bc-chip done" title="${esc(d.name)} — its own Find Best Params on each ticked index"><input type="checkbox" data-sub="${d.id}" checked><b>${esc(d.name.split('.')[0])}</b></label>`).join('')}</div></div>` : ''}
                <div><b style="font-size:12px;opacity:.7" title="The strategies of the ✅ Success group on the page">✅ SUCCESS</b><div id="bafGroups" style="display:flex;flex-wrap:wrap;gap:6px;margin-top:4px">
                  ${GROUPS.filter(g => g.key !== 'st').map(g => `<label class="bc-chip done"><input type="checkbox" data-g="${g.key}" checked><b>${esc(g.name)}</b></label>`).join('')}</div></div>
                <div><b style="font-size:12px;opacity:.7">INDEX</b><div id="bafSyms" style="display:flex;flex-wrap:wrap;gap:6px;margin-top:4px">
                  ${SYMBOLS.map(s => `<label class="bc-chip done"><input type="checkbox" data-s="${s}" checked><b>${s}</b></label>`).join('')}</div></div>
              </div>
              <div id="bafAge" style="font-size:12px;opacity:.75;margin-bottom:6px"></div>
              <div id="bafNote" class="bc-note"></div>
              <div id="bafJobs"></div>
              <div id="bafRows"></div>
            </div>
          </div>`;
        document.body.appendChild(modal);
        $('bafClose').addEventListener('click', close);
        modal.addEventListener('click', (e) => { if (e.target === modal) close(); });
        // Escape closes this popup only when no Combined popup is open over it (that one closes first).
        document.addEventListener('keydown', (e) => {
            if (e.key !== 'Escape' || modal.style.display === 'none') return;
            if ([...document.querySelectorAll('.bc-overlay')].some(el => el !== modal && el.style.display === 'flex')) return;
            close();
        });
        restoreUi();
        $('bafFind').addEventListener('click', () => findAll(false));
        $('bafRecalc').addEventListener('click', () => findAll(true));
        ['bafFrom', 'bafTo', 'bafLots'].forEach(id => $(id).addEventListener('change', loadCached));
        modal.addEventListener('change', (e) => { if (e.target.matches('[data-g],[data-sub],[data-s]')) loadCached(); });
        // The strategy row only matters while 🎓 Simple Trader is ticked.
        const stBox = modal.querySelector('[data-g="st"]');
        const subsVis = () => modal.querySelectorAll('[data-sub]').forEach(el => { el.closest('label').style.opacity = stBox && stBox.checked ? '' : '.4'; });
        stBox?.addEventListener('change', subsVis);
        subsVis();
        $('bafRun').addEventListener('click', () => openCombined('run'));
        $('bafOpt').addEventListener('click', () => openCombined('opt'));
        $('bafTop').addEventListener('change', () => { collect(); if (rows.length) saveUi(); paintRows(); });
        $('bafRows').addEventListener('change', (e) => {
            const id = e.target.dataset.row, all = e.target.dataset.allrows;
            if (all !== undefined) setTick(rows, e.target.checked);
            else if (id) setTick(rows.filter(x => x.id === id), e.target.checked);
            else return;
            paintRows();
        });
        $('bafRows').addEventListener('click', (e) => {
            const th = e.target.closest('[data-sort]');
            if (!th) return;
            const k = th.dataset.sort;
            sortDir = sortKey === k ? -sortDir : (k === 'dd' || k === 'grp' ? 1 : -1);
            sortKey = k;
            paintRows();
        });
    }

    function selectedJobs() {
        const gs = [...modal.querySelectorAll('[data-g]')].filter(el => el.checked).map(el => GROUPS.find(g => g.key === el.dataset.g));
        const ss = [...modal.querySelectorAll('[data-s]')].filter(el => el.checked).map(el => el.dataset.s);
        const out = [];
        const subs = [...modal.querySelectorAll('[data-sub]')].filter(el => el.checked).map(el => SIMPLE.find(d => d.id === el.dataset.sub));
        const from = val('bafFrom', '2020-01-01'), to = val('bafTo', todayIso());
        gs.forEach(g => (g.subs ? subs : [null]).forEach(sub => ss.forEach(sym => {
            const base = g.base(sym, sub);
            const body = { symbol: sym, start_date: from, end_date: to, ...base, ...(g.strategy ? { strategy: g.strategy } : {}), ...window.BtDelay.of(g.tst ? 'triple-supertrend' : 'st-bb-rsi') };
            // `v1` = the shape of what is stored; raise it when that (or what a sweep means for the same body) changes.
            out.push({ g, sub, sym, base, body, key: `sweep|v1|${g.tst ? 'tst' : 'sbr'}|${JSON.stringify(body)}`, ticks: {}, status: 'waiting', boards: [] });
        })));
        return out;
    }

    // force = Recalculate: every ticked sweep is run; otherwise only those with nothing cached.
    async function findAll(force) {
        if (running) { cancelled = true; $('bafFind').textContent = 'Stopping…'; return; }
        const list = selectedJobs();
        if (!list.length) { window.showNotification?.('Tick at least one strategy and one index', 'warning'); return; }
        const from = val('bafFrom', '2020-01-01'), to = val('bafTo', todayIso());
        running = true; cancelled = false; loadSeq++;
        lock(true);
        await readCache(list);
        jobs = list; shownSig = list.map(j => j.key).join('\n');
        if (!force) jobs.forEach(j => { if (j.hit) { show(j, j.hit.v, j.hit.at, true); j.hit = null; } });
        saveUi(); collect();
        const todo = jobs.filter(j => j.status !== 'done');
        $('bafNote').innerHTML = `Running ${todo.length} Find Best Params one after another (${from} → ${to}). Each is that strategy's own sweep — a cold one can take several minutes (option candles are fetched from Breeze, newest first; fewer in market hours). Rows appear below as each finishes, and each is cached then, so a stopped run keeps what it has.`;
        paintJobs(); paintRows();
        for (const j of todo) {
            if (cancelled) break;
            await sweep(j);
            collect(); paintRows();
        }
        const ran = todo.filter(j => j.status === 'done').length;
        // A recalculation that was stopped or failed leaves the earlier cached result standing.
        todo.forEach(j => {
            if (j.status !== 'done' && j.hit) {
                const why = j.status === 'error' ? `recalculate failed (${j.msg}) — showing the earlier result` : 'not recalculated';
                show(j, j.hit.v, j.hit.at, true);
                j.note = [why, j.note].filter(Boolean).join(' · ');
            }
            j.hit = null;
        });
        collect();
        running = false;
        lock(false);
        const done = jobs.filter(j => j.status === 'done').length;
        $('bafNote').innerHTML = !todo.length ? `All ${done} Find Best Params are from the cache · ${rows.length} rows listed (${picked.size} ticked). Recalculate runs them again.`
            : cancelled ? `Stopped — ${ran} of ${todo.length} run; ${done} of ${jobs.length} on show (the rest of what was cached is unchanged).`
            : `${done} of ${jobs.length} Find Best Params finished · ${rows.length} rows listed (${picked.size} ticked — rows that lost money are listed unticked). ▶ Backtest rows runs the ticked rows as BACKTEST (cached ones are read back); ⚡ Optimize finds the set that merges best.`;
        paintJobs(); paintRows();
    }

    // Made before the close of the last day it covers: that day is only part-read.
    const partDay = (j) => { const [d, t] = cache.stamp(j.at).split(' '); return d === j.body.end_date && t < '15:45'; };

    // While a run is on, the boxes that define it cannot change under it.
    function lock(on) {
        $('bafFind').textContent = on ? '■ Stop' : '⚡ Find Best Params';
        $('bafRecalc').disabled = on;
        if (on) $('bafRun').disabled = $('bafOpt').disabled = true;
        ['bafFrom', 'bafTo', 'bafLots'].forEach(id => { $(id).disabled = on; });
        modal.querySelectorAll('[data-g],[data-sub],[data-s]').forEach(el => { el.disabled = on; });
    }

    function paintJobs() {
        if (!modal) return;
        const ats = jobs.filter(j => j.status === 'done' && j.at).map(j => j.at);
        $('bafAge').textContent = ats.length ? `💾 cached ${cache.span(ats)} · ${ats.length} of ${jobs.length} · kept in this browser` : '';
        if (!jobs.length) { $('bafJobs').innerHTML = ''; return; }
        const st = (j) => {
            if (j.status === 'running') {
                const p = j.progress || {};
                const what = p.stage === 'fetching option candles' ? `fetching option candles ${p.done} / ${p.total}`
                    : p.stage === 'pricing' ? `pricing on the option ${p.done} / ${p.total}`
                    : p.total ? `${p.done} / ${p.total} ${p.unit || 'combos'}` : 'reading candles';
                return `⏳ ${esc(what)}${j.elapsed ? ` · ${j.elapsed}s` : ''}`;
            }
            if (j.status === 'done') {
                const n = j.boards.reduce((a, b) => a + b.rows.length, 0);
                return `✅ ${j.boards.length} board${j.boards.length > 1 ? 's' : ''} · ${n} priced rows · ${j.elapsed || 0}s${j.at ? ` · 💾 ${j.cached ? 'cached ' : ''}${cache.stamp(j.at)}${partDay(j) ? ' ⚠ during market hours of its last day' : ''}` : ''}${j.note ? ` · ⚠ ${esc(j.note)}` : ''}`;
            }
            if (j.status === 'error') return `<span class="bc-neg">❌ ${esc(j.msg)}</span>`;
            if (j.status === 'stopped') return 'stopped';
            if (j.status === 'none') return '<span style="opacity:.6">not cached</span>';
            return '<span style="opacity:.6">waiting</span>';
        };
        $('bafJobs').innerHTML = `<div class="bc-scroll" style="margin:6px 0 12px"><table class="bc-tbl">
            <thead><tr><th>Group</th><th>Index</th><th>Find Best Params</th></tr></thead>
            <tbody>${jobs.map(j => `<tr><td>${esc(j.g.name)}${j.sub ? ' · ' + esc(j.sub.name) : ''}</td><td>${j.sym}</td><td style="text-align:left">${st(j)}</td></tr>`).join('')}</tbody></table></div>`;
    }

    function paintRows() {
        if (!modal) return;
        $('bafRun').disabled = $('bafOpt').disabled = running || !picked.size;
        if (!rows.length) { $('bafRows').innerHTML = ''; return; }
        const keyOf = {
            grp: x => GROUPS.indexOf(x.g) * 100 + (x.sub ? SIMPLE.indexOf(x.sub) : 0) * 10 + SYMBOLS.indexOf(x.sym), n: x => x.stats.n, win: x => x.stats.win,
            net: x => x.stats.net, dd: x => x.stats.dd, worst: x => x.stats.worst, cap: x => x.stats.cap, score: x => x.stats.score,
        };
        const f = keyOf[sortKey] || keyOf.score;
        const list = [...rows].sort((a, b) => (f(a) - f(b)) * sortDir || keyOf.grp(a) - keyOf.grp(b));
        const tot = rows.filter(x => picked.has(x.id));
        const th = (k, label, tip) => `<th data-sort="${k}" style="cursor:pointer" title="${esc(tip || 'Sort')}">${label}${sortKey === k ? (sortDir < 0 ? ' ▾' : ' ▴') : ''}</th>`;
        $('bafRows').innerHTML = `<div style="margin:4px 0 6px;font-size:12px;opacity:.8">${rows.length} rows · ${tot.length} ticked
              (${tot.reduce((a, x) => a + x.stats.n, 0)} trades, rows' net summed ${inr0(tot.reduce((a, x) => a + x.stats.net, 0))}) ·
              figures are each row's own book as its board priced it on the option, net of brokerage, at ${lotsBox()} lot${lotsBox() > 1 ? 's' : ''}</div>
            <div class="bc-scroll"><table class="bc-tbl">
            <thead><tr><th><input type="checkbox" data-allrows ${tot.length === rows.length ? 'checked' : ''} title="Tick / untick every row"></th>
              ${th('grp', 'Strategy · Index', 'Sort by strategy, then index')}<th>Board</th><th>#</th><th style="text-align:left">Settings</th>
              ${th('n', 'Trades')}${th('win', 'Win %')}${th('net', 'Net ₹')}${th('dd', 'Max DD ₹')}${th('cap', 'Capital ₹', 'The most option premium this row ever has open at once + its max drawdown')}${th('worst', 'Worst trade')}
              ${th('score', 'Score', 'Net ÷ max DD × win % ÷ 50')}</tr></thead>
            <tbody>${list.map(x => `<tr${picked.has(x.id) ? '' : ' style="opacity:.55"'}>
              <td><input type="checkbox" data-row="${x.id}" ${picked.has(x.id) ? 'checked' : ''}></td>
              <td style="white-space:nowrap" title="${esc(x.sub ? x.sub.name : '')}">${esc(x.g.name)}${x.sub ? ' ' + esc(x.sub.name.split('.')[0]) : ''} · <b>${x.sym}</b></td><td>${esc(x.board)}</td><td>${esc(x.tag)}</td>
              <td style="text-align:left;font-size:11px" title="${esc(x.label)}">${esc(x.label)}${x.from && x.from !== val('bafFrom', '') ? ` <span style="opacity:.6">(from ${esc(x.from)})</span>` : ''}</td>
              <td>${x.stats.n}</td><td>${x.stats.win.toFixed(1)}</td>
              <td class="${x.stats.net >= 0 ? 'bc-pos' : 'bc-neg'}">${inr0(x.stats.net)}</td><td class="bc-neg">${inr0(x.stats.dd)}</td>
              <td title="Most open at once ${inr0(x.stats.peak)} + max drawdown ${inr0(x.stats.dd)}">${inr0(x.stats.cap)}</td>
              <td class="bc-neg">${inr0(x.stats.worst)}</td><td>${x.stats.score >= 1e9 ? '∞' : x.stats.score.toFixed(2)}</td></tr>`).join('')}</tbody></table></div>`;
    }

    function open() {
        if (!modal) build();
        paintJobs(); paintRows();
        modal.style.display = 'flex';
        document.body.style.overflow = 'hidden';
        loadCached();       // the page's strategy boxes may have changed since it was last open
    }
    function close() {
        modal.style.display = 'none';
        document.body.style.overflow = '';
    }

    const btn = anchor.cloneNode(false);
    btn.id = 'btAllBestParamsBtn';
    btn.textContent = '🔎 All Best Params';
    btn.title = 'Find Best Params for 🎓 Simple Trader 1-7 and ✅ Success (ST Touch Break, Hull Suite, 3 SuperTrend Touch, ALL Indicators) on NIFTY, BANKNIFTY and SENSEX — then backtest and ⚡ Optimize the rows together';
    btn.style.display = '';
    anchor.after(btn);
    btn.addEventListener('click', open);
})();
