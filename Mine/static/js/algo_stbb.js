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
(window.MINE_TABS || [{ n: 8, key: 'mine-nifty', p: 'mnn', tab: 'NIFTY - Both - 3m' }]).forEach((m, i) => {
    const sym = m.symbol || 'NIFTY';
    _STBB[m.key] = { p: m.p, api: '/api/algo/simple-trader-' + m.n, sym, pfx: 'ST' + m.n, simple: true,
                     group: 'mine-' + sym, label: `ST Touch Break · ${m.serial || i + 1}. ${m.tab}`, touch: true };
});
// The Hull Suite group: the /backtest 🌀 Hull Suite ★ rows (strategies 16-18 of the same chassis), window.HULL_TABS.
(window.HULL_TABS || []).forEach((m, i) => {
    _STBB[m.key] = { p: m.p, api: '/api/algo/simple-trader-' + m.n, sym: 'NIFTY', pfx: 'ST' + m.n, simple: true,
                     group: 'hull', label: `Hull Suite · ${i + 1}. ${m.tab}`, hull: true };
});
Object.values(_STBB).forEach(c => Object.assign(c, { timer: null, mode: null, book: 'all', history: [] }));

const _stbbEl = (c, id) => document.getElementById(c.p + id);
const _stbbLabel = (c, key) => c.label || (c.simple ? 'Simple Trader ' + key.split('-')[1] : 'ST + BB + RSI ' + c.sym);

function _stbbClearTimers() { Object.values(_STBB).forEach(c => { clearTimeout(c.timer); c.timer = null; }); }

