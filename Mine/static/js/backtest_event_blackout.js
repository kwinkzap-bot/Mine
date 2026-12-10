// 📅 RBI-day trades on /backtest — Backtest/event_blackout_filter.py.
// Every intraday option backtest (and its Find Best Params) leaves out the trades whose entry falls
// in an event window (the /algo 📅 Events list: from the open until the event's end + 30 min). The
// backtest's answer carries them as `event_excluded`; this button lists the last run's.
// It watches the page's own fetches (read-only: a clone of each /api/backtest answer) so no strategy's
// run code needs to know about it.
(function () {
    const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
    let rows = null;            // null = no run seen yet
    let quiet = false;          // a Combined popup is running its own backtests: the page's button keeps its run

    function label() {
        const b = document.getElementById('btRbiBtn');
        if (!b) return;
        b.textContent = rows === null ? '📅 RBI' : `📅 RBI · ${rows.length} excluded`;
        b.style.borderColor = rows && rows.length ? 'var(--oip-accent, #f59e0b)' : '';
    }

    function take(obj) {
        if (!obj || typeof obj !== 'object') return;
        for (const o of [obj, obj.payload, obj.result]) {
            if (o && Array.isArray(o.event_excluded)) {
                rows = o.event_excluded;
                label();
                return;
            }
        }
    }

    const _fetch = window.fetch;
    window.fetch = async function (input, init) {
        const resp = await _fetch.apply(this, arguments);
        try {
            const url = typeof input === 'string' ? input : (input && input.url) || '';
            if (!quiet && url.includes('/api/backtest/') && !url.includes('/optimise')) {
                resp.clone().json().then(take).catch(() => {});
            }
        } catch (e) { /* observing only */ }
        return resp;
    };

    const num = v => (v === null || v === undefined || v === '') ? '' :
        (typeof v === 'number' ? v.toLocaleString('en-IN', {maximumFractionDigits: 2}) : esc(v));

    const CSS = `
#btRbiModal .rb-box{background:var(--oip-bg,#fff);color:var(--oip-text,#111);border:1px solid var(--oip-border,#e5e7eb);border-radius:12px;
  width:min(1120px,96vw);max-height:88vh;display:flex;flex-direction:column;box-shadow:0 20px 50px rgba(0,0,0,.25);font-size:12.5px;overflow:hidden}
#btRbiModal .rb-hdr{display:flex;align-items:flex-start;gap:12px;padding:14px 18px 10px;border-bottom:1px solid var(--oip-border,#e5e7eb)}
#btRbiModal .rb-title{font-size:15px;font-weight:700}
#btRbiModal .rb-sub{opacity:.7;margin-top:3px;line-height:1.4}
#btRbiModal .rb-x{margin-left:auto;border:1px solid var(--oip-border,#e5e7eb);background:transparent;color:inherit;border-radius:50%;
  width:30px;height:30px;cursor:pointer;font-size:14px;flex:none}
#btRbiModal .rb-body{overflow-y:auto;overflow-x:hidden;padding:12px 18px 16px}
#btRbiModal .rb-cards{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px;margin-bottom:10px}
#btRbiModal .rb-card{border:1px solid var(--oip-border,#e5e7eb);border-radius:9px;padding:8px 12px}
#btRbiModal .rb-card span{display:block;font-size:10.5px;text-transform:uppercase;letter-spacing:.5px;opacity:.65}
#btRbiModal .rb-card b{font-size:18px}
#btRbiModal .rb-chips{display:flex;flex-wrap:wrap;gap:6px;margin-bottom:12px}
#btRbiModal .rb-chip{border:1px solid var(--oip-border,#e5e7eb);border-radius:999px;padding:3px 10px;white-space:nowrap}
#btRbiModal .rb-dot{display:inline-block;width:8px;height:8px;border-radius:50%;margin-right:6px;vertical-align:middle}
#btRbiModal table{width:100%;border-collapse:collapse;table-layout:fixed}
#btRbiModal th{position:sticky;top:-12px;background:var(--oip-bg,#fff);z-index:1;text-align:left;font-size:10.5px;text-transform:uppercase;
  letter-spacing:.5px;opacity:.75;padding:6px 8px;border-bottom:1px solid var(--oip-border,#e5e7eb)}
#btRbiModal td{padding:6px 8px;border-bottom:1px solid var(--oip-border-sub,rgba(0,0,0,.06));overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
#btRbiModal .r{text-align:right}
#btRbiModal tr.rb-day td{background:rgba(245,158,11,.10);font-weight:600;white-space:normal;padding:7px 8px;border-bottom:1px solid rgba(245,158,11,.35)}
#btRbiModal .rb-day small{font-weight:500;opacity:.75;margin-left:8px}
#btRbiModal .rb-side{display:inline-block;padding:1px 7px;border-radius:5px;font-size:11px;font-weight:700}
#btRbiModal .rb-card small{font-size:12px;font-weight:500;opacity:.7}
#btRbiModal .rb-idx{display:inline-block;margin-left:4px;padding:0 5px;border-radius:4px;font-size:10px;font-weight:700;opacity:.7;border:1px solid currentColor}
#btRbiModal .rb-note{margin:-2px 0 10px;padding:6px 10px;border-radius:7px;background:rgba(245,158,11,.10);font-size:12px}
#btRbiModal .pos{color:var(--oip-green,#16a34a)} #btRbiModal .neg{color:var(--oip-red,#dc2626)}
@media (max-width:700px){#btRbiModal .rb-cards{grid-template-columns:repeat(2,minmax(0,1fr))}}`;

    // "RBI policy 2020-02-06 11:45-12:00 — no entries 09:00-12:30" → its parts
    function evOf(t) {
        const m = /^(.*?) (\d{4}-\d{2}-\d{2}) (\d{2}:\d{2})-(\d{2}:\d{2}) — no entries (\d{2}:\d{2})-(\d{2}:\d{2})$/.exec(t.event_blackout || '');
        const day = String(t.entry_time || '').slice(0, 10);
        return m ? {label: m[1], day: m[2], start: m[3], end: m[4], from: m[5], until: m[6]} : {label: t.event_blackout || 'Event', day};
    }
    const sideOf = t => String(t.direction || t.type || t.side || '').toUpperCase();
    const isLong = s => /BUY|LONG|CE/.test(s);
    const pnlCls = v => (Number(v) || 0) >= 0 ? 'pos' : 'neg';
    const fmt = v => num(Math.round((Number(v) || 0) * 100) / 100);
    const rs = v => `${(Number(v) || 0) < 0 ? '−' : ''}₹${Math.abs(Math.round(Number(v) || 0)).toLocaleString('en-IN')}`;
    const hm = (s, day) => { s = String(s || ''); return s.slice(0, 10) === day ? s.slice(11, 16) : s.slice(5, 16).replace('T', ' '); };
    // A row priced on the option carries entry_premium; the rest are index points (no ICICI session, or no candles).
    const priced = t => t.priced !== undefined ? !!t.priced : t.entry_premium !== undefined && t.entry_premium !== null;
    const hasRs = t => priced(t) && t.pnl_rupees !== undefined && t.pnl_rupees !== null;

    function contract(t) {
        const ot = String(t.option_type || '').toUpperCase();
        if (priced(t) && ot) {
            const ce = ot === 'CE';
            return `<span class="rb-side" style="background:${ce ? 'rgba(22,163,74,.12)' : 'rgba(220,38,38,.12)'};color:${ce ? '#16a34a' : '#dc2626'}">BUY</span>
                    <b>${t.strike !== undefined ? esc(num(t.strike)) + ' ' : ''}${esc(ot)}</b>`;
        }
        const s = sideOf(t), long = isLong(s);
        return `<span class="rb-side" style="background:${long ? 'rgba(22,163,74,.12)' : 'rgba(220,38,38,.12)'};color:${long ? '#16a34a' : '#dc2626'}">${esc(s || '—')}</span>
                <span class="rb-idx" title="No option candles for this trade — index points">INDEX</span>`;
    }

    function open(list, title) {
        const own = !Array.isArray(list);
        list = own ? (rows || []) : list;
        const withStrat = list.some(t => t.strategy);
        let m = document.getElementById('btRbiModal');
        if (!m) {
            m = document.createElement('div');
            m.id = 'btRbiModal';
            m.addEventListener('click', e => { if (e.target === m || e.target.closest('.rb-x')) m.style.display = 'none'; });
        }
        // Above everything, every time: the Combined popups sit at z-index 100,000,000 (.bt-modal-overlay),
        // so the list takes the browser's maximum and is moved to the end of <body> on each open.
        m.style.cssText = 'position:fixed;inset:0;z-index:2147483647;background:rgba(0,0,0,.45);display:flex;align-items:center;justify-content:center;padding:12px';
        document.body.appendChild(m);

        const sorted = list.slice().sort((a, b) => String(a.entry_time).localeCompare(String(b.entry_time)));
        const opt = sorted.filter(priced), idx = sorted.length - opt.length;
        const sum = (arr, k) => arr.reduce((a, t) => a + (Number(t[k]) || 0), 0);
        const withRs = sorted.filter(hasRs);
        const net = sum(withRs, 'pnl_rupees'), gross = sum(withRs, 'gross_pnl_rupees'), brok = sum(withRs, 'brokerage');
        const optPts = sum(opt, 'pnl');
        const wins = sorted.filter(t => (Number(hasRs(t) ? t.pnl_rupees : t.pnl) || 0) > 0).length;
        const days = new Map();
        sorted.forEach(t => { const e = evOf(t); if (!days.has(e.day)) days.set(e.day, {e, trades: []}); days.get(e.day).trades.push(t); });
        const strats = new Map();
        if (withStrat) sorted.forEach(t => {
            const s = strats.get(t.strategy) || {color: t.color, n: 0, rs: 0, pts: 0, anyRs: false};
            s.n += 1;
            if (hasRs(t)) { s.rs += Number(t.pnl_rupees) || 0; s.anyRs = true; } else s.pts += Number(t.pnl) || 0;
            strats.set(t.strategy, s);
        });
        const money = (r, p, any) => any ? `<span class="${pnlCls(r)}">${rs(r)}</span>` : `<span class="${pnlCls(p)}">${fmt(p)} pts</span>`;

        const cols = (withStrat ? '<col style="width:20%">' : '') +
            '<col style="width:11%"><col style="width:15%"><col style="width:9%"><col style="width:9%"><col style="width:9%"><col style="width:11%"><col>';
        const head = (withStrat ? '<th>Strategy</th>' : '') +
            '<th>Entry → Exit</th><th>Option</th><th class="r">Entry ₹</th><th class="r">Exit ₹</th><th class="r">Pts</th><th class="r">Net P&amp;L</th><th>Exit reason</th>';
        const span = withStrat ? 8 : 7;
        const body = [...days.values()].map(({e, trades}) => {
            const tr = trades.filter(hasRs);
            const dRs = sum(tr, 'pnl_rupees'), dPts = sum(trades.filter(t => !hasRs(t)), 'pnl');
            const d = new Date(e.day + 'T00:00:00');
            const dayTxt = isNaN(d) ? e.day : d.toLocaleDateString('en-IN', {weekday: 'short', day: '2-digit', month: 'short', year: 'numeric'});
            const win = e.start ? `${esc(e.label)} ${e.start}–${e.end} · no entries ${e.from}–${e.until}` : esc(e.label);
            return `<tr class="rb-day"><td colspan="${span}">📅 ${esc(dayTxt)}<small>${win}</small>
                      <small>${trades.length} trade${trades.length > 1 ? 's' : ''} · ${money(dRs, dPts, tr.length === trades.length)}</small></td></tr>` +
                trades.map(t => {
                    const p = priced(t);
                    const ep = p ? t.entry_premium : t.entry_price, xp = p ? t.exit_premium : t.exit_price;
                    const ix = p && t.entry_price !== undefined ? `NIFTY/index ${num(t.entry_price)} → ${num(t.exit_price)}` +
                        (t.index_pnl !== undefined ? ` (${fmt(t.index_pnl)} pts)` : '') : '';
                    const rsTip = hasRs(t) ? `Gross ${rs(t.gross_pnl_rupees)} − brokerage ${rs(t.brokerage)}` +
                        (t.lots ? ` · ${t.lots} lot${t.lots > 1 ? 's' : ''}${t.lot_size ? ' × ' + t.lot_size : ''}` : '') : '';
                    return `<tr title="${esc(ix)}">${withStrat ? `<td title="${esc(t.strategy)}"><i class="rb-dot" style="background:${esc(t.color || '#888')}"></i>${esc(t.strategy)}</td>` : ''}
                      <td>${esc(hm(t.entry_time, e.day))} → ${esc(hm(t.exit_time, e.day))}</td>
                      <td>${contract(t)}</td>
                      <td class="r">${num(ep)}</td><td class="r">${num(xp)}</td>
                      <td class="r ${pnlCls(t.pnl)}">${fmt(t.pnl)}</td>
                      <td class="r ${pnlCls(hasRs(t) ? t.pnl_rupees : t.pnl)}" title="${esc(rsTip)}"><b>${hasRs(t) ? rs(t.pnl_rupees) : '—'}</b></td>
                      <td title="${esc(t.exit_reason || t.reason || '')}">${esc(t.exit_reason || t.reason || '')}</td></tr>`;
                }).join('');
        }).join('');

        const card = (k, v, cls, tip) => `<div class="rb-card"${tip ? ` title="${esc(tip)}"` : ''}><span>${k}</span><b class="${cls || ''}">${v}</b></div>`;
        const content = own && rows === null ? '<div style="padding:20px 0;opacity:.7">Run a backtest first.</div>'
            : !list.length ? '<div style="padding:20px 0;opacity:.7">No trade of this run fell in an RBI window — nothing was left out.</div>'
            : `<div class="rb-cards">
                 ${card('Trades left out', sorted.length + `<small> · ${days.size} RBI day${days.size === 1 ? '' : 's'}</small>`)}
                 ${card('Win / loss', `${wins} / ${sorted.length - wins}`)}
                 ${card('Option points', fmt(optPts), pnlCls(optPts), 'Premium points of the bought CE / PE, summed')}
                 ${card('Net P&amp;L if taken', withRs.length ? rs(net) : '—', pnlCls(net),
                        withRs.length ? `Gross ${rs(gross)} − brokerage ${rs(brok)}` : 'Not priced in ₹')}
               </div>
               ${idx ? `<div class="rb-note">${idx} trade${idx > 1 ? 's' : ''} had no option candles (no ICICI session, or not cached) and show${idx > 1 ? '' : 's'} index points, marked INDEX.</div>` : ''}
               ${withStrat ? `<div class="rb-chips">${[...strats.entries()].map(([n, s]) =>
                   `<span class="rb-chip" title="${esc(n)}"><i class="rb-dot" style="background:${esc(s.color || '#888')}"></i>${esc(n)} · ${s.n} · <b>${money(s.rs, s.pts, s.anyRs)}</b></span>`).join('')}</div>` : ''}
               <table><colgroup>${cols}</colgroup><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table>`;

        m.innerHTML = `<style>${CSS}</style><div class="rb-box">
            <div class="rb-hdr"><div>
              <div class="rb-title">📅 Trades left out — RBI policy windows${title ? ' · ' + esc(title) : ''}</div>
              <div class="rb-sub">A trade entering from the open until 30 min after the RBI statement is not taken, as the live algos skip it
                (10:00–10:15 → trading from 10:45). Each is priced on the option the backtest would have bought — the same strike,
                premiums, lots and brokerage — so <b>Net P&amp;L</b> is what it would have added. Hover a row for the index move.
                Days and times: /algo <a href="/algo" target="_blank">📅 Events</a>.</div></div>
              <button type="button" class="rb-x" title="Close">✕</button></div>
            <div class="rb-body">${content}</div></div>`;
    }

    // For the Combined popups (backtest_combined.js): show(rows, title) — rows carry `strategy` / `color`;
    // quiet(on) keeps their many backtests from overwriting the page button's last run.
    window.BtRbi = { show: open, quiet: on => { quiet = !!on; } };

    document.addEventListener('DOMContentLoaded', () => {
        const run = document.getElementById('runBacktestBtn');
        if (!run || document.getElementById('btRbiBtn')) return;
        const b = document.createElement('button');
        b.type = 'button';
        b.id = 'btRbiBtn';
        b.title = 'Trades of the last backtest left out because they entered inside an RBI policy window';
        b.style.cssText = 'height:32px;padding:0 12px;font-size:12px;font-weight:600;color:var(--oip-text);border:1px solid var(--oip-border);border-radius:6px;background:var(--oip-bg);cursor:pointer;';
        b.addEventListener('click', () => open());
        run.parentNode.insertBefore(b, run);
        run.addEventListener('click', () => { rows = null; label(); }, true);
        label();
    });
})();
