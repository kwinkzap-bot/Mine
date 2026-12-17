/* Stock Option sub-tabs on /algo: each CPR Stack set sent from /backtest's 🧩 Combined popup, on each stock's own option.
   One panel; soCurrentSet() is the set it shows (the sub-tab pressed).
   Reads /api/algo/stock-option/status every 5 s while open. Also gives algo.js its Active Trade readers. */
'use strict';

let _soTimer = null, _soData = null, _soTrades = [], _soHistSet = null, _soBookSel = 'all', _soFilterSel = 'all';
const _soEsc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const _soN = v => v == null ? '—' : Number(v).toLocaleString('en-IN', { maximumFractionDigits: 2 });
const _soTf = v => v === '60minute' ? '1H' : '5 Min';
const _soEl = id => document.getElementById(id);

function _soClearTimers() { clearTimeout(_soTimer); _soTimer = null; }

// ── the sub-tabs ──
let _soSet = null;
try { _soSet = localStorage.getItem('algo_so_set'); } catch { /* per-browser only */ }
function soCurrentSet() {
    const ids = (window.SO_SETS || []).map(x => x.id);
    if (!ids.includes(_soSet)) _soSet = ids[0] || '1';
    return _soSet;
}
function soOpenSet(id) {
    if (id !== _soSet) { _soData = null; _soTrades = []; _soBlank(); }
    _soSet = id;
    try { localStorage.setItem('algo_so_set', id); } catch { /* per-browser only */ }
    algoSwitch('stock-option');
}
const _soNameAll = t => document.querySelectorAll('[data-so-name]').forEach(e => { e.textContent = t; });
function _soBlank() {           // nothing of the last set stays up while the next is read
    const x = (window.SO_SETS || []).find(s => s.id === soCurrentSet());
    _soNameAll(x ? x.name : '…');
    ['soPositions', 'soHistory', 'soAccounts'].forEach(i => { _soEl(i).innerHTML = '<div class="ag-empty">…</div>'; });
    _soHistSet = null;
    ['soPosSum', 'soHistSum', 'soCapNow'].forEach(i => { _soEl(i).textContent = ''; });
    _soEl('soModeBadge').textContent = '…';
}
/* A set sent, renamed or removed elsewhere: the sub-tabs follow. */
function _soDrawTabs(sets) {
    const key = JSON.stringify(sets.map(x => [x.id, x.name]));
    if (key === JSON.stringify((window.SO_SETS || []).map(x => [x.id, x.name]))) return;
    window.SO_SETS = sets.map(x => ({ id: x.id, name: x.name, count: x.count }));
    _soEl('soTabs').innerHTML = sets.map(x => `<button class="ag-tab" data-so-set="${_soEsc(x.id)}" data-grp="sopt" data-tb="so:${_soEsc(x.id)}" onclick="soOpenSet('${_soEsc(x.id)}')"><s class="agx-dot"></s>📈 ${_soEsc(x.name)}<em class="agx-tpnl"></em></button>`).join('');
    const on = _soEl('algo-stock-option-panel').classList.contains('active');
    document.querySelectorAll('[data-so-set]').forEach(b => b.classList.toggle('active', on && b.dataset.soSet === soCurrentSet()));
    _algoSyncGroupUi();
    window.AgxTabbar?.refresh();
}

function _soActivate() { _soFetchStatus(); _soFetchHistory(); }

function _soFetchStatus() {
    _soClearTimers();
    const id = soCurrentSet();
    return fetch('/api/algo/stock-option/status?set=' + id).then(r => r.json())
        .then(d => { if (id !== soCurrentSet()) return; if (d.sets) _soDrawTabs(d.sets); if (d.gone) soOpenSet(soCurrentSet()); else if (d.success) _soRender(d); else _soEl('soLastUpd').textContent = d.error || 'could not be read'; })
        .catch(() => { _soEl('soLastUpd').textContent = 'the app is not answering'; })
        .finally(() => { if (id === soCurrentSet() && _soEl('algo-stock-option-panel').classList.contains('active')) _soTimer = setTimeout(_soFetchStatus, 5000); });
}

const _soBox = (id, v) => { const el = _soEl(id); if (el && document.activeElement !== el) el.value = v; };

