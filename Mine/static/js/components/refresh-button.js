/* rfSpin(btn, work): the shared refresh icon (css/components/refresh-button.css) turns into its loader until `work`,
 * a promise, settles; at least half a second, so a quick load is still seen. Returns `work`. A button its own code
 * disables while loading needs no call: the loader shows by itself, and every press shows it for that half second. */
window.rfSpin = function (btn, work) {
    if (!btn) return work;
    const run = btn._rfRun = {};
    btn.classList.add('rf-busy');
    btn.setAttribute('aria-busy', 'true');
    Promise.all([Promise.resolve(work).catch(() => {}), new Promise(r => setTimeout(r, 500))]).then(() => {
        if (btn._rfRun !== run) return;         // pressed again meanwhile: the newer load ends it
        btn.classList.remove('rf-busy');
        btn.removeAttribute('aria-busy');
    });
    return work;
};
document.addEventListener('click', e => {
    const btn = e.target.closest && e.target.closest('.rf-btn:not(.rf-idle)');
    if (btn && !btn.disabled) rfSpin(btn);
}, true);
