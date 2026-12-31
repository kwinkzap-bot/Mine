/* algo_rail.js — /algo, the strategy list beside every Simple Trader-chassis tab (templates/algo_simple.html,
   2026-12-08): search, ‹ › between strategies, and each row's status dot and today's ₹,
   read from the 🧾 Brokers overview (GET /api/algo/strategy-brokers — no route of its own). Also turns the Rule
   card's one-line rule into labelled rows of chips (AgxRule). Display only: nothing here places or changes an order. */
'use strict';

(function () {
    const API = '/api/algo/strategy-brokers';
    const inr = v => (v < 0 ? '−₹' : '+₹') + Math.abs(Math.round(v)).toLocaleString('en-IN');
    const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

    // One search for every panel, so switching strategies keeps what was typed.
    const F = { q: '' };
    const byN = new Map();          // spec n → { run, live, open, today, pnl, trades, enabled }
    let timer = null;

    const shell = el => el && el.closest('.agx-shell');
    const activeShell = () => document.querySelector('.ag-panel.active .agx-shell');

    function apply(sh) {
        if (!sh) return;
        let shown = 0;
        sh.querySelectorAll('.agx-row').forEach(r => {
            const ok = !F.q || (r.textContent + ' ' + r.dataset.sym + ' ' + (r.dataset.fam || '')).toLowerCase().includes(F.q);
            r.hidden = !ok;
            if (ok) shown++;
        });
        // a family header with nothing under it goes too
        sh.querySelectorAll('.agx-fam').forEach(h => {
            let n = h.nextElementSibling, any = false;
            while (n && n.classList.contains('agx-row')) { if (!n.hidden) any = true; n = n.nextElementSibling; }
            h.hidden = !any;
        });
        const none = sh.querySelector('.agx-none');
        if (none) none.hidden = shown > 0;
        const q = sh.querySelector('.agx-search');
        if (q && q.value !== F.q && document.activeElement !== q) q.value = F.q;
    }

    function paint() {
        document.querySelectorAll('.agx-row[data-agx-n]').forEach(r => {
            const s = byN.get(+r.dataset.agxN);
            if (!s) return;
            const dot = r.querySelector('s'), pnl = r.querySelector('u');
            dot.className = 'agx-dot' + (s.live ? ' live' : s.run ? ' run' : s.enabled ? ' idle' : ' off') + (s.open ? ' open' : '');
            dot.title = (s.live ? 'LIVE' : 'Paper') + ' · ' + (s.run ? 'running' : s.enabled ? 'idle' : 'stopped') + (s.open ? ' · IN TRADE' : '');
            pnl.textContent = s.trades ? inr(s.pnl) : '—';
            pnl.className = 'agx-pnl' + (s.trades ? (s.pnl > 0 ? ' pos' : s.pnl < 0 ? ' neg' : '') : '');
            pnl.title = s.trades ? `Today: ${s.trades} trade${s.trades === 1 ? '' : 's'}${s.open ? ', one open' : ''}` : 'No trade today';
        });
        // the list's total at the top: every strategy of the tab, booked + open, all accounts
        document.querySelectorAll('[data-agx-total]').forEach(box => {
            const rows = [...shell(box).querySelectorAll('.agx-row[data-agx-n]')].map(r => byN.get(+r.dataset.agxN)).filter(Boolean);
            const trades = rows.reduce((a, s) => a + s.trades, 0), open = rows.filter(s => s.open).length;
            const pnl = rows.reduce((a, s) => a + s.pnl, 0);
            const b = box.querySelector('b'), lbl = box.querySelector('span');
            b.textContent = trades ? inr(pnl) : '—';
            b.className = trades ? (pnl > 0 ? 'pos' : pnl < 0 ? 'neg' : '') : '';
            lbl.textContent = trades ? `Today · ${trades} trade${trades === 1 ? '' : 's'}${open ? ` · ${open} open` : ''}` : 'Today · no trade yet';
        });
        apply(activeShell());
    }

    // Reads strategy_brokers.js's one shared overview (the tab bar, the set bar and the open sub-tab's 5 s status
    // poll update the same copy), so this list's ₹ always equals theirs; `ingest` runs on every new copy.
    function ingest(d) {
        if (!d || !d.success) return;
        (d.strategies || []).forEach(s => {
            const t = Object.values(s.today || {});
            const trades = t.reduce((a, x) => a + (x.trades || 0), 0);
            byN.set(s.n, {
                run: !!s.running, enabled: !!s.enabled, live: s.mode === 'live',
                open: t.some(x => x && x.open), today: trades > 0, trades,
                pnl: t.reduce((a, x) => a + (x.pnl || 0), 0),
            });
        });
        if (activeShell()) paint();
    }
    if (window.StratBrokers && window.StratBrokers.listen) window.StratBrokers.listen(ingest);

    async function refresh() {
        clearTimeout(timer);
        if (!activeShell()) { timer = null; return; }     // only while a chassis tab is open
        try {
            if (window.StratBrokers && window.StratBrokers.load) await window.StratBrokers.load(false, 9000);
            else ingest(await fetch(API, { cache: 'no-store' }).then(r => r.json()));
        } catch (e) { /* the list keeps its last reading */ }
        timer = setTimeout(refresh, 10000);
    }

    // One strategy's page; 🌙 Overnight Momentum's rows (data-ovn) belong to algo_overnight.js, ⚡ 1-Min Scalping's (data-scp) to algo_scalp.js.
    const show = r => r.dataset.scp ? _scpShow(r.dataset.scp) : r.dataset.ovn ? _ovnShow(r.dataset.ovn) : r.dataset.key && _stbbShowOne(r.dataset.key);
    // Rows carry no onclick of their own (126 panels × up to 37 rows): one listener for every list.
    document.addEventListener('click', e => {
        const r = e.target.closest && e.target.closest('.agx-row');
        if (r) show(r);
    });
    function tagFamilies(sh) {
        if (sh.dataset.fams) return;
        let fam = '';
        sh.querySelectorAll('.agx-fam, .agx-row').forEach(el => {
            if (el.classList.contains('agx-fam')) fam = el.firstElementChild.textContent;
            else { el.dataset.fam = fam; el.title = `${el.querySelector('i').textContent}. ${el.querySelector('b').textContent} (spec ${el.dataset.agxN}, flags ST${el.dataset.agxN}_*)`; }
        });
        sh.dataset.fams = '1';
    }

    function onSwitch() {
        const sh = activeShell();
        if (!sh) { clearTimeout(timer); return; }
        tagFamilies(sh);
        apply(sh);
        const on = sh.querySelector('.agx-row.on');
        if (on && !on.hidden) on.scrollIntoView({ block: 'nearest' });
        if (!timer) refresh(); else paint();
    }

    window.AgxRail = {
        filter(input) { F.q = input.value.trim().toLowerCase(); apply(shell(input)); },
        step(btn, dir) {
            const sh = shell(btn) || document.querySelector('.ag-panel.active .agx-shell');
            const rows = [...sh.querySelectorAll('.agx-row')].filter(r => !r.hidden || r.classList.contains('on'));
            const i = rows.findIndex(r => r.classList.contains('on'));
            const next = i < 0 ? rows[dir > 0 ? 0 : rows.length - 1] : rows[(i + dir + rows.length) % rows.length];   // i < 0 = All strategies
            if (next && next !== rows[i]) show(next);
        },
        refresh,
    };

    // algoSwitch (algo.js) shows a panel; the list follows it.
    const orig = window.algoSwitch;
    if (typeof orig === 'function') {
        window.algoSwitch = function (tab) { const r = orig.apply(this, arguments); try { onSwitch(); } catch (e) { /* display only */ } return r; };
    }
    document.addEventListener('DOMContentLoaded', onSwitch);
    if (document.readyState !== 'loading') setTimeout(onSwitch, 0);
    document.addEventListener('visibilitychange', () => { if (!document.hidden && activeShell()) refresh(); });

    // ── Rule card: the rule's sentence as labelled rows ──────────────────────────────────────────────────
    // algo_stbb.js writes the rule as one line of " · "-joined parts every 5 s; this keeps that text (tooltip) and
    // shows it as Signal / Order / Exit / Limits rows. Only re-drawn when the text changes.
    const LABEL = [
        [/trade\(s\) a day|trades a day|re-enter/i, 'Limits'],
        [/stop|exit|square-off|trail|target|SL-M|backstop|lock|breakeven/i, 'Exit'],
        [/premium|≈|\bCE\b|\bPE\b|buy the|sell the/i, 'Order'],
    ];
    const labelOf = t => (LABEL.find(([re]) => re.test(t)) || [, 'Rule'])[1];
    const chipsOf = t => t.length > 160 ? `<span class="agx-rule-txt">${esc(t)}</span>`
        : t.split(/;\s+|,\s+(?![^()]*\))/).filter(Boolean).map(x => `<span class="agx-tag">${esc(x)}</span>`).join('');

    window.AgxRule = function (el) {
        if (!el) return;
        const raw = el.textContent;
        if (!raw || raw === el.dataset.raw) { if (raw && el.dataset.html) el.innerHTML = el.dataset.html; return; }
        const parts = raw.split(/\s+·\s+/).map(s => s.trim()).filter(Boolean);
        const rows = [];
        parts.forEach((part, i) => {
            if (i === 0 && part.includes('→')) {
                const [sig, rest] = part.split(/\s*→\s*/, 2);
                rows.push(['Signal', sig]);
                const ex = rest.split(/;\s*(?=exit)/i);
                rows.push(['Order', ex[0]]);
                if (ex[1]) rows.push(['Exit', ex[1]]);
                return;
            }
            rows.push([i === 0 ? 'Signal' : labelOf(part), part]);
        });
        // one row per label, always in this order
        const ORDER = ['Signal', 'Rule', 'Order', 'Exit', 'Limits'];
        const merged = ORDER.map(k => [k, rows.filter(r => r[0] === k).map(r => r[1])]).filter(([, vs]) => vs.length);
        const html = merged.map(([k, vs]) => `<div class="agx-rule-row"><span class="agx-rule-k">${k}</span><span>${vs.map(chipsOf).join('')}</span></div>`).join('');
        el.dataset.raw = raw;
        el.dataset.html = html;
        el.title = raw;
        el.innerHTML = html;
    };
})();

// ── Rule / Settings / Brokers popups (header buttons) ─────────────────────────────────────────────────
// The three cards stay in the panel (their ids are filled by algo_stbb.js on every poll) inside hidden
// .agx-pop overlays; a header button shows one. Esc or a click on the backdrop closes it.
(function () {
    const main = el => el.closest('.agx-main') || document.querySelector('.ag-panel.active .agx-main');
    const closeAll = () => document.querySelectorAll('.agx-pop:not([hidden])').forEach(p => { p.hidden = true; });
    window.AgxPop = {
        open(btn, name) {
            closeAll();
            const p = main(btn) && main(btn).querySelector(`.agx-pop[data-pop="${name}"]`);
            if (p) p.hidden = false;
        },
        close(btn) { const p = btn.closest('.agx-pop'); if (p) p.hidden = true; },
        backdrop(e) { if (e.target.classList.contains('agx-pop')) e.target.hidden = true; },
    };
    document.addEventListener('keydown', e => { if (e.key === 'Escape') closeAll(); });
})();
