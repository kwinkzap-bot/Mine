/* ⚡ 1-Min Scalping on /algo → Selling, laid out as 🌙 Overnight Momentum's tab (templates/algo_scalp.html): the NIFTY + SENSEX pair of /backtest's 1-Min Scalping, weekly options
   SOLD on a 1-minute signal and bought back the same day. Reads /api/algo/one-min-scalp/status every 5 s while open. Also gives algo.js its Active Trade readers. */
'use strict';

let _scpTimer = null, _scpData = null, _scpTrades = [], _scpBookSel = 'all';
const _scpEl = id => document.getElementById(id);
const _scpShown = () => _scpEl('algo-scalp-panel').classList.contains('active');

function _scpClearTimers() { clearTimeout(_scpTimer); _scpTimer = null; }
function _scpActivate() { _scpFetchStatus(); _scpFetchHistory(); }

function _scpFetchStatus() {
    _scpClearTimers();
    return fetch('/api/algo/one-min-scalp/status').then(r => r.json())
        .then(d => { if (d.success) _scpRender(d); else _scpEl('scpLastUpd').textContent = d.error || 'could not be read'; })
        .catch(() => { _scpEl('scpLastUpd').textContent = 'the app is not answering'; })
        .finally(() => { _scpClearTimers(); if (_scpShown()) _scpTimer = setTimeout(_scpFetchStatus, 5000); });
}
function _scpFetchHistory() {
    return fetch('/api/algo/one-min-scalp/history').then(r => r.json())
        .then(d => { if (d.success) { _scpTrades = d.trades; _scpRenderHistory(); if (_scpData) _scpDrawToday(_scpData, _stbbIstToday()); } }).catch(() => {});
}

const _SCP_STATUS = { open: ['In trade', 'info'], closed: ['Closed', 'neutral'], missed: ['Missed', 'neg'], none: ['No trade', 'neutral'] };
let _scpOne = '';                                           // '' = All strategies, else the index
const _scpSerial = { NIFTY: 1, SENSEX: 2 };
const _scpName = sym => `${sym} - Both - 1m`;
const _scpStrat = sym => `${_scpSerial[sym]}. ${_scpName(sym)}`;
const _scpSide = right => right === 'PE' ? 'Long' : 'Short';     // of the index: a PE is sold above the SMA, a CE below it
const _scpAt = t => t ? t.slice(11, 19) : '';

function _scpShow(sym) {
    _scpOne = sym;
    const sh = _scpEl('scpShell');
    sh.classList.toggle('agx-all', !sym);
    sh.querySelectorAll('.agx-row').forEach(r => r.classList.toggle('on', r.dataset.scp === sym));
    if (_scpData) _scpRender(_scpData);
    _scpRenderHistory();
}

// Today, one row per account: open positions, trades closed today, and the signals that were not taken.
function _scpTodayRows(d, trades, today) {
    const rows = [], leg = (sym, strike, right) => `${sym} ${strike} ${right}`;
    d.positions.forEach(p => p.legs.forEach(l => {
        const gross = p.mark ? l.cash + l.held * p.mark : null, charges = _stbbCharges(l.lots);
        rows.push({ id: p.id, symbol: p.symbol, at: p.entry_time, status: 'open', mode: p.mode, side: _scpSide(p.right), leg: leg(p.symbol, p.strike, p.right), index_entry: p.px,
                    acct: l.name, lots: l.lots, in_: `${_soN(p.entry_premium)} @ ${_scpAt(p.entry_time)}`, out_: p.mark ? `${_soN(p.mark)} (live)` : '…',
                    why: p.exit ? `Buying back: ${p.exit.reason}` : `${p.stop_name || 'Stop'} ${p.sl ? _soN(p.sl) : '—'}${p.target ? ` · target ${_soN(p.target)}` : ''}`, gross, charges, net: gross == null ? null : gross - charges, open: !p.exit, bad: l.unconfirmed });
    }));
    trades.filter(t => t.exit_time.slice(0, 10) === today).forEach(t => Object.values(t.legs).forEach(l => rows.push({
        symbol: t.symbol, at: t.entry_time, status: 'closed', mode: t.mode, side: _scpSide(t.option_type), leg: leg(t.symbol, t.strike, t.option_type), index_entry: t.index_entry, acct: l.name, lots: l.lots,
        in_: `${_soN(l.entry)} @ ${_scpAt(l.entry_time)}`, out_: l.exit == null ? '—' : `${_soN(l.exit)} @ ${_scpAt(l.exit_time)}`, why: t.result,
        gross: l.pnl, charges: l.charges, net: l.pnl - l.charges, bad: l.unconfirmed })));
    d.signals.filter(x => x.status !== 'sold').forEach(x => rows.push({ symbol: x.symbol, at: `${today} ${x.candle}`, status: x.status, mode: null, side: _scpSide(x.side),
        leg: x.strike ? leg(x.symbol, x.strike, x.side) : x.side, acct: '—', lots: '—', in_: `signal ${x.candle}`, out_: '—', why: x.why, gross: null, charges: null, net: null }));
    return rows.sort((a, b) => _scpSerial[a.symbol] - _scpSerial[b.symbol] || a.at.localeCompare(b.at));
}

