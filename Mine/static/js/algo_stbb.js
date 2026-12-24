/* algo_stbb.js — Algo page: the seven
   Simple Trader tabs ('simple-1'..'simple-7'): the Backtest page's strategies run live on index
   options. One set of functions; every function takes the tab key. */
'use strict';

// key → DOM id prefix (p), API base, index and env-flag prefix. The state is per tab.
const _STBB = {};
for (let n = 1; n <= 7; n++) {
    _STBB['simple-' + n] = { p: 'sim' + n, api: '/api/algo/simple-trader-' + n, sym: n > 5 ? 'SENSEX' : 'NIFTY', pfx: 'ST' + n, simple: true, group: 'simple', fut: n === 4 || n === 5 };
}
// The ST Touch Break group (strategies 8-15 on NIFTY, 19-31 on SENSEX, of the same engine), one sub-tab each
// under its index's row. The list is the page's (window.MINE_TABS, from simple_trader_live_engine.MINE_TABS);
// 8 is 'mine-nifty'. Each index is its own group, so only the open index's tabs poll.
(window.MINE_TABS || []).forEach((m, i) => {
    const sym = m.symbol || 'NIFTY';
    _STBB[m.key] = { p: m.p, api: '/api/algo/simple-trader-' + m.n, sym, pfx: 'ST' + m.n, simple: true,
                     group: 'mine-' + sym, label: `ST Touch Break · ${m.serial || i + 1}. ${m.tab}`, touch: true };
});
// The Hull Suite group: the /backtest 🌀 Hull Suite ★ rows (strategies 16-18 and 67-68 of the same chassis), window.HULL_TABS.
(window.HULL_TABS || []).forEach((m, i) => {
    _STBB[m.key] = { p: m.p, api: '/api/algo/simple-trader-' + m.n, sym: 'NIFTY', pfx: 'ST' + m.n, simple: true,
                     group: 'hull', label: `Hull Suite · ${i + 1}. ${m.tab}`, hull: true };
});
// The 3 SuperTrend group: the /backtest 🟢 3 SuperTrend ★ rows (strategies 54-60 SENSEX, 61 NIFTY, 62-66 BANKNIFTY), window.TST_TABS;
// one group per index, as ST Touch Break's, so a sub-tab loads its own index's tabs.
(window.TST_TABS || []).forEach((m, i) => {
    _STBB[m.key] = { p: m.p, api: '/api/algo/simple-trader-' + m.n, sym: m.symbol || 'SENSEX', pfx: 'ST' + m.n, simple: true,
                     group: 'tst-' + (m.symbol || 'SENSEX'), label: `3 SuperTrend · ${m.serial || i + 1}. ${m.tab}`, tst: true };
});
// The ALL Indicators group: the /backtest 🎓 ALL Indicators ★ group's intraday rows (strategies 70-73), window.SAI_TABS.
(window.SAI_TABS || []).forEach((m, i) => {
    _STBB[m.key] = { p: m.p, api: '/api/algo/simple-trader-' + m.n, sym: 'NIFTY', pfx: 'ST' + m.n, simple: true,
                     group: 'sai', label: `ALL Indicators · ${i + 1}. ${m.tab}`, sai: true };
});
// 🏆 All-round #1 (specs 74-110): one tab, 37 copies of every family. Each sub-tab keeps its family's
// rule line and fields (`kind`); `solo` = only the open sub-tab polls (37 at once would be 7 requests a second).
// ⭐ Best score #1 (specs 111-139) the same way: window.PF_SETS holds every portfolio tab, `group` = its id.
(window.PF_SETS || []).forEach(s => s.tabs.forEach(m => {
    _STBB[m.key] = { p: m.p, api: '/api/algo/simple-trader-' + m.n, sym: m.symbol || 'NIFTY', pfx: 'ST' + m.n, simple: true,
                     group: s.id, solo: true, label: `${s.title} · ${m.serial}. ${m.family} · ${m.tab}`,
                     touch: m.kind === 'mine', hull: m.kind === 'hull', tst: m.kind === 'tst', sai: m.kind === 'sai',
                     fut: m.source === 4 || m.source === 5 };
}));
Object.values(_STBB).forEach(c => Object.assign(c, { timer: null, mode: null, book: 'all', history: [] }));