function _soRender(d) {
    const open = (_soData ? _soData.positions.length : 0);
    _soData = d;
    const s = d.settings, live = d.mode === 'live', noAcct = s.mode === 'live' && !live;
    const badge = _soEl('soModeBadge');
    badge.textContent = live ? 'LIVE' : noAcct ? 'PAPER — NO ACCOUNT TICKED' : 'PAPER';
    badge.className = 'dg-badge ' + (live ? 'dg-badge--neg' : noAcct ? 'dg-badge--warn' : 'dg-badge--info');
    document.querySelectorAll('#soModeToggle button').forEach(b => b.classList.toggle('active', b.dataset.mode === s.mode));
    _soEl('soRunBadge').className = 'ag-badge ' + (d.running ? 'active' : 'inactive');
    _soEl('soRunText').textContent = d.running ? (s.enabled ? 'Running' : 'Managing, no new entries') : s.enabled ? (d.rows.length ? 'Runs 08:45-15:30' : 'Idle') : 'Stopped';
    agxRunSw('soRunSw', !!s.enabled);
    _soEl('soCount').textContent = d.rows.length;
    _soNameAll(d.name);
    _soEl('soRemoveBtn').style.display = d.sets.length > 1 ? '' : 'none';
    _soEl('soSkipHeld').checked = s.skip_held;
    _soEl('soEmpty').hidden = !!d.rows.length;
    _soEl('soListCount').textContent = d.rows.length;
    _soEl('soLastUpd').textContent = d.updated ? 'updated ' + d.updated : '';
    _soBox('soLots', s.lots); _soBox('soMaxGap', s.max_gap_pct); _soBox('soRollBefore', s.roll_before);
    _soRenderPositions(d.positions);
    _soRenderCapNow();
    _soRenderAccounts(d);
    _soRenderRows();
    _soEl('soLog').innerHTML = d.log.slice().reverse().map(l => `<div><b>${_soEsc(l.t)}</b> ${_soEsc(l.text)}</div>`).join('') || '<div>Nothing yet</div>';
    if (d.positions.length < open) _soFetchHistory();
}

function _soRenderPositions(ps) {
    const sum = ps.reduce((a, p) => a + (p.pnl || 0), 0);
    _soEl('soPosSum').innerHTML = ps.length ? `${ps.length} open · <span class="${sum >= 0 ? 'ag-pos' : 'ag-neg'}">${DataGrid.inr(sum)}</span>` : '';
    _soEl('soSquareAll').style.display = ps.length ? '' : 'none';
    _soEl('soPositions').innerHTML = DataGrid.render({ rows: ps, empty: 'No open position', columns: [
        { key: 'mode', label: 'Book', format: v => v.toUpperCase(), badge: v => v === 'live' ? 'neg' : 'info' },
        { key: 'symbol', label: 'Stock', strong: true, format: (v, p) => `${v} · ${_soTf(p.timeframe)}` },
        { key: 'side', label: 'Side', tone: v => v === 'BUY' ? 'pos' : 'neg' },
        { key: 'tsym', label: 'Option' },
        { key: 'entry_time', label: 'Bought', format: v => v.slice(5, 16) },
        { key: 'spot', label: 'Stock price', format: (v, p) => `${_soN(p.px)} → ${_soN(v)}` },
        { key: 'line', label: 'Stop line', format: (v, p) => _soN(v ?? p.sl), tone: () => 'warn' },
        { key: 'target', label: 'Target', format: _soN },
        { key: 'entry_premium', label: 'Entry ₹', format: _soN },
        { key: 'legs', label: 'Capital', strong: true, title: () => 'Entry price × quantity held, all accounts',
          format: (v, p) => _capInr(_capOf(p.entry_premium, v.reduce((a, l) => a + l.held, 0))) },
        { key: 'mark', label: 'Now ₹', format: _soN },
        { key: 'legs', label: 'Held', format: v => v.map(a => `${a.name} ${a.held}${a.unconfirmed ? ' ⚠' : ''}`).join(', ') },
        { key: 'pnl', label: 'P&L', strong: true, format: v => v == null ? '…' : DataGrid.inr(v), tone: DataGrid.sign },
        { key: 'id', label: '', render: (v, p) => p.exit ? `<b class="ag-neg">Selling: ${_soEsc(p.exit.reason)}</b>`
            : `<button class="ag-btn ag-btn-strikes" onclick="_soSquareOff('${_soEsc(v)}')">Square off</button>` },
    ] });
}