function _scpRender(d) {
    const first = !_scpData, had = first ? 0 : _scpData.positions.length;
    _scpData = d;
    if (first) _scpRenderHistory();                          // the names come with the status
    const s = d.settings, live = d.mode === 'live', on = d.accounts.filter(a => a.active), today = _stbbIstToday();
    const badge = _scpEl('scpModeBadge');
    badge.textContent = live ? 'LIVE' : 'PAPER';
    badge.className = 'dg-badge ' + (live ? 'dg-badge--neg' : 'dg-badge--info');
    document.querySelectorAll('#scpModeSw button').forEach(b => { b.className = b.dataset.mode !== s.mode ? '' : s.mode === 'live' ? 'on live' : 'on'; });
    _scpEl('scpWhere').innerHTML = on.length ? `Broker${s.mode === 'live' ? '' : ' (when Live)'}: <b>${_soEsc(on.map(a => `${a.name} × ${a.lots || '?'} lot${a.lots === 1 ? '' : 's'}${a.why ? ' ⚠' : ''}`).join(', '))}</b>`
        : 'No broker — add one in 🧾 Brokers to go live';
    const bk = _scpEl('scpBkBtn'), n = live ? on.filter(a => a.tradable).length : 0;
    bk.textContent = n ? `🧾 Brokers · ${n} LIVE` : '🧾 Brokers · Paper';
    bk.classList.toggle('agx-bk-live', !!n);
    agxRunSw('scpRunSw', !!s.enabled);
    _scpEl('scpLastUpd').textContent = d.updated ? 'updated ' + d.updated.slice(0, 5) : '';
    const lots = _scpEl('scpLots');
    if (document.activeElement !== lots) lots.value = s.lots;

    _scpDrawToday(d, today);
    if (_scpOne) {
        _scpEl('scpTitle').textContent = _scpName(_scpOne);
        _scpEl('scpSym').textContent = _scpOne;
        _scpRule(d.rows.find(r => r.symbol === _scpOne));
    }
    _scpSpotLine(d);
    const other = _scpOne === 'NIFTY' ? 'SENSEX' : 'NIFTY';
    _scpEl('scpLog').innerHTML = d.log.filter(l => l.text.includes(_scpOne) || !l.text.includes(other)).slice(-30).reverse().map(l => `<div><b>${_soEsc(l.t)}</b> ${_soEsc(l.text)}</div>`).join('');
    _scpRenderAccounts(d);
    if (d.positions.length < had) _scpFetchHistory();
}

// The last candle read on each index: is it near a signal?
function _scpSpotLine(d) {
    _scpEl('scpSpot').textContent = !d.settings.enabled ? 'Stopped: no new sales' : !d.running ? 'Runs 08:51-15:30 on trading days; sells from 09:30 to 14:45'
        : d.rows.filter(r => r.now && (!_scpOne || r.symbol === _scpOne)).map(r => `${r.symbol} ${r.now.at}: ${_soN(r.now.close)}, ${r.now.close > r.now.sma ? 'above' : 'below'} SMA ${_soN(r.now.sma)}, RSI ${r.now.rsi}, ADX ${r.now.adx}`).join(' · ');
}

