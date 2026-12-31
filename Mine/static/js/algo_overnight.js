/* 🌙 Overnight Momentum on /algo, laid out as the Simple Trader tabs (templates/algo_overnight.html): the NIFTY + SENSEX pair of /backtest's Overnight Option Momentum, bought in the morning and sold
   next session. Reads /api/algo/overnight-momentum/status every 5 s while open. Also gives algo.js its Active Trade readers. */
'use strict';

let _ovnTimer = null, _ovnData = null, _ovnTrades = [], _ovnBookSel = 'all';
const _ovnEl = id => document.getElementById(id);
const _ovnShown = () => _ovnEl('algo-overnight-panel').classList.contains('active');

function _ovnClearTimers() { clearTimeout(_ovnTimer); _ovnTimer = null; }
function _ovnActivate() { _ovnFetchStatus(); _ovnFetchHistory(); }

function _ovnFetchStatus() {
    _ovnClearTimers();
    return fetch('/api/algo/overnight-momentum/status').then(r => r.json())
        .then(d => { if (d.success) _ovnRender(d); else _ovnEl('ovnLastUpd').textContent = d.error || 'could not be read'; })
        .catch(() => { _ovnEl('ovnLastUpd').textContent = 'the app is not answering'; })
        .finally(() => { _ovnClearTimers(); if (_ovnShown()) _ovnTimer = setTimeout(_ovnFetchStatus, 5000); });
}
function _ovnFetchHistory() {
    return fetch('/api/algo/overnight-momentum/history').then(r => r.json())
        .then(d => { if (d.success) { _ovnTrades = d.trades; _ovnRenderHistory(); if (_ovnData) _ovnDrawToday(_ovnData, _stbbIstToday()); } }).catch(() => {});
}

const _OVN_STATUS = { open: ['In trade', 'info'], closed: ['Closed', 'neutral'], waiting: ['Watching', 'info'], bought: ['Bought', 'info'],
                      filtered: ['Filtered', 'neutral'], missed: ['Missed', 'neg'], none: ['No trade', 'neutral'] };
let _ovnOne = '';                                           // '' = All strategies, else the index
const _ovnSerial = { NIFTY: 1, SENSEX: 2 };
const _ovnName = sym => { const r = _ovnData && _ovnData.rows.find(x => x.symbol === sym); return r ? `${sym} - Both - ${r.params.rise_pct}% up` : `${sym} - Both`; };
const _ovnStrat = sym => `${_ovnSerial[sym]}. ${_ovnName(sym)}`;
const _ovnSide = right => right === 'PE' ? 'Short' : 'Long';     // as the other option tabs: a PE is the falling side
const _ovnAt = (t, today) => !t ? '' : t.slice(0, 10) === today ? t.slice(11, 19) : t.slice(5, 16);

function _ovnShow(sym) {
    _ovnOne = sym;
    const sh = _ovnEl('ovnShell');
    sh.classList.toggle('agx-all', !sym);
    sh.querySelectorAll('.agx-row').forEach(r => r.classList.toggle('on', r.dataset.ovn === sym));
    if (_ovnData) _ovnRender(_ovnData);
    _ovnRenderHistory();
}