// ── Capital: now, and the most open at one moment on each day (open positions + trade history) ──
// Only the tab's own book: paper money is never added to real money. A position held overnight counts on every day it was open.
function _soCapDays() {
    const book = _soData.mode, today = _activeTodayStr(), iso = v => String(v).replace(' ', 'T'), day = v => v.slice(0, 10);
    const held = [
        ..._soData.positions.filter(p => p.mode === book).map(p => ({ cap: _capOf(p.entry_premium, p.legs.reduce((a, l) => a + l.held, 0)), from: iso(p.entry_time) })),
        ..._soTrades.filter(t => t.mode === book).flatMap(t => Object.values(t.legs).map(l => ({ cap: _capOf(l.entry, l.qty), from: iso(l.entry_time), to: iso(l.exit_time) }))),
    ];
    const days = [...new Set([today, ...held.flatMap(h => [day(h.from), ...(h.to ? [day(h.to)] : [])])])].sort().reverse();
    return days.map(d => ({ day: d, ..._capPeak([], held.filter(h => day(h.from) <= d && (!h.to || day(h.to) >= d)).map(h => ({
        capital: h.cap, entryTime: day(h.from) < d ? d + 'T00:00' : h.from, exitTime: h.to && day(h.to) === d ? h.to : '' }))) }));
}
const _soDay = d => new Date(d + 'T00:00').toLocaleDateString('en-IN', { day: 'numeric', month: 'short', weekday: 'short' });
const _soCapAt = c => !c.peak ? 'no trade' : `${c.open} open ${c.at.endsWith('T00:00') ? 'from the open' : 'at ' + _activeClock(c.at)}`;
let _soCapOpen = false;

function _soRenderCapNow() {
    const box = _soEl('soCapNow');
    if (!_soData || _soHistSet !== soCurrentSet()) { box.innerHTML = ''; return; }
    const days = _soCapDays(), today = days.find(c => c.day === _activeTodayStr()), top = days.reduce((a, c) => c.peak > a.peak ? c : a);
    const mine = _soData.positions.filter(p => p.mode === _soData.mode);
    const now = mine.reduce((a, p) => a + (_capOf(p.entry_premium, p.legs.reduce((x, l) => x + l.held, 0)) || 0), 0);
    const tile = (l, v, s) => `<div class="so-cap-t"><span>${l}</span><b>${_capInr(v)}</b><small>${s}</small></div>`;
    box.innerHTML = tile('Capital needed now', now, `${mine.length} open`) + tile('Highest today', today.peak, _soCapAt(today))
        + tile('Highest on any day', top.peak, top.peak ? `${_soDay(top.day)}, ${_soCapAt(top)}` : 'no trade yet')
        + `<button type="button" class="ag-btn ag-btn-strikes" aria-expanded="${_soCapOpen}" onclick="_soCapOpen = !_soCapOpen; _soRenderCapNow()">${_soCapOpen ? 'Hide days' : 'Day by day'}</button>`
        + (_soCapOpen ? `<div class="so-cap-days">${DataGrid.render({ rows: days, columns: [
            { key: 'day', label: 'Day', strong: true, format: _soDay },
            { key: 'peak', label: 'Highest capital', strong: true, format: v => _capInr(v) },
            { key: 'at', label: 'When', format: (_, c) => _soCapAt(c) },
        ] })}</div>` : '');
}

function _soRenderAccounts(d) {
    if (_soEl('soAccounts').contains(document.activeElement)) return;       // a lots box being typed in
    _soEl('soAccounts').innerHTML = d.accounts.length ? d.accounts.map(a => `<div class="so-box so-tick${a.why ? ' bad' : a.active ? ' on' : ''}">
        <label><input type="checkbox" ${a.active ? 'checked' : ''} ${!a.active && a.why ? 'disabled' : ''} onchange="_soAccount(${a.instance}, this.checked)"> <b>${_soEsc(a.name)}</b></label>
        <label title="Lots in each trade at this account"><input type="number" id="soAcct${a.instance}" min="1" max="10" step="1" value="${a.lots || 1}" onchange="_soAccountLots(${a.instance}, ${a.active}, this.value)"> lots</label>
        ${a.why || a.active ? `<small>${a.why ? _soEsc(a.why) : d.mode === 'live' ? 'real orders' : 'ready, not live'}</small>` : ''}</div>`).join('')
        : '<span class="so-none">No Zerodha account is set up</span>';
}