function _scpDrawToday(d, today) {
    const all = _scpTodayRows(d, _scpTrades, today), rows = all.filter(r => !_scpOne || r.symbol === _scpOne);
    // the list's ₹ = the tab bar's: a sold trade after charges, an open one before
    const total = (el, rs, lbl) => {
        const tr = rs.filter(r => r.status === 'open' || r.status === 'closed'), sum = tr.reduce((a, r) => a + ((r.status === 'closed' ? r.net : r.gross) || 0), 0), open = tr.filter(r => r.status === 'open').length;
        el.textContent = tr.length ? (sum < 0 ? '−₹' : '+₹') + Math.abs(Math.round(sum)).toLocaleString('en-IN') : '—';
        el.className = (lbl ? '' : 'agx-pnl ') + (tr.length ? sum > 0 ? 'pos' : sum < 0 ? 'neg' : '' : '');
        if (lbl) lbl.textContent = tr.length ? `Today · ${tr.length} trade${tr.length === 1 ? '' : 's'}${open ? ` · ${open} open` : ''}` : 'Today · no trade yet';
        return open;
    };
    const box = _scpEl('scpTotal');
    total(box.querySelector('b'), all, box.querySelector('span'));
    _scpEl('scpShell').querySelectorAll('.agx-row').forEach(r => {
        const open = total(r.querySelector('u'), all.filter(x => x.symbol === r.dataset.scp)), dot = r.querySelector('s');
        r.querySelector('b span').textContent = r.title = _scpName(r.dataset.scp);
        dot.className = 'agx-dot' + (!d.running ? (d.settings.enabled ? ' idle' : ' off') : d.mode === 'live' ? ' live' : ' run') + (open ? ' open' : '');
    });
    _scpEl('scpSquareAll').style.display = d.positions.length > 1 && !_scpOne ? '' : 'none';
    _scpEl('scpTrades').innerHTML = DataGrid.render({ rows, empty: _scpOne ? 'No signal yet today' : 'No trade yet today in any strategy', columns: [
        ...(_scpOne ? [] : [{ key: 'symbol', label: 'Strategy', strong: true, format: _scpStrat }]),
        { key: 'status', label: 'Status', format: v => (_SCP_STATUS[v] || [v])[0], badge: v => (_SCP_STATUS[v] || [, 'neutral'])[1] },
        { key: 'mode', label: 'Book', format: v => v ? v.toUpperCase() : '—', badge: v => v ? v === 'live' ? 'neg' : 'info' : 'neutral' },
        { key: 'side', label: 'Side', tone: v => v === 'Short' ? 'neg' : 'pos', strong: true },
        { key: 'index_entry', label: 'Index in', format: _stbbNum },
        { key: 'leg', label: 'Option' },
        { key: 'acct', label: 'Account', strong: true, format: (v, r) => r.bad ? v + ' ⚠' : v, title: (v, r) => r.bad ? 'The broker did not confirm every fill: check its order book' : '' },
        { key: 'lots', label: 'Lots' },
        { key: 'in_', label: 'Sold @' },
        { key: 'out_', label: 'Bought back @' },
        { key: 'why', label: 'Exit', title: v => v, format: v => v.length > 38 ? v.slice(0, 36) + '…' : v },
        { key: 'gross', label: 'Gross', format: v => v == null ? '—' : DataGrid.inr(v), tone: DataGrid.sign },
        { key: 'charges', label: 'Charges', format: _stbbInr },
        { key: 'net', label: 'Net P&L', strong: true, format: v => v == null ? '—' : DataGrid.inr(v), tone: DataGrid.sign },
        ...(d.positions.length ? [{ key: 'id', label: '', render: (v, r) => r.open ? `<button class="ag-btn ag-btn-strikes" onclick="_scpSquareOff('${_soEsc(v)}')">Close now</button>` : '' }] : []),
    ] });
}

function _scpRule(r) {
    const p = r.params, row = (k, ...v) => `<div class="agx-rule-row"><span class="agx-rule-k">${k}</span><span>${v.filter(Boolean).map(x => `<span class="agx-tag">${x}</span>`).join('')}</span></div>`;
    _scpEl('scpRule').innerHTML = row('Sell a PE', `1-minute close above SMA ${p.sma_len}`, `RSI ${p.rsi_len} falls under ${p.rsi_lo}`)
        + row('Sell a CE', `1-minute close below SMA ${p.sma_len}`, `RSI ${p.rsi_len} rises over ${p.rsi_hi}`)
        + row('Only when', `ADX ${p.adx_len} over ${p.adx_min}`, p.min_gap_pct ? `over ${p.min_gap_pct} % away from the SMA` : '', p.min_range ? `the day has moved over ${p.min_range} × its usual range` : '', `${p.entry_from} to ${p.entry_until}`, 'one trade at a time',
              p.cooldown ? `${p.cooldown} minutes after a losing trade` : '')
        + row('Option', `weekly, ${r.symbol === 'SENSEX' ? 3 * p.itm_pts : p.itm_pts} points in the money`, "next week's when the expiry is near")
        + row('Buy back', `stop ${p.sl_pct} % over the price sold at`, `once ${p.lock_pct} % is made: stop at cost, then ${p.trail_pct} % behind the lowest price`, p.target_pct ? `target ${p.target_pct} %` : 'no target', `${p.square_off}`)
        + row('Backtest', `${r.bt.trades} trades`, `net ${DataGrid.inr(r.bt.net)}`, `profit factor ${r.bt.pf}`, `max drawdown ₹${r.bt.dd.toLocaleString('en-IN')}`, '1 lot, 27 May 2024 to Dec 2026, after brokerage, no slippage');
}