// Today, one row per account: open positions (also yesterday's, sold today), trades bought or sold today, and the sides that were only watched.
function _ovnTodayRows(d, trades, today) {
    const rows = [], leg = (sym, strike, right) => `${sym} ${strike} ${right}`;
    d.positions.forEach(p => p.legs.forEach(l => {
        const gross = p.mark ? l.cash + l.held * p.mark : null, charges = _stbbCharges(l.lots);
        rows.push({ id: p.id, symbol: p.symbol, at: p.entry_time, status: 'open', mode: p.mode, side: _ovnSide(p.right), leg: leg(p.symbol, p.strike, p.right), index_entry: p.px,
                    acct: l.name, lots: l.lots, in_: `${_soN(p.entry_premium)} @ ${_ovnAt(p.entry_time, today)}`, out_: p.mark ? `${_soN(p.mark)} (live)` : '…',
                    why: p.exit ? `Selling: ${p.exit.reason}` : `Stop ${p.sl ? _soN(p.sl) : '—'} · sells ${p.sell_at} next day`, gross, charges, net: gross == null ? null : gross - charges, open: !p.exit, bad: l.unconfirmed });
    }));
    const mine = trades.filter(t => t.entry_time.slice(0, 10) === today || t.exit_time.slice(0, 10) === today);
    mine.forEach(t => Object.values(t.legs).forEach(l => rows.push({
        symbol: t.symbol, at: t.entry_time, status: 'closed', mode: t.mode, side: _ovnSide(t.option_type), leg: leg(t.symbol, t.strike, t.option_type), index_entry: t.index_entry, acct: l.name, lots: l.lots,
        in_: `${_soN(l.entry)} @ ${_ovnAt(l.entry_time, today)}`, out_: l.exit == null ? '—' : `${_soN(l.exit)} @ ${_ovnAt(l.exit_time, today)}`, why: t.result,
        gross: l.pnl, charges: l.charges, net: l.pnl - l.charges, bad: l.unconfirmed, sold: t.exit_time.slice(0, 10) === today })));
    d.rows.forEach(r => ['CE', 'PE'].forEach(right => {
        const x = r.sides[right];
        if (!x || (x.status === 'bought' && rows.some(o => o.symbol === r.symbol && o.side === _ovnSide(right) && o.at.slice(0, 10) === today))) return;
        rows.push({ symbol: r.symbol, at: `${today} 09:20`, status: x.status, mode: null, side: _ovnSide(right), leg: x.strike ? leg(r.symbol, x.strike, right) : '—', acct: '—', lots: '—',
                    in_: x.trigger ? `buys at ${_soN(x.trigger)}` : '—', out_: x.status === 'waiting' && x.now ? `${_soN(x.now)} (live)` : '—',
                    why: x.status === 'waiting' ? `${_soN(x.price)} at 09:20` : x.why || '—', gross: null, charges: null, net: null });
    }));
    return rows.sort((a, b) => _ovnSerial[a.symbol] - _ovnSerial[b.symbol] || a.at.localeCompare(b.at));
}

function _ovnRender(d) {
    const first = !_ovnData, had = first ? 0 : _ovnData.positions.length;
    _ovnData = d;
    if (first) _ovnRenderHistory();                          // the names come with the status
    const s = d.settings, live = d.mode === 'live', on = d.accounts.filter(a => a.active), today = _stbbIstToday();
    const badge = _ovnEl('ovnModeBadge');
    badge.textContent = live ? 'LIVE' : 'PAPER';
    badge.className = 'dg-badge ' + (live ? 'dg-badge--neg' : 'dg-badge--info');
    document.querySelectorAll('#ovnModeSw button').forEach(b => { b.className = b.dataset.mode !== s.mode ? '' : s.mode === 'live' ? 'on live' : 'on'; });
    _ovnEl('ovnWhere').innerHTML = on.length ? `Broker${s.mode === 'live' ? '' : ' (when Live)'}: <b>${_soEsc(on.map(a => `${a.name} × ${a.lots || '?'} lot${a.lots === 1 ? '' : 's'}${a.why ? ' ⚠' : ''}`).join(', '))}</b>`
        : 'No broker — add one in 🧾 Brokers to go live';
    const bk = _ovnEl('ovnBkBtn'), n = live ? on.filter(a => a.tradable).length : 0;
    bk.textContent = n ? `🧾 Brokers · ${n} LIVE` : '🧾 Brokers · Paper';
    bk.classList.toggle('agx-bk-live', !!n);
    agxRunSw('ovnRunSw', !!s.enabled);
    _ovnEl('ovnLastUpd').textContent = d.updated ? 'updated ' + d.updated.slice(0, 5) : '';
    const lots = _ovnEl('ovnLots');
    if (document.activeElement !== lots) lots.value = s.lots;

    _ovnDrawToday(d, today);
    if (_ovnOne) {
        _ovnEl('ovnTitle').textContent = _ovnName(_ovnOne);
        _ovnEl('ovnSym').textContent = _ovnOne;
        _ovnRule(d.rows.find(r => r.symbol === _ovnOne));
    }
    const other = _ovnOne === 'NIFTY' ? 'SENSEX' : 'NIFTY';
    _ovnEl('ovnLog').innerHTML = d.log.filter(l => l.text.includes(_ovnOne) || !l.text.includes(other)).slice(-30).reverse().map(l => `<div><b>${_soEsc(l.t)}</b> ${_soEsc(l.text)}</div>`).join('');
    _ovnRenderAccounts(d);
    if (d.positions.length < had) _ovnFetchHistory();
}