const _soRule = p => [`near ${p.near_pct}`, `narrow ${p.narrow_pct}`, `ST ${p.st_period}/${p.st_mult}`, p.rr ? `target ${p.rr} R` : 'no target',
    p.direction === 'both' ? 'buy and sell' : p.direction, `${p.max_trades}/day`].join(' · ');

function _soToday(r) {
    if (r.holding) return ['In a position', 'pos'];
    if (r.note) return [r.note, ''];
    if (!_soData.running) return ['—', ''];
    if (!r.checked) return ['reading candles…', ''];
    return r.why == null ? ['Waiting for a breakout', 'pos'] : [({ 'not narrow': 'CPR is not narrow', 'not touching': 'CPRs are not touching', 'more than 3': 'More than 3 CPRs touch' })[r.why] || r.why, ''];
}

// ── 📋 Strategies popup ──
function _soListOpen() {
    const pop = _soEl('soListPop');
    document.body.appendChild(pop);
    pop.style.display = '';
    if (_soData) { _soRenderRows(); _soReadCapital(); }
    _soEl('soFind').focus();
}
function _soListClose() { _soEl('soListPop').style.display = 'none'; }
document.addEventListener('keydown', e => { if (e.key === 'Escape' && _soEl('soListPop')?.style.display === '') _soListClose(); });

/* The set's capital, worked out on the Backtest page and sent with it: ① the most option premium open at once + ② the drawdown. A set
   sent before that is worked out here, from the results this browser kept, and then saved with the set. */
const _soCapRead = {};          // set + when it was sent → {capital, bt} | null (nothing kept here) | 'wait'
const _soCapKey = d => d.set + '|' + d.sent_at;
async function _soReadCapital() {
    const d = _soData, key = _soCapKey(d);
    if (!d.rows.length || d.capital || key in _soCapRead || !window.BtSavedCombined) return;
    _soCapRead[key] = 'wait';
    _soRenderCapital();
    const c = _soCapRead[key] = await BtSavedCombined.capital(d.rows).catch(() => null);
    if (_soData) _soRenderRows();
    if (c && c.capital.all.count === d.rows.length) fetch('/api/algo/stock-option/set', { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action: 'capital', set: d.set, sent_at: d.sent_at, capital: c.capital, bt: c.bt }) }).catch(() => {});
}
function _soRenderCapital() {
    const d = _soData, own = _soCapRead[_soCapKey(d)], cap = d.capital || (own && own.capital), box = _soEl('soCapital');
    if (!d.rows.length) { box.innerHTML = ''; return; }
    if (!cap) {
        box.innerHTML = `<div class="acap-hero"><div class="acap-main"><div class="acap-l">Capital needed</div><div class="acap-v">${own === 'wait' ? '…' : '—'}</div><div class="acap-s">${own === 'wait' ? 'working it out'
            : 'Not worked out for this set in this browser. On the Backtest page, tick these strategies in 🧩 Combined and send them to this tab again'}</div></div></div>`;
        return;
    }
    const part = ['5minute', '60minute'].includes(_soFilterSel) ? _soFilterSel : 'all', c = cap[part];
    if (!c) { box.innerHTML = ''; return; }
    const inr = v => '₹' + Math.round(v).toLocaleString('en-IN'), about = c.priced < c.trades ? '≈ ' : '', word = n => `${n} lot${n === 1 ? '' : 's'}`;
    const live = d.mode === 'live' ? d.accounts.filter(a => a.tradable) : [], lots = live.length === 1 ? live[0].lots : live.length ? 1 : d.settings.lots;
    const total = c.peak + c.dd, y = window.BtYearReturn(c.net, total, cap.from, cap.to), count = part === 'all' ? d.rows.length : d.rows.filter(r => r.timeframe === part).length;
    const tile = (l, v, s) => `<div class="acap-tile"><div class="acap-l">${l}</div><div class="acap-tv">${v}</div><div class="acap-s">${s}</div></div>`;
    box.innerHTML = `<div class="acap-hero"><div class="acap-main"><div class="acap-l">Capital needed${part === 'all' ? '' : ` · ${_soTf(part)} only`}</div><div class="acap-v">${about}${inr(total * lots)}</div>
            <div class="acap-s">${c.count < count ? `${c.count} of ${count} strategies, the rest have no backtest here` : `${count} strategies`} at ${word(lots)} each${live.length > 1 ? '. ' + live.map(a => `${_soEsc(a.name)} (${word(a.lots)}): <b>${about}${inr(total * a.lots)}</b>`).join(' · ') : live.length ? ` in ${_soEsc(live[0].name)}` : ', on paper'}</div></div>
        <div class="acap-eq">${tile('① Option premium open at once', inr(c.peak * lots), `the most at one time, on ${_soEsc(c.at)}`)}<span class="acap-op">+</span>${tile('② Drawdown buffer', inr(c.dd * lots), 'the worst fall of these trades together')}
            <span class="acap-op acap-gap"></span>${tile('Every strategy bought together', inr(c.sum * lots), 'each one’s dearest entry, added up')}${y ? tile('Backtest profit a year', inr(y.perYear * lots), `${(y.x * 100).toFixed(0)} % of the capital`) : ''}</div></div>
        <div class="sbk-sub" style="margin:0 0 10px">Backtest ${_soEsc(cap.from)} to ${_soEsc(cap.to)}${about ? `. ${(c.trades - c.priced).toLocaleString('en-IN')} of its ${c.trades.toLocaleString('en-IN')} trades have no real option price, so theirs is estimated (≈)` : ''}. Future trades can need more than this.</div>`;
}

