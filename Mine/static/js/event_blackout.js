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
#ebModal{display:none;position:fixed;inset:0;z-index:100000000;background:rgba(15,23,42,.55);backdrop-filter:blur(2px);
  align-items:center;justify-content:center;padding:16px}
#ebModal .eb-box{background:var(--color-surface,var(--color-bg,#fff));color:var(--color-text,#111827);
  border:1px solid var(--color-border,#e5e7eb);border-radius:14px;box-shadow:0 24px 60px rgba(0,0,0,.35);
  width:min(820px,96vw);max-height:90vh;display:flex;flex-direction:column;overflow:hidden;font-size:12.5px}
#ebModal .eb-hdr{display:flex;align-items:flex-start;gap:12px;padding:14px 18px;border-bottom:1px solid var(--color-border,#e5e7eb)}
#ebModal .eb-hdr-ic{flex:none;width:34px;height:34px;border-radius:9px;display:flex;align-items:center;justify-content:center;
  font-size:17px;background:rgba(245,158,11,.14)}
#ebModal h3{margin:0 0 3px;font-size:15px;font-weight:700}
#ebModal .eb-sub{font-size:12px;color:var(--color-text-2,#6b7280);line-height:1.45}
#ebModal .eb-close{margin-left:auto;flex:none;width:30px;height:30px;border-radius:50%;border:1px solid var(--color-border,#e5e7eb);
  background:transparent;color:inherit;cursor:pointer;font-size:12px}
#ebModal .eb-close:hover{background:rgba(0,0,0,.06)}
#ebModal .eb-body{overflow-y:auto;padding:14px 18px 18px;display:flex;flex-direction:column;gap:14px}
#ebModal .eb-sec{border:1px solid var(--color-border,#e5e7eb);border-radius:10px;padding:11px 13px}
#ebModal .eb-sec-h{font-size:12px;font-weight:700;text-transform:uppercase;letter-spacing:.04em;margin-bottom:9px}
#ebModal .eb-sec-h span{display:block;margin-top:2px;font-weight:400;text-transform:none;letter-spacing:0;font-size:11.5px;color:var(--color-text-2,#6b7280)}
#ebModal .eb-allow{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:7px}
#ebModal .eb-sw{display:flex;align-items:center;gap:9px;padding:7px 10px;border:1px solid var(--color-border,#e5e7eb);border-radius:8px;
  cursor:pointer;user-select:none;white-space:nowrap;min-width:0}
#ebModal .eb-sw.on{border-color:rgba(22,163,74,.45);background:rgba(22,163,74,.07)}
#ebModal .eb-sw input{display:none}
#ebModal .eb-sw i{position:relative;flex:none;width:30px;height:16px;border-radius:9px;background:#cbd5e1;transition:background .15s}
#ebModal .eb-sw i:after{content:'';position:absolute;top:2px;left:2px;width:12px;height:12px;border-radius:50%;background:#fff;
  box-shadow:0 1px 2px rgba(0,0,0,.25);transition:left .15s}
#ebModal .eb-sw input:checked + i{background:#16a34a}
#ebModal .eb-sw input:checked + i:after{left:16px}
#ebModal .eb-sw em{font-style:normal;overflow:hidden;text-overflow:ellipsis}
#ebModal .eb-sw small{margin-left:auto;flex:none;font-size:10px;font-weight:700;padding:1px 6px;border-radius:5px;
  color:#dc2626;background:rgba(220,38,38,.1)}
#ebModal .eb-sw.on small{color:#16a34a;background:rgba(22,163,74,.12)}
#ebModal .eb-form{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:9px 10px;align-items:end}
#ebModal .eb-form label{display:flex;flex-direction:column;gap:4px;font-size:11px;font-weight:600;color:var(--color-text-2,#6b7280)}
#ebModal .eb-form .eb-wide{grid-column:span 2}
#ebModal .eb-form input[type=date],#ebModal .eb-form input[type=time],#ebModal .eb-form input[type=number],#ebModal .eb-form input[type=text]{
  width:100%;box-sizing:border-box;height:32px;padding:4px 8px;border:1px solid var(--color-border,#d1d5db);border-radius:7px;
  background:transparent;color:inherit;font-size:12.5px}
