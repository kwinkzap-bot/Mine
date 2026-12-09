/* algo.js — Algo page: Active Trade (2nd Candle, TMF, CPR, Simple Trader, ST Touch Break) + 2nd Candle + 30-Min Fakeout + CPR Logic + EMA Confluence + Swing Momentum tabs */
'use strict';

let _scStatusTimer     = null;
let _scHistoryTimer    = null;
let _scLastEntryTime   = null;  // tracks last seen entry_time to detect trade changes
let _scLastActiveFlag  = false; // tracks last seen active flag
let _activeTimer       = null;
const _ALGO_TABS = ['active', 'sc', 'tmf', 'cpr', 'straddle',
    'simple-1', 'simple-2', 'simple-3', 'simple-4', 'simple-5', 'simple-6', 'simple-7',
    ...(window.MINE_TABS || []).map(m => m.key), ...(window.HULL_TABS || []).map(m => m.key),
    ...(window.TST_TABS || []).map(m => m.key), ...(window.SAI_TABS || []).map(m => m.key),
    ...(window.PF_SETS || []).flatMap(s => s.tabs.map(m => Object.assign({ pf: s.id, pfTitle: s.title }, m))).map(m => m.key),
    'ema-confluence', 'swing-momentum'];

// ── Option / Stock groups ──
// Every algo tab belongs to one group; Active Trade sits in both and reads only
// the current group's algos (its sources, ⚖ Compare and 🧩 Combined).
const _ALGO_STOCK_TABS = ['tmf', 'ema-confluence', 'swing-momentum'];
const _ALGO_SELLING_TABS = ['straddle'];   // Option Selling: the short-premium algos
const _ALGO_GROUPS = ['option', 'stock', 'selling'];
const _ALGO_GROUP_LABEL = { option: 'Option', stock: 'Stock', selling: 'Option Selling' };
const algoGroupOf = tab => _ALGO_STOCK_TABS.includes(tab) ? 'stock'
    : (_ALGO_SELLING_TABS.includes(tab) ? 'selling' : 'option');
const _algoGroupOk = g => _ALGO_GROUPS.includes(g) ? g : 'option';
let _algoGroup = (() => {
    try { return _algoGroupOk(localStorage.getItem('algo_group')); } catch { return 'option'; }
})();

// Round-trip charges are computed per trade from its own premium turnover
// (ZerodhaCharges, static/js/algo_charges.js) — a ₹250 option and a ₹40 one do
// not cost the same, which the old flat ₹135-a-lot figure could not express.
// The performance dashboards express ₹ P&L on a single-lot basis
// (opt_pnl_pts × lot_size), so charges are worked out on one lot to match.

// NIFTY lot size — fallback when a trade record has no lot_size field.
const _NIFTY_LOT_SIZE = 65;

// Unrealised ₹ for an open trade: (opt LTP − opt entry) × lot size.
function _activeOpenPnlInr(trade, live) {
    const optEntry = live && live.opt_entry_price != null
        ? live.opt_entry_price : (trade ? trade.opt_entry_price : null);
    const optCur = live ? live.opt_current_price : null;
    if (optCur == null || optEntry == null) return null;
    return (optCur - optEntry) * ((trade && trade.lot_size) ?? _NIFTY_LOT_SIZE);
}

// Option-premium tiles (Opt Entry / Opt LTP / Opt P&L) shared by every algo
// tab's Active Trade grid.
function _algoOptTiles(trade, live) {
    const optEntry = live && live.opt_entry_price != null
        ? live.opt_entry_price : trade.opt_entry_price;
    const optCur = live ? live.opt_current_price : null;
    const optPnl = _activeOpenPnlInr(trade, live);
    return [
        { label: 'Opt Entry',    value: optEntry != null ? '₹' + _num(optEntry) : '—' },
        { label: 'Opt LTP',      value: optCur   != null ? '₹' + _num(optCur)   : '…' },
        { label: 'Opt P&L (₹)', value: optPnl   != null ? _algoFmtInr(optPnl)   : '…',
          cls: _algoPnlCls(optPnl) },
    ];
}

// Which pair of price fields a trade books its ₹ P&L on: every option tab
// (2nd Candle) trades a bought option.
function _algoTradeLegs(t) {
    if (!t) return null;
    if (t.opt_pnl_inr != null || t.opt_entry_price != null) {
        return { inr: t.opt_pnl_inr, entry: t.opt_entry_price, exit: t.opt_exit_price };
    }
    return null;
}

// Round-trip Zerodha charges (₹) for one completed trade, on the single-lot
// basis the ₹ P&L itself uses. Both entry and exit are option legs, always
// bought first (CE for a BUY signal, PE for a SELL), so entry is the buy leg.
function _algoChargeParts(t) {
    const legs = _algoTradeLegs(t);
    if (!legs) return null;
    return ZerodhaCharges.breakdownForTrade({
        segment: 'option',
        entry:   legs.entry,
        exit:    legs.exit,
        qty:     (t.lot_size ?? _NIFTY_LOT_SIZE),
    });
}

function _algoCharges(t) {
    const parts = _algoChargeParts(t);
    return parts ? parts.total : 0;
}

// Realised ₹ for a completed trade, net of those charges.
function _algoNetInr(t) {
    const legs = _algoTradeLegs(t);
    if (!legs || legs.inr == null) return 0;
    return (Number(legs.inr) || 0) - _algoCharges(t);
}

// Total charges across a set of completed trades — the dashboards' Charges tile.
function _algoChargesTotal(trades) {
    return (trades || []).reduce((sum, t) => sum + _algoCharges(t), 0);
}

// "+₹1,908 (-₹79)" — net P&L with the charge that came out of it in brackets,
// the shape every executed-trade grid in the app now uses.
function _algoNetInrCell(t) {
    const legs = _algoTradeLegs(t);
    if (!legs || legs.inr == null) return '—';
    const chg = _algoCharges(t);
    return DataGrid.inr(_algoNetInr(t)) +
           (chg ? ` (-₹${Math.round(chg).toLocaleString('en-IN')})` : '');
}

// Hover text for that cell: the gross figure, then the charge itemised the way
// the contract note itemises it, so a figure here can be reconciled line by
// line against the real note rather than taken on trust.
function _algoNetInrTip(t) {
    const legs = _algoTradeLegs(t);
    if (!legs || legs.inr == null) return '';
    const p = _algoChargeParts(t);
    if (!p || !p.total) return '';
    const qty = t.lot_size ?? _NIFTY_LOT_SIZE;
    return `Gross ${DataGrid.inr(legs.inr)} − charges ₹${p.total.toFixed(2)}\n` +
           `Buy ${legs.entry} · Sell ${legs.exit} · Qty ${qty}\n` +
           `Brokerage ₹${p.brokerage.toFixed(2)} · STT ₹${p.stt.toFixed(2)} · ` +
           `Txn ₹${p.txn.toFixed(2)} · GST ₹${p.gst.toFixed(2)} · ` +
           `Stamp ₹${p.stamp.toFixed(2)} · SEBI ₹${p.sebi.toFixed(2)}`;
}

// ── Active Trade tab (every intraday live algo consolidated) ─────────────────
// The algos keep their books in different shapes — 2nd Candle a single
// `active_trade` on one lot, 30-Min Fakeout a per-stock map of cash
// positions, CPR Logic / Simple Trader / ST Touch Break a day's trade list
// with one leg per account — so each source names an `open` and a `done`
// reader that turn its own status / history into the two shapes this tab
// draws. Everything below them reads only those shapes.
//
//   open row: {label, mode, direction, instrument, entrySpot, liveSpot, sl,
//              target, entryPx, ltp, pnl, entryTime}
//   done row: {label, mode, direction, instrument, entryTime, exitTime, sortKey,
//              entryPx, exitPx, pts, gross, charges, net, tip, reason}

const _ACTIVE_LOT = _NIFTY_LOT_SIZE;

// "12:39" (CPR / Simple Trader) or an ISO stamp (2nd Candle / TMF) → a sortable
// local ISO string for today's trades.
function _activeIso(v) {
    if (v == null || v === '') return '';
    const s = String(v);
    return /^\d{1,2}:\d{2}(:\d{2})?$/.test(s) ? _activeTodayStr() + 'T' + s.padStart(5, '0') : s;
}

function _activeClock(v) {
    const iso = _activeIso(v);
    return iso ? _fmtTimeOnly(iso) : '—';
}

const _activeDir = v => {
    const d = String(v || '').toLowerCase();
    return (d === 'buy' || d === 'long') ? 'BUY' : (d === 'sell' || d === 'short') ? 'SELL' : (v || '—');
};

// One trade's per-account legs → quantity-weighted entry / exit / LTP, and the
// summed booked or marked ₹. A paper leg carries lots but no qty.
function _activeLegs(t) {
    const legs = Object.values((t && t.legs) || {});
    const qty = l => Number(l.qty) || (Number(l.lots) || 1) * _ACTIVE_LOT;
    const avg = key => {
        let num = 0, den = 0;
        legs.forEach(l => { if (l[key] != null) { num += Number(l[key]) * qty(l); den += qty(l); } });
        return den ? +(num / den).toFixed(2) : null;
    };
    const anyMtm = legs.some(l => l.mtm != null || l.pnl != null);
    return {
        legs, qty,
        entry: avg('entry'), exit: avg('exit'), ltp: avg('ltp'),
        mtm: anyMtm ? legs.reduce((a, l) => a + Number(l.pnl != null ? l.pnl : (l.mtm || 0)), 0) : null,
    };
}

// Zerodha option charges for every leg of a booked trade, summed.
function _activeLegCharges(legs, qty) {
    return legs.reduce((a, l) => {
        if (l.entry == null || l.exit == null) return a;
        const p = ZerodhaCharges.breakdownForTrade({ segment: 'option', entry: l.entry, exit: l.exit, qty: qty(l) });
        return a + (p ? p.total : 0);
    }, 0);
}

function _activeDoneRow(src, d) {
    const net = d.gross == null ? null : d.gross - (d.charges || 0);
    return Object.assign({ label: src.label, mode: d.mode || src.mode || 'live', sortKey: _activeIso(d.exitTime || d.entryTime) },
        d, { net, tip: d.tip || (d.gross != null && d.charges
            ? `Gross ${DataGrid.inr(d.gross)} − charges ₹${Number(d.charges).toFixed(2)}` : '') });
}

// ── per-algo readers ──
function _scOpen(src, data) {
    const trade = data && data.active && data.state ? data.state.active_trade : null;
    if (!trade) return [];
    const live = data.live || null;
    return [{
        label: src.label, mode: trade.mode || 'paper', direction: trade.direction,
        instrument: `${trade.option_type ?? ''} ${trade.strike ?? '—'}`.trim(),
        entrySpot: trade.entry_spot, liveSpot: live ? live.spot : undefined,
        sl: trade.sl_level, target: trade.target_level,
        entryPx: live && live.opt_entry_price != null ? live.opt_entry_price : trade.opt_entry_price,
        ltp: live ? live.opt_current_price : undefined,
        pnl: _activeOpenPnlInr(trade, live) ?? undefined,
        entryTime: trade.entry_time ? _fmtTimeOnly(trade.entry_time) : '—',
    }];
}

function _scDone(src, t) {
    const pts = t.opt_pnl_pts ?? (t.opt_exit_price != null && t.opt_entry_price != null
        ? +(t.opt_exit_price - t.opt_entry_price).toFixed(2) : null);
    return _activeDoneRow(src, {
        mode: t.mode || 'paper',
        // Paper as every other paper row reads; a live trade names its accounts (history `legs`).
        account: (t.mode || 'paper') === 'paper' ? 'Paper'
            : (Object.values(t.legs || {}).map(l => l && (l.name || l.broker)).filter(Boolean).join(', ') || '—'),
        direction: t.direction, instrument: `${t.option_type ?? ''} ${t.strike ?? '—'}`.trim(),
        entryTime: t.entry_time, exitTime: t.exit_time,
        entryPx: t.opt_entry_price, exitPx: t.opt_exit_price, pts,
        gross: t.opt_pnl_inr != null ? Number(t.opt_pnl_inr) : null,
        charges: _algoCharges(t), tip: _algoNetInrTip(t), reason: t.reason,
    });
}

function _tmfOpen(src, data) {
    const stocks = (data && data.stocks) || {};
    return Object.entries(stocks).filter(([, s]) => s.phase === 'in_position').map(([sym, s]) => {
        const long = String(s.direction).toLowerCase() === 'long';
        const pnl = s.ltp != null && s.entry_price != null && s.qty
            ? (Number(s.ltp) - Number(s.entry_price)) * Number(s.qty) * (long ? 1 : -1) : undefined;
        return {
            label: src.label, mode: s.mode || (data && data.mode) || 'live', direction: _activeDir(s.direction),
            instrument: `${sym} × ${s.qty ?? '—'}`, sl: s.sl_level, target: s.target_level,
            entryPx: s.entry_price, ltp: s.ltp, pnl,
            entryTime: s.entry_time ? _fmtTimeOnly(s.entry_time) : '—',
        };
    });
}

function _tmfDone(src, t) {
    const short = _activeDir(t.direction) === 'SELL';
    const parts = t.entry_price != null && t.exit_price != null && t.qty
        ? ZerodhaCharges.breakdownForTrade({ segment: 'equity_intraday', entry: t.entry_price,
                                              exit: t.exit_price, qty: t.qty, short }) : null;
    return _activeDoneRow(src, {
        mode: t.mode || 'live', direction: _activeDir(t.direction), instrument: `${t.symbol} × ${t.qty ?? '—'}`,
        entryTime: t.entry_time, exitTime: t.exit_time, entryPx: t.entry_price, exitPx: t.exit_price,
        pts: t.entry_price != null && t.exit_price != null
            ? +((t.exit_price - t.entry_price) * (short ? -1 : 1)).toFixed(2) : null,
        gross: t.pnl != null ? Number(t.pnl) : null, charges: parts ? parts.total : 0, reason: t.reason,
    });
}

// CPR Logic, Simple Trader and ST Touch Break: a day's trade list, one leg per account.
// A trade bought at two brokers is two rows: two orders, each with its own fill time, price
// and brokerage. A leg that never filled (refused, no lots flag) is not a row.
function _tradedLegs(t) {
    const all = Object.values((t && t.legs) || {});
    // History rows drop `error`, so a refused leg is known there by qty 0 (a paper leg has no qty).
    const traded = all.filter(l => l.entry != null && !(l.error && !l.qty) && !(l.qty === 0 || l.qty === '0'));
    return traded.length ? traded : all.slice(0, 1);
}

function _legsOpen(src, data) {
    const st = (data && data.state) || {};
    const trades = (st.day && st.day.trades) || [];
    const cpr = src.kind === 'cpr';
    return trades.filter(t => t.status === 'open').flatMap(t => {
        const legs = _tradedLegs(t);
        const base = {
            label: src.label, mode: t.mode || 'paper', direction: _activeDir(cpr ? t.trade : t.type),
            instrument: t.option ? `${t.option.type} ${t.option.strike}` : '—',
            entrySpot: cpr ? t.fill : t.index_entry, liveSpot: st.spot,
            // Hull Suite carries its index stop (cost after breakeven) and target; ST Touch Break its SuperTrend line
            sl: cpr ? t.sl : (t.cur_stop ?? t.stop_line), target: cpr || t.target != null ? t.target : undefined,
        };
        if (!legs.length) return [Object.assign(base, { account: '—', entryTime: _activeClock(cpr ? t.fill_time : t.entry_time) })];
        return legs.map(l => {
            const L = _activeLegs({ legs: [l] });
            return Object.assign({}, base, {
                account: l.name || '—',
                entryPx: L.entry, ltp: l.open === false ? (l.exit ?? undefined) : (L.ltp ?? undefined),
                pnl: L.mtm ?? undefined,
                entryTime: _activeClock(l.entry_time || (cpr ? t.fill_time : t.entry_time)),
            });
        });
    });
}

function _legsDone(src, t) {
    const legs = _tradedLegs(t);
    const tradeTime = src.kind === 'cpr' ? t.fill_time : t.entry_time;
    const base = { mode: t.mode, direction: _activeDir(t.side), instrument: `${t.option_type ?? ''} ${t.strike ?? '—'}`.trim(),
                   reason: t.result };
    if (legs.length <= 1) {
        const L = _activeLegs(t);
        const l = legs[0] || {};
        const charges = t.charges != null ? Number(t.charges) : _activeLegCharges(L.legs, L.qty);
        return [_activeDoneRow(src, Object.assign(base, {
            account: l.name || '—',
            entryTime: l.entry_time || tradeTime, exitTime: l.exit_time || t.exit_time,
            entryPx: L.entry, exitPx: L.exit,
            pts: L.entry != null && L.exit != null ? +(L.exit - L.entry).toFixed(2) : null,
            gross: t.pnl != null ? Number(t.pnl) : null, charges,
        }))];
    }
    // The row's own charges when it carries them; else the trade's split by each leg's lots
    // (the per-lot brokerage table), so the account rows still add up to the trade's total.
    const lots = legs.map(l => Number(l.lots) || 1);
    const lotSum = lots.reduce((a, b) => a + b, 0);
    return legs.map((l, i) => {
        const L = _activeLegs({ legs: [l] });
        const charges = l.charges != null ? Number(l.charges)
            : t.charges != null ? Number(t.charges) * lots[i] / lotSum : _activeLegCharges([l], L.qty);
        return _activeDoneRow(src, Object.assign({}, base, {
            account: l.name || '—',
            entryTime: l.entry_time || tradeTime, exitTime: l.exit_time || t.exit_time,
            entryPx: L.entry, exitPx: L.exit,
            pts: L.entry != null && L.exit != null ? +(L.exit - L.entry).toFixed(2) : null,
            gross: l.pnl != null ? Number(l.pnl) : (L.mtm ?? null), charges,
        }));
    });
}

