/* 💰 Capital on the /algo tab bar (2026-12-10, the user: "near the Event one button … calculate all the live algo strategy
 * to run how much capital need to run this … display like backtest popup, to list everything").
 *
 * algoCapitalOpen() opens the Combined popup (backtest_combined.js, BtGroupCombined) over every option-buying tab of the page
 * with the strategies that are LIVE now ticked, BACKTESTs them on their live settings and shows the money they need:
 *     ① the most option premium open at one moment + ② the worst fall of the book, after brokerage and slippage = capital needed
 * — the 💰 panel's reading (BtCapitalNeeder), worked out PER BROKER ACCOUNT at that account's lots, because each account
 * must hold its own money. A tab with no account is counted on its own at 1 lot. Tick a tab or a strategy to add or drop it.
 *
 * The tabs are read off the page's own tab bar: every algo of the Option group (data-grp="option"), so a new one is here by
 * itself. One the server has no backtest for is named as missing, never left out in silence.
 *
 * Reads only: GET /api/algo/strategy-brokers (accounts, lots, live / paper) and GET /api/algo/backtest-defs/<tab> (each
 * strategy on the settings its thread reads; `book` = the accounts of an algo outside the Simple Trader broker sets).
 * Each run is 1 lot and kept in this browser (BtCache), so a change of lots or account needs no new run, and the same
 * strategy on two tabs runs once. No order, setting or thread is touched here.
 */