function _soRenderRows() {
    if (_soEl('soListPop').style.display === 'none') return;
    _soRenderCapital();
    const d = _soData, find = _soEl('soFind').value.trim().toUpperCase(), done = {}, own = (_soCapRead[_soCapKey(d)] || {}).bt || {};
    _soTrades.forEach(t => { const x = done[t.sid] ||= { n: 0, net: 0 }; x.n++; x.net += t.net; });
    const canToday = r => r.holding || !!r.note || (r.checked && r.why == null);
    const rows = d.rows.filter(r => (_soFilterSel === 'all' || (_soFilterSel === 'today' ? canToday(r) : r.timeframe === _soFilterSel)) && r.symbol.includes(find))
        .map(r => ({ ...r, trades: r.bt.trades, win: r.bt.win, net: r.bt.net, real: r.bt.real, ...(({ cap, dd, est }) => ({ cap, dd, est }))({ ...own[r.id], ...r.bt }), live_n: done[r.id]?.n, live_net: done[r.id]?.net }));
    const n5 = d.rows.filter(r => r.timeframe === '5minute').length;
    _soEl('soListSub').textContent = d.rows.length ? `${d.rows.length} strategies · ${n5} on 5 Min, ${d.rows.length - n5} on 1H · sent from the Backtest page on ${d.sent_at}` : '';
    _soEl('soListShown').textContent = rows.length < d.rows.length ? `${rows.length} of ${d.rows.length} shown` : '';
    const box = _soEl('soRows'), at = box.scrollTop;
    DataGrid.mountSortable(box, { rows, empty: !d.rows.length ? 'No strategies sent yet. On the Backtest page: CPR Stack → 🧩 Combined → Tick these → 🚀 Send to live algo'
        : _soFilterSel === 'today' && !d.running ? 'The algo is not running now. It checks every stock from 08:45 on trading days' : 'None match', columns: [
        { key: 'n', sortable: true, label: '#' },
        { key: 'symbol', sortable: true, label: 'Stock', strong: true },
        { key: 'timeframe', sortable: true, label: 'TF', format: _soTf },
        { key: 'params', label: 'Rule', format: _soRule },
        { key: 'id', label: 'Today', sortable: true, sortValue: r => _soToday(r)[0], format: (_, r) => _soToday(r)[0], tone: (_, r) => _soToday(r)[1] },
        { key: 'trades', sortable: true, label: 'Backtest trades', format: v => v ?? '—' },
        { key: 'real', sortable: true, label: 'Real prices', format: v => v ?? '—' },
        { key: 'win', sortable: true, label: 'Win %', format: v => v == null ? '—' : Math.round(v) + '%' },
        { key: 'net', sortable: true, label: 'Backtest net', format: v => v == null ? '—' : DataGrid.inr(v), tone: DataGrid.sign },
        { key: 'dd', sortable: true, label: 'Max DD', format: v => v == null ? '—' : DataGrid.inr(v).replace('+', '') },
        { key: 'cap', sortable: true, label: 'Capital (1 lot)', strong: true, format: (v, r) => v == null ? '—' : (r.est ? '≈ ' : '') + '₹' + Math.round(v).toLocaleString('en-IN') },
        { key: 'live_n', sortable: true, label: 'Trades here', format: v => v ?? '—' },
        { key: 'live_net', sortable: true, label: 'Net here', strong: true, format: v => v == null ? '—' : DataGrid.inr(v), tone: DataGrid.sign },
    ] });
    box.scrollTop = at;
}