// EMA Confluence: stock futures, carried overnight — an open position's entry is
// usually days old, so its time carries the date. P&L is the state's own
// unrealized_pnl (future LTP vs fill × qty); SL / target are spot levels.
function _emacOpen(src, data) {
    const stocks = (data && data.stocks) || {};
    const when = v => {
        if (!v) return '—';
        const d = new Date(v);
        return isNaN(d) ? String(v) : d.toLocaleString('en-IN', { day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit' });
    };
    return Object.entries(stocks).filter(([, s]) => s.phase === 'in_position').map(([sym, s]) => ({
        label: src.label, mode: s.mode || (data && data.mode) || 'paper', direction: _activeDir(s.direction),
        instrument: `${sym} ${s.future_month || ''} FUT × ${s.qty ?? '—'}`.replace(/\s+/g, ' '),
        entrySpot: s.spot_entry_price, liveSpot: s.spot_ltp ?? null,
        sl: s.sl_level, target: s.target_level,
        entryPx: s.entry_price, ltp: s.ltp ?? null,
        pnl: s.unrealized_pnl != null ? Number(s.unrealized_pnl) : undefined,
        entryTime: when(s.entry_time),
    }));
}

function _emacDone(src, t) {
    const short = _activeDir(t.direction) === 'SELL';
    const parts = t.entry_price != null && t.exit_price != null && t.qty
        ? ZerodhaCharges.breakdownForTrade({ segment: 'future', entry: t.entry_price,
                                              exit: t.exit_price, qty: t.qty, short }) : null;
    return _activeDoneRow(src, {
        mode: t.mode || 'paper', direction: _activeDir(t.direction), instrument: `${t.symbol} FUT × ${t.qty ?? '—'}`,
        entryTime: t.entry_time, exitTime: t.exit_time, entryPx: t.entry_price, exitPx: t.exit_price,
        pts: t.entry_price != null && t.exit_price != null
            ? +((t.exit_price - t.entry_price) * (short ? -1 : 1)).toFixed(2) : null,
        gross: t.pnl != null ? Number(t.pnl) : null, charges: parts ? parts.total : 0, reason: t.reason,
    });
}

// CPR Logic's status carries no current premium for an open leg (only its entry), so its LTP / P&L
// read '…' until the exit. Before the reader runs, each open leg is marked to the option's last price
// (GET /api/option-ltp, read-only): `ltp`, and `mtm` = (ltp − entry) × qty — what _activeLegs reads.
function _cprMarkLegs(data) {
    const trades = (((data || {}).state || {}).day || {}).trades || [];
    const open = trades.filter(t => t.status === 'open' && t.option);
    return Promise.all(open.map(t =>
        fetch(`/api/option-ltp?symbol=NIFTY&strike=${t.option.strike}&option_type=${t.option.type}`)
            .then(r => r.ok ? r.json() : null).catch(() => null)
            .then(d => {
                if (!d || !d.success || !(d.ltp > 0)) return;
                Object.values(t.legs || {}).forEach(l => {
                    if (!l.open || l.entry == null) return;
                    l.ltp = d.ltp;
                    l.mtm = +((d.ltp - l.entry) * (Number(l.qty) || (Number(l.lots) || 1) * _ACTIVE_LOT)).toFixed(2);
                });
            }))).then(() => data);
}

// `group` is the Option / Stock group whose Active Trade tab reads the source (default option).
const _ACTIVE_SOURCES = [
    { label: '2nd 30s Candle', url: '/api/algo/sc/status', histUrl: '/api/algo/sc/history',
      open: _scOpen, done: _scDone },
    { label: '30-Min Fakeout', group: 'stock', url: '/api/algo/thirty-min-fakeout/status',
      histUrl: '/api/algo/thirty-min-fakeout/history', open: _tmfOpen, done: _tmfDone },
    { label: 'EMA Confluence', group: 'stock', url: '/api/algo/ema-confluence/status',
      histUrl: '/api/algo/ema-confluence/history', open: _emacOpen, done: _emacDone },
    { label: 'CPR Logic', kind: 'cpr', url: '/api/algo/cpr-logic/status', histUrl: '/api/algo/cpr-logic/history',
      open: _legsOpen, done: _legsDone, mark: _cprMarkLegs },
    ...[1, 2, 3, 4, 5, 6, 7].map(n => ({
        label: `Simple Trader ${n}`, url: `/api/algo/simple-trader-${n}/status`,
        histUrl: `/api/algo/simple-trader-${n}/history`, open: _legsOpen, done: _legsDone, simple: n })),
    // ST Touch Break shows the same serial (each index's own, 1-8 / 1-13) and tab name as its /algo sub-tab and its alerts.
    ...(window.MINE_TABS || []).map((m, i) => ({
        label: `ST Touch Break · ${m.serial || i + 1}. ${m.tab || ''}`.trim(), url: `/api/algo/simple-trader-${m.n}/status`,
        histUrl: `/api/algo/simple-trader-${m.n}/history`, open: _legsOpen, done: _legsDone })),
    ...(window.HULL_TABS || []).map((m, i) => ({
        label: `Hull Suite · ${i + 1}. ${m.tab || ''}`.trim(), url: `/api/algo/simple-trader-${m.n}/status`,
        histUrl: `/api/algo/simple-trader-${m.n}/history`, open: _legsOpen, done: _legsDone })),    ...(window.TST_TABS || []).map((m, i) => ({
        label: `3 SuperTrend · ${m.serial || i + 1}. ${m.tab || ''}`.trim(), url: `/api/algo/simple-trader-${m.n}/status`,
        histUrl: `/api/algo/simple-trader-${m.n}/history`, open: _legsOpen, done: _legsDone })),
    ...(window.SAI_TABS || []).map((m, i) => ({
        label: `ALL Indicators · ${i + 1}. ${m.tab || ''}`.trim(), url: `/api/algo/simple-trader-${m.n}/status`,
        histUrl: `/api/algo/simple-trader-${m.n}/history`, open: _legsOpen, done: _legsDone })),
    ...(window.PF_SETS || []).flatMap(s => s.tabs.map(m => Object.assign({ pf: s.id, pfTitle: s.title }, m))).map(m => ({
        label: `${m.pfTitle} · ${m.serial}. ${m.family} · ${m.tab || ''}`.trim(), url: `/api/algo/simple-trader-${m.n}/status`,
        histUrl: `/api/algo/simple-trader-${m.n}/history`, open: _legsOpen, done: _legsDone })),
];


// Local YYYY-MM-DD (matches the `date` field the algos write in IST).
function _activeTodayStr() {
    const d = new Date();
    return d.getFullYear() + '-' +
        String(d.getMonth() + 1).padStart(2, '0') + '-' +
        String(d.getDate()).padStart(2, '0');
}

// ── All / Live / Paper filter ──
// Every card on the tab — the P&L tiles, Active Trades and Executed Trades —
// reads the same filtered set. The choice is a per-browser convenience.
let _activeFilter = (() => {
    try { return localStorage.getItem('algo_active_filter') || 'all'; } catch { return 'all'; }
})();
let _activeLast = { rows: [], trades: [] };

const _activeIsPaper = r => String(r.mode || 'live').toLowerCase() === 'paper';
const _activeKeep = r => _activeFilter === 'all' || (_activeFilter === 'paper') === _activeIsPaper(r);

// The buttons are put in the header from here, so the page needs no new template.
function _activeEnsureFilter() {
    if (document.getElementById('activeModeFilter')) return;
    const anchor = document.getElementById('activeRefreshBtn');
    if (!anchor || !anchor.parentNode) return;
    const wrap = document.createElement('div');
    wrap.className = 'rtp-period-tabs';
    wrap.id = 'activeModeFilter';
    wrap.style.marginRight = '8px';
    wrap.innerHTML = [['all', 'All'], ['live', 'Live'], ['paper', 'Paper']].map(([k, t]) =>
        `<button class="rtp-period-tab" data-filter="${k}" onclick="activeSetFilter('${k}')">${t}</button>`).join('');
    anchor.parentNode.insertBefore(wrap, anchor);
    _activeSyncFilterBtns();
}

function _activeSyncFilterBtns() {
    document.querySelectorAll('#activeModeFilter .rtp-period-tab').forEach(b =>
        b.classList.toggle('active', b.dataset.filter === _activeFilter));
}

function activeSetFilter(f) {
    _activeFilter = ['all', 'live', 'paper'].includes(f) ? f : 'all';
    try { localStorage.setItem('algo_active_filter', _activeFilter); } catch { /* per-browser only */ }
    _activeSyncFilterBtns();
    _activeRenderFiltered();
}

function _activeRenderFiltered() {
    _activeEnsureFilter();
    _cmpEnsureUi();
    const rows = _activeLast.rows.filter(_activeKeep);
    const trades = _activeLast.trades.filter(_activeKeep);
    _activeRender(rows);
    _activeRenderHistory(trades);
    _activeRenderPnl(rows, trades);
}

function _activeFetchAll(btn) {
    _activeEnsureFilter();
    if (btn) { btn.disabled = true; btn.classList.add('busy'); }
    const getJson = url => fetch(url).then(r => r.ok ? r.json() : null).catch(() => null);
    const group = _algoGroup;
    const reqs = _ACTIVE_SOURCES.filter(s => (s.group || 'option') === group).map(s =>
        Promise.all([getJson(s.url).then(d => d && s.mark ? s.mark(d) : d), getJson(s.histUrl)])
            .then(([data, hist]) => ({ src: s, data, hist })));
    Promise.all(reqs).then(results => {
        if (group !== _algoGroup) return;   // the group was switched while this was in flight
        const today = _activeTodayStr();
        const rows = [], todayTrades = [];
        results.forEach(({ src, data, hist }) => {
            // A Simple Trader tab is named for its strategy (status `strategy`).
            const s = src.simple && data && data.strategy
                ? Object.assign({}, src, { label: `Simple Trader ${src.simple} · ${data.strategy}` }) : src;
            try { rows.push(...s.open(s, data)); } catch (e) { console.warn('[active]', s.label, e); }
            ((hist && hist.trades) || []).forEach(t => {
                const d = t.date || (t.entry_time ? String(t.entry_time).slice(0, 10) : '');
                if (d !== today) return;
                try { todayTrades.push(...[].concat(s.done(s, t))); } catch (e) { console.warn('[active]', s.label, e); }
            });
        });
        // Newest exit first.
        todayTrades.sort((a, b) => String(b.sortKey).localeCompare(String(a.sortKey)));

        _activeLast = { rows, trades: todayTrades };
        _activeRenderFiltered();
        document.getElementById('activeLastUpd').textContent =
            new Date().toLocaleTimeString('en-IN', { hour: '2-digit', minute: '2-digit', second: '2-digit' });
    }).finally(() => {
        if (btn) { btn.disabled = false; btn.classList.remove('busy'); }
        // Auto-refresh only while this tab is still open
        clearTimeout(_activeTimer);
        const panel = document.getElementById('algo-active-panel');
        if (panel && panel.classList.contains('active')) {
            _activeTimer = setTimeout(() => _activeFetchAll(), 15000);
        }
    });
}

const _activeModeCol = {
    key: 'mode', label: 'Mode',
    format: m => (m || 'live').toLowerCase() === 'paper' ? 'Paper' : 'Live',
    badge:  m => (m || 'live').toLowerCase() === 'paper' ? 'warn' : 'pos',
};
const _activeDirCol = { key: 'direction', label: 'Direction', strong: true, tone: d => d === 'BUY' ? 'pos' : 'neg' };

function _activeRender(rows) {
    const badge    = document.getElementById('activeBadge');
    const badgeTxt = document.getElementById('activeBadgeText');
    const body     = document.getElementById('activeTradesBody');

    badge.className = 'ag-badge ' + (rows.length ? 'active' : 'inactive');
    badgeTxt.textContent = rows.length
        ? `${rows.length} active trade${rows.length > 1 ? 's' : ''}`
        : 'No active trades';

    // '…' means the live price has not answered yet — distinct from '—',
    // which the grid uses for "no value" (a level this algo does not have).
    const px  = v => v == null ? '—' : '₹' + _num(v);
    const ltp = v => v === undefined ? '…' : px(v);

    body.innerHTML = DataGrid.render({
        rows,
        empty: 'No active trades',
        columns: [
            { key: 'label', label: 'Logic Type', strong: true },
            _activeModeCol,
            _activeDirCol,
            { key: 'instrument', label: 'Instrument' },
            { key: 'account', label: 'Account', format: v => v || '—' },
            { label: 'Entry Spot', format: (_, r) => px(r.entrySpot) },
            { label: 'Live Spot',  format: (_, r) => r.entrySpot == null ? '—' : ltp(r.liveSpot) },
            { label: 'SL Level', tone: 'warn', format: (_, r) => px(r.sl) },
            { label: 'Target',   tone: 'pos',  format: (_, r) => px(r.target) },
            { label: 'Entry ₹',  format: (_, r) => px(r.entryPx) },
            { label: 'LTP ₹',    format: (_, r) => ltp(r.ltp) },
            { label: 'P&L (₹)', strong: true,
              format: (_, r) => r.pnl == null ? '…' : DataGrid.inr(r.pnl),
              tone:   (_, r) => r.pnl == null ? '' : DataGrid.sign(r.pnl) },
            { key: 'entryTime', label: 'Entry Time' },
        ],
    });
}

// ── Today's total P&L summary (realised from executed + unrealised from open) ──
function _activeRenderPnl(rows, todayTrades) {
    const statsEl = document.getElementById('activePnlStats');
    const netEl   = document.getElementById('activePnlNet');
    if (!statsEl) return;

    const done = todayTrades.filter(t => t.net != null);
    let realised = 0, wins = 0, losses = 0, charges = 0;
    done.forEach(t => {
        realised += t.net;             // ₹ net of round-trip charges
        charges  += t.charges || 0;
        if (t.net >= 0) wins++; else losses++;
    });

    // Unrealised ₹ across currently open trades.
    let unrealised = 0, openWithLive = 0;
    rows.forEach(r => { if (r.pnl != null) { unrealised += r.pnl; openWithLive++; } });

    const total  = realised + unrealised;
    const inrFmt = v => (v >= 0 ? '+₹' : '-₹') + Math.abs(Math.round(v)).toLocaleString('en-IN');

    const tiles = [
        { label: 'Total P&L (₹)',      value: inrFmt(total),      cls: _algoPnlCls(total) },
        { label: 'Realised (₹)',       value: inrFmt(realised),   cls: _algoPnlCls(realised) },
        { label: 'Unrealised (₹)',     value: openWithLive ? inrFmt(unrealised) : '—', cls: openWithLive ? _algoPnlCls(unrealised) : '' },
        { label: 'Executed Trades',    value: done.length },
        { label: 'Wins',               value: wins,   cls: 'ag-pos' },
        { label: 'Losses',             value: losses, cls: 'ag-neg' },
        { label: 'Open Trades',        value: rows.length },
        { label: 'Charges (₹)',        value: done.length ? '-₹' + Math.round(charges).toLocaleString('en-IN') : '—', cls: done.length ? 'ag-neg' : '' },
    ];

    statsEl.innerHTML = tiles.map(t =>
        `<div class="ag-stat">
            <span class="ag-stat-label">${t.label}</span>
            <span class="ag-stat-value ${t.cls || ''}">${t.value}</span>
        </div>`
    ).join('');

    if (netEl) {
        netEl.textContent = inrFmt(total);
        netEl.style.color = total >= 0 ? 'var(--ag-pos)' : 'var(--ag-neg)';
    }
}

// ── Today's executed (completed) trades across all live algos ─────────────────
// Reference implementation of the shared grid — see DataGrid in
// static/js/components/data-grid.js. Columns declare meaning; the component
// owns the markup.
function _activeRenderHistory(trades) {
    const countEl = document.getElementById('activeHistCount');
    const body    = document.getElementById('activeHistBody');
    if (!body) return;

    if (countEl) countEl.textContent = trades.length
        ? trades.length + ' trade' + (trades.length > 1 ? 's' : '') : '';

    body.innerHTML = DataGrid.render({
        rows:  trades,
        empty: 'No trades executed today',
        columns: [
            { key: 'label',     label: 'Logic Type', strong: true },
            _activeModeCol,
            _activeDirCol,
            { key: 'instrument', label: 'Instrument' },
            { key: 'account', label: 'Account', format: v => v || '—' },
            { key: 'entryTime', label: 'Entry Time', format: v => _activeClock(v) },
            { key: 'exitTime',  label: 'Exit Time',  format: v => _activeClock(v) },
            { key: 'entryPx',   label: 'Entry ₹', format: DataGrid.rupees },
            { key: 'exitPx',    label: 'Exit ₹',  format: DataGrid.rupees },
            { key: 'pts', label: 'Pts', strong: true,
              format: v => DataGrid.points(v), tone: v => DataGrid.sign(v) },
            { key: 'net', label: 'Net P&L (Bro)', strong: true,
              format: (v, t) => v == null ? '—' : DataGrid.inr(v) +
                  (t.charges ? ` (-₹${Math.round(t.charges).toLocaleString('en-IN')})` : ''),
              tone:   v => v == null ? '' : DataGrid.sign(v),
              title:  (_, t) => t.tip || '' },
            { key: 'reason', label: 'Reason',
              format: r => (r || '').replace(/_/g, ' '),
              badge:  r => _ALGO_REASON_TONE[r] || _activeReasonTone(r) },
        ],
    });
}

// ── ⚖ Compare: today's live trades vs the Backtest page's logic on today's candles ──
// GET /api/algo/compare-today/<key> per algo (service/live_vs_backtest.py): the algo's own
// backtest engine, built with the live settings, run on today's candles, paired with what live
// did. 30-Min Fakeout is per stock (basis 'equity': ₹ = points × the leg's own qty).
const _CMP_KEYS = () => _CMP_ALL_KEYS().filter(k => (k.key === 'tmf' ? 'stock' : algoGroupOf(k.key)) === _algoGroup);
const _CMP_ALL_KEYS = () => [
    { key: 'sc', label: '2nd 30s Candle' },
    { key: 'tmf', label: '30-Min Fakeout' },
    { key: 'cpr', label: 'CPR Logic' },
    ...[1, 2, 3, 4, 5, 6, 7].map(n => ({ key: 'st' + n, label: `Simple Trader ${n}` })),
    ...(window.MINE_TABS || []).map((m, i) =>
        ({ key: 'st' + m.n, label: `ST Touch Break · ${m.serial || i + 1}. ${m.tab || ''}`.trim() })),
    ...(window.HULL_TABS || []).map((m, i) => ({ key: 'st' + m.n, label: `Hull Suite · ${i + 1}. ${m.tab || ''}`.trim() })),    ...(window.TST_TABS || []).map((m, i) => ({ key: 'st' + m.n, label: `3 SuperTrend · ${m.serial || i + 1}. ${m.tab || ''}`.trim() })),
    ...(window.SAI_TABS || []).map((m, i) => ({ key: 'st' + m.n, label: `ALL Indicators · ${i + 1}. ${m.tab || ''}`.trim() })),
    ...(window.PF_SETS || []).flatMap(s => s.tabs.map(m => Object.assign({ pf: s.id, pfTitle: s.title }, m))).map(m => ({ key: 'st' + m.n, label: `${m.pfTitle} · ${m.serial}. ${m.family} · ${m.tab || ''}`.trim() })),
];
const _CMP_STATUS = { match: ['Match', 'pos'], fill: ['Fill differs', 'info'], differs: ['Logic differs', 'warn'],
                      live_only: ['Live only', 'neg'], backtest_only: ['Backtest only', 'neg'],
                      not_running: ['Not running', 'neutral'] };

function _cmpEnsureUi() {
    const anchor = document.getElementById('activeRefreshBtn');
    if (anchor && !document.getElementById('activeCompareBtn')) {
        const b = document.createElement('button');
        b.className = 'ag-btn ag-btn-strikes';
        b.id = 'activeCompareBtn';
        b.title = "Run each algo's Backtest logic on today's candles with its live settings and compare entries / exits";
        b.textContent = '⚖ Compare';
        b.style.marginRight = '6px';
        b.onclick = () => activeCompare(b);
        anchor.parentNode.insertBefore(b, anchor);
    }
    if (!document.getElementById('activeCompareCard')) {
        const hdr = document.querySelector('#algo-active-panel .ag-header');
        if (!hdr) return;
        const card = document.createElement('div');
        card.className = 'ag-card';
        card.id = 'activeCompareCard';
        card.style.display = 'none';
        card.innerHTML = `<div class="ag-card-hdr"><span class="ag-card-title">Live vs Backtest — Today</span>
            <span class="dg-card-meta" id="activeCompareMeta" style="margin-left:auto"></span>
            <button class="ag-btn" style="margin-left:8px" onclick="document.getElementById('activeCompareCard').style.display='none'">✕</button></div>
            <div class="ag-card-body" id="activeCompareBody" style="padding:8px 12px"></div>`;
        hdr.parentNode.insertBefore(card, hdr.nextSibling);
    }
}

async function activeCompare(btn) {
    _cmpEnsureUi();
    const card = document.getElementById('activeCompareCard');
    const body = document.getElementById('activeCompareBody');
    const meta = document.getElementById('activeCompareMeta');
    card.style.display = '';
    if (btn) { btn.disabled = true; btn.classList.add('busy'); }
    const keys = _CMP_KEYS();
    const results = new Array(keys.length);
    let done = 0;
    const draw = () => {
        const status = done < keys.length ? `running… ${done}/${keys.length}` : `${keys.length} algos · ${new Date().toLocaleTimeString('en-IN')}`;
        // Totals across the algos priced in ₹ (index-only ones are in points and not added in).
        const tot = { unit: 'inr', live: { v: 0, open: 0 }, bt: { v: 0, open: 0 } };
        let pts = null;
        keys.forEach((k, i) => {
            const r = results[i];
            if (!r || !r.success || !(r.rows || []).length) return;
            // An algo that never ran today has nothing live to compare against: kept out of the totals.
            const p = _cmpPnl(k, Object.assign({}, r, { rows: r.rows.filter(x => x.status !== 'not_running') }));
            const into = p.unit === 'inr' ? tot : (pts = pts || { unit: 'pts', live: { v: 0, open: 0 }, bt: { v: 0, open: 0 } });
            into.live.v += p.live.v; into.live.open += p.live.open; into.bt.v += p.bt.v;
            into.live.ch = (into.live.ch || 0) + (p.live.ch || 0); into.bt.ch = (into.bt.ch || 0) + (p.bt.ch || 0);
        });
        meta.innerHTML = `<span style="opacity:.75">${status}</span>`
            + `<span style="margin-left:14px;font-size:12px" title="1 lot per trade, before charges">${_cmpPnlHtml(tot, true)}</span>`
            + ((tot.live.ch || tot.bt.ch) ? `<span style="margin-left:10px;font-size:12px" title="Net of round-trip Zerodha charges on the same lot — the Executed Trades table's Net P&amp;L (Bro) basis">· after charges ${_cmpPnlHtml(_cmpNet(tot), true)}</span>` : '')
            + (pts && (pts.live.v || pts.bt.v) ? `<span style="font-size:12px;opacity:.85"> · index ${_cmpPnlHtml(pts, true)}</span>` : '');
        body.innerHTML = _cmpRender(keys, results);
    };
    draw();
    // Four at a time: each one runs an engine and may price option legs through Breeze.
    let next = 0;
    const worker = async () => {
        while (next < keys.length) {
            const i = next++;
            try {
                const r = await fetch(`/api/algo/compare-today/${keys[i].key}`);
                results[i] = await r.json().catch(() => ({ success: false, error: 'HTTP ' + r.status }));
            } catch (e) { results[i] = { success: false, error: String(e) }; }
            done++;
            draw();
        }
    };
    try { await Promise.all([worker(), worker(), worker(), worker()]); }
    finally { if (btn) { btn.disabled = false; btn.classList.remove('busy'); } }
}

function _cmpEsc(v) {
    return String(v ?? '').replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
}

// Live and backtest P&L of one algo's rows, on the same footing: 1 lot, before charges. With the
// backtest priced on the option (r.basis 'option') both sides are ₹ = (premium out − in) × lot —
// every leg here is a BOUGHT option. Index-only (CPR, or no Breeze) both sides are index points.
// The route names the lot (r.lot: SENSEX 20, BANKNIFTY 30 — ST Touch Break / 3 SuperTrend tabs too).
const _CMP_SENSEX = new Set(['st6', 'st7']);
function _cmpPnl(k, r) {
    const lot = Number(r.lot) || (_CMP_SENSEX.has(k.key) ? 20 : _NIFTY_LOT_SIZE);
    const opt = r.basis === 'option', eq = r.basis === 'equity';
    const one = t => {
        if (!t) return null;
        if (eq) return t.index_entry != null && t.index_exit != null && t.qty
            ? (t.index_exit - t.index_entry) * (t.side === 'SELL' ? -1 : 1) * t.qty : null;
        if (opt) return t.entry_premium != null && t.exit_premium != null
            ? (t.exit_premium - t.entry_premium) * lot : null;
        if (t.index_entry == null || t.index_exit == null) return null;
        return (t.index_exit - t.index_entry) * (t.side === 'SELL' ? -1 : 1);
    };
    // Round-trip Zerodha charges on the same lot — what the Executed Trades table's Net P&L (Bro) takes off.
    // A row carrying its own `charges` (the Simple Trader chassis: flat brokerage_for per leg) uses that.
    const fee = t => {
        if (t.charges != null) return Number(t.charges);
        if (typeof ZerodhaCharges === 'undefined') return 0;
        if (eq) return t.index_entry != null && t.index_exit != null && t.qty
            ? ZerodhaCharges.breakdownForTrade({ segment: 'equity_intraday', entry: t.index_entry, exit: t.index_exit,
                                                 qty: t.qty, short: t.side === 'SELL' }).total : 0;
        if (opt) return ZerodhaCharges.breakdownForTrade({ segment: 'option', entry: t.entry_premium,
                                                           exit: t.exit_premium, qty: lot }).total;
        return 0;
    };
    const sum = side => {
        let v = 0, n = 0, open = 0, ch = 0;
        (r.rows || []).forEach(x => {
            const t = x[side];
            if (!t) return;
            const p = one(t);
            if (p == null) { if (t.status === 'open') open++; return; }
            v += p; n++; ch += fee(t) || 0;
        });
        return { v, n, open, ch };
    };
    return { unit: opt || eq ? 'inr' : 'pts', live: sum('live'), bt: sum('backtest') };
}

// One algo's tooltip: gross − charges = the net the block shows (Executed Trades' Net P&L (Bro)).
function _cmpPnlTip(p, eq) {
    const f = v => _cmpFmt(v, p.unit);
    const one = (lbl, s) => `${lbl}: ${f(s.v)} gross − ₹${Math.round(s.ch || 0).toLocaleString('en-IN')} charges = ${f(s.v - (s.ch || 0))}`;
    return `${eq ? 'Each leg at its own quantity' : '1 lot per trade'}, after charges (as Executed Trades' Net P&L (Bro))\n`
        + one('Live', p.live) + '\n' + one('Backtest', p.bt);
}

// The same totals net of their charges.
function _cmpNet(p) {
    const n = s => Object.assign({}, s, { v: s.v - (s.ch || 0) });
    return Object.assign({}, p, { live: n(p.live), bt: n(p.bt) });
}

function _cmpFmt(v, unit) {
    if (unit === 'pts') return (v >= 0 ? '+' : '') + v.toFixed(1) + ' pts';
    return (v >= 0 ? '+₹' : '-₹') + Math.abs(Math.round(v)).toLocaleString('en-IN');
}

function _cmpPnlHtml(p, big) {
    const col = v => v > 0 ? 'var(--ag-pos)' : v < 0 ? 'var(--ag-neg)' : 'inherit';
    const part = (label, s) => `<span style="margin-left:${big ? 14 : 12}px;white-space:nowrap">${label}
        <b style="color:${col(s.v)}">${_cmpFmt(s.v, p.unit)}</b>${s.open ? ` <span style="opacity:.6">(+${s.open} open)</span>` : ''}</span>`;
    return part('Live', p.live) + part('Backtest', p.bt);
}

function _cmpRender(keys, results) {
    const tally = { match: 0, fill: 0, differs: 0, live_only: 0, backtest_only: 0, not_running: 0 };
    // An algo with no trade on either side today (or still being compared) is not listed (2026-12-08, the user).
    const errors = [], blocks = [];
    keys.forEach((k, i) => {
        const r = results[i];
        if (!r) return;
        if (!r.success) { errors.push(`${_cmpEsc(k.label)}: ${_cmpEsc(r.error || 'failed')}`); return; }
        Object.keys(tally).forEach(s => tally[s] += (r.summary || {})[s] || 0);
        if (!(r.rows || []).length) return;
        blocks.push(_cmpBlock(k, r));
    });
    const chip = (n, s) => `<span class="dg-badge dg-badge--${_CMP_STATUS[s][1]}" style="margin-right:6px">${_CMP_STATUS[s][0]}: ${n}</span>`;
    // "Not running" only when it happened: it is not a mismatch, just a day the algo was off.
    return `<div style="margin:4px 0 10px">${Object.entries(tally).filter(([s, n]) => n || s !== 'not_running').map(([s, n]) => chip(n, s)).join('')}</div>`
        + blocks.join('')
        + (errors.length ? `<div style="color:var(--ag-neg);font-size:12px;padding:4px 0">Could not compare — ${errors.join(' · ')}</div>` : '')
        + `<div style="font-size:11px;opacity:.7;padding-top:6px">Each cell reads live, then <span style="opacity:.55">/ backtest</span> where the two differ. <b>Fill differs</b> = same trade (side, minutes, index levels), only the option price apart: the backtest books the candle's close, live's market order fills seconds later. Each algo's P&L (right) is 1 lot per trade after charges — the Executed Trades table's Net P&L (Bro), on each algo's own charge rule (gross and charges on hover); the header shows the total before and after charges. CPR Logic's backtest leg is the ≈₹200 strike read on Fyers 1-minute bars where the index crossed. 30-Min Fakeout is per stock at each leg's own quantity, on live's target (the session high/low up to the entry — the Backtest page's full-session target is hindsight); a price under 0.1 % apart counts as the same. A difference under 1 min, 3 index pts or 2 premium pts counts as the same.</div>`;
}

function _cmpBlock(k, r) {
    const esc = DataGrid.escape || _cmpEsc;
    const n2 = v => Number(v).toLocaleString('en-IN', { maximumFractionDigits: 2 });
    // live / backtest in one cell; the backtest half only when it differs.
    const pair = (get, fmt = v => v) => (_, x) => {
        const a = get(x.live), b = get(x.backtest);
        const A = a == null ? '—' : String(fmt(a)), B = b == null ? '—' : String(fmt(b));
        return A === B ? esc(A) : `${esc(A)} <span style="opacity:.55">/ ${esc(B)}</span>`;
    };
    const opt = t => t && t.strike != null ? `${t.option_type} ${t.strike}` : null;
    const why = x => x.diffs.length
        ? x.diffs.map(d => `${d.field}: ${d.live} vs ${d.backtest}${d.gap != null ? ` (${d.gap})` : ''}`).join('; ')
        : x.status === 'match' ? '—'
        : x.status === 'live_only' ? 'Backtest took no trade near this entry'
        : x.status === 'backtest_only' ? 'Live took no trade here'
        : x.status === 'not_running' ? 'The live algo did not run today (added later, or off)' : '';
    const eq = r.basis === 'equity';
    const head = [
        { key: 'status', label: 'Status', format: v => _CMP_STATUS[v][0], badge: v => _CMP_STATUS[v][1] },
        ...(eq ? [{ label: 'Stock', strong: true, format: (_, x) => (x.live || x.backtest).symbol }] : []),
        { label: 'Side', strong: true, format: (_, x) => (x.live || x.backtest).side,
          tone: (_, x) => (x.live || x.backtest).side === 'BUY' ? 'pos' : 'neg' },
        { label: 'Entry',     render: pair(t => t && t.entry_time) },
        { label: 'Exit',      render: pair(t => t && t.exit_time) },
        { label: eq ? 'Price In' : 'Index In',   render: pair(t => t && t.index_entry, n2) },
        { label: eq ? 'Price Out' : 'Index Out', render: pair(t => t && t.index_exit, n2) },
    ];
    const tail = eq ? [
        { label: 'SL',     render: pair(t => t && t.sl, n2) },
        { label: 'Target', render: pair(t => t && t.target, n2) },
        { label: 'Qty',    render: pair(t => t && t.qty) },
    ] : [
        { label: 'Option',    render: pair(opt) },
        { label: 'Prem In',   render: pair(t => t && t.entry_premium, n2) },
        { label: 'Prem Out',  render: pair(t => t && t.exit_premium, n2) },
    ];
    const grid = DataGrid.render({
        rows: r.rows,
        columns: [...head, ...tail,
            { label: 'Reason',    render: pair(t => t && (t.reason || t.status)) },
            { label: 'Differences', format: (_, x) => why(x) },
        ],
    });
    return `<div style="margin:12px 0 4px;font-weight:700;display:flex;align-items:baseline;flex-wrap:wrap;gap:4px">
            <span>${esc(k.label)}
            <span style="font-weight:400;font-size:11px;opacity:.7"> — ${esc(r.source || '')}${r.basis === 'index' ? ' · index only' : ''}</span>
            ${r.warning ? `<span style="font-weight:400;font-size:11px;color:var(--ag-neg)"> · ${esc(r.warning)}</span>` : ''}</span>
            <span style="margin-left:auto;font-size:12px;font-weight:500" title="${_cmpPnlTip(_cmpPnl(k, r), eq)}">${_cmpPnlHtml(_cmpNet(_cmpPnl(k, r)))}</span></div>
        ${grid}`;
}

// Reasons the newer algos write in words ("Target Hit", "SuperTrend stop", "SL").
function _activeReasonTone(r) {
    const s = String(r || '').toLowerCase();
    if (/target|profit/.test(s)) return 'pos';
    if (/\bsl\b|stop|backstop/.test(s)) return 'neg';
    return 'neutral';
}

// Exit reasons → grid badge tones. TARGET reads as a win, SL as a loss;
// EOD is a non-event, so it stays neutral rather than colouring the row.
const _ALGO_REASON_TONE = {
    TARGET:        'pos',
    SL:            'neg',
    EOD:           'neutral',
    TIME_EXIT:     'neutral',
    MANUAL:        'special',
    RANGE_RECLAIM: 'info',
};

// ── Executed-trade history grid — shared by every algo tab ────────────────────
// Every option tab renders the same table; they differ in exactly one thing,
// so that is the only parameter: which delete handler the row button calls.
function _algoHistoryGrid(trades, { onDelete } = {}) {
    // Newer trades store points; older rows only carry the two prices.
    const pts = t => t.opt_pnl_pts ?? (
        t.opt_exit_price != null && t.opt_entry_price != null
            ? +(t.opt_exit_price - t.opt_entry_price).toFixed(2) : null);

    return DataGrid.render({
        rows: trades,
        empty: 'No completed trades',
        columns: [
            { label: 'Date',
              format: (_, t) => t.date || (t.entry_time ? t.entry_time.slice(0, 10) : '—') },
            { key: 'entry_time', label: 'Entry Time', format: v => v ? _fmtTimeOnly(v) : '—' },
            { key: 'exit_time',  label: 'Exit Time',  format: v => v ? _fmtTimeOnly(v) : '—' },
            { label: 'Strike',
              format: (_, t) => `${t.strike ?? '—'} ${t.option_type ?? ''}`.trim() },
            { key: 'opt_entry_price', label: 'Opt Entry', format: DataGrid.rupees },
            { key: 'opt_exit_price',  label: 'Opt Exit',  format: DataGrid.rupees },
            { key: 'entry_spot', label: 'N Entry', format: v => '₹' + _num(v) },
            { key: 'exit_spot',  label: 'N Exit',  format: v => '₹' + _num(v) },
            { key: 'pnl_pts', label: 'N Pts', strong: true,
              format: v => v == null ? '—' : (v >= 0 ? '+' : '') + Number(v).toFixed(1) + ' pts',
              // Matches the original `(pnl_pts || 0) >= 0` — a missing value
              // shows a dash but still reads as non-negative.
              tone: v => (v || 0) >= 0 ? 'pos' : 'neg' },
            { label: 'Opt Pts', strong: true,
              format: (_, t) => DataGrid.points(pts(t)),
              tone:   (_, t) => DataGrid.sign(pts(t)) },
            // Net of Zerodha charges — no separate brokerage column, the cost
            // comes out of the P&L itself and shows in brackets after it.
            { key: 'opt_pnl_inr', label: 'Net Opt P&L (Bro)', strong: true,
              format: (_, t) => _algoNetInrCell(t),
              tone:   (_, t) => t.opt_pnl_inr == null ? '' : DataGrid.sign(_algoNetInr(t)),
              title:  (_, t) => _algoNetInrTip(t) },
            { key: 'reason', label: 'Reason',
              format: r => (r || '').replace(/_/g, ' '),
              badge:  r => _ALGO_REASON_TONE[r] || 'neutral' },
            { label: '', cellClass: 'ag-hist-td-del',
              render: (_, t) => `<button class="ag-hist-del-btn" title="Delete record"` +
                  ` onclick="${onDelete}('${(t.entry_time || '').replace(/"/g, '&quot;')}')">&#128465;</button>` },
        ],
    });
}

function algoLoad() {
    const hash = location.hash.replace('#', '');
    if (hash === 'stock' || hash === 'option' || hash === 'selling') { algoSetGroup(hash); }
    else {
        if (hash === 'active') _algoGroup = 'option';
        algoSwitch(_ALGO_TABS.includes(hash) ? hash : 'active');
    }
    _algoLoadStrikeModes();
}

// ── Strike-selection mode (dropdown next to the Δ Strikes button) ─────────────
// 'premium250' (default): strike whose premium is nearest ₹250.
// 'premium':            strike priced inside ₹300–350, nearest ₹300.
// 'delta':              classic ±0.90-delta strike with the ₹500 premium cap.

const _ALGO_STRIKE_MODE_SELECTS = {
    sc: 'scStrikeMode',
};

function _algoLoadStrikeModes() {
    Object.entries(_ALGO_STRIKE_MODE_SELECTS).forEach(([algo, id]) => {
        const sel = document.getElementById(id);
        if (!sel) return;
        fetch(`/api/algo/${algo}/strike-mode`)
            .then(r => r.json())
            .then(d => { if (d.success && d.mode) sel.value = d.mode; })
            .catch(() => {});
    });
}

function _algoSetStrikeMode(algo, sel) {
    const mode = sel.value;
    sel.disabled = true;
    fetch(`/api/algo/${algo}/strike-mode`, {
        method:  'POST',
        headers: { 'Content-Type': 'application/json' },
        body:    JSON.stringify({ mode }),
    })
        .then(r => r.json())
        .then(d => {
            sel.disabled = false;
            if (!d.success) {
                alert('Failed to save strike mode: ' + (d.error || 'Unknown error'));
                _algoLoadStrikeModes();   // revert to server value
            }
        })
        .catch(e => {
            sel.disabled = false;
            alert('Request failed: ' + e);
            _algoLoadStrikeModes();
        });
}

// ── Start | Stop switch (2026-12-08 night): one toggle in place of two buttons, styled as Live | Paper ──
// `on` = the algo is enabled (takes new entries). The side it is on is filled and inert; the other is the action.
function agxRunSw(id, on) {
    const el = typeof id === 'string' ? document.getElementById(id) : id;
    if (!el) return;
    el.querySelectorAll('[data-run]').forEach(b => {
        const mine = (b.dataset.run === 'start') === !!on;
        b.classList.toggle('on', mine);
        b.disabled = mine;
        b.setAttribute('aria-pressed', mine ? 'true' : 'false');
    });
}

// ── Tab switching ─────────────────────────────────────────────────────────────

// Show the group's tabs, light its button, title the Active Trade panel.
function _algoSyncGroupUi() {
    _ALGO_GROUPS.forEach(g => {
        const b = document.getElementById('algo-grp-' + g);
        if (b) b.classList.toggle('active', g === _algoGroup);
    });
    document.querySelectorAll('.ag-tab-bar .ag-tab[data-grp]').forEach(b =>
        b.classList.toggle('ag-grp-hidden', b.dataset.grp !== _algoGroup));
    const title = document.getElementById('activeTitle');
    if (title) title.textContent = `Active Trades — ${_ALGO_GROUP_LABEL[_algoGroup]} Algos`;
}

function algoSetGroup(g) {
    g = _algoGroupOk(g);
    if (g !== _algoGroup) {
        _activeLast = { rows: [], trades: [] };   // the other group's rows must not linger
        const card = document.getElementById('activeCompareCard');
        if (card) card.style.display = 'none';
    }
    _algoGroup = g;
    try { localStorage.setItem('algo_group', g); } catch { /* per-browser only */ }
    algoSwitch('active');
    _activeRenderFiltered();   // clear the grids at once; the fetch fills them
}

function algoSwitch(tab) {
    if (tab !== 'active' && algoGroupOf(tab) !== _algoGroup) {
        _algoGroup = algoGroupOf(tab);
        _activeLast = { rows: [], trades: [] };
        try { localStorage.setItem('algo_group', _algoGroup); } catch { /* per-browser only */ }
    }
    _algoSyncGroupUi();
    _ALGO_TABS.forEach(t => {
        document.getElementById('algo-' + t + '-panel').classList.toggle('active', t === tab);
        // the seven Simple Trader strategies share one top tab ('simple'), with sub-tabs inside
        // the Mine group's algos (ST Touch Break on NIFTY) are one top tab ('mine') the same way
        const grp = t.startsWith('simple-') ? 'simple-' : (t.startsWith('mine-') ? 'mine-' : (t.startsWith('hull-') ? 'hull-' : (t.startsWith('tst-') ? 'tst-' : (t.startsWith('sai-') ? 'sai-' : (t.startsWith('ar1-') ? 'ar1-' : (t.startsWith('bs1-') ? 'bs1-' : null))))));
        const top = grp ? grp.slice(0, -1) : t;
        const btn = document.getElementById('algo-tab-' + top);
        const on = grp ? tab.startsWith(grp) : t === tab;
        if (btn) btn.classList.toggle('active', on);
    });
    // Active Trade's address names its group: #active (Option) / #stock / #selling.
    history.replaceState(null, '', '#' + (tab === 'active' && _algoGroup !== 'option' ? _algoGroup : tab));
    clearTimeout(_scStatusTimer);
    clearTimeout(_scHistoryTimer);
    clearTimeout(_activeTimer);
    if (typeof _tmfClearTimers === 'function') _tmfClearTimers();
    if (typeof _cprClearTimers === 'function') _cprClearTimers();
    if (typeof _strClearTimers === 'function') _strClearTimers();
    if (typeof _stbbClearTimers === 'function') _stbbClearTimers();
    if (typeof _emacClearTimers === 'function') _emacClearTimers();
    if (tab === 'active') {
        _activeFetchAll();
    } else if (tab === 'sc') {
        scLoadSettings();
        _scFetchStatus();
        _scFetchHistory();
    } else if (tab === 'tmf') {
        _tmfFetchStatus();
        _tmfFetchHistory();
    } else if (tab === 'cpr') {
        _cprFetchStatus();
        _cprFetchHistory();
    } else if (tab === 'straddle') {
        _strFetchStatus();
        _strFetchHistory();
    } else if (tab.startsWith('simple-') || tab.startsWith('mine-') || tab.startsWith('hull-') || tab.startsWith('tst-') || tab.startsWith('sai-') || tab.startsWith('ar1-') || tab.startsWith('bs1-')) {
        _stbbActivate(tab);
    } else if (tab === 'ema-confluence') {
        _emacFetchStatus();
        _emacFetchHistory();
    } else if (tab === 'swing-momentum') {
        _smLiveFetchConfigs();
    }
}

// ── Shared dashboard helpers (Active tab + per-algo performance cards) ────────

// Plugin: draw +/- ₹ labels above/below each breakdown bar.
const _algoBarLabelPlugin = {
    id: 'algoBarLabels',
    afterDatasetsDraw(chart, _, opts) {
        const { ctx, data } = chart;
        const m = chart.getDatasetMeta(0);
        ctx.save();
        ctx.font = '600 9px -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif';
        ctx.textAlign = 'center';
        m.data.forEach((bar, i) => {
            const v = data.datasets[0].data[i];
            if (v == null) return;
            ctx.fillStyle = v >= 0 ? '#16a34a' : '#dc2626';
            if (v >= 0) { ctx.textBaseline = 'bottom'; ctx.fillText(opts.fmt(v), bar.x, bar.y - 3); }
            else        { ctx.textBaseline = 'top';    ctx.fillText(opts.fmt(v), bar.x, bar.y + 3); }
        });
        ctx.restore();
    }
};

function _algoMaxDrawdown(trades) {
    const sorted = [...trades].sort((a, b) => new Date(a.entry_time) - new Date(b.entry_time));
    let cum = 0, peak = 0, maxDD = 0;
    sorted.forEach(t => {
        cum += _algoNetInr(t);
        if (cum > peak) peak = cum;
        const dd = cum - peak;
        if (dd < maxDD) maxDD = dd;
    });
    return maxDD;   // ≤ 0
}

function _algoPeriodKey(d, period) {
    if (period === 'daily')  return d.toISOString().slice(0, 10);
    if (period === 'weekly') {
        const x = new Date(d); x.setHours(0, 0, 0, 0);
        x.setDate(x.getDate() - x.getDay() + 1);   // Monday
        return x.toISOString().slice(0, 10);
    }
    if (period === 'monthly') return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`;
    return `${d.getFullYear()}`;
}

function _algoFmtInr(inr) {
    if (inr == null) return '…';
    return (inr >= 0 ? '+₹' : '-₹') + Math.abs(inr).toFixed(0);
}

function _algoPnlCls(val) {
    if (val == null) return '';
    return val >= 0 ? 'ag-pos' : 'ag-neg';
}



// ══════════════════════════════════════════════════════════════════════════════
// 2nd 30-Sec Candle live algo
// ══════════════════════════════════════════════════════════════════════════════

let _scEquityChart    = null;
let _scBreakdownChart = null;
let _scDashTrades     = [];
let _scDashPeriod     = 'monthly';

// ── SC settings ────────────────────────────────────────────────────────────────

function scLoadSettings() {
    fetch('/api/algo/sc/settings')
        .then(r => r.json())
        .then(d => {
            if (!d.success || !d.params) return;
            const p = d.params;
            const ci = document.getElementById('scAlgoCandleIndex');
            const rr = document.getElementById('scAlgoRrRatio');
            const ct = document.getElementById('scAlgoCutoff');
            const dr = document.getElementById('scAlgoDirection');
            if (ci) ci.value = p.candle_index;
            if (rr) rr.value = String(p.rr_ratio);
            if (ct) ct.value = String(p.exit_hour).padStart(2, '0') + ':' + String(p.exit_minute).padStart(2, '0');
            if (dr) dr.value = p.enable_long && p.enable_short ? 'both' : (p.enable_long ? 'long' : 'short');
        })
        .catch(() => {});
}

function scSaveSettings(btn) {
    const ci  = parseInt(document.getElementById('scAlgoCandleIndex')?.value || 2);
    const rr  = parseFloat(document.getElementById('scAlgoRrRatio')?.value || 3);
    const ct  = (document.getElementById('scAlgoCutoff')?.value || '15:25').split(':');
    const dir = document.getElementById('scAlgoDirection')?.value || 'both';
    const payload = {
        candle_index: ci,
        rr_ratio:     rr,
        exit_hour:    parseInt(ct[0] || 15),
        exit_minute:  parseInt(ct[1] || 25),
        enable_long:  dir !== 'short',
        enable_short: dir !== 'long',
    };
    _setBusy(btn, 'Saving…');
    fetch('/api/algo/sc/settings', {
        method:  'POST',
        headers: { 'Content-Type': 'application/json' },
        body:    JSON.stringify(payload),
    })
        .then(r => r.json())
        .then(d => {
            _unbusy(btn, 'Save');
            if (!d.success) { alert('Save failed: ' + (d.error || 'Unknown error')); return; }
            const msg = document.getElementById('scSettingsMsg');
            if (msg) { msg.textContent = 'Saved ✓'; setTimeout(() => { msg.textContent = ''; }, 2500); }
        })
        .catch(e => { _unbusy(btn, 'Save'); alert('Request failed: ' + e); });
}

// ── SC Live / Paper (SC_MODE) ───────────────────────────────────────────────
// Persisted, re-read by the thread at every entry — no restart. A trade already
// at a broker is exited there whatever the toggle says later.
let _scMode = 'paper';

function _scRenderMode(data) {
    if (!data || !data.mode) return;
    _scMode = data.mode === 'live' ? 'live' : 'paper';
    document.querySelectorAll('#scModeToggle .rtp-period-tab').forEach(b =>
        b.classList.toggle('active', b.dataset.mode === _scMode));
    const accts = data.accounts || [];
    const ok = accts.filter(a => a.ok);
    const b = document.getElementById('scModeBadge');
    if (b) {
        if (_scMode === 'paper') {
            b.className = 'dg-badge dg-badge--info'; b.textContent = 'PAPER';
            b.title = 'Simulated at the option LTP and recorded — no order reaches any broker';
        } else if (data.live_armed) {
            b.className = 'dg-badge dg-badge--neg'; b.textContent = 'LIVE ORDERS';
            b.title = 'Real orders at: ' + ok.map(a => `${a.name} × ${a.lots} lot(s)`).join(', ');
        } else {
            b.className = 'dg-badge dg-badge--warn'; b.textContent = 'LIVE · NO ACCOUNT';
            b.title = 'Live mode, but no zerodha/fyers account has BROKER_N_SC_ACTIVE=true and BROKER_N_SC_LOTS set — an entry would send nothing';
        }
    }
    const live = _scMode === 'live';
    // The accounts a live entry reaches, by name — always shown, so it is clear
    // where the next order goes (Paper: where it WOULD go once switched to Live).
    const box = document.getElementById('scAccounts');
    if (box) {
        const esc = v => String(v ?? '').replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
        box.innerHTML = !accts.length
            ? '<span style="color:#c62828">No broker has BROKER_N_SC_ACTIVE=true</span>'
            : (live ? 'Broker: ' : 'Broker (when Live): ') + accts.map(a => a.ok
                ? `<b style="color:${live ? '#c62828' : '#455a64'}">${esc(a.name)}</b> × ${a.lots} lot${a.lots > 1 ? 's' : ''}`
                : `<span style="color:#b26a00;text-decoration:line-through" title="${esc(a.why)}">${esc(a.name)}</span> <span style="color:#b26a00">(${esc(a.why)})</span>`
              ).join(' · ');
    }
    const t1 = document.getElementById('scTitleMode'); if (t1) t1.textContent = live ? 'Live Trade' : 'Paper Trade';
    const t2 = document.getElementById('scTabMode'); if (t2) t2.textContent = live ? '(Live)' : '(Paper)';
}

function scSetMode(mode) {
    if (mode === _scMode) return;
    if (mode === 'live' &&
        !confirm('Switch 2nd 30s Candle to LIVE? From the next entry, a real MARKET buy goes to every account with BROKER_N_SC_ACTIVE=true, at BROKER_N_SC_LOTS lots each, with a backstop SL-M.')) return;
    if (mode === 'paper' &&
        !confirm('Switch 2nd 30s Candle to PAPER? New entries are simulated only. A trade already at a broker is still exited there.')) return;
    fetch('/api/algo/sc/settings', {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ mode }),
    })
        .then(r => r.json())
        .then(d => {
            if (!d.success) { alert('Mode change failed: ' + (d.error || 'Unknown error')); return; }
            _scRenderMode(d);
            _scFetchStatus();
        })
        .catch(e => alert('Request failed: ' + e));
}

// ── SC status ───────────────────────────────────────────────────────────────

function _scFetchStatus() {
    fetch('/api/algo/sc/status')
        .then(r => r.json())
        .then(data => {
            _scRenderStatus(data);
            const newEntryTime = data.state && data.state.active_trade
                ? data.state.active_trade.entry_time : null;
            const newActive = !!data.active;
            const tradeChanged = newEntryTime !== _scLastEntryTime ||
                                 newActive !== _scLastActiveFlag;
            _scLastEntryTime  = newEntryTime;
            _scLastActiveFlag = newActive;
            if (tradeChanged) {
                clearTimeout(_scHistoryTimer);
                _scFetchHistory();
            }
            clearTimeout(_scStatusTimer);
            _scStatusTimer = setTimeout(_scFetchStatus, newActive ? 5000 : 30000);
        })
        .catch(() => {
            clearTimeout(_scStatusTimer);
            _scStatusTimer = setTimeout(_scFetchStatus, 30000);
        });
}

let _scLastTrade = null;
function _scRenderStatus(data) {
    const trade  = data.state && data.state.active_trade;
    _scLastTrade = trade || null;
    const live   = data.live || null;
    const active = !!data.active;

    _scRenderMode(data);
    const tradeMode = active && trade.mode === 'live' ? 'Live' : (active ? 'Paper' : (_scMode === 'live' ? 'Live' : 'Paper'));
    const badge = document.getElementById('scBadge');
    badge.className = 'ag-badge ' + (active ? 'active' : 'inactive');
    document.getElementById('scBadgeText').textContent =
        active ? (trade.direction + ' ' + trade.option_type + ' · ' + tradeMode
                  + (trade.exit_pending ? ' · EXIT RETRYING' : '')) : 'No Trade · ' + tradeMode;

    document.getElementById('scLastUpd').textContent =
        new Date().toLocaleTimeString('en-IN', { hour: '2-digit', minute: '2-digit', second: '2-digit' });

    const grid = document.getElementById('scActiveGrid');
    if (!active || !trade) {
        grid.innerHTML = '<div class="ag-empty">No active trade</div>';
        const exitBtn0 = document.getElementById('scExitBtn');
        if (exitBtn0) exitBtn0.disabled = true;
        return;
    }

    const spotStr = live ? '₹' + _num(live.spot) : '…';

    const tiles = [
        { label: 'Direction',    value: trade.direction,
          cls: trade.direction === 'BUY' ? 'ag-pos' : 'ag-neg' },
        { label: 'Option',       value: trade.option_type + ' ' + trade.strike },
        { label: 'Entry Spot',   value: '₹' + _num(trade.entry_spot) },
        { label: 'Live Spot',    value: spotStr },
        { label: 'SL Level',     value: '₹' + _num(trade.sl_level),     cls: 'ag-warn' },
        { label: 'Target Level', value: '₹' + _num(trade.target_level), cls: 'ag-pos' },
        ..._algoOptTiles(trade, live),
        { label: 'Entry Time',   value: trade.entry_time ? _fmtTime(trade.entry_time) : '—' },
    ];
    if (trade.mode === 'live') {
        const legs = Object.values(trade.legs || {});
        tiles.push({ label: 'Live legs', cls: legs.some(l => l.qty) ? '' : 'ag-neg',
            value: legs.length ? legs.map(l => l.qty
                ? `${l.name} ${l.qty} @ ${l.entry ?? '—'}${l.open === false ? ' (flat)' : ''}${l.backstop ? ` · SL-M ${l.backstop}` : ''}`
                : `${l.name}: ${l.error || 'not filled'}`).join('<br>')
                : (trade.live_error || 'no order sent') });
    }

    grid.innerHTML = tiles.map(t =>
        `<div class="ag-stat">
            <span class="ag-stat-label">${t.label}</span>
            <span class="ag-stat-value ${t.cls || ''}">${t.value}</span>
        </div>`
    ).join('');

    const exitBtn = document.getElementById('scExitBtn');
    if (exitBtn) exitBtn.disabled = !active;
}

// ── SC history ──────────────────────────────────────────────────────────────

function _scFetchHistory() {
    fetch('/api/algo/sc/history')
        .then(r => r.json())
        .then(data => {
            _scRenderHistory(data.trades || []);
            clearTimeout(_scHistoryTimer);
            _scHistoryTimer = setTimeout(_scFetchHistory, 30000);
        })
        .catch(() => {
            clearTimeout(_scHistoryTimer);
            _scHistoryTimer = setTimeout(_scFetchHistory, 30000);
        });
}

function _scRenderHistory(trades) {
    const countEl = document.getElementById('scHistCount');
    const body    = document.getElementById('scHistBody');

    // Performance dashboard (cards + charts) built from the same JSON
    _scRenderDashboard(trades);

    if (countEl) countEl.textContent = trades.length ? trades.length + ' trade' + (trades.length > 1 ? 's' : '') : '';

    body.innerHTML = _algoHistoryGrid(trades, { onDelete: '_scDeleteTrade' });
}

// ── SC dashboard (cards + charts) ─────────────────────────────────────────────

function _scRenderDashboard(trades) {
    const card = document.getElementById('scDashCard');
    if (!card) return;

    const done = (trades || []).filter(t => t.opt_pnl_inr != null);
    _scDashTrades = done;

    if (!done.length) { card.style.display = 'none'; return; }
    card.style.display = '';

    let wins = 0, losses = 0, grossWin = 0, grossLoss = 0;
    let netInr = 0, netPts = 0, winPts = 0, lossPts = 0;
    let cntEod = 0, cntSl = 0, cntTgt = 0;
    done.forEach(t => {
        const inr = _algoNetInr(t);   // ₹ net of round-trip brokerage
        const pts = Number(t.opt_pnl_pts) || 0;
        netInr += inr; netPts += pts;
        if (inr >= 0) { wins++;   grossWin  += inr;           winPts  += pts; }
        else          { losses++; grossLoss += Math.abs(inr); lossPts += pts; }
        const reason = String(t.reason || '').toUpperCase();
        if      (reason === 'EOD')    cntEod++;
        else if (reason === 'SL')     cntSl++;
        else if (reason === 'TARGET') cntTgt++;
    });
    const total   = done.length;
    const winRate = total ? (wins / total * 100) : 0;
    const pf      = grossLoss > 0 ? (grossWin / grossLoss) : (grossWin > 0 ? Infinity : 0);
    const avgWin  = wins   ? winPts  / wins   : null;
    const avgLoss = losses ? lossPts / losses : null;
    const maxDD   = _algoMaxDrawdown(done);
    const brokTot = _algoChargesTotal(done);   // ₹ Zerodha charges deducted

    const inrFmt = v => (v >= 0 ? '+₹' : '-₹') + Math.abs(Math.round(v)).toLocaleString('en-IN');
    const ptsFmt = v => v == null ? '—' : (v >= 0 ? '+' : '') + v.toFixed(1) + ' pts';

    const tiles = [
        { label: 'Total Trades',  value: total },
        { label: 'Wins',          value: wins,   cls: 'ag-pos' },
        { label: 'Losses',        value: losses, cls: 'ag-neg' },
        { label: 'Win Rate',      value: winRate.toFixed(1) + '%' },
        { label: 'Net P&L (₹)',   value: inrFmt(netInr), cls: _algoPnlCls(netInr) },
        { label: 'Net Opt Pts',   value: ptsFmt(netPts), cls: _algoPnlCls(netPts) },
        { label: 'Charges (₹)',   value: '-₹' + Math.round(brokTot).toLocaleString('en-IN'), cls: 'ag-neg' },
        { label: 'Profit Factor', value: pf === Infinity ? '∞' : pf.toFixed(2) },
        { label: 'Avg Win (opt)', value: ptsFmt(avgWin),  cls: 'ag-pos' },
        { label: 'Avg Loss (opt)',value: ptsFmt(avgLoss), cls: 'ag-neg' },
        { label: 'Max Drawdown',  value: '-₹' + Math.abs(Math.round(maxDD)).toLocaleString('en-IN'), cls: 'ag-neg' },
        { label: 'Target',        value: cntTgt, cls: 'ag-pos' },
        { label: 'SL',            value: cntSl,  cls: 'ag-neg' },
        { label: 'EOD',           value: cntEod, cls: 'ag-warn' },
    ];

    document.getElementById('scDashStats').innerHTML = tiles.map(t =>
        `<div class="ag-stat">
            <span class="ag-stat-label">${t.label}</span>
            <span class="ag-stat-value ${t.cls || ''}">${t.value}</span>
        </div>`
    ).join('');

    const netEl = document.getElementById('scDashNet');
    if (netEl) {
        netEl.textContent = inrFmt(netInr);
        netEl.style.color = netInr >= 0 ? 'var(--ag-pos)' : 'var(--ag-neg)';
    }

    _scRenderEquity(done);
    _scRenderBreakdown(done, _scDashPeriod);
}

function _scRenderEquity(trades) {
    const ctx = document.getElementById('scEquityChart');
    if (!ctx || typeof Chart === 'undefined') return;

    const sorted  = [...trades].sort((a, b) => new Date(a.entry_time) - new Date(b.entry_time));
    const labels  = ['Start'];
    const dataPts = [0];
    const dates   = [''];
    let cum = 0;
    sorted.forEach((t, i) => {
        cum += _algoNetInr(t);
        labels.push('T' + (i + 1));
        dataPts.push(Math.round(cum));
        dates.push(t.entry_time ? String(t.entry_time).replace('T', ' ').slice(0, 16) : '');
    });

    const net    = dataPts[dataPts.length - 1];
    const profit = net >= 0;
    const line   = profit ? '#2962ff' : '#ff1744';
    const fill   = profit ? 'rgba(41,98,255,0.07)' : 'rgba(255,23,68,0.06)';

    const meta = document.getElementById('scEquityMeta');
    if (meta) {
        meta.textContent = (net >= 0 ? '+₹' : '-₹') + Math.abs(net).toLocaleString('en-IN');
        meta.style.color = profit ? 'var(--ag-pos)' : 'var(--ag-neg)';
    }

    const fmtY = v => {
        const a = Math.abs(v), s = v < 0 ? '-' : '';
        if (a >= 100000) return s + '₹' + (a / 100000).toFixed(1) + 'L';
        if (a >= 1000)   return s + '₹' + (a / 1000).toFixed(0) + 'K';
        return s + '₹' + a;
    };

    if (_scEquityChart) { _scEquityChart.destroy(); _scEquityChart = null; }
    _scEquityChart = new Chart(ctx, {
        type: 'line',
        data: { labels, datasets: [{
            data: dataPts, borderColor: line, backgroundColor: fill,
            fill: true, tension: 0.25, pointRadius: 0, pointHoverRadius: 4, borderWidth: 2,
        }] },
        options: {
            responsive: true, maintainAspectRatio: false,
            interaction: { mode: 'index', intersect: false },
            plugins: {
                legend: { display: false },
                tooltip: { callbacks: {
                    title: items => { const i = items[0].dataIndex; return i === 0 ? 'Start' : `Trade ${i} · ${dates[i]}`; },
                    label: item => '  Cum P&L: ' + (item.raw >= 0 ? '+₹' : '-₹') + Math.abs(item.raw).toLocaleString('en-IN'),
                } },
            },
            scales: {
                x: { ticks: { maxTicksLimit: 15, color: '#999', font: { size: 11 }, autoSkip: true }, grid: { color: 'rgba(128,128,128,0.08)' } },
                y: { ticks: { color: '#999', font: { size: 11 }, callback: fmtY }, grid: { color: 'rgba(128,128,128,0.1)' } },
            }
        }
    });
}

function scSetPeriod(period) {
    _scDashPeriod = period;
    document.querySelectorAll('#scPeriodTabs .rtp-period-tab').forEach(b =>
        b.classList.toggle('active', b.dataset.period === period));
    _scRenderBreakdown(_scDashTrades, period);
}

function _scRenderBreakdown(trades, period) {
    const ctx = document.getElementById('scBreakdownChart');
    if (!ctx || typeof Chart === 'undefined') return;

    const groups = {};
    (trades || []).forEach(t => {
        const key = _algoPeriodKey(new Date(t.entry_time), period);
        if (!groups[key]) groups[key] = { inr: 0, wins: 0, losses: 0 };
        const inr = _algoNetInr(t);
        groups[key].inr += inr;
        if (inr >= 0) groups[key].wins++; else groups[key].losses++;
    });
    const keys   = Object.keys(groups).sort();
    const labels = keys.map(k => {
        if (period === 'monthly') { const [y, m] = k.split('-'); return new Date(+y, +m - 1).toLocaleString('default', { month: 'short', year: '2-digit' }); }
        if (period === 'weekly')  return 'W ' + k.slice(5);
        if (period === 'daily')   return k.slice(5);
        return k;
    });
    const values = keys.map(k => Math.round(groups[k].inr));
    const meta   = keys.map(k => groups[k]);
    const bg  = values.map(v => v >= 0 ? 'rgba(34,197,94,.20)' : 'rgba(239,68,68,.20)');
    const brd = values.map(v => v >= 0 ? 'rgba(34,197,94,.90)' : 'rgba(239,68,68,.90)');

    const fmtBar = v => {
        const a = Math.abs(v), s = v >= 0 ? '+' : '−';
        if (a >= 100000) return s + '₹' + (a / 100000).toFixed(1) + 'L';
        if (a >= 1000)   return s + '₹' + (a / 1000).toFixed(1) + 'K';
        return s + '₹' + a;
    };

    if (_scBreakdownChart) { _scBreakdownChart.destroy(); _scBreakdownChart = null; }
    _scBreakdownChart = new Chart(ctx.getContext('2d'), {
        type: 'bar',
        plugins: [_algoBarLabelPlugin],
        data: { labels, datasets: [{ data: values, backgroundColor: bg, borderColor: brd, borderWidth: 1.5, borderRadius: 4, borderSkipped: false }] },
        options: {
            responsive: true, maintainAspectRatio: false,
            layout: { padding: { top: 18, bottom: 4 } },
            plugins: {
                legend: { display: false },
                algoBarLabels: { fmt: fmtBar },
                tooltip: { displayColors: false, padding: 10, callbacks: {
                    title: c => labels[c[0].dataIndex],
                    label: c => {
                        const i = c.dataIndex, v = values[i], g = meta[i];
                        const tr = g.wins + g.losses, wr = tr ? Math.round(g.wins / tr * 100) : 0;
                        return [
                            ' P&L: ' + (v >= 0 ? '+₹' : '-₹') + Math.abs(v).toLocaleString('en-IN'),
                            ` Trades: ${tr}  (${g.wins}W / ${g.losses}L)`,
                            ` Win Rate: ${wr}%`,
                        ];
                    },
                } },
            },
            scales: {
                x: { grid: { display: false }, ticks: { font: { size: 9 }, color: '#94a3b8' } },
                y: {
                    grid: { color: c => c.tick.value === 0 ? 'rgba(128,128,128,.3)' : 'rgba(128,128,128,.08)' },
                    ticks: { font: { size: 9 }, color: '#94a3b8', callback: v => {
                        if (v === 0) return '0';
                        const a = Math.abs(v), s = v < 0 ? '−' : '';
                        if (a >= 100000) return s + '₹' + (a / 100000).toFixed(1) + 'L';
                        if (a >= 1000)   return s + '₹' + (a / 1000).toFixed(0) + 'K';
                        return s + '₹' + a;
                    } },
                },
            }
        }
    });
}

// ── SC actions ────────────────────────────────────────────────────────────────

function _scDeleteAllTrades() {
    if (!confirm('Delete ALL 2nd 30s Candle trade history records? This clears the entire Executed Trade History and cannot be undone.')) return;
    fetch('/api/algo/sc/history', {
        method:  'DELETE',
        headers: { 'Content-Type': 'application/json' },
        body:    JSON.stringify({ all: true }),
    })
        .then(r => r.json())
        .then(d => {
            if (!d.success) { alert('Delete failed: ' + (d.error || 'Unknown error')); return; }
            clearTimeout(_scHistoryTimer);
            _scFetchHistory();
        })
        .catch(e => alert('Request failed: ' + e));
}

function _scDeleteTrade(entryTime) {
    if (!confirm('Delete this trade record? This cannot be undone.')) return;
    fetch('/api/algo/sc/history', {
        method:  'DELETE',
        headers: { 'Content-Type': 'application/json' },
        body:    JSON.stringify({ entry_time: entryTime }),
    })
        .then(r => r.json())
        .then(d => {
            if (!d.success) { alert('Delete failed: ' + (d.error || 'Unknown error')); return; }
            clearTimeout(_scHistoryTimer);
            _scFetchHistory();
        })
        .catch(e => alert('Request failed: ' + e));
}

// ── Candle Breakout Strategy Logic popup ──────────────────────────────────────
// Info button (right of the "Candle Breakout" title) opens a modal
// that explains the strategy logic plus its Entry and Exit rules.

function scShowLogic() {
    document.getElementById('scLogicModal')?.remove();

    const modal = document.createElement('div');
    modal.id = 'scLogicModal';
    modal.className = 'sm-modal-overlay';
    modal.innerHTML = `
<div class="sm-modal-box rtp-logic-modal">

    <div class="sm-modal-hdr">
        <div class="sm-modal-icon-wrap">
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M4 19h16"/><polyline points="4 15 9 9 13 13 20 5"/></svg>
        </div>
        <div class="sm-modal-hdr-text">
            <span class="sm-modal-title">Candle Breakout</span>
            <span class="sm-modal-subtitle">How it enters &amp; exits</span>
        </div>
        <button class="sm-modal-close" onclick="document.getElementById('scLogicModal').remove()" aria-label="Close">
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg>
        </button>
    </div>

    <div class="rtp-logic-body">

        <!-- One-line idea -->
        <p class="rtp-idea">Take the <b>2nd 30-second candle</b> of the day — its High &amp; Low set the range. Trade the <b>first breakout</b> of that range. <b>One trade per day</b>, no re-entry. <b>Paper trade only</b> — entries and exits are booked at the option LTP; no broker order is ever placed.</p>

        <!-- Entry: BUY vs SELL side by side -->
        <div class="rtp-blk-lbl entry">Entry — first breakout of the range candle</div>
        <div class="rtp-duo">
            <div class="rtp-duo-card buy">
                <div class="rtp-duo-hd">▲ BUY</div>
                <div class="rtp-duo-row">Price breaks <b>above</b> range High</div>
                <div class="rtp-duo-row">Buy <b>CE</b> (delta ≈ 0.90)</div>
            </div>
            <div class="rtp-duo-card sell">
                <div class="rtp-duo-hd">▼ SELL</div>
                <div class="rtp-duo-row">Price breaks <b>below</b> range Low</div>
                <div class="rtp-duo-row">Buy <b>PE</b> (delta ≈ 0.90)</div>
            </div>
        </div>
        <div class="rtp-mode-note">Range = the <b>2nd 30-sec candle</b> (09:15:30–09:16:00). Only the <b>first</b> side to break triggers.</div>

        <!-- Exit: compact chip grid -->
        <div class="rtp-blk-lbl exit">Exit — whichever hits first</div>
        <div class="rtp-chips">
            <div class="rtp-chip"><span class="rtp-chip-ic tgt">◎</span><div><b>Target 1:3</b><span>3× the risk</span></div></div>
            <div class="rtp-chip"><span class="rtp-chip-ic sl">✕</span><div><b>Stop Loss</b><span>opposite range end</span></div></div>
            <div class="rtp-chip rtp-chip-wide"><span class="rtp-chip-ic eod">⏱</span><div><b>Cut-off 3:25 PM</b><span>force exit · no overnight hold</span></div></div>
        </div>
        <div class="rtp-mode-note"><b>Risk</b> = range height (High − Low). <b>Target</b> = entry ± 3 × risk (reward-to-risk 1:3).</div>

    </div>

</div>`;
    modal.addEventListener('click', e => { if (e.target === modal) modal.remove(); });
    document.addEventListener('keydown', function esc(ev) {
        if (ev.key === 'Escape') { document.getElementById('scLogicModal')?.remove(); document.removeEventListener('keydown', esc); }
    });
    document.body.appendChild(modal);
}


function scExitNow(btn) {
    const _live = _scLastTrade && _scLastTrade.mode === 'live';
    if (!confirm(_live
        ? 'Force-close the active Candle Breakout LIVE trade? Every account\'s position is SOLD AT MARKET now and its backstop cancelled.'
        : 'Force-close the active Candle Breakout paper trade? It is booked out at the current option LTP — no broker order is sent.')) return;
    _setBusy(btn, 'Exiting…');
    fetch('/api/algo/sc/exit', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' })
        .then(r => r.json())
        .then(d => {
            if (!d.success) { alert('Exit failed: ' + (d.error || 'Unknown error')); _unbusy(btn, 'Force Exit'); return; }
            clearTimeout(_scStatusTimer);
            clearTimeout(_scHistoryTimer);
            _scFetchStatus();
            _scFetchHistory();
        })
        .catch(e => { alert('Request failed: ' + e); _unbusy(btn, 'Force Exit'); });
}

function scFetchDeltaStrikes(btn) {
    const panel = document.getElementById('scStrikesResult');
    btn.disabled = true;
    btn.classList.add('busy');
    btn.textContent = 'Loading…';
    panel.style.display = 'none';

    fetch('/api/algo/sc/delta-strikes')
        .then(r => r.json())
        .then(d => {
            btn.disabled = false;
            btn.classList.remove('busy');
            btn.textContent = 'Δ Strikes';

            if (!d.success) {
                panel.innerHTML = `<span style="color:#c62828;font-size:12px;">⚠ ${d.error || 'Failed to fetch strikes'}</span>`;
                panel.style.display = 'block';
                return;
            }

            const fmt  = v => v != null ? v.toLocaleString('en-IN') : '—';
            const fmtD = v => v != null ? (v > 0 ? '+' : '') + v.toFixed(3) : '—';
            const fmtL = v => v != null ? '₹' + v.toLocaleString('en-IN', {minimumFractionDigits:2}) : '—';

            const ce = d.CE || {};
            const pe = d.PE || {};

            panel.innerHTML = `
              <div style="font-size:11px;color:#7986cb;font-weight:600;margin-bottom:4px;letter-spacing:.4px;">
                NIFTY SPOT: <span style="color:#1a237e;font-size:13px;">${fmt(d.spot)}</span>
                &nbsp;·&nbsp; Expiry: <span style="color:#555;">${d.expiry || '—'}</span>
              </div>
              <div class="rtp-strikes-row">
                <span class="rsr-type ce">CE</span>
                <span class="rsr-strike">${fmt(ce.strike)}</span>
                <span class="rsr-delta">δ ${fmtD(ce.delta)}</span>
                <span class="rsr-ltp">LTP ${fmtL(ce.ltp)}</span>
              </div>
              <div class="rtp-strikes-row">
                <span class="rsr-type pe">PE</span>
                <span class="rsr-strike">${fmt(pe.strike)}</span>
                <span class="rsr-delta">δ ${fmtD(pe.delta)}</span>
                <span class="rsr-ltp">LTP ${fmtL(pe.ltp)}</span>
              </div>`;
            panel.style.display = 'block';
        })
        .catch(e => {
            btn.disabled = false;
            btn.classList.remove('busy');
            btn.textContent = 'Δ Strikes';
            panel.innerHTML = `<span style="color:#c62828;font-size:12px;">⚠ Request failed: ${e}</span>`;
            panel.style.display = 'block';
        });
}

// ── Helpers ───────────────────────────────────────────────────────────────────

function _setText(id, val) {
    const el = document.getElementById(id);
    if (el) el.textContent = val;
}

function _num(v) {
    return Number(v).toLocaleString('en-IN', { maximumFractionDigits: 2 });
}

function _fmtTime(iso) {
    try {
        return new Date(iso).toLocaleString('en-IN', { day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit' });
    } catch { return iso; }
}

function _fmtTimeOnly(iso) {
    try {
        return new Date(iso).toLocaleTimeString('en-US', { hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: true });
    } catch { return iso; }
}

function _showMsg(type, text) {
    const el = document.getElementById('algoMsg');
    el.className = 'ag-msg ' + type;
    el.textContent = text;
    el.style.display = 'block';
}

function _hideMsg() {
    const el = document.getElementById('algoMsg');
    el.style.display = 'none';
}

function _setBusy(btn, label) {
    btn.disabled = true;
    btn._orig = btn.textContent;
    btn.textContent = label;
}

function _unbusy(btn, label) {
    btn.disabled = false;
    btn.textContent = label || btn._orig || label;
}

// ── Swing Momentum Live Watch ─────────────────────────────────────────────────

function _smLiveFetchConfigs() {
    fetch('/api/algo/swing-momentum/configs')
        .then(r => r.json())
        .then(d => {
            if (!d.success) return;
            _smLiveRenderConfigs(d.configs || []);
        })
        .catch(() => {});
}

function _smLiveRenderConfigs(configs) {
    // Clear per-config P&L so the header total resets for this render
    Object.keys(_smPnlByConfig).forEach(k => delete _smPnlByConfig[k]);
    // Same for the pooled rates: a config removed or paused changes what the
    // TOTAL rows cover, and a stale rate beside fresh money reads as fact.
    Object.keys(_smAggReturns).forEach(k => delete _smAggReturns[k]);
    _smUpdateTotalPnl();

    const badge      = document.getElementById('smLiveBadge');
    const badgeTxt   = document.getElementById('smLiveBadgeText');
    const empty      = document.getElementById('smLiveEmpty');
    const container  = document.getElementById('smLiveConfigsContainer');

    const watching = configs.filter(c => c.status === 'watching').length;
    badge.className = 'ag-badge ' + (watching > 0 ? 'active' : 'inactive');
    badgeTxt.textContent = configs.length === 0 ? '0 Configs'
        : `${watching} Watching` + (configs.length > watching ? ` / ${configs.length - watching} Paused` : '');

    empty.style.display  = configs.length === 0 ? '' : 'none';

    // Ids backing the header "refresh all" button
    _smConfigIds.length = 0;
    configs.forEach(c => _smConfigIds.push(c.id));
    const refreshAllBtn = document.getElementById('smLiveRefreshAll');
    if (refreshAllBtn) refreshAllBtn.style.display = configs.length === 0 ? 'none' : '';

    // ── Group configs by the broker chosen at Go Live ──────────────────────────
    // Each broker becomes its own group; configs with no broker fall into a
    // separate "None — track only" group rendered last.
    Object.keys(_smGroupOfConfig).forEach(k => delete _smGroupOfConfig[k]);
    const groups = new Map();   // key → { gid, label, type, isNone, configs: [] }
    configs.forEach(c => {
        const b   = c.broker;
        const key = b ? `inst-${b.instance}` : '__none__';
        if (!groups.has(key)) {
            groups.set(key, {
                gid:      b ? `inst-${b.instance}` : 'none',
                instance: b ? b.instance : null,   // the ledger keys broker rows by slot
                label:    b ? (b.broker_name || b.broker_type || 'Broker') : 'None',
                type:    b ? (b.broker_type || '') : '',
                isNone:  !b,
                configs: [],
            });
        }
        const g = groups.get(key);
        g.configs.push(c);
        _smGroupOfConfig[c.id] = g.gid;   // remember which group each config feeds
        _smConfigMeta[c.id]    = c;       // the broker holdings popup names groups by index
    });

    // Broker groups first (alphabetical), the "None" group always last.
    const groupArr = Array.from(groups.values()).sort((a, b) =>
        a.isNone !== b.isNone ? (a.isNone ? 1 : -1) : a.label.localeCompare(b.label));

    const cntLbl = n => `${n} config${n > 1 ? 's' : ''}`;

    // A broker group: its own header with per-broker total, nested in the
    // "Brokers" section.
    const brokerGroupHtml = g => {
        const typeStr = g.type ? `<span class="sm-broker-group-type">${g.type.toUpperCase()}</span>` : '';
        return `
<div class="sm-broker-group sm-broker-group-live">
    <div class="sm-broker-group-hdr">
        <span class="sm-broker-group-icon">🏦</span>
        <span class="sm-broker-group-name">${g.label}</span>
        ${typeStr}
        ${g.isNone ? '' : `<button class="sm-graph-btn" data-scope="broker" data-key="${g.instance}"
                data-label="${g.label}" title="Invested vs Current — ${g.label}, day by day">📈</button>
        <button class="sm-holdings-btn" data-gid="${g.gid}" data-label="${g.label}"
                title="Every stock held at ${g.label} across all its configs — the same stock in two configs is one row">📋 Holdings</button>`}
        <span class="sm-broker-group-pnl" id="sm-grp-pnl-${g.gid}"></span>
        <span class="sm-broker-group-count">${cntLbl(g.configs.length)}</span>
    </div>
    <div class="sm-broker-group-cards">${g.configs.map(c => _smLiveBuildCard(c)).join('')}</div>
</div>`;
    };

    // Two top-level sections: every broker under "Brokers", and the
    // no-broker configs under "None — track only". The track-only section holds
    // one implicit group, so its cards hang straight off the section header
    // rather than repeating the same label twice.
    const sectionHtml = (sid, icon, name, cnt, body, extra = '') => `
<div class="sm-section sm-section-${sid}">
    <div class="sm-section-hdr">
        <span class="sm-section-icon">${icon}</span>
        <span class="sm-section-name">${name}</span>
        ${extra}
        <span class="sm-section-pnl" id="sm-sec-pnl-${sid}"></span>
        <span class="sm-section-count">${cntLbl(cnt)}</span>
    </div>
    <div class="sm-section-body">${body}</div>
</div>`;

    // The lock lives on the Brokers header — it guards real broker money only.
    // Track-only cards are never locked, so the section gets no toggle.
    const lockBtnHtml = `
        <button id="smLiveActionsToggle" class="sm-actions-lock-btn"
                onclick="_smToggleCardActions()">Enable</button>`;

    const brokerGroups = groupArr.filter(g => !g.isNone);
    const noneGroup    = groupArr.find(g => g.isNone);
    const brokerCount  = brokerGroups.reduce((n, g) => n + g.configs.length, 0);

    let html = '';
    if (brokerGroups.length) {
        html += sectionHtml('live', '🏦', 'Brokers', brokerCount,
            brokerGroups.map(brokerGroupHtml).join(''), lockBtnHtml);
    }
    if (noneGroup) {
        html += sectionHtml('none', '📋', 'None — track only', noneGroup.configs.length,
            `<div class="sm-broker-group-cards">${noneGroup.configs.map(c => _smLiveBuildCard(c)).join('')}</div>`);
    }
    container.innerHTML = html;

    _smUpdateGroupPnls();

    container.querySelectorAll('.sm-live-remove-btn').forEach(btn =>
        btn.addEventListener('click', e => { e.stopPropagation(); _smLiveRemove(btn.dataset.id); }));
    container.querySelectorAll('.sm-live-toggle-btn').forEach(btn =>
        btn.addEventListener('click', e => { e.stopPropagation(); _smLiveToggle(btn.dataset.id, btn); }));
    container.querySelectorAll('.sm-live-reinit-btn').forEach(btn =>
        btn.addEventListener('click', e => { e.stopPropagation(); _smLiveReinit(btn.dataset.id); }));
    container.querySelectorAll('.sm-live-card-hdr').forEach(hdr =>
        hdr.addEventListener('click', () => _smLiveExpandToggle(hdr.dataset.id)));
    // Graph icons on broker headers and card titles. The card one sits inside
    // the expand/collapse header, so it must not bubble into the toggle.
    container.querySelectorAll('.sm-graph-btn').forEach(btn =>
        btn.addEventListener('click', e => {
            e.stopPropagation();
            _smOpenValueChart(btn.dataset.scope, btn.dataset.key, btn.dataset.label);
        }));
    container.querySelectorAll('.sm-holdings-btn').forEach(btn =>
        btn.addEventListener('click', e => {
            e.stopPropagation();
            _smOpenBrokerHoldings(btn.dataset.gid, btn.dataset.label);
        }));

    // Fresh cards render enabled — re-apply whatever the header lock says.
    _smApplyCardActionsLock();

    document.getElementById('smLiveLastUpd').textContent =
        new Date().toLocaleTimeString('en-IN', { hour: '2-digit', minute: '2-digit', second: '2-digit' });

    // Kick off background prefetch for every config (watching AND paused) so
    // data is ready before the user expands a card, and so paused configs still
    // contribute their live P&L to the per-broker group totals.
    configs.forEach(c => _smPrefetch(c.id));
}

// Lazy-load cache: id → { signal: Promise, rankings: Promise, ts: ms }
const _smCache = {};
const _SM_CACHE_TTL_MS = 5 * 60 * 1000; // 5 minutes

// Per-config P&L map for header total
const _smPnlByConfig = {};
// Ids of every rendered config, in render order — drives the header refresh-all
const _smConfigIds = [];

// Guard for the destructive per-card actions (Re-init / Pause / ✕) on BROKER
// cards only — those move real money, so they start locked and the toggle on the
// Brokers section header unlocks them. Label shows the action the click
// performs, so "Enable" == still locked. Track-only cards are never touched:
// nothing there can reach a broker, so their buttons stay live.
let _smCardActionsEnabled = false;

const _SM_GUARDED_BTNS = '.sm-live-reinit-btn, .sm-live-toggle-btn, .sm-live-remove-btn';

function _smApplyCardActionsLock() {
    const btn = document.getElementById('smLiveActionsToggle');
    if (btn) {
        btn.textContent = _smCardActionsEnabled ? 'Disable' : 'Enable';
        btn.classList.toggle('sm-actions-unlocked', _smCardActionsEnabled);
        btn.title = _smCardActionsEnabled
            ? 'Lock the Re-init / Pause / ✕ buttons on the broker cards'
            : 'Unlock the Re-init / Pause / ✕ buttons on the broker cards';
    }
    document.querySelectorAll(
        `#smLiveConfigsContainer .sm-section-live :is(${_SM_GUARDED_BTNS})`
    ).forEach(b => { b.disabled = !_smCardActionsEnabled; });
}

function _smToggleCardActions() {
    _smCardActionsEnabled = !_smCardActionsEnabled;
    _smApplyCardActionsLock();
}
// config id → broker-group id (gid), rebuilt on every render
const _smGroupOfConfig = {};
// id → config object as last rendered (index, top_n, …)
const _smConfigMeta = {};

// Aggregate per-config invested + P&L into each broker group's header chip, and
// roll the groups up into the two section headers (Brokers / None — track only).
function _smUpdateGroupPnls() {
    const sums     = {};   // gid → { invested, current, deployed, today, total, has }
    const secSums  = {};   // 'live' | 'none' → { invested, current, deployed, today, total, has }
    Object.keys(_smPnlByConfig).forEach(id => {
        const gid = _smGroupOfConfig[id];
        if (!gid) return;
        const p   = _smPnlByConfig[id];
        const sid = gid === 'none' ? 'none' : 'live';
        [sums[gid]    || (sums[gid]    = { invested: 0, current: 0, deployed: 0, today: 0, total: 0, has: false }),
         secSums[sid] || (secSums[sid] = { invested: 0, current: 0, deployed: 0, today: 0, total: 0, has: false })
        ].forEach(s => {
            s.invested += p.invested || 0;
            s.current += p.value ?? (p.current || 0);
            s.deployed += p.deployed || 0;
            s.today += p.today || 0;
            s.total += p.total || 0;
            s.has = true;
        });
    });
    const fmtVal = (v) => (v >= 0 ? '+₹' : '-₹') +
        Math.abs(v).toLocaleString('en-IN', { maximumFractionDigits: 0 });
    // Weighted over the whole scope: pooled P&L ÷ pooled cost, the same ratio
    // each card shows for itself. Blank while nothing is deployed yet.
    const fmtPct = (v, base) => {
        if (!base) return '';
        const pct = v / base * 100;
        return ' (' + (pct >= 0 ? '+' : '') + pct.toFixed(1) + '%)';
    };
    const paint = (el, s, base, itemCls, labelCls, sepCls, scopeId) => {
        if (!s || !s.has) { el.className = base; el.innerHTML = ''; return; }
        el.className = `${base} ${base}-loaded`;
        el.innerHTML = `
            <span class="${itemCls} sm-tpnl-inv">
                <span class="${labelCls}">Invested</span>${_smFmtInr(s.invested)}
            </span>
            <span class="${sepCls}">|</span>
            <span class="${itemCls} sm-tpnl-cur" title="Holdings at market plus unused cash">
                <span class="${labelCls}">Current</span>${_smFmtInr(s.current)}
            </span>
            <span class="${sepCls}">|</span>
            <span class="${itemCls} ${s.today >= 0 ? 'sm-tpnl-pos' : 'sm-tpnl-neg'}">
                <span class="${labelCls}">Today</span>${fmtVal(s.today)}${fmtPct(s.today, s.deployed)}
            </span>
            <span class="${sepCls}">|</span>
            <span class="${itemCls} ${s.total >= 0 ? 'sm-tpnl-pos' : 'sm-tpnl-neg'}">
                <span class="${labelCls}">Total</span>${fmtVal(s.total)}${fmtPct(s.total, s.invested)}
            </span>` + _smAggRatesHtml(scopeId, itemCls, labelCls, sepCls);
    };
    document.querySelectorAll('.sm-broker-group-pnl').forEach(el => {
        const gid = el.id.replace('sm-grp-pnl-', '');
        paint(el, sums[gid], 'sm-broker-group-pnl',
              'sm-grp-pnl-item', 'sm-grp-pnl-label', 'sm-grp-pnl-sep', `grp-${gid}`);
    });
    document.querySelectorAll('.sm-section-pnl').forEach(el => {
        const sid = el.id.replace('sm-sec-pnl-', '');
        paint(el, secSums[sid], 'sm-section-pnl',
              'sm-sec-pnl-item', 'sm-sec-pnl-label', 'sm-sec-pnl-sep', `sec-${sid}`);
    });
}

// ── Aggregate CAGR / XIRR for the TOTAL rows ────────────────────────────────
// Per-config rates cannot be summed or averaged into a group figure: two
// configs at +20% and +90% are not a +55% portfolio. The server pools every
// config's dated cash flows and solves one XIRR per scope, so the maths lives
// in exactly one place (see /algo/swing-momentum/aggregate-returns).
const _smAggReturns = {};        // scope id -> { cagr_pct, xirr_pct, xirr_annualised }
let _smAggTimer = null;

// Debounced: each card resolves its own /signal call, so this is invoked once
// per card as they land. One request after they settle beats N-1 wasted ones.
function _smRequestAggregateReturns() {
    clearTimeout(_smAggTimer);
    _smAggTimer = setTimeout(_smFetchAggregateReturns, 250);
}

function _smFetchAggregateReturns() {
    const scopes = {};
    Object.keys(_smPnlByConfig).forEach(id => {
        const gid = _smGroupOfConfig[id];
        if (!gid) return;
        const mark = _smPnlByConfig[id].mark;
        if (mark == null) return;
        const sid = gid === 'none' ? 'sec-none' : 'sec-live';
        (scopes[`grp-${gid}`] || (scopes[`grp-${gid}`] = {}))[id] = mark;
        (scopes[sid]          || (scopes[sid]          = {}))[id] = mark;
    });
    if (!Object.keys(scopes).length) return;

    fetch('/api/algo/swing-momentum/aggregate-returns', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ scopes }),
    })
        .then(r => r.json())
        .then(d => {
            if (!d?.success) return;
            Object.assign(_smAggReturns, d.scopes || {});
            _smUpdateGroupPnls();     // repaint with the rates filled in
        })
        // Silent: the totals row already shows invested/today/total, and a
        // failed rate must not blank the numbers that did load.
        .catch(() => {});
}

