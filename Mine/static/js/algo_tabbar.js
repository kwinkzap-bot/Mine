/* /algo tab bar (2026-12-08): a status dot and today's ₹ on each algo tab, the open-trade count on Active Trade
   and a tab count on each Option / Stock / Selling switch.

   Dot: green = LIVE (orders go to a broker), blue = running on paper, grey = idle / stopped.
   ₹:   today's booked + open P&L — the live book when the tab is live, else the paper book.

   Sources, all read-only and already used by the page:
     Simple Trader / 🏆 / ⭐   GET /api/algo/strategy-brokers   (per strategy: mode, running, today[account])
     30-Min Fakeout, EMA Confluence, 🌙 Overnight Momentum, ⚡ 1-Min Scalping   their /status + /history, read through algo.js's _ACTIVE_SOURCES readers (the same rows the Active Trade tab shows)
     ATM Straddle              /api/algo/straddle/status (dot only)
   Polled every 30 s while the page is visible. Display only: a failed read leaves the tab as it was. */
(function () {
    const POLL_MS = 30000;
    // a read that hangs is given up after 8 s, so one slow route never stops the 30 s poll for good
    const getJson = url => {
        const ctl = typeof AbortController !== 'undefined' ? new AbortController() : null;
        const kill = ctl && setTimeout(() => ctl.abort(), 8000);
        return fetch(url, { cache: 'no-store', signal: ctl && ctl.signal }).then(r => r.ok ? r.json() : null)
            .catch(() => null).finally(() => clearTimeout(kill));
    };
    const inr = v => (v < 0 ? '−₹' : '₹') + Math.abs(Math.round(v)).toLocaleString('en-IN');
    const today = () => (typeof _activeTodayStr === 'function' ? _activeTodayStr() : new Date().toISOString().slice(0, 10));
    let timer = null;

    // tab id (data-tb) → its _ACTIVE_SOURCES label and how its status reads live / running
    const OWN = {
        tmf: { label: '30-Min Fakeout', live: d => d.mode !== 'paper' && !!d.live_armed, run: d => !!d.running },
        ema: { label: 'EMA Confluence', live: d => d.mode === 'live', run: d => !!d.running },
        ovn: { label: '🌙 Overnight Momentum', live: d => d.mode === 'live', run: d => !!d.running && d.settings.enabled },
        scp: { label: '⚡ 1-Min Scalping', live: d => d.mode === 'live', run: d => !!d.running && d.settings.enabled },
    };

    function paint(btn, st) {
        if (!btn) return;
        const dot = btn.querySelector('.agx-dot'), pnl = btn.querySelector('.agx-tpnl');
        if (dot) {
            dot.className = 'agx-dot' + (st.live ? ' live' : st.run ? ' run' : '');
            dot.title = st.live ? 'LIVE — orders go to a broker' : st.run ? 'Running on paper' : 'Idle';
        }
        if (pnl) {
            const show = st.trades || st.open;
            pnl.textContent = show ? inr(st.pnl) : '';
            pnl.className = 'agx-tpnl' + (!show ? '' : st.pnl > 0 ? ' pos' : st.pnl < 0 ? ' neg' : '');
            pnl.title = show ? `Today (${st.live ? 'live' : 'paper'}): ${st.trades} trade${st.trades === 1 ? '' : 's'}${st.open ? `, ${st.open} open` : ''}` : '';
        }
    }

    // Simple Trader / 🏆 / ⭐: strategy_brokers.js's one shared overview — the same copy the strategy list and the set
    // bar read, and that the open sub-tab's 5 s poll patches — repainted on every new copy (paintSets via listen).
    let lastOpen = {};
    async function sets() {
        let d = null;
        if (window.StratBrokers && window.StratBrokers.load) { try { d = await window.StratBrokers.load(false, 9000); } catch (e) { d = null; } }
        else d = await getJson('/api/algo/strategy-brokers');
        if (!d || !d.strategies) return { open: lastOpen };
        return paintSets(d);
    }
    function paintSets(d) {
        if (!d || !d.strategies) return { open: lastOpen };
        const by = {};
        d.strategies.forEach(s => {
            const k = s.set || s.portfolio || 'simple';
            const a = by[k] || (by[k] = { live: false, run: false, live$: [0, 0, 0], paper$: [0, 0, 0] });
            a.live = a.live || s.mode === 'live';
            a.run = a.run || !!s.running;
            Object.entries(s.today || {}).forEach(([acct, t]) => {
                const b = acct === 'paper' ? a.paper$ : a.live$;
                b[0] += +t.pnl || 0; b[1] += +t.trades || 0; b[2] += t.open ? 1 : 0;
            });
        });
        const open = {};
        Object.entries(by).forEach(([k, a]) => {
            const [pnl, trades, o] = a.live ? a.live$ : a.paper$;
            paint(document.querySelector(`.agx-tabbar [data-tb="set:${k}"]`), { live: a.live, run: a.run, pnl, trades, open: o });
            open[k] = a.live$[2] + a.paper$[2];
        });
        lastOpen = open;
        return { open };
    }

    async function own(id) {
        const cfg = OWN[id], src = (typeof _ACTIVE_SOURCES !== 'undefined' ? _ACTIVE_SOURCES : []).find(s => s.label === cfg.label);
        if (!src) return 0;
        const [data, hist] = await Promise.all([getJson(src.url), getJson(src.histUrl)]);
        if (!data) return 0;
        const live = cfg.live(data), book = live ? 'live' : 'paper';
        let rows = [], done = [];
        try { rows = src.open(src, data) || []; } catch (e) { rows = []; }
        const day = today();
        ((hist && hist.trades) || []).forEach(t => {
            const d = t.date || (t.entry_time ? String(t.entry_time).slice(0, 10) : '');
            if (d === day) { try { done.push(...[].concat(src.done(src, t))); } catch (e) { /* skip a row it cannot read */ } }
        });
        const mine = r => (String(r.mode || 'live').toLowerCase() === 'paper' ? 'paper' : 'live') === book;
        const o = rows.filter(mine), c = done.filter(mine);
        const pnl = o.reduce((a, r) => a + (+r.pnl || 0), 0) + c.reduce((a, r) => a + (+(r.net ?? r.gross) || 0), 0);
        paint(document.querySelector(`.agx-tabbar [data-tb="${id}"]`), { live, run: cfg.run(data), pnl, trades: c.length, open: o.length });
        return rows.length;
    }

    // Stock Option: one read for all its sets, a dot and today's ₹ on each sub-tab
    async function stockOption() {
        const src = (typeof _ACTIVE_SOURCES !== 'undefined' ? _ACTIVE_SOURCES : []).find(s => s.group === 'sopt');
        if (!src) return 0;
        const [d, h] = await Promise.all([getJson(src.url), getJson(src.histUrl)]);
        if (!d || !d.sets) return 0;
        if (typeof _soDrawTabs === 'function') _soDrawTabs(d.sets);
        d.sets.forEach(x => {
            const mine = r => r.set === x.id && r.mode === x.mode;
            const o = d.positions.filter(mine), c = ((h && h.trades) || []).filter(t => mine(t) && t.date === today());
            paint(document.querySelector(`.agx-tabbar [data-tb="so:${x.id}"]`), { live: x.mode === 'live', run: d.running && x.enabled && !!x.count,
                pnl: o.reduce((a, p) => a + (p.pnl || 0), 0) + c.reduce((a, t) => a + t.net, 0), trades: c.length, open: o.length });
        });
        return d.positions.length;
    }

    async function straddle() {
        const d = await getJson('/api/algo/straddle/status');
        if (!d) return 0;
        const live = (d.settings || {}).mode === 'live' && !!d.live_armed;
        paint(document.querySelector('.agx-tabbar [data-tb="straddle"]'), { live, run: !!d.running, pnl: 0, trades: 0, open: 0 });
        return d.position || d.open ? 1 : 0;
    }

    function counts() {
        ['option', 'stock', 'selling', 'sopt'].forEach(g => {
            const el = document.querySelector(`.agx-tabbar [data-grp-cnt="${g}"]`);
            if (el) el.textContent = document.querySelectorAll(`.agx-tabbar .ag-tab[data-grp="${g}"]`).length;
        });
    }

    async function refresh() {
        clearTimeout(timer);
        if (!document.hidden) {
            counts();
            const [s, tmf, ema, ovn, scp, str, so] = await Promise.all([sets(), own('tmf'), own('ema'), own('ovn'), own('scp'), straddle(), stockOption()]);
            const setOpen = Object.values(s.open || {}).reduce((a, b) => a + b, 0);
            const group = typeof _algoGroup !== 'undefined' ? _algoGroup : 'option';
            let n = group === 'stock' ? tmf + ema : group === 'selling' ? str + scp : group === 'sopt' ? so : setOpen + ovn;
            // While Active Trade is open its own rows are the count, so the badge and the panel never disagree.
            const panel = document.getElementById('algo-active-panel');
            if (panel && panel.classList.contains('active') && typeof _activeLast !== 'undefined' && _activeLast.rows) n = _activeLast.rows.length;
            const cnt = document.getElementById('algoActiveCnt');
            if (cnt) { cnt.hidden = !n; cnt.textContent = n; cnt.title = `${n} open trade${n === 1 ? '' : 's'} in this group`; }
        }
        timer = setTimeout(refresh, POLL_MS);
    }

    function start() {
        counts();
        const orig = window.algoSetGroup;   // the Active Trade count is per group
        if (typeof orig === 'function') window.algoSetGroup = function () { const r = orig.apply(this, arguments); refresh(); return r; };
        refresh();
    }
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start); else start();
    document.addEventListener('visibilitychange', () => { if (!document.hidden) refresh(); });
    if (window.StratBrokers && window.StratBrokers.listen) window.StratBrokers.listen(paintSets);
    window.AgxTabbar = { refresh };
})();