function _soSetFilter(f) {
    _soFilterSel = f;
    document.querySelectorAll('#soFilter button').forEach(b => b.classList.toggle('sbk-btn-primary', b.dataset.f === f));
    if (_soData) _soRenderRows();
}

function _soFetchHistory() {
    const id = soCurrentSet();
    return fetch('/api/algo/stock-option/history?set=' + id).then(r => r.json()).then(d => { if (d.success && id === soCurrentSet()) { _soTrades = d.trades; _soHistSet = id; _soRenderHistory(); _soRenderCapNow(); if (_soData) _soRenderRows(); } }).catch(() => {});
}

function _soSetBook(b) {
    _soBookSel = b;
    document.querySelectorAll('#soBook button').forEach(x => x.classList.toggle('active', x.dataset.book === b));
    _soRenderHistory();
}

function _soRenderHistory() {
    const rows = _soTrades.filter(t => _soBookSel === 'all' || t.mode === _soBookSel), net = rows.reduce((a, t) => a + t.net, 0);
    const el = _soEl('soHistSum');
    el.textContent = rows.length ? `${rows.length} trades · ${Math.round(100 * rows.filter(t => t.net > 0).length / rows.length)}% won · ${DataGrid.inr(net)} after charges` : '';
    el.className = net > 0 ? 'ag-pos' : net < 0 ? 'ag-neg' : '';
    _soEl('soHistory').innerHTML = DataGrid.render({ rows, empty: 'No completed trades', columns: [
        { key: 'mode', label: 'Book', format: v => v.toUpperCase(), badge: v => v === 'live' ? 'neg' : 'info' },
        { key: 'symbol', label: 'Stock', strong: true, format: (v, t) => `${v} · ${_soTf(t.timeframe)}` },
        { key: 'side', label: 'Side', tone: v => v === 'BUY' ? 'pos' : 'neg' },
        { key: 'tsym', label: 'Option', format: (v, t) => t.rolls ? `${v} (moved ${t.rolls}×)` : v },
        { key: 'entry_time', label: 'Bought', format: v => v.slice(0, 16) },
        { key: 'exit_time', label: 'Sold', format: v => v.slice(0, 16) },
        { key: 'entry_premium', label: 'Entry ₹', format: _soN },
        { key: 'exit_premium', label: 'Exit ₹', format: _soN },
        { key: 'result', label: 'Why sold', badge: v => /target/i.test(v) ? 'pos' : /stop/i.test(v) ? 'neg' : 'neutral' },
        { key: 'legs', label: 'Accounts', format: v => Object.values(v).map(a => `${a.name} ${a.lots} lot${a.lots > 1 ? 's' : ''}${a.unconfirmed ? ' ⚠' : ''}`).join(', ') },
        { key: 'net', label: 'Net P&L', strong: true, format: v => DataGrid.inr(v), tone: DataGrid.sign },
    ] });
}