// The two rate chips appended to a TOTAL row. Returns '' when the scope has no
// figure yet, so the row renders exactly as before until the fetch lands.
function _smAggRatesHtml(scopeId, itemCls, labelCls, sepCls) {
    const a = _smAggReturns[scopeId];
    if (!a) return '';
    const pct = (v) => (v >= 0 ? '+' : '') + v.toFixed(1) + '%';
    let html = '';
    if (a.cagr_pct !== null && a.cagr_pct !== undefined) {
        html += `<span class="${sepCls}">|</span>
            <span class="${itemCls} ${a.cagr_pct >= 0 ? 'sm-tpnl-pos' : 'sm-tpnl-neg'}">
                <span class="${labelCls}">CAGR</span>${pct(a.cagr_pct)}${a.cagr_annualised === false ? '*' : ''}
            </span>`;
    }
    if (a.xirr_pct !== null && a.xirr_pct !== undefined) {
        // The asterisk marks a period return rather than an annualised rate —
        // same convention the per-config chip uses.
        const star = a.xirr_annualised ? '' : '*';
        html += `<span class="${sepCls}">|</span>
            <span class="${itemCls} ${a.xirr_pct >= 0 ? 'sm-tpnl-pos' : 'sm-tpnl-neg'}"
                  title="${a.xirr_annualised
                      ? 'Money-weighted annualised return across every config in this total, pooling each one&apos;s dated cash flows.'
                      : 'Return so far across this total, not annualised — under a week of history to project from.'}">
                <span class="${labelCls}">XIRR</span>${pct(a.xirr_pct)}${star}
            </span>`;
    }
    return html;
}