// Called by algoSwitch for any sub-tab of the top tab. All of that tab's sub-tabs load (and keep
// refreshing) together, so switching between them shows data already in the DOM instead
// of waiting on a fresh fetch. `key` is only the one the user is looking at.
const _stbbGroupOpen = () => Object.keys(_STBB).some(k => document.getElementById('algo-' + k + '-panel')?.classList.contains('active'));
function _stbbActivate(key) {
    // the sub-tabs of one top tab load together; the other group's are not fetched
    Object.keys(_STBB).filter(k => _STBB[k].group === _STBB[key].group)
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
    fetch(c.api + '/status')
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
    badge.textContent = s.mode === 'live' ? (d.live_armed ? 'LIVE' : 'LIVE — NO ACCOUNT') : 'PAPER';
    badge.className = 'dg-badge ' + (s.mode === 'live' ? (d.live_armed ? 'dg-badge--neg' : 'dg-badge--warn') : 'dg-badge--info');
    document.querySelectorAll('#' + c.p + 'ModeToggle .rtp-period-tab').forEach(b => b.classList.toggle('active', b.dataset.mode === s.mode));

    const run = _stbbEl(c, 'RunBadge');
    run.className = 'ag-badge ' + (d.running ? 'active' : 'inactive');
    _stbbEl(c, 'RunBadgeText').textContent = d.running ? 'Running' : (s.enabled ? 'Idle (runs 09:00–15:30)' : 'Stopped');

    const set = (id, v) => { const el = document.getElementById(id); if (el && document.activeElement !== el) el.value = v; };
    if (d.symbol) c.sym = d.symbol;
    set(c.p + 'Direction', s.direction); set(c.p + 'MaxTrades', s.max_trades); set(c.p + 'Premium', Math.round(s.premium));
    set(c.p + 'SlPct', s.sl_pct); set(c.p + 'TslX', s.tsl_x); set(c.p + 'TslY', s.tsl_y);
    if (c.touch) { set(c.p + 'StPeriod', s.st_period); set(c.p + 'StMult', s.st_mult); set(c.p + 'MinWick', s.min_wick_pct); set(c.p + 'MinBody', s.min_body_pct); set(c.p + 'OutsideBar', s.outside_bar); set(c.p + 'StopTouch', s.stop_touch ? 1 : 0); }
    _stbbEl(c, 'Sizing').textContent =
        `Size is the flags: a live order is each account's BROKER_N_${c.pfx}_LOTS lots (at accounts with BROKER_N_${c.pfx}_ACTIVE=true); a paper trade takes ${d.paper_lots} lot(s).`;
    if (c.hull) {
        _stbbEl(c, 'Rule').textContent = `${d.rule || ''} · ≈${Math.round(s.premium)} premium`
            + (s.sl_pct ? ` · premium stop-loss ${s.sl_pct}% under the fill` : ' · no premium stop: the index stop / target are watched here (every 1-5 s and each closed minute) and sold at market — nothing rests at the broker')
            + (s.tsl_x && s.tsl_y ? `, trailing +${s.tsl_y}% of entry per +${s.tsl_x}% risen` : '')
            + ` · direction ${s.direction} · up to ${s.max_trades} trade(s) a day`;
    } else if (c.touch) {
        const dir = s.direction === 'both' ? 'BUY (CE) and SELL (PE)' : (s.direction === 'short' ? 'SELL (PE) only' : 'BUY (CE) only');
        const atClose = s.min_body_pct > 0 || s.outside_bar === 'close';
        _stbbEl(c, 'Rule').textContent = `${s.bar || 3}-minute NIFTY candles, entries ${s.entry_start || '10:00'}–${s.entry_end || '15:14'} · SuperTrend(${s.st_period}, ${s.st_mult}) · ${dir}, ${({ through: 'Through', both: 'Bounce + Through' })[s.modes] || 'Bounce'}: a candle whose wick touches the line `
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
    } else if (c.simple) {
        _stbbEl(c, 'Rule').textContent = `${d.rule || ''} · stop-loss ${s.sl_pct}% under the fill`
            + (s.tsl_x && s.tsl_y ? `, trailing +${s.tsl_y}% of entry per +${s.tsl_x}% risen` : ', no trail')
            + ` · up to ${s.max_trades} trade(s) a day, re-entering on the next signal after a stop · square-off 15:14`
            + (d.live_armed && s.backstop_pct ? ` · broker SL-M rests at the initial stop` : '');
    } else _stbbEl(c, 'Rule').textContent =
        `3-minute candles · RSI(${s.rsi_len}) ${s.rsi_level}/${100 - s.rsi_level} · SuperTrend(${s.st_len}, ${s.st_mult}) · BB(${s.bb_len}, ${s.bb_mult}) · R1/S1 of yesterday · `
        + `no target, no stop — exits when SuperTrend turns against the trade, square-off 15:14`
        + (s.backstop_pct ? ` · broker backstop SL-M ${s.backstop_pct}% below the fill` : '');

    const acc = d.accounts || [];
    _stbbEl(c, 'Accounts').innerHTML = acc.length
        ? acc.map(a => `<div class="ag-stat"><div class="ag-stat-label">${_stbbEsc(a.name)}</div>
             <div class="ag-stat-value ${a.stoppable && a.lots ? '' : 'ag-neg'}">${a.stoppable ? (a.lots ? a.lots + ' lot(s)' : 'no BROKER_' + a.instance + '_' + c.pfx + '_LOTS') : a.type + ' — not supported'}</div></div>`).join('')
        : `<div class="ag-empty">No account has BROKER_N_${c.pfx}_ACTIVE=true — paper only. Live needs one (zerodha / fyers) with BROKER_N_${c.pfx}_LOTS.</div>`;

    const st = d.state || {};
    _stbbEl(c, 'Spot').textContent = st.spot ? `${c.sym}${c.fut ? ' spot' : ''} ${_stbbNum(st.spot)}` : (st.day ? (c.simple ? 'Waiting for the first closed candle' : 'Waiting for the first 3-minute candle (09:18)') : '');
    _stbbEl(c, 'LastUpd').textContent = st.updated ? 'updated ' + st.updated : '';
    _stbbRenderTrades(c, (st.day && st.day.trades) || []);
    const log = (st.log || []).slice(-30).reverse();
    _stbbEl(c, 'Log').innerHTML = log.map(l => `<div><b>${_stbbEsc(l.t)}</b> ${_stbbEsc(l.text)}</div>`).join('');
}