function _soPost(path, body) {
    return fetch('/api/algo/stock-option/' + path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ set: soCurrentSet(), ...body }) })
        .then(r => r.json()).then(d => { if (!d.success) alert(d.error || 'Not saved'); return d; })
        .catch(e => alert('The app did not answer: ' + e)).finally(_soFetchStatus);
}
const _soSave = body => _soPost('settings', body);

function _soSetMode(m) {
    if (!_soData || m === _soData.settings.mode) return;
    const on = _soData.accounts.filter(a => a.tradable);
    if (m === 'live' && !confirm(`Switch ${_soData.name} (${_soData.rows.length} strategies) to LIVE?\n\n` + (on.length
        ? `From the next entry, options are BOUGHT with real money at: ${on.map(a => `${a.name} (${a.lots} lot${a.lots > 1 ? 's' : ''} each)`).join(', ')}.`
        : 'No account is ticked yet, so it stays on paper until you tick one.'))) return;
    if (m === 'paper' && !confirm('Switch to PAPER? New entries are only recorded. A live position already open is still sold at its broker.')) return;
    _soSave({ mode: m });
}

function _soAccount(i, on) {
    const a = _soData.accounts.find(x => x.instance === i), lots = Number(_soEl('soAcct' + i).value) || 1;
    if (on && _soData.settings.mode === 'live' && !confirm(`Send real orders to ${a.name}, ${lots} lot(s) each, from the next entry?`)) { _soEl('soAccounts').innerHTML = ''; _soRenderAccounts(_soData); return; }
    document.activeElement?.blur();
    _soSave({ broker: i, active: on, lots });
}
function _soAccountLots(i, active, v) { _soSave({ broker: i, lots: Number(v) }); }

function _soRun(what) {
    if (what === 'stop' && !confirm('Stop new entries of ' + _soData.name + '? Open positions are still managed until they are sold.')) return;
    _soPost(what);
}

function _soSquareOff(id) {
    const p = id && _soData.positions.find(x => x.id === id);
    if (!confirm(id ? `Sell ${p ? p.tsym : 'this position'} now?` : `Sell all ${_soData.positions.length} open positions now?`)) return;
    _soPost('square-off', id ? { id } : { all: true });
}

function _soRename() {
    const name = prompt('Name of this sub-tab', _soData ? _soData.name : '');
    if (name && name.trim() && name.trim() !== _soData.name) _soPost('set', { action: 'rename', name });
}
function _soRemove() {
    if (!confirm(`Remove ${_soData.name} and its ${_soData.rows.length} strategies from here?\n\nIts past trades are kept on file. It must have no open position.`)) return;
    _soPost('set', { action: 'remove' });
}

// ── Active Trade (algo.js _ACTIVE_SOURCES) ──
function _soOpen(src, data) {
    return ((data && data.positions) || []).flatMap(p => p.legs.map(a => ({
        label: `${p.set_name} · ${p.symbol} ${_soTf(p.timeframe)}`, mode: p.mode, direction: p.side, instrument: `${p.tsym} × ${a.held}`, account: a.name,
        entrySpot: p.px, liveSpot: p.spot ?? undefined, sl: p.line ?? p.sl, target: p.target, entryPx: p.entry_premium, ltp: p.mark ?? undefined,
        pnl: p.mark ? a.cash + a.held * p.mark : undefined, entryTime: p.entry_time.slice(5, 16),
        tab: p.set_name, startIso: p.entry_time.replace(' ', 'T'), capital: _capOf(p.entry_premium, a.held),
    })));
}
function _soDone(src, t) {
    return Object.values(t.legs).map(a => _activeDoneRow(src, {
        label: `${t.set_name} · ${t.symbol} ${_soTf(t.timeframe)}`, mode: t.mode, direction: t.side, instrument: t.tsym, account: a.name,
        entryTime: String(a.entry_time).replace(' ', 'T'), exitTime: String(a.exit_time).replace(' ', 'T'), entryPx: a.entry, exitPx: a.exit,
        pts: a.entry != null && a.exit != null ? +(a.exit - a.entry).toFixed(2) : null, gross: a.pnl, charges: a.charges, reason: t.result,
        tab: t.set_name, capital: _capOf(a.entry, a.qty),
    }));
}