(function () {
    'use strict';
    const esc = (s) => String(s == null ? '' : s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
    const inr = (v) => (v < 0 ? '−₹' : '₹') + Math.abs(Math.round(v)).toLocaleString('en-IN');
    const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;
    const strategies = (n) => plural(n, 'strategy', 'strategies');
    const tone = (v) => v >= 0 ? 'bc-pos' : 'bc-neg';
    let box = null, asking = false, seq = 0;

    // ── What is on the page: tabs → strategies, each with its accounts and lots ─────────────────────
    async function gather() {
        const ov = await window.StratBrokers.load(true), by = new Map(ov.strategies.map(s => [s.n, s]));
        const tabs = [], missing = [];
        await Promise.all(optionTabs().map(async ({ key, set, name }, at) => {
            try {
                const d = await (await fetch('/api/algo/backtest-defs/' + encodeURIComponent(key))).json();
                if (!d.success) throw new Error(d.error || 'could not be read');
                if (!set && !d.book) throw new Error('restart the app to load it');
                tabs.push({ at, key, title: d.title, maxOpen: d.max_open || 0, list: d.rows.map(r => {
                    // only a Simple Trader set's rows are looked up by number: another algo's 1, 2 … are its own
                    if (!set) return { r, accounts: d.book.accounts, live: d.book.live && d.book.accounts.length > 0, stopped: !d.book.enabled };
                    const s = by.get(r.n) || { brokers: [], mode: 'paper', enabled: true };
                    const accounts = s.brokers.filter(b => b.usable && b.lots).map(b => ({ i: b.instance, name: b.name, lots: b.lots }));
                    return { r, accounts, live: s.mode === 'live' && accounts.length > 0, stopped: !s.enabled };
                }) });
            } catch (e) { missing.push({ at, name, why: e.message || String(e) }); }
        }));
        const order = (a, b) => a.at - b.at;
        return { tabs: tabs.sort(order), missing: missing.sort(order) };
    }

    const tabName = (x) => [...x.childNodes].filter(n => n.nodeType === 3).map(n => n.textContent).join('').trim();
    // The Option group's algos: data-tb = "set:<key>" for a Simple Trader broker set, else the algo's own key.
    const optionTabs = () => [...document.querySelectorAll('.agx-tabbar .ag-tab[data-grp="option"]')].map(x => {
        const tb = x.dataset.tb || '';
        return { key: tb.replace(/^set:/, '') || '?', set: tb.startsWith('set:'), name: tabName(x) };
    });

    function make({ tabs, missing }) {
        const P = 'acap' + (++seq);
        const all = [].concat(...tabs.map(t => t.list.map(x => ({ ...x, id: x.r.id, tab: t }))));
        const of = new Map(all.map(x => [x.id, x]));
        tabs.forEach(t => { t.ids = t.list.map(x => x.r.id); });
        const liveIds = all.filter(x => x.live && !x.stopped).map(x => x.id);
        // nothing live: the tabs that have an account, else the first tab
        const first = liveIds.length ? liveIds : (tabs.find(t => t.list.some(x => x.accounts.length)) || tabs[0]).ids;
        const same = (a, b) => a.length === b.length && a.every(id => b.includes(id));

        // ── The figures ────────────────────────────────────────────────────────────────────────────
        const scaled = new WeakMap();       // a strategy's trades → lots + slippage → the same trades booked at those
        function atLots(rows, lots, slip) {
            let m = scaled.get(rows); if (!m) scaled.set(rows, m = new Map());
            const key = lots + '|' + slip;
            if (!m.has(key)) m.set(key, rows.map(r => ({ entry: r.entry, exit: r.exit, prem: r.prem, lots, lotSize: r.lotSize,
                nb: r.gross / r.lots * lots - window.BtBrokerage(lots) - slip })));
            return m.get(key);
        }
        /* A tab with a limit on open trades (Simple Trader: 3) skips the rest: the trades it takes of `ids`, as the report does it. */
        function limited(ids, ctx) {
            const out = new Map();
            tabs.filter(t => t.maxOpen).forEach(t => {
                const all = [].concat(...ids.filter(id => of.get(id).tab === t).map(id => ctx.rows(id).map(r => ({ id, r }))));
                all.sort((a, b) => a.r.entry.localeCompare(b.r.entry) || a.id.localeCompare(b.id));
                let open = [];
                all.forEach(x => {
                    open = open.filter(e => e > x.r.entry);
                    if (!out.has(x.id)) out.set(x.id, []);
                    if (open.length < t.maxOpen) { open.push(x.r.exit); out.get(x.id).push(x.r); }
                });
            });
            return out;
        }
        let memo = new Map();
        /* ids → {accounts: [{name, n, peak, at, dd, cap, net, net3}], peak, dd, cap, net, net3, n}: one book per account, added up. net3 = of
         * the trades entered in the last 3 years. */
        function need(ids, ctx) {
            const slip = window.BtSlip(), key = [slip, ctx.from, ctx.to].join('|') + ids.map(id => id + ':' + ctx.rows(id).length).join(',');
            if (memo.has(key)) return memo.get(key);
            const books = new Map(), few = limited(ids, ctx), w3 = window.BtLast3Years(ctx.from, ctx.to);
            const net3 = (lists) => w3 ? lists.reduce((a, l) => l.reduce((n, e) => { const d = String(e.entry).slice(0, 10); return d >= w3[0] && d <= w3[1] ? n + e.nb : n; }, a), 0) : 0;
            ids.forEach(id => {
                const x = of.get(id), rows = few.get(id) || ctx.rows(id);
                (x.accounts.length ? x.accounts : [{ i: 0, name: 'No account yet', lots: 1 }]).forEach(a => {
                    const b = books.get(a.i) || { i: a.i, name: a.name, n: 0, lists: [] };
                    b.n++; b.lists.push(atLots(rows, a.lots, slip)); books.set(a.i, b);
                });
            });
            const accounts = [...books.values()].sort((a, b) => !a.i - !b.i || a.i - b.i).map(b => {
                const p = window.BtCapitalNeeder(b.lists).parts(b.lists.map((_, i) => i));
                return { name: b.name, i: b.i, n: b.n, peak: p.peak, at: p.at, dd: p.dd, cap: p.peak + p.dd, net: p.net, net3: net3(b.lists) };
            });
            const sum = (k) => accounts.reduce((a, x) => a + x[k], 0);
            const out = { accounts, peak: sum('peak'), dd: sum('dd'), cap: sum('cap'), net: sum('net'), net3: sum('net3'), n: ids.length };
            if (memo.size > 600) memo = new Map();
            memo.set(key, out);
            return out;
        }
        const yearly = (f, from, to) => window.BtYearReturn(f.net, f.cap, from, to);
        // Return a year over the last 3 years, on the same capital: 🧪 Backtest's card of that name (BtLast3YearsCard).
        const last3 = (f, from, to) => { const w = window.BtLast3Years(from, to), y = w && window.BtYearReturn(f.net3, f.cap, w[0], w[1]); return y && { ...y, from: w[0], to: w[1] }; };
        // Profit a year · last 3 yrs · Return a year · last 3 yrs
        const yearCells = (f, from, to, asked) => {
            const y = yearly(f, from, to), y3 = last3(f, from, to), since = asked && from > asked ? `Over its own years: its option data starts ${from}` : '';
            const why3 = y3 ? `Trades bought from ${y3.from} to ${y3.to}, on the same capital` : 'No date of the range falls in the last 3 years';
            const cell = (v, text, title) => `<td class="r${v == null ? '' : ' ' + tone(v)}"${title ? ` title="${title}"` : ''}>${v == null ? '—' : text(v)}</td>`;
            const pct = (v) => `${(v * 100).toFixed(0)} %`;
            return cell(y && y.perYear, inr, since) + cell(y3 && y3.perYear, inr, why3) + cell(y && y.x, pct, '') + cell(y3 && y3.x, pct, why3);
        };

        // ── The panel ──────────────────────────────────────────────────────────────────────────────
        let sort = 'cap', desc = true, how = false, ticked = first.slice();
        const where = (x) => x.accounts.length ? x.accounts.map(a => `${esc(a.name)} × ${a.lots}`).join(', ') : '<span class="acap-dim">none · 1 lot</span>';
        const pill = (t) => {
            const live = t.list.filter(x => x.live && !x.stopped).length;
            if (live) return `<span class="acap-pill live">LIVE${live < t.list.length ? ` ${live} of ${t.list.length}` : ''}</span>`;
            return `<span class="acap-pill">${t.list.some(x => x.live) ? 'STOPPED' : 'PAPER'}</span>`;
        };
        const tabWhere = (t) => {       // one account and lot size for the whole tab (the usual case) reads as one line
            const w = [...new Set(t.list.map(where))];
            return w.length === 1 ? w[0] : 'mixed';
        };
        const others = () => {          // the algos this popup cannot count, read off the tab bar
            const b = [...document.querySelectorAll('.agx-tabbar .ag-tab[data-grp="stock"], .agx-tabbar .ag-tab[data-grp="selling"]')];
            const live = b.filter(x => x.querySelector('.agx-dot.live')).map(tabName);
            const so = document.querySelector('.agx-tabbar .ag-tab[data-grp="sopt"]');
            return (missing.length ? `<div class="bc-warn"><b>Missing from these figures:</b> ${missing.map(m => `${esc(m.name)} (${esc(m.why)})`).join(', ')}. The real need is higher if it trades real money.</div>` : '')
                + (so ? '<div class="acap-note"><b>Stock Option:</b> not counted here. Each set shows its own capital under 📋 Strategies on its tab.</div>' : '')
                + (!b.length ? '' : `<div class="acap-note"><b>Not counted:</b> ${esc(b.map(tabName).join(', '))}. They trade shares or futures, or sell options, so they need share value or margin instead of option premium.`
                + (live.length ? ` <b>Live now, so keep money aside for: ${esc(live.join(', '))}.</b>` : '') + '</div>');
        };

        function head(ctx) {
            const on = all.filter(x => ctx.on(x.id)).map(x => x.id);
            if (!on.length) return '<div class="acap-hero"><div class="acap-main"><div class="acap-l">Capital needed</div><div class="acap-v">—</div><div class="acap-s">Tick a tab below.</div></div></div>';
            const st = (s) => on.filter(id => ctx.status(id) === s), done = st('done'), failed = st('error');
            const f = done.length ? need(done, ctx) : null, left = on.length - done.length - failed.length;
            const label = same(on, liveIds) ? `Capital needed for what is live now` : `Capital needed for the ${strategies(on.length)} ticked`;
            const bad = done.filter(ctx.unpriced);
            const accts = f ? f.accounts : [];
            const sub = left ? (ctx.running ? `Calculating: ${done.length + failed.length} of ${on.length} done${f ? ', this is the figure so far' : ''}` : `${strategies(left)} not calculated for these dates. Press ▶ Calculate.`)
                : accts.length === 1 ? `${strategies(done.length)} ${accts[0].i ? 'at ' + esc(accts[0].name) : 'with no account yet, 1 lot each'}`
                : `${strategies(done.length)}, added up over ${accts.filter(a => a.i).length > 1 ? `${accts.filter(a => a.i).length} accounts` : 'one account'}${accts.some(a => !a.i) ? ' and the tabs with no account' : ''}: each needs its own money`;
            const y = f && yearly(f, ctx.from, ctx.to), y3 = f && last3(f, ctx.from, ctx.to);
            const tile = (l, v, s, cls = '') => `<div class="acap-tile"><div class="acap-l">${l}</div><div class="acap-tv ${cls}">${v}</div><div class="acap-s">${s}</div></div>`;
            return `<div class="acap-hero${left ? ' busy' : ''}">
                <div class="acap-main"><div class="acap-l">${label}</div><div class="acap-v">${f ? inr(f.cap) : ctx.running ? '<i class="bc-spin"></i>' : '—'}</div><div class="acap-s">${sub}</div></div>
                ${f ? `<div class="acap-eq">
                    ${tile('① Premium open at once', inr(f.peak), accts.length === 1 && accts[0].at ? 'most at one moment, ' + esc(String(accts[0].at).replace('T', ' ').slice(0, 16)) : 'most at one moment')}
                    <span class="acap-op">+</span>
                    ${tile('② Drawdown buffer', inr(f.dd), 'worst fall in the backtest')}
                    <span class="acap-op acap-gap"></span>
                    ${y ? tile('Profit a year', inr(y.perYear), `${(y.x * 100).toFixed(0)} % of the capital, in the backtest`, tone(y.perYear)) : ''}
                    ${y3 ? tile('Last 3 years, a year', inr(y3.perYear), `${(y3.x * 100).toFixed(0)} % of the capital, since ${y3.from}`, tone(y3.perYear)) : ''}</div>` : ''}
              </div>
              ${failed.length ? `<div class="bc-warn">${strategies(failed.length)} failed and ${failed.length === 1 ? 'is' : 'are'} not in this figure, so the real need is higher: ${[...new Set(failed.map(ctx.msg))].map(m =>
                  `${esc(failed.filter(id => ctx.msg(id) === m).map(id => of.get(id).r.name).join(', '))} (${esc(m || 'no reason given')})`).join('; ')}</div>` : ''}
              ${bad.length ? `<div class="bc-warn">${strategies(bad.length)} ran without option prices, so the premium is missing and the figure is too low. Log in to ICICI and press Recalculate.</div>` : ''}
              ${accts.length > 1 ? `<div class="bc-scroll"><table class="bc-tbl acap-tbl"><thead><tr><th>Account</th><th class="r">Strategies</th><th class="r">① Premium at once</th><th class="r">② Drawdown</th><th class="r">Capital needed</th><th class="r">Profit a year</th><th class="r">Profit a year · last 3 yrs</th><th class="r">Return a year</th><th class="r">Return a year · last 3 yrs</th></tr></thead>
                <tbody>${accts.map(a => `<tr><td><b>${esc(a.name)}</b>${a.i ? '' : ' <span class="acap-dim">1 lot each</span>'}</td><td class="r">${a.n}</td><td class="r">${inr(a.peak)}</td><td class="r">${inr(a.dd)}</td><td class="r"><b>${inr(a.cap)}</b></td>${yearCells(a, ctx.from, ctx.to)}</tr>`).join('')}</tbody></table></div>` : ''}`;
        }

        function tabTable(ctx) {
            const row = (t) => {
                const on = t.ids.filter(ctx.on).length, done = t.ids.filter(id => ctx.status(id) === 'done');
                const over = done.length + t.ids.filter(id => ctx.status(id) === 'error').length;
                const failed = over - done.length;
                const going = ctx.running && on && over < t.ids.length;
                const cells = over === t.ids.length && done.length ? (() => { const f = need(done, ctx);
                    return `<td class="r">${inr(f.peak)}</td><td class="r">${inr(f.dd)}</td><td class="r"><b>${inr(f.cap)}</b></td>${yearCells(f, ctx.from, ctx.to)}`; })()
                    : `<td colspan="7" class="r">${going ? `<span class="acap-dim">${over} of ${t.ids.length} done</span>` : `<button type="button" class="acap-go" data-go="${t.key}">Calculate</button>`}</td>`;
                return `<tr class="${on ? 'on' : ''}"><td><label><input type="checkbox" data-tab="${t.key}"${on === t.ids.length ? ' checked' : ''}${on && on < t.ids.length ? ' data-mixed="1"' : ''}> <b>${esc(t.title)}</b></label> ${pill(t)}</td>
                    <td>${tabWhere(t)}</td><td class="r">${on && on < t.ids.length ? `${on} of ` : ''}${t.ids.length}${t.maxOpen ? ` <span class="acap-dim" title="This tab never holds more trades than this together; the rest are left out of its figures">max ${t.maxOpen} open</span>` : ''}${failed ? ` <span class="bc-neg" title="Not in this row's figures">(${failed} failed)</span>` : ''}</td>${cells}</tr>`;
            };
            const on = all.filter(x => ctx.on(x.id)).map(x => x.id);
            const btn = (k, label, ids, title) => `<button type="button" class="bc-pick${same(on, ids) ? ' on' : ''}" data-pick="${k}" title="${title}">${label}</button>`;
            return `<div class="acap-h"><h4>By tab <small>each tab's capital if it ran alone</small></h4><span>
                ${liveIds.length ? btn('live', `Live now · ${liveIds.length}`, liveIds, 'Tick only the strategies sending real orders now') : ''}${btn('all', `Every tab · ${all.length}`, all.map(x => x.id), 'Tick every strategy. The first time takes several minutes.')}</span></div>
              <div class="bc-scroll"><table class="bc-tbl acap-tbl"><thead><tr><th>Tab</th><th>Account × lots</th><th class="r">Strategies</th><th class="r">① Premium at once</th><th class="r">② Drawdown</th><th class="r">Capital needed</th><th class="r">Profit a year</th><th class="r">Profit a year · last 3 yrs</th><th class="r">Return a year</th><th class="r">Return a year · last 3 yrs</th></tr></thead>
                <tbody>${tabs.map(row).join('')}</tbody></table></div>`;
        }

        const COLS = [['name', 'Strategy'], ['tab', 'Tab'], ['where', 'Account × lots'], ['trades', 'Trades'], ['peak', '① Premium at once'], ['dd', '② Drawdown'],
                      ['cap', 'Capital needed'], ['year', 'Profit a year'], ['year3', 'Profit a year · last 3 yrs'], ['ret', 'Return a year'], ['ret3', 'Return a year · last 3 yrs']];
        function stratTable(ctx) {
            const shown = tabs.filter(t => t.ids.some(ctx.on));
            if (!shown.length) return '';
            const rows = [].concat(...shown.map(t => t.ids)).map(id => {
                const x = of.get(id), status = ctx.status(id), f = status === 'done' ? need([id], ctx) : null;
                const y = f && yearly(f, ctx.since(id), ctx.to), y3 = f && last3(f, ctx.since(id), ctx.to);        // SENSEX options start later: its own years
                return { id, x, status, f, name: x.r.name, tab: x.tab.title, where: where(x), trades: f ? ctx.rows(id).length : null,
                         peak: f && f.peak, dd: f && f.dd, cap: f && f.cap, year: y && y.perYear, year3: y3 && y3.perYear, ret: y && y.x, ret3: y3 && y3.x };
            });
            const text = ['name', 'tab', 'where'].includes(sort);
            rows.sort((a, b) => {           // not calculated yet → last, whichever way it is sorted
                if (!text && (a[sort] == null || b[sort] == null)) return (a[sort] == null) - (b[sort] == null);
                return (text ? String(a[sort]).localeCompare(String(b[sort]), undefined, { numeric: true }) : a[sort] - b[sort]) * (desc ? -1 : 1);
            });
            const wait = { running: 'calculating…', error: 'failed', idle: 'not calculated' };
            return `<div class="acap-h"><h4>Every strategy <small>each one's capital if it ran alone; untick one to see the total without it</small></h4></div>
              <div class="bc-scroll acap-list"><table class="bc-tbl acap-tbl"><thead><tr><th></th>${COLS.map(([k, l], i) =>
                `<th class="bc-sortable${i > 2 ? ' r' : ''}${sort === k ? ' on ' + (desc ? 'desc' : 'asc') : ''}" data-sort="${k}">${l}<em></em></th>`).join('')}</tr></thead>
                <tbody>${rows.map(r => `<tr class="${ctx.on(r.id) ? 'on' : 'off'}"><td><input type="checkbox" data-one="${r.id}"${ctx.on(r.id) ? ' checked' : ''} aria-label="Count ${esc(r.name)}"></td>
                  <td title="${esc(r.x.r.about)}">${esc(r.name)}${r.x.stopped ? ' <span class="acap-pill">STOPPED</span>' : ''}</td><td>${esc(r.tab)}</td><td>${r.where}</td>
                  ${r.f ? `<td class="r">${r.trades.toLocaleString('en-IN')}</td><td class="r">${inr(r.peak)}</td><td class="r">${inr(r.dd)}</td><td class="r"><b>${inr(r.cap)}</b></td>${yearCells(r.f, ctx.since(r.id), ctx.to, ctx.from)}`
                    : `<td colspan="8" class="r acap-dim" title="${esc(ctx.msg(r.id))}">${wait[r.status] || ''}</td>`}</tr>`).join('')}</tbody></table></div>`;
        }

        const why = () => `<details class="acap-how"${how ? ' open' : ''}><summary>How this is worked out</summary><ul>
            <li><b>① Premium open at once:</b> a bought option is paid in full. The backtest replays every trade of the ticked strategies at your lots, and ① is the most money tied up in open options at any one moment.</li>
            <li><b>② Drawdown buffer:</b> the worst fall of that account's result from its best point, after brokerage and the slippage in the box above (as in 🧪 Backtest). After a losing run like that, the account must still be able to pay for ①.</li>
            <li><b>Last 3 yrs:</b> Profit a year counts the trades bought in the last 3 years, and Return a year divides that by the same capital. A strategy whose option prices start later is read from its own first day; a tab or an account always over the full 3 years.</li>
            <li><b>Tabs do not simply add up:</b> strategies at the same account share money when their trades do not overlap, so the total is usually less than the sum of the rows.</li>
            <li><b>It is the past, not a promise:</b> a future losing run can be deeper than ②, so keep some money above this figure.</li></ul></details>`;

        function draw(el, ctx) {
            if (!el.dataset.wired) wire(el);
            const list = el.querySelector('.acap-list'), top = list ? list.scrollTop : 0;
            el.innerHTML = head(ctx) + tabTable(ctx) + others() + stratTable(ctx) + why() + '<div class="acap-h"><h4>The trades behind these figures</h4></div>';
            el.querySelectorAll('input[data-mixed]').forEach(i => { i.indeterminate = true; });
            const now = el.querySelector('.acap-list'); if (now) now.scrollTop = top;
        }
        const tick = (ids) => { ticked = all.map(x => x.id).filter(id => ids.includes(id)); b.popup.openOn(ticked); };      // runs what is missing
        function wire(el) {
            el.dataset.wired = '1';
            el.addEventListener('change', (e) => {
                const k = e.target.dataset.tab, one = e.target.dataset.one;
                const ids = k ? tabs.find(t => t.key === k).ids : one ? [one] : null;
                if (ids) tick(e.target.checked ? ticked.concat(ids) : ticked.filter(id => !ids.includes(id)));
            });
            el.addEventListener('click', (e) => {
                const go = e.target.closest('[data-go]'), pick = e.target.closest('[data-pick]'), th = e.target.closest('[data-sort]');
                if (go) tick(ticked.concat(tabs.find(t => t.key === go.dataset.go).ids));
                else if (pick) tick(pick.dataset.pick === 'live' ? liveIds : all.map(x => x.id));
                else if (th) {
                    const k = th.dataset.sort;
                    desc = k === sort ? !desc : !['name', 'tab', 'where'].includes(k);
                    sort = k; if (lastCtx) draw(el, lastCtx);
                }
            });
            el.addEventListener('toggle', (e) => { if (e.target.classList.contains('acap-how')) how = e.target.open; }, true);
        }
        let lastCtx = null;

        const b = { ticked: () => ticked };
        b.popup = window.BtGroupCombined({
            prefix: P, selected: first, title: '💰 Capital needed', basis: 'net', from: '2020-01-01',
            subtitle: 'Every option-buying strategy on this page, BACKTESTed on its live settings and booked at the lots its accounts trade.',
            defs: all.map(x => ({ ...window.algoBacktestDef(x.r), name: `${x.r.name} · ${x.tab.title}`, group: x.tab.title,
                sizes: x.accounts.length ? x.accounts.map(a => a.lots) : [1] })),
            lazy: true, loading: true, cache: true, twins: true, deploy: false, hide: ['Best', 'CapBtn', 'Rbi', 'Basis'],
            runLabel: '▶ Calculate', runTitle: 'Work out the ticked strategies on these dates. What is already calculated is read back.',
            csvName: 'algo_capital_trades.csv', top: (el, ctx) => { lastCtx = ctx; draw(el, ctx); },
        });
        return b;
    }

    window.algoCapitalOpen = async function () {
        if (asking) return;
        asking = true;
        const btn = document.getElementById('acapOpenBtn'), label = btn && btn.innerHTML;
        if (btn) { btn.disabled = true; btn.innerHTML = '<i class="bc-spin"></i> Loading…'; }
        try {
            const got = await gather();
            if (!got.tabs.length) throw new Error(got.missing.length ? got.missing[0].why : 'no option-buying strategy is on this page');
            // a changed setting, account or lot size, or a new day, starts it afresh (finished runs come back from the cache)
            const sig = new Date().toDateString() + JSON.stringify(got);
            if (!box || box.sig !== sig) {
                if (box) box.popup.remove();
                box = Object.assign(make(got), { sig });
            }
        } catch (e) {
            window.showNotification?.(`Capital could not open: ${e.message || e}`, 'error');
            return;
        } finally {
            asking = false;
            if (btn) { btn.disabled = false; btn.innerHTML = label; }
        }
        box.popup.openOn(box.ticked());
    };
})();