const _STBB_STATUS = { open: ['In trade', 'info'], closed: ['Closed', 'neutral'], missed: ['Missed', 'neg'], failed: ['Not filled', 'neg'],
                       armed: ['Armed', 'info'], expired: ['Not triggered', 'neutral'], invalidated: ['Stop first', 'neutral'] };

function _stbbRenderTrades(c, trades) {
    const rows = trades.map(t => {
        const legs = Object.values(t.legs || {});
        const pnl = legs.reduce((a, l) => a + (l.pnl != null ? l.pnl : (l.mtm || 0)), 0);
        return Object.assign({}, t, {
            leg: t.option ? `${c.sym} ${t.option.strike} ${t.option.type}` : '—',
            lots: legs.map(l => `${l.name}: ${l.lots ?? '—'}`).join(', ') || '—',
            prem: legs.length ? legs.map(l => `${_stbbNum(l.entry)} → ${l.exit != null ? _stbbNum(l.exit) : (l.ltp != null ? _stbbNum(l.ltp) + ' (live)' : '…')}`).join(', ') : '—',
            pnl_inr: legs.some(l => l.pnl != null || l.mtm != null) ? pnl : null,
        });
    });
    _stbbEl(c, 'Trades').innerHTML = DataGrid.render({
        rows, empty: 'No signal yet today',
        columns: [
            { key: 'n', label: '#' },
            { key: 'status', label: 'Status', format: v => (_STBB_STATUS[v] || [v])[0], badge: v => (_STBB_STATUS[v] || [, 'neutral'])[1] },
            { key: 'mode', label: 'Book', format: v => v ? v.toUpperCase() : '—', badge: v => v === 'live' ? 'neg' : 'info' },
            { key: 'type', label: 'Side', tone: v => v === 'Short' ? 'neg' : 'pos', strong: true },
            { key: 'signal_bar', label: 'Signal candle', format: v => (v || '').slice(11, 16) },
            c.hull ? { key: 'signal', label: 'Level · stop · target', format: (v, t) => v ? `${_stbbNum(t.level)} · ${_stbbNum(t.cur_stop ?? t.stop)}${t.be_done ? ' (cost)' : ''}${t.target != null ? ' · ' + _stbbNum(t.target) : ''}` : '—' } :
            c.touch ? { key: 'signal', label: 'Touch · level', format: v => v ? `ST ${_stbbNum(v.supertrend)} · level ${_stbbNum(v.level)}` : '—' }
                    : { key: 'signal', label: 'RSI · close', format: v => v ? `${v.rsi ?? '—'} · ${_stbbNum(v.close)}` + (v.pivot ? ` (${v.pivot} ${_stbbNum(v.pivot_level)})` : '') : '—' },
            { key: 'index_entry', label: c.fut ? 'Future in' : 'Index in', format: (v, t) => v == null ? '—' : `${_stbbNum(v)} @ ${t.entry_time || ''}` },
            { key: 'leg', label: 'Option' },
            { key: 'lots', label: 'Lots' },
            { key: 'prem', label: 'Premium' },
            ...(c.simple ? [{ key: 'stop', label: 'Stop', format: (v, t) => v == null ? '—' : _stbbNum(v) }] : []),
            { key: 'result', label: 'Exit', format: (v, t) => v ? `${v} @ ${t.exit_time || ''} (index ${_stbbNum(t.index_exit)})` : (t.error || '—') },
            { key: 'pnl_inr', label: 'P&L', strong: true, format: v => v == null ? '—' : DataGrid.inr(v), tone: DataGrid.sign },
        ],
    });
}

// ── History ──────────────────────────────────────────────────────────────────

function _stbbFetchHistory(key) {
    const c = _STBB[key];
    fetch(c.api + '/history')
        .then(r => r.json())
        .then(d => { if (d.success) { c.history = d.trades || []; _stbbRenderHistory(c); } })
        .catch(() => {});
}

function _stbbSetBook(key, book) {
    const c = _STBB[key];
    c.book = book;
    document.querySelectorAll('#' + c.p + 'BookTabs .rtp-period-tab').forEach(b => b.classList.toggle('active', b.dataset.book === book));
    _stbbRenderHistory(c);
}

