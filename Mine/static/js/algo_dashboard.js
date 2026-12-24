/* /algo → 📊 Dashboard (2026-12-24): the day's total, then a card per algo (click = its trades) or the History,
   for the ticked groups. Read-only, no route of its own. Simplified the same day at the user's ask.

   Reads: StratBrokers.load() (one request: every chassis strategy's mode and today's trades per account), then each
   strategy's /history once and again only when its trades today change, and /status only of those holding a trade; the four
   other algos' /status + /history. Rows come from algo.js's _ACTIVE_SOURCES readers, so they are the Active trades tab's.
   Polls every 15 s while the tab is open. A read that fails is named on the page, never counted as ₹0. */
(function () {
    'use strict';
    const POLL_MS = 15000, RETRY_MS = 5000, QUIET_MS = 40000;    // every poll / the next one after a failed read / how long a failed read stays quiet while its last figures are shown
    const GROUPS = [['option', 'Option'], ['stock', 'Stock'], ['selling', 'Selling'], ['sopt', 'Stock Option']];
    const $ = id => document.getElementById(id);
    const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
    const inr = v => (v < 0 ? '−₹' : v > 0 ? '+₹' : '₹') + Math.abs(Math.round(v)).toLocaleString('en-IN');
    const short = v => { const a = Math.abs(v), s = v < 0 ? '−₹' : '₹'; return s + (a >= 1e5 ? +(a / 1e5).toFixed(1) + 'L' : a >= 1e3 ? +(a / 1e3).toFixed(1) + 'k' : Math.round(a)); };
    const tone = v => v > 0 ? 'pos' : v < 0 ? 'neg' : '';
    const many = (n, w) => `${n} ${w}${n === 1 ? '' : 's'}`;
    const sum = (a, f) => a.reduce((t, x) => t + (f(x) || 0), 0);
    const MON = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
    const dayName = d => +d.slice(8, 10) + ' ' + MON[+d.slice(5, 7) - 1];

    // ── pure readings (tests/test_algo_dashboard.py runs these under node) ──
    // "09:20" on a trade's own day, or a full stamp → "YYYY-MM-DDTHH:MM:SS"
    function stamp(v, day) {
        if (v == null || v === '') return '';
        const s = String(v).replace(' ', 'T');
        return /^\d{1,2}:\d{2}/.test(s) ? `${day}T${s.length < 6 ? s.padStart(5, '0') + ':00' : s.padStart(8, '0')}` : s.slice(0, 19);
    }
    // How far the price is from its stop and its target, and where it sits between them (0 = stop, 1 = target).
    // null = no stop to read; at null = no target, so no line to draw.
    function gauge(r) {
        const idx = r.entrySpot != null, sl = Number(r.sl), now = idx ? r.liveSpot : r.ltp;
        const tgt = r.target != null && Number(r.target) > 0 ? Number(r.target) : null;
        if (!(sl > 0) || now == null) return null;
        const s = (tgt != null ? tgt > sl : r.bought || r.direction !== 'SELL') ? 1 : -1, live = Number(now);
        return { room: +(s * (live - sl)).toFixed(2), toTarget: tgt == null ? null : +(s * (tgt - live)).toFixed(2),
                 at: tgt == null || tgt === sl ? null : Math.min(1, Math.max(0, (live - sl) / (tgt - sl))) };
    }
    // Is it about to be stopped out: past its stop, or within a tenth of the way (stop → target, else stop → entry)?
    function nearStop(r) {
        const g = gauge(r);
        if (!g) return false;
        const from = r.target != null && Number(r.target) > 0 ? r.target : r.entrySpot != null ? r.entrySpot : r.entryPx;
        return g.room <= 0 || g.room <= Math.abs(Number(from) - Number(r.sl)) * 0.1;
    }

    // Finished trades → one line per day and the totals.
    function history(trades) {
        const by = {};
        trades.forEach(t => { const d = by[t.day] || (by[t.day] = { day: t.day, net: 0, n: 0, won: 0 }); d.net += t.net; d.n++; if (t.net > 0) d.won++; });
        const days = Object.values(by).sort((a, b) => a.day < b.day ? -1 : 1);
        return { days, net: sum(trades, t => t.net), n: trades.length, won: trades.filter(t => t.net > 0).length, green: days.filter(d => d.net > 0).length,
                 best: days.reduce((a, d) => !a || d.net > a.net ? d : a, null), worst: days.reduce((a, d) => !a || d.net < a.net ? d : a, null) };
    }

    // ── state ──
    const pref = (k, d) => { try { return localStorage.getItem('algo_dash_' + k) || d; } catch (e) { return d; } };
    const keep = (k, v) => { try { localStorage.setItem('algo_dash_' + k, v); } catch (e) { /* this browser only */ } };
    let book = pref('money', 'all'), range = pref('range', '30'), view = 'today', picked = '', card = '';   // card '' = the All card
    const shown = new Set(pref('groups', 'option,selling,sopt').split(',').filter(Boolean));   // Stock is off until ticked
    let timer = null, busy = null, lastOv = null, loaded = false, readDay = '';
    const failAt = {};     // name → when its reads began to fail
    const hist = {}, sig = {}, lastOpen = {};   // source url → its finished rows / the trades-today mark they were read at / its open rows
    let D = { open: [], done: [], bad: [] };
    const isPaper = r => String(r.mode || 'live').toLowerCase() === 'paper';
    const inBook = r => book === 'all' || isPaper(r) === (book === 'paper'), inGroup = r => shown.has(r.grp);

    async function getJson(url) {
        const ctl = new AbortController(), kill = setTimeout(() => ctl.abort(), 10000);
        try { const r = await fetch(url, { cache: 'no-store', signal: ctl.signal }); return r.ok ? await r.json() : null; }
        catch (e) { return null; } finally { clearTimeout(kill); }
    }
    async function pool(jobs, n) { let i = 0; await Promise.all(Array.from({ length: n }, async () => { while (i < jobs.length) await jobs[i++](); })); }

    // the ATM Straddle has no reader on the Active trades tab, so its two are here
    const STR = {
        label: 'ATM Straddle', group: 'selling', url: '/api/algo/straddle/status', histUrl: '/api/algo/straddle/history', go: 'straddle',
        open: (s, d) => {
            const st = (d && d.state) || {}, p = st.position;
            if (!p) return [];
            return Object.values(p.accounts || {}).filter(a => !a.failed).map(a => ({
                label: s.label, mode: p.mode, direction: 'SELL', instrument: `NIFTY ${p.strike} CE + PE`, account: a.name, entryPx: p.premium,
                pnl: st.mtm != null && a.qty ? st.mtm * a.qty : undefined, startIso: stamp(p.entry_time), entryTime: stamp(p.entry_time).slice(5, 16).replace('T', ' ') }));
        },
        done: (s, t) => {
            const row = (a, net) => ({ label: s.label, mode: t.mode, direction: 'SELL', instrument: `NIFTY ${t.strike} CE + PE`, account: a.name,
                entryTime: t.entry_time, exitTime: t.exit_time, net, reason: t.reason, charges: a.brokerage });
            const acc = Object.values(t.accounts || {}).filter(a => !a.failed);
            return acc.length ? acc.map(a => row(a, a.pnl)) : [row({}, t.pnl)];
        },
    };
    function sources() {
        const names = {};
        (window.PF_SETS || []).forEach(s => s.tabs.forEach(m => { names[m.n] = m.key; }));
        return [..._ACTIVE_SOURCES.map(s => {
            const m = /simple-trader-(\d+)\//.exec(s.url), n = m ? +m[1] : 0;
            return Object.assign({ n, go: n ? names[n] || 'simple-' + n : s.label === '30-Min Fakeout' ? 'tmf' : s.label === 'EMA Confluence' ? 'ema-confluence' : s.go || 'stock-option' }, s);
        }), STR];
    }
    const place = (s, r) => Object.assign({ tab: s.tab || s.label, go: s.go, grp: s.group || 'option' }, r);

    // `known` = its last good figures are still on the page. A busy or restarting app misses a read now and then; that is said only
    // when there is nothing to show for it, or it goes on.
    const miss = (bad, s, known) => bad.push({ grp: s.group || 'option', name: s.label, known: !!known, since: failAt[s.label] = failAt[s.label] || Date.now() });
    const tell = b => !b.known || Date.now() - b.since > QUIET_MS;
    async function readHistory(s, bad) {
        const h = await getJson(s.histUrl);
        if (!h || !Array.isArray(h.trades)) { miss(bad, s, hist[s.histUrl]); return false; }
        const out = [];
        h.trades.forEach(t => {
            let rows = [];
            try { rows = [].concat(s.done(s, t)); } catch (e) { console.warn('[dashboard]', s.label, e); }
            rows.forEach(r => {
                const own = String(t.date || '').slice(0, 10) || String(t.exit_time || '').slice(0, 10);
                const outIso = stamp(r.exitTime, own), inIso = stamp(r.entryTime, own);
                if (r.net == null || !(outIso || own)) return;
                out.push(place(s, Object.assign(r, { outIso, inIso, day: (outIso || own).slice(0, 10) })));
            });
        });
        hist[s.histUrl] = out;
        return true;
    }

    // one read at a time; asking again while it runs waits for the same one
    const load = fresh => busy = busy || read(fresh).finally(() => { busy = null; });
    async function read(fresh) {
        const today = _activeTodayStr(), bad = [], jobs = [], open = [];
        try {
            let ov = null;
            try { ov = await window.StratBrokers.load(fresh === true, 9000); lastOv = { day: today, ov }; }
            catch (e) { ov = lastOv && lastOv.day === today ? lastOv.ov : null; miss(bad, { label: 'Simple Trader and the 🏆 ⭐ 📈 tabs' }, ov); }
            const by = {};
            ((ov && ov.strategies) || []).forEach(x => { by[x.n] = x; });
            if (readDay !== today) { Object.keys(sig).forEach(k => delete sig[k]); readDay = today; }
            sources().forEach(src => {
                const x = by[src.n], s = Object.assign({}, src, x ? { symbol: x.symbol } : {});
                if (src.simple) {     // named as on its own tab's strategy list
                    const nm = document.querySelector(`.agx-row[data-key="simple-${src.simple}"] b`);
                    s.label = `Simple Trader · ${src.simple}${nm ? '. ' + nm.textContent.trim() : ''}`;
                }
                const accs = x ? Object.values(x.today || {}) : [];
                const mark = src.n ? (x ? JSON.stringify(accs.map(a => [a.trades, a.open])) : sig[src.histUrl]) : '' + Date.now();
                if (!hist[src.histUrl] || mark !== sig[src.histUrl])
                    jobs.push(async () => { if (await readHistory(s, bad)) sig[src.histUrl] = mark; });
                if (!src.n || accs.some(a => a.open)) jobs.push(async () => {
                    const d = await getJson(s.url);
                    if (!d || d.success === false) { miss(bad, s, lastOpen[s.url]); open.push(...(lastOpen[s.url] || [])); return; }   // the last known ones stay
                    try { open.push(...(lastOpen[s.url] = s.open(s, d).filter(r => !r.endIso).map(r => place(s, r)))); }
                    catch (e) { console.warn('[dashboard]', s.label, e); miss(bad, s); }
                });
            });
            await pool(jobs, 6);
            D = { open, done: Object.values(hist).flat(), bad };
            Object.keys(failAt).forEach(k => { if (!bad.some(b => b.name === k)) delete failAt[k]; });
            loaded = true;
            paint();
        } finally {
            clearTimeout(timer);
            if (visible()) timer = setTimeout(load, bad.length ? RETRY_MS : POLL_MS);
        }
    }
    const visible = () => !document.hidden && !!$('algo-dashboard-panel') && $('algo-dashboard-panel').classList.contains('active');

    // ── pieces ──
    const tipAttr = t => ` data-tip="${esc(t)}"`;
    const none = t => `<div class="adb-none">${t}</div>`;
    const money = v => `<b class="${tone(v)}">${v == null ? '…' : inr(v)}</b>`;
    const seg = (key, list, on) => list.map(([k, t]) => `<button data-${key}="${k}" class="${k === on ? 'on' : ''}" aria-pressed="${k === on}">${t}</button>`).join('');

    // The Active trades tab's own grid (algo.js) in its own card; rows come in the algos' order, newest exit first inside one
    const gridCard = (title, count, body, more = '') => `<div class="dg-card"><div class="dg-card-hdr"><span class="dg-card-title">${title}</span><span class="dg-card-meta">${count}</span>${more}</div>${body}</div>`;
    const newest = rows => rows.slice().sort((a, b) => a.outIso < b.outIso ? 1 : -1), oldest = rows => rows.slice().sort((a, b) => String(a.startIso || '') < String(b.startIso || '') ? -1 : 1);

    // Today: one card per algo, in the page's own order so a refresh never moves them; the picked card's trades are listed under them, All to start with
    function cardsHtml(o, d) {
        const by = {}, order = {};
        sources().forEach((x, i) => { const k = x.tab || x.label; if (!(k in order)) order[k] = i; });
        const put = (r, k) => (by[r.tab] || (by[r.tab] = { tab: r.tab, open: [], done: [] }))[k].push(r);
        o.forEach(r => put(r, 'open')); d.forEach(r => put(r, 'done'));
        const at = k => order[k] ?? 999, all = Object.values(by).sort((a, b) => at(a.tab) - at(b.tab) || a.tab.localeCompare(b.tab));
        const one = a => {
            const rows = [...a.open, ...a.done], real = rows.filter(r => !isPaper(r)).length, won = a.done.filter(r => r.net > 0).length;
            const v = sum(a.open, r => r.pnl) + sum(a.done, r => r.net), near = a.open.filter(nearStop).length, on = a === cur;
            const text = [a.open.length ? `${a.open.length} open` : '', a.done.length ? `${won} won, ${a.done.length - won} lost` : ''].filter(Boolean).join(' · ');
            return `<button class="adb-algo ${tone(v)}${on ? ' on' : ''}" data-card="${esc(a.key ?? a.tab)}" aria-pressed="${on}"><span class="adb-algo-t"><b>${esc(a.tab)}</b>${book === 'all' && real ? `<em class="adb-real">${real < rows.length ? 'Real + paper' : 'Real'}</em>` : ''}</span>
                <strong>${inr(v)}</strong><span>${text}</span>${near ? `<span class="adb-near">${near} near stop</span>` : ''}</button>`;
        };
        const every = { tab: 'All', key: '*', open: o, done: d }, cur = all.find(a => a.tab === card) || every;
        const pick = cur === every ? all : [cur], from = k => pick.flatMap(a => k === 'open' ? oldest(a.open) : newest(a.done));
        const go = cur === every ? '' : `<button data-go="${esc([...cur.open, ...cur.done][0].go)}" data-tab="${esc(cur.tab)}">Open its tab</button>`;
        $('adbGrids').innerHTML = gridCard('Active Trades', many(cur.open.length, 'trade'), _activeOpenGrid(from('open')), go) + gridCard('Executed Trades — Today', many(cur.done.length, 'trade'), _activeDoneGrid(from('done')));
        return `<div class="adb-cards">${[every, ...all].map(one).join('')}</div>`;
    }

    // The running total over the days, and each day's own bar under it, on one set of days. Two columns when there is room.
    const twoCols = () => ($('adbList').clientWidth || 600) >= 820;
    function dayChart(days, algos) {
        const full = $('adbList').clientWidth || 600, W = Math.max(280, twoCols() ? Math.floor((full - 32) / 2) : full), L = 50, H = twoCols() ? Math.min(340, Math.max(232, algos * 38 + 24)) : 232, ph = (H - 84) / 2, n = days.length, slot = (W - L) / n, bw = Math.min(24, Math.max(2, slot - 3));
        let run = 0;
        const tot = days.map(d => run += d.net), x = i => L + slot * i + slot / 2, every = Math.ceil(n / Math.max(2, Math.floor((W - L) / 70)));
        const panel = (vals, top, h) => {
            const hi = Math.max(0, ...vals), lo = Math.min(0, ...vals), y = v => top + (hi - v) / (hi - lo || 1) * h;
            return { y, rule: [...new Set([hi, 0, lo])].filter(v => !v || Math.abs(y(v) - y(0)) > 12).map(v => `<line x1="${L}" x2="${W}" y1="${y(v)}" y2="${y(v)}" class="${v ? 'grid' : 'zero'}"/><text x="${L - 6}" y="${y(v) + 4}" text-anchor="end">${short(v)}</text>`).join('') };
        };
        const a = panel(tot, 24, ph), b = panel(days.map(d => d.net), 56 + ph, ph);
        return `<svg width="${W}" height="${H}" role="img" aria-label="Running total, ending at ${inr(run)}, and the profit or loss of each day">
            <text x="0" y="12" class="cap">Running total</text>${a.rule}<text x="0" y="${44 + ph}" class="cap">Each day (click one for its trades)</text>${b.rule}
            <polyline class="run" points="${tot.map((v, i) => `${x(i).toFixed(1)},${a.y(v).toFixed(1)}`).join(' ')}"/><circle class="run-end" cx="${x(n - 1)}" cy="${a.y(run)}" r="4"/>
            ${days.map((d, i) => `<g data-day="${d.day}" class="day${picked === d.day ? ' on' : ''}"${tipAttr(`${dayName(d.day)}: ${inr(d.net)}\n${d.won} won of ${many(d.n, 'trade')}\nRunning total ${inr(tot[i])}`)}><rect x="${L + slot * i}" y="20" width="${slot}" height="${H - 40}" class="hit"/><rect x="${x(i) - bw / 2}" y="${Math.min(b.y(0), b.y(d.net))}" width="${bw}" height="${Math.max(1.5, Math.abs(b.y(d.net) - b.y(0)))}" rx="2" class="${tone(d.net)}"/>${i % every ? '' : `<text x="${x(i)}" y="${H - 5}" text-anchor="middle">${dayName(d.day)}</text>`}</g>`).join('')}</svg>`;
    }
    function historyHtml(all) {
        const keepDays = [...new Set(all.map(r => r.day))].sort().slice(range === 'all' ? 0 : -range), rows = all.filter(r => r.day >= keepDays[0]), h = history(rows);
        const pick = `<div class="adb-seg">${seg('range', [['7', 'Last 7 days'], ['30', 'Last 30 days'], ['all', 'All']], range)}</div>`;
        if (!h.days.length) return `<div class="adb-h">${pick}</div>` + none('No finished trade yet in the ticked groups.');
        const by = {}, day = rows.filter(r => r.day === picked);
        rows.forEach(r => (by[r.tab] || (by[r.tab] = [])).push(r));
        const algos = Object.entries(by).map(([tab, t]) => Object.assign(history(t), { tab, go: t[0].go })).sort((a, b) => b.net - a.net), most = Math.max(1, ...algos.map(a => Math.abs(a.net)));
        if (day.length) $('adbGrids').innerHTML = gridCard(`Executed Trades — ${dayName(picked)}`, many(day.length, 'trade'), _activeDoneGrid(algos.flatMap(a => newest(day.filter(r => r.tab === a.tab)))), `<button data-day="${picked}">Close</button>`);
        const say = [`${dayName(h.days[0].day)} – ${dayName(h.days[h.days.length - 1].day)}`, `${h.won} won of ${many(h.n, 'trade')}`, `${h.green} of ${many(h.days.length, 'day')} in profit`,
            `best ${money(h.best.net)} on ${dayName(h.best.day)}`, `worst ${money(h.worst.net)} on ${dayName(h.worst.day)}`];
        return `<div class="adb-h"><b class="adb-big ${tone(h.net)}">${inr(h.net)}</b><p>${say.join(' · ')}</p>${pick}</div>
            <div class="adb-two${twoCols() ? '' : ' one'}"><div>${dayChart(h.days, algos.length)}</div><div><h4>Each algo</h4>${algos.map(a =>
                `<button class="adb-bar-row" data-go="${esc(a.go)}" data-tab="${esc(a.tab)}"><span class="adb-nm"><b>${esc(a.tab)}</b><span>${a.won} won of ${a.n}</span></span><span class="adb-track"><i class="${tone(a.net)}" style="width:${(Math.abs(a.net) / most * 100).toFixed(1)}%"></i></span>${money(a.net)}</button>`).join('')}</div></div>`;
    }

    function paint() {
        if (!loaded) { $('adbSum').innerHTML = none('Reading every algo…'); return; }
        const today = _activeTodayStr(), t = D.done.filter(r => r.day === today);
        if (!['all', 'live', 'paper'].includes(book)) book = 'all';
        const total = keepRow => sum(t.filter(keepRow), r => r.net) + sum(D.open.filter(keepRow), r => r.pnl);
        const o = D.open.filter(r => inBook(r) && inGroup(r)), d = t.filter(r => inBook(r) && inGroup(r)), won = d.filter(r => r.net > 0).length;
        $('adbBooks').innerHTML = seg('book', [['all', 'All'], ['live', 'Real money'], ['paper', 'Paper']], book);
        // every group shows its ₹ today, ticked or not, so a click never changes a button's width and nothing left out is hidden
        $('adbGroups').innerHTML = GROUPS.map(([k, n]) => {
            const f = r => inBook(r) && r.grp === k, on = shown.has(k), has = t.some(f) || D.open.some(f), unread = D.bad.some(b => b.grp === k && !b.known);
            return `<button data-group="${k}" class="${on ? 'on' : ''}" aria-pressed="${on}"${tipAttr(on ? 'Counted. Click to leave it out' : has ? 'Traded today but not counted. Click to add it' : 'Not counted. Click to add it')}>${n} ${money(unread ? null : total(f))}</button>`;
        }).join('');
        const v = total(r => inBook(r) && inGroup(r)), part = p => r => inGroup(r) && isPaper(r) === p, any = f => D.open.some(f) || t.some(f);
        const say = [];
        if (book === 'all' && any(part(false)) && any(part(true))) say.push(`real money ${money(total(part(false)))}`, `paper ${money(total(part(true)))}`);
        else if (o.length || d.length) say.push(isPaper(o[0] || d[0]) ? 'all paper' : 'all real money');
        if (o.length) say.push(`${o.length} open ${money(sum(o, r => r.pnl))}`);
        say.push(d.length ? `${d.length} finished ${money(sum(d, r => r.net))} (${won} won, ${d.length - won} lost)` : o.length ? 'none finished' : 'no trade yet');
        $('adbSum').innerHTML = !shown.size ? '<p>Pick a group on the right to see its trades.</p>' : `<b class="adb-big ${tone(v)}">${inr(v)}</b><p>Today · ${say.join(' · ')}</p>`;
        const bad = [...new Set(D.bad.filter(b => shown.has(b.grp) && tell(b)).map(b => b.name))], w = $('adbWarn');
        w.hidden = !bad.length;
        w.textContent = bad.length ? `Could not read ${bad.slice(0, 3).join(', ')}${bad.length > 3 ? ` and ${bad.length - 3} more` : ''}. The app is busy or has just restarted, so some figures are missing or old. Trying again every few seconds.` : '';
        $('adbViews').innerHTML = seg('view', [['today', `Today <em>${many(o.length + d.length, 'trade')}</em>`], ['hist', 'History']], view);
        $('adbGrids').innerHTML = '';
        $('adbList').innerHTML = view === 'today' ? (o.length || d.length ? cardsHtml(o, d) : none('No trade yet today in the ticked groups.'))
            : historyHtml(D.done.filter(r => inBook(r) && inGroup(r)));
        $('adbFoot').textContent = `Finished trades are after charges. Open trades are before charges, counted from their own entry. Updated ${new Date().toLocaleTimeString('en-IN')}.`;
    }

    // ── events ──
    function start() {
        const root = $('algo-dashboard-panel'), tip = $('adbTip');
        if (!root) return;
        root.addEventListener('click', e => {
            const b = e.target.closest('[data-card],[data-book],[data-go],[data-range],[data-day],[data-view],[data-group]');
            if (!b) return;
            const k = b.dataset;
            tip.hidden = true;
            if (k.go) {
                const set = k.go === 'stock-option' && (window.SO_SETS || []).find(x => x.name === k.tab);
                return set ? soOpenSet(set.id) : algoSwitch(k.go);
            }
            if (k.book) { book = k.book; keep('money', book); picked = ''; }
            if (k.range) { range = k.range; keep('range', range); picked = ''; }
            if (k.view) view = k.view;
            if (k.group) { if (!shown.delete(k.group)) shown.add(k.group); keep('groups', [...shown].join(',') || ','); picked = ''; }
            if (k.card) card = k.card === '*' ? '' : k.card;
            if (k.day) picked = picked === k.day ? '' : k.day;
            paint();
            if (k.group) { const g = root.querySelector(`[data-group="${k.group}"]`); if (g) g.focus(); }
            if (k.card) { const c = [...root.querySelectorAll('.adb-algo')].find(x => x.dataset.card === k.card); if (c) c.focus({ preventScroll: true }); }
        });
        root.addEventListener('pointermove', e => {
            const t = e.target.closest('[data-tip]');
            tip.hidden = !t || !t.dataset.tip; if (tip.hidden) return;
            tip.textContent = t.dataset.tip;
            tip.style.left = Math.min(e.clientX + 14, innerWidth - tip.offsetWidth - 8) + 'px';
            tip.style.top = (e.clientY + tip.offsetHeight + 22 > innerHeight ? e.clientY - tip.offsetHeight - 10 : e.clientY + 16) + 'px';
        });
        root.addEventListener('pointerleave', () => { tip.hidden = true; });
        let wide = 0;
        new ResizeObserver(() => { const w = root.clientWidth; if (loaded && w && w !== wide) { wide = w; paint(); } }).observe(root);
        document.addEventListener('visibilitychange', () => { if (visible()) load(); });
        $('adbRefresh').addEventListener('click', e => rfSpin(e.currentTarget, load(true)));
    }
    window.AlgoDash = { show() { paint(); load(); }, hide() { clearTimeout(timer); }, gauge, nearStop, history, stamp };
    if (typeof document !== 'undefined') { if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start); else start(); }
})();