function _ovnDrawToday(d, today) {
    const all = _ovnTodayRows(d, _ovnTrades, today), rows = all.filter(r => !_ovnOne || r.symbol === _ovnOne);
    // the list's ₹ = the tab bar's: a sold trade after charges, an open one before
    const total = (el, rs, lbl) => {
        const tr = rs.filter(r => r.status === 'open' || r.status === 'closed'), sum = tr.reduce((a, r) => a + ((r.status === 'closed' ? r.net : r.gross) || 0), 0), open = tr.filter(r => r.status === 'open').length;
        el.textContent = tr.length ? (sum < 0 ? '−₹' : '+₹') + Math.abs(Math.round(sum)).toLocaleString('en-IN') : '—';
        el.className = (lbl ? '' : 'agx-pnl ') + (tr.length ? sum > 0 ? 'pos' : sum < 0 ? 'neg' : '' : '');
        if (lbl) lbl.textContent = tr.length ? `Today · ${tr.length} trade${tr.length === 1 ? '' : 's'}${open ? ` · ${open} open` : ''}` : 'Today · no trade yet';
        return open;
    };
    const box = _ovnEl('ovnTotal');
    total(box.querySelector('b'), all, box.querySelector('span'));
    _ovnEl('ovnShell').querySelectorAll('.agx-row').forEach(r => {
        const open = total(r.querySelector('u'), all.filter(x => x.symbol === r.dataset.ovn)), dot = r.querySelector('s');
        r.querySelector('b span').textContent = r.title = _ovnName(r.dataset.ovn);
        dot.className = 'agx-dot' + (!d.running ? (d.settings.enabled ? ' idle' : ' off') : d.mode === 'live' ? ' live' : ' run') + (open ? ' open' : '');
    });
    _ovnEl('ovnSpot').textContent = d.running ? '' : d.settings.enabled ? 'Runs 08:50-15:30 on trading days; options are picked at 09:20' : 'Stopped: no new buys';
    _ovnEl('ovnSquareAll').style.display = d.positions.length > 1 && !_ovnOne ? '' : 'none';
    _ovnEl('ovnTrades').innerHTML = DataGrid.render({ rows, empty: _ovnOne ? 'No option picked yet today' : 'No trade yet today in any strategy', columns: [
        ...(_ovnOne ? [] : [{ key: 'symbol', label: 'Strategy', strong: true, format: _ovnStrat }]),
        { key: 'status', label: 'Status', format: v => (_OVN_STATUS[v] || [v])[0], badge: v => (_OVN_STATUS[v] || [, 'neutral'])[1] },
        { key: 'mode', label: 'Book', format: v => v ? v.toUpperCase() : '—', badge: v => v ? v === 'live' ? 'neg' : 'info' : 'neutral' },
        { key: 'side', label: 'Side', tone: v => v === 'Short' ? 'neg' : 'pos', strong: true },
        { key: 'index_entry', label: 'Index in', format: _stbbNum },
        { key: 'leg', label: 'Option' },
        { key: 'acct', label: 'Account', strong: true, format: (v, r) => r.bad ? v + ' ⚠' : v, title: (v, r) => r.bad ? 'The broker did not confirm every fill: check its order book' : '' },
        { key: 'lots', label: 'Lots' },
        { key: 'in_', label: 'Bought @' },
        { key: 'out_', label: 'Sold @' },
        { key: 'why', label: 'Exit', title: v => v, format: v => v.length > 38 ? v.slice(0, 36) + '…' : v },
        { key: 'gross', label: 'Gross', format: v => v == null ? '—' : DataGrid.inr(v), tone: DataGrid.sign },
        { key: 'charges', label: 'Charges', format: _stbbInr },
        { key: 'net', label: 'Net P&L', strong: true, format: v => v == null ? '—' : DataGrid.inr(v), tone: DataGrid.sign },
        ...(d.positions.length ? [{ key: 'id', label: '', render: (v, r) => r.open ? `<button class="ag-btn ag-btn-strikes" onclick="_ovnSquareOff('${_soEsc(v)}')">Sell now</button>` : '' }] : []),
    ] });
}

function _ovnRule(r) {
    const p = r.params, row = (k, ...v) => `<div class="agx-rule-row"><span class="agx-rule-k">${k}</span><span>${v.map(x => `<span class="agx-tag">${x}</span>`).join('')}</span></div>`;
    _ovnEl('ovnRule').innerHTML = row('Pick', `${p.mark_at}: the weekly CE and PE at ₹${p.premium_min}-${p.premium_max}`, p.expiry_day === 'skip' ? 'no trade on expiry day' : "next week's option on expiry day")
        + row('Buy', `up ${p.rise_pct} % on its ${p.mark_at} price`, `before ${p.buy_until}`, 'once a side a day', 'not when already 30 % past the buy price')
        + row('Not when', `index over ${p.near_day_pct} % short of yesterday's high (CE) or low (PE)`, `index over ${p.avg5_pct} % on the wrong side of its 5-day average`, `India VIX over ${p.vix_rise_pct} % above its 10-day average`)
        + row('Exit', `stop ${p.sl_pct} % under the buy price`, `15:25 the same day if up ${p.book_pct} %`, `else ${p.sell_at} next session`)
        + row('Backtest', `${r.bt.trades} trades`, `${r.bt.win} % won`, `net ${DataGrid.inr(r.bt.net)}`, `max drawdown ₹${r.bt.dd.toLocaleString('en-IN')}`, '1 lot, 27 May 2024 to 24 Dec 2026, after ₹300 slippage a trade');
}