// The same card as the other tabs' Brokers popup (strategy_brokers.js). Here an added broker is used only while the tab is on Live.
function _scpRenderAccounts(d) {
    const on = d.accounts.filter(a => a.active), live = d.mode === 'live' ? on.filter(a => a.tradable).length : 0;
    const today = _scpTodayRows(d, _scpTrades, _stbbIstToday()).filter(r => r.mode === 'live' && (r.status === 'open' || r.status === 'closed'));
    StratBrokers.card(_scpEl('scpAccounts'), {
        live, what: 'both strategies of 1-Min Scalping', maxLots: 10,
        head: live ? `LIVE at ${live} broker${live === 1 ? '' : 's'}` : !on.length ? 'PAPER — no broker' : d.settings.mode === 'live' ? 'PAPER — no added broker can trade' : 'PAPER — switch the tab to Live to use the broker',
        sub: 'Common to both strategies of 1-Min Scalping: a broker added or removed here applies to both. An open position is still bought back where it was sold.',
        rows: on.map(a => {
            const t = today.filter(r => r.acct === a.name);
            return { ...a, bad: !!a.why, note: a.why, title: a.why, trades: t.length, open: t.filter(r => r.status === 'open').length, pnl: t.reduce((n, r) => n + (r.net || 0), 0) };
        }),
        free: d.accounts.filter(a => !a.active).map(a => ({ ...a, note: a.why, disabled: !!a.why })),
        addNote: (d.settings.mode === 'live' ? 'Live from the next sale, no restart.' : 'Used once the tab is switched to Live, no restart.') + ' A sale needs about ₹2 lakh of margin a lot.',
        fullNote: d.accounts.length ? 'Every Zerodha account is already on this tab.' : 'No Zerodha account is set up.',
        onAdd: (i, lots) => _scpAccount(i, true, lots), onRemove: i => _scpAccount(i, false), onLots: (i, lots) => _scpPost('settings', { broker: i, lots }),
    });
}

function _scpSetBook(b) {
    _scpBookSel = b;
    document.querySelectorAll('#scpBook button').forEach(x => x.classList.toggle('active', x.dataset.book === b));
    _scpRenderHistory();
}
function _scpRenderHistory() {
    const trades = _scpTrades.filter(t => (!_scpOne || t.symbol === _scpOne) && (_scpBookSel === 'all' || t.mode === _scpBookSel)), net = trades.reduce((a, t) => a + t.net, 0), el = _scpEl('scpHistSum');
    el.textContent = trades.length ? `${trades.length} trades · ${Math.round(100 * trades.filter(t => t.net > 0).length / trades.length)}% won · net ${_stbbInr(net)}` : '';
    el.className = 'agx-histsum ' + (net > 0 ? 'ag-pos' : net < 0 ? 'ag-neg' : '');
    const rows = trades.flatMap(t => Object.values(t.legs).map(l => ({ ...t, acct: l.name, l_lots: l.lots, l_in: l.entry, l_out: l.exit, l_in_t: l.entry_time, l_out_t: l.exit_time,
                                                                     bad: l.unconfirmed, pnl: l.pnl, charges: l.charges, net: l.pnl - l.charges })));
    const when = v => v ? v.slice(11, 19) : '—';
    _scpEl('scpHistory').innerHTML = DataGrid.render({ rows, empty: 'No completed trades', columns: [
        { key: 'date', label: 'Date' },
        ...(_scpOne ? [] : [{ key: 'symbol', label: 'Strategy', strong: true, format: _scpStrat }]),
        { key: 'mode', label: 'Book', format: v => v.toUpperCase(), badge: v => v === 'live' ? 'neg' : 'info' },
        { key: 'option_type', label: 'Side', format: _scpSide, tone: v => v === 'PE' ? 'pos' : 'neg', strong: true },
        { key: 'acct', label: 'Account', strong: true, format: (v, r) => r.bad ? v + ' ⚠' : v },
        { key: 'l_in_t', label: 'In', format: when },
        { key: 'l_out_t', label: 'Out', format: when },
        { key: 'index_entry', label: 'Index in', format: _stbbNum },
        { key: 'index_exit', label: 'Index out', format: _stbbNum },
        { key: 'result', label: 'Exit', badge: v => v === 'Target' ? 'pos' : 'neutral' },
        { key: 'strike', label: 'Option', format: (v, t) => `${v} ${t.option_type} sold` },
        { key: 'l_in', label: 'Lots · premium', format: (v, t) => `${t.l_lots}× ${_stbbNum(v)}→${_stbbNum(t.l_out)}` },
        { key: 'pnl', label: 'Gross', format: _stbbInr, tone: DataGrid.sign },
        { key: 'charges', label: 'Charges', format: _stbbInr },
        { key: 'net', label: 'Net P&L', strong: true, format: _stbbInr, tone: DataGrid.sign },
    ] });
}

