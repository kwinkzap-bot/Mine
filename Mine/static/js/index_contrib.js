/* Index Contributors page (/index-contributors).
 *
 * The server sends, per index and day, every constituent's 1-minute closes on
 * the 09:15-15:29 grid with its fitted multiplier k and previous close
 * (service/index_contrib.py; Zerodha Kite bars and quotes). Everything else —
 * the seven modes, the replay, the points and weights — is worked out here from
 * those arrays, so switching a mode or scrubbing the day costs no request.
 * Live, the page re-reads the tail (`since=`) every REFRESH seconds.
 *
 * Intraday is measured from the 09:15 candle's CLOSE, not the open: that is
 * what stockmojo does (its two lines start at 0 at 9:15), and Kite's index
 * open is the previous close anyway.
 */
(function () {
  'use strict';
  const API = '/api/index-contrib';
  const LS = 'ic_state_v1';
  const REFRESH = 20;                    // seconds, the ring's count
  const $ = (id) => document.getElementById(id);

  const saved = JSON.parse(localStorage.getItem(LS) || '{}');
  const st = {
    key: saved.key || 'NIFTY', mode: saved.mode || 'intraday', src: saved.src || 'live',
    date: saved.date || '', sort: saved.sort || 0, hidden: saved.hidden || [],
  };
  let D = null;          // day payload
  let L = null;          // index list payload
  let replay = false, scrub = 0, playTimer = null;
  let tick = null, left = REFRESH, chart = null, busy = false;

  const save = () => localStorage.setItem(LS, JSON.stringify(st));
  const fmt = (v, d = 2) => (v == null || !isFinite(v)) ? '—'
    : Number(v).toLocaleString('en-IN', { minimumFractionDigits: d, maximumFractionDigits: d });
  const sgn = (v, d = 2) => (v > 0 ? '+' : '') + fmt(v, d);
  const cls = (v) => v > 0 ? 'pos' : (v < 0 ? 'neg' : '');
  const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  const css = (name, dflt) => getComputedStyle(document.body).getPropertyValue(name).trim() || dflt;
  const modeLabel = () => ({ prev: 'Prev', intraday: 'Intra' }[st.mode] || `${st.mode}m`);
  const MON = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  const DOW = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];

  // 'HH:MM' → '9:35 AM'
  function ampm(hm) {
    if (!hm) return '';
    let [h, m] = hm.split(':').map(Number);
    const s = h >= 12 ? 'PM' : 'AM';
    h = h % 12 || 12;
    return `${h}:${String(m).padStart(2, '0')}${hm.length > 5 ? hm.slice(5) : ''} ${s}`;
  }
  function dayParts(ds) {
    const [y, mo, d] = ds.split('-').map(Number);
    const dt = new Date(Date.UTC(y, mo - 1, d));
    return { y, d, mon: MON[mo - 1], dow: DOW[dt.getUTCDay()] };
  }
  const hmToMin = (hm) => { const [h, m] = hm.split(':').map(Number); return h * 60 + m; };
  const minToHm = (n) => `${String(Math.floor(n / 60)).padStart(2, '0')}:${String(n % 60).padStart(2, '0')}`;

  // A coloured letter disc in place of a logo (no third-party image is fetched).
  function avatar(sym) {
    let h = 0;
    for (const c of String(sym)) h = (h * 31 + c.charCodeAt(0)) % 360;
    const t = String(sym).replace(/[^A-Z0-9&]/gi, '').slice(0, 2).toUpperCase();
    return `<span class="ic-av" style="background:hsl(${h},55%,44%)">${esc(t)}</span>`;
  }

  function istNow() {
    return new Date(Date.now() + (330 + new Date().getTimezoneOffset()) * 60000);
  }
  function todayIST() {
    const d = istNow();
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
  }
  function marketHours() {
    const d = istNow(), m = d.getHours() * 60 + d.getMinutes();
    return d.getDay() > 0 && d.getDay() < 6 && m >= 9 * 60 + 14 && m <= 15 * 60 + 35;
  }
  const dateParam = () => (st.src === 'hist' && st.date) ? st.date : '';
  const isLive = () => !!(D && D.live && st.src === 'live');

  function banner(msg) {
    const b = $('icBanner');
    b.hidden = !msg;
    b.textContent = msg || '';
  }

  async function getJSON(url) {
    const r = await fetch(url, { credentials: 'same-origin' });
    let j = null;
    try { j = await r.json(); } catch (e) { /* not json */ }
    if (!r.ok || !j || j.success === false) {
      const err = new Error((j && j.error) || `HTTP ${r.status}`);
      err.status = r.status;
      throw err;
    }
    return j;
  }

  // ── maths ────────────────────────────────────────────────────────────
  function baseAt(o, t) {
    if (st.mode === 'prev') return o.prev;
    if (st.mode === 'intraday') return o.c[0];
    return o.c[Math.max(0, t - parseInt(st.mode, 10))];
  }
  function rowsAt(t) {
    if (!D) return [];
    const kp = D.stocks.reduce((a, x) => a + x.k * (x.c[t] || 0), 0) || 1;
    return D.stocks.map((x) => {
      const b = baseAt(x, t), p = x.c[t];
      const ok = b != null && b > 0 && p != null;    // a missing print counts 0, never −k·price
      return {
        s: x.s, name: x.name, ind: x.ind, price: p,
        chg: ok ? (p / b - 1) * 100 : 0,
        pts: ok ? x.k * (p - b) : 0,
        w: 100 * x.k * (p || 0) / kp,
      };
    });
  }
  function indexAt(t) {
    const ix = D.index, b = baseAt(ix, t), p = ix.c[t];
    return { price: p, chg: b ? p - b : 0, pct: b ? (p / b - 1) * 100 : 0 };
  }
  const lastT = () => D ? D.grid.length - 1 : 0;
  const curT = () => replay ? Math.min(scrub, lastT()) : lastT();

  // ── index list ───────────────────────────────────────────────────────
  function listChg(o) {
    if (!o.c || !o.c.length) return null;
    const t = o.c.length - 1, b = baseAt(o, t);
    return b ? (o.c[t] / b - 1) * 100 : null;
  }
  function renderList() {
    const box = $('icList');
    if (!L) { box.innerHTML = '<div class="ic-item ic-muted">Loading…</div>'; return; }
    let rows = L.indices.map((o) => ({ o, chg: listChg(o), px: o.c && o.c.length ? o.c[o.c.length - 1] : null }));
    if (st.sort) rows.sort((a, b) => st.sort * ((b.chg ?? -1e9) - (a.chg ?? -1e9)));
    $('icSortIcon').textContent = st.sort === 1 ? '▼' : st.sort === -1 ? '▲' : '⇅';
    box.innerHTML = rows.map(({ o, chg, px }) => `
      <div class="ic-item ${o.key === st.key ? 'active' : ''}" data-key="${o.key}">
        <span class="n">${avatar(o.label)}${esc(o.label)}</span><span class="p">${fmt(px)}</span>
        <span class="c ${cls(chg)}">${chg == null ? '—' : sgn(chg) + '%'}</span></div>`).join('');
  }

  // ── chart ────────────────────────────────────────────────────────────
  function seriesUpTo(T) {
    const pos = [], neg = [], ix = [];
    for (let t = 0; t <= T; t++) {
      let p = 0, n = 0;
      for (const r of rowsAt(t)) { if (r.pts > 0) p += r.pts; else n += r.pts; }
      pos.push(+p.toFixed(2)); neg.push(+(-n).toFixed(2)); ix.push(D.index.c[t]);
    }
    return { pos, neg, ix };
  }

  // The x-axis runs on to the next half hour after the last minute + 10, so a
  // live chart grows into it (stockmojo's 9:35 chart ends at 10:00); a settled
  // day is the session.
  function axisLabels() {
    const g = D.grid.slice();
    if (!isLive() || !g.length) return g;
    const last = hmToMin(g[g.length - 1]);
    const end = Math.min(hmToMin('15:29'), Math.ceil((last + 10) / 30) * 30);
    for (let m = last + 1; m <= end; m++) g.push(minToHm(m));
    return g;
  }
  function tickStep(n) {
    return n <= 60 ? 5 : n <= 120 ? 10 : n <= 200 ? 15 : n <= 400 ? 30 : 60;
  }

  // Last-value tags on the axes, guide lines to the edge, the crosshair and its date tag.
  const overlay = {
    id: 'icOverlay',
    afterDatasetsDraw(c) {
      if (!D) return;
      const { ctx, chartArea: a, scales } = c;
      const act = c.getActiveElements();
      const at = act.length ? act[0].index : curT();
      const x = scales.x.getPixelForValue(at);
      ctx.save();
      // crosshair
      ctx.strokeStyle = css('--color-text-2', '#666');
      ctx.setLineDash([3, 3]); ctx.lineWidth = 1;
      ctx.beginPath(); ctx.moveTo(x, a.top); ctx.lineTo(x, a.bottom); ctx.stroke();
      ctx.setLineDash([]);
      c.data.datasets.forEach((ds, i) => {
        if (!c.isDatasetVisible(i)) return;
        const v = ds.data[at];
        if (v == null) return;
        const sc = scales[ds.yAxisID];
        const y = sc.getPixelForValue(v);
        // guide line from the point to the axis it is read on
        ctx.strokeStyle = ds.borderColor; ctx.globalAlpha = 0.55; ctx.lineWidth = 1;
        ctx.beginPath();
        if (ds.yAxisID === 'yi') { ctx.moveTo(a.left, y); ctx.lineTo(x, y); } else { ctx.moveTo(x, y); ctx.lineTo(a.right, y); }
        ctx.stroke(); ctx.globalAlpha = 1;
        // the point
        ctx.fillStyle = ds.borderColor;
        ctx.beginPath(); ctx.arc(x, y, 3, 0, Math.PI * 2); ctx.fill();
        // the tag
        const txt = ds.yAxisID === 'yi' ? fmt(v) : String(Math.round(v));
        ctx.font = `600 10px ${getComputedStyle(document.body).fontFamily}`;
        const w = ctx.measureText(txt).width + 10, h = 16;
        const tx = ds.yAxisID === 'yi' ? a.left - w : a.right + 2;
        ctx.fillStyle = ds.borderColor;
        ctx.fillRect(tx, y - h / 2, w, h);
        ctx.fillStyle = '#fff'; ctx.textBaseline = 'middle'; ctx.textAlign = 'left';
        ctx.fillText(txt, tx + 5, y + 0.5);
      });
      // the date tag under the crosshair
      const lbl = c.data.labels[at];
      if (lbl) {
        const p = dayParts(D.date);
        const txt = `${p.dow} ${p.d} ${p.mon} ${String(p.y).slice(2)}   ${ampm(lbl)}`;
        ctx.font = `600 10px ${getComputedStyle(document.body).fontFamily}`;
        const w = ctx.measureText(txt).width + 12, h = 17;
        const cx = Math.max(a.left + w / 2, Math.min(c.width - w / 2 - 2, x));   // kept inside the canvas
        ctx.fillStyle = '#1f2328';
        ctx.fillRect(cx - w / 2, a.bottom + 2, w, h);
        ctx.fillStyle = '#fff'; ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
        ctx.fillText(txt, cx, a.bottom + 2 + h / 2);
      }
      ctx.restore();
    },
  };

  function renderLegend() {
    if (!chart) return;
    const eye = '<svg viewBox="0 0 24 24" width="11" height="11"><path fill="currentColor" d="M12 5C7 5 2.7 8.1 1 12c1.7 3.9 6 7 11 7s9.3-3.1 11-7c-1.7-3.9-6-7-11-7zm0 11.5A4.5 4.5 0 1 1 12 7.5a4.5 4.5 0 0 1 0 9zm0-7a2.5 2.5 0 1 0 0 5 2.5 2.5 0 0 0 0-5z"/></svg>';
    $('icLegend').innerHTML = chart.data.datasets.map((ds, i) => `
      <button class="ic-lg ${chart.isDatasetVisible(i) ? '' : 'off'}" data-i="${i}" style="color:${ds.borderColor}"
        title="Show / hide">${eye}<span>${esc(ds.label)}</span></button>`).join('');
  }

  function renderChart() {
    if (!D) return;
    const T = curT();
    const s = seriesUpTo(T);
    const green = css('--color-pos', '#16a34a'), red = css('--color-neg', '#dc2626');
    const grey = css('--color-text-3', '#888'), text = css('--color-text-2', '#555');
    const ds = [
      { key: 'pos', label: `Positive Points (${modeLabel()})`, data: s.pos, borderColor: green, backgroundColor: green, yAxisID: 'y' },
      { key: 'neg', label: `Negative Points (${modeLabel()})`, data: s.neg, borderColor: red, backgroundColor: red, yAxisID: 'y' },
      { key: 'ix', label: D.label, data: s.ix, borderColor: grey, backgroundColor: grey, yAxisID: 'yi', borderDash: [2, 3], borderWidth: 1.2 },
    ].map((d) => Object.assign({ borderWidth: 1.6, pointRadius: 0, pointHoverRadius: 0, tension: 0, spanGaps: true,
      hidden: st.hidden.includes(d.key) }, d));
    const labels = axisLabels();
    const step = tickStep(labels.length);
    if (!chart) {
      Chart.defaults.font.family = getComputedStyle(document.body).fontFamily;
      Chart.defaults.font.size = 10;
      chart = new Chart($('icChart'), {
        type: 'line',
        data: { labels, datasets: ds },
        plugins: [overlay],
        options: {
          responsive: true, maintainAspectRatio: false, animation: false,
          interaction: { mode: 'index', intersect: false },
          layout: { padding: { top: 28, right: 4, bottom: 18, left: 4 } },
          plugins: {
            legend: { display: false },
            tooltip: { enabled: false },
          },
          scales: {
            x: {
              grid: { color: 'rgba(128,128,128,.10)' },
              ticks: { color: text, autoSkip: false, maxRotation: 0,
                callback(v, i) {
                  const l = this.chart.data.labels[i];
                  return l && hmToMin(l) % this.chart.$step === 0 ? ampm(l) : null;
                } },
            },
            y: { position: 'right', grid: { color: 'rgba(128,128,128,.14)' },
              ticks: { color: text, padding: 6, callback: (v) => fmt(v, 0) } },
            yi: { position: 'left', grid: { display: false },
              ticks: { color: text, padding: 6, callback: (v) => fmt(v, 0) } },
          },
          onHover: (e, els, c) => c.draw(),
        },
      });
      chart.$step = step;
      $('icChart').addEventListener('mouseleave', () => chart && chart.draw());
      $('icLegend').addEventListener('click', (e) => {
        const b = e.target.closest('.ic-lg'); if (!b) return;
        const i = +b.dataset.i, key = chart.data.datasets[i].key;
        const vis = !chart.isDatasetVisible(i);
        chart.setDatasetVisibility(i, vis);
        st.hidden = vis ? st.hidden.filter((k) => k !== key) : st.hidden.concat(key);
        save(); chart.update('none'); renderLegend();
      });
    } else {
      chart.$step = step;
      chart.data.labels = labels;
      chart.data.datasets = ds;
      chart.update('none');
    }
    renderLegend();
    $('icChartTitle').textContent = `${D.label} Index Contribution`;
    const p = dayParts(D.date);
    $('icUpdated').textContent = `${p.d} ${p.mon}, ${replay ? ampm(D.grid[T]) : ampm(D.updated)}`;
    const f = D.fit;
    $('icFit').textContent = `For ${D.label} on ${D.date}: fitted on ${f.sessions.join(', ')}, R² ${f.r2} over ${f.n} minutes`
      + (f.r2 < 0.9 ? ' — a weak fit: the constituent list may be out of date.' : '.');
    $('icSource').textContent = `Constituents: NSE's archive lists (SENSEX: NIFTY 50 ∪ known SENSEX names, pruned by the fit). `
      + 'Bars and quotes: Zerodha Kite, read by the server\'s own jobs (quotes every 20 s, bars every 15 min, '
      + 'the day saved at 15:40). ' + collectorText(D.collector);
  }

  function collectorText(c) {
    if (!c) return '';
    if (c.running) return `Collector running: ${c.quotes} quotes at ${c.at}` + (c.history_at ? `, bars at ${c.history_at}.` : '.');
    return 'Collector not running' + (c.error ? ` (${c.error})` : '') + ' — this page reads Kite itself until it does.';
  }

  // ── tables ───────────────────────────────────────────────────────────
  function tbl(rows, label) {
    // The app's shared grid look (components/data-grid.css).
    return `<table class="dg-table"><thead><tr><th class="dg-th">SYMBOL</th><th class="dg-th r">PRICE</th><th class="dg-th r">CHG%</th></tr></thead><tbody>`
      + rows.map((r) => `<tr title="${esc(r.name)} · ${esc(r.ind)} · ${sgn(r.pts)} pts · weight ${fmt(r.w)}%">
        <td class="dg-td s">${avatar(r.s)}${esc(r.s)}</td>
        <td class="dg-td r">${fmt(r.price)}</td><td class="dg-td r ${r.chg > 0 ? 'dg-pos' : r.chg < 0 ? 'dg-neg' : ''}">${sgn(r.chg)}%</td></tr>`).join('')
      + (rows.length ? '' : `<tr><td colspan="3" class="dg-td ic-muted">No ${label} contributors</td></tr>`) + '</tbody></table>';
  }

  function butterfly(left, right, max) {
    const n = Math.max(left.length, right.length);
    let html = '';
    for (let i = 0; i < n; i++) {
      const a = left[i], b = right[i];
      html += `<div class="ic-fly-row">
        <span class="ls">${a ? `${avatar(a.s)}<span class="nm">${esc(a.s)}</span> <span class="lv">${sgn(a.pts)}</span>` : ''}</span>
        <span class="lb">${a ? `<i style="width:${Math.min(100, 100 * Math.abs(a.pts) / max)}%"></i>` : ''}</span>
        <span class="rb">${b ? `<i style="width:${Math.min(100, 100 * Math.abs(b.pts) / max)}%"></i>` : ''}</span>
        <span class="rs">${b ? `<span class="rv">${sgn(b.pts)}</span> ${avatar(b.s)}<span class="nm">${esc(b.s)}</span>` : ''}</span></div>`;
    }
    return html || '<div class="ic-muted" style="padding:10px">No data</div>';
  }

  function renderTables() {
    if (!D) return;
    const T = curT();
    const rows = rowsAt(T);
    const pos = rows.filter((r) => r.pts > 0).sort((a, b) => b.pts - a.pts);
    const neg = rows.filter((r) => r.pts < 0).sort((a, b) => a.pts - b.pts);
    $('icPosN').textContent = pos.length; $('icNegN').textContent = neg.length;
    $('icPosTbl').innerHTML = tbl(pos, 'positive');
    $('icNegTbl').innerHTML = tbl(neg, 'negative');
    const p = pos.reduce((a, r) => a + r.pts, 0), n = neg.reduce((a, r) => a + r.pts, 0);
    const idx = indexAt(T);
    $('icPtsTitle').textContent = `${D.label} Points Contribution`;
    $('icPtsSum').innerHTML = `<span class="pos">${sgn(p)}</span> <span class="neg">${sgn(n)}</span> = `
      + `<span class="${cls(p + n)}">${sgn(p + n)}</span>`;
    $('icPtsSum').title = `${D.label} itself: ${sgn(idx.chg)} (${sgn(idx.pct)}%) at ${fmt(idx.price)} — the gap is the fit's error`;
    const max = Math.max(1e-9, ...rows.map((r) => Math.abs(r.pts)));
    $('icFly').innerHTML = butterfly(pos, neg, max);
  }

  function renderAll() {
    renderList();
    renderChart();
    renderTables();
    const sb = $('icScrub');
    sb.max = String(lastT());
    if (!replay) sb.value = String(lastT());
    $('icScrubLbl').textContent = D ? ampm(D.grid[curT()]) || '—' : '—';
  }

  // ── loading ──────────────────────────────────────────────────────────
  async function loadList() {
    try {
      L = await getJSON(`${API}/indices${dateParam() ? '?date=' + dateParam() : ''}`);
      renderList();
    } catch (e) {
      if (e.status === 401) banner(e.message);
    }
  }

  async function loadDay() {
    if (busy) return;
    busy = true;
    $('icUpdated').textContent = 'loading…';
    try {
      const q = new URLSearchParams();
      if (dateParam()) q.set('date', dateParam());
      D = await getJSON(`${API}/day/${st.key}?${q}`);
      banner('');
      if (replay) scrub = Math.min(scrub, lastT());
      renderAll();
    } catch (e) {
      D = null;
      banner(e.status === 401 ? e.message : `${st.key}: ${e.message}`);
      if (chart) { chart.data.datasets = []; chart.update('none'); renderLegend(); }
      ['icPosTbl', 'icNegTbl', 'icFly'].forEach((id) => { $(id).innerHTML = ''; });
      $('icUpdated').textContent = '—';
    } finally {
      busy = false;
    }
  }

  async function pollTail() {
    if (!D || busy || replay || !isLive()) return;
    const since = D.grid[D.grid.length - 1];
    try {
      const T = await getJSON(`${API}/day/${st.key}?since=${since}`);
      if (T.key !== D.key || T.date !== D.date) return;
      // Splice where the answer starts — the server may start before `since`
      // when its newest minute is older than ours — and reload on any doubt.
      const cut = T.grid.length ? D.grid.indexOf(T.grid[0]) : -1;
      const byS = Object.fromEntries(T.stocks.map((x) => [x.s, x]));
      if (cut < 0 || T.stocks.length !== D.stocks.length || D.stocks.some((x) => !byS[x.s])) { await loadDay(); return; }
      D.grid = D.grid.slice(0, cut).concat(T.grid);
      D.index.c = D.index.c.slice(0, cut).concat(T.index.c);
      D.index.prev = T.index.prev ?? D.index.prev;
      for (const x of D.stocks) {
        const y = byS[x.s];
        x.c = x.c.slice(0, cut).concat(y.c);
        x.prev = y.prev ?? x.prev; x.k = y.k;
      }
      D.updated = T.updated; D.source = T.source; D.collector = T.collector;
      renderAll();
    } catch (e) { /* the next refresh retries */ }
  }

  // One clock: the ring counts REFRESH seconds down, then the tail and the list are re-read.
  function ring() {
    const on = st.src === 'live' && marketHours() && !document.hidden;
    $('icRing').classList.toggle('idle', !on);
    $('icRingN').textContent = on ? String(left) : '—';
    const c = 2 * Math.PI * 15.5;
    $('icRingArc').style.strokeDasharray = `${c}`;
    $('icRingArc').style.strokeDashoffset = `${on ? c * (1 - left / REFRESH) : c}`;
  }
  function schedule() {
    clearInterval(tick);
    left = REFRESH; ring();
    tick = setInterval(() => {
      if (!(st.src === 'live' && marketHours() && !document.hidden)) { ring(); return; }
      left -= 1;
      if (left <= 0) { left = REFRESH; pollTail(); loadList(); }
      ring();
    }, 1000);
  }

  // ── replay ───────────────────────────────────────────────────────────
  function setReplay(on) {
    replay = on;
    $('icReplay').checked = on;
    $('icReplayBar').hidden = !on;
    if (!on) { clearInterval(playTimer); playTimer = null; $('icPlay').textContent = '▶'; }
    scrub = on ? Math.min(scrub || 0, lastT()) : lastT();
    $('icScrub').value = String(scrub);
    renderAll();
  }
  function togglePlay() {
    if (playTimer) { clearInterval(playTimer); playTimer = null; $('icPlay').textContent = '▶'; return; }
    if (scrub >= lastT()) scrub = 0;
    $('icPlay').textContent = '⏸';
    playTimer = setInterval(() => {
      scrub++;
      if (scrub >= lastT()) { scrub = lastT(); togglePlay(); }
      $('icScrub').value = String(scrub);
      renderAll();
    }, parseInt($('icSpeed').value, 10));
  }

  // ── wiring ───────────────────────────────────────────────────────────
  function syncControls() {
    document.querySelectorAll('#icModes button').forEach((b) => b.classList.toggle('active', b.dataset.mode === st.mode));
    document.querySelectorAll('#icSrc button').forEach((b) => b.classList.toggle('active', b.dataset.src === st.src));
    $('icDate').hidden = st.src !== 'hist';
    $('icDate').value = st.date || todayIST();
    $('icDate').max = todayIST();
  }

  function wire() {
    $('icModes').addEventListener('click', (e) => {
      const b = e.target.closest('button'); if (!b) return;
      st.mode = b.dataset.mode; save(); syncControls(); renderAll();
    });
    $('icSrc').addEventListener('click', (e) => {
      const b = e.target.closest('button'); if (!b) return;
      st.src = b.dataset.src;
      if (st.src === 'hist' && !st.date) st.date = todayIST();
      save(); syncControls(); setReplay(false); loadList(); loadDay(); schedule();
    });
    $('icDate').addEventListener('change', () => { st.date = $('icDate').value; save(); loadList(); loadDay(); });
    $('icSort').addEventListener('click', () => { st.sort = st.sort === 0 ? 1 : st.sort === 1 ? -1 : 0; save(); renderList(); });
    $('icList').addEventListener('click', (e) => {
      const it = e.target.closest('.ic-item'); if (!it || !it.dataset.key) return;
      st.key = it.dataset.key; save(); history.replaceState(null, '', `#${st.key}`);
      renderList(); loadDay(); schedule();
    });
    $('icReplay').addEventListener('change', () => setReplay($('icReplay').checked));
    $('icPlay').addEventListener('click', togglePlay);
    $('icScrub').addEventListener('input', () => { scrub = parseInt($('icScrub').value, 10); renderAll(); });
    $('icLogicBtn').addEventListener('click', () => { $('icLogic').hidden = false; });
    $('icLogicClose').addEventListener('click', () => { $('icLogic').hidden = true; });
    $('icLogic').addEventListener('click', (e) => { if (e.target.id === 'icLogic') $('icLogic').hidden = true; });
    document.addEventListener('keydown', (e) => {
      if (!replay || e.target.tagName === 'INPUT' && e.target.type !== 'range') return;
      if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
        scrub = Math.max(0, Math.min(lastT(), scrub + (e.key === 'ArrowRight' ? 1 : -1)));
        $('icScrub').value = String(scrub); renderAll(); e.preventDefault();
      }
    });
  }

  function init() {
    // #NIFTY, and the old #contrib/NIFTY links
    const m = location.hash.match(/^#(?:[a-z]+\/)?([A-Z]+)$/);
    if (m) st.key = m[1];
    if (st.src === 'live') st.date = '';
    syncControls();
    wire();
    history.replaceState(null, '', `#${st.key}`);
    renderList();
    schedule();
    loadList();
    loadDay();
  }
  document.addEventListener('DOMContentLoaded', init);
})();
