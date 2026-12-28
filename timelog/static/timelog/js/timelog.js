// Kategorie: wybrany kolor od razu barwi zaznaczoną ikonę w tym samym formularzu.
document.addEventListener('change', (event) => {
    const input = event.target;
    if (input.name !== 'color' || !input.form) return;
    input.form.style.setProperty('--tl-color', 'var(--cat-' + input.value + ')');
});

// Zmiana aktywności z HA lub telefonu, także gdy poprzednio stoper stał.
(function () {
    const panel = document.querySelector('[data-tl-state]');
    if (!panel) return;
    const since = panel.querySelector('[data-tl-since]')?.dataset.tlSince;
    let editing = false;
    document.getElementById('add-category')?.form.addEventListener('input', () => { editing = true; });
    async function refresh() {
        if (document.hidden || editing || !navigator.onLine) return;
        try {
            const response = await fetch(panel.dataset.tlState, {cache: 'no-store'});
            if (!response.ok) return;
            const {running} = await response.json();
            if (!editing && (String(running?.category ?? '') !== panel.dataset.tlCategory ||
                    (running && Date.parse(running.since) !== Date.parse(since)))) {
                location.reload();
            }
        } catch { /* Sprawdzimy ponownie po odzyskaniu połączenia. */ }
    }
    setInterval(refresh, 20000);
    document.addEventListener('visibilitychange', refresh);
})();

// Harmonogram: licznik biegnącego stopera ([data-tl-since] = początek w ISO).
(function () {
    const counters = document.querySelectorAll('[data-tl-since]');
    if (!counters.length) return;

    function format(seconds) {
        const h = Math.floor(seconds / 3600);
        const m = Math.floor(seconds % 3600 / 60);
        const s = seconds % 60;
        return h + ':' + String(m).padStart(2, '0') + ':' + String(s).padStart(2, '0');
    }

    function tick() {
        const now = Date.now();
        counters.forEach((el) => {
            const since = Date.parse(el.dataset.tlSince);
            if (!Number.isNaN(since)) el.textContent = format(Math.max(0, Math.floor((now - since) / 1000)));
        });
    }

    tick();
    setInterval(tick, 1000);
    // Telefon wybudzony po godzinie: odśwież, żeby lista i pasek nie były sprzed godziny.
    let hiddenAt = null;
    document.addEventListener('visibilitychange', () => {
        if (document.hidden) hiddenAt = Date.now();
        else if (hiddenAt && Date.now() - hiddenAt > 10 * 60 * 1000) location.reload();
    });
})();
