/* strategy_brokers.js — which broker accounts each live Simple Trader-chassis strategy trades at
   (service/strategy_brokers.py, /api/algo/strategy-brokers). Since 2026-12-08 the brokers decide paper or
   live: a strategy with no broker trades paper; with one or more it buys at exactly those accounts. A change
   applies from the strategy's next entry, and an open position is still sold where it was bought.

   window.StratBrokers.open()              🧾 Brokers: one card per account + a Paper card (/algo header)
   window.StratBrokers.deploy(rows, title) 🚀 Deploy: a ⚡ Optimize set → one broker (backtest_combined.js)
   window.StratBrokers.chips(el, n, done)  the broker chips on a strategy's own /algo tab (algo_stbb.js)       */
'use strict';
(function () {
    const API = '/api/algo/strategy-brokers';
    const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
    const inr = v => (v < 0 ? '−₹' : '₹') + Math.abs(Math.round(v || 0)).toLocaleString('en-IN');
    const pnlCls = v => v > 0 ? 'sbk-pos' : v < 0 ? 'sbk-neg' : '';

    let cache = null, cacheAt = 0;
    async function load(fresh) {
        if (!fresh && cache && Date.now() - cacheAt < 30000) return cache;
        const d = await fetch(API).then(r => r.json());
        if (!d.success) throw new Error(d.error || 'could not load the brokers');
        cache = d; cacheAt = Date.now();
        return d;
    }
    async function post(action, body) {
        const d = await fetch(API + '/' + action, {
            method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
        }).then(r => r.json());
        if (!d.success) throw new Error(d.error || 'not saved');
        cache = null;
        return d;
    }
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
        const close = () => { el.remove(); document.removeEventListener('keydown', key); };
        const key = e => { if (e.key === 'Escape') close(); };
        el.addEventListener('click', e => { if (e.target === el) close(); });
        document.addEventListener('keydown', key);
        document.body.appendChild(el);
        return { el, box: el.firstElementChild, close };
    }
    const hdr = (title, sub) => `<div class="sbk-hdr"><div><div class="sbk-title">${title}</div>
        <div class="sbk-sub">${sub}</div></div><button type="button" class="sbk-x" data-x title="Close">✕</button></div>`;

    // ── 🧾 Brokers ──────────────────────────────────────────────────────────────────────────────
    async function open() {
        const o = overlay(false);
        let q = '';
        const paint = async (fresh) => {
            let d;
            try { d = await load(fresh); } catch (e) { o.box.innerHTML = hdr('🧾 Brokers', '') + `<div class="sbk-body">${esc(e.message)}</div>`; return; }
            const match = s => !q || (s.label + ' ' + s.group + ' ' + s.symbol).toLowerCase().includes(q);
            const opts = (skip) => {
                const groups = {};
                d.strategies.filter(s => !skip.has(s.n)).forEach(s => (groups[s.group] = groups[s.group] || []).push(s));
                return Object.entries(groups).map(([g, ss]) => `<optgroup label="${esc(g)}">${ss.map(s =>
                    `<option value="${s.n}">${esc(s.label)}${s.mode === 'live' ? ' · live' : ''}</option>`).join('')}</optgroup>`).join('');
            };
            const card = b => {
                const mine = d.strategies.filter(s => s.brokers.some(x => x.instance === b.instance));
                const pnl = mine.reduce((t, s) => t + ((s.today || {})[String(b.instance)]?.pnl || 0), 0);
                const shown = mine.filter(match);
                return `<div class="sbk-card${b.active ? '' : ' sbk-off'}">
                  <div class="sbk-card-h">${esc(b.name)} <small>${esc(b.type)} · Broker ${b.instance}${b.active ? '' : ' · switched OFF (BROKER_' + b.instance + '_ACTIVE) — its strategies trade paper'}</small>
                    <span class="sbk-pnl ${pnlCls(pnl)}" title="Today, booked + open, across its strategies">${mine.length ? inr(pnl) : ''}</span></div>
                  <div class="sbk-sub" style="margin-bottom:6px">${mine.length} strateg${mine.length === 1 ? 'y' : 'ies'} live here</div>
                  <ul class="sbk-list">${shown.map(s => {
                      const a = s.brokers.find(x => x.instance === b.instance), t = (s.today || {})[String(b.instance)];
                      return `<li><span class="sbk-name" title="${esc(s.label)}">${esc(s.label)}</span>
                        ${t && t.open ? '<span class="sbk-tag sbk-tag-open">OPEN</span>' : ''}
                        ${t && t.trades ? `<span class="${pnlCls(t.pnl)}">${inr(t.pnl)}</span>` : ''}
                        <input type="number" min="1" max="${d.max_lots}" value="${a.lots || ''}" placeholder="lots" title="Lots at ${esc(b.name)}"
                               data-lots="${s.n}" data-i="${b.instance}" style="width:52px">
                        <button type="button" class="sbk-btn-x" data-rm="${s.n}" data-i="${b.instance}" title="Remove ${esc(b.name)} from this strategy">✕</button></li>`;
                  }).join('') || '<li><span class="sbk-name sbk-sub">None — add a strategy below</span></li>'}</ul>
                  <div class="sbk-add"><select data-addsel="${b.instance}"><option value="">+ Add a strategy…</option>${opts(new Set(mine.map(s => s.n)))}</select>
                    <input type="number" min="1" max="${d.max_lots}" value="1" data-addlots="${b.instance}" title="Lots">
                    <button type="button" class="sbk-btn sbk-btn-primary" data-add="${b.instance}">Add</button></div></div>`;
            };
            const paper = d.strategies.filter(s => s.mode === 'paper');
            const paperPnl = paper.reduce((t, s) => t + ((s.today || {}).paper?.pnl || 0), 0);
            const stale = d.strategies.flatMap(s => s.brokers.filter(x => !x.usable).map(x => `${s.label} → ${x.name} (${x.type}${d.brokers.find(b => b.instance === x.instance)?.active === false ? ', switched off' : ''})`));
            const stopped = d.strategies.filter(s => s.mode === 'live' && !s.enabled);
            o.box.innerHTML = hdr('🧾 Brokers — which account runs which strategy',
                    'No broker = paper. One or more = live at exactly those accounts, each at its own lots. Changes apply from each strategy’s next entry, without a restart; an open position is still sold where it was bought.')
                + `<div class="sbk-body"><div class="sbk-filter"><input type="search" placeholder="Filter strategies…" value="${esc(q)}" data-q style="flex:1;min-width:160px">
                    <button type="button" class="sbk-btn" data-refresh>↻ Refresh</button></div>
                  ${stopped.length ? `<div class="sbk-warn">⚠ Assigned to a broker but STOPPED on its tab (no entries until ▶ Start): ${stopped.map(s => esc(s.label)).join(' · ')}</div>` : ''}
                  ${stale.length ? `<div class="sbk-warn">⚠ Flags that cannot trade (not zerodha / fyers, or the account is switched off) — remove them: ${stale.map(esc).join(' · ')}</div>` : ''}
                  <div class="sbk-grid">${usable(d).map(card).join('')}
                    <div class="sbk-card sbk-paper"><div class="sbk-card-h">📝 Paper <small>no broker assigned</small>
                      <span class="sbk-pnl ${pnlCls(paperPnl)}" title="Today's paper P&L">${inr(paperPnl)}</span></div>
                      <div class="sbk-sub" style="margin-bottom:6px">${paper.length} strateg${paper.length === 1 ? 'y' : 'ies'}</div>
                      <ul class="sbk-list">${paper.filter(match).map(s => {
                          const t = (s.today || {}).paper;
                          return `<li><span class="sbk-name" title="${esc(s.label)}">${esc(s.label)}</span>${t && t.open ? '<span class="sbk-tag sbk-tag-open">OPEN</span>' : ''}
                            ${t && t.trades ? `<span class="${pnlCls(t.pnl)}">${inr(t.pnl)}</span>` : ''}${s.enabled ? '' : '<span class="sbk-sub">stopped</span>'}</li>`;
                      }).join('')}</ul></div></div></div>`;
        };
        o.box.addEventListener('click', async e => {
            const t = e.target;
            if (t.closest('[data-x]')) return o.close();
            if (t.closest('[data-refresh]')) return paint(true);
            const rm = t.closest('[data-rm]');
            if (rm) {
                const n = +rm.dataset.rm, i = +rm.dataset.i, d = await load();
                const s = d.strategies.find(x => x.n === n), left = s.brokers.filter(x => x.instance !== i && x.usable);
                if (!confirm(`Remove ${brokerName(d, i)} from ${s.label}?\n\nFrom its next entry it ${left.length ? 'trades at ' + left.map(x => x.name).join(', ') + ' only' : 'trades PAPER (no broker left)'}.` + openNote(d, [n], i))) return;
                try { await post('remove', { specs: [n], instance: i }); } catch (err) { alert(err.message); }
                return paint(true);
            }
            const add = t.closest('[data-add]');
            if (add) {
                const i = +add.dataset.add, n = +o.box.querySelector(`[data-addsel="${i}"]`).value;
                const lots = +o.box.querySelector(`[data-addlots="${i}"]`).value;
                if (!n) return;
                const d = await load(), s = d.strategies.find(x => x.n === n);
                if (!confirm(`Trade ${s.label} LIVE at ${brokerName(d, i)}, ${lots} lot(s)?\n\nFrom its next entry its ${s.symbol} options are bought and sold with real orders there.`)) return;
                try { await post('assign', { specs: [n], instance: i, lots }); } catch (err) { alert(err.message); }
                return paint(true);
            }
        });
        o.box.addEventListener('change', async e => {
            const t = e.target;
            if (t.dataset.lots) {
                try { await post('assign', { specs: [+t.dataset.lots], instance: +t.dataset.i, lots: +t.value }); } catch (err) { alert(err.message); }
                paint(true);
            }
        });
        o.box.addEventListener('input', e => { if (e.target.dataset.q !== undefined) { q = e.target.value.trim().toLowerCase(); paint(false).then(() => {
            const f = o.box.querySelector('[data-q]'); if (f) { f.focus(); f.setSelectionRange(f.value.length, f.value.length); } }); } });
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
        const paint = () => {
            o.box.innerHTML = hdr('🚀 Deploy — ' + esc(title || 'this set'),
                    `${rows.length} row${rows.length === 1 ? '' : 's'}: ${res.found.length} run on /algo, ${res.missing.length} backtest only`)
                + `<div class="sbk-body">
                  ${res.found.length ? `<div>Will trade at the broker you pick (each strategy's other brokers are kept):</div>
                    <ol class="sbk-found">${res.found.map(f => { const s = info(f.n);
                        return `<li>${esc(f.label)} ${s.brokers && s.brokers.length ? `<span class="sbk-sub">— now at ${s.brokers.map(b => esc(b.name)).join(', ')}</span>` : '<span class="sbk-sub">— now paper</span>'}</li>`; }).join('')}</ol>` : ''}
                  ${res.missing.length ? `<div class="sbk-warn">⚠ ${res.missing.length} row${res.missing.length === 1 ? ' has' : 's have'} no live strategy on /algo (backtest-only) and cannot be deployed — they need a live tab first:
                    <br>${res.missing.map(esc).join(' · ')}</div>` : ''}
                  ${res.found.length && bs.length ? `
                  <div class="sbk-row"><label>Broker <select data-b>${bs.map(b => `<option value="${b.instance}">${esc(b.name)} (${esc(b.type)} · ${b.instance})${b.active ? '' : ' — switched off'}</option>`).join('')}</select></label>
                    <label>Lots each <input type="number" min="1" max="${d.max_lots}" value="1" data-l></label></div>
                  <label class="sbk-row" title="Take this broker off every strategy not in this set, so it runs exactly these"><input type="checkbox" data-r> Replace: this broker runs ONLY this set</label>
                  <div class="sbk-row"><button type="button" class="sbk-btn sbk-btn-primary" data-go>🚀 Deploy ${res.found.length} strateg${res.found.length === 1 ? 'y' : 'ies'} LIVE</button>
                    <button type="button" class="sbk-btn" data-x>Cancel</button></div>` : !bs.length ? '<div class="sbk-warn">No zerodha / fyers account is configured.</div>' : ''}
                  <div class="sbk-sub">Live from each strategy's next entry, no restart. ✕ a broker in 🧾 Brokers on /algo to go back to paper.</div></div>`;
        };
        paint();
        o.box.addEventListener('click', async e => {
            if (!e.target.closest('[data-go]')) return;
            const i = +o.box.querySelector('[data-b]').value, lots = +o.box.querySelector('[data-l]').value;
            const replace = o.box.querySelector('[data-r]').checked;
            const ns = res.found.map(f => f.n);
            const drop = replace ? d.strategies.filter(s => !ns.includes(s.n) && s.brokers.some(b => b.instance === i)).map(s => s.n) : [];
            if (!confirm(`Deploy ${ns.length} strateg${ns.length === 1 ? 'y' : 'ies'} LIVE at ${brokerName(d, i)}, ${lots} lot(s) each?\n\nFrom each one's next entry, real orders go out there.`
                + (drop.length ? `\n\nReplace: ${brokerName(d, i)} is also REMOVED from ${drop.length} other strateg${drop.length === 1 ? 'y' : 'ies'}.` + openNote(d, drop, i) : ''))) return;
            try {
                const r = await post('assign', { specs: ns, instance: i, lots, replace });
                o.box.querySelector('.sbk-body').innerHTML = `<div>✅ ${r.assigned.length} strateg${r.assigned.length === 1 ? 'y' : 'ies'} now live at <b>${esc(r.broker.name)}</b>, ${r.lots} lot(s) each${r.removed.length ? `; removed from ${r.removed.length} other${r.removed.length === 1 ? '' : 's'}` : ''}.</div>
                    ${r.still_open.length ? `<div class="sbk-warn">${r.still_open.length} removed strateg${r.still_open.length === 1 ? 'y has' : 'ies have'} an open position there — still managed until flat.</div>` : ''}
                    <div class="sbk-row"><a class="sbk-btn" href="/algo">Open /algo ↗</a><button type="button" class="sbk-btn" data-x>Close</button></div>`;
            } catch (err) { alert(err.message); }
        });
    }

    // ── chips on a strategy's own tab ───────────────────────────────────────────────────────────────
    // `accounts` = the tab's /status accounts (active flagged slots). Rendered on each 5 s status poll, so it
    // leaves the control alone while it has focus.
    async function chips(el, n, accounts, done) {
        if (!el || el.contains(document.activeElement)) return;
        let d;
        try { d = await load(false); } catch (e) { d = { brokers: [], max_lots: 27 }; }
        if (el.contains(document.activeElement)) return;
        const on = new Set((accounts || []).map(a => a.instance));
        const free = usable(d).filter(b => !on.has(b.instance));
        el.innerHTML = `<div class="sbk-chips">${(accounts || []).map(a => `<span class="sbk-chip${a.stoppable && a.lots ? '' : ' sbk-bad'}"
                title="${a.stoppable ? '' : a.type + ' cannot trade this — remove it'}">${esc(a.name)} · ${a.lots ? a.lots + ' lot(s)' : 'no lots'}
                <button type="button" class="sbk-btn-x" data-chiprm="${a.instance}" title="Remove — with no broker left this strategy trades paper">✕</button></span>`).join('')
            || '<span class="sbk-sub">No broker — PAPER. Add one to trade live there.</span>'}
            ${free.length ? `<span class="sbk-chip" style="padding:2px 4px"><select data-chipadd><option value="">+ Broker…</option>${free.map(b =>
                `<option value="${b.instance}">${esc(b.name)} (${esc(b.type)})${b.active ? '' : ' — off'}</option>`).join('')}</select>
                <input type="number" min="1" max="${d.max_lots}" value="1" data-chiplots title="Lots" style="width:44px">
                <button type="button" class="sbk-btn" data-chipgo>Add</button></span>` : ''}</div>`;
        el.onclick = async e => {
            const rm = e.target.closest('[data-chiprm]');
            if (rm) {
                const i = +rm.dataset.chiprm, left = (accounts || []).filter(a => a.instance !== i);
                if (!confirm(`Remove ${brokerName(d, i)} from this strategy?\n\nFrom its next entry it ${left.length ? 'trades at ' + left.map(a => a.name).join(', ') + ' only' : 'trades PAPER'}. An open position there is still sold there.`)) return;
                try { await post('remove', { specs: [n], instance: i }); } catch (err) { alert(err.message); }
                return done && done();
            }
            if (e.target.closest('[data-chipgo]')) {
                const i = +el.querySelector('[data-chipadd]').value, lots = +el.querySelector('[data-chiplots]').value;
                if (!i) return;
                if (!confirm(`Trade this strategy LIVE at ${brokerName(d, i)}, ${lots} lot(s)?\n\nFrom its next entry, real orders go out there.`)) return;
                try { await post('assign', { specs: [n], instance: i, lots }); } catch (err) { alert(err.message); }
                document.activeElement && document.activeElement.blur();
                return done && done();
            }
        };
    }

    window.StratBrokers = { open, deploy, chips };
})();