function _smUpdateTotalPnl() {
    const el = document.getElementById('smLiveTotalPnl');
    if (!el) return;
    const entries = Object.values(_smPnlByConfig);
    if (!entries.length) { el.className = 'sm-total-pnl-chip'; el.innerHTML = ''; return; }
    const sum      = (k) => entries.reduce((s, v) => s + (v[k] || 0), 0);
    const todaySum = sum('today');
    const totalSum = sum('total');
    const invSum   = sum('invested');
    // Holdings + unused cash, so Current − Invested = Total exactly.
    const curSum   = entries.reduce((s, v) => s + (v.value ?? (v.current || 0)), 0);
    const totPct   = invSum ? totalSum / invSum * 100 : 0;
    const fmtVal = (v) => {
        const s = v >= 0 ? '+₹' : '-₹';
        return s + Math.abs(v).toLocaleString('en-IN', { maximumFractionDigits: 0 });
    };
    el.className = 'sm-total-pnl-chip sm-total-pnl-loaded';
    el.innerHTML = `
        <span class="sm-tp-item sm-tpnl-inv">
            <span class="sm-tp-label">Invested</span>${_smFmtInr(invSum)}
        </span>
        <span class="sm-tp-sep">|</span>
        <span class="sm-tp-item sm-tpnl-cur" title="Holdings at market plus unused cash">
            <span class="sm-tp-label">Current</span>${_smFmtInr(curSum)}
        </span>
        <span class="sm-tp-sep">|</span>
        <span class="sm-tp-item ${todaySum >= 0 ? 'sm-tpnl-pos' : 'sm-tpnl-neg'}">
            <span class="sm-tp-label">Today</span>${fmtVal(todaySum)}
        </span>
        <span class="sm-tp-sep">|</span>
        <span class="sm-tp-item ${totalSum >= 0 ? 'sm-tpnl-pos' : 'sm-tpnl-neg'}">
            <span class="sm-tp-label">Total</span>${fmtVal(totalSum)} (${totPct >= 0 ? '+' : ''}${totPct.toFixed(1)}%)
        </span>`;
}

function _smLiveBuildCard(c) {
    const isWatching = c.status === 'watching';
    const hdrCls     = isWatching ? 'sm-hdr-watching' : 'sm-hdr-paused';
    const toggleLbl  = isWatching ? 'Pause'               : 'Watch';
    const freqLabel  = { weekly: 'Weekly', monthly: 'Monthly', quarterly: 'Quarterly' }[c.rebalance_freq] || c.rebalance_freq;
    const indexLabel = c.index || '';
    const inv        = Number(c.investment).toLocaleString('en-IN', { maximumFractionDigits: 0 });

    const liveSince = c.live_since || '—';

    return `
<div class="ag-card sm-live-card" id="sm-card-${c.id}">
    <div class="sm-live-card-hdr ${hdrCls}" data-id="${c.id}">
        <span class="sm-chevron" id="sm-chev-${c.id}">&#9654;</span>
        <div class="sm-live-title-block">
            <div class="sm-live-label">${indexLabel}
                <button class="sm-graph-btn sm-graph-btn-card" data-scope="config" data-key="${c.id}"
                        data-label="${indexLabel}${c.broker ? ' · ' + (c.broker.broker_name || c.broker.broker_type) : ''}"
                        title="Invested vs Current — this config, day by day">📈</button>
            </div>
            <div class="sm-live-subtitle">
                <span>${freqLabel}</span>
                <span class="sm-live-subtitle-sep">·</span>
                <span>Top ${c.top_n}</span>
                <span class="sm-live-subtitle-sep">·</span>
                <span>Exit &gt;${c.exit_rank}</span>
            </div>
        </div>
        <span class="sm-live-inv-chip" id="sm-inv-chip-${c.id}" title="Opening capital. Becomes total money in — capital + SIP − SWP — once the card has loaded.">₹${inv}</span>
        <div class="sm-live-hdr-actions">
            <button class="ag-btn ag-btn-strikes sm-live-reinit-btn" data-id="${c.id}" title="Re-initialize live entries with today's rankings">⟳ Re-init</button>
            <span class="sm-actions-divider"></span>
            <button class="ag-btn ag-btn-preview sm-live-toggle-btn" data-id="${c.id}">${toggleLbl}</button>
            <button class="ag-btn ag-btn-exit sm-live-remove-btn" data-id="${c.id}">✕</button>
        </div>
    </div>
    <div class="sm-card-meta-row" id="sm-meta-${c.id}">
        <span class="sm-meta-item sm-meta-inv" id="sm-meta-inv-${c.id}">Invested —</span>
        <span class="sm-meta-sep">·</span>
        <span class="sm-meta-item" id="sm-meta-dep-${c.id}">Deployed —</span>
        <span class="sm-meta-sep">·</span>
        <span class="sm-meta-item sm-meta-idle" id="sm-meta-idle-${c.id}">Unused —</span>
        <span class="sm-meta-sep">·</span>
        <span class="sm-meta-item" id="sm-meta-cur-${c.id}">Current —</span>
        <span class="sm-meta-sep">·</span>
        <span class="sm-meta-item sm-meta-pnl" id="sm-meta-today-${c.id}">Today —</span>
        <span class="sm-meta-sep">·</span>
        <span class="sm-meta-item sm-meta-pnl" id="sm-meta-total-${c.id}">Total —</span>
        <span class="sm-meta-sep">·</span>
        <span class="sm-meta-item sm-meta-pnl" id="sm-meta-cagr-${c.id}">CAGR —</span>
        <span class="sm-meta-sep" id="sm-meta-xirr-sep-${c.id}" style="display:none">·</span>
        <span class="sm-meta-item sm-meta-pnl" id="sm-meta-xirr-${c.id}" style="display:none">XIRR —</span>
        <span class="sm-meta-sep">·</span>
        <span class="sm-meta-item" id="sm-meta-reb-${c.id}">Rebal —</span>
        <span class="sm-meta-sep">·</span>
        <span class="sm-meta-since">Live since ${liveSince}</span>
    </div>
    <div class="sm-live-card-body" id="sm-body-${c.id}">
        <div id="sm-signal-${c.id}" class="sm-live-signal-panel">
            <div class="sm-signal-loading">Click to expand and load portfolio state…</div>
        </div>
    </div>
</div>`;
}

function _smLiveReinit(id) {
    if (!confirm('Re-initialize live entries with today\'s rankings?\nThis will replace current entry prices and quantities.')) return;
    fetch(`/api/algo/swing-momentum/configs/${id}/go-live`, { method: 'POST' })
        .then(r => r.json())
        .then(d => {
            if (d.success) {
                _smInvalidateCache(id);
                _smLiveFetchConfigs();
            } else {
                alert('Re-init failed: ' + (d.error || 'Unknown error'));
            }
        })
        .catch(() => alert('Re-init request failed'));
}

function _smLiveRemove(id) {
    if (!confirm('Remove this live config?')) return;
    fetch(`/api/algo/swing-momentum/configs/${id}`, { method: 'DELETE' })
        .then(r => r.json())
        .then(d => { if (d.success) _smLiveFetchConfigs(); })
        .catch(() => {});
}

function _smLiveToggle(id, btn) {
    _setBusy(btn, '…');
    fetch(`/api/algo/swing-momentum/configs/${id}/toggle`, { method: 'POST' })
        .then(r => r.json())
        .then(d => { if (d.success) _smLiveFetchConfigs(); })
        .catch(() => _unbusy(btn));
}

// ── Lazy-load prefetch ────────────────────────────────────────────────────────
// Both API calls start in the background as soon as cards render.
// _smLiveExpandToggle just awaits the already-in-flight promises.

function _smFmtPnl(abs, pct) {
    const sign = abs >= 0 ? '+₹' : '-₹';
    return sign + Math.abs(abs).toLocaleString('en-IN', { maximumFractionDigits: 0 })
         + ' (' + (pct >= 0 ? '+' : '') + pct.toFixed(1) + '%)';
}

// The group's real result: holdings + idle cash − money put in. The server's
// `unrealised_pnl` is only the stock held now against its own cost, so it leaves
// out every gain or loss booked when a rebalance sold something (Kite NIFTY 500
// read +₹15.3 k for a group that was +₹6.7 k on 2026-12-09).
function _smTotals(d) {
    const cap     = d.configured_investment || 0;
    const moneyIn = (d.total_investment ?? (cap + (d.total_sip_added || 0) - (d.total_swp_taken || 0))) || 0;
    const value   = d.current_value ?? ((d.current_port_val || 0) + (d.cash_balance || 0));
    const total   = d.total_pnl ?? (value - moneyIn);
    const pct     = d.total_pct ?? (moneyIn ? total / moneyIn * 100 : 0);
    const unreal  = d.unrealised_pnl || 0;
    return { moneyIn, value, total, pct, unreal, realised: total - unreal };
}

function _smTotalTitle(t, d) {
    const f = (v) => (v >= 0 ? '+' : '−') + _smFmtInr(Math.abs(v));
    return `Overall (in the group total): current + unused ${_smFmtInr(d.cash_balance || 0)} `
         + `− invested ${_smFmtInr(t.moneyIn)} = ${f(t.total)}, of which `
         + `${f(t.realised)} was booked at past rebalances.`;
}

