// OI + Premium Momentum — 📈 Option Chart popup on /backtest.
// One session's traded CE and PE on 5-minute candles with the lines the rules read (SuperTrend 5/1.5, VWAP,
// previous-day high/low, today's open), the backtest's own entries / exits / stops / targets for that day,
// and the five-strike premium % and OI-share readings underneath. Data: POST /api/backtest/oi-momentum/day,
// run with the page's own boxes (the om* ids), so the picture is the run's.
(function () {
    'use strict';
    const $ = (id) => document.getElementById(id);
    const btn = $('omChartBtn'), modal = $('omChartModal'), sel = $('strategySelect');
    if (!btn || !modal || !sel || typeof LightweightCharts === 'undefined') return;
    // Out of the page layout: an ancestor with containment / a transform makes `position: fixed` measure from
    // that ancestor instead of the window, and the popup opened half-way down the page (as backtest.js's
    // other popups, which are moved the same way).
    document.body.appendChild(modal);

    let charts = [];
    let current = null;
    let prevOverflow = null;      // the page's own overflow while the popup holds it

    const showBtn = () => { btn.style.display = sel.value === 'oi_momentum' ? '' : 'none'; };
    sel.addEventListener('change', showBtn);
    showBtn();

    const epoch = (day, hhmm) => {
        const [y, m, d] = day.split('-').map(Number);
        return Date.UTC(y, m - 1, d, +hhmm.slice(0, 2), +hhmm.slice(3, 5)) / 1000;
    };
    const fmt = (n) => (n == null ? '—' : Number(n).toLocaleString('en-IN', { maximumFractionDigits: 2 }));

    function settings() {
        const v = (id, d) => $(id)?.value || d;
        const n = (id, d) => { const x = parseFloat($(id)?.value); return Number.isFinite(x) ? x : d; };
        return {
            direction: v('omDirection', 'both'), max_upper_wick_pct: n('omWick', 40), max_range_atr: n('omRangeAtr', 1.5),
            prem_pct: n('omPrem', 5), oi_share_pct: n('omOi', 55), momentum_need: n('omMomNeed', 2), momentum_rule: v('omMomRule', 'high'), skip_events: $('omSkipEvents')?.checked ?? false,
            sr_block: v('omSr', 'after_fail'), index_side: $('omIndexSide')?.checked ?? true, stop_after_win: $('omStopWin')?.checked ?? false, day_goal_pts: n('omDayGoal', 0), min_vix: n('omMinVix', 10), entry_end: v('omEntryEnd', '14:45'),
            max_trades_per_day: n('omMaxTrades', 0), sl_atr: n('omSlAtr', 3), target_pct: n('omTargetPct', 25),
            target_cap: n('omTargetCap', 200), side_vix: n('omSideVix', 13), side_cap: n('omSideCap', 15),
            sr_target: $('omSrTarget')?.checked ?? true, sr_near: v('omSrNear', 'half'), lock_at: n('omLockAt', 95), lock_to: n('omLockTo', 90), trail: v('omTrail', 'candle'),
            exit_cutoff: v('omCutoff', '15:15'), sl_atr_tf: +v('omSlAtrTf', '5'),
        };
    }

    function tradeDays() {
        const run = window._btLastRun;
        if (!run || run.key !== 'oi_momentum' || !run.data || !Array.isArray(run.data.trades)) return [];
        const by = {};
        run.data.trades.forEach(t => {
            const d = String(t.entry_time || '').slice(0, 10);
            if (d) by[d] = (by[d] || 0) + (Number(t.pnl) || 0);
        });
        return Object.keys(by).sort().map(d => ({ d, pnl: by[d] }));
    }

    function fillDays(selected) {
        const days = tradeDays();
        $('omChartDays').innerHTML = '<option value="">Trade days…</option>' + days.map(x =>
            `<option value="${x.d}"${x.d === selected ? ' selected' : ''}>${x.d} · ${x.pnl >= 0 ? '+' : ''}${fmt(x.pnl)} pts</option>`).join('');
        return days;
    }

    function destroy() {
        charts.forEach(c => { try { c.remove(); } catch (e) { /* gone */ } });
        charts = [];
    }

    function theme() {
        const dark = (getComputedStyle(document.body).backgroundColor.match(/\d+/g) || [255, 255, 255])
            .slice(0, 3).reduce((a, b) => a + +b, 0) < 384;
        return { txt: dark ? '#cbd5e1' : '#334155', grid: dark ? 'rgba(148,163,184,.12)' : 'rgba(100,116,139,.15)' };
    }

    function newChart(box, height, extra) {
        const th = theme();
        const c = LightweightCharts.createChart(box, Object.assign({
            autoSize: true,             // fills its flex box, follows the window
            layout: { background: { color: 'transparent' }, textColor: th.txt },
            grid: { vertLines: { color: th.grid }, horzLines: { color: th.grid } },
            timeScale: { timeVisible: true, secondsVisible: false, borderColor: th.grid },
            rightPriceScale: { borderColor: th.grid, scaleMargins: { top: 0.1, bottom: 0.1 } },
            crosshair: { mode: 0 },
        }, extra || {}));
        charts.push(c);
        return c;
    }

    const line = (chart, opts) => chart.addSeries(LightweightCharts.LineSeries,
        Object.assign({ lineWidth: 2, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false }, opts));

    function drawSide(j, side, box) {
        const sd = j.sides[side];
        box.innerHTML = '';
        const ch = newChart(box, 380);
        const cs = ch.addSeries(LightweightCharts.CandlestickSeries, {
            upColor: '#16a34a', downColor: '#dc2626', borderUpColor: '#16a34a', borderDownColor: '#dc2626',
            wickUpColor: '#16a34a', wickDownColor: '#dc2626' });
        cs.setData(sd.candles.map(c => ({ time: epoch(j.day, c.time), open: c.open, high: c.high, low: c.low, close: c.close })));
        line(ch, {}).setData(sd.candles.filter(c => c.st != null).map(c => ({
            time: epoch(j.day, c.time), value: c.st, color: c.trend === 1 ? '#16a34a' : '#f97316' })));
        line(ch, { color: '#8b5cf6', lineWidth: 1 }).setData(sd.candles.filter(c => c.vwap != null)
            .map(c => ({ time: epoch(j.day, c.time), value: c.vwap })));
        Object.entries(sd.levels || {}).forEach(([name, px]) => cs.createPriceLine({
            price: px, color: '#94a3b8', lineWidth: 1, lineStyle: 2, axisLabelVisible: true, title: name }));

        const first = epoch(j.day, sd.candles[0].time), last = epoch(j.day, sd.candles[sd.candles.length - 1].time);
        const snap = (hhmm) => {      // the 5-minute candle a minute falls in
            const m = +hhmm.slice(0, 2) * 60 + +hhmm.slice(3, 5);
            const s = 555 + Math.floor((m - 555) / 5) * 5;
            return Math.min(last, Math.max(first, epoch(j.day, `${String(Math.floor(s / 60)).padStart(2, '0')}:${String(s % 60).padStart(2, '0')}`)));
        };
        const marks = [];
        (j.trades || []).filter(t => t.option_type === side).forEach((t, i) => {
            const tin = snap(t.entry_time.slice(11, 16)), tout = snap(t.exit_time.slice(11, 16));
            marks.push({ time: epoch(j.day, t.signal_time), position: 'belowBar', shape: 'circle', color: '#f59e0b', text: 'signal' });
            marks.push({ time: tin, position: 'belowBar', shape: 'arrowUp', color: '#2563eb', text: `BUY ${fmt(t.entry_premium)}` });
            marks.push({ time: tout, position: 'aboveBar', shape: 'arrowDown', color: t.pnl >= 0 ? '#16a34a' : '#dc2626',
                         text: `${t.exit_reason} ${fmt(t.exit_premium)} (${t.pnl >= 0 ? '+' : ''}${fmt(t.pnl)})` });
            const span = tout > tin ? [tin, tout] : [tin, tin + 300];
            line(ch, { color: '#dc2626', lineWidth: 1, lineStyle: 2 }).setData(span.map(x => ({ time: x, value: t.stop })));
            // The trailing stop, as his yellow line: a step at each move (a candle-close trail moves at the candle
            // after the one whose high lifted it), held to the exit candle.
            const steps = new Map();
            (t.trail_path || []).forEach(pt => steps.set(Math.min(Math.max(snap(pt.time), tin), span[1]), pt.stop));
            const tp = [...steps.entries()].sort((a, b) => a[0] - b[0]).map(([time, value]) => ({ time, value }));
            if (tp.length) {
                if (tp[tp.length - 1].time < span[1]) tp.push({ time: span[1], value: tp[tp.length - 1].value });
                line(ch, { color: '#eab308', lineWidth: 2, lineType: 1, lastValueVisible: false }).setData(tp);
            }
            if (t.target != null) line(ch, { color: '#16a34a', lineWidth: 1, lineStyle: 2 }).setData(span.map(x => ({ time: x, value: t.target })));
            line(ch, { color: '#2563eb', lineWidth: 1, lineStyle: 1 }).setData(span.map(x => ({ time: x, value: t.entry_premium })));
        });
        marks.sort((a, b) => a.time - b.time);
        if (LightweightCharts.createSeriesMarkers) LightweightCharts.createSeriesMarkers(cs, marks);
        ch.timeScale().fitContent();
        return ch;
    }

    function drawReadings(j, box) {
        box.innerHTML = '';
        const ch = newChart(box, 200, { leftPriceScale: { visible: true, borderColor: theme().grid } });
        // A blank 09:15 point first: the readings start at the 09:20 close, the candles at 09:15, and the
        // three charts scroll together by bar index.
        const rows = [{ time: '09:15', blank: true }].concat(j.readings || []);
        const t = (r) => epoch(j.day, r.time);
        const pts = (key) => rows.map(r => (r.blank ? { time: t(r) } : { time: t(r), value: r[key] }));
        const ce = line(ch, { color: '#16a34a', priceScaleId: 'left', lastValueVisible: true, title: 'CE %' });
        ce.setData(pts('ce_prem'));
        line(ch, { color: '#dc2626', priceScaleId: 'left', lastValueVisible: true, title: 'PE %' })
            .setData(pts('pe_prem'));
        const prem = +($('omPrem')?.value || 5);
        [prem, -prem, 0].forEach(v => ce.createPriceLine({ price: v, color: v ? '#94a3b8' : '#64748b', lineWidth: 1, lineStyle: v ? 2 : 0, axisLabelVisible: !!v }));
        const oi = line(ch, { color: '#2563eb', priceScaleId: 'right', lastValueVisible: true, title: 'put OI share' });
        oi.setData(pts('oi_share_ce_buy'));
        const share = +($('omOi')?.value || 55);
        [share, 100 - share].forEach(v => oi.createPriceLine({ price: v, color: '#93c5fd', lineWidth: 1, lineStyle: 2, axisLabelVisible: true }));
        ch.timeScale().fitContent();
        return ch;
    }

    function syncTime(list) {
        let busy = false;
        list.forEach(src => src.timeScale().subscribeVisibleLogicalRangeChange(range => {
            if (busy || !range) return;
            busy = true;
            list.forEach(dst => { if (dst !== src) dst.timeScale().setVisibleLogicalRange(range); });
            busy = false;
        }));
    }

    async function load(day, note) {
        if (!day) return;
        current = day;
        $('omChartDate').value = day;
        fillDays(day);
        $('omChartSub').textContent = 'Loading ' + day + '…';
        $('omChartInfo').textContent = 'Reading the five strikes\' option minutes (a cold day takes a few seconds)…';
        let j;
        try {
            const r = await fetch('/api/backtest/oi-momentum/day', { method: 'POST',
                headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(Object.assign({ date: day }, settings())) });
            j = await r.json();
        } catch (e) { j = { success: false, error: String(e) }; }
        if (current !== day || modal.style.display === 'none') return;
        destroy();
        ['omChartCe', 'omChartPe', 'omChartRead'].forEach(id => { $(id).innerHTML = ''; });
        if ((!j.success || j.error) && j.suggest && j.suggest !== day && !note) {
            return load(j.suggest, j.error);       // a weekly still trading: open the newest day that can be drawn
        }
        if (!j.success || j.error) {
            $('omChartSub').textContent = day;
            $('omChartInfo').textContent = j.error || 'Could not load the session';
            $('omChartTrades').innerHTML = '';
            return;
        }
        const r0 = (j.readings || [])[0] || {};
        $('omChartTitle').textContent = `📈 NIFTY ${j.day} · weekly ${j.expiry}`;
        $('omChartSub').textContent = `ATM ${j.atm} · five strikes ${j.strikes[0]}–${j.strikes[j.strikes.length - 1]} · VIX ${fmt(r0.vix)}`;
        $('omChartCeHdr').textContent = `${j.sides.CE.strike} CE (traded call)`;
        $('omChartPeHdr').textContent = `${j.sides.PE.strike} PE (traded put)`;
        const short = Object.entries(j.one_short || {}).sort((a, b) => b[1] - a[1]).map(([k, v]) => `${k} ${v}`).join(', ');
        $('omChartInfo').textContent = (note ? `${note} Showing ${day}, the latest day that can be drawn. · ` : '') + `Your page settings · candles one condition short of a signal: ${short || 'none'}`;
        const a = drawSide(j, 'CE', $('omChartCe'));
        const b = drawSide(j, 'PE', $('omChartPe'));
        const c = drawReadings(j, $('omChartRead'));
        syncTime([a, b, c]);
        const trades = j.trades || [];
        $('omChartTrades').innerHTML = trades.length ? trades.map(t =>
            `<div style="white-space:nowrap;overflow:hidden;text-overflow:ellipsis${t.event_blackout ? ';opacity:.55' : ''}" title="${t.event_blackout ? 'Not taken: ' + t.event_blackout : ''}">${t.event_blackout ? '📅 <b>RBI — not taken</b> · ' : ''}${t.option_type === 'CE' ? '🟢' : '🔴'} <b>${t.strike} ${t.option_type}</b> signal ${t.signal_time} · `
            + `in ${t.entry_time.slice(11, 16)} @ ${fmt(t.entry_premium)} → out ${t.exit_time.slice(11, 16)} @ ${fmt(t.exit_premium)} · `
            + `<b class="${t.pnl >= 0 ? 'pnl-positive' : 'pnl-negative'}">${t.pnl >= 0 ? '+' : ''}${fmt(t.pnl)} pts</b> · ${t.exit_reason} · `
            + `stop ${fmt(t.stop)} · target ${fmt(t.target)} <span style="opacity:.7">(${t.target_why})</span> · `
            + `ATR ${fmt(t.atr)} · VIX ${fmt(t.vix)} · CE ${t.ce_prem_pct}% / PE ${t.pe_prem_pct}% · OI share ${t.oi_share}%`
            + `${t.sr_block ? ' · S/R blocker on' : ''}</div>`).join('')
            : '<div style="opacity:.75">No trade this session with these settings.</div>';
    }

    function step(dir) {
        const days = tradeDays().map(x => x.d);
        const d = $('omChartDate').value;
        if (days.length) {
            const next = dir > 0 ? days.find(x => x > d) : days.slice().reverse().find(x => x < d);
            if (next) return load(next);
        }
        const dt = new Date(d + 'T00:00:00Z');
        do { dt.setUTCDate(dt.getUTCDate() + dir); } while (dt.getUTCDay() === 0 || dt.getUTCDay() === 6);
        load(dt.toISOString().slice(0, 10));
    }

    btn.addEventListener('click', () => {
        modal.style.display = 'flex';
        // The page behind must not scroll while the popup is up (as backtest.js's other popups do).
        if (prevOverflow === null) {
            prevOverflow = [document.documentElement.style.overflow, document.body.style.overflow];
            document.documentElement.style.overflow = 'hidden';
            document.body.style.overflow = 'hidden';
        }
        const days = fillDays(null);
        const start = $('omChartDate').value || (days.length ? days[days.length - 1].d : ($('endDate')?.value || ''));
        if (start) load(start);
        else $('omChartInfo').textContent = 'Pick a date, or run the backtest first to list its trade days.';
    });
    const close = () => {
        modal.style.display = 'none'; destroy(); current = null;
        if (prevOverflow !== null) {
            [document.documentElement.style.overflow, document.body.style.overflow] = prevOverflow;
            prevOverflow = null;
        }
    };
    $('omChartClose').addEventListener('click', close);
    modal.addEventListener('click', (e) => { if (e.target === modal) close(); });
    document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && modal.style.display !== 'none') close(); });
    $('omChartDate').addEventListener('change', (e) => load(e.target.value));
    $('omChartDays').addEventListener('change', (e) => { if (e.target.value) load(e.target.value); });
    $('omChartPrev').addEventListener('click', () => step(-1));
    $('omChartNext').addEventListener('click', () => step(1));
})();