const _stbbEl = (c, id) => document.getElementById(c.p + id);
const _stbbLabel = (c, key) => c.label || (c.simple ? 'Simple Trader ' + key.split('-')[1] : 'ST + BB + RSI ' + c.sym);

function _stbbClearTimers() {
    clearTimeout(_stbbAllTimer); _stbbAllRun++;      // a read still under way for the view just left draws nothing
    Object.values(_STBB).forEach(c => { clearTimeout(c.timer); c.timer = null; });
}

// ── All strategies (2026-12-24) ──────────────────────────────────────────────
// A tab opens on every strategy's trades together (it used to open on strategy 1, which may never have traded, beside
// a total of all of them). Shown in the first strategy's panel; a row of the list opens that strategy alone.
const _stbbAllOff = new Set();          // groups looking at one strategy
let _stbbAllTimer = null, _stbbAllRun = 0;
const _stbbMembers = group => Object.keys(_STBB).filter(k => _STBB[k].group === group);
const _stbbIsAll = key => { const g = _STBB[key].group; return !_stbbAllOff.has(g) && _stbbMembers(g)[0] === key; };
const _stbbIstToday = () => new Date(Date.now() + 330 * 60000).toISOString().slice(0, 10);
function _stbbShowAll(key) { const g = _STBB[key].group; _stbbAllOff.delete(g); algoSwitch(_stbbMembers(g)[0]); }
function _stbbShowOne(key) { _stbbAllOff.add(_STBB[key].group); algoSwitch(key); }

function _stbbMarkView(key) {
    const sh = document.querySelector('#algo-' + key + '-panel .agx-shell');
    if (!sh) return;
    const all = _stbbIsAll(key);
    sh.classList.toggle('agx-all', all);
    sh.querySelectorAll('.agx-row').forEach(r => {
        r.classList.toggle('on', !all && r.dataset.key === key);
        const c = _STBB[r.dataset.key];
        if (c && !c.strat) c.strat = `${r.querySelector('i').textContent}. ${r.querySelector('b').textContent.trim()}`;
    });
    const total = sh.querySelector('.agx-total');
    if (total) total.setAttribute('aria-pressed', String(all));
}

// Every strategy's day and history are read on opening; then each 5 s only a strategy in a trade or whose trade count
// changed, and once a minute every day again (a missed or refused entry is in no count).
async function _stbbLoadAll(key) {
    clearTimeout(_stbbAllTimer);
    const run = ++_stbbAllRun, home = _STBB[key], keys = _stbbMembers(home.group);
    let ov = null;
    try { ov = await window.StratBrokers.load(false, 4500); } catch (e) { /* read them by the last known marks */ }
    if (run !== _stbbAllRun) return;
    const by = {};
    ((ov && ov.strategies) || []).forEach(s => { by[s.n] = Object.entries(s.today || {}).map(([a, t]) => [a, t.trades, !!t.open]); });
    const full = Date.now() - (home.allAt || 0) > 60000, jobs = [];
    keys.forEach(k => {
        const c = _STBB[k], acc = by[+c.pfx.slice(2)], mark = acc ? JSON.stringify(acc) : c.mark;
        const moved = mark !== c.mark, open = (acc || []).some(a => a[2]);
        const get = what => fetch(c.api + what).then(r => r.json()).then(d => { if (!d.success) throw new Error(d.error); return d; });
        if (full || moved || open || c.dayBad) jobs.push(() => get('/status').then(d => {
            c.day = (d.state || {}).day || null; c.dayBad = false; if (d.symbol) c.sym = d.symbol;
        }, () => { c.dayBad = true; }));
        if (!c.histOk || moved || _stbbUnbooked(c)) jobs.push(() => get('/history').then(d => { c.history = d.trades || []; c.histOk = true; c.mark = mark; },
                                                                  () => { c.histOk = false; }));
    });
    const next = async () => { while (jobs.length && run === _stbbAllRun) await jobs.shift()(); };
    await Promise.all(Array.from({ length: 6 }, next));
    if (run !== _stbbAllRun) return;
    if (full) home.allAt = Date.now();
    home.allReady = true;
    _stbbRenderAll(key);
    _stbbAllTimer = setTimeout(() => _stbbLoadAll(key), 5000);
}