function _smUpdateMetaRow(id, d) {
    if (!d?.success) return;
    const dep     = document.getElementById(`sm-meta-dep-${id}`);
    const cur     = document.getElementById(`sm-meta-cur-${id}`);
    const todayEl = document.getElementById(`sm-meta-today-${id}`);
    const totalEl = document.getElementById(`sm-meta-total-${id}`);
    const reb     = document.getElementById(`sm-meta-reb-${id}`);

    if (dep) dep.textContent = 'Deployed ' + _smFmtInr(d.total_invested || 0);
    if (cur) cur.textContent = 'Current '  + _smFmtInr(d.current_port_val || 0);

    // Money actually put in — opening capital plus every SIP, less every SWP.
    // Deployed beside it is only the cost of the stock held right now, so the
    // two separate as soon as a sale realises a gain or a loss.
    const invEl = document.getElementById(`sm-meta-inv-${id}`);
    if (invEl) {
        const cap = d.configured_investment || 0;
        const sip = d.total_sip_added || 0;
        const swp = d.total_swp_taken || 0;
        const inv = (d.total_investment ?? (cap + sip - swp)) || 0;
        invEl.textContent = 'Invested ' + _smFmtInr(inv);
        invEl.title = `${_smFmtInr(cap)} initial`
            + (sip ? ` + ${_smFmtInr(sip)} SIP` : '')
            + (swp ? ` − ${_smFmtInr(swp)} SWP` : '')
            + `. Deployed (${_smFmtInr(d.total_invested || 0)}) is the cost of the stock held `
            + `now; the gap is idle cash plus whatever past sales realised.`;
        // The header pill starts as the opening capital (all the collapsed card
        // knows); once the signal is in it should agree with Invested.
        const chip = document.getElementById(`sm-inv-chip-${id}`);
        if (chip) { chip.textContent = _smFmtInr(inv); chip.title = invEl.title; }
    }

    const idleEl = document.getElementById(`sm-meta-idle-${id}`);
    if (idleEl) {
        // Idle cash the group is holding, tracked server-side. It can't be
        // derived from capital − deployed: the undeployed part of a SIP never
        // shows up in either figure.
        idleEl.textContent = 'Unused ' + _smFmtInr(Math.max(0, d.cash_balance || 0));
    }

    const todayAbs = d.today_pnl      || 0;
    const todayPct = d.today_pct      || 0;
    const tot      = _smTotals(d);
    const totAbs   = tot.total;
    const totPct   = tot.pct;

    if (todayEl) {
        todayEl.textContent = 'Today ' + _smFmtPnl(todayAbs, todayPct);
        todayEl.className   = 'sm-meta-item sm-meta-pnl ' + (todayAbs >= 0 ? 'sm-meta-pos' : 'sm-meta-neg');
    }
    if (totalEl) {
        // On the card, Total is Current − Deployed: the stock held now against
        // its own cost. The broker-group row sums the full result instead
        // (holdings + unused − invested), which also counts past rebalances.
        const cardAbs = tot.unreal;
        const cardPct = d.unrealised_pct || 0;
        totalEl.textContent = 'Total ' + _smFmtPnl(cardAbs, cardPct);
        totalEl.className   = 'sm-meta-item sm-meta-pnl ' + (cardAbs >= 0 ? 'sm-meta-pos' : 'sm-meta-neg');
        totalEl.title       = `Current ${_smFmtInr(d.current_port_val || 0)} − deployed `
                            + `${_smFmtInr(d.total_invested || 0)}.\n` + _smTotalTitle(tot, d);
    }
    const cagrEl = document.getElementById(`sm-meta-cagr-${id}`);
    if (cagrEl) {
        const cagr = d.cagr_pct || 0;
        const ann  = d.cagr_annualised !== false;
        cagrEl.textContent = 'CAGR ' + (cagr >= 0 ? '+' : '') + cagr.toFixed(1) + '%' + (ann ? '' : '*');
        cagrEl.className   = 'sm-meta-item sm-meta-pnl ' + (cagr >= 0 ? 'sm-meta-pos' : 'sm-meta-neg');
        cagrEl.title       = ann
            ? '(Current + unused) ÷ invested, annualised since go-live. Treats every SIP as if it '
            + 'was there from day one — XIRR beside it dates each one.'
            : '* Return so far, not annualised — under a month of history.';
    }

    // A config younger than a week has no span to annualise over, so the server
    // sends the plain period return with xirr_annualised false — shown from day
    // one, flagged so the number isn't read as an annual rate.
    const xirrEl  = document.getElementById(`sm-meta-xirr-${id}`);
    const xirrSep = document.getElementById(`sm-meta-xirr-sep-${id}`);
    if (xirrEl) {
        const xirr = d.xirr_pct;
        const show = xirr !== null && xirr !== undefined && Number.isFinite(Number(xirr));
        xirrEl.style.display = show ? '' : 'none';
        if (xirrSep) xirrSep.style.display = show ? '' : 'none';
        if (show) {
            const ann = d.xirr_annualised !== false;
            xirrEl.textContent = 'XIRR ' + (xirr >= 0 ? '+' : '') + Number(xirr).toFixed(1) + '%'
                               + (ann ? '' : '*');
            xirrEl.className   = 'sm-meta-item sm-meta-pnl ' + (xirr >= 0 ? 'sm-meta-pos' : 'sm-meta-neg');
            xirrEl.title       = ann
                ? 'Money-weighted return — every SIP and SWP discounted from its own '
                + 'date, and idle cash counted in the closing value. CAGR next to it '
                + 'ignores when the money arrived.'
                : '* Return so far, not annualised — this config is under a month old, '
                + 'so there is no span to project a yearly rate from (a +2 % first week '
                + 'would read as +190 %/yr). Becomes a true annualised XIRR after 30 days.';
        }
    }
    if (reb) reb.textContent = 'Rebal ' + (d.next_rebalance || '—');

    // `mark` is what the aggregate CAGR/XIRR is computed from: the config's
    // CURRENT value including idle cash, matching what the per-config XIRR
    // discounts to. Kept here so /aggregate-returns never has to re-fetch quotes.
    _smPnlByConfig[id] = {
        today: todayAbs, total: totAbs,
        // Holdings + idle cash: what the group rows call "Current", so that
        // Current − Invested is exactly the Total beside it.
        value: tot.value,
        // The group row labels this "Invested", so it has to be money-in — it
        // used to sum total_invested, i.e. Deployed under the wrong name.
        invested: (d.total_investment ?? d.total_invested) || 0,
        // Same figure the card's own "Current" chip shows — holdings marked to
        // market, idle cash excluded — so the group total reads as the sum of
        // the rows under it rather than as `mark` below.
        current: d.current_port_val || 0,
        // Cost of the stock held now. The server divides today_pct and
        // unrealised_pct by exactly this (api.py:15572), so summing it is what
        // lets the group row show a real weighted % instead of an average of
        // the per-config ones.
        deployed: d.total_invested || 0,
        mark: (d.current_port_val || 0) + (d.cash_balance || 0),
    };
    _smUpdateTotalPnl();
    _smUpdateGroupPnls();
    _smRequestAggregateReturns();
}

function _smUpdateHdrPnl(id, d) {
    const el = document.getElementById(`sm-hdr-pnl-${id}`);
    if (!el || !d?.success) return;
    const todayAbs = d.today_pnl      || 0;
    const todayPct = d.today_pct      || 0;
    const tot      = _smTotals(d);
    const totAbs   = tot.unreal;                 // Current − Deployed, as the meta row
    const totPct   = d.unrealised_pct || 0;
    el.className = 'sm-hdr-pnl sm-hdr-pnl-loaded';
    el.innerHTML = `
        <span class="sm-hdr-pnl-row sm-hdr-today ${todayAbs >= 0 ? 'ag-pos' : 'ag-neg'}">
            <span class="sm-hdr-pnl-label">Today</span>
            ${_smFmtPnl(todayAbs, todayPct)}
        </span>
        <span class="sm-hdr-pnl-sep">|</span>
        <span class="sm-hdr-pnl-row sm-hdr-total ${totAbs >= 0 ? 'ag-pos' : 'ag-neg'}"
              title="${_smTotalTitle(tot, d)}">
            <span class="sm-hdr-pnl-label">Total</span>
            ${_smFmtPnl(totAbs, totPct)}
        </span>`;
}

function _smPrefetch(id, force = false) {
    const existing = _smCache[id];
    if (!force && existing && (Date.now() - existing.ts) < _SM_CACHE_TTL_MS) {
        // Cache is fresh — just re-apply the P&L and meta row to the (possibly re-rendered) header
        existing.signal.then(d => { _smUpdateHdrPnl(id, d); _smUpdateMetaRow(id, d); });
        return;
    }

    // Signal (fast: Fyers LTP or yfinance fallback)
    const signalP = fetch(`/api/algo/swing-momentum/signal/${id}`)
        .then(r => r.json())
        .then(d => { _smUpdateHdrPnl(id, d); _smUpdateMetaRow(id, d); return d; })
        .catch(() => null);

    // Rankings (slow: 500 stocks, server-side 15-min cache)
    const rankingsP = fetch(`/api/algo/swing-momentum/signal/${id}/rankings`)
        .then(r => r.json())
        .catch(() => null);

    _smCache[id] = { signal: signalP, rankings: rankingsP, ts: Date.now() };
}

function _smInvalidateCache(id) {
    delete _smCache[id];
}

function _smLiveExpandToggle(id) {
    const card = document.getElementById(`sm-card-${id}`);
    if (!card) return;

    const isOpen = card.classList.toggle('sm-card-open');

    if (!isOpen) return;

    const panel = document.getElementById(`sm-signal-${id}`);
    if (!panel) return;

    const cached = _smCache[id];
    if (!cached) {
        // Not prefetched yet (e.g. paused config) — fetch now
        panel.innerHTML = '<div class="sm-signal-loading">Fetching live prices…</div>';
        _smPrefetch(id);
    }

    // Await signal (may already be resolved)
    const entry = _smCache[id];
    panel.innerHTML = '<div class="sm-signal-loading">Fetching live prices…</div>';
    entry.signal.then(d => {
        if (!d || !d.success) {
            panel.innerHTML = `<div class="sm-signal-error">⚠ ${d?.error || 'Failed to load signal'}</div>`;
            return;
        }
        _smLiveRenderSignal(id, d);

        // Await rankings (may already be resolved)
        entry.rankings.then(r => {
            if (!r || !r.success) return;
            _smApplyRankings(id, r);
        });
    });
}

function _smApplyRankings(id, d) {
    const ranks = d.holding_ranks || {};
    // Top-ranked names this group does not hold — the Add Stock picker suggests
    // these rather than making the user remember what ranked well today.
    if (_smHoldingsData[id]) _smHoldingsData[id].buyCandidates = d.buy_preview || [];

    // Merge the ranks in and re-paint. Re-mounting (rather than DataGrid.refresh)
    // re-points the grid at whatever holdings array is current — the SIP/SWP popup
    // swaps _smHoldingsData[id].holdings for a fresh one — and mountSortable keeps
    // the sort the user picked, since it keys that off the container element.
    const holdings = (_smHoldingsData[id] || {}).holdings || [];
    holdings.forEach(h => {
        const info = ranks[h.symbol] || {};
        h.rank           = info.current_rank ?? null;
        h.momentum_score = info.momentum_score ?? null;
    });
    _smMountHoldingsGrid(id, holdings);

    // Fill rebalance preview
    const wrap = document.getElementById(`sm-rebal-preview-${id}`);
    if (wrap) wrap.innerHTML = _smRebalPreviewHtml(d, id);
}

function _smLiveLoadSignal(id) {
    _smInvalidateCache(id);
    _smPrefetch(id, true);
    if (document.getElementById(`sm-card-${id}`)?.classList.contains('sm-card-open')) {
        // Re-render immediately with fresh fetch
        const panel = document.getElementById(`sm-signal-${id}`);
        if (panel) panel.innerHTML = '<div class="sm-signal-loading">Refreshing…</div>';
        _smCache[id].signal.then(d => {
            if (!d || !d.success) {
                if (panel) panel.innerHTML = `<div class="sm-signal-error">⚠ ${d?.error || 'Failed'}</div>`;
                return;
            }
            _smLiveRenderSignal(id, d);
            _smCache[id].rankings.then(r => { if (r?.success) _smApplyRankings(id, r); });
        });
    }
}

// Header refresh: re-fetch the signal for every rendered config at once, so the
// header/group totals and each card's meta row all repaint from one click.
function _smLiveRefreshAll() {
    const btn = document.getElementById('smLiveRefreshAll');
    if (btn) { btn.disabled = true; btn.classList.add('sm-refreshing'); }

    _smConfigIds.forEach(id => _smLiveLoadSignal(id));

    const done = Promise.all(_smConfigIds.map(id => _smCache[id]?.signal).filter(Boolean));
    done.finally(() => {
        if (btn) { btn.disabled = false; btn.classList.remove('sm-refreshing'); }
        const upd = document.getElementById('smLiveLastUpd');
        if (upd) upd.textContent = new Date().toLocaleTimeString('en-IN',
            { hour: '2-digit', minute: '2-digit', second: '2-digit' });
    });
}

function _smLiveRenderSignal(id, d) {
    const panel = document.getElementById(`sm-signal-${id}`);
    _smRenderLiveMode(id, panel, d);
}

const _smSipLogs = {};   // id → log array (used by popup)

// ── Live-mode: P&L from real entry prices locked on go-live date ──────────────

function _smRenderLiveMode(id, panel, d) {
    const holdings   = d.live_holdings || [];
    const pnlVal     = d.unrealised_pnl || 0;
    const pnlCls     = pnlVal >= 0 ? 'ag-pos' : 'ag-neg';
    const pnlSign    = pnlVal >= 0 ? '+₹' : '-₹';
    const pnlFmt     = pnlSign + Math.abs(pnlVal).toLocaleString('en-IN', { maximumFractionDigits: 0 });
    const pnlPct     = ((d.unrealised_pct || 0) >= 0 ? '+' : '') + (d.unrealised_pct || 0).toFixed(1) + '%';

    const cfgInv     = d.configured_investment || 0;
    const sipLog     = d.monthly_investment_log || [];
    const totalSip   = d.total_sip_added || 0;
    _smSipLogs[id]   = sipLog;

    // Stash holdings + meta so the SIP/SWP popup can compute allocations client-side
    _smHoldingsData[id] = { holdings, broker: d.broker || null, configuredInvestment: cfgInv,
                            cashBalance: d.cash_balance };

    const totalSwp = d.total_swp_taken || 0;

    panel.innerHTML = `
<!-- ── Compact action bar: Capital + SIP/SWP ── -->
<div class="sm-action-bar">
    <div class="sm-ab-capital">
        <span class="sm-ab-label">Capital</span>
        <span class="sm-ab-val" id="sm-cfg-inv-${id}">${_smFmtInr(cfgInv)}</span>
        ${totalSip > 0 ? `<span class="sm-ab-sip-added">+${_smFmtInr(totalSip)} SIP</span>` : ''}
        ${totalSwp > 0 ? `<span class="sm-ab-swp-taken">−${_smFmtInr(totalSwp)} SWP</span>` : ''}
    </div>
    <span class="sm-ab-divider"></span>
    <div class="sm-ab-sip">
        <button class="ag-btn ag-btn-enter sm-ab-btn sm-ab-place" onclick="_smOpenPlaceOrders('${id}')">🛒 Place Orders</button>
        <button class="ag-btn ag-btn-preview sm-ab-btn" onclick="_smOpenFlowModal('${id}', 'sip')">＋ SIP</button>
        <button class="ag-btn ag-btn-exit sm-ab-btn" onclick="_smOpenFlowModal('${id}', 'swp')">－ SWP</button>
        <button class="sm-history-btn sm-ab-btn" onclick="_smOpenExitHistory('${id}')">📕 Order History</button>
        ${sipLog.length ? `<button class="sm-history-btn sm-ab-btn" onclick="_smShowSipHistory('${id}')">SIP/SWP Log (${sipLog.length})</button>` : ''}
        ${sipLog.some(e => e.type === 'rebalance') ? `<button class="sm-history-btn sm-ab-btn" onclick="_smShowRebalHistory('${id}')">⚖ Rebalance History (${sipLog.filter(e => e.type === 'rebalance').length})</button>` : ''}
    </div>
</div>

<div class="sm-signal-section-title">
    <span class="sm-live-dot-xs"></span>
    Live Holdings &mdash; ${holdings.length} stocks &mdash; ${d.live_since || ''}
    <button class="sm-add-stock-btn" onclick="_smOpenAddStock('${id}')"
            title="Add a stock to this group's holdings">＋ Add Stock</button>
</div>
<div id="sm-holdings-grid-${id}" class="sm-holdings-grid"></div>

<div id="sm-rebal-preview-${id}" class="sm-rebal-preview-wrap">
    <div class="sm-signal-loading" style="font-size:0.78rem;padding:8px 0">Loading momentum rankings…</div>
</div>`;

    _smMountHoldingsGrid(id, holdings);
}

// ── Live holdings grid (shared DataGrid) ──────────────────────────────────────
// Rank/score arrive on the slower /rankings call, so the rows carry `rank` and
// `momentum_score` as null on first paint and _smApplyRankings fills them in and
// re-paints. Sorting is the component's, which is why the old hand-rolled
// "re-sort the <tr>s by data-score" pass is gone: the grid opens on momentum
// score descending and the user can sort by any other column from there.
function _smMountHoldingsGrid(id, holdings) {
    const grid = document.getElementById(`sm-holdings-grid-${id}`);
    if (!grid) return;

    const NO_RANK_TIP = 'Not ranked today — no usable momentum data for this symbol, or it is outside the ranking universe. It is excluded from the rebalance sell list rather than treated as last-ranked.';
    const esc     = DataGrid.escape;
    const inr0    = v => '₹' + Number(v || 0).toLocaleString('en-IN', { maximumFractionDigits: 0 });
    const signed0 = v => (Number(v || 0) >= 0 ? '+₹' : '-₹') +
                         Math.abs(Number(v || 0)).toLocaleString('en-IN', { maximumFractionDigits: 0 });
    const pct1    = v => (Number(v || 0) >= 0 ? '+' : '') + Number(v || 0).toFixed(1) + '%';

    // Value + (percent) in one cell, the way the old table read.
    const pnlCell = (abs, pct) =>
        `${esc(signed0(abs))} <span class="sm-cell-pct">(${esc(pct1(pct))})</span>`;

    // Double-click editing is delegated (see below) rather than an inline
    // ondblclick: a `render` callback owns the cell's contents, not the <td>,
    // and _smEditHolding needs the <td> itself to swap in its input.
    const editable = field => ({
        cellClass: `sm-editable sm-edit--${field}`,
        title:     'Double-click to edit',
    });

    DataGrid.mountSortable(grid, {
        rows:  holdings,
        empty: 'No live holdings',
        defaultSort: { key: 'momentum_score', dir: 'desc' },
        rowAttrs: h => `data-sym="${esc(h.symbol)}"`,
        columns: [
            { key: 'rank', label: 'Rank', align: 'center', sortable: true,
              render: (v) => v == null
                  ? `<span class="sm-rank-pill sm-rank-pill-nodata" title="${esc(NO_RANK_TIP)}">n/a</span>`
                  : `<span class="sm-rank-pill">${esc(v)}</span>` },
            { key: 'momentum_score', label: 'Avg (3M+6M+9M)/3', align: 'right', sortable: true,
              cellClass: v => v == null ? 'sm-score-nodata' : (v >= 0 ? 'dg-pos' : 'dg-neg'),
              format: v => v == null ? 'no data' : pct1(v) },
            { key: 'symbol', label: 'Symbol', strong: true, sortable: true },
            { key: 'qty', label: 'Qty', align: 'right', sortable: true, ...editable('qty') },
            { key: 'entry_date', label: 'Entry Date', sortable: true, ...editable('entry_date'),
              cellClass: 'sm-editable sm-edit--entry_date sm-td-date' },
            { key: 'entry_price', label: 'Entry ₹', align: 'right', sortable: true,
              ...editable('entry_price'), format: DataGrid.rupees },
            { key: 'current_price', label: 'Curr ₹', align: 'right', sortable: true,
              format: DataGrid.rupees },
            { key: 'buy_value', label: 'Invested', align: 'right', sortable: true,
              ...editable('invested'), format: inr0 },
            { key: 'current_value', label: 'Curr Value', align: 'right', sortable: true,
              format: inr0 },
            { key: 'today_abs', label: 'Today', align: 'right', sortable: true,
              thClass: 'sm-th-today',
              cellClass: (_, h) => 'sm-td-today ' + ((h.today_pct || 0) >= 0 ? 'dg-pos' : 'dg-neg'),
              render: (_, h) => pnlCell(h.today_abs, h.today_pct) },
            { key: 'pnl_abs', label: 'Total', align: 'right', sortable: true,
              cellClass: (_, h) => (h.pnl_pct || 0) >= 0 ? 'dg-pos' : 'dg-neg',
              render: (_, h) => pnlCell(h.pnl_abs, h.pnl_pct) },
            { label: '', align: 'center', thClass: 'sm-th-action', cellClass: 'sm-td-action',
              render: (_, h) =>
                  `<button class="sm-row-menu-btn" title="Buy / Sell" onclick="_smRowMenu(event, '${esc(id)}', '${esc(h.symbol)}')">⋯</button>` },
        ],
    });

    // One delegated listener per grid container — mountSortable replaces the
    // container's innerHTML on every sort and refresh, so a per-cell handler
    // would not survive.
    if (!grid.dataset.smEditWired) {
        grid.dataset.smEditWired = '1';
        grid.addEventListener('dblclick', (e) => {
            const td = e.target.closest('td.sm-editable');
            if (!td || !grid.contains(td)) return;
            const field = (td.className.match(/sm-edit--(\w+)/) || [])[1];
            const sym   = td.closest('tr')?.dataset.sym;
            if (field && sym) _smEditHolding(td, id, sym, field);
        });
    }
}

function _smShowSipHistory(id) {
    const log   = _smSipLogs[id] || [];
    const existing = document.getElementById('sm-sip-history-modal');
    if (existing) existing.remove();

    const total   = log.reduce((s, e) => s + (e.amount || 0), 0);
    const avg     = log.length ? Math.round(total / log.length) : 0;
    const fmtInr  = v => '₹' + Math.round(v).toLocaleString('en-IN', { maximumFractionDigits: 0 });

    const bodyHtml = log.length
        ? [...log].reverse().map((e, i) => {
            const amt   = e.amount || 0;
            const isSwp = amt < 0 || e.type === 'swp';
            const tag   = e.type === 'rebalance' ? '<span class="sm-mtag">REBAL</span>'
                        : isSwp ? '<span class="sm-mtag sm-mtag-swp">SWP</span>'
                                : '<span class="sm-mtag sm-mtag-sip">SIP</span>';
            // The amount is cash in/out; whole-share rounding means only part of
            // it reaches the market, so spell out the split when they differ.
            const sub = (e.deployed != null && Math.abs(Math.abs(amt) - e.deployed) >= 1)
                ? `<span class="sm-flow-sub">${fmtInr(e.deployed)} ${isSwp ? 'from sales' : 'deployed'}`
                  + (e.cash_after != null ? ` · ${fmtInr(e.cash_after)} idle after` : '') + `</span>`
                : '';
            return `
            <tr class="${i % 2 === 0 ? 'sm-mrow-even' : 'sm-mrow-odd'}">
                <td class="sm-mcell sm-mcell-date">
                    <span class="sm-mdate-icon">&#128197;</span>${e.date} ${tag}
                </td>
                <td class="sm-mcell sm-mcell-amt ${isSwp ? 'sm-neg' : 'sm-pos'}">${amt < 0 ? '−' : '+'}${fmtInr(Math.abs(amt))}</td>
                <td class="sm-mcell sm-mcell-note">${e.note || (sub ? '' : '<span class="sm-mdash">—</span>')}${sub}</td>
            </tr>`; }).join('')
        : `<tr><td colspan="3" class="sm-mcell" style="text-align:center;padding:28px 0;color:var(--ag-text-3)">No entries recorded yet</td></tr>`;

    const modal = document.createElement('div');
    modal.id = 'sm-sip-history-modal';
    modal.className = 'sm-modal-overlay';
    modal.innerHTML = `
<div class="sm-modal-box">

    <div class="sm-modal-hdr">
        <div class="sm-modal-icon-wrap">
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="22 12 18 12 15 21 9 3 6 12 2 12"/></svg>
        </div>
        <div class="sm-modal-hdr-text">
            <span class="sm-modal-title">SIP History</span>
            <span class="sm-modal-subtitle">Recorded investments over time</span>
        </div>
        <button class="sm-modal-close" onclick="document.getElementById('sm-sip-history-modal').remove()" aria-label="Close">
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg>
        </button>
    </div>

    <div class="sm-modal-stats">
        <div class="sm-mstat">
            <span class="sm-mstat-lbl">Total Invested</span>
            <span class="sm-mstat-val sm-mstat-green">${fmtInr(total)}</span>
        </div>
        <div class="sm-mstat-div"></div>
        <div class="sm-mstat">
            <span class="sm-mstat-lbl">Entries</span>
            <span class="sm-mstat-val">${log.length}</span>
        </div>
        <div class="sm-mstat-div"></div>
        <div class="sm-mstat">
            <span class="sm-mstat-lbl">Avg / Entry</span>
            <span class="sm-mstat-val">${avg ? fmtInr(avg) : '—'}</span>
        </div>
    </div>

    <div class="sm-modal-table-wrap">
        <table class="sm-modal-table">
            <thead>
                <tr>
                    <th class="sm-mth">Date</th>
                    <th class="sm-mth sm-mth-r">Amount</th>
                    <th class="sm-mth">Note</th>
                </tr>
            </thead>
            <tbody>${bodyHtml}</tbody>
        </table>
    </div>

    <div class="sm-modal-footer">
        <span class="sm-mfooter-lbl">Total invested</span>
        <span class="sm-mfooter-val">${fmtInr(total)}</span>
    </div>

</div>`;
    modal.addEventListener('click', e => { if (e.target === modal) modal.remove(); });
    document.body.appendChild(modal);
}

// ── Invested vs Current graph (the 📈 icons) ─────────────────────────────────
// One popup for three scopes: every config, one broker, one config. The
// points come from algo/swing_momentum/sm_daily_values.csv — a row per config
// per day, written at 15:35 and refreshed while the page prices the cards —
// so the graph only starts on the day the sheet did. Nothing is derived from
// the cards on screen: a config's history outlives the config.
let _smValueChart = null;

// ── Broker holdings popup: every config at one broker, merged by symbol ───────
// A broker account holds one position per stock however many configs bought
// it, so the popup shows the account the way the broker does: one row per
// symbol with the qty, invested and current value summed across the configs,
// the entry price re-derived as the qty-weighted average, and a Groups column
// naming which config(s) hold it and how many each. Reads the same
// /signal/<id> responses the cards prefetch, so it costs no new request when
// the cache is warm.
function _smMergeHoldings(perConfig) {
    const bySym = new Map();
    perConfig.forEach(({ label, holdings }) => {
        (holdings || []).forEach(h => {
            const qty = Number(h.qty || 0);
            if (!bySym.has(h.symbol)) {
                bySym.set(h.symbol, {
                    symbol: h.symbol, qty: 0, buy_value: 0, current_value: 0,
                    prev_value: 0, today_abs: 0, pnl_abs: 0,
                    current_price: h.current_price, entry_date: h.entry_date || null,
                    groups: [],
                });
            }
            const m = bySym.get(h.symbol);
            m.qty           += qty;
            m.buy_value     += Number(h.buy_value     || 0);
            m.current_value += Number(h.current_value || 0);
            m.prev_value    += Number(h.prev_close ?? h.current_price ?? 0) * qty;
            m.today_abs     += Number(h.today_abs || 0);
            m.pnl_abs       += Number(h.pnl_abs   || 0);
            if (h.current_price != null) m.current_price = h.current_price;
            if (h.entry_date && (!m.entry_date || h.entry_date < m.entry_date)) m.entry_date = h.entry_date;
            m.groups.push({ label, qty });
        });
    });
    return Array.from(bySym.values()).map(m => ({
        ...m,
        entry_price: m.qty ? m.buy_value / m.qty : 0,
        pnl_pct:     m.buy_value  ? m.pnl_abs   / m.buy_value  * 100 : 0,
        today_pct:   m.prev_value ? m.today_abs / m.prev_value * 100 : 0,
        group_count: m.groups.length,
    }));
}

function _smOpenBrokerHoldings(gid, label) {
    const existing = document.getElementById('sm-broker-holdings-modal');
    if (existing) existing.remove();

    const ids = Object.keys(_smGroupOfConfig).filter(id => _smGroupOfConfig[id] === gid);

    const modal = document.createElement('div');
    modal.id = 'sm-broker-holdings-modal';
    modal.className = 'sm-modal-overlay';
    modal.innerHTML = `
<div class="sm-modal-box sm-broker-holdings-modal">
    <div class="sm-modal-hdr">
        <div class="sm-modal-icon-wrap">
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="4" width="18" height="16" rx="2"/><line x1="3" y1="10" x2="21" y2="10"/><line x1="9" y1="4" x2="9" y2="20"/></svg>
        </div>
        <div class="sm-modal-hdr-text">
            <span class="sm-modal-title">${DataGrid.escape(label || 'Broker')} — Live Holdings</span>
            <span class="sm-modal-subtitle" id="sm-bh-subtitle">${ids.length} config${ids.length === 1 ? '' : 's'} · same stock across configs shown as one row</span>
        </div>
        <button class="sm-modal-close" onclick="document.getElementById('sm-broker-holdings-modal').remove()" aria-label="Close">
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg>
        </button>
    </div>
    <div class="sm-modal-stats" id="sm-bh-stats" style="display:none"></div>
    <div class="sm-bh-filter" id="sm-bh-filter" style="display:none"></div>
    <div class="sm-modal-table-wrap sm-bh-grid-wrap">
        <div class="sm-signal-loading">Fetching live prices…</div>
    </div>
</div>`;
    modal.addEventListener('click', e => { if (e.target === modal) modal.remove(); });
    document.body.appendChild(modal);

    // Paused configs are prefetched too (they feed the group totals), so this
    // is normally a cache hit; a cold one fetches now.
    ids.forEach(id => _smPrefetch(id));
    Promise.all(ids.map(id => (_smCache[id]?.signal || Promise.resolve(null)).then(d => ({ id, d }))))
        .then(results => {
            if (!document.getElementById('sm-broker-holdings-modal')) return;   // closed meanwhile
            const failed = results.filter(r => !r.d || !r.d.success).map(r => _smConfigMeta[r.id]?.index || r.id);
            const perConfig = results
                .filter(r => r.d && r.d.success)
                .map(r => ({ id: r.id, label: _smConfigMeta[r.id]?.index || r.id, holdings: r.d.live_holdings || [] }));
            _smRenderBrokerHoldingsFilter(perConfig, failed);
        });
}

