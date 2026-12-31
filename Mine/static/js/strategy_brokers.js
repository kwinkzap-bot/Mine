/* strategy_brokers.js — which broker accounts each live Simple Trader-chassis strategy trades at
   (service/strategy_brokers.py, /api/algo/strategy-brokers). Since 2026-12-08 the brokers decide paper or
   live: a strategy with no broker trades paper; with one or more it buys at exactly those accounts. A change
   applies from the strategy's next entry, and an open position is still sold where it was bought.

   window.StratBrokers.open(pf)            🧾 Brokers: one table, tabs down and accounts across, lots in the cell
                                           (/algo header). `pf` = one tab's id
                                           ('ar1'): one row per account, each change applies to ALL its strategies
   window.StratBrokers.deploy(rows, title) 🚀 Deploy: a ⚡ Optimize set → one broker (backtest_combined.js)
   window.StratBrokers.chips(el, n, done)  the broker chips on a strategy's own /algo tab (algo_stbb.js)
   window.StratBrokers.card(el, c)         the same card for a tab with its own accounts (algo_overnight.js, algo_scalp.js) */
'use strict';
(function () {
    const API = '/api/algo/strategy-brokers';
    const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
    const inr = v => (v < 0 ? '−₹' : '₹') + Math.abs(Math.round(v || 0)).toLocaleString('en-IN');
    const pnlCls = v => v > 0 ? 'sbk-pos' : v < 0 ? 'sbk-neg' : '';

    // ONE copy of the overview for the whole page (2026-12-09): the tab bar's ₹, the strategy list's ₹, the set bar
    // and the Brokers dialogs all read it, so they never show different figures. A read in flight is shared, a read
    // that hangs is abandoned after 8 s (so no poller stalls on it), and every fresh copy is pushed to `listen`ers.
    // The open sub-tab's 5 s status poll also patches its own strategy's `today` in (patchToday), so the open
    // trade's ₹ moves everywhere at the Today card's pace, not at the slowest poller's.
    // A read that began before a change was saved holds the old state: `gen` counts the changes, and such a read is made again.
    let cache = null, cacheAt = 0, inflight = null, gen = 0;
    const listeners = [];
    const notify = () => listeners.forEach(fn => { try { fn(cache); } catch (e) { /* display only */ } });
    async function load(fresh, maxAge) {
        if (!fresh && cache && Date.now() - cacheAt < (maxAge || 30000)) return cache;
        if (inflight) return inflight;
        const ctl = typeof AbortController !== 'undefined' ? new AbortController() : null;
        const kill = ctl && setTimeout(() => ctl.abort(), 8000);
        const mine = gen, read = fetch(API, { cache: 'no-store', signal: ctl && ctl.signal }).then(r => r.json()).then(d => {
            if (!d.success) throw new Error(d.error || 'could not load the brokers');
            if (mine !== gen) return load(true);
            cache = d; cacheAt = Date.now();
            notify();
            return d;
        }).finally(() => { clearTimeout(kill); if (inflight === read) inflight = null; });
        inflight = read;
        return read;
    }
    // service/strategy_brokers._today, read off a status payload's state.day: per account ₹ (booked, else open MTM).
    function todayOf(day) {
        const acc = {};
        const now = new Date(Date.now() + 330 * 60000).toISOString().slice(0, 10);   // IST date
        if (!day || String(day.date || '').slice(0, 10) !== now) return acc;
        (day.trades || []).forEach(t => Object.entries(t.legs || {}).forEach(([k, leg]) => {
            const a = acc[k] || (acc[k] = { pnl: 0, trades: 0, open: false });
            if (leg.entry == null || !(leg.qty || leg.lots)) return;
            a.trades += 1;
            a.pnl += +(leg.pnl != null ? leg.pnl : leg.mtm) || 0;
            a.open = a.open || !!leg.open;
        }));
        return acc;
    }
    function patchToday(n, day) {
        if (!cache || !cache.strategies) return;
        const s = cache.strategies.find(x => x.n === n);
        if (!s) return;
        const t = todayOf(day);
        if (JSON.stringify(t) === JSON.stringify(s.today || {})) return;
        s.today = t;
        notify();
    }
    const listen = fn => { listeners.push(fn); if (cache) fn(cache); };
    async function post(action, body) {
        const d = await fetch(API + '/' + action, {
            method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
        }).then(r => r.json());
        if (!d.success) throw new Error(d.error || 'not saved');
        cache = null; inflight = null; gen++;
        return d;
    }
    // A clicked button keeps the focus, and a redraw skips a part that has it (so a box being typed in is left alone): let it go.
    const letGo = e => { const b = e.target.closest('button'); if (b) b.blur(); };
    const usable = d => d.brokers.filter(b => b.eligible);
    const brokerName = (d, i) => (d.brokers.find(b => b.instance === i) || {}).name || 'Broker ' + i;
    const openNote = (d, ns, i) => {
        const open = (ns || []).filter(n => ((d.strategies.find(s => s.n === n) || {}).today || {})[String(i)]?.open);
        return open.length ? `\n\nOPEN POSITION at this broker on ${open.length} of them — it is still managed and sold there until flat.` : '';
    };

    function overlay(narrow) {
        const el = document.createElement('div');
        el.className = 'sbk-overlay';
        el.innerHTML = `<div class="sbk-box${narrow ? ' sbk-narrow' : ''}"></div>`;
        const close = () => { el.remove(); document.removeEventListener('keydown', key, true); };
        // Escape closes this dialog only, not the Combined popup it was opened from (capture: before that one's listener).
        const key = e => { if (e.key === 'Escape') { e.stopPropagation(); close(); } };
        el.addEventListener('click', e => { if (e.target === el) close(); });
        document.addEventListener('keydown', key, true);
        document.body.appendChild(el);
        return { el, box: el.firstElementChild, close };
    }
    const hdr = (title, sub) => `<div class="sbk-hdr"><div><div class="sbk-title">${title}</div>
        <div class="sbk-sub">${sub}</div></div><button type="button" class="sbk-x" data-x title="Close">✕</button></div>`;

    // ── 🧾 Brokers ──────────────────────────────────────────────────────────────────────────────
    // Every /algo tab (Simple Trader, 🏆 All-round #1, ⭐ Best score #1) is ONE broker set since 2026-12-08: one pair of
    // flags on the server (BROKER_<i>_SIMPLE|AR1|BS1_*), so a broker is added to, re-sized on or removed from all of its
    // strategies at once (openSet; in the all-strategies view it is one line, one ✕, one + Add option).
    const pfGroups = d => {
        const g = {};
        d.strategies.forEach(s => { const id = s.set || s.portfolio; if (!id) return;
            (g[id] = g[id] || { id, title: s.set_title || s.group, list: [] }).list.push(s); });
        return Object.values(g);
    };
    const setAt = (set, i) => set.list.filter(s => s.brokers.some(x => x.instance === i));
    const setLots = (set, i) => {
        const ls = [...new Set(setAt(set, i).map(s => (s.brokers.find(x => x.instance === i) || {}).lots || 0))];
        return ls.length === 1 ? ls[0] : null;           // null = mixed
    };
    const todayAt = (list, key) => list.reduce((a, s) => {
        const t = (s.today || {})[String(key)];
        return t ? { pnl: a.pnl + (t.pnl || 0), trades: a.trades + (t.trades || 0), open: a.open + (t.open ? 1 : 0) } : a;
    }, { pnl: 0, trades: 0, open: 0 });

    // One table (2026-12-10): tabs down, accounts across, lots in the cell. Every strategy belongs to a tab's broker set,
    // so a cell IS the pair of flags BROKER_<i>_<KEY>_ACTIVE / _LOTS.
    async function open(pf) {
        if (typeof pf === 'string' && pf) return openSet(pf);
        const o = overlay(false);
        let adding = '', busy = false;                       // adding = 'set:instance' whose "+" is open
        const strat = k => `${k} strateg${k === 1 ? 'y' : 'ies'}`;
        const isLive = st => st.list.some(s => s.mode === 'live');
        const switchOf = st => (st.list[0] && st.list[0].switch) || 'live';
        const paint = async (fresh) => {
            let d;
            try { d = await load(fresh); } catch (e) { o.box.innerHTML = hdr('🧾 Brokers', '') + `<div class="sbk-body">${esc(e.message)}</div>`; return; }
            const sets = pfGroups(d);
            // An account these strategies cannot trade at is a column only while a flag on it is left to remove.
            const accts = d.brokers.filter(b => b.eligible || sets.some(st => setAt(st, b.instance).length));
            const usableAt = b => b.eligible && b.active;
            const cell = (st, b) => {
                const i = b.instance, at = setAt(st, i), t = todayAt(st.list, i), off = usableAt(b) ? '' : ' sbk-off', id = `${st.id}:${i}`;
                const day = t.trades ? `<small class="${pnlCls(t.pnl)}" title="Today at ${esc(b.name)}, booked + open">${inr(t.pnl)}${t.open ? ` · ${t.open} open` : ''}</small>` : '';
                if (at.length) {
                    const lots = setLots(st, i), live = usableAt(b) && isLive(st);
                    return `<td class="sbk-c${off}"><span class="sbk-lot${live ? ' live' : ''}" title="${live ? 'Real orders go here' : 'Assigned, but no order goes here now'}">
                        <input type="number" min="1" max="${d.max_lots}" value="${lots || ''}" placeholder="?" data-lots="${esc(id)}"
                               aria-label="Lots each, ${esc(st.title)} at ${esc(b.name)}" title="Lots for EACH of the ${at.length} strategies">
                        ${lots === 1 ? 'lot' : 'lots'}<button type="button" data-rm="${esc(id)}" aria-label="Remove ${esc(b.name)} from ${esc(st.title)}" title="Remove ${esc(b.name)} from ${esc(st.title)}">✕</button></span>${day}</td>`;
                }
                if (adding === id) return `<td class="sbk-c"><span class="sbk-lot sbk-lot-new"><input type="number" min="1" max="${d.max_lots}" value="1" data-newlots
                        aria-label="Lots each" title="Lots for EACH of the ${st.list.length} strategies"> lots</span>
                    <small><button type="button" class="sbk-btn sbk-btn-primary" data-add="${esc(id)}">Add</button>
                        <button type="button" class="sbk-btn" data-cancel>Cancel</button></small></td>`;
                return `<td class="sbk-c${off}"><button type="button" class="sbk-plus" data-plus="${esc(id)}" ${usableAt(b) ? '' : 'disabled'}
                    aria-label="Add ${esc(b.name)} to ${esc(st.title)}" title="${usableAt(b) ? `Add ${esc(b.name)} to ${esc(st.title)}` : 'This account is switched off in Settings'}">+</button>${day}</td>`;
            };
            const today = st => {
                // Live and paper ₹ are never added together.
                const keys = new Set(st.list.flatMap(s => Object.keys(s.today || {})).filter(k => k !== 'paper'));
                const live = [...keys].reduce((a, k) => { const t = todayAt(st.list, k); return { pnl: a.pnl + t.pnl, trades: a.trades + t.trades }; }, { pnl: 0, trades: 0 });
                const paper = todayAt(st.list, 'paper');
                const fig = (t, what) => `<span class="${pnlCls(t.pnl)}"><b>${inr(t.pnl)}</b> <em>${what}</em></span>`;
                return [live.trades && fig(live, 'live'), paper.trades && fig(paper, 'paper')].filter(Boolean).join('<br>') || '<span class="sbk-sub">no trades</span>';
            };
            const row = st => {
                const live = isLive(st), stopped = st.list.filter(s => !s.enabled).length;
                const any = accts.some(b => setAt(st, b.instance).length);
                const why = live ? '' : !any ? 'no account' : switchOf(st) === 'paper' ? 'switched to Paper' : 'account is off';
                return `<tr><th scope="row">${esc(st.title)}<small>${strat(st.list.length)}${stopped ? ` · <span class="sbk-amber" title="They take no entries until ▶ Start all on the tab">${stopped === st.list.length ? 'all' : stopped} stopped</span>` : ''}</small></th>
                    <td class="sbk-c"><span class="sbk-pill ${live ? 'sbk-pill-live' : 'sbk-pill-none'}">${live ? 'LIVE' : 'PAPER'}</span>${why ? `<small>${why}</small>` : ''}</td>
                    ${accts.map(b => cell(st, b)).join('')}<td class="sbk-r">${today(st)}</td></tr>`;
            };
            const nLive = d.strategies.filter(s => s.mode === 'live').length;
            const stale = accts.filter(b => !usableAt(b) && sets.some(st => setAt(st, b.instance).length));
            o.box.innerHTML = hdr('🧾 Brokers', `${strat(nLive)} live · ${d.strategies.length - nLive} on paper`).replace('<button type="button" class="sbk-x"',
                    '<button type="button" class="sbk-btn sbk-refresh rf-btn" data-refresh title="Refresh" aria-label="Refresh"></button><button type="button" class="sbk-x"')
                + `<div class="sbk-tblwrap"><table class="sbk-tbl"><thead><tr><th scope="col">Tab</th><th scope="col">Mode</th>${accts.map(b =>
                    `<th scope="col" class="${usableAt(b) ? '' : 'sbk-off'}">${esc(b.name)}<small>${esc(b.type)} · B${b.instance}${!b.eligible ? ' · cannot trade' : b.active ? '' : ' · off'}</small></th>`).join('')}<th scope="col" class="sbk-r">Today</th></tr></thead>
                  <tbody>${sets.map(row).join('')}</tbody></table></div>
                  <div class="sbk-foot">${stale.length ? `<div class="sbk-warn">⚠ ${stale.map(b => esc(b.name)).join(', ')} cannot take orders (${stale.every(b => b.eligible) ? 'switched off' : 'switched off, or not zerodha / fyers'}), so nothing assigned there trades.</div>` : ''}
                    <span class="sbk-key live"></span>Real orders <span class="sbk-key"></span>Assigned, tab on paper. Lots are for each strategy of the tab.
                    Changes apply from the next entry; an open position is still sold where it was bought.</div>`;
            if (adding) { const f = o.box.querySelector('[data-newlots]'); if (f) { f.focus(); f.select(); } }
        };
        const pick = async id => {
            const at = id.lastIndexOf(':'), i = +id.slice(at + 1), d = await load();
            return { d, i, st: pfGroups(d).find(x => x.id === id.slice(0, at)) };
        };
        const save = async (action, body) => {
            if (busy) return;
            busy = true;
            try { await post(action, body); adding = ''; } catch (err) { alert(err.message); }
            busy = false;
            return paint(true);
        };
        const add = async id => {
            const lots = +o.box.querySelector('[data-newlots]').value, { d, i, st } = await pick(id), ns = st.list.map(s => s.n);
            const paper = switchOf(st) === 'paper';
            if (!confirm(`Add ${brokerName(d, i)} to ${st.title}: all ${ns.length} strategies, ${lots} lot(s) each?\n\n${paper
                ? 'The tab is switched to Paper, so no order goes out until you switch it to Live.'
                : 'LIVE: from each one’s next entry, real orders go out there.'}`)) return;
            return save('assign', { specs: ns, instance: i, lots });
        };
        o.box.addEventListener('click', async e => {
            const t = e.target, hit = k => t.closest(`[data-${k}]`);
            if (hit('x')) return o.close();
            if (hit('refresh')) return rfSpin(hit('refresh'), paint(true));
            if (hit('cancel')) { adding = ''; return paint(false); }
            if (hit('plus')) { adding = hit('plus').dataset.plus; return paint(false); }
            if (hit('add')) return add(hit('add').dataset.add);
            if (hit('rm')) {
                const { d, i, st } = await pick(hit('rm').dataset.rm), ns = setAt(st, i).map(s => s.n);
                const left = d.brokers.filter(b => b.instance !== i && b.eligible && b.active && setAt(st, b.instance).length);
                const then = left.length && switchOf(st) === 'live' ? `trade at ${left.map(b => b.name).join(', ')} only` : 'trade on PAPER';
                if (!confirm(`Remove ${brokerName(d, i)} from ${st.title} (all ${ns.length} strategies)?\n\nFrom their next entry they ${then}.` + openNote(d, ns, i))) return;
                return save('remove', { specs: ns, instance: i });
            }
        });
        o.box.addEventListener('keydown', e => {
            if (e.target.dataset.newlots !== undefined && e.key === 'Enter') { e.preventDefault(); add(adding); }
        });
        o.box.addEventListener('change', async e => {
            const id = e.target.dataset.lots, lots = +e.target.value;
            if (!id) return;
            const { i, st } = await pick(id);
            return save('assign', { specs: setAt(st, i).map(s => s.n), instance: i, lots });
        });
        o.box.innerHTML = hdr('🧾 Brokers', 'Loading…');
        paint(true);
    }

    // ── 🧾 Brokers of a portfolio tab: the whole set at once ──────────────────────────────────────────
    // One row per account. Add = every strategy of the tab trades there at those lots; the lots box re-sizes all of them;
    // Remove takes the account off all of them. No per-strategy lists: the tab is one book.
    async function openSet(pf) {
        const o = overlay(false);
        o.box.classList.add('sbk-set');
        const paint = async (fresh) => {
            let d;
            try { d = await load(fresh); } catch (e) { o.box.innerHTML = hdr('🧾 Brokers', '') + `<div class="sbk-body">${esc(e.message)}</div>`; return; }
            const st = pfGroups(d).find(x => x.id === pf);
            if (!st) { o.box.innerHTML = hdr('🧾 Brokers', '') + '<div class="sbk-body">This tab has no strategies.</div>'; return; }
            const N = st.list.length, accts = d.brokers.filter(b => b.eligible);
            const on = accts.filter(b => b.active && setAt(st, b.instance).length);
            const paperT = todayAt(st.list, 'paper');
            const status = on.length
                ? `<span class="sbk-pill sbk-pill-live">● LIVE</span><span>Real orders at <b>${on.map(b => esc(b.name)).join('</b>, <b>')}</b></span>`
                : `<span class="sbk-pill sbk-pill-paper">● PAPER</span><span>No broker — all ${N} strategies trade on paper.</span>`;
            const row = b => {
                const at = setAt(st, b.instance), lots = setLots(st, b.instance), t = todayAt(at, b.instance);
                const full = at.length === N, some = at.length && !full;
                const state = !b.active ? `<span class="sbk-pill sbk-pill-off">Switched off</span>`
                    : full ? `<span class="sbk-pill sbk-pill-live">Live · all ${N}</span>`
                    : some ? `<span class="sbk-pill sbk-pill-part">Live · ${at.length} of ${N}</span>`
                    : `<span class="sbk-pill sbk-pill-none">Not used</span>`;
                const act = !b.active ? `<span class="sbk-sub">Turn it on in Settings (BROKER_${b.instance}_ACTIVE) to use it</span>`
                    : at.length
                        ? `${some ? `<button type="button" class="sbk-btn sbk-btn-primary" data-setadd="${b.instance}">Add to the other ${N - at.length}</button>` : ''}
                           <button type="button" class="sbk-btn sbk-btn-danger" data-setrm="${b.instance}">Remove</button>`
                        : `<button type="button" class="sbk-btn sbk-btn-primary" data-setadd="${b.instance}">▶ Trade all ${N} here</button>`;
                return `<div class="sbk-set-row${b.active ? '' : ' sbk-off'}${at.length ? ' sbk-set-on' : ''}">
                    <div class="sbk-set-name"><b>${esc(b.name)}</b><div class="sbk-sub">${esc(b.type)} · Broker ${b.instance}</div></div>
                    <div>${state}</div>
                    <label class="sbk-set-lots" title="Lots for EACH of the ${N} strategies">Lots each
                        <input type="number" min="1" max="${d.max_lots}" value="${at.length ? (lots || '') : 1}" placeholder="mixed" data-setlots="${b.instance}" ${b.active ? '' : 'disabled'}></label>
                    <div class="sbk-set-pnl">${at.length ? `<span class="${pnlCls(t.pnl)}">${inr(t.pnl)}</span><div class="sbk-sub">${t.trades} trade${t.trades === 1 ? '' : 's'} today${t.open ? ` · <b>${t.open} open</b>` : ''}</div>` : ''}</div>
                    <div class="sbk-set-act">${act}</div></div>`;
            };
            const stopped = st.list.filter(s => !s.enabled).length;
            o.box.innerHTML = hdr(`🧾 Brokers — ${esc(st.title)}`, `One setting for all ${N} strategies of this tab. Changes apply from each strategy’s next entry, no restart; an open position is still sold where it was bought.`)
                + `<div class="sbk-body">
                    <div class="sbk-set-status">${status}
                        <span class="sbk-set-paper" title="Today on paper across the tab">Paper today <b class="${pnlCls(paperT.pnl)}">${inr(paperT.pnl)}</b></span>
                        <button type="button" class="sbk-btn rf-btn" data-refresh title="Refresh" aria-label="Refresh"></button></div>
                    ${stopped ? `<div class="sbk-warn">⚠ ${stopped} of the ${N} strategies are STOPPED on their sub-tab — they take no entries until ▶ Start.</div>` : ''}
                    <div class="sbk-set-list">${accts.map(row).join('') || '<div class="sbk-warn">No zerodha / fyers account is configured.</div>'}</div>
                    <div class="sbk-sub" style="margin-top:10px">Only zerodha / fyers accounts can trade these. Remove every account to go back to paper.</div></div>`;
        };
        o.box.addEventListener('click', async e => {
            const t = e.target;
            if (t.closest('[data-x]')) return o.close();
            if (t.closest('[data-refresh]')) return rfSpin(t.closest('[data-refresh]'), paint(true));
            const add = t.closest('[data-setadd]'), rm = t.closest('[data-setrm]');
            if (!add && !rm) return;
            const d = await load(), st = pfGroups(d).find(x => x.id === pf);
            if (add) {
                const i = +add.dataset.setadd, lots = +o.box.querySelector(`[data-setlots="${i}"]`).value || 1;
                const ns = st.list.map(s => s.n), fresh = ns.length - setAt(st, i).length;
                if (!confirm(`Trade ${st.title} LIVE at ${brokerName(d, i)}?\n\nAll ${ns.length} strategies, ${lots} lot(s) each${fresh < ns.length ? ` (${fresh} added, the rest re-sized)` : ''}. From each one's next entry, real orders go out there.`)) return;
                try { await post('assign', { specs: ns, instance: i, lots }); } catch (err) { alert(err.message); }
            } else {
                const i = +rm.dataset.setrm, ns = setAt(st, i).map(s => s.n);
                if (!confirm(`Remove ${brokerName(d, i)} from ${st.title} (${ns.length} strategies)?\n\nFrom their next entry they trade ${d.brokers.some(b => b.instance !== i && b.active && setAt(st, b.instance).length) ? 'at the other account(s) only' : 'PAPER'}.` + openNote(d, ns, i))) return;
                try { await post('remove', { specs: ns, instance: i }); } catch (err) { alert(err.message); }
            }
            paint(true);
        });
        o.box.addEventListener('change', async e => {
            const t = e.target;
            if (!t.dataset.setlots) return;
            const i = +t.dataset.setlots, d = await load(), st = pfGroups(d).find(x => x.id === pf), ns = setAt(st, i).map(s => s.n);
            if (!ns.length) return;                 // not used yet: the box is the size for ▶ Trade all
            try { await post('assign', { specs: ns, instance: i, lots: +t.value }); } catch (err) { alert(err.message); }
            paint(true);
        });
        o.box.innerHTML = hdr('🧾 Brokers', 'Loading…');
        paint(true);
    }

    // ── 🚀 Deploy a ⚡ Optimize set to one broker ──────────────────────────────────────────────────
    async function deploy(rows, title) {
        const o = overlay(true);
        o.box.innerHTML = hdr('🚀 Deploy', 'Loading…');
        o.box.addEventListener('click', e => { if (e.target.closest('[data-x]')) o.close(); });
        let d, res;
        try { [d, res] = await Promise.all([load(true), post('resolve', { rows })]); }
        catch (e) { o.box.innerHTML = hdr('🚀 Deploy', '') + `<div class="sbk-body">${esc(e.message)}</div>`; return; }
        const bs = usable(d);
        const info = n => d.strategies.find(s => s.n === n) || {};
        // Where it goes: the strategies' own tabs, or a portfolio tab holding copies (🏆 All-round #1) — the one
        // that covers more of the set is picked first.
        const own = { id: '', title: 'their own tabs', found: res.found, missing: res.missing };
        const targets = [own, ...(res.portfolios || [])];
        let tgt = targets.reduce((a, t) => t.found.length > a.found.length ? t : a, own);
        const pick = targets.length > 1 ? `<div class="sbk-row">Deploy to ${targets.map((t, k) => `<label title="${t.id ? 'The copies on this tab: their own books and brokers; the original tabs are not touched' : 'The tabs each strategy already runs on (Simple Trader, ST Touch Break …)'}">
                <input type="radio" name="sbkTgt" value="${k}" data-tgt ${t === tgt ? 'checked' : ''}> ${esc(t.id ? t.title + ' tab' : 'their own tabs')} (${t.found.length})</label>`).join(' ')}</div>` : '';
        const paint = () => {
            res = tgt;
            o.box.innerHTML = hdr('🚀 Deploy — ' + esc(title || 'this set'),
                    `${rows.length} row${rows.length === 1 ? '' : 's'}: ${res.found.length} run on ${tgt.id ? esc(tgt.title) : '/algo'}, ${res.missing.length} not there`)
                + `<div class="sbk-body">${pick.replace(/ checked/g, '').replace(`value="${targets.indexOf(tgt)}"`, `value="${targets.indexOf(tgt)}" checked`)}
                  ${res.found.length ? `<div>Will trade at the broker you pick (each strategy's other brokers are kept):</div>
                    <ol class="sbk-found">${res.found.map(f => { const s = info(f.n);
                        return `<li>${esc(f.label)} ${s.brokers && s.brokers.length ? `<span class="sbk-sub">— now at ${s.brokers.map(b => esc(b.name)).join(', ')}</span>` : '<span class="sbk-sub">— now paper</span>'}</li>`; }).join('')}</ol>` : ''}
                  ${res.missing.length ? `<div class="sbk-warn">⚠ ${res.missing.length} row${res.missing.length === 1 ? ' has' : 's have'} no live strategy ${tgt.id ? 'on the ' + esc(tgt.title) + ' tab' : 'on /algo (backtest-only)'} and cannot be deployed${tgt.id ? '' : ' — they need a live tab first'}:
                    <br>${res.missing.map(esc).join(' · ')}</div>` : ''}
                  ${res.found.length && bs.length ? `
                  <div class="sbk-row"><label>Broker <select data-b>${bs.map(b => `<option value="${b.instance}">${esc(b.name)} (${esc(b.type)} · ${b.instance})${b.active ? '' : ' — switched off'}</option>`).join('')}</select></label>
                    <label>Lots each <input type="number" min="1" max="${d.max_lots}" value="1" data-l></label></div>
                  <div class="sbk-sub">A broker is common to a whole /algo tab: every strategy of ${tgt.id ? 'the ' + esc(tgt.title) + ' tab' : 'each tab above'} trades there, not only these.</div>
                  <div class="sbk-row"><button type="button" class="sbk-btn sbk-btn-primary" data-go>🚀 Deploy ${res.found.length} strateg${res.found.length === 1 ? 'y' : 'ies'} LIVE</button>
                    <button type="button" class="sbk-btn" data-x>Cancel</button></div>` : !bs.length ? '<div class="sbk-warn">No zerodha / fyers account is configured.</div>' : ''}
                  <div class="sbk-sub">Live from each strategy's next entry, no restart. ✕ a broker in 🧾 Brokers on /algo to go back to paper.</div></div>`;
        };
        paint();
        o.box.addEventListener('change', e => { if (e.target.dataset.tgt !== undefined) { tgt = targets[+e.target.value]; paint(); } });
        o.box.addEventListener('click', async e => {
            if (!e.target.closest('[data-go]')) return;
            const i = +o.box.querySelector('[data-b]').value, lots = +o.box.querySelector('[data-l]').value;
            const ns = res.found.map(f => f.n);
            const tabs = [...new Set(ns.map(n => info(n).set_title || info(n).group))];
            if (!confirm(`Trade the whole ${tabs.join(' and ')} tab${tabs.length === 1 ? '' : 's'} LIVE at ${brokerName(d, i)}, ${lots} lot(s) each?\n\nA broker is common to a tab: every one of its strategies, not only these ${ns.length}, sends real orders there from its next entry.`)) return;
            try {
                const r = await post('assign', { specs: ns, instance: i, lots });
                o.box.querySelector('.sbk-body').innerHTML = `<div>✅ ${r.assigned.length} strateg${r.assigned.length === 1 ? 'y' : 'ies'} now live at <b>${esc(r.broker.name)}</b>, ${r.lots} lot(s) each${r.removed.length ? `; removed from ${r.removed.length} other${r.removed.length === 1 ? '' : 's'}` : ''}.</div>
                    ${r.still_open.length ? `<div class="sbk-warn">${r.still_open.length} removed strateg${r.still_open.length === 1 ? 'y has' : 'ies have'} an open position there — still managed until flat.</div>` : ''}
                    <div class="sbk-row"><a class="sbk-btn" href="/algo">Open /algo ↗</a><button type="button" class="sbk-btn" data-x>Close</button></div>`;
            } catch (err) { alert(err.message); }
        });
    }

    // ── the Brokers popup's card ────────────────────────────────────────────────────────────────────
    // One look for every /algo tab: the chassis tabs draw it through chips(), Overnight Momentum and 1-Min Scalping, which keep
    // their own accounts, through card(). c = { live, head, sub, what, rows, free, each, maxLots, addNote, fullNote, editLots }.
    function cardHtml(c) {
        const each = c.each ? ' each' : '';
        const row = a => `<div class="sbk-bk-acct${a.bad ? ' bad' : ''}" title="${esc(a.title || '')}">
                <span class="sbk-bk-av">${esc((a.type || a.name || '?').slice(0, 2))}</span>
                <span class="sbk-bk-name"><b>${esc(a.name)}</b><span>${esc(a.type || '')} · slot ${a.instance}${a.note ? ' · ' + esc(a.note) : ''}</span></span>
                ${c.editLots ? `<label class="sbk-bk-lots" title="Lots for EACH strategy. Type a number to change it"><input type="number" min="1" max="${c.maxLots}" value="${a.lots || ''}" data-cardlots="${a.instance}" aria-label="Lots each at ${esc(a.name)}"> ${a.lots === 1 ? 'lot' : 'lots'}${each}</label>`
                    : `<span class="sbk-bk-lots">${a.lots ? a.lots + ' lot' + (a.lots === 1 ? '' : 's') + each : 'no lots'}</span>`}
                <span class="sbk-bk-pnl ${pnlCls(a.pnl)}" title="Today at this broker${a.open ? ` · ${a.open} open` : ''}">${a.trades || a.open ? inr(a.pnl) : '—'}</span>
                <button type="button" class="sbk-bk-rm" data-chiprm="${a.instance}" title="Remove from ${esc(c.what)}">✕</button></div>`;
        return `<div class="sbk-bk">
            <div class="sbk-bk-mode${c.live ? ' live' : ''}"><span class="sbk-bk-dot"></span>
              <div><b>${esc(c.head)}</b>
              <span class="sbk-sub">${esc(c.sub)}</span></div></div>
            ${c.rows.length ? `<div class="sbk-bk-list">${c.rows.map(row).join('')}</div>` : ''}
            ${c.free.length ? `<div class="sbk-bk-add"><div class="sbk-bk-add-h">Add a broker</div>
              <div class="sbk-bk-add-row"><select data-chipadd aria-label="Account"><option value="">Choose an account…</option>${c.free.map(b =>
                `<option value="${b.instance}"${b.disabled ? ' disabled' : ''}>${esc(b.name)} (${esc(b.type)} · slot ${b.instance})${b.note ? ' — ' + esc(b.note) : ''}</option>`).join('')}</select>
                <label>Lots${each} <input type="number" min="1" max="${c.maxLots}" value="1" data-chiplots></label>
                <button type="button" class="sbk-bk-go" data-chipgo>Add</button></div>
              <span class="sbk-sub">${esc(c.addNote)}</span></div>`
              : `<span class="sbk-sub">${esc(c.fullNote)}</span>`}
</div>`;
    }
    // The same card for a tab with its own accounts. Redrawn on each status poll, but never under a box in use, and an account
    // picked but not yet added stays picked. c.onAdd(instance, lots) · c.onRemove(instance) · c.onLots(instance, lots).
    function card(el, c) {
        const at = document.activeElement;
        if (el.contains(at) && /^(INPUT|SELECT)$/.test(at.tagName)) return;
        const pick = el.querySelector('[data-chipadd]'), was = pick && pick.value ? [pick.value, el.querySelector('[data-chiplots]').value] : null;
        el.innerHTML = cardHtml({ ...c, editLots: true, each: true });
        const sel = el.querySelector('[data-chipadd]');
        if (was && sel && c.free.some(b => String(b.instance) === was[0])) { sel.value = was[0]; el.querySelector('[data-chiplots]').value = was[1]; }
        el.onclick = e => {
            const rm = e.target.closest('[data-chiprm]');
            if (rm) return c.onRemove(+rm.dataset.chiprm);
            if (e.target.closest('[data-chipgo]') && +sel.value) c.onAdd(+sel.value, +el.querySelector('[data-chiplots]').value);
        };
        el.onchange = e => {
            const box = e.target.closest('[data-cardlots]');
            if (box) { box.blur(); c.onLots(+box.dataset.cardlots, +box.value); }
        };
    }

    // ── chips on a strategy's own tab ───────────────────────────────────────────────────────────────
    // `accounts` = the tab's /status accounts (active flagged slots). Rendered on each 5 s status poll, so it
    // leaves the control alone while it has focus.
    async function chips(el, n, accounts, done) {
        if (!el || el.contains(document.activeElement)) return;
        let d;
        try { d = await load(false); } catch (e) { d = { brokers: [], strategies: [], max_lots: 27 }; }
        if (el.contains(document.activeElement)) return;
        // A strategy has no brokers of its own: the chips are its TAB's set, and adding or removing one applies to every
        // strategy of it.
        const me = (d.strategies || []).find(s => s.n === n), st = me && (me.set || me.portfolio) ? pfGroups(d).find(x => x.id === (me.set || me.portfolio)) : null;
        const ns = st ? st.list.map(s => s.n) : [n];
        const what = st ? `all ${ns.length} strategies of ${st.title}` : 'this strategy';
        const on = new Set((accounts || []).map(a => a.instance));
        const free = usable(d).filter(b => !on.has(b.instance));
        // The tab's Live / Paper switch comes first: on Paper no order goes out, whatever is added (31 Dec: this read LIVE).
        const paper = !!(me && me.switch === 'paper'), acc = accounts || [], live = paper ? [] : acc.filter(a => a.stoppable && a.lots);
        const bk = el.closest('.agx-main') && el.closest('.agx-main').querySelector('[data-agx-bk]');
        if (bk) { bk.textContent = live.length ? `🧾 Brokers · ${live.length} LIVE` : '🧾 Brokers · Paper'; bk.classList.toggle('agx-bk-live', !!live.length); }
        const row = a => {
            const at = st ? setAt(st, a.instance) : [], t = todayAt(st ? at : (d.strategies || []).filter(s => s.n === n), a.instance);
            return { ...a, bad: !(a.stoppable && a.lots), title: a.stoppable ? '' : a.type + ' cannot trade this — remove it',
                     note: st && at.length < ns.length ? `on ${at.length} of ${ns.length}` : '', trades: t.trades, open: t.open, pnl: t.pnl };
        };
        el.innerHTML = cardHtml({ live: live.length, what, rows: acc.map(row), free: free.map(b => ({ ...b, note: b.active ? '' : 'off' })), each: !!st, maxLots: d.max_lots,
            head: live.length ? `LIVE at ${live.length} broker${live.length === 1 ? '' : 's'}` : !acc.length ? 'PAPER — no broker' : paper ? 'PAPER — switch the tab to Live to use the broker' : 'PAPER — no added broker can trade',
            sub: st ? `Common to ${what}: a broker added or removed here applies to every one of them.` : 'Add a broker to trade live there.',
            addNote: paper ? 'Used once the tab is switched to Live, no restart.' : "Live from each strategy's next entry, no restart.", fullNote: 'Every zerodha / fyers account is already on this tab.' });
        el.onclick = async e => {
            letGo(e);
            if (e.target.closest('[data-chipset]')) return openSet(st.id);
            const rm = e.target.closest('[data-chiprm]');
            if (rm) {
                const i = +rm.dataset.chiprm, left = (accounts || []).filter(a => a.instance !== i);
                const rmNs = st ? setAt(st, i).map(s => s.n) : [n];
                if (!confirm(`Remove ${brokerName(d, i)} from ${what}?\n\nFrom ${st ? 'their' : 'its'} next entry ${st ? 'they trade' : 'it trades'} ${left.length && !paper ? 'at ' + left.map(a => a.name).join(', ') + ' only' : 'on PAPER'}. An open position there is still sold there.`)) return;
                try { await post('remove', { specs: rmNs, instance: i }); } catch (err) { alert(err.message); }
                return done && done();
            }
            if (e.target.closest('[data-chipgo]')) {
                const i = +el.querySelector('[data-chipadd]').value, lots = +el.querySelector('[data-chiplots]').value;
                if (!i) return;
                if (!confirm(paper ? `Add ${brokerName(d, i)} to ${what}, ${lots} lot(s)${st ? ' each' : ''}?\n\nThe tab is switched to Paper, so no order goes out until you switch it to Live.`
                    : `Trade ${what} LIVE at ${brokerName(d, i)}, ${lots} lot(s)${st ? ' each' : ''}?\n\nFrom ${st ? 'each one\'s' : 'its'} next entry, real orders go out there.`)) return;
                try { await post('assign', { specs: ns, instance: i, lots }); } catch (err) { alert(err.message); }
                document.activeElement && document.activeElement.blur();
                return done && done();
            }
        };
    }

    // ── 🏆 the set bar on every sub-tab of a portfolio tab ─────────────────────────────────────────────
    // What the whole tab is doing — paper / live and where, how many threads run, today's ₹ — and the tab-wide
    // controls: 🧾 Brokers (openSet), ▶ Start all, ■ Stop all. Re-rendered on the sub-tab's 5 s status poll from a
    // ≤ 10 s old overview; any change here refreshes at once.
    // `actEl` (optional): where ▶ Start all / ■ Stop all go instead of the bar — the strategy header on /algo.
    async function setBar(el, pf, done, actEl) {
        if (!el || el.contains(document.activeElement)) return;
        let d;
        try { d = await load(false, 10000); } catch (e) { el.innerHTML = `<span class="sbk-sub">${esc(e.message)}</span>`; return; }
        const st = pfGroups(d).find(x => x.id === pf);
        if (!st) { el.innerHTML = ''; return; }
        const N = st.list.length, ns = st.list.map(s => s.n);
        const on = d.brokers.filter(b => b.eligible && b.active && setAt(st, b.instance).length);
        const run = st.list.filter(s => s.running).length, enabled = st.list.filter(s => s.enabled).length;
        const paperT = todayAt(st.list, 'paper');
        const liveT = on.reduce((a, b) => { const t = todayAt(setAt(st, b.instance), b.instance); return { pnl: a.pnl + t.pnl, trades: a.trades + t.trades, open: a.open + t.open }; }, { pnl: 0, trades: 0, open: 0 });
        const runPill = run === N ? `<span class="sbk-pill sbk-pill-run">● Running ${run}/${N}</span>`
            : run ? `<span class="sbk-pill sbk-pill-part">● Running ${run}/${N}</span>`
            : enabled ? `<span class="sbk-pill sbk-pill-none" title="Enabled: the threads start 09:00-15:30 on trading days">Idle · ${enabled}/${N} on</span>`
            : `<span class="sbk-pill sbk-pill-off">■ Stopped</span>`;
        const modePill = on.length ? `<span class="sbk-pill sbk-pill-live">● LIVE</span>` : `<span class="sbk-pill sbk-pill-paper">● PAPER</span>`;
        const where = on.length
            ? on.map(b => { const at = setAt(st, b.instance), l = setLots(st, b.instance);
                return `<span class="sbk-setbar-acct"><b>${esc(b.name)}</b> · ${l ? l + ' lot' + (l === 1 ? '' : 's') : 'mixed lots'}${at.length < N ? ` · ${at.length}/${N}` : ''}</span>`; }).join('')
            : `<span class="sbk-sub">No broker — every strategy trades on paper</span>`;
        const act = (goCls, stopCls) => `<button type="button" class="${goCls}" data-sb-start ${run === N ? 'disabled' : ''} title="Enable all ${N} and start their threads (09:00-15:30 on trading days)">▶ Start all</button>
                <button type="button" class="${stopCls}" data-sb-stop ${!enabled && !run ? 'disabled' : ''} title="No new entries on any of the ${N}; an open position is NOT squared off">■ Stop all</button>`;
        el.innerHTML = `<div class="sbk-setbar-main">
              <div class="sbk-setbar-title">${esc(st.title)}<span class="sbk-sub"> · ${N} strategies</span></div>
              ${modePill}${runPill}
              <div class="sbk-setbar-where">${where}</div>
              <div class="sbk-setbar-pnl" title="Today across the tab">
                ${on.length ? `<span>Live <b class="${pnlCls(liveT.pnl)}">${inr(liveT.pnl)}</b>${liveT.open ? ` · ${liveT.open} open` : ''}</span>` : ''}
                <span>Paper <b class="${pnlCls(paperT.pnl)}">${inr(paperT.pnl)}</b> · ${paperT.trades} trade${paperT.trades === 1 ? '' : 's'}</span></div>
              ${actEl ? '' : `<div class="sbk-setbar-act">${act('sbk-btn sbk-btn-go', 'sbk-btn sbk-btn-danger')}</div>`}</div>`;
        // In the header: one Start all | Stop all switch (2026-12-08 night). All enabled = Start filled, none = Stop filled,
        // some = neither (both clickable) with "k/N on" beside it.
        if (actEl && !actEl.contains(document.activeElement)) {
            const allOn = enabled === N, allOff = enabled === 0;
            actEl.innerHTML = `<span class="agx-sw agx-runsw" role="group" aria-label="Start or stop all">
                <button type="button" data-run="start" data-sb-start class="${allOn ? 'on' : ''}" ${allOn ? 'disabled aria-pressed="true"' : ''} title="Enable all ${N} and start their threads (09:00-15:30 on trading days)">▶ Start all</button>
                <button type="button" data-run="stop" data-sb-stop class="${allOff ? 'on' : ''}" ${allOff ? 'disabled aria-pressed="true"' : ''} title="No new entries on any of the ${N}; an open position is NOT squared off">■ Stop all</button></span>${
                allOn || allOff ? '' : `<span class="agx-sw-where">${enabled}/${N} on</span>`}`;
        }
        // The tab's Live / Paper toggle (ALGO_<set>_SWITCH): the brokers stay assigned either way; Paper sends no order.
        const swEl = actEl && actEl.closest('.agx-hdr') && actEl.closest('.agx-hdr').querySelector('[data-agx-sw]');
        if (swEl && !swEl.contains(document.activeElement)) {
            const sw = (st.list[0] && st.list[0].switch) || 'live';
            const at = on.map(b => `${b.name} × ${setLots(st, b.instance) || '?'} lot${setLots(st, b.instance) === 1 ? '' : 's'}`).join(', ');
            swEl.innerHTML = `<span class="agx-sw" role="group" aria-label="Live or paper">
                <button type="button" data-sw="live" class="${sw === 'live' ? 'on live' : ''}" title="Real orders at the brokers in 🧾 Brokers from each strategy's next entry">Live</button>
                <button type="button" data-sw="paper" class="${sw === 'paper' ? 'on' : ''}" title="Paper: no order reaches a broker; the brokers stay assigned">Paper</button></span>
                <span class="agx-sw-where">${on.length ? `Broker${sw === 'live' ? '' : ' (when Live)'}: <b>${esc(at)}</b>` : 'No broker — add one in 🧾 Brokers to go live'}</span>`;
            swEl.onclick = async e => {
                letGo(e);
                const b = e.target.closest('[data-sw]');
                if (!b || b.dataset.sw === sw) return;
                const to = b.dataset.sw;
                const open = st.list.filter(s => Object.entries(s.today || {}).some(([k, t]) => k !== 'paper' && t && t.open)).length;
                const msg = to === 'live'
                    ? (on.length ? `Switch all ${N} strategies of ${st.title} to LIVE?\n\nFrom each one's next entry, real orders go to ${at}.`
                                 : `Switch ${st.title} to Live?\n\nNo broker is assigned, so it still trades on paper until you add one in 🧾 Brokers.`)
                    : `Switch all ${N} strategies of ${st.title} to PAPER?\n\nNo new order reaches a broker; the brokers stay assigned for when you switch back.${open ? `\n\n${open} have an OPEN live position: it is still managed and sold at its broker.` : ''}`;
                if (!confirm(msg)) return;
                try { await post('mode', { specs: ns, mode: to }); } catch (err) { alert(err.message); return done && done(); }
                // saved: show it at once from the overview in hand; the next read confirms it
                st.list.forEach(s => { s.switch = to; s.mode = to === 'live' && (s.brokers || []).some(b => b.usable) ? 'live' : 'paper'; });
                cache = d; cacheAt = Date.now();
                notify();
                await setBar(el, pf, done, actEl);
                return done && done();
            };
        }
        const onAct = async e => {
            letGo(e);
            if (e.target.closest('[data-sb-brokers]')) return openSet(pf);
            const go = e.target.closest('[data-sb-start]'), stop = e.target.closest('[data-sb-stop]');
            if (!go && !stop) return;
            const open = st.list.filter(s => Object.values(s.today || {}).some(t => t && t.open)).length;
            if (go && !confirm(`Start all ${N} strategies of ${st.title}?\n\n${on.length ? 'They trade LIVE at ' + on.map(b => b.name).join(', ') : 'They trade on PAPER (no broker)'} from their next signal.`)) return;
            if (stop && !confirm(`Stop all ${N} strategies of ${st.title}?\n\nNo new entries until ▶ Start all.${open ? `\n\n${open} have an OPEN position: Stop does NOT square it off — close it from the Order Placement strip.` : ''}`)) return;
            (go || stop).disabled = true;
            try { await post(go ? 'start' : 'stop', { specs: ns }); } catch (err) { alert(err.message); }
            cache = null;
            return done ? done() : setBar(el, pf, null, actEl);
        };
        el.onclick = onAct;
        if (actEl) actEl.onclick = onAct;
    }

    window.StratBrokers = { open, deploy, chips, card, setBar, load, listen, patchToday };
})();
