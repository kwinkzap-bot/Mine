// 📅 Event blackouts (RBI policy days) on /algo — app/utils/event_blackout.py.
// On an event day no intraday algo takes a new entry from the open until `resume_after` minutes
// after the event ends (10:00-10:15 + 30 → trading from 10:45). Exits are never held back.
(function () {
    const API = '/api/algo/event-blackouts';
    const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
    let _last = null;

    function _css() {
        if (document.getElementById('ebStyle')) return;
        const st = document.createElement('style');
        st.id = 'ebStyle';
        st.textContent = `
#ebBanner{display:none;margin:0 0 10px;padding:8px 12px;border-radius:8px;font-size:12.5px;font-weight:600;
  background:var(--ag-msg-err-bg);border:1px solid var(--ag-msg-err-border);color:var(--ag-msg-err-text)}
#ebBanner.eb-later{background:var(--ag-msg-ok-bg);border-color:var(--ag-msg-ok-border);color:var(--ag-msg-ok-text)}
#ebModal{display:none;position:fixed;inset:0;z-index:2000;background:rgba(0,0,0,.45);align-items:center;justify-content:center}
#ebModal .eb-box{background:var(--ag-bg);border:1px solid var(--ag-border);border-radius:10px;box-shadow:var(--ag-shadow);
  width:min(760px,94vw);max-height:86vh;overflow:auto;padding:16px 18px;color:inherit}
#ebModal h3{margin:0 0 4px;font-size:15px}
#ebModal .eb-sub{font-size:12px;color:var(--ag-text-2);margin-bottom:12px;line-height:1.45}
#ebModal .eb-form{display:flex;flex-wrap:wrap;gap:8px;align-items:flex-end;margin-bottom:12px}
#ebModal .eb-form label{display:flex;flex-direction:column;font-size:11px;gap:3px;color:var(--ag-text-2)}
#ebModal .eb-form input{padding:5px 7px;border:1px solid var(--ag-border);border-radius:6px;background:transparent;color:inherit;font-size:12.5px}
#ebModal table{width:100%;border-collapse:collapse;font-size:12.5px}
#ebModal th,#ebModal td{padding:6px 8px;border-bottom:1px solid var(--ag-border-sub);text-align:left}
#ebModal tr.eb-past td{opacity:.5}
#ebModal tr.eb-now td{color:var(--ag-neg);font-weight:700}
#ebModal .eb-msg{font-size:12px;margin-top:6px;min-height:16px}
#ebModal .eb-x{cursor:pointer;border:none;background:none;color:var(--ag-neg);font-size:14px}`;
        document.head.appendChild(st);
    }

    function _today() {
        return new Date(Date.now() + (330 + new Date().getTimezoneOffset()) * 60000).toISOString().slice(0, 10);
    }

    function _banner(d) {
        const el = document.getElementById('ebBanner');
        if (!el) return;
        const ev = d.active || (d.today || [])[0];
        if (!ev) { el.style.display = 'none'; return; }
        const live = !!d.active;
        el.classList.toggle('eb-later', !live);
        el.style.display = 'block';
        el.textContent = live
            ? `📅 ${ev.label} ${ev.start}-${ev.end} — intraday algos take NO new entries until ${ev.until}. Open trades are managed as usual.`
            : `📅 Today: ${ev.label} ${ev.start}-${ev.end} — new entries blocked ${ev.from}-${ev.until}.`;
    }

    function _render(d) {
        _last = d;
        _banner(d);
        const body = document.getElementById('ebRows');
        if (!body) return;
        const today = _today(), act = d.active && d.active.id;
        body.innerHTML = (d.events || []).slice().reverse().map(e => `
            <tr class="${e.id === act ? 'eb-now' : (e.date < today ? 'eb-past' : '')}">
              <td>${esc(e.date)}</td><td>${esc(e.label)}</td><td>${esc(e.start)}-${esc(e.end)}</td>
              <td>${esc(e.from)} → ${esc(e.until)}</td>
              <td><button class="eb-x" title="Remove" onclick="ebRemove('${esc(e.id)}')">✕</button></td>
            </tr>`).join('') || '<tr><td colspan="5" style="color:var(--ag-text-2)">No events yet.</td></tr>';
    }

    async function ebLoad() {
        try {
            const r = await fetch(API, {credentials: 'same-origin'});
            const d = await r.json();
            if (d.success) _render(d);
        } catch (e) { /* the banner is a convenience; the algos read the file themselves */ }
    }

    function _msg(t, bad) {
        const m = document.getElementById('ebMsg');
        if (m) { m.textContent = t; m.style.color = bad ? 'var(--ag-neg)' : 'var(--ag-pos)'; }
    }

    window.ebOpen = function () {
        _css();
        document.getElementById('ebModal').style.display = 'flex';
        _msg('');
        ebLoad();
    };
    window.ebClose = function () { document.getElementById('ebModal').style.display = 'none'; };

    window.ebAdd = async function () {
        const v = id => document.getElementById(id).value;
        const body = {date: v('ebDate'), start: v('ebStart'), end: v('ebEnd'),
                      resume_after: v('ebResume'), label: v('ebLabel'),
                      from_open: document.getElementById('ebFromOpen').checked};
        try {
            const r = await fetch(API, {method: 'POST', credentials: 'same-origin',
                                        headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
            const d = await r.json();
            if (!d.success) return _msg(d.error || 'not saved', true);
            _render(d);
            _msg(`Saved: ${d.event.date} — entries blocked ${d.event.from_open ? 'from the open' : 'from ' + d.event.start} until ` +
                 ((d.events || []).find(e => e.id === d.event.id) || {}).until);
        } catch (e) { _msg(String(e), true); }
    };

    window.ebRemove = async function (id) {
        if (!confirm('Remove this event? The algos will trade normally that day.')) return;
        try {
            const r = await fetch(`${API}/${encodeURIComponent(id)}`, {method: 'DELETE', credentials: 'same-origin'});
            const d = await r.json();
            if (!d.success) return _msg(d.error || 'not removed', true);
            _render(d);
            _msg('Removed.');
        } catch (e) { _msg(String(e), true); }
    };

    document.addEventListener('DOMContentLoaded', () => {
        _css();
        const today = _today();
        const dt = document.getElementById('ebDate');
        if (dt && !dt.value) dt.value = today;
        ebLoad();
        setInterval(ebLoad, 60000);
    });
})();