// The same card as the other tabs' Brokers popup (strategy_brokers.js). Here an added broker is used only while the tab is on Live.
function _ovnRenderAccounts(d) {
    const on = d.accounts.filter(a => a.active), live = d.mode === 'live' ? on.filter(a => a.tradable).length : 0;
    const today = _ovnTodayRows(d, _ovnTrades, _stbbIstToday()).filter(r => r.mode === 'live' && (r.status === 'open' || r.status === 'closed'));
    StratBrokers.card(_ovnEl('ovnAccounts'), {
        live, what: 'both strategies of Overnight Momentum', maxLots: 10,
        head: live ? `LIVE at ${live} broker${live === 1 ? '' : 's'}` : !on.length ? 'PAPER — no broker' : d.settings.mode === 'live' ? 'PAPER — no added broker can trade' : 'PAPER — switch the tab to Live to use the broker',
        sub: 'Common to both strategies of Overnight Momentum: a broker added or removed here applies to both. An open position is still sold where it was bought.',
        rows: on.map(a => {
            const t = today.filter(r => r.acct === a.name);
            return { ...a, bad: !!a.why, note: a.why, title: a.why, trades: t.length, open: t.filter(r => r.status === 'open').length, pnl: t.reduce((n, r) => n + (r.net || 0), 0) };
        }),
        free: d.accounts.filter(a => !a.active).map(a => ({ ...a, note: a.why, disabled: !!a.why })),
        addNote: (d.settings.mode === 'live' ? 'Live from the next buy, no restart.' : 'Used once the tab is switched to Live, no restart.') + '',
        fullNote: d.accounts.length ? 'Every Zerodha account is already on this tab.' : 'No Zerodha account is set up.',
        onAdd: (i, lots) => _ovnAccount(i, true, lots), onRemove: i => _ovnAccount(i, false), onLots: (i, lots) => _ovnPost('settings', { broker: i, lots }),
    });
}

function _ovnSetBook(b) {
    _ovnBookSel = b;
    document.querySelectorAll('#ovnBook button').forEach(x => x.classList.toggle('active', x.dataset.book === b));
    _ovnRenderHistory();
}
function _ovnRenderHistory() {
    const trades = _ovnTrades.filter(t => (!_ovnOne || t.symbol === _ovnOne) && (_ovnBookSel === 'all' || t.mode === _ovnBookSel)), net = trades.reduce((a, t) => a + t.net, 0), el = _ovnEl('ovnHistSum');
    el.textContent = trades.length ? `${trades.length} trades · ${Math.round(100 * trades.filter(t => t.net > 0).length / trades.length)}% won · net ${_stbbInr(net)}` : '';
    el.className = 'agx-histsum ' + (net > 0 ? 'ag-pos' : net < 0 ? 'ag-neg' : '');
    const rows = trades.flatMap(t => Object.values(t.legs).map(l => ({ ...t, acct: l.name, l_lots: l.lots, l_in: l.entry, l_out: l.exit, l_in_t: l.entry_time, l_out_t: l.exit_time,
                                                                     bad: l.unconfirmed, pnl: l.pnl, charges: l.charges, net: l.pnl - l.charges })));
    const when = v => v ? v.slice(5, 19) : '—';                 // in and out are on two days
    _ovnEl('ovnHistory').innerHTML = DataGrid.render({ rows, empty: 'No completed trades', columns: [
        { key: 'date', label: 'Date' },
        ...(_ovnOne ? [] : [{ key: 'symbol', label: 'Strategy', strong: true, format: _ovnStrat }]),
        { key: 'mode', label: 'Book', format: v => v.toUpperCase(), badge: v => v === 'live' ? 'neg' : 'info' },
        { key: 'option_type', label: 'Side', format: _ovnSide, tone: v => v === 'PE' ? 'neg' : 'pos', strong: true },
        { key: 'acct', label: 'Account', strong: true, format: (v, r) => r.bad ? v + ' ⚠' : v },
        { key: 'l_in_t', label: 'In', format: when },
        { key: 'l_out_t', label: 'Out', format: when },
        { key: 'index_entry', label: 'Index in', format: _stbbNum },
        { key: 'index_exit', label: 'Index out', format: _stbbNum },
        { key: 'result', label: 'Exit', badge: v => /^Sold/.test(v) ? 'warn' : 'neutral' },
        { key: 'strike', label: 'Option', format: (v, t) => `${v} ${t.option_type}` },
        { key: 'l_in', label: 'Lots · premium', format: (v, t) => `${t.l_lots}× ${_stbbNum(v)}→${_stbbNum(t.l_out)}` },
        { key: 'pnl', label: 'Gross', format: _stbbInr, tone: DataGrid.sign },
        { key: 'charges', label: 'Charges', format: _stbbInr },
        { key: 'net', label: 'Net P&L', strong: true, format: _stbbInr, tone: DataGrid.sign },
    ] });
}