function _stbbRenderHistory(c) {
    const rows = c.book === 'all' ? c.history : c.history.filter(t => t.mode === c.book);
    const net = rows.reduce((a, t) => a + (t.net != null ? t.net : (t.pnl || 0)), 0);
    const wins = rows.filter(t => (t.net != null ? t.net : (t.pnl || 0)) > 0).length;
    const sum = _stbbEl(c, 'HistSummary');
    sum.textContent = rows.length ? `${rows.length} trades · ${Math.round(100 * wins / rows.length)}% won · net ${_stbbInr(net)}` : '';
    sum.className = net > 0 ? 'ag-pos' : net < 0 ? 'ag-neg' : '';
    _stbbEl(c, 'HistBody').innerHTML = DataGrid.render({
        rows, empty: 'No completed trades',
        columns: [
            { key: 'date', label: 'Date' },
            { key: 'mode', label: 'Book', format: v => (v || '').toUpperCase(), badge: v => v === 'live' ? 'neg' : 'info' },
            { key: 'side', label: 'Side', tone: v => v === 'Short' ? 'neg' : 'pos', strong: true },
            { key: 'entry_time', label: 'In' },
            { key: 'exit_time', label: 'Out' },
            { key: 'index_entry', label: c.fut ? 'Future in' : 'Index in', format: _stbbNum },
            { key: 'index_exit', label: c.fut ? 'Future out' : 'Index out', format: _stbbNum },
            { key: 'result', label: 'Exit', badge: v => v === 'Time Exit' ? 'warn' : 'neutral' },
            { key: 'strike', label: 'Option', format: (v, t) => `${v} ${t.option_type}` },
            { key: 'legs', label: 'Lots · premium', format: v => Object.values(v || {}).map(l => `${l.lots}× ${_stbbNum(l.entry)}→${_stbbNum(l.exit)}`).join(', ') || '—' },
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

function _stbbSetMode(key, mode) {
    const c = _STBB[key];
    if (mode === c.mode) return;
    if (mode === 'live' && c.simple && !confirm(`Switch ${_stbbLabel(c, key)} to LIVE? From the next entry, ${c.sym} options will be BOUGHT and SOLD with real orders at every account with BROKER_N_${c.pfx}_ACTIVE=true (size: BROKER_N_${c.pfx}_LOTS). ${c.hull ? 'The index stop, target and breakeven are watched by this app and sold at market; nothing rests at the broker unless SL % is above 0.' : c.touch ? 'The SuperTrend exit (and any premium stop-loss you set) is managed by this app; an SL-M rests at the broker only when SL % is above 0.' : 'A stop-loss SL-M rests at the broker; the trail and the strategy\'s exit are managed by this app.'}`)) return;
    if (mode === 'live' && !c.simple && !confirm(`Switch ST + BB + RSI ${c.sym} to LIVE? From the next entry, ${c.sym} options will be BOUGHT and SOLD with real orders at every account with BROKER_N_${c.pfx}_ACTIVE=true. There is no stop-loss: the trade ends only when the SuperTrend turns or at 15:14.`)) return;
    if (mode === 'paper' && !confirm(`Switch ${_stbbLabel(c, key)} to PAPER? New entries are only recorded. A live position already open keeps being managed until it is flat.`)) return;
    _stbbSave(key, { mode });
}

function _stbbStart(key) {
    fetch(_STBB[key].api + '/start', { method: 'POST' }).then(r => r.json())
        .then(d => { if (!d.success) alert('Start failed: ' + (d.error || '')); _stbbFetchStatus(key); });
}

function _stbbStop(key) {
    if (!confirm(`Stop ${_stbbLabel(_STBB[key], key)}? It stays stopped (also after a restart) until Start. A live position is NOT squared off — close it from the Order Placement strip.`)) return;
    fetch(_STBB[key].api + '/stop', { method: 'POST' }).then(r => r.json())
        .then(d => { if (!d.success) alert('Stop failed: ' + (d.error || '')); _stbbFetchStatus(key); });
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
