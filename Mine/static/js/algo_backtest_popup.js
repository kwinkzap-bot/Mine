/* 🧪 Backtest on a live strategy's header (/algo, 2026-12-10, the user: "Instead of backtest button link, if we click its
 * open the popup with combined popup and display the data as per that live algo").
 *
 * algoBacktestOpen(set) — set = the tab (simple · ar1 · bs1 · hr1 · straddle · ovn · scp).
 * Opens the Backtest page's Combined popup (backtest_combined.js, BtGroupCombined) with EVERY strategy of the tab ticked and
 * BACKTESTs them one after another, the 💰 capital panel filling in as they finish (the same evening, the user: "start run the
 * Run logic for all 18 … remove the Capital needed button"). "Choose strategies" unfolds the ticks. Each row's request
 * comes from the server (GET /api/algo/backtest-defs/<set>, service/live_backtest_defs.py), built on the settings the live
 * thread reads, so an edited number is in the backtest. Read on every press: a changed setting, or a new day (the page
 * stays open for days and To is today), starts the popup afresh; otherwise what has already run is shown as it is.
 * No live order, setting or thread is touched here. /backtest's ⚡ 1-Min Scalping group opens it too ('scp').
 */
(function () {
    'use strict';
    const esc = (s) => String(s == null ? '' : s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
    const made = {};            // set → {sig, popup, ids}
    let seq = 0, asking = null;

    // The straddle's month / week row → the book's: premium sold in, what it cost to close out. Its capital is margin, not
    // premium, so 💰 is hidden for it; a position still open at To is not a result yet.
    const straddleTrade = (t) => t.result === 'OPEN' ? null
        : { ...t, option_type: 'CE+PE', entry_premium: t.premium, exit_premium: t.premium == null ? null : t.premium - t.pnl };
    const straddleNote = (d) => {
        const s = d.summary || {};
        return s.trades_unchecked ? `${s.trades_unchecked} trades have minutes not fetched yet and read the 5-minute close there — press Run again to fetch more; the figures can move.` : '';
    };

    function toDef(r) {
        const one = r.ep === 'option-selling';
        return {
            id: r.id, n: r.n, name: r.name, group: r.group, ep: r.ep, statusEp: r.status_ep, symbol: r.symbol, interval: r.interval,
            lot: r.lot, side: r.side, about: r.about, notes: r.notes || [], live: { spec: r.n }, build: () => r.body,
            ...(r.min_start ? { minStart: r.min_start } : {}),
            ...(r.ep === 'btst-momentum' ? { native: true, adapt: t => ({ ...t, lots: t.qty / t.lot_size }), warnOf: d => (d.summary && d.summary.warning) || '' } : {}),
            ...(r.ep === 'one-min-scalp' ? { native: true, adapt: t => ({ ...t, option_type: t.option_type + ' sold' }), warnOf: d => (d.summary && d.summary.warning) || '' } : {}),
            ...(one ? { adapt: straddleTrade, native: true, warnOf: straddleNote } : {}),
        };
    }

    window.algoBacktestDef = toDef;         // 💰 Capital (algo_capital.js) runs the same rows

    function make(set, data) {
        const defs = data.rows.map(toDef), one = defs.length === 1, margin = one || set === 'scp';      // sold options need margin, not premium: no 💰
        const box = { ids: defs.map(d => d.id) };
        box.popup = window.BtGroupCombined({
            prefix: 'abt' + (++seq), defs, selected: [], title: `Backtest — ${data.title}`, basis: 'net', from: data.from || '2020-01-01',
            lazy: true, grouped: new Set(defs.map(d => d.group)).size > 1, deploy: false, hide: one ? ['Best', 'CapBtn', 'Rbi'] : margin ? ['CapBtn'] : [],
            subtitle: 'The live strategies of this tab BACKTESTed on their live settings, 1 lot, each on its own index and candles. ₹ = premium points × lots × lot size.',
            csvName: `backtest_${set}_live.csv`,
            picks: () => one ? [] : [{ label: `All ${defs.length} of ${data.title}`, title: 'Tick every strategy of the tab', ids: defs.map(x => x.id) }],
            capital: !margin, loading: true, ...(data.max_open ? { maxOpen: data.max_open, capSlip: true, rulesKey: `bt_rules_${set}_${data.max_open}` } : {}),      // the tab's own limit on trades open together
            about: (on) => {
                const note = (t) => `<br>ⓘ ${esc(t.charAt(0).toUpperCase() + t.slice(1))}.`;
                // several ticked: only what differs from their own settings; one: its rule as well
                if (on.length !== 1) return on.filter(d => d.notes.length).map(d => `<b>${esc(d.name)}</b>${d.notes.map(note).join('')}`).join('<br>');
                const d = on[0];
                return `<b>${esc(d.name)}</b> — ${esc(d.about)}`
                    + d.notes.map(note).join('');
            },
        });
        return box;
    }

    window.algoBacktestOpen = async function (set) {
        if (asking) return;             // a second click while the first is being answered
        const btn = document.activeElement && document.activeElement.tagName === 'BUTTON' ? document.activeElement : null;
        asking = true;
        const label = btn && btn.innerHTML;
        if (btn) { btn.disabled = true; btn.innerHTML = '<i class="bc-spin"></i> Loading…'; }
        let box;
        try {
            const res = await fetch('/api/algo/backtest-defs/' + encodeURIComponent(set));
            const data = await res.json();
            if (!data.success || !(data.rows || []).length) throw new Error(data.error || 'No strategies on this tab');
            const sig = new Date().toDateString() + JSON.stringify(data.rows);
            if (!made[set] || made[set].sig !== sig) {
                if (made[set]) made[set].popup.remove();
                made[set] = Object.assign(make(set, data), { sig });
            }
            box = made[set];
        } catch (e) {
            window.showNotification?.(`Backtest could not open: ${e.message || e}`, 'error');
            return;
        } finally {
            asking = null;
            if (btn) { btn.disabled = false; btn.innerHTML = label; }
        }
        box.popup.openOn(box.ids);
    };
})();