function _ovnPost(path, body) {
    return fetch('/api/algo/overnight-momentum/' + path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body || {}) })
        .then(r => r.json()).then(d => { if (!d.success) alert(d.error || 'Not saved'); return d; })
        .catch(e => alert('The app did not answer: ' + e)).finally(_ovnFetchStatus);
}
function _ovnSetMode(m) {
    if (!_ovnData || m === _ovnData.settings.mode) return;
    const on = _ovnData.accounts.filter(a => a.tradable);
    if (m === 'live' && !confirm('Switch Overnight Momentum (NIFTY and SENSEX) to LIVE?\n\n' + (on.length
        ? `From the next buy, options are BOUGHT with real money at: ${on.map(a => `${a.name} (${a.lots} lot${a.lots > 1 ? 's' : ''} each)`).join(', ')}, and held overnight.`
        : 'No broker is added yet, so it stays on paper until you add one in 🧾 Brokers.'))) return;
    if (m === 'paper' && !confirm('Switch to PAPER? New buys are only recorded. A live position already open is still sold at its broker.')) return;
    _ovnPost('settings', { mode: m });
}
function _ovnAccount(i, on, lots) {
    const a = _ovnData.accounts.find(x => x.instance === i);
    if (!confirm(!on ? `Remove ${a.name}? No new buys there. An open position is still sold there.` : _ovnData.settings.mode === 'live'
        ? `Send REAL orders to ${a.name}, ${lots} lot(s) for each strategy, from the next buy?` : `Add ${a.name}, ${lots} lot(s) for each strategy? It stays on paper until you switch to Live.`)) return;
    _ovnPost('settings', on ? { broker: i, active: true, lots } : { broker: i, active: false });
}
function _ovnRun(what) {
    if (what === 'stop' && !confirm('Stop new buys? Open positions are still managed until they are sold.')) return;
    _ovnPost(what);
}
function _ovnSquareOff(id) {
    const p = id && _ovnData.positions.find(x => x.id === id);
    if (!confirm(id ? `Sell ${p ? p.tsym : 'this position'} now?` : `Sell all ${_ovnData.positions.length} open positions now?`)) return;
    _ovnPost('square-off', id ? { id } : { all: true });
}

// ── Active Trade (algo.js _ACTIVE_SOURCES) ──
function _ovnOpen(src, data) {
    return ((data && data.positions) || []).flatMap(p => p.legs.map(a => ({
        label: `${src.label} · ${p.symbol}`, tab: src.label, mode: p.mode, direction: p.right === 'CE' ? 'BUY' : 'SELL', instrument: `${p.tsym} × ${a.held}`, account: a.name,
        bought: true, sl: p.sl || null, target: null, entryPx: p.entry_premium, ltp: p.mark ?? undefined,
        pnl: p.mark ? a.cash + a.held * p.mark : undefined, entryTime: p.entry_time.slice(5, 16),
        startIso: p.entry_time.replace(' ', 'T'), capital: _capOf(p.entry_premium, a.held),
    })));
}
function _ovnDone(src, t) {
    return Object.values(t.legs).map(a => _activeDoneRow(src, {
        label: `${src.label} · ${t.symbol}`, tab: src.label, mode: t.mode, direction: t.option_type === 'CE' ? 'BUY' : 'SELL', instrument: t.tsym, account: a.name,
        entryTime: String(a.entry_time).replace(' ', 'T'), exitTime: String(a.exit_time).replace(' ', 'T'), entryPx: a.entry, exitPx: a.exit,
        pts: a.entry != null && a.exit != null ? +(a.exit - a.entry).toFixed(2) : null, gross: a.pnl, charges: a.charges, reason: t.result, capital: _capOf(a.entry, a.qty),
    }));
}