// a trade closed today that its history does not have yet: it is booked a moment after the sell
function _stbbUnbooked(c) {
    const d = c.day && String(c.day.date || '').slice(0, 10);
    if (!d || d !== _stbbIstToday()) return false;
    return (c.day.trades || []).filter(t => t.status === 'closed').length > c.history.filter(t => t.date === d).length;
}
const _stbbRefresh = key => _stbbIsAll(key) ? (_STBB[key].allAt = 0, Promise.all([_stbbFetchStatus(key), _stbbLoadAll(key)])) : _stbbFetchStatus(key);

// Today = trades bought, and entries missed or refused; a setup that only armed or expired is on its own strategy's page.
const _STBB_ALL_STATUS = ['open', 'closed', 'missed', 'failed'];
function _stbbAllToday(keys, today) {
    return keys.flatMap(k => {
        const c = _STBB[k], day = c.day;
        if (!day || String(day.date || '').slice(0, 10) !== today) return [];
        return _stbbTodayRows(c, (day.trades || []).filter(t => _STBB_ALL_STATUS.includes(t.status))).map(r => Object.assign(r, { strat: c.strat }));
    }).sort((a, b) => String(a.entry_time || a.signal_bar || '').slice(-8).localeCompare(String(b.entry_time || b.signal_bar || '').slice(-8)));
}
function _stbbAllHistory(keys) {
    const at = t => `${t.date || ''} ${t.exit_time || ''}`;
    return keys.flatMap(k => _STBB[k].history.map(t => Object.assign({}, t, { strat: _STBB[k].strat }))).sort((a, b) => at(b).localeCompare(at(a)));
}
function _stbbRenderAll(key) {
    const c = _STBB[key], keys = _stbbMembers(c.group);
    if (!c.allReady) {
        _stbbEl(c, 'Trades').innerHTML = _stbbEl(c, 'HistBody').innerHTML = '<div class="ag-empty">Loading…</div>';
        _stbbEl(c, 'Spot').textContent = _stbbEl(c, 'HistSummary').textContent = '';
        return;
    }
    const bad = f => { const n = keys.filter(k => f(_STBB[k])).length; return n ? `${n} of ${keys.length} strategies could not be read — trying again` : ''; };
    _stbbEl(c, 'Spot').textContent = bad(x => x.dayBad);
    _stbbDrawTrades(c, _stbbAllToday(keys, _stbbIstToday()), true);
    _stbbRenderHistory(c);
    const miss = bad(x => !x.histOk);
    if (miss) _stbbEl(c, 'HistSummary').textContent += (_stbbEl(c, 'HistSummary').textContent ? ' · ' : '') + miss;
}

// Called by algoSwitch for any sub-tab of the top tab. All of that tab's sub-tabs load (and keep
// refreshing) together, so switching between them shows data already in the DOM instead
// of waiting on a fresh fetch. `key` is only the one the user is looking at.
const _stbbGroupOpen = () => Object.keys(_STBB).some(k => document.getElementById('algo-' + k + '-panel')?.classList.contains('active'));
function _stbbActivate(key) {
    if (_stbbMembers(_STBB[key].group)[0] !== key) _stbbAllOff.add(_STBB[key].group);
    _stbbMarkView(key);
    if (_stbbIsAll(key)) {
        _stbbRenderAll(key);
        _stbbFetchStatus(key);      // the header: Live / Paper, Brokers, Start all
        _stbbLoadAll(key);
        return;
    }
    // the sub-tabs of one top tab load together; the other group's are not fetched
    Object.keys(_STBB).filter(k => _STBB[k].group === _STBB[key].group && (!_STBB[key].solo || k === key))
        .forEach(k => { _stbbFetchStatus(k); _stbbFetchHistory(k); });
}