function _scpPost(path, body) {
    return fetch('/api/algo/one-min-scalp/' + path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body || {}) })
        .then(r => r.json()).then(d => { if (!d.success) alert(d.error || 'Not saved'); return d; })
        .catch(e => alert('The app did not answer: ' + e)).finally(_scpFetchStatus);
}
function _scpSetMode(m) {
    if (!_scpData || m === _scpData.settings.mode) return;
    const on = _scpData.accounts.filter(a => a.tradable);
    if (m === 'live' && !confirm('Switch 1-Min Scalping (NIFTY and SENSEX) to LIVE?\n\n' + (on.length
        ? `From the next signal, options are SOLD with real orders at: ${on.map(a => `${a.name} (${a.lots} lot${a.lots > 1 ? 's' : ''} each)`).join(', ')}.\n\nA sold option can lose more than it was sold for. The stop works only while this app runs and Kite is logged in; nothing rests at the broker. Margin is about ₹2 lakh a lot.`
        : 'No broker is added yet, so it stays on paper until you add one in 🧾 Brokers.'))) return;
    if (m === 'paper' && !confirm('Switch to PAPER? New sales are only recorded. A live position already open is still bought back at its broker.')) return;
    _scpPost('settings', { mode: m });
}
function _scpAccount(i, on, lots) {
    const a = _scpData.accounts.find(x => x.instance === i);
    if (!confirm(!on ? `Remove ${a.name}? No new sales there. An open position is still bought back there.` : _scpData.settings.mode === 'live'
        ? `Send REAL orders to ${a.name}, ${lots} lot(s) for each strategy, from the next signal?` : `Add ${a.name}, ${lots} lot(s) for each strategy? It stays on paper until you switch to Live.`)) return;
    _scpPost('settings', on ? { broker: i, active: true, lots } : { broker: i, active: false });
}
function _scpRun(what) {
    if (what === 'stop' && !confirm('Stop new sales? Open positions are still managed until they are bought back.')) return;
    _scpPost(what);
}
function _scpSquareOff(id) {
    const p = id && _scpData.positions.find(x => x.id === id);
    if (!confirm(id ? `Buy back ${p ? p.tsym : 'this position'} now?` : `Buy back all ${_scpData.positions.length} open positions now?`)) return;
    _scpPost('square-off', id ? { id } : { all: true });
}

// ── Active Trade (algo.js _ACTIVE_SOURCES). Direction is the option's: SELL. Its money is margin, which only the broker knows: ≈ ₹2 lakh a lot, the figure its backtest uses ──
const _SCP_MARGIN = 200000;
function _scpOpen(src, data) {
    return ((data && data.positions) || []).flatMap(p => p.legs.map(a => ({
        label: `${src.label} · ${p.symbol}`, tab: src.label, mode: p.mode, direction: 'SELL', instrument: `${p.tsym} × ${Math.abs(a.held)}`, account: a.name,
        sl: p.sl || null, target: p.target || null, entryPx: p.entry_premium, ltp: p.mark ?? undefined, capital: a.lots * _SCP_MARGIN, capAbout: true,
        pnl: p.mark ? a.cash + a.held * p.mark : undefined, entryTime: p.entry_time.slice(5, 16), startIso: p.entry_time.replace(' ', 'T'),
    })));
}
function _scpDone(src, t) {
    return Object.values(t.legs).map(a => _activeDoneRow(src, {
        label: `${src.label} · ${t.symbol}`, tab: src.label, mode: t.mode, direction: 'SELL', instrument: t.tsym, account: a.name,
        entryTime: String(a.entry_time).replace(' ', 'T'), exitTime: String(a.exit_time).replace(' ', 'T'), entryPx: a.entry, exitPx: a.exit, capital: a.lots * _SCP_MARGIN, capAbout: true,
        pts: a.entry != null && a.exit != null ? +(a.entry - a.exit).toFixed(2) : null, gross: a.pnl, charges: a.charges, reason: t.result,
    }));
}
