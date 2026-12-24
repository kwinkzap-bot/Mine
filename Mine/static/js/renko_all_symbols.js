// 🏆 All symbols on /backtest's Renko SuperTrend: the best 5, 10, 15 or 20 settings of every symbol in the list.
// ≈ rows are estimates from the stock's own candles (scripts/renko_scan.py); REAL rows are priced on the option's candles,
// saved by every Find Best Params and by 💰 Get real prices. Server: service/renko_all_symbols.py.
// Above the list: the ticked rows as one book (every row starts ticked), the 🧩 Combined popups' own 💰 panel and report.
(function () {
    const URL_ = '/api/backtest/renko-supertrend/all';
    const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
    const R = v => Math.round(Math.abs(v || 0)).toLocaleString('en-IN');
    const sgn = v => v == null ? '—' : `<span class="${v >= 0 ? 'pos' : 'neg'}">${v >= 0 ? '+₹' : '−₹'}${R(v)}</span>`;
    let data = null, timer = null, shown = [];
    let fresh = 0;                              // results made since the list was loaded
    let made = {};                              // when each result was made, from the last poll
    let per = 5;                                // Rows per symbol
    const off = new Set();                      // unticked rows (rowKey); a new row starts ticked
    let on = null;                              // after ⚡ Optimize: the ticked rows; a new row starts unticked
    const ticked = k => on ? on.has(k) : !off.has(k);
    const tick = (k, yes) => { if (on) on[yes ? 'add' : 'delete'](k); else off[yes ? 'delete' : 'add'](k); };
    const opened = new Set();                   // symbols whose rows are shown; every one starts closed
    let blocks = [];                            // the symbols listed: { s, from: its first row's place in shown }
    let first = null;                           // the symbols of the ⚡ set last ticked: the list starts with them
    let opt = null, optBusy = '';               // the last ⚡ Optimize: { front, allRound, note, … }; its progress line
    const trades = new Map();                   // symbol → { at, rows: each row's trades | null (not saved) }
    let report = null, book = [], groups = [], bookNote = '', bookTimer = null, drawn = '', loading = null, folded = false, capMore = false;

    const CSS = `
#rsAllModal{position:fixed;inset:0;z-index:10000;background:rgba(0,0,0,.45);display:flex;align-items:center;justify-content:center}
#rsAllModal .ra-box{background:var(--oip-bg,#fff);color:var(--oip-text,#111);border:1px solid var(--oip-border,#e5e7eb);border-radius:12px;width:min(1480px,97vw);height:92vh;
  display:flex;flex-direction:column;box-shadow:0 20px 50px rgba(0,0,0,.25);font-size:12.5px;overflow:hidden}
#rsAllModal .ra-hdr{display:flex;align-items:flex-start;gap:12px;padding:14px 18px 8px}
#rsAllModal .ra-title{font-size:15px;font-weight:700}
#rsAllModal .ra-sub{opacity:.75;margin-top:3px;line-height:1.45}
#rsAllModal .ra-x{margin-left:auto;border:1px solid var(--oip-border,#e5e7eb);background:transparent;color:inherit;border-radius:50%;width:30px;height:30px;cursor:pointer;flex:none}
#rsAllModal .ra-bar{display:flex;flex-wrap:wrap;gap:8px;align-items:center;padding:4px 18px 10px;border-bottom:1px solid var(--oip-border,#e5e7eb)}
#rsAllModal .ra-bar button,#rsAllModal .ra-bar select,#rsAllModal .ra-bar input:not([type=checkbox]){height:30px;border:1px solid var(--oip-border,#e5e7eb);border-radius:7px;background:transparent;color:inherit;
  font:inherit;padding:0 10px}
#rsAllModal .ra-bar select option{color:#111}
#rsAllModal .ra-bar button{cursor:pointer;font-weight:600}
#rsAllModal .ra-bar button:disabled{opacity:.45;cursor:default}
#rsAllModal .ra-job{flex-basis:100%;opacity:.85}
#rsAllModal .ra-body{flex:1;overflow:auto;padding:0 18px 16px}
#rsAllModal .ra-list{width:max-content;min-width:100%}
#rsAllModal .ra-lbar{position:sticky;top:0;z-index:2;height:42px;background:var(--oip-bg,#fff)}
#rsAllModal .ra-lbar>div{position:sticky;left:0;display:inline-flex;align-items:center;gap:10px;height:42px;font-weight:700;font-size:13px}
#rsAllModal .ra-lbar button{border:1px solid var(--oip-border,#e5e7eb);border-radius:6px;background:transparent;color:inherit;font-size:11.5px;font-weight:600;padding:4px 12px;cursor:pointer}
#rsAllModal .ra-lbar small{font-weight:500;opacity:.8}
#rsAllModal tr.ra-sym{cursor:pointer}
#rsAllModal .ra-tog{border:0;background:transparent;color:inherit;font:inherit;width:20px;padding:0;margin-right:4px;cursor:pointer}
#rsAllModal .ra-cnt{display:inline-block;margin-left:8px;padding:1px 8px;border-radius:9px;font-size:10.5px;background:rgba(59,130,246,.16)}
#rsAllModal .ra-list>table{width:100%;border-collapse:collapse;white-space:nowrap;font-size:12px}
#rsAllModal .ra-list>table>thead th{position:sticky;top:42px;background:var(--oip-bg,#fff);z-index:1;text-align:left;font-size:10.5px;text-transform:uppercase;letter-spacing:.4px;padding:9px 8px;
  border-bottom:1px solid var(--oip-border,#e5e7eb)}
#rsAllModal .ra-list>table td{padding:6px 6px;border-bottom:1px solid var(--oip-border-sub,rgba(0,0,0,.06))}
#rsAllModal .r,#rsAllModal .ra-list>table>thead th.r{text-align:right}
#rsAllModal .ra-list>table tr.ra-sym td{background:rgba(59,130,246,.08);font-weight:700;padding:7px 8px}
#rsAllModal tr.ra-sym small{font-weight:500;opacity:.75;margin-left:8px}
#rsAllModal .ra-tag{display:inline-block;margin-left:8px;padding:1px 7px;border-radius:5px;font-size:10.5px;font-weight:700;border:1px solid currentColor}
#rsAllModal .ra-tag.est{color:#b45309}#rsAllModal .ra-tag.real{color:var(--oip-green,#16a34a)}
#rsAllModal .ra-use{border:1px solid var(--oip-border,#e5e7eb);border-radius:6px;background:transparent;color:inherit;font-size:11px;font-weight:600;padding:3px 10px;cursor:pointer}
#rsAllModal .pos{color:var(--oip-green,#16a34a)}#rsAllModal .neg{color:var(--oip-red,#dc2626)}
#rsAllModal .ra-body .bc-tbl,#rsAllModal .ra-body .bc-heat{white-space:normal}
#rsAllModal .ra-sec{display:flex;align-items:center;gap:10px;padding:10px 0 8px;font-weight:700;font-size:13px}
#rsAllModal .ra-sec button{border:1px solid var(--oip-border,#e5e7eb);border-radius:6px;background:transparent;color:inherit;font-size:11.5px;font-weight:600;padding:3px 10px;cursor:pointer}
#rsAllModal .ra-sec small{font-weight:500;opacity:.8}
#rsAllModal input[type=checkbox]{width:14px;height:14px;margin:0;cursor:pointer;vertical-align:middle}
#rsAllModal tr.ra-off td:not(:first-child){opacity:.5}
#rsAllModal .ra-none{padding:40px;text-align:center;opacity:.7}`;

    const yearly = (r, s) => {
        const years = (new Date(s.end) - new Date(s.start)) / 31557600000;
        return r.capital > 0 && years > 0 ? r.net / years / r.capital : null;
    };
    const SORTS = {
        score: ['Best Score', r => r.score], net: ['Net ₹', r => r.net], year: ['Return a year', (r, s) => yearly(r, s)],
        win: ['Win %', r => r.win], dd: ['Lowest Max DD', r => -r.dd], name: ['Name', null],
    };
    const $ = id => document.getElementById(id);

    function view() {
        const text = $('raFind').value.trim().toUpperCase(), kind = $('raKind').value, least = +$('raMin').value || 0, by = SORTS[$('raSort').value][1];
        const list = data.symbols.map(s => ({ ...s, rows: (s.rows || []).filter(r => r.trades >= least) }))
            .filter(s => s.rows.length && (!text || s.symbol.includes(text)) && (kind === 'all' || s.real === (kind === 'real')));
        if (by) {
            const val = (r, s) => by(r, s) ?? -Infinity;
            list.forEach(s => { s.rows.sort((a, b) => val(b, s) - val(a, s)); s.top = val(s.rows[0], s); });
            list.sort((a, b) => b.top - a.top);
        } else list.sort((a, b) => a.symbol.localeCompare(b.symbol));
        if (first) list.sort((a, b) => first.has(b.symbol) - first.has(a.symbol));      // the ⚡ set's symbols on top
        return list;
    }

    function filters(r) {
        return [r.day_range && 'beyond yesterday', +r.max_adx && `ADX < ${r.max_adx}`, r.fresh && 'skip stretched', +r.exit_bricks && `exit ${r.exit_bricks} bricks`,
                +r.target_bricks && `target ${r.target_bricks} bricks`].filter(Boolean).join(' · ') || '—';
    }

    const SETS = ['timeframe', 'brick', 'st_period', 'st_mult', 'entry_rule', 'direction', 'day_range', 'max_adx', 'fresh', 'max_trades', 'exit_bricks', 'target_bricks',
        'shift', 'sl_pct', 'be_pct', 'lock_pct'];
    const rowKey = (s, r) => s.symbol + '|' + SETS.map(k => r[k]).join('|');
    const COLORS = ['#b91c1c', '#16a34a', '#6b21a8', '#2563eb', '#d97706', '#0f766e', '#db2777', '#4b5563', '#65a30d', '#0891b2'];

    // ── The ticked rows as one book ──────────────────────────────────────────────────────────────────
    const stale = () => data.symbols.filter(s => (s.rows || []).length && trades.get(s.symbol)?.at !== s.key);

    async function fetchTrades() {
        if (loading) return;
        const want = stale();
        if (!want.length) return;
        loading = { done: 0, total: want.length };
        try {
            for (let i = 0; i < want.length && $('rsAllModal'); i += 24) {
                const part = want.slice(i, i + 24);
                const r = await fetch(`${URL_}?show=${part[0].show}&books=` + encodeURIComponent(part.map(s => s.symbol).join(','))).then(x => x.json());
                if (!r.success || !r.books) throw new Error(r.error || 'restart the app to load the trades');
                part.forEach(s => trades.set(s.symbol, { at: s.key, rows: unpack(s, r.books[s.symbol]) }));
                loading.done = Math.min(want.length, i + 24);
                bookBar();
            }
        } catch (e) { bookNote = 'Could not load the trades: ' + e.message; loading = null; bookBar(); return; }
        loading = null;
        if ($('rsAllModal') && stale().length) return fetchTrades();       // the list changed while they loaded
        drawBook();
    }

    // A saved trade → a row of BtCombinedReport / BtCombinedCapital.
    function unpack(s, b) {
        if (!b) return null;
        const brok = window.BtBrokerage(s.lots || 1);
        return s.rows.map((r, n) => (b.rows[n] || []).map(([entry, out, side, strike, ep, xp, why, gross]) => ({
            symbol: s.symbol, side: side === 'C' ? 'CE' : 'PE', strike: strike ?? (s.real ? null : '≈'), entry, exit: entry.slice(0, 11) + out, ep, xp, prem: ep,
            lots: s.lots || 1, lotSize: s.lot, reason: b.reasons[why], gross, brok, nb: gross - brok })));
    }

    function drawBook(force) {
        if (!$('raBook') || !data) return;
        const slip = window.BtSlip(), list = view(), rows = [];
        list.forEach(s => s.rows.forEach(r => { if (ticked(rowKey(s, r))) rows.push([s, r]); }));
        rows.sort((a, b) => rowKey(...a) < rowKey(...b) ? -1 : 1);        // trades of one minute keep this order, as in ⚡ Optimize: the same drawdown
        const sig = rows.map(([s, r]) => rowKey(s, r) + s.key).sort().join('~') + slip + [...trades.values()].length;
        if (loading) { bookBar(); return; }
        if (sig === drawn && !force) { bookBar(); return; }
        drawn = sig;
        groups = []; book = [];
        let none = 0, est = 0;
        const caps = [];
        rows.forEach(([s, r]) => {
            const src = data.symbols.find(x => x.symbol === s.symbol), n = src.rows.indexOf(r), t = trades.get(s.symbol)?.rows?.[n];
            if (!t) { none++; return; }
            if (!t.length) return;
            const id = rowKey(s, r), g = { id, name: `${s.real ? '' : '≈ '}${s.symbol} #${n + 1} · ${r.timeframe === '3minute' ? '3m' : '5m'} ${r.brick} % ${r.st_period}/${r.st_mult}`, color: COLORS[groups.length % COLORS.length] };
            if (!s.real) est++;
            groups.push(g);
            t.forEach(x => { x.sid = id; x.sname = g.name; x.color = g.color; x.slip = slip; x.net = x.nb - slip; book.push(x); });
            caps.push({ name: g.name, color: g.color, rows: t });
        });
        book.sort((a, b) => a.entry < b.entry ? -1 : a.entry > b.entry ? 1 : 0);
        bookNote = [est ? `${est} of ${groups.length} rows are estimates (≈)` : '', none ? `${none} ticked row${none > 1 ? 's have' : ' has'} no saved trades and ${none > 1 ? 'are' : 'is'} not counted` : '',
            on && [...on].some(k => !data.symbols.some(s => (s.rows || []).some(r => rowKey(s, r) === k))) ? 'a row of the ⚡ set has new prices since: press ⚡ Optimize again' : ''].filter(Boolean).join(' · ');
        bookBar();
        if (folded) { drawn = ''; return; }
        const cap = $('raCap'), ends = rows.map(([s]) => s.end).sort();
        cap.style.display = caps.length ? '' : 'none';
        window.BtCombinedCapital(cap, caps, { from: book[0]?.entry.slice(0, 10), to: ends[ends.length - 1] });
        const cards = cap.querySelector('.bc-cards');
        if (cards) {
            const more = document.createElement('details');
            more.open = capMore;
            more.innerHTML = '<summary style="cursor:pointer">How this is worked out, and trades a day</summary>';
            while (cards.nextSibling) more.appendChild(cards.nextSibling);
            more.addEventListener('toggle', () => { capMore = more.open; });
            cap.appendChild(more);
        }
        report.resetPage();
        report.paint();
    }

    function bookBar() {
        if (!$('raBookInfo')) return;
        const n = groups.length;
        $('raBookInfo').textContent = loading ? `Loading the trades: ${loading.done} of ${loading.total} symbols…` : `${n.toLocaleString('en-IN')} row${n === 1 ? '' : 's'} ticked, 1 lot each${bookNote ? ' · ' + bookNote : ''}`;
        $('raFold').textContent = folded ? '▸ Show the figures' : '▾ Hide the figures';
        $('raBookIn').style.display = folded ? 'none' : '';
    }

    // Ticking several boxes redraws once.
    function redraw() {
        clearTimeout(bookTimer);
        if ($('raBookInfo') && !loading) $('raBookInfo').textContent = 'Working out the ticked rows…';
        bookTimer = setTimeout(() => drawBook(), 350);
    }

    function ticks() {
        const all = $('raAll');
        if (!all) return;
        const on = shown.filter(([s, r]) => ticked(rowKey(s, r))).length;
        all.checked = on === shown.length && on > 0;
        all.indeterminate = on > 0 && on < shown.length;
        $('raList').querySelectorAll('.ra-tick-sym').forEach(b => {
            const mine = shown.filter(([s]) => s.symbol === b.dataset.s), k = mine.filter(([s, r]) => ticked(rowKey(s, r))).length;
            b.checked = k === mine.length; b.indeterminate = k > 0 && k < mine.length;
            const c = b.closest('tr').querySelector('.ra-cnt');
            c.textContent = `${mine.length} row${mine.length === 1 ? '' : 's'}${k < mine.length ? ` · ${k} ticked` : ''}`;
        });
        $('raCount').textContent = `${blocks.length} symbol${blocks.length === 1 ? '' : 's'} · ${shown.length.toLocaleString('en-IN')} row${shown.length === 1 ? '' : 's'}, ${on.toLocaleString('en-IN')} ticked`;
        $('raList').querySelectorAll('.ra-tick').forEach(b => {
            const [s, r] = shown[+b.dataset.i], on1 = ticked(rowKey(s, r));
            b.checked = on1; b.closest('tr').classList.toggle('ra-off', !on1);
        });
    }

    function onTick(e) {
        const b = e.target;
        let which = null;
        if (b.id === 'raAll') which = shown;
        else if (b.classList.contains('ra-tick-sym')) which = shown.filter(([s]) => s.symbol === b.dataset.s);
        else if (b.classList.contains('ra-tick')) which = [shown[+b.dataset.i]];
        if (!which) return;
        which.forEach(([s, r]) => tick(rowKey(s, r), b.checked));
        ticks();
        paintOpt();
        redraw();
    }

    // ── ⚡ Optimize (2026-12-21, the user): the best sets of the rows the list shows, at most ONE row a symbol ─────────────────
    const PICKS = [
        ['🏆 All-round', 'every month positive first, then high net, low capital, low DD, high return a year, small worst trade, high win %, fewer trades', null],
        ['🎯 Balanced', 'net, drawdown, win % and months positive, equal weight', (a, b) => b.bal - a.bal],
        ['⭐ Best score', 'net ÷ max DD × win % ÷ 50', (a, b) => b.sc - a.sc],
        ['💰 Highest net', 'net ₹', (a, b) => b.net - a.net],
        ['🗓 Most months +', 'share of months positive, then score', (a, b) => b.upPct - a.upPct || b.sc - a.sc],
    ];
    const say = t => { optBusy = t; if ($('raOptNote')) $('raOptNote').textContent = t; if ($('raOpt')) { $('raOpt').disabled = !!t; $('raOpt').textContent = t ? '⚡ Searching…' : '⚡ Optimize'; $('raPer').disabled = !!t; } };

    async function optimize() {
        if (optBusy) return;
        if (loading) { window.showNotification('The trades are still loading', 'warning'); return; }
        const slip = window.BtSlip(), cand = [];
        let lost = 0;
        view().forEach(s => s.rows.forEach(r => {
            const src = data.symbols.find(x => x.symbol === s.symbol), t = trades.get(s.symbol)?.rows?.[src.rows.indexOf(r)];
            if (!t?.length) return;
            const list = t.map(x => [x.entry, x.nb - slip]);
            if (list.reduce((a, x) => a + x[1], 0) > 0) cand.push({ key: rowKey(s, r), group: s.symbol, real: s.real, end: s.end, first: t[0].entry.slice(0, 10), rows: t, trades: list });
            else lost++;
        }));
        if (!cand.length) { window.showNotification('No profitable row in the list to combine', 'warning'); return; }
        cand.sort((a, b) => a.key < b.key ? -1 : 1);
        say(`Searching ${cand.length.toLocaleString('en-IN')} rows…`);
        await new Promise(r => setTimeout(r, 30));
        try {
            let h1 = 0x811c9dc5, h2 = 5381;
            const eat = t => { for (let i = 0; i < t.length; i++) { const c = t.charCodeAt(i); h1 = Math.imul(h1 ^ c, 16777619); h2 = Math.imul(h2, 33) + c | 0; } };
            cand.forEach(c => { eat(c.key); c.trades.forEach(x => eat(x[0] + x[1])); });
            const key = `renkoall|v1|${cand.length}|${h1 >>> 0}|${h2 >>> 0}`, hit = await window.BtCache.get(key);
            const t0 = Date.now();
            const res = hit ? hit.v : await window.BtCombSearch(cand, { minWin: 0, onProgress: (k, of) => say(`Searching ${cand.length.toLocaleString('en-IN')} rows, one a symbol at most… step ${k} of up to ${of} (${Math.round((Date.now() - t0) / 1000)} s)`) });
            if (!hit) await window.BtCache.put(key, { front: res.front, evals: res.evals, exhaustive: res.exhaustive });
            const need = window.BtCapitalNeeder(cand.map(c => c.rows)), worst = cand.map(c => c.trades.reduce((a, x) => Math.min(a, x[1]), Infinity));
            const capOf = c => c.cap ?? (c.cap = need(c.idx));
            const yearOf = c => window.BtYearReturn(c.net, capOf(c), c.from, c.to)?.x || 0;
            const front = res.front.map(c => ({ ...c, win: c.wins / c.n * 100, sc: (c.dd > 0 ? c.net / c.dd : 1e9) * (c.wins / c.n) * 2, keys: c.idx.map(j => cand[j].key), names: c.idx.map(j => cand[j].group),
                worst: Math.min(...c.idx.map(j => worst[j])), real: c.idx.reduce((t, j) => t + (cand[j].real ? cand[j].trades.length : 0), 0),
                from: c.idx.map(j => cand[j].first).sort()[0], to: c.idx.map(j => cand[j].end).sort().pop() }));
            if (!front.length) throw new Error('no profitable set found');
            const bal = window.BtBalance(front);
            front.forEach(c => { c.bal = bal(c); });
            const ar = window.BtAllRound(front, capOf, yearOf, 0);
            const sets = PICKS.map(([, , cmp]) => cmp ? [...front].sort(cmp).slice(0, 5) : ar.rows);
            sets.flat().forEach(c => { c.yr = yearOf(c); });
            opt = { sets, note: `${res.exhaustive ? 'Checked every combination' : `Searched ${res.evals.toLocaleString('en-IN')} combinations`} of ${cand.length.toLocaleString('en-IN')} profitable rows of ${new Set(cand.map(c => c.group)).size} symbols${lost ? ` (${lost} losing left out)` : ''}, never two rows of one symbol. ${front.length.toLocaleString('en-IN')} sets are not beaten on net, drawdown, win % and positive months together.${hit ? ' 💾 Search kept from ' + window.BtCache.stamp(hit.at) + '.' : ''}` };
            say('');
            tickSet(sets[0][0] || sets[1][0]);
        } catch (e) { say(''); window.showNotification('Optimize failed: ' + e.message, 'error'); }
    }

    function tickSet(c) {
        on = new Set(c.keys);
        first = new Set(c.names);
        if (!$('rsAllModal')) return;
        paint();
        paintOpt();
        redraw();
    }

    function paintOpt() {
        if (!$('raOptBox')) return;
        if (!opt) { $('raOptBox').innerHTML = ''; return; }
        const same = c => on && on.size === c.keys.length && c.keys.every(k => on.has(k));
        const row = (c, p, i) => `<tr${same(c) ? ' style="font-weight:600;background:rgba(22,163,74,.08)"' : ''}><td>#${i + 1}${same(c) ? ' ✔' : ''}</td><td title="${esc(c.names.join(', '))}" style="cursor:help">${c.keys.length}</td>`
            + `<td title="${c.real} of ${c.n} trades have a real option price; the others are estimated">${Math.round(c.real / c.n * 100)} %</td><td>${c.n.toLocaleString('en-IN')}</td><td>${c.win.toFixed(1)}</td><td class="pos">₹${R(c.net)}</td><td class="neg">−₹${R(c.dd)}</td><td>${sgn(c.worst)}</td><td>₹${R(c.cap)}</td>`
            + `<td>${Math.round(c.yr * 100).toLocaleString('en-IN')} %</td><td>${c.dd > 0 ? c.sc.toFixed(1) : '∞'}</td><td>${c.up}/${c.mo}</td><td>${c.bal.toFixed(0)}</td><td><button class="ra-use" data-set="${p},${i}">Tick these</button></td></tr>`;
        $('raOptBox').innerHTML = `<details class="bc-cap"${$('raOptBox').querySelector('details')?.open === false ? '' : ' open'}><summary style="cursor:pointer;font-weight:700">⚡ Best sets, one row a symbol at most</summary><div style="opacity:.8;margin:6px 0">${esc(opt.note)}</div>
<div class="bc-scroll"><table class="bc-tbl"><thead><tr><th></th><th title="Rows = symbols in the set; hover a count for their names">Symbols</th><th title="Share of the trades with a real option price. The rest are estimated: the lower this is, the less sure the row">Real price</th><th>Trades</th><th>Win %</th><th>Net ₹</th><th>Max DD ₹</th><th>Worst trade</th>
<th title="Most premium open at once + the drawdown buffer">Capital ₹</th><th title="Net a year ÷ Capital ₹">Return a year</th><th title="Net ÷ max DD × win % ÷ 50">Score</th><th title="Months with a profit, of the months traded. Few months = a short history (real stock option prices often start in 2024 or later), which is easier to keep all positive">Months +</th><th>Balance</th><th></th></tr></thead><tbody>`
            + PICKS.map(([name, how], p) => !opt.sets[p].length ? '' : `<tr><td colspan="14" style="font-weight:700;padding-top:10px">${name} <span style="font-weight:400;opacity:.65">— ${how}</span></td></tr>` + opt.sets[p].map((c, i) => row(c, p, i)).join('')).join('') + '</tbody></table></div></details>';
    }

    function left({ left: min }) {
        if (min == null) return ', 6 at a time: the first ones take 2 to 6 minutes';
        return `, ${lasts(min)}`;
    }

    // 'about 24 hours left (until about Fri, 8:30 am)'
    function lasts(min) {
        const day = new Date(Date.now() + min * 60000), h = { hour: 'numeric', minute: '2-digit' };
        const till = day.toLocaleString('en-IN', day.toDateString() === new Date().toDateString() ? h : { weekday: 'short', day: 'numeric', month: 'short', ...h });
        return `about ${min >= 90 ? Math.round(min / 60) + ' hours' : Math.max(1, Math.round(min)) + ' min'} left (until about ${till})`;
    }

    // Time left for 💰, from when the last 20 real results were made. A gap over 30 minutes is a pause (the computer asleep, nothing running).
    function realLeft(at, real, now = Date.now()) {
        const t = at.map(a => +new Date(a)).filter(Boolean).sort((a, b) => a - b).slice(-21);
        const gaps = t.slice(1).map((x, i) => (x - t[i]) / 60000).filter(g => g <= 30);
        if (gaps.length < 3 || !real.total) return null;
        const each = gaps.reduce((a, b) => a + b, 0) / gaps.length;
        return { each, min: Math.max(1, each * (real.total - real.done) - Math.min(each, (now - t[t.length - 1]) / 60000)) };
    }

    // The buttons and the line on the two jobs; the list below is not touched.
    function paintBar() {
        if (!$('rsAllModal') || !data) return;
        const { scan, real } = data, have = data.symbols.filter(s => (s.rows || []).length), reals = have.filter(s => s.real).length;
        $('raSub').innerHTML = `${have.length} of ${data.symbols.length} symbols have results: <b>${reals}</b> on real option prices, <b>${have.length - reals}</b> estimated (≈). `
            + 'An estimate is worked out from the symbol\'s own price, not its option\'s, and can be far off: press USE to backtest it on real option prices.';
        $('raScan').textContent = scan.running ? '■ Stop scan' : '▶ Scan all symbols';
        $('raScan').disabled = !scan.running && data.in_market;
        $('raReal').textContent = real.running ? (real.stop ? 'Stopping after this symbol…' : '■ Stop real prices') : '💰 Get real prices';
        $('raReal').disabled = real.running && !!real.stop;
        const few = data.short || { real: 0, est: 0 }, n = few.real + few.est;          // 🔄 is there only while some symbol has 5 rows
        const realOn = real.running && real.short, estOn = scan.running;
        $('raAgain').style.display = n ? '' : 'none';
        $('raAgain').textContent = `Recalculate 20 rows (${n} left)`;
        $('raAgain').disabled = (!few.real || realOn) && (!few.est || estOn || data.in_market);
        const jobs = [];
        if (scan.running) jobs.push(`Scanning: ${scan.done} of ${scan.total} symbols done${left(scan)}. It goes on if you close this`);
        const when = real.running && realLeft(have.filter(s => s.real || (made[s.symbol] || s.at) !== s.at && !scan.running).map(s => made[s.symbol] || s.at), real);
        if (when) jobs.push(`⏱ Real prices: ${lasts(when.min)}, at about ${Math.max(1, Math.round(when.each))} min a symbol, if the computer stays awake and ICICI's daily limit does not stop it`);
        if (real.running) jobs.push(`${real.short ? 'Recalculating real prices' : 'Real prices'}: ${real.symbol || 'starting'}${real.step ? ' — ' + real.step : ''} (${real.done} of ${real.total} symbols done), ${real.used.toLocaleString('en-IN')} ICICI requests used today`);
        else if (real.note) jobs.push(`Real prices: ${real.note}`);
        if (data.in_market) jobs.push('Market hours (09:14 to 15:45): ▶ Scan is off. 💰 Get real prices runs, but leaves options that have not expired yet (⏳) for a run after 15:45');
        const short = have.filter(s => s.rows.length < per && s.kept <= 5).length;
        if (per > 5 && short) jobs.push(`${short} symbols have only their best 5 saved so far: press Recalculate 20 rows`);
        $('raJob').textContent = jobs.join(' · ');
        $('raTitle').textContent = `🏆 Renko SuperTrend — best ${per} of every symbol`;
        $('raNew').style.display = fresh ? '' : 'none';
        $('raNew').textContent = `Show ${fresh} new result${fresh === 1 ? '' : 's'}`;
    }

    function paint() {
        if (!$('rsAllModal') || !data) return;
        paintBar();
        const list = view();
        shown = [];
        blocks = list.map(s => { const from = shown.length; s.rows.forEach(r => shown.push([s, r])); return { s, from }; });
        const head = ['<input type="checkbox" id="raAll" aria-label="Tick every row in the list" title="Tick or untick every row in the list">', '', '#', 'TF', 'Brick', 'ST', 'Entry', 'Side', 'Filters / exits', 'SL · lock', ...['Score', 'Net ₹', 'Trades', 'Win %', 'PF', 'Max DD ₹', 'Worst ₹', 'Capital ₹', 'Return a year', 'Score low–high'].map(h => `>${h}`)];
        $('raList').innerHTML = !list.length ? `<div class="ra-none">${have.length ? 'No symbol matches' : 'No results yet. Press ▶ Scan all symbols.'}</div>`
            : `<div class="ra-lbar"><div>📋 The list <button id="raToggle"></button><small id="raCount"></small></div></div><table><thead><tr>${head.map(h => h[0] === '>' ? `<th class="r">${h.slice(1)}</th>` : `<th>${h}</th>`).join('')}</tr></thead>`
                + blocks.map((b, i) => `<tbody data-b="${i}">${blockHtml(b)}</tbody>`).join('') + '</table>';
        toggleText();
        ticks();
    }

    // One symbol: its header line, and its rows only while it is open (closed ones are not drawn, so a long list stays quick).
    function blockHtml({ s, from }) {
        const is = opened.has(s.symbol), t = s.real ? '' : '≈ ', top = s.rows[0];
        return `<tr class="ra-sym"><td><input type="checkbox" class="ra-tick-sym" data-s="${esc(s.symbol)}" aria-label="Tick all rows of ${esc(s.symbol)}"></td><td colspan="19"><button class="ra-tog" aria-expanded="${is}" aria-label="Rows of ${esc(s.symbol)}">${is ? '▾' : '▸'}</button>${esc(s.symbol)}<span class="ra-cnt"></span>`
            + `<span class="ra-tag ${s.real ? 'real' : 'est'}">${s.real ? 'REAL PRICES' : '≈ ESTIMATE'}</span><small>#1: Score ${t}${(top.score || 0).toFixed(1)} · ${t}${sgn(top.net)} · win ${top.win} %</small>`
            + `<small>${esc(s.start)} → ${esc(s.end)} · 1 lot × ${s.lot}${s.real && s.pending ? ' · ⏳ some prices still to fetch' : ''}</small></td></tr>`
            + (!is ? '' : s.rows.map((r, n) => {
                const y = yearly(r, s), at = from + n;
                return `<tr><td><input type="checkbox" class="ra-tick" data-i="${at}" aria-label="${esc(s.symbol)} #${n + 1}"></td><td><button class="ra-use" data-i="${at}">USE</button></td><td>${n + 1}</td><td>${r.timeframe === '3minute' ? '3m' : '5m'}</td><td>${r.brick} %</td><td>${r.st_period} / ${r.st_mult}</td>`
                    + `<td>${r.entry_rule === 'trend' ? 'flip + pullback' : 'flip'}</td><td>${esc(r.direction)}</td><td>${esc(filters(r))}</td><td>${r.sl_pct} %${+r.be_pct ? ` · +${r.be_pct} → +${r.lock_pct} %` : ''}</td>`
                    + `<td class="r"><b>${t}${(r.score || 0).toFixed(1)}</b></td><td class="r"><b>${t}${sgn(r.net)}</b></td><td class="r">${r.trades}</td><td class="r">${r.win}</td><td class="r">${r.pf ?? '—'}</td>`
                    + `<td class="r neg">−₹${R(r.dd)}</td><td class="r">${sgn(r.worst)}</td><td class="r">₹${R(r.capital)}</td><td class="r">${y == null ? '—' : Math.round(y * 100) + ' %'}</td><td class="r">${r.score_lo.toFixed(1)} – ${r.score_hi.toFixed(1)}</td></tr>`;
            }).join(''));
    }

    // One button: it closes all while any listed symbol is open, else it opens all.
    const anyOpen = () => blocks.some(b => opened.has(b.s.symbol));
    function toggleText() { if ($('raToggle')) $('raToggle').textContent = anyOpen() ? '▾ Collapse all' : '▸ Expand all'; }
    function toggle(list, open) {
        list.forEach(i => {
            opened[open ? 'add' : 'delete'](blocks[i].s.symbol);
            $('raList').querySelector(`tbody[data-b="${i}"]`).innerHTML = blockHtml(blocks[i]);
        });
        toggleText();
        ticks();
    }

    async function load(body) {
        const want = per, r = await fetch(`${URL_}?show=${want}`, body ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) } : undefined);
        const j = await r.json().catch(() => ({ success: false, error: 'The app did not answer (a restart may be needed)' }));
        if (!j.success) { window.showNotification(j.error || 'Could not load', 'error'); return; }
        if (want !== per) return;                          // another number of rows was picked meanwhile
        if (!j.show && per !== 5) { per = 5; if ($('raPer')) $('raPer').value = 5; window.showNotification('Restart the app to show more than 5 rows a symbol', 'warning'); }
        const top = $('raBody')?.scrollTop;
        fresh = 0;
        made = {};
        data = j;
        data.symbols.forEach(s => { s.show = per; s.key = `${s.at}|${per}`; });
        paint();
        if ($('raBody')) $('raBody').scrollTop = top || 0;
        fetchTrades();
        again();
    }

    const again = () => { clearTimeout(timer); if ($('rsAllModal') && (data.scan.running || data.real.running)) timer = setTimeout(poll, 5000); };

    // While a job runs: its progress only. New results wait behind a button, so the list does not move or reload under the reader;
    // they come in by themselves when the jobs end.
    async function poll() {
        const j = await fetch(URL_ + '?status=1').then(r => r.json()).catch(() => null);
        if (!$('rsAllModal')) return;
        if (j?.success) {
            const at = j.at || Object.fromEntries(j.symbols.map(s => [s.symbol, s.at]));
            Object.assign(data, { short: j.short, scan: j.scan, real: j.real, in_market: j.in_market });
            made = at;
            fresh = data.symbols.filter(s => (at[s.symbol] || '') !== (s.at || '')).length;
            if (fresh && !j.scan.running && !j.real.running) return load();
            paintBar();
        }
        again();
    }

    function close() { clearTimeout(timer); $('rsAllModal')?.remove(); document.removeEventListener('keydown', onKey); }
    function onKey(e) { if (e.key === 'Escape') close(); }

    function open() {
        close();
        if (!$('rsAllCss')) document.head.insertAdjacentHTML('beforeend', `<style id="rsAllCss">${CSS}</style>`);
        document.body.insertAdjacentHTML('beforeend', `<div id="rsAllModal"><div class="ra-box" role="dialog" aria-modal="true" aria-label="Best settings of every symbol">
<div class="ra-hdr"><div><div class="ra-title" id="raTitle"></div><div class="ra-sub" id="raSub">Loading…</div></div><button class="ra-x" id="raClose" aria-label="Close">✕</button></div>
<div class="ra-bar"><input id="raFind" placeholder="🔍 Symbol" style="width:130px" aria-label="Find a symbol">
<select id="raKind" aria-label="Which results"><option value="all">All results</option><option value="real">Real prices only</option><option value="est">Estimates only</option></select>
<label title="How many of each symbol's best settings to list, tick and search">Rows per symbol <select id="raPer">${[5, 10, 15, 20].map(n => `<option${n === per ? ' selected' : ''}>${n}</option>`).join('')}</select></label>
<label>Sort by <select id="raSort">${Object.entries(SORTS).map(([k, v]) => `<option value="${k}">${v[0]}</option>`).join('')}</select></label>
<label>Min trades <input id="raMin" type="number" min="0" step="10" value="0" style="width:70px"></label>
${window.BtSlipBox('raSlip')}
<span style="flex:1"></span><button id="raScan" title="Estimates from the saved candles of every symbol: no ICICI request, about a minute a symbol. Symbols with real prices, and those scanned in the last 7 days, are skipped; Shift-click scans all again.">▶ Scan all symbols</button>
<button id="raReal" title="Runs Find Best Params on one symbol after another, best estimates first, at any hour, until ICICI's own daily limit or Stop.">💰 Get real prices</button>
<button id="raAgain" class="rf-btn rf-idle" style="display:none" title="For the symbols that have only their best 5 saved: searches them again for up to 20 rows, real prices and estimates together. Estimates are scanned outside 09:14 to 15:45 only. Stop with the two buttons beside it. This button goes away when none is left.">Recalculate</button>
<div class="ra-job"><span id="raJob"></span> <button id="raNew" class="rf-btn rf-idle" style="display:none"></button></div></div><div class="ra-body" id="raBody">
<div id="raBook"><div class="ra-sec">📊 The ticked rows together <button id="raOpt" title="Searches every profitable row the list below shows (search box and filters apply, ticks do not) for the best sets, with at most ONE row of each symbol, and ticks the best all-round one">⚡ Optimize</button><button id="raFold"></button><button id="raJump">↓ Go to the list</button><small id="raBookInfo">Loading…</small></div>
<div id="raOptNote" role="status" style="padding-bottom:6px"></div><div id="raOptBox"></div>
<div id="raBookIn"><div class="bc-cap" id="raCap" style="display:none"></div><div id="raReport"></div></div></div>
<div class="ra-list" id="raList"><div class="ra-none">Loading…</div></div></div></div></div>`);
        document.addEventListener('keydown', onKey);
        $('raClose').onclick = close;
        $('raNew').onclick = () => load();
        $('rsAllModal').onclick = e => { if (e.target.id === 'rsAllModal') close(); };
        ['raFind', 'raMin'].forEach(id => { $(id).oninput = () => { paint(); redraw(); }; });
        $('raKind').onchange = () => { paint(); redraw(); };
        $('raSort').onchange = paint;
        $('raPer').onchange = e => {                       // another list: every row ticked again, the ⚡ sets go
            per = +e.target.value;
            on = first = opt = null; off.clear();
            paintOpt();
            $('raBookInfo').textContent = 'Loading…';
            load();
        };
        window.BtSlipWire($('raSlip'), redraw);
        drawn = '';
        opened.clear();
        report = window.BtCombinedReport({ box: $('raReport'), rows: () => book, groups: () => groups.slice(), maxLines: 10, csvName: 'renko_all_symbols.csv',
            meta: () => `${groups.length} row${groups.length === 1 ? '' : 's'}`, empty: () => 'No trades: tick rows in the list below.' });
        $('raOpt').onclick = optimize;
        $('raOptBox').onclick = e => { const b = e.target.closest('[data-set]'); if (b) { const [p, i] = b.dataset.set.split(','); tickSet(opt.sets[p][i]); } };
        say(optBusy);
        paintOpt();
        $('raFold').onclick = () => { folded = !folded; bookBar(); if (!folded) { drawn = ''; redraw(); } };
        $('raJump').onclick = () => $('raList').scrollIntoView({ block: 'start' });
        $('raList').onchange = onTick;
        bookBar();
        $('raScan').onclick = e => load({ action: data?.scan.running ? 'stop_scan' : 'scan', again: e.shiftKey });
        $('raAgain').onclick = () => {
            if (data.in_market && data.short.real && data.short.est) window.showNotification(`Real prices start now. Press it again after 15:45 for the ${data.short.est} estimated symbols`, 'info');
            load({ action: 'recalc' });
        };
        $('raReal').onclick = () => load({ action: data?.real.running ? 'stop_real' : 'real' });
        $('raBody').onclick = e => {
            if (e.target.closest('#raToggle')) { toggle(blocks.map((_, i) => i), !anyOpen()); return; }
            const line = e.target.closest('tr.ra-sym');
            if (line) {
                if (e.target.closest('td').cellIndex === 0) return;         // the tick box's cell
                const i = +line.parentNode.dataset.b, focus = e.target.closest('.ra-tog');
                toggle([i], !opened.has(blocks[i].s.symbol));
                if (focus) $('raList').querySelector(`tbody[data-b="${i}"] .ra-tog`).focus();
                return;
            }
            const b = e.target.closest('.ra-use[data-i]');
            if (!b) return;
            const [s, r] = shown[+b.dataset.i];
            close();
            window.RsApplyRow({ ...r, est: !s.real }, { symbol: s.symbol, start: s.start, end: s.end, lots: s.lots, ...s.base });
        };
        load();
    }

    document.addEventListener('DOMContentLoaded', () => {
        const b = $('rsAllBtn'), sel = $('strategySelect');
        if (!b) return;
        b.onclick = open;
        const show = () => { b.style.display = sel && sel.value === 'renko_supertrend' ? '' : 'none'; };
        sel?.addEventListener('change', show);
        show();
    });
})();
