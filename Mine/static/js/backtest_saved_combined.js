/* 🧩 Combined — CPR Stack on /backtest (2026-12-16, the user: "add a Combined button, list all saved strategy, keep two
 * check box for timeframe 5 Min and 1H, default both are selected … fetch all the backtest data for all those strategy …
 * mention total capital (using option entry price) needed. Copy all strategy list to some other place only specific to
 * this popup").
 *
 * The list is the popup's OWN copy of the 🔖 Saved CPR Stack rows (GET /api/backtest/combined-list,
 * service/combined_strategies.py), made once and not changed from this page. Every ticked row is BACKTESTed on its saved
 * settings, one after another, in the shared Combined popup (BtGroupCombined); each result is kept in this browser
 * (BtCache), so reopening reads it back and only what is missing runs.
 *
 * Total capital = ① the most option premium open at one moment (entry price × lot) + ② the book's worst fall after
 * slippage. Two thirds of the trades have no option candles yet; BACKTEST books those on the stock price × lot. Counted as
 * ₹0 premium they made the capital far too low (2026-12-16, the user: "Capital looks wrong"), so each is turned into an
 * ESTIMATED option trade (estimate below, marked ≈) before anything here reads it. Such a strategy runs again by itself
 * once per evening, and a real price takes the estimate's place.
 */