#ebModal .eb-form .eb-chk{flex-direction:row;align-items:center;gap:6px;height:32px;font-size:12px;color:inherit}
#ebModal .eb-add{height:32px;border:none;border-radius:7px;background:#2563eb;color:#fff;font-weight:700;cursor:pointer;font-size:12.5px}
#ebModal .eb-add:hover{background:#1d4ed8}
#ebModal .eb-msg{font-size:12px;margin-top:8px;min-height:0}
#ebModal .eb-msg:empty{display:none}
#ebModal .eb-tbl{max-height:260px;overflow-y:auto;border-radius:7px}
#ebModal table{width:100%;border-collapse:collapse;font-size:12.5px}
#ebModal th{position:sticky;top:0;background:var(--color-surface,var(--color-bg,#fff));text-align:left;font-size:10.5px;
  text-transform:uppercase;letter-spacing:.05em;color:var(--color-text-2,#6b7280);padding:6px 8px;border-bottom:1px solid var(--color-border,#e5e7eb)}
#ebModal td{padding:6px 8px;border-bottom:1px solid var(--color-border-sub,rgba(0,0,0,.06))}
#ebModal tr.eb-past td{opacity:.5}
#ebModal tr.eb-now td{color:#dc2626;font-weight:700}
#ebModal .eb-x{cursor:pointer;border:none;background:none;color:#dc2626;font-size:14px}
@media (max-width:640px){#ebModal .eb-allow{grid-template-columns:repeat(2,minmax(0,1fr))}
  #ebModal .eb-form{grid-template-columns:repeat(2,minmax(0,1fr))}}`;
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
        const ok = (d.groups || []).filter(g => (d.allow || {})[g.key]).map(g => g.label);
        const exc = ok.length ? ` Allowed to trade: ${ok.join(', ')}.` : '';
        el.textContent = (live
            ? `📅 ${ev.label} ${ev.start}-${ev.end} — intraday algos take NO new entries until ${ev.until}. Open trades are managed as usual.`
            : `📅 Today: ${ev.label} ${ev.start}-${ev.end} — new entries blocked ${ev.from}-${ev.until}.`) + exc;
    }

    function _renderAllow(d) {
        const el = document.getElementById('ebAllow');
        if (!el || !d.groups) return;
        const a = d.allow || {};
        el.innerHTML = d.groups.map(g => `
            <label class="eb-sw ${a[g.key] ? 'on' : ''}" title="${a[g.key] ? 'Trades through RBI windows' : 'No new entry inside RBI windows'}">
              <input type="checkbox" ${a[g.key] ? 'checked' : ''} onchange="ebAllow('${esc(g.key)}', this.checked)"><i></i>
              <em>${esc(g.label)}</em><small>${a[g.key] ? 'ALLOWED' : 'BLOCKED'}</small></label>`).join('');
    }

    window.ebAllow = async function (key, on) {
        try {
            const r = await fetch(API, {method: 'POST', credentials: 'same-origin',
                                        headers: {'Content-Type': 'application/json'}, body: JSON.stringify({allow: {[key]: on}})});
            const d = await r.json();
            if (!d.success) { _msg(d.error || 'not saved', true); return ebLoad(); }
            _render(d);
            const g = (d.groups || []).find(x => x.key === key);
            _msg(`${g ? g.label : key}: ${on ? 'trades on RBI days (no blackout)' : 'blocked inside RBI windows'} — from its next entry, no restart.`);
        } catch (e) { _msg(String(e), true); ebLoad(); }
    };

    function _render(d) {
        _last = d;
        _banner(d);
        _renderAllow(d);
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