function _stbbEsc(s) {
    return String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

const _stbbNum = v => v == null ? '—' : Number(v).toLocaleString('en-IN', { maximumFractionDigits: 2 });
const _stbbInr = v => v == null ? '—' : (v < 0 ? '−' : '') + '₹' + Math.abs(Math.round(v)).toLocaleString('en-IN');

// ── Status ───────────────────────────────────────────────────────────────────

function _stbbFetchStatus(key) {
    const c = _STBB[key];
    clearTimeout(c.timer);
    return fetch(c.api + '/status')
        .then(r => r.json())
        .then(d => { if (d.success) _stbbRender(c, key, d); })
        .catch(() => {})
        .finally(() => {
            if (_stbbGroupOpen())
                c.timer = setTimeout(() => _stbbFetchStatus(key), 5000);
        });
}

function _stbbRender(c, key, d) {
    const s = d.settings || {};
    c.mode = s.mode;
    const badge = _stbbEl(c, 'ModeBadge');
    // Since 2026-12-08 the brokers decide: none assigned = PAPER, one or more = LIVE there (strategy_brokers.js).
    badge.textContent = s.mode === 'live' ? (d.live_armed ? 'LIVE' : 'LIVE — LOTS MISSING') : 'PAPER';
    badge.className = 'dg-badge ' + (s.mode === 'live' ? (d.live_armed ? 'dg-badge--neg' : 'dg-badge--warn') : 'dg-badge--info');

    const run = _stbbEl(c, 'RunBadge');
    run.className = 'ag-badge ' + (d.running ? 'active' : 'inactive');
    _stbbEl(c, 'RunBadgeText').textContent = d.running ? 'Running' : (s.enabled ? 'Idle' : 'Stopped');

    const set = (id, v) => { const el = document.getElementById(id); if (el && document.activeElement !== el) el.value = v; };
    if (d.symbol) c.sym = d.symbol;
    set(c.p + 'Direction', s.direction); set(c.p + 'MaxTrades', s.max_trades); set(c.p + 'Premium', Math.round(s.premium));
    set(c.p + 'SlPct', s.sl_pct); set(c.p + 'TslX', s.tsl_x); set(c.p + 'TslY', s.tsl_y);
    if (c.touch) { set(c.p + 'StPeriod', s.st_period); set(c.p + 'StMult', s.st_mult); set(c.p + 'MinWick', s.min_wick_pct); set(c.p + 'MinBody', s.min_body_pct); set(c.p + 'OutsideBar', s.outside_bar); set(c.p + 'StopTouch', s.stop_touch ? 1 : 0); }
    _stbbEl(c, 'Sizing').textContent =
        `Brokers are common to the tab: none = PAPER (${d.paper_lots} lot(s) a trade); each broker added trades every strategy of the tab LIVE there at its lots, from the next entry. An open position is still sold where it was bought.`;
    if (c.tst) {
        const dir = s.direction === 'both' ? 'BUY (CE) and SELL (PE)' : (s.direction === 'short' ? 'SELL (PE) only' : 'BUY (CE) only');
        _stbbEl(c, 'Rule').textContent = `${d.rule || ''} · ≈${Math.round(s.premium)} premium · ${dir}`
            + ` · touch tol ${s.tol_pct}% · min wick ${s.min_wick_pct}% · colour ${s.color} · signal +${s.confirm_days} · break ≤ ${s.break_days} candle(s)`
            + ` · buffer ${s.buffer_pct}% · ${s.rr ? 'target ' + s.rr + ' R' : 'no target'}`
            + (s.sl_pct ? ` · premium stop-loss ${s.sl_pct}% under the fill` : ' · no premium stop: the (10,4) line, the entry-candle check and the target are watched here and sold at market — nothing rests at the broker')
            + ` · up to ${s.max_trades} trade(s) a day`;
    } else if (c.hull) {
        _stbbEl(c, 'Rule').textContent = `${d.rule || ''} · ≈${Math.round(s.premium)} premium`
            + (s.sl_pct ? ` · premium stop-loss ${s.sl_pct}% under the fill` : ' · no premium stop: the index stop / target are watched here (every 1-5 s and each closed minute) and sold at market — nothing rests at the broker')
            + (s.tsl_x && s.tsl_y ? `, trailing +${s.tsl_y}% of entry per +${s.tsl_x}% risen` : '')
            + ` · direction ${s.direction} · up to ${s.max_trades} trade(s) a day`;
    } else if (c.touch) {
        const dir = s.direction === 'both' ? 'BUY (CE) and SELL (PE)' : (s.direction === 'short' ? 'SELL (PE) only' : 'BUY (CE) only');
        const atClose = s.min_body_pct > 0 || s.outside_bar === 'close';
        _stbbEl(c, 'Rule').textContent = `${s.bar || 3}-minute ${c.sym || 'NIFTY'} candles, entries ${s.entry_start || '10:00'}–${s.entry_end || '15:14'} · SuperTrend(${s.st_period}, ${s.st_mult}) · ${dir}, ${({ through: 'Through', both: 'Bounce + Through' })[s.modes] || 'Bounce'}: a candle whose wick touches the line `
            + (s.touch_tol_pct ? `(within ${s.touch_tol_pct}% of it) ` : '')
            + `(wick ≥ ${s.min_wick_pct}% of its range) and closes on the trend side arms the NEXT candle`
            + (s.modes === 'through' ? ' for a break THROUGH the line (the touch low for a sell under an uptrend, the high for a buy under a downtrend); '
               : s.modes === 'both' ? ' for a break away from the line or through it, whichever the direction takes; ' : '; ')
            + (atClose ? `if that candle breaks the touch candle's high (low for a sell)${s.min_body_pct > 0 ? ` and closes the way it broke with a body ≥ ${s.min_body_pct}% of its range` : ''}`
                         + `${s.outside_bar === 'close' ? ' (breaking both sides: the side it closes on)' : ''}, the order goes out at its CLOSE`
                       : `the order goes out the moment the index trades through the touch candle's high (low for a sell)`)
            + ` · ≈${Math.round(s.premium)} premium · exit when a candle ${s.stop_touch ? 'trades through' : 'closes beyond'} the SuperTrend line, `
            + `no target, square-off ${s.exit_cutoff || '15:14'}` + (s.sl_pct ? ` · premium stop-loss ${s.sl_pct}% under the fill` : ', no premium stop')
            + (s.tsl_x && s.tsl_y ? `, trailing +${s.tsl_y}% of entry per +${s.tsl_x}% risen` : '') + ` · up to ${s.max_trades} trade(s) a day`
            + (s.modes && s.modes !== 'bounce' ? ` · a Through whose break candle closes with the SuperTrend still against it is out at that close` : '');
    } else if (c.sai) {
        _stbbEl(c, 'Rule').textContent = `${d.rule || ''}`
            + (s.sl_pct ? ` · live: premium stop-loss ${s.sl_pct}% under the fill` : ' · no premium stop')
            + (s.tsl_x && s.tsl_y ? `, trailing +${s.tsl_y}% of entry per +${s.tsl_x}% risen` : ', no trail')
            + ` · up to ${s.max_trades} trade(s) a day, re-entering on the next signal after a stop`
            + (d.live_armed && s.backstop_pct ? ` · broker SL-M rests at the initial stop` : '');
    } else if (c.simple) {
        _stbbEl(c, 'Rule').textContent = `${d.rule || ''} · stop-loss ${s.sl_pct}% under the fill`
            + (s.tsl_x && s.tsl_y ? `, trailing +${s.tsl_y}% of entry per +${s.tsl_x}% risen` : ', no trail')
            + ` · up to ${s.max_trades} trade(s) a day, re-entering on the next signal after a stop · square-off 15:14`
            + (d.live_armed && s.backstop_pct ? ` · broker SL-M rests at the initial stop` : '');
    } else _stbbEl(c, 'Rule').textContent =
        `3-minute candles · RSI(${s.rsi_len}) ${s.rsi_level}/${100 - s.rsi_level} · SuperTrend(${s.st_len}, ${s.st_mult}) · BB(${s.bb_len}, ${s.bb_mult}) · R1/S1 of yesterday · `
        + `no target, no stop — exits when SuperTrend turns against the trade, square-off 15:14`
        + (s.backstop_pct ? ` · broker backstop SL-M ${s.backstop_pct}% below the fill` : '');

    if (window.AgxRule) window.AgxRule(_stbbEl(c, 'Rule'));   // the Rule card's labelled rows (algo_rail.js)

    // the same ₹ in the strategy list, the tab bar and the set bar (strategy_brokers.js's one shared overview) —
    // patched before setBar below reads it, so the set bar's ₹ is this poll's too
    if (window.StratBrokers && window.StratBrokers.patchToday) window.StratBrokers.patchToday(+c.pfx.slice(2), (d.state || {}).day);
    if (window.StratBrokers) {
        // every tab is one broker set (2026-12-08): ▶ Start all / ■ Stop all in the header act on all of its strategies
        window.StratBrokers.setBar(_stbbEl(c, 'SetBar'), c.group, () => _stbbFetchStatus(key), _stbbEl(c, 'SetAct'));
        // the Brokers card's chips — on a portfolio tab they add / remove a broker for every strategy of it
        window.StratBrokers.chips(_stbbEl(c, 'Accounts'), +c.pfx.slice(2), d.accounts || [], () => _stbbFetchStatus(key));
    }

    const st = d.state || {};
    _stbbEl(c, 'LastUpd').textContent = st.updated ? 'updated ' + st.updated : '';
    if (_stbbIsAll(key)) return;        // its Today and Trade History are every strategy's (_stbbRenderAll)
    // the index is only quoted while a trade is on, so without one this says which candle was last read
    const read = st.day && String(st.day.last_bar || '').slice(0, 10) === _stbbIstToday() ? st.day.last_bar.slice(11, 16) : '';
    _stbbEl(c, 'Spot').textContent = st.spot ? `${c.sym}${c.fut ? ' spot' : ''} ${_stbbNum(st.spot)}` : read ? `Last closed candle ${read}` : (st.day ? (c.simple ? 'Waiting for the first closed candle' : 'Waiting for the first 3-minute candle (09:18)') : '');
    _stbbRenderTrades(c, (st.day && st.day.trades) || []);
    const log = (st.log || []).slice(-30).reverse();
    _stbbEl(c, 'Log').innerHTML = log.map(l => `<div><b>${_stbbEsc(l.t)}</b> ${_stbbEsc(l.text)}</div>`).join('');
}

const _STBB_STATUS = { open: ['In trade', 'info'], closed: ['Closed', 'neutral'], missed: ['Missed', 'neg'], failed: ['Not filled', 'neg'],
                       armed: ['Armed', 'info'], expired: ['Not triggered', 'neutral'], invalidated: ['Stop first', 'neutral'] };

// Round-trip brokerage by lots — the same table as the engine's brokerage_for (and the Backtest
// page's calcBrokeragePerTrade); used only for a leg written before legs carried their own.
function _stbbCharges(lots) {
    const n = Math.max(1, Number(lots) || 1);
    return ({ 1: 103, 2: 158, 3: 213, 4: 268, 5: 330 })[n] ?? 330 + (n - 5) * 62;
}

// One row per ACCOUNT: two brokers are two orders, filled at their own second and price and
// each paying its own brokerage, so they are never folded into one line.
function _stbbTodayRows(c, trades) {
    const rows = [];
    trades.forEach(t => {
        const legs = Object.values(t.legs || {});
        const base = { leg: t.option ? `${c.sym} ${t.option.strike} ${t.option.type}` : '—' };
        if (!legs.length) {
            rows.push(Object.assign({}, t, base, { acct: '—', lots: '—', in_: null, out_: null, charges: null, gross: null, pnl_inr: null }));
            return;
        }
        legs.forEach((l, i) => {
            const traded = l.entry != null && (l.qty || l.lots) && !(l.error && !l.qty);
            const gross = l.pnl != null ? l.pnl : (l.mtm != null ? l.mtm : null);
            const charges = traded ? (l.charges != null ? l.charges : _stbbCharges(l.lots)) : null;
            rows.push(Object.assign({}, t, base, {
                n: legs.length > 1 ? `${t.n}${String.fromCharCode(97 + i)}` : t.n,
                acct: l.name || '—',
                lots: l.lots ?? '—',
                in_: traded ? `${_stbbNum(l.entry)} @ ${l.entry_time || t.entry_time || ''}` : (l.error || '—'),
                out_: l.exit != null ? `${_stbbNum(l.exit)} @ ${l.exit_time || t.exit_time || ''}`
                    : (l.open && l.ltp != null ? `${_stbbNum(l.ltp)} (live)` : (traded ? '…' : '—')),
                stop: l.backstop != null && t.stop == null ? l.backstop : t.stop,
                charges,
                gross,
                pnl_inr: gross != null ? gross - (charges || 0) : null,
            }));
        });
    });
    return rows;
}
const _stbbRenderTrades = (c, trades) => _stbbDrawTrades(c, _stbbTodayRows(c, trades), false);
function _stbbDrawTrades(c, rows, all) {
    _stbbEl(c, 'Trades').innerHTML = DataGrid.render({
        rows, empty: all ? 'No trade yet today in any strategy' : 'No signal yet today',
        columns: [
            all ? { key: 'strat', label: 'Strategy', strong: true } : { key: 'n', label: '#' },
            { key: 'status', label: 'Status', format: v => (_STBB_STATUS[v] || [v])[0], badge: v => (_STBB_STATUS[v] || [, 'neutral'])[1] },
            { key: 'mode', label: 'Book', format: v => v ? v.toUpperCase() : '—', badge: v => v === 'live' ? 'neg' : 'info' },
            { key: 'type', label: 'Side', tone: v => v === 'Short' ? 'neg' : 'pos', strong: true },
            // the signal is on the strategy's own page: here the row has to end at Net P&L without scrolling
            ...(all ? [] : [{ key: 'signal_bar', label: 'Signal candle', format: v => (v || '').slice(11, 16) }, c.tst ? { key: 'signal', label: 'Level · (10,4) line · target', format: (v, t) => v ? `${_stbbNum(t.level)} · ${_stbbNum(t.stop_line)}${t.target != null ? ' · ' + _stbbNum(t.target) : ''}` : '—' } :
            c.hull ? { key: 'signal', label: 'Level · stop · target', format: (v, t) => v ? `${_stbbNum(t.level)} · ${_stbbNum(t.cur_stop ?? t.stop)}${t.be_done ? ' (cost)' : ''}${t.target != null ? ' · ' + _stbbNum(t.target) : ''}` : '—' } :
            c.touch ? { key: 'signal', label: 'Touch · level', format: v => v ? `ST ${_stbbNum(v.supertrend)} · level ${_stbbNum(v.level)}` : '—' }
                    : { key: 'signal', label: 'RSI · close', format: v => v ? `${v.rsi ?? '—'} · ${_stbbNum(v.close)}` + (v.pivot ? ` (${v.pivot} ${_stbbNum(v.pivot_level)})` : '') : '—' }]),
            { key: 'index_entry', label: c.fut && !all ? 'Future in' : 'Index in', format: (v, t) => v == null ? '—' : `${_stbbNum(v)} @ ${t.entry_time || ''}` },
            { key: 'leg', label: 'Option' },
            { key: 'acct', label: 'Account', strong: true },
            { key: 'lots', label: 'Lots' },
            { key: 'in_', label: 'Bought @', format: v => v || '—' },
            { key: 'out_', label: 'Sold @', format: v => v || '—' },
            ...(c.simple && !all ? [{ key: 'stop', label: 'Stop', format: (v, t) => v == null ? '—' : _stbbNum(v) }] : []),
            { key: 'result', label: 'Exit', format: (v, t) => v ? `${v} @ ${t.exit_time || ''}${all ? '' : ` (index ${_stbbNum(t.index_exit)})`}` : (t.error || '—') },
            { key: 'gross', label: 'Gross', format: v => v == null ? '—' : DataGrid.inr(v), tone: DataGrid.sign },
            { key: 'charges', label: 'Charges', format: _stbbInr },
            { key: 'pnl_inr', label: 'Net P&L', strong: true, format: v => v == null ? '—' : DataGrid.inr(v), tone: DataGrid.sign },
        ],
    });
}

// ── History ──────────────────────────────────────────────────────────────────

function _stbbFetchHistory(key) {
    const c = _STBB[key];
    fetch(c.api + '/history')
        .then(r => r.json())
        .then(d => { if (d.success) { c.history = d.trades || []; if (!_stbbIsAll(key)) _stbbRenderHistory(c); } })
        .catch(() => {});
}

function _stbbSetBook(key, book) {
    const c = _STBB[key];
    c.book = book;
    document.querySelectorAll('#' + c.p + 'BookTabs .rtp-period-tab').forEach(b => b.classList.toggle('active', b.dataset.book === book));
    _stbbRenderHistory(c);
}

// A history trade split into one row per account (its own times, prices, charges and net).
// A row written before legs carried charges splits the trade's charges by the same table.
function _stbbHistLegRows(t) {
    const legs = Object.values(t.legs || {}).filter(l => l.entry != null);
    if (legs.length <= 1) {
        const l = legs[0] || {};
        return [Object.assign({}, t, { acct: l.name || '—', l_lots: l.lots, l_in: l.entry, l_out: l.exit,
            l_in_t: l.entry_time || t.entry_time, l_out_t: l.exit_time || t.exit_time })];
    }
    return legs.map((l, i) => {
        const charges = l.charges != null ? l.charges : _stbbCharges(l.lots);
        const gross = Number(l.pnl || 0);
        return Object.assign({}, t, {
            n_leg: i, acct: l.name || '—', l_lots: l.lots, l_in: l.entry, l_out: l.exit,
            l_in_t: l.entry_time || t.entry_time, l_out_t: l.exit_time || t.exit_time,
            pnl: gross, charges, net: l.net != null ? l.net : gross - charges,
        });
    });
}

function _stbbRenderHistory(c) {
    const key = Object.keys(_STBB).find(k => _STBB[k] === c), all = _stbbIsAll(key);
    const src = all ? _stbbAllHistory(_stbbMembers(c.group)) : c.history;
    const trades = c.book === 'all' ? src : src.filter(t => t.mode === c.book);
    const net = trades.reduce((a, t) => a + (t.net != null ? t.net : (t.pnl || 0)), 0);
    const wins = trades.filter(t => (t.net != null ? t.net : (t.pnl || 0)) > 0).length;
    const rows = trades.flatMap(_stbbHistLegRows);
    const sum = _stbbEl(c, 'HistSummary');
    sum.textContent = trades.length ? `${trades.length} trades · ${Math.round(100 * wins / trades.length)}% won · net ${_stbbInr(net)}` : '';
    sum.className = net > 0 ? 'ag-pos' : net < 0 ? 'ag-neg' : '';
    _stbbEl(c, 'HistBody').innerHTML = DataGrid.render({
        rows, empty: 'No completed trades',
        columns: [
            { key: 'date', label: 'Date' },
            ...(all ? [{ key: 'strat', label: 'Strategy', strong: true }] : []),
            { key: 'mode', label: 'Book', format: v => (v || '').toUpperCase(), badge: v => v === 'live' ? 'neg' : 'info' },
            { key: 'side', label: 'Side', tone: v => v === 'Short' ? 'neg' : 'pos', strong: true },
            { key: 'acct', label: 'Account', strong: true },
            { key: 'l_in_t', label: 'In', format: v => v || '—' },
            { key: 'l_out_t', label: 'Out', format: v => v || '—' },
            { key: 'index_entry', label: c.fut && !all ? 'Future in' : 'Index in', format: _stbbNum },
            { key: 'index_exit', label: c.fut && !all ? 'Future out' : 'Index out', format: _stbbNum },
            { key: 'result', label: 'Exit', badge: v => v === 'Time Exit' ? 'warn' : 'neutral' },
            { key: 'strike', label: 'Option', format: (v, t) => `${v} ${t.option_type}` },
            { key: 'l_in', label: 'Lots · premium', format: (v, t) => v == null ? '—' : `${t.l_lots ?? '—'}× ${_stbbNum(v)}→${_stbbNum(t.l_out)}` },
            { key: 'pnl', label: 'Gross', format: _stbbInr, tone: DataGrid.sign },
            { key: 'charges', label: 'Charges', format: _stbbInr },
            { key: 'net', label: 'Net P&L', strong: true, format: _stbbInr, tone: DataGrid.sign },
        ],
    });
}

// ── Actions ──────────────────────────────────────────────────────────────────

function _stbbSave(key, body) {
    const c = _STBB[key];
    return fetch(c.api + '/settings', {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
    }).then(r => r.json()).then(d => {
        if (!d.success) alert('Not saved: ' + (d.error || 'unknown error'));
        _stbbFetchStatus(key);
    }).catch(e => alert('Request failed: ' + e));
}

// Rule & Accounts fields start locked; the button unlocks them (Simple Trader tabs).
function _stbbToggleEdit(key) {
    const c = _STBB[key];
    const btn = _stbbEl(c, 'EditBtn');
    const lock = btn.dataset.open === '1';
    ['MaxTrades', 'Premium', 'SlPct', 'TslX', 'TslY', 'Direction', 'StPeriod', 'StMult', 'MinWick', 'StopTouch'].forEach(f => { const el = _stbbEl(c, f); if (el) el.disabled = lock; });
    btn.dataset.open = lock ? '0' : '1';
    btn.textContent = lock ? '🔒 Locked — Edit' : '🔓 Editing — Lock';
}