// Group checkboxes: one per config, all ticked on open. Unticking a group drops
// its holdings from the merge, so every row, chip and total re-sums over the
// ticked groups only. Page-side only; nothing is saved.
function _smRenderBrokerHoldingsFilter(perConfig, failed) {
    const bar = document.getElementById('sm-bh-filter');
    const esc = DataGrid.escape;
    const selected = new Set(perConfig.map(c => c.id));
    const rerender = () => _smRenderBrokerHoldings(
        _smMergeHoldings(perConfig.filter(c => selected.has(c.id))), failed);

    if (bar && perConfig.length > 1) {
        bar.style.display = '';
        bar.innerHTML = `<span class="sm-bh-filter-lbl">Groups</span>` +
            perConfig.map(c => `
            <label class="sm-bh-filter-opt" title="${esc((c.holdings || []).length)} stocks">
                <input type="checkbox" data-id="${esc(c.id)}" checked>
                <span>${esc(c.label)}</span>
            </label>`).join('') +
            `<button type="button" class="sm-bh-filter-all">All</button>`;
        bar.addEventListener('change', e => {
            const cb = e.target.closest('input[type=checkbox]');
            if (!cb) return;
            cb.checked ? selected.add(cb.dataset.id) : selected.delete(cb.dataset.id);
            rerender();
        });
        bar.querySelector('.sm-bh-filter-all').addEventListener('click', () => {
            bar.querySelectorAll('input[type=checkbox]').forEach(cb => { cb.checked = true; selected.add(cb.dataset.id); });
            rerender();
        });
    }
    rerender();
}

function _smRenderBrokerHoldings(rows, failed) {
    const wrap  = document.querySelector('#sm-broker-holdings-modal .sm-bh-grid-wrap');
    const stats = document.getElementById('sm-bh-stats');
    const sub   = document.getElementById('sm-bh-subtitle');
    if (!wrap) return;

    const esc     = DataGrid.escape;
    const inr0    = v => '₹' + Number(v || 0).toLocaleString('en-IN', { maximumFractionDigits: 0 });
    const signed0 = v => (Number(v || 0) >= 0 ? '+₹' : '-₹') +
                         Math.abs(Number(v || 0)).toLocaleString('en-IN', { maximumFractionDigits: 0 });
    const pct1    = v => (Number(v || 0) >= 0 ? '+' : '') + Number(v || 0).toFixed(1) + '%';
    const pnlCell = (abs, pct) => `${esc(signed0(abs))} <span class="sm-cell-pct">(${esc(pct1(pct))})</span>`;

    const inv   = rows.reduce((s, r) => s + r.buy_value, 0);
    const cur   = rows.reduce((s, r) => s + r.current_value, 0);
    const today = rows.reduce((s, r) => s + r.today_abs, 0);
    const prev  = rows.reduce((s, r) => s + r.prev_value, 0);
    const tot   = cur - inv;
    const shared = rows.filter(r => r.group_count > 1).length;

    if (sub) sub.textContent =
        `${rows.length} stock${rows.length === 1 ? '' : 's'}` +
        (shared ? ` · ${shared} held in more than one config` : '') +
        (failed.length ? ` · ⚠ ${failed.join(', ')} failed to load` : '');

    if (stats) {
        const cls = v => v >= 0 ? 'sm-mstat-green' : 'sm-mstat-red';
        stats.style.display = '';
        stats.innerHTML = `
        <div class="sm-mstat" title="Cost basis of the holdings — the sum of the cards' Deployed, not the configured capital"><span class="sm-mstat-lbl">Deployed</span><span class="sm-mstat-val">${inr0(inv)}</span></div>
        <div class="sm-mstat-div"></div>
        <div class="sm-mstat"><span class="sm-mstat-lbl">Current</span><span class="sm-mstat-val">${inr0(cur)}</span></div>
        <div class="sm-mstat-div"></div>
        <div class="sm-mstat"><span class="sm-mstat-lbl">Today</span>
            <span class="sm-mstat-val ${cls(today)}">${signed0(today)} <span class="sm-cell-pct">(${pct1(prev ? today / prev * 100 : 0)})</span></span></div>
        <div class="sm-mstat-div"></div>
        <div class="sm-mstat"><span class="sm-mstat-lbl">Total</span>
            <span class="sm-mstat-val ${cls(tot)}">${signed0(tot)} <span class="sm-cell-pct">(${pct1(inv ? tot / inv * 100 : 0)})</span></span></div>`;
    }

    wrap.innerHTML = '<div class="sm-holdings-grid sm-bh-grid"></div>';
    DataGrid.mountSortable(wrap.firstElementChild, {
        rows,
        empty: 'No live holdings at this broker',
        defaultSort: { key: 'current_value', dir: 'desc' },
        columns: [
            { key: 'symbol', label: 'Symbol', strong: true, sortable: true },
            { key: 'group_count', label: 'Groups', sortable: true,
              render: (_, r) => r.groups.map(g =>
                  `<span class="sm-bh-grp" title="${esc(g.qty)} at ${esc(g.label)}">${esc(g.label)} <b>×${esc(g.qty)}</b></span>`).join('') },
            { key: 'qty', label: 'Qty', align: 'right', sortable: true },
            { key: 'entry_date', label: 'First Entry', sortable: true, cellClass: 'sm-td-date',
              format: v => v || '—' },
            { key: 'entry_price', label: 'Avg Entry ₹', align: 'right', sortable: true, format: DataGrid.rupees },
            { key: 'current_price', label: 'Curr ₹', align: 'right', sortable: true, format: DataGrid.rupees },
            { key: 'buy_value', label: 'Invested', align: 'right', sortable: true, format: inr0 },
            { key: 'current_value', label: 'Curr Value', align: 'right', sortable: true, format: inr0 },
            { key: 'today_abs', label: 'Today', align: 'right', sortable: true, thClass: 'sm-th-today',
              cellClass: (_, r) => 'sm-td-today ' + (r.today_abs >= 0 ? 'dg-pos' : 'dg-neg'),
              render: (_, r) => pnlCell(r.today_abs, r.today_pct) },
            { key: 'pnl_abs', label: 'Total', align: 'right', sortable: true,
              cellClass: (_, r) => r.pnl_abs >= 0 ? 'dg-pos' : 'dg-neg',
              render: (_, r) => pnlCell(r.pnl_abs, r.pnl_pct) },
        ],
    });
}

function _smOpenValueChart(scope, key, label) {
    const existing = document.getElementById('sm-value-chart-modal');
    if (existing) existing.remove();
    if (_smValueChart) { _smValueChart.destroy(); _smValueChart = null; }

    const modal = document.createElement('div');
    modal.id = 'sm-value-chart-modal';
    modal.className = 'sm-modal-overlay';
    modal.innerHTML = `
<div class="sm-modal-box sm-value-chart-modal">
    <div class="sm-modal-hdr">
        <div class="sm-modal-icon-wrap">
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="3 17 9 11 13 15 21 7"/><polyline points="14 7 21 7 21 14"/></svg>
        </div>
        <div class="sm-modal-hdr-text">
            <span class="sm-modal-title">${label || 'Invested vs Current'}</span>
            <span class="sm-modal-subtitle">Invested vs Current · one point per day</span>
        </div>
        <button class="sm-modal-close" onclick="document.getElementById('sm-value-chart-modal').remove()" aria-label="Close">
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg>
        </button>
    </div>
    <div class="sm-modal-stats" id="sm-vc-stats"></div>
    <div class="sm-value-chart-wrap" id="sm-vc-wrap">
        <div class="sm-signal-loading">Loading…</div>
    </div>
    <div class="sm-modal-footer sm-value-chart-footer">
        <span class="sm-mfooter-lbl" id="sm-vc-note">Recorded at 15:35 IST every trading day</span>
        <button class="sm-vc-snapshot-btn" id="sm-vc-snapshot"
                title="Write today's row for every config now">Snapshot now</button>
    </div>
</div>`;
    modal.addEventListener('click', e => { if (e.target === modal) modal.remove(); });
    document.body.appendChild(modal);

    document.getElementById('sm-vc-snapshot').addEventListener('click', () => _smValueSnapshot(scope, key));
    _smLoadValueChart(scope, key);
}

function _smLoadValueChart(scope, key) {
    const wrap = document.getElementById('sm-vc-wrap');
    if (!wrap) return;
    const qs = `scope=${encodeURIComponent(scope)}&key=${encodeURIComponent(key || '')}`;
    fetch(`/api/algo/swing-momentum/value-history?${qs}`)
        .then(r => r.json())
        .then(d => {
            if (!document.getElementById('sm-value-chart-modal')) return;   // closed meanwhile
            if (!d?.success) {
                wrap.innerHTML = `<div class="sm-signal-error">⚠ ${d?.error || 'Failed to load'}</div>`;
                return;
            }
            _smRenderValueChart(d.points || []);
        })
        .catch(() => {
            wrap.innerHTML = '<div class="sm-signal-error">⚠ Failed to load value history</div>';
        });
}

function _smValueSnapshot(scope, key) {
    const btn  = document.getElementById('sm-vc-snapshot');
    const note = document.getElementById('sm-vc-note');
    if (btn) { btn.disabled = true; btn.textContent = 'Recording…'; }
    fetch('/api/algo/swing-momentum/value-history/snapshot', { method: 'POST' })
        .then(r => r.json())
        .then(d => {
            if (note) note.textContent = d?.success
                ? `Recorded ${d.recorded} config${d.recorded === 1 ? '' : 's'} for ${d.date}`
                : `⚠ ${d?.error || 'Snapshot failed'}`;
            if (d?.success) _smLoadValueChart(scope, key);
        })
        .catch(() => { if (note) note.textContent = '⚠ Snapshot failed'; })
        .finally(() => { if (btn) { btn.disabled = false; btn.textContent = 'Snapshot now'; } });
}

function _smRenderValueChart(points) {
    const wrap  = document.getElementById('sm-vc-wrap');
    const stats = document.getElementById('sm-vc-stats');
    if (!wrap) return;

    if (!points.length) {
        if (stats) { stats.innerHTML = ''; stats.style.display = 'none'; }
        wrap.innerHTML = `<div class="sm-signal-loading"><div>No rows in the sheet yet for this scope.<br>
            The first point lands at 15:35 today, or click <strong>Snapshot now</strong>.</div></div>`;
        return;
    }
    if (stats) stats.style.display = '';

    const last   = points[points.length - 1];
    const first  = points[0];
    const chg    = last.current - last.invested;
    const chgPct = last.invested ? chg / last.invested * 100 : 0;
    const fmtChg = v => (v >= 0 ? '+₹' : '-₹') + Math.abs(v).toLocaleString('en-IN', { maximumFractionDigits: 0 });
    if (stats) stats.innerHTML = `
        <div class="sm-mstat">
            <span class="sm-mstat-lbl">Invested</span>
            <span class="sm-mstat-val">${_smFmtInr(last.invested)}</span>
        </div>
        <div class="sm-mstat-div"></div>
        <div class="sm-mstat">
            <span class="sm-mstat-lbl">Current</span>
            <span class="sm-mstat-val">${_smFmtInr(last.current)}</span>
        </div>
        <div class="sm-mstat-div"></div>
        <div class="sm-mstat">
            <span class="sm-mstat-lbl">Change</span>
            <span class="sm-mstat-val ${chg >= 0 ? 'sm-mstat-green' : 'sm-mstat-red'}">${fmtChg(chg)} (${chgPct >= 0 ? '+' : ''}${chgPct.toFixed(1)}%)</span>
        </div>
        <div class="sm-mstat-div"></div>
        <div class="sm-mstat">
            <span class="sm-mstat-lbl">Days</span>
            <span class="sm-mstat-val">${points.length}<span class="sm-vc-span"> · ${first.date} → ${last.date}</span></span>
        </div>`;

    wrap.innerHTML = '<canvas id="sm-vc-canvas"></canvas>';
    const ctx = document.getElementById('sm-vc-canvas');
    if (!ctx || typeof Chart === 'undefined') return;

    const fmtY = v => {
        const a = Math.abs(v), s = v < 0 ? '-' : '';
        if (a >= 10000000) return s + '₹' + (a / 10000000).toFixed(2) + 'Cr';
        if (a >= 100000)   return s + '₹' + (a / 100000).toFixed(2) + 'L';
        if (a >= 1000)     return s + '₹' + (a / 1000).toFixed(0) + 'K';
        return s + '₹' + a;
    };
    const labels = points.map(p => p.date);
    const inv    = points.map(p => p.invested);
    const cur    = points.map(p => p.current);

    if (_smValueChart) { _smValueChart.destroy(); _smValueChart = null; }
    _smValueChart = new Chart(ctx, {
        type: 'line',
        data: { labels, datasets: [
            { label: 'Invested', data: inv, borderColor: 'rgba(100,116,139,.95)',
              backgroundColor: 'rgba(100,116,139,.08)', borderDash: [5, 4],
              fill: false, tension: 0, pointRadius: points.length > 60 ? 0 : 2.5, pointHoverRadius: 4, borderWidth: 2 },
            { label: 'Current',  data: cur, borderColor: 'rgba(34,197,94,.95)',
              backgroundColor: 'rgba(34,197,94,.12)',
              fill: false, tension: 0.2, pointRadius: points.length > 60 ? 0 : 2.5, pointHoverRadius: 4, borderWidth: 2 },
        ] },
        options: {
            responsive: true, maintainAspectRatio: false,
            interaction: { mode: 'index', intersect: false },
            plugins: {
                legend: { display: true, position: 'top', align: 'end',
                          labels: { boxWidth: 22, boxHeight: 2, color: '#999', font: { size: 11 } } },
                tooltip: { callbacks: {
                    title: items => items[0].label,
                    label: item => `  ${item.dataset.label}: ${_smFmtInr(item.raw)}`,
                    footer: items => {
                        const p = points[items[0].dataIndex];
                        const d = p.current - p.invested;
                        const pc = p.invested ? d / p.invested * 100 : 0;
                        return `  Change: ${fmtChg(d)} (${pc >= 0 ? '+' : ''}${pc.toFixed(1)}%)`;
                    },
                } },
            },
            scales: {
                x: { ticks: { maxTicksLimit: 12, color: '#999', font: { size: 11 }, autoSkip: true, maxRotation: 0 },
                     grid: { color: 'rgba(128,128,128,0.08)' } },
                y: { ticks: { color: '#999', font: { size: 11 }, callback: fmtY },
                     grid: { color: 'rgba(128,128,128,0.1)' } },
            }
        }
    });
}

function _smToggleEditInv(id, currentVal) {
    const form  = document.getElementById(`sm-inv-edit-form-${id}`);
    const input = document.getElementById(`sm-inv-input-${id}`);
    if (!form) return;
    const isOpen = form.style.display !== 'none';
    form.style.display = isOpen ? 'none' : 'flex';
    if (!isOpen && currentVal != null && input) input.value = currentVal;
}

function _smSaveInv(id) {
    const input = document.getElementById(`sm-inv-input-${id}`);
    const val   = parseFloat(input?.value);
    if (!val || val <= 0) return;
    fetch(`/api/algo/swing-momentum/configs/${id}`, {
        method:  'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body:    JSON.stringify({ investment: val }),
    }).then(r => r.json()).then(d => {
        if (!d.success) return;
        const chip = document.getElementById(`sm-cfg-inv-${id}`);
        if (chip) chip.textContent = _smFmtInr(val);
        // also update header chip
        const hdrChip = document.querySelector(`#sm-card-${id} .sm-live-inv-chip`);
        if (hdrChip) hdrChip.textContent = '₹' + Math.round(val).toLocaleString('en-IN', { maximumFractionDigits: 0 });
        _smToggleEditInv(id, null);
        _smLiveFetchConfigs();
    });
}


// id → { holdings: [...], broker: {...}|null } captured at render time
const _smHoldingsData = {};

// Manual mode for the SIP/SWP popup — on by default: the user places the trade
// with the broker themselves and the popup only records it. Unticking it hands
// the order back to the group's broker. Prices become editable per row and
// Confirm sends nothing to the broker. `prices` holds the parsed numbers used
// for sizing; `raw` holds exactly what was typed, so a re-render mid-keystroke
// doesn't reformat "205" into "205.00" under the caret.
const _smFlowManual = { on: false, prices: {}, raw: {} };

// The plan prices every holding, but only some get a share at this budget. The
// table shows the rows that actually trade; the count in the summary toggles
// back to the full basket.
let _smFlowShowAll = false;

// Build the SIP/SWP plan.
//
// SIP — the budget is the entered amount plus whatever idle cash the group is
//       already sitting on, so leftover base capital gets put to work too.
// SWP — idle cash is paid out first and only the shortfall is raised by selling.
//
// Sizing runs in two passes. Pass 1 is the plain equal-₹ split (budget / n,
// floored by price). On a basket with a wide price spread that alone strands
// most of the money: at ₹962 a stock nothing priced above ₹962 can buy a single
// share, and every per-stock remainder is dropped on the floor independently.
// Pass 2 pools those remainders and keeps buying one share at a time — always
// the holding that ends up smallest, which also pulls the book back toward the
// equal weight the strategy wants — until no share fits in what is left. SWP
// mirrors it, selling from the largest holding first and never overshooting the
// requested withdrawal.
function _smFlowPlan(holdings, mode, amount, configuredInvestment = 0, cashBalance = null,
                     priceOverrides = null) {
    const n = holdings.length;
    const empty = { allocs: [], sipAmount: amount, idle: 0, fromCash: 0,
                    deployedBase: 0, splitAmount: 0, leftover: 0 };
    if (!n || !(amount > 0)) return empty;

    // Deployed value = cost basis currently sitting in the holdings.
    const deployedBase = holdings.reduce((s, h) => {
        const bv = Number(h.buy_value);
        return s + (Number.isFinite(bv) ? bv
                    : (Number(h.entry_price) || 0) * (Number(h.qty) || 0));
    }, 0);
    // The server tracks idle cash; investment − cost basis is only the fallback
    // for a group saved before that field existed (it can't see the undeployed
    // part of past SIPs).
    const idle = Number.isFinite(Number(cashBalance)) && cashBalance !== null
        ? Math.max(0, Number(cashBalance))
        : Math.max(0, (Number(configuredInvestment) || 0) - deployedBase);

    const isSip       = mode === 'sip';
    const fromCash    = isSip ? 0 : Math.min(idle, amount);
    const splitAmount = isSip ? amount + idle : amount - fromCash;

    // A manually edited price replaces the live quote for sizing as well as for
    // the new average — the money goes in at the price actually paid.
    const ovr = priceOverrides || {};
    const allocs = holdings.map(h => ({
        symbol: h.symbol,
        price:  Number(ovr[h.symbol]) > 0 ? Number(ovr[h.symbol]) : Number(h.current_price) || 0,
        qty:    0,
        held:   Number(h.qty) || 0,
        entry:  Number(h.entry_price) || 0,
    }));

    // Pass 1 — equal-₹ split.
    const perStock = splitAmount / n;
    allocs.forEach(a => {
        if (a.price <= 0) return;
        a.qty = Math.floor(perStock / a.price);
        if (!isSip) a.qty = Math.min(a.qty, a.held);
    });

    // Pass 2 — spend the pooled remainder, one whole share at a time.
    // Pass 1 leaves under one share price per holding, so this terminates in
    // roughly sum(prices)/min(price) steps; the guard is only a runaway stop.
    let left = splitAmount - allocs.reduce((s, a) => s + a.qty * a.price, 0);
    for (let guard = 0; guard < 100000; guard++) {
        let best = null, bestScore = Infinity;
        for (const a of allocs) {
            if (a.price <= 0 || a.price > left) continue;
            if (!isSip && a.qty >= a.held) continue;      // can't sell what isn't held
            // SIP: smallest resulting position first. SWP: largest remaining first.
            const score = isSip ? (a.held + a.qty + 1) * a.price
                                : -(a.held - a.qty - 1) * a.price;
            if (score < bestScore) { best = a; bestScore = score; }
        }
        if (!best) break;
        best.qty += 1;
        left     -= best.price;
    }

    return { allocs, sipAmount: amount, idle, fromCash, deployedBase,
             splitAmount, leftover: Math.max(0, left) };
}

function _smOpenFlowModal(id, mode) {
    // Open immediately with whatever we already have, then refresh the group's
    // data (holdings, live prices, deployed value) and recompute the split so the
    // popup always reflects the current state — not a stale snapshot.
    _smFlowManual.on = true; _smFlowManual.prices = {}; _smFlowManual.raw = {};
    _smFlowShowAll = false;
    _smBuildFlowModal(id, mode);
    _smInvalidateCache(id);
    _smPrefetch(id, true);
    _smCache[id]?.signal.then(d => {
        if (!d || !d.success) return;
        if (!document.getElementById('smFlowModal')) return;   // popup closed meanwhile
        _smHoldingsData[id] = {
            holdings:             d.live_holdings || [],
            broker:               d.broker || (_smHoldingsData[id] || {}).broker || null,
            configuredInvestment: d.configured_investment || 0,
            cashBalance:          d.cash_balance,
        };
        _smRenderFlowTable(id, mode);
    });
}

function _smBuildFlowModal(id, mode) {
    document.getElementById('smFlowModal')?.remove();
    const data     = _smHoldingsData[id] || { holdings: [], broker: null };
    const holdings = data.holdings || [];
    if (!holdings.length) { window.showNotification && window.showNotification('No holdings loaded yet', 'error'); return; }

    const isSip   = mode === 'sip';
    const title   = isSip ? '＋ SIP — Add & Buy' : '－ SWP — Withdraw & Sell';
    const accent  = isSip ? 'sm-flow-sip' : 'sm-flow-swp';
    const defAmt  = isSip ? 5000 : 5000;

    const modal = document.createElement('div');
    modal.id = 'smFlowModal';
    modal.className = 'sm-gl-overlay';
    modal.innerHTML = `
<div class="sm-gl-box ${accent}">
    <div class="sm-gl-hdr">
        <span class="sm-gl-title">${title}</span>
        <button class="sm-gl-close" onclick="document.getElementById('smFlowModal').remove()">✕</button>
    </div>
    <div class="sm-gl-body">
        <div class="sm-flow-controls">
            <label class="sm-gl-field"><span>${isSip ? 'Invest amount (₹)' : 'Withdraw amount (₹)'}</span>
                <input type="number" id="flowAmount" value="${defAmt}" step="500" min="0"></label>
            <label class="sm-flow-manual" title="Record a trade you place with the broker yourself — prices become editable and no order is sent.">
                <input type="checkbox" id="flowManual" checked>
                <span>Manual — edit ${isSip ? 'buy' : 'sell'} price, no broker order</span>
            </label>
        </div>
        <div class="sm-flow-table-wrap">
            <table class="sm-flow-table">
                <thead><tr>
                    <th>Symbol</th><th>Price</th><th>Held</th>
                    <th>${isSip ? 'Buy Qty' : 'Sell Qty'}</th>
                    <th>${isSip ? 'New Qty' : 'Left'}</th>
                    <th>${isSip ? 'New Avg' : 'Value'}</th>
                </tr></thead>
                <tbody id="flowTableBody"></tbody>
            </table>
        </div>
        <div class="sm-flow-summary" id="flowSummary"></div>
        <div class="sm-gl-summary" id="flowResult" style="display:none"></div>
    </div>
    <div class="sm-gl-footer">
        <button class="sm-gl-btn sm-gl-cancel" onclick="document.getElementById('smFlowModal').remove()">Cancel</button>
        <button class="sm-gl-btn ${isSip ? 'sm-gl-confirm' : 'sm-flow-confirm-swp'}" id="flowConfirmBtn">
            ${isSip ? 'Confirm & Buy' : 'Confirm & Sell'}</button>
    </div>
</div>`;
    modal.addEventListener('click', e => { if (e.target === modal) modal.remove(); });
    document.body.appendChild(modal);


    const recompute = () => _smRenderFlowTable(id, mode);
    document.getElementById('flowAmount').addEventListener('input', recompute);
    document.getElementById('flowManual').addEventListener('change', (e) => {
        _smFlowManual.on = e.target.checked;
        if (!_smFlowManual.on) { _smFlowManual.prices = {}; _smFlowManual.raw = {}; }
        recompute();
    });
    // Delegated: the tbody is rebuilt on every recompute, so a handler bound to
    // an individual price input would not survive the first keystroke.
    document.getElementById('flowTableBody').addEventListener('input', (e) => {
        const el = e.target.closest && e.target.closest('.sm-flow-px');
        if (!el) return;
        const sym = el.dataset.sym;
        const v   = parseFloat(el.value);
        _smFlowManual.raw[sym] = el.value;
        if (v > 0) _smFlowManual.prices[sym] = v;
        else       delete _smFlowManual.prices[sym];   // blank falls back to live
        recompute();
    });
    document.getElementById('flowConfirmBtn').addEventListener('click', () => _smSubmitFlow(id, mode));
    recompute();
}

function _smRenderFlowTable(id, mode) {
    const data     = _smHoldingsData[id] || {};
    const holdings = data.holdings || [];
    const amount   = parseFloat(document.getElementById('flowAmount').value) || 0;
    const isSip    = mode === 'sip';
    const plan     = _smFlowPlan(holdings, mode, amount, data.configuredInvestment || 0,
                                 data.cashBalance,
                                 _smFlowManual.on ? _smFlowManual.prices : null);
    const allocs   = plan.allocs;
    const body     = document.getElementById('flowTableBody');
    const fmt      = v => '₹' + Number(v).toLocaleString('en-IN', { maximumFractionDigits: 0 });

    // Rebuilding the tbody drops focus, so note where the caret was in an edited
    // price cell and put it back afterwards.
    const act     = document.activeElement;
    const keepSym = act && act.classList && act.classList.contains('sm-flow-px') ? act.dataset.sym : null;
    const keepCar = keepSym ? act.selectionStart : null;

    let deployed = 0;
    allocs.forEach(a => { deployed += a.qty * a.price; });
    const traded = allocs.filter(a => a.qty > 0);
    const shown  = (_smFlowShowAll || !traded.length) ? allocs : traded;
    body.innerHTML = shown.map(a => {
        let detail;
        if (isSip) {
            const newQty = a.held + a.qty;
            const newAvg = newQty ? (a.held * a.entry + a.qty * a.price) / newQty : a.entry;
            detail = `<td>${newQty}</td><td>₹${newAvg.toFixed(2)}</td>`;
        } else {
            const left = a.held - a.qty;
            detail = `<td>${left}${left === 0 ? ' <span class="sm-flow-out">(exit)</span>' : ''}</td><td>${fmt(a.qty * a.price)}</td>`;
        }
        return `<tr>
            <td class="sm-col-sym"><strong>${a.symbol}</strong></td>
            ${_smFlowManual.on
                ? `<td class="sm-flow-px-cell"><input type="text" inputmode="decimal" class="sm-flow-px"
                       data-sym="${a.symbol}" value="${(_smFlowManual.raw[a.symbol] !== undefined
                           ? String(_smFlowManual.raw[a.symbol]) : a.price.toFixed(2)).replace(/"/g, '&quot;')}"></td>`
                : `<td>₹${a.price.toFixed(2)}</td>`}
            <td>${a.held}</td>
            <td class="${isSip ? 'sm-pos' : 'sm-neg'}"><strong>${a.qty}</strong></td>
            ${detail}
        </tr>`;
    }).join('');

    if (keepSym) {
        const el = body.querySelector(`.sm-flow-px[data-sym="${keepSym}"]`);
        if (el) { el.focus(); try { el.setSelectionRange(keepCar, keepCar); } catch (_) {} }
    }

    // "deployed" is the value moving through the market; for a SWP the payout is
    // that plus whatever came straight out of idle cash without selling anything.
    const headline = isSip ? deployed : plan.fromCash + deployed;
    const breakdown = isSip
        ? (plan.idle > 0
            ? `<span class="sm-flow-sub"> · SIP ${fmt(amount)} + idle cash ${fmt(plan.idle)} = ${fmt(plan.splitAmount)} to split</span>`
            : '')
        : (plan.fromCash > 0
            ? `<span class="sm-flow-sub"> · ${fmt(plan.fromCash)} from idle cash + ${fmt(deployed)} from sales</span>`
            : '');
    document.getElementById('flowSummary').innerHTML =
        `${isSip ? 'Total to deploy' : 'Total to withdraw'}: <strong>${fmt(headline)}</strong>` +
        breakdown +
        `<span class="sm-flow-sub"> · <a href="#" class="sm-flow-toggle" onclick="_smFlowToggleAll(event, '${id}', '${mode}')"` +
        ` title="${_smFlowShowAll ? 'Show only the stocks being ' + (isSip ? 'bought' : 'sold') : 'Show every stock in the basket'}">` +
        `${traded.length}/${holdings.length} stocks</a>` +
        (plan.leftover >= 1 ? ` · ${fmt(plan.leftover)} left over` : '') +
        `</span>`;
}

function _smFlowToggleAll(ev, id, mode) {
    ev.preventDefault();
    _smFlowShowAll = !_smFlowShowAll;
    _smRenderFlowTable(id, mode);
}

function _smSubmitFlow(id, mode) {
    const data     = _smHoldingsData[id] || {};
    const holdings = data.holdings || [];
    const amount   = parseFloat(document.getElementById('flowAmount').value) || 0;
    if (!(amount > 0)) { window.showNotification && window.showNotification('Enter a valid amount', 'error'); return; }
    const plan     = _smFlowPlan(holdings, mode, amount, data.configuredInvestment || 0,
                                 data.cashBalance,
                                 _smFlowManual.on ? _smFlowManual.prices : null);
    const allocs   = plan.allocs.filter(a => a.qty > 0);
    // A withdrawal covered entirely by idle cash sells nothing — still valid.
    if (!allocs.length && !(mode === 'swp' && plan.fromCash > 0)) {
        window.showNotification && window.showNotification('Amount too small for any share', 'error'); return;
    }

    // Use this group's stored broker automatically (no picker in the popup).
    // Manual mode records the trade only — the order is placed by hand, so no
    // broker is attached and the server never reaches for one.
    const manual = _smFlowManual.on;
    const broker = manual ? null : (data.broker || null);

    const payload = {
        mode, amount, manual,
        date: new Date().toISOString().split('T')[0],
        allocations: allocs.map(a => ({ symbol: a.symbol, qty: a.qty, price: a.price })),
    };
    if (broker && broker.instance) {
        payload.broker_instance = broker.instance;
        payload.broker_type     = broker.broker_type || '';
        payload.broker_name     = broker.broker_name || '';
    }

    const btn = document.getElementById('flowConfirmBtn');
    btn.disabled = true;
    btn.textContent = (broker && broker.instance) ? 'Placing orders…' : 'Updating…';

    fetch(`/api/algo/swing-momentum/configs/${id}/sip-swp`, {
        method:  'POST',
        headers: { 'Content-Type': 'application/json' },
        body:    JSON.stringify(payload),
    }).then(r => r.json()).then(d => {
        if (!d.success) {
            btn.disabled = false; btn.textContent = mode === 'sip' ? 'Confirm & Buy' : 'Confirm & Sell';
            window.showNotification && window.showNotification(d.error || 'Failed', 'error');
            return;
        }
        const res = document.getElementById('flowResult');
        const bs  = d.broker_summary;
        let msg = `✅ ${mode === 'sip' ? 'Bought' : 'Sold'} ₹${Math.round(d.deployed).toLocaleString('en-IN')} across stocks.`;
        if (d.manual) msg += ' Recorded at your prices — no broker order placed.';
        if (bs) msg += bs.placed ? ` ${bs.placed} order(s) on ${bs.broker}${bs.failed ? `, ${bs.failed} failed` : ''}.`
                                 : ` ⚠ ${bs.error || 'No orders placed'} (list updated).`;
        res.className = 'sm-gl-summary ' + (bs && !bs.placed ? 'sm-gl-summary-err' : 'sm-gl-summary-ok');
        res.style.display = 'block';
        res.textContent = msg;
        window.showNotification && window.showNotification(
            (mode === 'sip' ? 'SIP ' : 'SWP ') + (d.manual ? 'recorded' : 'executed'), 'success');
        setTimeout(() => { document.getElementById('smFlowModal')?.remove(); _smLiveLoadSignal(id); }, 1300);
    }).catch(() => {
        btn.disabled = false; btn.textContent = mode === 'sip' ? 'Confirm & Buy' : 'Confirm & Sell';
        window.showNotification && window.showNotification('Request failed', 'error');
    });
}