(function () {
    'use strict';
    const esc = (s) => String(s == null ? '' : s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
    const inr = (v) => (v < 0 ? '−₹' : '₹') + Math.abs(Math.round(v)).toLocaleString('en-IN');
    const num = (v) => Number(v).toLocaleString('en-IN');
    const strategies = (n) => `${num(n)} ${n === 1 ? 'strategy' : 'strategies'}`;
    const tone = (v) => v >= 0 ? 'bc-pos' : 'bc-neg';
    const URL = '/api/backtest/combined-list', DATES = 'bt_saved_combined_dates_v1', REAL = 'bt_saved_combined_real_v1', GAP = 'bt_saved_combined_gap_v1';
    const SPREADS = '/static/data/option_spreads.json';        // scripts/option_spreads.py: each option's bid / offer gap
    const FRAMES = [['5minute', '5 Min', '5 min · daily CPR · intraday'], ['60minute', '1H', '1 hour · weekly CPR · held for days']];
    let box = null, asking = false, seq = 0;

    const today = () => { const d = new Date(), p = (n) => String(n).padStart(2, '0'); return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`; };
    // 09:00-15:45 IST on a weekday: the server then reads only option candles already saved (run_cpr_stack_backtest_api)
    function marketHours(at = Date.now()) {
        const d = new Date(at + 330 * 60000), m = d.getUTCHours() * 60 + d.getUTCMinutes();
        return d.getUTCDay() % 6 !== 0 && m >= 540 && m <= 945;
    }
    const stored = () => { try { return JSON.parse(localStorage.getItem(DATES) || 'null') || {}; } catch (e) { return {}; } };

    // What BACKTEST reads off the form for a saved row; the entry window and square-off are not saved, so the page's defaults.
    const PARAMS = ['timeframe', 'entry_rule', 'near_pct', 'narrow_pct', 'exclude_more', 'tol_pct', 'direction', 'st_agree', 'st_period', 'st_mult', 'rr', 'max_trades'];
    // An at-the-money option costs about PER_DAY × √(days to expiry) of the stock's price, and moves half as much as the stock,
    // never losing more than it cost. PER_DAY is the median over the 3,104 stock trades that had a real price on 2026-12-16.
    // Checked by leaving each stock out: the middle estimate is the real price (half are within 0.8-1.25 of it), the most
    // premium open at once reads 13 % high and the drawdown 20 % high, the profit a third low.
    const PER_DAY = 0.00534, DELTA = 0.5, INDEX_PREMIUM = { NIFTY: 250, BANKNIFTY: 500, SENSEX: 500 };
    function daysToExpiry(day, atLeast) {           // monthly: the last Thursday, from September 2025 the last Tuesday
        const d = Date.parse(day + 'T00:00:00Z');
        for (let y = +day.slice(0, 4), m = +day.slice(5, 7); ; m++) {
            const e = new Date(Date.UTC(y, m, 0)), want = e.getTime() < Date.UTC(2025, 8, 1) ? 4 : 2;
            e.setUTCDate(e.getUTCDate() - (e.getUTCDay() - want + 7) % 7);
            const left = (e.getTime() - d) / 864e5;
            if (left >= atLeast) return left;
        }
    }
    function estimate(t, frame) {
        const price = Number(t.entry_price), qty = t.qty || t.lots * t.lot_size;
        if (Number(t.entry_premium) > 0 || !(price > 0) || !(qty > 0)) return t;
        const prem = INDEX_PREMIUM[t.symbol] || price * PER_DAY * Math.sqrt(daysToExpiry(String(t.entry_time).slice(0, 10), frame === '60minute' ? 7 : 0) + 0.5);
        const pts = Math.max(DELTA * t.pnl, -prem), gross = pts * qty;
        return { ...t, est: 1, entry_premium: prem, exit_premium: prem + pts, pnl: pts, gross_pnl_rupees: gross,
                 pnl_rupees: gross - (t.gross_pnl_rupees - t.pnl_rupees), exit_reason: `${t.exit_reason} · ≈ price` };
    }
    function defOf(x) {
        const p = x.params || {}, lots = Math.max(1, parseInt(p.lots, 10) || 1);
        const body = { ...Object.fromEntries(PARAMS.filter(k => p[k] != null).map(k => [k, p[k]])),
                       entry_start: '09:20', entry_end: '14:30', square_off: '15:15', lots };
        const frame = FRAMES.find(f => f[0] === p.timeframe) || FRAMES[0];
        return {
            id: x.key, name: `${x.symbol} · ${frame[1]}`, symbol: x.symbol, interval: frame[0], frame: frame[0],
            label: String(x.label || '').replace(/^(5m daily|1h weekly) · /, '') + (p.entry_rule === 'reversal' ? ' · reversal' : ''),
            ep: 'cpr-stack', statusEp: 'triple-supertrend/status', build: () => body,
            adapt: (t) => estimate({ ...t, lots, option_type: t.option_type || (t.side === 'SELL' || /sell|short/i.test(t.direction || '') ? 'PE' : 'CE') }, frame[0]),
            warnOf: (a) => { const s = a.summary || {}; return s.underlying_trades ? `${s.underlying_trades} of ${(a.trades || []).length + (a.event_excluded || []).length} trades have no option candles: their option price is estimated` : s.warning || (s.no_trades ? `No trades: ${s.no_trades}` : ''); },
            redoOf: (a) => (a.summary || {}).underlying_trades > 0,
        };
    }

    function make(data, spreads) {
        const P = 'bsc' + (++seq);
        const defs = data.items.map(defOf).sort((a, b) => a.symbol.localeCompare(b.symbol) || a.frame.localeCompare(b.frame));
        const of = new Map(defs.map(d => [d.id, d])), ids = defs.map(d => d.id);
        // "Only option trades" (2026-12-16, the user): on = a trade without a real option price is left out of everything here
        let onlyReal = false;
        try { onlyReal = localStorage.getItem(REAL) === '1'; } catch (e) { /* private mode */ }
        const isReal = (r) => Number(r.prem) > 0 && !r.est;
        // "Bid–offer slippage" (2026-12-16, the user; on by default): each trade pays its own option's measured gap, as a share of
        // the premium (half at the entry price, half at the exit price), in place of the one ₹ figure in the Slippage box.
        const gapOf = (symbol) => spreads && spreads.spreads[symbol];
        let byGap = !!spreads;
        try { byGap = byGap && localStorage.getItem(GAP) !== '0'; } catch (e) { /* private mode */ }
        const slipOn = (r) => {
            const g = byGap && gapOf(r.symbol), qty = r.lots * r.lotSize;
            return g ? Math.max(g.use / 100 * ((Number(r.prem) || 0) + (Number(r.xp) || 0)) / 2, 0.05) * qty : null;
        };
        const slipNow = (r) => { const v = slipOn(r); return v == null ? window.BtSlip() : v; };
        const slipKey = () => (byGap ? 'gap' + spreads.at : '') + '|' + window.BtSlip();
        // "Max gap %" (2026-12-16, the user; shown while the gap is charged) and "Min trades" (same day), 0 = off: strategies whose
        // gap, as the column shows it, is above the one or whose Trades are under the other are unticked and left out of Optimize.
        // Loosening a limit ticks back only the ones the limits unticked themselves.
        let maxGap = 0, minTrades = 0, cut = new Set(), cutAt = '';
        const tooWide = (symbol) => { const g = byGap && maxGap > 0 && gapOf(symbol); return !!g && Number(g.pct.toFixed(1)) > maxGap; };
        const tooFew = (id) => minTrades > 0 && lastCtx.status(id) === 'done' && lastCtx.rows(id).length < minTrades;
        const barred = (id) => tooWide(of.get(id).symbol) || tooFew(id);
        const onNow = () => ids.filter(lastCtx.on);
        function limit(change) {
            const on = new Set(onNow());
            if (cutAt !== [...on].join()) cut = new Set();              // ticked otherwise since (Optimize): those ticks stand
            change();
            popup.refilter();                                           // the last Optimize searched other strategies
            const want = ids.filter(id => on.has(id) || cut.has(id));
            cut = new Set(want.filter(barred));
            const keep = want.filter(id => !cut.has(id));
            cutAt = keep.join();
            popup.openOn(keep);
        }
        const inFrame = (f) => defs.filter(d => d.frame === f).map(d => d.id);

        // ── The figures ──────────────────────────────────────────────────────────────────────────────
        const perRow = new WeakMap();           // a strategy's trades → its own figures
        function figures(rows) {
            const key = slipKey();
            let f = perRow.get(rows);
            if (f && f.key === key) return f;
            f = { key, slip: 0, n: rows.length, wins: 0, net: 0, dd: 0, entry: 0, lot: 0, cap: 0, priced: 0, estCap: false };
            let hi = 0;
            rows.slice().sort((a, b) => a.entry.localeCompare(b.entry)).forEach(r => {
                const cut = slipNow(r), net = r.nb - cut, prem = Number(r.prem) || 0, cost = prem * r.lots * r.lotSize;
                f.slip += cut; f.net += net; if (net > 0) f.wins++;
                hi = Math.max(hi, f.net); f.dd = Math.max(f.dd, hi - f.net);
                f.lot = r.lotSize * r.lots;
                if (prem > 0 && !r.est) f.priced++;
                if (cost > f.cap) { f.cap = cost; f.entry = prem; f.estCap = r.est; }
            });
            f.win = f.n ? f.wins / f.n * 100 : 0;
            perRow.set(rows, f);
            return f;
        }
        // a result kept from before the estimate holds trades with no price: not counted until it has run again
        const statusOf = (ctx, id) => { const st = ctx.status(id); return st === 'done' && ctx.rows(id).some(r => !(Number(r.prem) > 0)) ? 'idle' : st; };
        // BtCapitalNeeder reads the drawdown off `nb`, before slippage; here it is taken off first, as from the profit
        const afterSlip = (rows) => rows.map(r => ({ ...r, nb: r.nb - slipNow(r) }));
        let memoKey = '', memo = null;
        function total(done, ctx) {
            const key = [slipKey(), ctx.from, ctx.to].join('|') + done.map(id => id + ctx.rows(id).length).join(',');
            if (key === memoKey) return memo;
            const lists = done.map(id => afterSlip(ctx.rows(id))), p = window.BtCapitalNeeder(lists).parts(lists.map((_, i) => i));
            const each = done.map(id => figures(ctx.rows(id))), sum = (k) => each.reduce((a, f) => a + f[k], 0);
            memoKey = key;
            return (memo = { peak: p.peak, at: p.at, dd: p.dd, cap: p.peak + p.dd, net: sum('net'), n: sum('n'), priced: sum('priced'), slip: sum('slip'), all: sum('cap') });
        }

        // ── The panel ────────────────────────────────────────────────────────────────────────────────
        let sort = 'symbol', desc = false, lastCtx = null, lastEl = null;
        const tile = (l, v, s, cls = '') => `<div class="acap-tile"><div class="acap-l">${l}</div><div class="acap-tv ${cls}">${v}</div><div class="acap-s">${s}</div></div>`;

        function bar(ctx) {
            return `<div class="acap-h bsc-bar"><span class="bsc-frames"><b>Timeframe</b>${FRAMES.map(([f, l, t]) => {
                const all = inFrame(f), on = all.filter(ctx.on).length;
                return `<label title="${t}"><input type="checkbox" data-frame="${f}"${on ? ' checked' : ''}${on && on < all.length ? ' data-mixed="1"' : ''}${all.length ? '' : ' disabled'}> ${l}
                    <small>${on && on < all.length ? `${num(on)} of ` : ''}${num(all.length)}</small></label>`; }).join('')}
                <label class="bsc-real" title="On: count only the trades bought at a real option price. Off: the other trades are counted too, at an estimated price (≈)."><input type="checkbox" data-real${onlyReal ? ' checked' : ''}> Only option trades</label>
                ${spreads ? `<label title="On: each trade pays the gap between the bid and the offer of its own stock's option. Off: every trade pays the ₹ in the Slippage box."><input type="checkbox" data-gap${byGap ? ' checked' : ''}> Bid–offer slippage</label>` : ''}
                ${byGap ? `<label class="bsc-max" title="Untick every strategy whose Bid–offer % is above this, and leave it out of Optimize. 0 = no limit. Raise it or set 0 to tick them again.">Max gap % <input type="number" data-maxgap min="0" step="0.5" value="${maxGap}"></label>` : ''}
                <label class="bsc-max" title="Untick every strategy with fewer trades than this, and leave it out of Optimize: a few winning trades can be luck. Counts the Trades column, so only real-priced trades while “Only option trades” is on. 0 = no limit.">Min trades <input type="number" data-mintrades min="0" step="1" value="${minTrades}"></label>${cut.size ? `<small>${num(cut.size)} unticked by these limits</small>` : ''}</span>
              <span>${ctx.to < today() ? `<button type="button" class="bc-pick" data-today title="These results end on ${ctx.to}. Run every ticked strategy up to today.">Results end ${ctx.to} · update to today</button>` : ''}</span></div>`;
        }

        function head(ctx) {
            const on = ids.filter(ctx.on), hero = (l, v, s) => `<div class="acap-hero"><div class="acap-main"><div class="acap-l">${l}</div><div class="acap-v">${v}</div><div class="acap-s">${s}</div></div></div>`;
            if (!on.length) return hero('Total capital needed', '—', 'Tick 5 Min, 1H or a strategy below.');
            const done = on.filter(id => statusOf(ctx, id) === 'done'), failed = on.filter(id => statusOf(ctx, id) === 'error');
            const left = on.length - done.length - failed.length, f = done.length ? total(done, ctx) : null;
            const thin = byGap ? [...new Set(done.map(id => of.get(id).symbol))].filter(s => { const g = gapOf(s); return g && g.use < g.pct; }) : [];
            const none = done.filter(id => !ctx.rows(id).length).length, whole = done.reduce((a, id) => a + ctx.all(id).length, 0);
            const sub = left ? (ctx.running ? `${num(done.length + failed.length)} of ${num(on.length)} run, so this is the figure so far` : `${strategies(left)} not run on these dates. Press ▶ Run.`)
                : onlyReal ? `${strategies(done.length - none)} at saved lots; ${num(f ? f.n : 0)} option trades`
                : `${strategies(done.length)}, each at its saved lots; all ${num(f ? f.n : 0)} trades counted`;
            const y = f && window.BtYearReturn(f.net, f.cap, ctx.from, ctx.to), out = f ? f.n - f.priced : 0;
            const why = [...new Set(failed.map(ctx.msg))];
            return `<div class="acap-hero${left ? ' busy' : ''}">
                <div class="acap-main"><div class="acap-l">Total capital needed (option entry price)</div><div class="acap-v">${f ? (out ? '≈ ' : '') + inr(f.cap) : ctx.running ? '<i class="bc-spin"></i>' : '—'}</div><div class="acap-s">${sub}</div></div>
                ${f ? `<div class="acap-eq">
                    ${tile('① Option premium open at once', inr(f.peak), f.at ? 'entry price × lot, most on ' + esc(f.at.slice(0, 16)) : 'entry price × lot')}
                    <span class="acap-op">+</span>
                    ${tile('② Drawdown buffer', inr(f.dd), 'worst fall of those trades together')}
                    <span class="acap-op acap-gap"></span>
                    ${tile('Every strategy bought together', inr(f.all), 'each one’s dearest entry × lot, added up')}
                    ${y ? tile('Net profit a year', inr(y.perYear), `${(y.x * 100).toFixed(0)} % of the total capital`, tone(y.perYear)) : ''}</div>` : ''}
              </div>
              ${byGap && f && f.n ? `<div class="bsc-gap">Slippage from the bid–offer gap: <b>${inr(f.slip / f.n)} a trade</b> on average, ${inr(f.slip)} in all, already taken off the profit and the drawdown.
                  Measured on each stock's ATM option up to ${esc(spreads.at.replace('T', ' '))}; used as a share of the premium, so older trades pay today's gap.${thin.length ? ` <b>⚠ ${esc(thin.join(', '))}</b>: hardly anyone quotes ${thin.length > 1 ? 'these options' : 'this option'} now, so ${thin.length > 1 ? 'they are' : 'it is'} charged the widest gap of the other stocks.` : ''}</div>` : ''}
              ${onlyReal && f && whole > f.n ? `<div class="bc-warn"><b>Only trades with a real option price are counted: ${num(f.n)} of ${num(whole)}.</b> The other ${num(whole - f.n)} have no option price yet${none ? `, and ${strategies(none)} ${none === 1 ? 'has' : 'have'} none at all and ${none === 1 ? 'is' : 'are'} not listed` : ''}. Those would need money too, so running every trade takes more capital than this. Untick “Only option trades” to add them at an estimated price.</div>` : ''}
              ${out ? `<div class="bc-warn"><b>${num(out)} of ${num(f.n)} trades have no real option price yet, so theirs is estimated (≈)</b> from the stock price and the days left to expiry, and their profit as half the stock's move. Capital tends to read a little high this way, and profit low. ${
                  marketHours() ? 'Open this after 15:45 to fetch real prices' : 'Opening this in the evening fetches more real prices'}; ICICI allows a limited number a day, so it can take several evenings.</div>` : ''}
              ${failed.length ? `<div class="bc-warn">${strategies(failed.length)} failed and ${failed.length === 1 ? 'is' : 'are'} not counted: ${why.slice(0, 4).map(m => {
                  const who = failed.filter(id => ctx.msg(id) === m); return `${esc(who.slice(0, 5).map(id => of.get(id).name).join(', '))}${who.length > 5 ? ` and ${who.length - 5} more` : ''} (${esc(m || 'no reason given')})`; }).join('; ')}</div>` : ''}`;
        }

        const COLS = [['symbol', 'Symbol'], ['frame', 'TF'], ['label', 'Settings'], ['n', 'Trades'], ['win', 'Win %'], ['net', 'Net P&amp;L'], ['dd', 'Max DD'],
                      ['priced', 'Option priced'], ['entry', 'Option entry ₹', 'The dearest option entry price of its trades'], ['lot', 'Lot'], ['gap', 'Bid–offer %', 'The gap between bid and offer as a share of the premium, and what it costs on one lot now, entry and exit together'], ['cap', 'Capital ₹', 'That entry price × lot: the most one trade of it costs']];
        const TEXT = ['symbol', 'frame', 'label'];
        function table(ctx) {
            const rows = defs.map(d => ({ d, symbol: d.symbol, frame: d.frame, label: d.label, gap: (gapOf(d.symbol) || {}).pct || 0, st: statusOf(ctx, d.id), f: statusOf(ctx, d.id) === 'done' ? figures(ctx.rows(d.id)) : null })).filter(x => !(onlyReal && x.f && !x.f.n));
            rows.sort((a, b) => {
                if (TEXT.includes(sort)) return (a[sort].localeCompare(b[sort]) || a.symbol.localeCompare(b.symbol) || a.frame.localeCompare(b.frame)) * (desc ? -1 : 1);
                if (sort === 'gap') return (a.gap - b.gap) * (desc ? -1 : 1);
                return (!a.f) - (!b.f) || (a.f ? (a.f[sort] - b.f[sort]) * (desc ? -1 : 1) : 0);          // not run → last either way
            });
            const wait = { running: 'running…', error: 'failed', idle: 'not run' }, on = ids.filter(ctx.on).length;
            const gapCell = (d) => { const g = gapOf(d.symbol), bad = g && g.use < g.pct; return g ? `<td class="r" title="Bid–offer gap ₹${g.gap.toFixed(2)} on a ₹${g.premium.toFixed(2)} premium (${g.pct.toFixed(1)} %) × ${num(g.lot)} lot · ${esc(g.expiry)} expiry · ${g.n} readings${bad ? `. Hardly anyone quotes this option now, so it cannot really be traded at this price; its trades are charged ${g.use.toFixed(1)} %, the widest gap of the quoted stocks` : ''}"${bad ? ' style="color:#dc2626"' : ''}>${bad ? '⚠ ' : ''}${g.pct.toFixed(1)}% <small>${inr(g.rupees)}</small></td>` : '<td class="r">—</td>'; };
            const cells = (f, d) => `<td class="r">${num(f.n)}</td>` + (f.n ? `<td class="r">${f.win.toFixed(0)}%</td><td class="r ${tone(f.net)}">${inr(f.net)}</td><td class="r">${inr(f.dd)}</td>
                <td class="r${f.priced < f.n ? ' bc-neg' : ''}">${f.priced} / ${f.n}</td><td class="r">${f.estCap ? '≈ ' : ''}${f.entry.toFixed(2)}</td><td class="r">${num(f.lot)}</td>${gapCell(d)}<td class="r"><b>${f.estCap ? '≈ ' : ''}${inr(f.cap)}</b></td>`
                : '<td colspan="8" class="r acap-dim">no trades on these dates</td>');
            return `<div class="acap-h"><h4>Every strategy <small>${num(on)} of ${num(ids.length)} ticked${onlyReal && rows.length < ids.length ? `, ${num(rows.length)} with option trades listed` : ''}; untick one to see the total without it</small></h4></div>
              <div class="bc-scroll acap-list"><table class="bc-tbl acap-tbl"><thead><tr><th></th>${COLS.map(([k, l, t], i) =>
                `<th class="bc-sortable${i > 2 ? ' r' : ''}${sort === k ? ' on ' + (desc ? 'desc' : 'asc') : ''}" data-sort="${k}"${t ? ` title="${t}"` : ''}>${l}<em></em></th>`).join('')}</tr></thead>
                <tbody>${rows.map(({ d, st, f }) => `<tr class="${ctx.on(d.id) ? 'on' : 'off'}"><td><input type="checkbox" data-one="${esc(d.id)}"${ctx.on(d.id) ? ' checked' : ''} aria-label="Count ${esc(d.name)}"></td>
                  <td><b>${esc(d.symbol)}</b></td><td>${FRAMES.find(x => x[0] === d.frame)[1]}</td><td>${esc(d.label)}</td>${f ? cells(f, d) : `<td colspan="9" class="r acap-dim" title="${esc(ctx.msg(d.id))}">${wait[st] || ''}</td>`}</tr>`).join('')}</tbody></table></div>
              <div class="acap-h"><h4>The merged book</h4></div>`;
        }

        function draw(el, ctx) {
            lastCtx = ctx; lastEl = el;
            if (!el.dataset.wired) wire(el);
            try { localStorage.setItem(DATES, JSON.stringify({ from: ctx.from, to: ctx.to })); } catch (e) { /* private mode */ }
            const box = document.getElementById(P + 'Slip').closest('label');
            box.style.display = byGap ? 'none' : '';            // not read while the gap is
            const was = el.querySelector('.acap-list'), top = was ? was.scrollTop : 0, left = was ? was.scrollLeft : 0;
            el.innerHTML = bar(ctx) + head(ctx) + table(ctx);
            el.querySelectorAll('input[data-mixed]').forEach(i => { i.indeterminate = true; });
            const now = el.querySelector('.acap-list'); now.scrollTop = top; now.scrollLeft = left;
        }
        const tick = (want, yes) => {                // runs what is missing
            const set = new Set(want), was = onNow().join(), keep = ids.filter(id => set.has(id) ? yes : lastCtx.on(id));
            if (cutAt === was) { want.forEach(id => cut.delete(id)); cutAt = keep.join(); }
            popup.openOn(keep);
        };
        // a whole timeframe: ticking it leaves the strategies outside Max gap % / Min trades unticked
        const tickFrame = (f, yes) => {
            const all = inFrame(f), wide = all.filter(barred);
            tick(yes ? all.filter(id => !wide.includes(id)) : all, yes);
            if (yes && wide.length) { wide.filter(id => !lastCtx.on(id)).forEach(id => cut.add(id)); cutAt = onNow().join(); draw(lastEl, lastCtx); }
        };
        function wire(el) {
            el.dataset.wired = '1';
            el.addEventListener('change', (e) => {
                const { frame, one } = e.target.dataset;
                const which = 'maxgap' in e.target.dataset ? 'data-maxgap' : 'mintrades' in e.target.dataset ? 'data-mintrades' : '';
                if (which) {
                    const here = document.activeElement === e.target, v = Math.max(0, parseFloat(e.target.value) || 0);
                    limit(() => { if (which === 'data-maxgap') maxGap = v; else minTrades = Math.round(v); });
                    if (here) el.querySelector(`[${which}]`)?.focus();
                    return;
                }
                if ('gap' in e.target.dataset) {
                    const yes = e.target.checked;
                    if (!yes && maxGap) limit(() => { maxGap = 0; });    // its box goes with it
                    byGap = yes;
                    try { localStorage.setItem(GAP, byGap ? '1' : '0'); } catch (err) { /* private mode */ }
                    popup.refilter();
                    return;
                }
                if ('real' in e.target.dataset) {
                    const yes = e.target.checked;
                    try { localStorage.setItem(REAL, yes ? '1' : '0'); } catch (err) { /* private mode */ }
                    if (minTrades) limit(() => { onlyReal = yes; });     // the trades it counts have changed
                    else { onlyReal = yes; popup.refilter(); }
                    return;
                }
                if (frame) tickFrame(frame, e.target.checked); else if (one) tick([one], e.target.checked);
            });
            el.addEventListener('click', (e) => {
                const th = e.target.closest('[data-sort]');
                if (th) {
                    const k = th.dataset.sort;
                    desc = k === sort ? !desc : !TEXT.includes(k);
                    sort = k; draw(el, lastCtx);
                } else if (e.target.closest('[data-today]')) {
                    document.getElementById(P + 'To').value = today();
                    popup.openOn(ids.filter(lastCtx.on));
                }
            });
        }
        const was = stored(), first = defs.length ? data.items.map(x => x.start_date).filter(Boolean).sort()[0] : '';
        const popup = window.BtGroupCombined({
            prefix: P, defs, title: '🧩 Combined — CPR Stack', basis: 'net', from: was.from || first || '2023-01-01', to: was.to || today(),
            subtitle: 'Every saved CPR Stack strategy, BACKTESTed on its saved settings and merged into one book. This popup keeps its own copy of the list.',
            lazy: true, loading: true, cache: true, poll: 400, deploy: false, dropUnticked: true, hide: ['Basis', 'CapBtn'],
            // a result kept from before the estimate has trades with no price at all: it runs again once, at any hour
            redoNow: (s) => s.all.some(r => !(Number(r.prem) > 0)) || !marketHours() && (marketHours(s.at) || Date.now() - s.at > 6 * 3600000),
            slip: slipOn, slipKey,
            keep: (r) => !onlyReal || isReal(r),
            // three searches (2026-12-16, the user), over the very trades the total above counts: every strategy, the estimated (≈)
            // trades with it. With only ~50 of 400 searched at first, ticking nearly all of them beat Optimize's best. "Only option
            // trades" searches the strategies with real prices for 90 % of their trades: one priced on 1 trade of 29 says nothing.
            optGroups: [...FRAMES.map(([f, l]) => ({ label: l, ids: inFrame(f) })), { label: '5 Min + 1H', ids }],
            bestReturn: true,
            optRows: (rows, all) => { if (all.length && tooWide(all[0].symbol) || rows.length < minTrades) return null; return !onlyReal || all.filter(isReal).length >= all.length * 0.9 ? afterSlip(rows) : null; },
            get optSkip() { return [onlyReal && 'under 90 % of their trades have a real option price yet', byGap && maxGap && `their bid–offer gap is above ${maxGap} %`, minTrades && `they have under ${minTrades} trades`].filter(Boolean).join(', or '); },
            runLabel: '▶ Run', runTitle: 'Run the ticked strategies on these dates. What has already run is read back.',
            csvName: 'combined_cpr_stack.csv', top: draw,
        });
        return { sig: JSON.stringify(data.items.map(x => x.key)), open: () => popup.openOn(lastCtx ? ids.filter(lastCtx.on) : ids), remove: popup.remove };
    }

    async function ask() {
        const r = await fetch(URL), d = await r.json().catch(() => ({}));
        if (r.status === 404) throw new Error('the app has to be restarted once to load this feature');
        if (!r.ok || !d.success) throw new Error(d.error || `HTTP ${r.status}`);
        return d;
    }

    window.BtSavedCombined = { async open() {
        if (asking) return;
        asking = true;
        try {
            const data = await ask();
            const spreads = await fetch(SPREADS, { cache: 'no-cache' }).then(r => r.ok ? r.json() : null).catch(() => null);
            if (!data.items.length) { window.showNotification?.('No saved CPR Stack strategy yet: press ☆ on a Find Best Params row first', 'warning'); return; }
            if (box && box.sig !== JSON.stringify(data.items.map(x => x.key))) { await box.remove(); box = null; }
            if (!box) box = make(data, spreads);
        } catch (e) {
            window.showNotification?.(`Combined could not open: ${e.message || e}`, 'error');
            return;
        } finally { asking = false; }
        box.open();
    } };
})();
