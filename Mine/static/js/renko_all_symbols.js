// 🏆 All symbols on /backtest's Renko SuperTrend: the best 5 settings of every symbol in the list.
// ≈ rows are estimates from the stock's own candles (scripts/renko_scan.py); REAL rows are priced on the option's candles,
// saved by every Find Best Params and by 💰 Get real prices. Server: service/renko_all_symbols.py.
(function () {
    const URL_ = '/api/backtest/renko-supertrend/all';
    const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
    const R = v => Math.round(Math.abs(v || 0)).toLocaleString('en-IN');
    const sgn = v => v == null ? '—' : `<span class="${v >= 0 ? 'pos' : 'neg'}">${v >= 0 ? '+₹' : '−₹'}${R(v)}</span>`;
    let data = null, timer = null, shown = [];

    const CSS = `
#rsAllModal{position:fixed;inset:0;z-index:10000;background:rgba(0,0,0,.45);display:flex;align-items:center;justify-content:center}
#rsAllModal .ra-box{background:var(--oip-bg,#fff);color:var(--oip-text,#111);border:1px solid var(--oip-border,#e5e7eb);border-radius:12px;width:min(1480px,97vw);height:92vh;
  display:flex;flex-direction:column;box-shadow:0 20px 50px rgba(0,0,0,.25);font-size:12.5px;overflow:hidden}
#rsAllModal .ra-hdr{display:flex;align-items:flex-start;gap:12px;padding:14px 18px 8px}
#rsAllModal .ra-title{font-size:15px;font-weight:700}
#rsAllModal .ra-sub{opacity:.75;margin-top:3px;line-height:1.45}
#rsAllModal .ra-x{margin-left:auto;border:1px solid var(--oip-border,#e5e7eb);background:transparent;color:inherit;border-radius:50%;width:30px;height:30px;cursor:pointer;flex:none}
#rsAllModal .ra-bar{display:flex;flex-wrap:wrap;gap:8px;align-items:center;padding:4px 18px 10px;border-bottom:1px solid var(--oip-border,#e5e7eb)}
#rsAllModal .ra-bar button,#rsAllModal .ra-bar select,#rsAllModal .ra-bar input{height:30px;border:1px solid var(--oip-border,#e5e7eb);border-radius:7px;background:transparent;color:inherit;
  font:inherit;padding:0 10px}
#rsAllModal .ra-bar select option{color:#111}
#rsAllModal .ra-bar button{cursor:pointer;font-weight:600}
#rsAllModal .ra-bar button:disabled{opacity:.45;cursor:default}
#rsAllModal .ra-job{flex-basis:100%;opacity:.85}
#rsAllModal .ra-body{flex:1;overflow:auto;padding:0 18px 16px}
#rsAllModal table{width:100%;border-collapse:collapse;white-space:nowrap;font-size:12px}
#rsAllModal th{position:sticky;top:0;background:var(--oip-bg,#fff);z-index:1;text-align:left;font-size:10.5px;text-transform:uppercase;letter-spacing:.4px;padding:9px 8px;
  border-bottom:1px solid var(--oip-border,#e5e7eb)}
#rsAllModal td{padding:6px 6px;border-bottom:1px solid var(--oip-border-sub,rgba(0,0,0,.06))}
#rsAllModal .r{text-align:right}
#rsAllModal tr.ra-sym td{background:rgba(59,130,246,.08);font-weight:700;padding:7px 8px}
#rsAllModal tr.ra-sym small{font-weight:500;opacity:.75;margin-left:8px}
#rsAllModal .ra-tag{display:inline-block;margin-left:8px;padding:1px 7px;border-radius:5px;font-size:10.5px;font-weight:700;border:1px solid currentColor}
#rsAllModal .ra-tag.est{color:#b45309}#rsAllModal .ra-tag.real{color:var(--oip-green,#16a34a)}
#rsAllModal .ra-use{border:1px solid var(--oip-border,#e5e7eb);border-radius:6px;background:transparent;color:inherit;font-size:11px;font-weight:600;padding:3px 10px;cursor:pointer}
#rsAllModal .pos{color:var(--oip-green,#16a34a)}#rsAllModal .neg{color:var(--oip-red,#dc2626)}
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
        return list;
    }

    function filters(r) {
        return [r.day_range && 'beyond yesterday', +r.max_adx && `ADX < ${r.max_adx}`, r.fresh && 'skip stretched', +r.exit_bricks && `exit ${r.exit_bricks} bricks`,
                +r.target_bricks && `target ${r.target_bricks} bricks`].filter(Boolean).join(' · ') || '—';
    }

    function paint() {
        if (!$('rsAllModal') || !data) return;
        const { scan, real } = data, have = data.symbols.filter(s => (s.rows || []).length), reals = have.filter(s => s.real).length;
        $('raSub').innerHTML = `${have.length} of ${data.symbols.length} symbols have results: <b>${reals}</b> on real option prices, <b>${have.length - reals}</b> estimated (≈). `
            + 'An estimate is worked out from the symbol\'s own price, not its option\'s, and can be far off: press USE to backtest it on real option prices.';
        $('raScan').textContent = scan.running ? '■ Stop scan' : '▶ Scan all symbols';
        $('raScan').disabled = !scan.running && data.in_market;
        $('raReal').textContent = real.running ? (real.stop ? 'Stopping after this symbol…' : '■ Stop real prices') : '💰 Get real prices';
        $('raReal').disabled = (real.running && real.stop) || (!real.running && data.in_market);
        const jobs = [];
        if (scan.running) jobs.push(`Scanning: ${scan.done} of ${scan.total} symbols done`);
        if (real.running) jobs.push(`Real prices: ${real.symbol || 'starting'}${real.step ? ' — ' + real.step : ''} (${real.done} of ${real.total} symbols done), ${real.used.toLocaleString('en-IN')} of ${real.daily.toLocaleString('en-IN')} ICICI requests used today`);
        else if (real.note) jobs.push(`Real prices: ${real.note}`);
        if (data.in_market) jobs.push('Both run outside market hours only (weekdays after 15:45)');
        $('raJob').textContent = jobs.join(' · ');
        const list = view();
        shown = [];
        const head = ['', '#', 'TF', 'Brick', 'ST', 'Entry', 'Side', 'Filters / exits', 'SL · lock', ...['Score', 'Net ₹', 'Trades', 'Win %', 'PF', 'Max DD ₹', 'Worst ₹', 'Capital ₹', 'Return a year', 'Score low–high'].map(h => `>${h}`)];
        $('raBody').innerHTML = !list.length ? `<div class="ra-none">${have.length ? 'No symbol matches' : 'No results yet. Press ▶ Scan all symbols.'}</div>`
            : `<table><thead><tr>${head.map(h => h[0] === '>' ? `<th class="r">${h.slice(1)}</th>` : `<th>${h}</th>`).join('')}</tr></thead><tbody>` + list.map(s =>
                `<tr class="ra-sym"><td colspan="${head.length}">${esc(s.symbol)}<span class="ra-tag ${s.real ? 'real' : 'est'}">${s.real ? 'REAL PRICES' : '≈ ESTIMATE'}</span>`
                + `<small>${esc(s.start)} → ${esc(s.end)} · 1 lot × ${s.lot}${s.real && s.pending ? ' · ⏳ some prices still to fetch' : ''}</small></td></tr>`
                + s.rows.map((r, n) => {
                    const y = yearly(r, s), at = shown.push([s, r]) - 1, t = s.real ? '' : '≈ ';
                    return `<tr><td><button class="ra-use" data-i="${at}">USE</button></td><td>${n + 1}</td><td>${r.timeframe === '3minute' ? '3m' : '5m'}</td><td>${r.brick} %</td><td>${r.st_period} / ${r.st_mult}</td>`
                        + `<td>${r.entry_rule === 'trend' ? 'flip + pullback' : 'flip'}</td><td>${esc(r.direction)}</td><td>${esc(filters(r))}</td><td>${r.sl_pct} %${+r.be_pct ? ` · +${r.be_pct} → +${r.lock_pct} %` : ''}</td>`
                        + `<td class="r"><b>${t}${(r.score || 0).toFixed(1)}</b></td><td class="r"><b>${t}${sgn(r.net)}</b></td><td class="r">${r.trades}</td><td class="r">${r.win}</td><td class="r">${r.pf ?? '—'}</td>`
                        + `<td class="r neg">−₹${R(r.dd)}</td><td class="r">${sgn(r.worst)}</td><td class="r">₹${R(r.capital)}</td><td class="r">${y == null ? '—' : Math.round(y * 100) + ' %'}</td><td class="r">${r.score_lo.toFixed(1)} – ${r.score_hi.toFixed(1)}</td></tr>`;
                }).join('')).join('') + '</tbody></table>';
    }

    async function load(body) {
        const r = await fetch(URL_, body ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) } : undefined);
        const j = await r.json().catch(() => ({ success: false, error: 'The app did not answer (a restart may be needed)' }));
        if (!j.success) { window.showNotification(j.error || 'Could not load', 'error'); return; }
        const top = $('raBody')?.scrollTop;
        data = j;
        paint();
        if ($('raBody')) $('raBody').scrollTop = top || 0;
        clearTimeout(timer);
        if ($('rsAllModal') && (j.scan.running || j.real.running)) timer = setTimeout(() => load(), 5000);
    }

    function close() { clearTimeout(timer); $('rsAllModal')?.remove(); document.removeEventListener('keydown', onKey); }
    function onKey(e) { if (e.key === 'Escape') close(); }

    function open() {
        close();
        if (!$('rsAllCss')) document.head.insertAdjacentHTML('beforeend', `<style id="rsAllCss">${CSS}</style>`);
        document.body.insertAdjacentHTML('beforeend', `<div id="rsAllModal"><div class="ra-box" role="dialog" aria-modal="true" aria-label="Best 5 settings of every symbol">
<div class="ra-hdr"><div><div class="ra-title">🏆 Renko SuperTrend — best 5 of every symbol</div><div class="ra-sub" id="raSub">Loading…</div></div><button class="ra-x" id="raClose" aria-label="Close">✕</button></div>
<div class="ra-bar"><input id="raFind" placeholder="🔍 Symbol" style="width:130px" aria-label="Find a symbol">
<select id="raKind" aria-label="Which results"><option value="all">All results</option><option value="real">Real prices only</option><option value="est">Estimates only</option></select>
<label>Sort by <select id="raSort">${Object.entries(SORTS).map(([k, v]) => `<option value="${k}">${v[0]}</option>`).join('')}</select></label>
<label>Min trades <input id="raMin" type="number" min="0" step="10" value="0" style="width:70px"></label>
<span style="flex:1"></span><button id="raScan" title="Estimates from the saved candles of every symbol: no ICICI request, about 3 hours for all. Symbols scanned in the last 7 days are skipped; Shift-click scans all again.">▶ Scan all symbols</button>
<button id="raReal" title="Runs Find Best Params on one symbol after another, best estimates first, until today's share of the ICICI requests is used. Continue on another day.">💰 Get real prices</button>
<div class="ra-job" id="raJob"></div></div><div class="ra-body" id="raBody"><div class="ra-none">Loading…</div></div></div></div>`);
        document.addEventListener('keydown', onKey);
        $('raClose').onclick = close;
        $('rsAllModal').onclick = e => { if (e.target.id === 'rsAllModal') close(); };
        ['raFind', 'raMin'].forEach(id => { $(id).oninput = paint; });
        ['raKind', 'raSort'].forEach(id => { $(id).onchange = paint; });
        $('raScan').onclick = e => load({ action: data?.scan.running ? 'stop_scan' : 'scan', again: e.shiftKey });
        $('raReal').onclick = () => load({ action: data?.real.running ? 'stop_real' : 'real' });
        $('raBody').onclick = e => {
            const b = e.target.closest('.ra-use');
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