// ── Inline edit of a holding (Qty / Entry Date / Entry ₹ / Invested) ──────────

function _smEditHolding(td, id, sym, field) {
    if (td.querySelector('input')) return;   // already editing
    const h = ((_smHoldingsData[id] || {}).holdings || []).find(x => x.symbol === sym) || {};
    const cur = field === 'qty'         ? h.qty
              : field === 'entry_price' ? h.entry_price
              : field === 'entry_date'  ? h.entry_date
              : field === 'invested'    ? h.buy_value
              : '';
    const orig  = td.innerHTML;
    const input = document.createElement('input');
    input.className = 'sm-edit-input';
    if (field === 'entry_date') { input.type = 'date'; }
    else { input.type = 'number'; input.step = field === 'qty' ? '1' : '0.01'; input.min = '0'; }
    input.value = cur != null ? cur : '';
    td.innerHTML = '';
    td.appendChild(input);
    input.focus();
    if (input.select) input.select();

    let done = false;
    const finish = (save) => {
        if (done) return; done = true;
        const val = input.value;
        if (!save || val === '' || String(val) === String(cur)) { td.innerHTML = orig; return; }
        _smSaveHolding(id, sym, field, val, td, orig);
    };
    input.addEventListener('keydown', e => {
        if (e.key === 'Enter') { e.preventDefault(); finish(true); }
        else if (e.key === 'Escape') { finish(false); }
    });
    input.addEventListener('blur', () => finish(true));
}

function _smSaveHolding(id, sym, field, val, td, orig) {
    fetch(`/api/algo/swing-momentum/configs/${id}/holdings/edit`, {
        method:  'POST',
        headers: { 'Content-Type': 'application/json' },
        body:    JSON.stringify({ symbol: sym, [field]: val }),
    }).then(r => r.json()).then(d => {
        if (!d.success) {
            td.innerHTML = orig;
            window.showNotification && window.showNotification(d.error || 'Update failed', 'error');
            return;
        }
        window.showNotification && window.showNotification(`${sym} updated`, 'success');
        _smLiveLoadSignal(id);   // reload so derived values (invested, P&L) refresh
    }).catch(() => {
        td.innerHTML = orig;
        window.showNotification && window.showNotification('Request failed', 'error');
    });
}

// ── Add a stock to the holdings list ──────────────────────────────────────────
// Two ways in, matching the rebalance: record a buy already made at the broker,
// or tick "place the order" and let the group's broker do it. Recording is the
// default — a real order is never sent unless it is asked for explicitly.

function _smOpenAddStock(id) {
    const data   = _smHoldingsData[id] || { holdings: [], broker: null };
    const held   = new Set((data.holdings || []).map(h => h.symbol));
    const cands  = (data.buyCandidates || []).filter(c => !held.has(c.symbol));
    const broker = data.broker || null;
    const cash   = Number(data.cashBalance) || 0;
    const today  = new Date().toISOString().slice(0, 10);

    document.getElementById('smAddStockModal')?.remove();
    const modal = document.createElement('div');
    modal.id = 'smAddStockModal';
    modal.className = 'sm-gl-overlay';
    modal.innerHTML = `
<div class="sm-gl-box sm-gl-narrow sm-flow-sip">
    <div class="sm-gl-hdr">
        <span class="sm-gl-title">＋ Add Stock</span>
        <button class="sm-gl-close" onclick="document.getElementById('smAddStockModal').remove()">✕</button>
    </div>
    <div class="sm-gl-body">
        <div class="sm-flow-controls">
            <label class="sm-gl-field sm-gl-field-wide"><span>Symbol</span>
                <input id="asSym" list="asSymList" placeholder="e.g. JINDALSAW" autocomplete="off">
                <datalist id="asSymList">
                    ${cands.map(c => `<option value="${DataGrid.escape(c.symbol)}">#${c.current_rank} · ₹${Number(c.price).toFixed(2)}</option>`).join('')}
                </datalist></label>
            <label class="sm-gl-field"><span>Quantity</span>
                <input type="number" id="asQty" value="1" min="1" step="1"></label>
            <label class="sm-gl-field"><span>Entry price (₹)</span>
                <input type="number" id="asPx" min="0" step="0.05" placeholder="live price"></label>
            <label class="sm-gl-field"><span>Entry date</span>
                <input type="date" id="asDate" value="${today}"></label>
        </div>
        ${cands.length ? `<div class="sm-rb-hint">Top ranked and not held yet:
            ${cands.slice(0, 6).map(c => `<button class="sm-as-chip" onclick="_smAddStockPick('${DataGrid.escape(c.symbol)}', ${Number(c.price) || 0})">${DataGrid.escape(c.symbol)} <span>#${c.current_rank}</span></button>`).join('')}
        </div>` : ''}
        <label class="sm-as-order ${broker && broker.instance ? '' : 'sm-as-order-off'}">
            <input type="checkbox" id="asPlace" ${broker && broker.instance ? '' : 'disabled'}>
            <span>${broker && broker.instance
                ? `Place a real BUY order at <strong>${DataGrid.escape(broker.broker_name || broker.broker_type)}</strong>`
                : 'No broker set for this group — records only'}</span>
        </label>
        <div class="sm-so-est" id="asEst"></div>
        <div class="sm-gl-summary" id="asResult" style="display:none"></div>
    </div>
    <div class="sm-gl-footer">
        <button class="sm-gl-btn sm-gl-cancel" onclick="document.getElementById('smAddStockModal').remove()">Cancel</button>
        <button class="sm-gl-btn sm-gl-confirm" id="asConfirmBtn">Add to Holdings</button>
    </div>
</div>`;
    modal.addEventListener('click', e => { if (e.target === modal) modal.remove(); });
    document.body.appendChild(modal);

    const est = () => {
        const q  = parseInt(document.getElementById('asQty').value) || 0;
        const px = Number(document.getElementById('asPx').value) || 0;
        const val = q * px;
        document.getElementById('asEst').innerHTML = px
            ? `Cost: <strong>${_smRbFmt(val)}</strong> · idle cash after: <strong>${_smRbFmt(Math.max(0, cash - val))}</strong>`
              + (val > cash ? ' <span class="sm-as-warn">— more than the group has idle</span>' : '')
            : 'Leave the price blank to use the live price.';
    };
    ['asQty', 'asPx'].forEach(f => document.getElementById(f).addEventListener('input', est));
    document.getElementById('asSym').addEventListener('input', () => {
        const c = cands.find(x => x.symbol === document.getElementById('asSym').value.trim().toUpperCase());
        if (c && !document.getElementById('asPx').value) document.getElementById('asPx').value = Number(c.price).toFixed(2);
        est();
    });
    document.getElementById('asConfirmBtn').onclick = () => _smSubmitAddStock(id);
    est();
}

function _smAddStockPick(sym, price) {
    document.getElementById('asSym').value = sym;
    const px = document.getElementById('asPx');
    if (price) px.value = Number(price).toFixed(2);
    px.dispatchEvent(new Event('input'));
}

function _smSubmitAddStock(id) {
    const symbol = (document.getElementById('asSym').value || '').trim().toUpperCase();
    const qty    = parseInt(document.getElementById('asQty').value) || 0;
    const price  = Number(document.getElementById('asPx').value) || 0;
    const place  = document.getElementById('asPlace').checked;
    if (!symbol) { window.showNotification && window.showNotification('Enter a symbol', 'error'); return; }
    if (!(qty > 0)) { window.showNotification && window.showNotification('Enter a quantity', 'error'); return; }

    const btn = document.getElementById('asConfirmBtn');
    btn.disabled = true;
    btn.textContent = place ? 'Buying — waiting for the fill…' : 'Adding…';
    fetch(`/api/algo/swing-momentum/configs/${id}/holdings/add`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ symbol, qty, place_order: place,
                               entry_price: price || undefined,
                               entry_date: document.getElementById('asDate').value || undefined }),
    }).then(r => r.json()).then(d => {
        if (!d.success) {
            btn.disabled = false; btn.textContent = 'Add to Holdings';
            window.showNotification && window.showNotification(d.error || 'Failed', 'error');
            return;
        }
        const res = document.getElementById('asResult');
        res.className = 'sm-gl-summary ' + (d.warning ? 'sm-gl-summary-err' : 'sm-gl-summary-ok');
        res.style.display = 'block';
        res.textContent = `✅ ${d.entry.symbol} ×${d.entry.qty} @ ₹${Number(d.entry.entry_price).toFixed(2)}`
            + ` · ${_smRbFmt(d.deployed)} deployed · idle cash ${_smRbFmt(d.cash)}.`
            + (d.warning ? ` ⚠ ${d.warning}` : '');
        window.showNotification && window.showNotification(`${symbol} added`, 'success');
        // A provisional entry price is the one thing worth reading before the
        // modal disappears, so that case stays open.
        if (d.warning) { btn.textContent = 'Done'; _smLiveLoadSignal(id); return; }
        setTimeout(() => { document.getElementById('smAddStockModal')?.remove(); _smLiveLoadSignal(id); }, 1400);
    }).catch(() => {
        btn.disabled = false; btn.textContent = 'Add to Holdings';
        window.showNotification && window.showNotification('Request failed', 'error');
    });
}

// ── Per-stock manual Buy/Sell (three-dot row menu) ────────────────────────────

function _smRowMenu(ev, id, sym) {
    ev.stopPropagation();
    document.getElementById('sm-row-menu')?.remove();
    const r = ev.currentTarget.getBoundingClientRect();
    const menu = document.createElement('div');
    menu.id = 'sm-row-menu';
    menu.className = 'sm-row-menu';
    menu.innerHTML = `
        <button class="sm-row-menu-item sm-rm-buy"  onclick="_smOpenStockOrder('${id}','${sym}','BUY')">▲ Buy</button>
        <button class="sm-row-menu-item sm-rm-sell" onclick="_smOpenStockOrder('${id}','${sym}','SELL')">▼ Sell</button>`;
    menu.style.top  = (r.bottom + window.scrollY + 4) + 'px';
    menu.style.left = (r.right  + window.scrollX - 124) + 'px';
    document.body.appendChild(menu);
    setTimeout(() => document.addEventListener('click', _smCloseRowMenu), 0);
}

function _smCloseRowMenu(e) {
    const menu = document.getElementById('sm-row-menu');
    if (menu && !menu.contains(e.target)) {
        menu.remove();
        document.removeEventListener('click', _smCloseRowMenu);
    }
}

function _smOpenStockOrder(id, sym, side) {
    document.getElementById('sm-row-menu')?.remove();
    document.removeEventListener('click', _smCloseRowMenu);
    const data = _smHoldingsData[id] || { holdings: [], broker: null };
    const h    = (data.holdings || []).find(x => x.symbol === sym);
    if (!h) { window.showNotification && window.showNotification('Holding not found', 'error'); return; }

    const isBuy  = side === 'BUY';
    const price  = Number(h.current_price) || 0;
    const held   = Number(h.qty) || 0;
    const defQty = isBuy ? 1 : held;
    const accent = isBuy ? 'sm-flow-sip' : 'sm-flow-swp';

    document.getElementById('smStockOrderModal')?.remove();
    const modal = document.createElement('div');
    modal.id = 'smStockOrderModal';
    modal.className = 'sm-gl-overlay';
    modal.innerHTML = `
<div class="sm-gl-box sm-gl-narrow ${accent}">
    <div class="sm-gl-hdr">
        <span class="sm-gl-title">${isBuy ? '▲ Buy' : '▼ Sell'} &mdash; ${sym}</span>
        <button class="sm-gl-close" onclick="document.getElementById('smStockOrderModal').remove()">✕</button>
    </div>
    <div class="sm-gl-body">
        <div class="sm-so-meta">
            <span>Price <strong>₹${price.toFixed(2)}</strong></span>
            <span>Held <strong>${held}</strong></span>
        </div>
        <div class="sm-flow-controls">
            <label class="sm-gl-field"><span>${isBuy ? 'Buy quantity' : 'Sell quantity'}</span>
                <input type="number" id="soQty" value="${defQty}" step="1" min="1" ${isBuy ? '' : `max="${held}"`}></label>
        </div>
        <div class="sm-so-est" id="soEst"></div>
        <div class="sm-gl-summary" id="soResult" style="display:none"></div>
    </div>
    <div class="sm-gl-footer">
        <button class="sm-gl-btn sm-gl-cancel" onclick="document.getElementById('smStockOrderModal').remove()">Cancel</button>
        <button class="sm-gl-btn ${isBuy ? 'sm-gl-confirm' : 'sm-flow-confirm-swp'}" id="soConfirmBtn">
            ${isBuy ? 'Confirm & Buy' : 'Confirm & Sell'}</button>
    </div>
</div>`;
    modal.addEventListener('click', e => { if (e.target === modal) modal.remove(); });
    document.body.appendChild(modal);

    const est = () => {
        const q = parseInt(document.getElementById('soQty').value) || 0;
        document.getElementById('soEst').innerHTML =
            `Order value: <strong>₹${(q * price).toLocaleString('en-IN', { maximumFractionDigits: 0 })}</strong>` +
            (isBuy ? '' : ` · ${Math.max(0, held - q)} left${held - q <= 0 ? ' (exit)' : ''}`);
    };
    document.getElementById('soQty').addEventListener('input', est);
    document.getElementById('soConfirmBtn').addEventListener('click', () => _smSubmitStockOrder(id, sym, side, price));
    est();
}

function _smSubmitStockOrder(id, sym, side, price) {
    const isBuy = side === 'BUY';
    const data  = _smHoldingsData[id] || {};
    const h     = (data.holdings || []).find(x => x.symbol === sym) || {};
    const held  = Number(h.qty) || 0;
    let qty = parseInt(document.getElementById('soQty').value) || 0;
    if (!(qty > 0)) { window.showNotification && window.showNotification('Enter a valid quantity', 'error'); return; }
    if (!isBuy && qty > held) qty = held;

    // Use this group's stored broker automatically (no picker in the popup).
    const broker = data.broker || null;

    const payload = {
        mode: isBuy ? 'sip' : 'swp',
        amount: qty * (Number(price) || 0),
        note: `Manual ${side} ${sym}`,
        allocations: [{ symbol: sym, qty }],
    };
    if (broker && broker.instance) {
        payload.broker_instance = broker.instance;
        payload.broker_type     = broker.broker_type || '';
        payload.broker_name     = broker.broker_name || '';
    }

    const btn = document.getElementById('soConfirmBtn');
    btn.disabled = true;
    btn.textContent = (broker && broker.instance) ? 'Placing order…' : 'Updating…';

    fetch(`/api/algo/swing-momentum/configs/${id}/sip-swp`, {
        method:  'POST',
        headers: { 'Content-Type': 'application/json' },
        body:    JSON.stringify(payload),
    }).then(r => r.json()).then(d => {
        if (!d.success) {
            btn.disabled = false; btn.textContent = isBuy ? 'Confirm & Buy' : 'Confirm & Sell';
            window.showNotification && window.showNotification(d.error || 'Failed', 'error');
            return;
        }
        const res = document.getElementById('soResult');
        const bs  = d.broker_summary;
        let msg = `✅ ${isBuy ? 'Bought' : 'Sold'} ${qty} ${sym}.`;
        if (bs) msg += bs.placed ? ` Order placed on ${bs.broker}.`
                                 : ` ⚠ ${bs.error || 'No order placed'} (list updated).`;
        res.className = 'sm-gl-summary ' + (bs && !bs.placed ? 'sm-gl-summary-err' : 'sm-gl-summary-ok');
        res.style.display = 'block';
        res.textContent = msg;
        window.showNotification && window.showNotification(`${side} executed`, 'success');
        setTimeout(() => { document.getElementById('smStockOrderModal')?.remove(); _smLiveLoadSignal(id); }, 1300);
    }).catch(() => {
        btn.disabled = false; btn.textContent = isBuy ? 'Confirm & Buy' : 'Confirm & Sell';
        window.showNotification && window.showNotification('Request failed', 'error');
    });
}

// ── Place Orders to broker (Live Algo screen) ─────────────────────────────────

function _smOpenPlaceOrders(id) {
    const data     = _smHoldingsData[id] || { holdings: [], broker: null };
    const holdings = data.holdings || [];
    if (!holdings.length) { window.showNotification && window.showNotification('No holdings to place', 'error'); return; }

    const pending = holdings.filter(h => !h.ordered);
    const already = holdings.length - pending.length;

    const cfgBroker   = data.broker || null;
    const brokerLabel = cfgBroker
        ? `${cfgBroker.broker_name || cfgBroker.broker_type} (${(cfgBroker.broker_type || '').toUpperCase()})`
        : '⚠ No broker set for this group — assign one at Go Live';

    document.getElementById('smPlaceModal')?.remove();
    const modal = document.createElement('div');
    modal.id = 'smPlaceModal';
    modal.className = 'sm-gl-overlay';
    modal.innerHTML = `
<div class="sm-gl-box sm-flow-sip">
    <div class="sm-gl-hdr">
        <span class="sm-gl-title">🛒 Place Orders — Broker</span>
        <button class="sm-gl-close" onclick="document.getElementById('smPlaceModal').remove()">✕</button>
    </div>
    <div class="sm-gl-body">
        <div class="sm-po-broker"><span>Broker</span><strong>${brokerLabel}</strong></div>
        <div class="sm-flow-table-wrap">
            <table class="sm-flow-table">
                <thead><tr><th>Symbol</th><th>Order Qty</th><th>Price</th><th>Order Value</th><th>Status</th></tr></thead>
                <tbody id="poTableBody"></tbody>
            </table>
        </div>
        <div class="sm-flow-summary" id="poSummary"></div>
        <label class="sm-po-force" style="display:${already ? 'flex' : 'none'}">
            <input type="checkbox" id="poForce"> Re-place the ${already} holding(s) that already have orders
        </label>
        <div class="sm-gl-summary" id="poResult" style="display:none"></div>
    </div>
    <div class="sm-gl-footer">
        <button class="sm-gl-btn sm-gl-cancel" onclick="document.getElementById('smPlaceModal').remove()">Cancel</button>
        <button class="sm-gl-btn sm-gl-confirm" id="poConfirmBtn">Confirm & Place Orders</button>
    </div>
</div>`;
    modal.addEventListener('click', e => { if (e.target === modal) modal.remove(); });
    document.body.appendChild(modal);

    const fmt = v => '₹' + Number(v).toLocaleString('en-IN', { maximumFractionDigits: 0 });
    const renderTable = () => {
        const force = document.getElementById('poForce')?.checked;
        const rows  = force ? holdings : pending;
        let total = 0;
        document.getElementById('poTableBody').innerHTML = holdings.map(h => {
            const willPlace = force || !h.ordered;
            if (willPlace) total += (Number(h.qty) || 0) * (Number(h.current_price) || 0);
            const status = h.ordered
                ? `<span class="sm-po-badge sm-po-done">${h.order_status || 'placed'}</span>`
                : (willPlace ? '<span class="sm-po-badge sm-po-new">will place</span>' : '');
            return `<tr class="${willPlace ? '' : 'sm-po-skip'}">
                <td class="sm-col-sym"><strong>${h.symbol}</strong></td>
                <td><strong>${h.qty}</strong></td>
                <td>₹${Number(h.current_price).toFixed(2)}</td>
                <td>${fmt((Number(h.qty) || 0) * (Number(h.current_price) || 0))}</td>
                <td>${status}</td>
            </tr>`;
        }).join('');
        const count = (force ? holdings : pending).length;
        document.getElementById('poSummary').innerHTML =
            `Placing <strong>${count}</strong> CNC MARKET order(s) · est. <strong>${fmt(total)}</strong>` +
            (already && !force ? ` · <span class="sm-flow-sub">${already} already placed (skipped)</span>` : '');
    };

    document.getElementById('poForce')?.addEventListener('change', renderTable);
    document.getElementById('poConfirmBtn').addEventListener('click', () => _smSubmitPlaceOrders(id));
    renderTable();
}

function _smSubmitPlaceOrders(id) {
    // Use this group's stored broker automatically (no picker in the popup).
    const broker = (_smHoldingsData[id] || {}).broker || null;
    if (!broker || !broker.instance) {
        window.showNotification && window.showNotification('No broker set for this group. Assign one at Go Live.', 'error');
        return;
    }

    const payload = {
        broker_instance: broker.instance,
        broker_type:     broker.broker_type || '',
        broker_name:     broker.broker_name || '',
        force:           !!document.getElementById('poForce')?.checked,
    };

    const btn = document.getElementById('poConfirmBtn');
    btn.disabled = true;
    btn.textContent = 'Placing orders…';

    fetch(`/api/algo/swing-momentum/configs/${id}/place-orders`, {
        method:  'POST',
        headers: { 'Content-Type': 'application/json' },
        body:    JSON.stringify(payload),
    }).then(r => r.json()).then(d => {
        if (!d.success) {
            btn.disabled = false; btn.textContent = 'Confirm & Place Orders';
            window.showNotification && window.showNotification(d.error || 'Failed', 'error');
            return;
        }
        const res = document.getElementById('poResult');
        const bs  = d.broker_summary || {};
        const ok  = bs.placed > 0;
        res.className = 'sm-gl-summary ' + (ok ? 'sm-gl-summary-ok' : 'sm-gl-summary-err');
        res.style.display = 'block';
        res.textContent = ok
            ? `✅ Placed ${bs.placed} order(s) on ${bs.broker || 'broker'}` +
              (bs.failed ? ` · ⚠ ${bs.failed} failed` : '') + '. Entry prices updated from fills.'
            : `⚠ ${bs.error || 'No orders placed'}`;
        window.showNotification && window.showNotification(ok ? 'Orders placed' : 'Placement failed', ok ? 'success' : 'error');
        setTimeout(() => { document.getElementById('smPlaceModal')?.remove(); _smLiveLoadSignal(id); }, 1600);
    }).catch(() => {
        btn.disabled = false; btn.textContent = 'Confirm & Place Orders';
        window.showNotification && window.showNotification('Request failed', 'error');
    });
}

// ── Shared: rebalance preview section ─────────────────────────────────────────

function _smRebalPreviewHtml(d, id) {
    const sellList = d.sell_preview || [];
    const buyList  = d.buy_preview  || [];
    const unranked = d.unranked_holdings || [];

    const statusCls  = d.rebalance_needed ? 'sm-rebal-status-due' : 'sm-rebal-status-ok';
    const statusTxt  = d.rebalance_needed
        ? `${sellList.length} sell · ${buyList.length} buy`
        : 'No changes expected';

    const sellHtml = sellList.length
        ? sellList.map(s => {
            const sc = s.score != null ? (s.score >= 0 ? '+' : '') + Number(s.score).toFixed(1) + '%' : '—';
            return `<div class="sm-rebal-row sm-rebal-row-sell">
                <span class="sm-rebal-row-arrow">↓</span>
                <span class="sm-rebal-row-sym">${s.symbol}</span>
                <span class="sm-rank-pill sm-rank-pill-sell">${s.current_rank}</span>
                <span class="sm-rebal-row-score sm-neg">${sc}</span>
                <span class="sm-rebal-row-detail">${s.qty} shares</span>
            </div>`;
          }).join('')
        : '<div class="sm-no-action">Nothing to sell</div>';

    const buyHtml = buyList.length
        ? buyList.map(b => {
            const sc = b.score != null ? (b.score >= 0 ? '+' : '') + Number(b.score).toFixed(1) + '%' : '—';
            return `<div class="sm-rebal-row sm-rebal-row-buy">
                <span class="sm-rebal-row-arrow">↑</span>
                <span class="sm-rebal-row-sym">${b.symbol}</span>
                <span class="sm-rank-pill sm-rank-pill-buy">${b.current_rank}</span>
                <span class="sm-rebal-row-score sm-pos">${sc}</span>
                <span class="sm-rebal-row-detail">₹${Number(b.price).toFixed(0)}</span>
            </div>`;
          }).join('')
        : '<div class="sm-no-action">No new entries</div>';

    const unrankedHtml = unranked.length
        ? `<div class="sm-rebal-warning" title="A missing rank is unknown momentum, not bad momentum — these are excluded from the sell list instead of being treated as last-ranked.">
             ⚠ Not ranked today: ${unranked.join(', ')} — held, but excluded from the sell list.
           </div>`
        : '';

    return `
<div class="sm-rebal-section">
    ${unrankedHtml}
    <div class="sm-rebal-header">
        <div class="sm-rebal-header-left">
            <span class="sm-rebal-header-title">Next Rebalance Preview</span>
            <span class="sm-rebal-header-date">${d.next_rebalance || '—'}</span>
        </div>
        <div class="sm-rebal-header-right">
            <span class="sm-rebal-status ${statusCls}">${statusTxt}</span>
            ${d.rebalance_needed && id ? `
            <button class="ag-btn ag-btn-enter sm-rebal-exec-btn" onclick="_smOpenRebalance('${id}')">
                ⚖ Rebalance
            </button>` : ''}
        </div>
    </div>
    <div class="sm-rebal-grid">
        <div class="sm-rebal-col sm-rebal-col-sell">
            <div class="sm-rebal-col-hdr sm-sell-hdr">
                <span class="sm-rebal-col-icon">↓</span> SELL
                ${sellList.length ? `<span class="sm-rebal-col-count">${sellList.length}</span>` : ''}
            </div>
            <div class="sm-action-list">${sellHtml}</div>
        </div>
        <div class="sm-rebal-col sm-rebal-col-buy">
            <div class="sm-rebal-col-hdr sm-buy-hdr">
                <span class="sm-rebal-col-icon">↑</span> BUY
                ${buyList.length ? `<span class="sm-rebal-col-count">${buyList.length}</span>` : ''}
            </div>
            <div class="sm-action-list">${buyHtml}</div>
        </div>
    </div>
</div>`;
}


// Two ways to rebalance, deliberately kept side by side:
//   auto   — the server places the SELLs, waits for them to fill, then BUYs.
//   manual — nothing is placed. The user has already traded in their broker's
//            app and types the qty and price that actually executed; only the
//            JSON is updated. The bookkeeping is identical either way.
let _smRbPlan = null;    // { id, sells, buys, broker } for the open modal
let _smRbMode = 'auto';

const _smRbFmt = v => '₹' + Number(v || 0).toLocaleString('en-IN', { maximumFractionDigits: 0 });

function _smOpenRebalance(id) {
    document.getElementById('smRebalModal')?.remove();
    _smRbPlan = null; _smRbMode = 'auto';
    const modal = document.createElement('div');
    modal.id = 'smRebalModal';
    modal.className = 'sm-gl-overlay';
    modal.innerHTML = `
<div class="sm-gl-box">
    <div class="sm-gl-hdr">
        <span class="sm-gl-title">⚖ Rebalance — Review</span>
        <button class="sm-gl-close" onclick="document.getElementById('smRebalModal').remove()">✕</button>
    </div>
    <div class="sm-gl-body">
        <div class="sm-rb-modes" id="rbModes" style="display:none">
            <button class="sm-rb-mode-btn active" id="rbModeAuto" onclick="_smRbSetMode('auto')">⚡ Auto — place orders</button>
            <button class="sm-rb-mode-btn" id="rbModeManual" onclick="_smRbSetMode('manual')">✍ Manual — already executed</button>
        </div>
        <div id="rbBody" class="sm-signal-loading" style="padding:16px 0">Computing rebalance…</div>
        <div class="sm-gl-summary" id="rbResult" style="display:none"></div>
    </div>
    <div class="sm-gl-footer">
        <button class="sm-gl-btn sm-gl-cancel" onclick="document.getElementById('smRebalModal').remove()">Cancel</button>
        <button class="sm-gl-btn sm-gl-confirm" id="rbConfirmBtn" disabled>Confirm &amp; Place Orders</button>
    </div>
</div>`;
    modal.addEventListener('click', e => { if (e.target === modal) modal.remove(); });
    document.body.appendChild(modal);

    fetch(`/api/algo/swing-momentum/configs/${id}/rebalance/preview`)
        .then(r => r.json()).then(d => {
            const body = document.getElementById('rbBody');
            if (!d.success) { body.innerHTML = `<div class="ag-empty">⚠ ${d.error || 'Failed'}</div>`; return; }
            const sells = d.sells || [];
            if (!sells.length) {
                body.innerHTML = `<div class="ag-empty">No holdings past exit rank — nothing to rebalance.</div>
                    <div class="sm-rb-hint" style="text-align:center">Record that this month was checked, with today's ranking, so the history shows it.</div>
                    <div style="text-align:center;margin-top:8px">
                        <button class="ag-btn ag-btn-preview" id="rbCheckBtn" onclick="_smRecordRebalCheck('${id}')">✓ Record check — no change</button>
                    </div>`;
                return;
            }
            _smRbPlan = { id, sells, buys: d.buys || [], broker: d.broker };
            document.getElementById('rbModes').style.display = 'flex';
            _smRbSetMode('auto');
        })
        .catch(() => { document.getElementById('rbBody').innerHTML = '<div class="ag-empty">Request failed</div>'; });
}

function _smRbSetMode(mode) {
    if (!_smRbPlan) return;
    _smRbMode = mode;
    document.getElementById('rbModeAuto').classList.toggle('active', mode === 'auto');
    document.getElementById('rbModeManual').classList.toggle('active', mode === 'manual');
    const res = document.getElementById('rbResult');
    if (res) { res.style.display = 'none'; res.innerHTML = ''; }
    (mode === 'manual' ? _smRbRenderManual : _smRbRenderAuto)();
}

function _smRbRenderAuto() {
    const { id, sells, buys, broker } = _smRbPlan;
    const proceeds = sells.reduce((t, s) => t + s.value, 0);
    const deploy   = buys.reduce((t, b) => t + b.value, 0);
    const row = r => `<tr>
        <td class="sm-col-sym"><strong>${r.symbol}</strong></td>
        <td>${r.qty}</td><td>₹${Number(r.price).toFixed(2)}</td>
        <td>${_smRbFmt(r.value)}</td><td>#${r.current_rank ?? '—'}</td></tr>`;
    const buyRows = buys.length ? buys.map(row).join('')
        : '<tr><td colspan="5" style="text-align:center;color:var(--ag-text-3)">No replacements</td></tr>';

    document.getElementById('rbBody').innerHTML = `
        <div class="sm-rb-tag sm-rb-tag-sell">↓ SELL ${sells.length} — proceeds ${_smRbFmt(proceeds)}</div>
        <div class="sm-flow-table-wrap" style="margin-bottom:10px">
            <table class="sm-flow-table"><thead><tr>
                <th>Symbol</th><th>Qty</th><th>Price</th><th>Value</th><th>Rank</th>
            </tr></thead><tbody>${sells.map(row).join('')}</tbody></table>
        </div>
        <div class="sm-rb-tag sm-rb-tag-buy">↑ BUY ${buys.length} — deploy ${_smRbFmt(deploy)}</div>
        <div class="sm-flow-table-wrap">
            <table class="sm-flow-table"><thead><tr>
                <th>Symbol</th><th>Qty</th><th>Price</th><th>Value</th><th>Rank</th>
            </tr></thead><tbody>${buyRows}</tbody></table>
        </div>
        <div class="sm-rb-hint">The sells go out first; the buys follow only once they have filled.</div>
        <div class="sm-flow-summary">
            Broker: <strong>${broker ? (broker.broker_name || broker.broker_type) : '⚠ none set'}</strong>
        </div>`;

    const btn = document.getElementById('rbConfirmBtn');
    btn.textContent = 'Confirm & Place Orders';
    if (broker && broker.instance) { btn.disabled = false; btn.title = ''; }
    else { btn.disabled = true; btn.title = 'Assign a broker via Place Orders first'; }
    btn.onclick = () => _smSubmitRebalance(id);
}

function _smRbRenderManual() {
    const { id, sells, buys } = _smRbPlan;
    const today = new Date().toISOString().slice(0, 10);
    // Qty and price are pre-filled from the plan but every one of them is meant
    // to be overwritten with what the broker actually gave. A row left at qty 0
    // is simply not recorded.
    const row = r => `<tr data-sym="${r.symbol}">
        <td class="sm-col-sym"><strong>${r.symbol}</strong></td>
        <td><input type="number" class="sm-rb-in rb-qty" value="${r.qty}" min="0" step="1" oninput="_smRbRecalc()"></td>
        <td><input type="number" class="sm-rb-in rb-px" value="${Number(r.price).toFixed(2)}" min="0" step="0.05" oninput="_smRbRecalc()"></td>
        <td class="rb-val">${_smRbFmt(r.value)}</td></tr>`;
    const head = `<thead><tr><th>Symbol</th><th>Qty</th><th>Price</th><th>Value</th></tr></thead>`;
    const buyRows = buys.length ? buys.map(row).join('')
        : '<tr><td colspan="4" style="text-align:center;color:var(--ag-text-3)">No replacements</td></tr>';

    document.getElementById('rbBody').innerHTML = `
        <div class="sm-rb-hint">No orders are placed. Enter the exit and entry prices you actually
            got at the broker — only the group's holdings, cash and history are updated.</div>
        <div class="sm-rb-tag sm-rb-tag-sell" id="rbSellTag">↓ SOLD — proceeds —</div>
        <div class="sm-flow-table-wrap" style="margin-bottom:10px">
            <table class="sm-flow-table">${head}<tbody id="rbSellBody">${sells.map(row).join('')}</tbody></table>
        </div>
        <div class="sm-rb-tag sm-rb-tag-buy" id="rbBuyTag">↑ BOUGHT — deployed —</div>
        <div class="sm-flow-table-wrap">
            <table class="sm-flow-table">${head}<tbody id="rbBuyBody">${buyRows}</tbody></table>
        </div>
        <label class="sm-gl-field" style="margin-top:10px;max-width:170px">
            <span>Trade date</span>
            <input type="date" id="rbDate" value="${today}">
        </label>
        <div class="sm-flow-summary" id="rbNet"></div>`;

    const btn = document.getElementById('rbConfirmBtn');
    btn.textContent = 'Confirm & Update Records';
    btn.disabled = false; btn.title = '';   // manual needs no broker connection
    btn.onclick = () => _smSubmitRebalanceManual(id);
    _smRbRecalc();
}

function _smRbReadRows(tbodyId) {
    return [...document.querySelectorAll(`#${tbodyId} tr[data-sym]`)].map(tr => ({
        symbol: tr.dataset.sym,
        qty:    Number(tr.querySelector('.rb-qty')?.value || 0),
        price:  Number(tr.querySelector('.rb-px')?.value || 0),
        row:    tr,
    }));
}

function _smRbRecalc() {
    const tot = id => _smRbReadRows(id).reduce((t, r) => {
        const v = r.qty * r.price;
        r.row.querySelector('.rb-val').textContent = _smRbFmt(v);
        return t + v;
    }, 0);
    const sold   = _smRbReadRows('rbSellBody').filter(r => r.qty > 0).length;
    const bought = _smRbReadRows('rbBuyBody').filter(r => r.qty > 0).length;
    const proceeds = tot('rbSellBody'), deployed = tot('rbBuyBody');
    document.getElementById('rbSellTag').textContent = `↓ SOLD ${sold} — proceeds ${_smRbFmt(proceeds)}`;
    document.getElementById('rbBuyTag').textContent  = `↑ BOUGHT ${bought} — deployed ${_smRbFmt(deployed)}`;
    const net = proceeds - deployed;
    document.getElementById('rbNet').textContent =
        `Left over to cash: ${_smRbFmt(net)}` + (net < 0 ? ' (deployed more than the sale released)' : '');
}

function _smSubmitRebalance(id) {
    const btn = document.getElementById('rbConfirmBtn');
    // The sells go out first and the request only returns once they have filled,
    // so this can sit for up to ~90s before the buys are even placed.
    btn.disabled = true; btn.textContent = 'Selling — waiting for fills…';
    fetch(`/api/algo/swing-momentum/configs/${id}/rebalance`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}',
    }).then(r => r.json()).then(d => {
        if (!d.success) {
            btn.disabled = false; btn.textContent = 'Confirm & Place Orders';
            window.showNotification && window.showNotification(d.error || 'Failed', 'error');
            return;
        }
        const s = d.summary || {};
        _smRbShowResult(id, btn,
            `✅ Sold ${s.sold || 0}, bought ${s.bought || 0}`
            + (s.failed ? ` · ⚠ ${s.failed} failed` : '') + '. Holdings updated.',
            s.errors || [], 'Rebalance executed');
    }).catch(() => {
        btn.disabled = false; btn.textContent = 'Confirm & Place Orders';
        window.showNotification && window.showNotification('Request failed', 'error');
    });
}

function _smSubmitRebalanceManual(id) {
    // The rank each row had in the preview goes along, so the exit is recorded
    // with why it was sold (rank past the exit rank) and the buy with its rank.
    const rankOf = {};
    (_smRbPlan?.sells || []).concat(_smRbPlan?.buys || []).forEach(r => { rankOf[r.symbol] = r.current_rank; });
    const strip = r => ({ symbol: r.symbol, qty: r.qty, price: r.price, rank: rankOf[r.symbol] ?? null });
    const sells = _smRbReadRows('rbSellBody').filter(r => r.qty > 0 && r.price > 0).map(strip);
    const buys  = _smRbReadRows('rbBuyBody').filter(r => r.qty > 0 && r.price > 0).map(strip);
    if (!sells.length && !buys.length) {
        window.showNotification && window.showNotification('Enter a qty and price for at least one row', 'error');
        return;
    }
    const btn = document.getElementById('rbConfirmBtn');
    btn.disabled = true; btn.textContent = 'Updating records…';
    fetch(`/api/algo/swing-momentum/configs/${id}/rebalance/manual`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ sells, buys, date: document.getElementById('rbDate')?.value || undefined }),
    }).then(r => r.json()).then(d => {
        if (!d.success) {
            btn.disabled = false; btn.textContent = 'Confirm & Update Records';
            window.showNotification && window.showNotification(d.error || 'Failed', 'error');
            return;
        }
        const s = d.summary || {};
        _smRbShowResult(id, btn,
            `✅ Recorded: sold ${s.sold || 0}, bought ${s.bought || 0}`
            + ` · proceeds ${_smRbFmt(d.proceeds)}, deployed ${_smRbFmt(d.deployed)}`
            + ` · cash ${_smRbFmt(d.cash)}. No orders were placed.`,
            [], 'Rebalance recorded');
    }).catch(() => {
        btn.disabled = false; btn.textContent = 'Confirm & Update Records';
        window.showNotification && window.showNotification('Request failed', 'error');
    });
}

function _smRecordRebalCheck(id) {
    const btn = document.getElementById('rbCheckBtn');
    if (btn) { btn.disabled = true; btn.textContent = 'Recording…'; }
    fetch(`/api/algo/swing-momentum/configs/${id}/rebalance/manual`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ no_change: true }),
    }).then(r => r.json()).then(d => {
        if (!d.success) {
            if (btn) { btn.disabled = false; btn.textContent = '✓ Record check — no change'; }
            window.showNotification && window.showNotification(d.error || 'Failed', 'error');
            return;
        }
        window.showNotification && window.showNotification('Rebalance check recorded', 'success');
        document.getElementById('smRebalModal')?.remove();
        _smLiveLoadSignal(id);
    }).catch(() => {
        if (btn) { btn.disabled = false; btn.textContent = '✓ Record check — no change'; }
        window.showNotification && window.showNotification('Request failed', 'error');
    });
}

// ── Rebalance history: every reshuffle with the ranking it was made on ───────
// A summary strip, then one card per rebalance: what was sold (rank at exit,
// realized P&L) beside what replaced it (entry price, how it is doing now).
// Log lines from before ranks were saved carry no sold/bought lists, so those
// are rebuilt from the exit history (exit_date = the rebalance date) and from
// holdings / exits whose entry_date is that date.
function _smShowRebalHistory(id) {
    document.getElementById('smRebalHistModal')?.remove();
    const modal = document.createElement('div');
    modal.id = 'smRebalHistModal';
    modal.className = 'sm-gl-overlay';
    modal.innerHTML = `
<div class="sm-gl-box sm-gl-xwide">
    <div class="sm-gl-hdr">
        <span class="sm-gl-title">⚖ Rebalance History</span>
        <button class="sm-gl-close" onclick="document.getElementById('smRebalHistModal').remove()">✕</button>
    </div>
    <div id="rbhStats"></div>
    <div class="sm-gl-body sm-eh-body" id="rbhBody">
        <div class="sm-signal-loading" style="padding:16px 0">Loading…</div>
    </div>
</div>`;
    modal.addEventListener('click', ev => { if (ev.target === modal) modal.remove(); });
    document.body.appendChild(modal);

    const esc     = DataGrid.escape;
    const inr0    = v => '₹' + Number(v || 0).toLocaleString('en-IN', { maximumFractionDigits: 0 });
    const signed0 = v => (Number(v || 0) >= 0 ? '+₹' : '-₹') +
                         Math.abs(Number(v || 0)).toLocaleString('en-IN', { maximumFractionDigits: 0 });
    const pct1    = v => (Number(v || 0) >= 0 ? '+' : '') + Number(v || 0).toFixed(1) + '%';
    const tone    = v => Number(v || 0) >= 0 ? 'sm-rbh-pos' : 'sm-rbh-neg';
    const MONTHS  = ['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'];
    const longDate = v => {
        const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(v || '');
        return m ? `${+m[3]} ${MONTHS[+m[2] - 1]} ${m[1]}` : (v || '—');
    };

    fetch(`/api/algo/swing-momentum/configs/${id}/exit-history`).then(r => r.json()).then(d => {
        const exits    = (d && d.success && d.exits) || [];
        const holdings = (_smHoldingsData[id] && _smHoldingsData[id].holdings) || [];
        const rebs     = (_smSipLogs[id] || []).filter(e => e.type === 'rebalance' && !(
            !e.check && !e.proceeds && !e.deployed && /sold 0, bought 0/.test(e.note || '')))
            // Two lines on one date (an auto run that sold, then a manual record
            // finishing it) are one rebalance: their exits are the same rows.
            .reduce((out, e) => {
                const prev = out.find(o => o.date === e.date && !o.check && !e.check);
                if (!prev) { out.push({ ...e }); return out; }
                prev.proceeds   = (prev.proceeds || 0) + (e.proceeds || 0);
                prev.deployed   = (prev.deployed || 0) + (e.deployed || 0);
                prev.cash_after = e.cash_after;
                prev.note       = (prev.note || '') + ' · ' + (e.note || '');
                prev.sold       = (prev.sold || []).concat(e.sold || []);
                prev.bought     = (prev.bought || []).concat(e.bought || []);
                prev.ranking    = prev.ranking || e.ranking;
                return out;
            }, []);

        const cards = rebs.map(e => {
            const rank = (list, sym) => (list || []).find(r => r.symbol === sym)?.rank ?? null;
            const sold = exits.filter(x => x.exit_date === e.date).map(x => ({
                symbol: x.symbol, qty: x.qty, price: x.exit_price, pnl: x.pnl, pnl_pct: x.pnl_pct,
                rank: x.rank ?? rank(e.sold, x.symbol), reason: x.reason }));
            const bought = holdings.filter(h => h.entry_date === e.date).map(h => ({
                    symbol: h.symbol, qty: h.qty, price: h.entry_price, now_pct: h.pnl_pct,
                    held: true, rank: rank(e.bought, h.symbol) }))
                .concat(exits.filter(x => x.entry_date === e.date).map(x => ({
                    symbol: x.symbol, qty: x.qty, price: x.entry_price, now_pct: x.pnl_pct,
                    held: false, exited: x.exit_date, rank: rank(e.bought, x.symbol) })));
            return { e, sold, bought };
        }).reverse();

        // ── summary strip ──
        const allSold  = cards.flatMap(c => c.sold);
        const realized = allSold.reduce((t, x) => t + (x.pnl || 0), 0);
        const proceeds = cards.reduce((t, c) => t + (c.e.proceeds || 0), 0);
        const stillUp  = cards.flatMap(c => c.bought).filter(b => b.held);
        const upNow    = stillUp.filter(b => (b.now_pct || 0) > 0).length;
        const stat = (lbl, val, cls = '', sub = '') => `
            <div class="sm-mstat"><span class="sm-mstat-lbl">${lbl}</span>
            <span class="sm-mstat-val ${cls}">${val}${sub ? ` <span class="sm-eh-sub">${sub}</span>` : ''}</span></div>`;
        const div = '<div class="sm-mstat-div"></div>';
        document.getElementById('rbhStats').innerHTML = `<div class="sm-modal-stats">
            ${stat('Rebalances', cards.length, '', `${cards.filter(c => c.e.check).length} no-change`)}${div}
            ${stat('Stocks rotated', allSold.length)}${div}
            ${stat('Sale proceeds', esc(inr0(proceeds)))}${div}
            ${stat('Realized on sells', esc(signed0(realized)), realized >= 0 ? 'sm-mstat-green' : 'sm-mstat-red')}${div}
            ${stat('Replacements up now', stillUp.length ? `${upNow} / ${stillUp.length}` : '—')}
        </div>`;

        const body = document.getElementById('rbhBody');
        if (!cards.length) { body.innerHTML = '<div class="ag-empty">No rebalances recorded yet.</div>'; return; }

        const rankPill = (r, kind) => r == null ? ''
            : `<span class="sm-rank-pill sm-rank-pill-${kind}" title="Momentum rank at the rebalance">#${esc(r)}</span>`;
        const soldRow = x => `<div class="sm-rbh-row">
                <span class="sm-rbh-sym">${esc(x.symbol)}</span>${rankPill(x.rank, 'sell')}
                <span class="sm-rbh-detail">${esc(x.qty)} @ ₹${Number(x.price).toFixed(2)}</span>
                <span class="sm-rbh-val ${tone(x.pnl)}">${esc(signed0(x.pnl))} <span class="sm-cell-pct">(${esc(pct1(x.pnl_pct))})</span></span>
            </div>`;
        const boughtRow = b => `<div class="sm-rbh-row">
                <span class="sm-rbh-sym">${esc(b.symbol)}</span>${rankPill(b.rank, 'buy')}
                <span class="sm-rbh-detail">${esc(b.qty)} @ ₹${Number(b.price).toFixed(2)}</span>
                <span class="sm-rbh-val ${tone(b.now_pct)}" title="${b.held ? 'Held — return so far' : 'Exited ' + esc(b.exited) + ' — realized'}">
                    ${b.held ? 'now' : 'exited'} ${esc(pct1(b.now_pct))}</span>
            </div>`;
        const none = t => `<div class="sm-rbh-none">${t}</div>`;

        const snapHtml = (snap, i) => {
            if (!snap) return `<div class="sm-rbh-foot">Ranking snapshot not saved — this rebalance was recorded before snapshots (2 Dec 2026) or back-dated.</div>`;
            return `<details class="sm-rbh-snap">
                <summary>Ranking on ${esc(longDate(snap.as_of))} — exit rank ${esc(snap.exit_rank)}, top ${esc(snap.top_n ?? '—')}, ${esc(snap.universe)} stocks ranked</summary>
                <div class="sm-rbh-snap-grids"><div id="rbhHeld-${i}"></div><div id="rbhTop-${i}"></div></div>
            </details>`;
        };

        body.innerHTML = cards.map((c, i) => {
            const e = c.e;
            const kind = e.check ? '<span class="sm-rbh-badge sm-rbh-badge-check">No change</span>'
                       : (/(^|· )Manual/.test(e.note || '') ? '<span class="sm-rbh-badge">Manual</span>' : '')
                         + (/(^|· )Rebalance:/.test(e.note || '') ? '<span class="sm-rbh-badge sm-rbh-badge-auto">Auto</span>' : '');
            const money = e.check ? '' : `<div class="sm-rbh-money">
                    <span>Proceeds <strong>${esc(inr0(e.proceeds))}</strong></span>
                    <span>→ Deployed <strong>${esc(inr0(e.deployed))}</strong></span>
                    <span>Cash after <strong>${esc(inr0(e.cash_after))}</strong></span></div>`;
            const cols = e.check ? `<div class="sm-rbh-none" style="padding:10px 14px">Nothing had fallen past the exit rank — every holding kept.</div>` : `
                <div class="sm-rbh-cols">
                    <div class="sm-rbh-col sm-rbh-col-sell">
                        <div class="sm-rbh-col-hdr">↓ Sold <span>${c.sold.length}</span></div>
                        ${c.sold.length ? c.sold.map(soldRow).join('') : none('No exit found for this date')}
                    </div>
                    <div class="sm-rbh-col sm-rbh-col-buy">
                        <div class="sm-rbh-col-hdr">↑ Bought <span>${c.bought.length}</span></div>
                        ${c.bought.length ? c.bought.map(boughtRow).join('') : none('No entry found for this date')}
                    </div>
                </div>`;
            return `<div class="sm-rbh-card">
                <div class="sm-rbh-hdr">
                    <span class="sm-rbh-date">${esc(longDate(e.date))}</span>${kind}${money}
                </div>
                ${cols}
                ${snapHtml(e.ranking, i)}
            </div>`;
        }).join('');

        // Snapshot tables are mounted lazily, the first time a card is opened.
        cards.forEach((c, i) => {
            const snap = c.e.ranking;
            const det  = body.querySelectorAll('.sm-rbh-card')[i]?.querySelector('details');
            if (!snap || !det) return;
            det.addEventListener('toggle', () => {
                if (!det.open || det.dataset.mounted) return;
                det.dataset.mounted = '1';
                const heldSet = new Set(snap.held.map(h => h.symbol));
                const scoreCol = { key: 'score', label: 'Score', align: 'right', sortable: true,
                    cellClass: v => v == null ? '' : (v >= 0 ? 'dg-pos' : 'dg-neg'),
                    format: v => v == null ? 'no data' : pct1(v) };
                DataGrid.mountSortable(document.getElementById(`rbhHeld-${i}`), {
                    rows: snap.held, empty: 'No holdings',
                    defaultSort: { key: 'rank', dir: 'asc' },
                    columns: [
                        { key: 'symbol', label: `Held before (${snap.held.length})`, strong: true, sortable: true },
                        { key: 'rank', label: 'Rank', align: 'center', sortable: true,
                          render: v => v == null ? '<span class="sm-rank-pill sm-rank-pill-nodata">n/a</span>'
                              : `<span class="sm-rank-pill ${v > snap.exit_rank ? 'sm-rank-pill-sell' : ''}">${esc(v)}</span>` },
                        scoreCol,
                    ],
                });
                DataGrid.mountSortable(document.getElementById(`rbhTop-${i}`), {
                    rows: snap.top, empty: 'No ranking',
                    defaultSort: { key: 'rank', dir: 'asc' },
                    rowClass: r => heldSet.has(r.symbol) ? 'sm-rbh-held' : '',
                    columns: [
                        { key: 'rank', label: 'Rank', align: 'center', sortable: true },
                        { key: 'symbol', label: `Top ${snap.top.length} of the index`, strong: true, sortable: true,
                          render: v => esc(v) + (heldSet.has(v) ? ' <span class="sm-rbh-heldtag">held</span>' : '') },
                        scoreCol,
                    ],
                });
            });
        });
    }).catch(() => { document.getElementById('rbhBody').innerHTML = '<div class="ag-empty">Request failed</div>'; });
}

function _smRbShowResult(id, btn, text, errs, toast) {
    const res = document.getElementById('rbResult');
    res.className = 'sm-gl-summary ' + (errs.length ? 'sm-gl-summary-err' : 'sm-gl-summary-ok');
    res.style.display = 'block';
    res.innerHTML = text + (errs.length
        ? '<ul style="margin:6px 0 0;padding-left:18px">' + errs.map(e => `<li>${e}</li>`).join('') + '</ul>'
        : '');
    window.showNotification && window.showNotification(toast, 'success');
    // Leave the box up when something did not go through — those lines say which
    // order never filled, and auto-closing would hide them.
    if (errs.length) { btn.textContent = 'Done'; _smLiveLoadSignal(id); return; }
    setTimeout(() => { document.getElementById('smRebalModal')?.remove(); _smLiveLoadSignal(id); }, 1600);
}

function _smOpenExitHistory(id) {
    document.getElementById('smExitModal')?.remove();
    const modal = document.createElement('div');
    modal.id = 'smExitModal';
    modal.className = 'sm-gl-overlay';
    modal.innerHTML = `
<div class="sm-gl-box sm-gl-xwide">
    <div class="sm-gl-hdr">
        <span class="sm-gl-title">📕 Order History — Exited Stocks</span>
        <button class="sm-gl-close" onclick="document.getElementById('smExitModal').remove()">✕</button>
    </div>
    <div id="ehStats"></div>
    <div class="sm-gl-body sm-eh-body">
        <div id="ehBody" class="sm-signal-loading" style="padding:16px 0">Loading…</div>
    </div>
</div>`;
    modal.addEventListener('click', e => { if (e.target === modal) modal.remove(); });
    document.body.appendChild(modal);

    const esc     = DataGrid.escape;
    const inr0    = v => '₹' + Number(v || 0).toLocaleString('en-IN', { maximumFractionDigits: 0 });
    const signed0 = v => (Number(v || 0) >= 0 ? '+₹' : '-₹') +
                         Math.abs(Number(v || 0)).toLocaleString('en-IN', { maximumFractionDigits: 0 });
    const pct1    = v => (Number(v || 0) >= 0 ? '+' : '') + Number(v || 0).toFixed(1) + '%';
    const MONTHS  = ['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'];
    // "2026-08-31" → "31 Aug 26": the full ISO date is what the column sorts on.
    const shortDate = v => {
        const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(v || '');
        return m ? `${+m[3]} ${MONTHS[+m[2] - 1]} ${m[1].slice(2)}` : (v || '—');
    };
    const daysBetween = (a, b) => {
        const t0 = Date.parse(a), t1 = Date.parse(b);
        return isNaN(t0) || isNaN(t1) ? null : Math.round((t1 - t0) / 86400000);
    };
    const NO_RANK = 'Exited before ranks were saved with each sale (2 Dec 2026).';

    fetch(`/api/algo/swing-momentum/configs/${id}/exit-history`).then(r => r.json()).then(d => {
        const body = document.getElementById('ehBody');
        if (!d.success) { body.innerHTML = `<div class="ag-empty">⚠ ${esc(d.error || 'Failed')}</div>`; return; }
        const exits = (d.exits || []).map(x => ({ ...x, held_days: daysBetween(x.entry_date, x.exit_date) }));
        if (!exits.length) { body.innerHTML = '<div class="ag-empty">No exited stocks yet.</div>'; return; }

        // ── summary strip ──
        const wins     = exits.filter(x => x.pnl > 0).length;
        const realized = d.realized_pnl || 0;
        const invested = exits.reduce((t, x) => t + (x.invested || 0), 0);
        const holds    = exits.map(x => x.held_days).filter(v => v != null);
        const avgHold  = holds.length ? Math.round(holds.reduce((t, v) => t + v, 0) / holds.length) : null;
        const best     = exits.reduce((a, x) => (x.pnl_pct > a.pnl_pct ? x : a));
        const worst    = exits.reduce((a, x) => (x.pnl_pct < a.pnl_pct ? x : a));
        const tone     = v => v >= 0 ? 'sm-mstat-green' : 'sm-mstat-red';
        const stat = (lbl, val, cls = '', sub = '') => `
            <div class="sm-mstat"><span class="sm-mstat-lbl">${lbl}</span>
            <span class="sm-mstat-val ${cls}">${val}${sub ? ` <span class="sm-eh-sub">${sub}</span>` : ''}</span></div>`;
        const div = '<div class="sm-mstat-div"></div>';
        document.getElementById('ehStats').innerHTML = `<div class="sm-modal-stats">
            ${stat('Exits', exits.length)}${div}
            ${stat('Realized P&amp;L', esc(signed0(realized)), tone(realized),
                   invested ? esc(pct1(realized / invested * 100)) : '')}${div}
            ${stat('Win rate', Math.round(wins / exits.length * 100) + '%', '', `${wins}W · ${exits.length - wins}L`)}${div}
            ${stat('Avg hold', avgHold != null ? avgHold + ' d' : '—')}${div}
            ${stat('Best', esc(best.symbol), tone(best.pnl_pct), esc(pct1(best.pnl_pct)))}${div}
            ${stat('Worst', esc(worst.symbol), tone(worst.pnl_pct), esc(pct1(worst.pnl_pct)))}
        </div>`;

        // ── grid ──
        body.className = ''; body.style.padding = '0';   // drop the "Loading…" spacing
        body.innerHTML = '<div id="ehGrid" class="sm-eh-grid"></div>';
        DataGrid.mountSortable(document.getElementById('ehGrid'), {
            rows: exits,
            empty: 'No exited stocks yet',
            defaultSort: { key: 'exit_date', dir: 'desc' },
            columns: [
                { key: 'symbol', label: 'Symbol', strong: true, sortable: true },
                { key: 'qty', label: 'Qty', align: 'right', sortable: true },
                { key: 'entry_date', label: 'Entry', sortable: true, format: shortDate,
                  cellClass: 'sm-eh-nowrap' },
                { key: 'exit_date', label: 'Exit', sortable: true, format: shortDate,
                  cellClass: 'sm-eh-nowrap' },
                { key: 'held_days', label: 'Held', align: 'right', sortable: true,
                  format: v => v == null ? '—' : v + ' d' },
                { key: 'entry_price', label: 'Entry ₹', align: 'right', sortable: true, format: DataGrid.rupees },
                { key: 'exit_price', label: 'Exit ₹', align: 'right', sortable: true, format: DataGrid.rupees },
                { key: 'invested', label: 'Invested', align: 'right', sortable: true, format: inr0 },
                { key: 'final_value', label: 'Final', align: 'right', sortable: true, format: inr0 },
                { key: 'pnl', label: 'P&L', align: 'right', sortable: true,
                  cellClass: v => 'sm-eh-nowrap ' + (v >= 0 ? 'dg-pos' : 'dg-neg'),
                  render: (v, x) => `${esc(signed0(v))} <span class="sm-cell-pct">(${esc(pct1(x.pnl_pct))})</span>` },
                { key: 'rank', label: 'Rank at exit', align: 'center', sortable: true,
                  title: v => v == null ? NO_RANK : '',
                  render: v => v == null ? '<span class="sm-mdash">—</span>'
                                         : `<span class="sm-rank-pill sm-rank-pill-sell">${esc(v)}</span>` },
                { key: 'reason', label: 'Reason', sortable: true,
                  title: v => v == null ? NO_RANK : '',
                  render: v => v ? esc(v) : '<span class="sm-mdash">—</span>' },
            ],
            foot: [
                { label: `<strong>${exits.length} exits</strong>`, colspan: 7 },
                { label: esc(inr0(invested)), align: 'right' },
                { label: esc(inr0(exits.reduce((t, x) => t + (x.final_value || 0), 0))), align: 'right' },
                { label: `<strong>${esc(signed0(realized))}</strong>`, align: 'right',
                  tone: realized >= 0 ? 'pos' : 'neg' },
                { label: '', colspan: 2 },
            ],
        });
    }).catch(() => { document.getElementById('ehBody').innerHTML = '<div class="ag-empty">Request failed</div>'; });
}

function _smFmtInr(v) {
    if (v == null) return '—';
    return '₹' + Number(v).toLocaleString('en-IN', { maximumFractionDigits: 0 });
}
