(() => {
    'use strict';
    const picker = document.querySelector('[data-cost-picker]');
    const options = [...picker.querySelectorAll('[data-total]')];
    const selectedOnly = picker.querySelector('.fd-selected');
    const search = picker.querySelector('input[type="search"]');
    const money = new Intl.NumberFormat('pl-PL', { style: 'currency', currency: 'PLN' });
    const normalize = (s) => s.toLocaleLowerCase('pl').trim();

    function updateTotals() {
        const selected = options.filter((input) => input.checked);
        // Dodajemy całkowite grosze, nie zaokrąglone wartości z rankingu.
        const cents = selected.reduce((sum, input) => sum + Math.round(Number(input.dataset.total) * 100), 0);
        picker.querySelector('[data-cost-total]').textContent = money.format(cents / 100);
        picker.querySelector('[data-cost-count]').textContent = 'Wybrano: ' + selected.length;
        const url = new URL(location.href);
        url.searchParams.delete('cost_category');
        if (!selected.length) url.searchParams.append('cost_category', '');
        selected.forEach((input) => url.searchParams.append('cost_category', input.value));
        history.replaceState(history.state, '', url);
        document.querySelectorAll('.fd-arrow').forEach((link) => {
            const month = new URL(link.href).searchParams.get('month');
            url.searchParams.set('month', month);
            link.href = url.href;
        });
        const next = document.querySelector('.u-account-switch input[name="next"]');
        if (next) next.value = location.pathname + location.search;
    }

    picker.querySelector('.fd-picker-tools').hidden = false;
    selectedOnly.hidden = false;
    picker.addEventListener('change', (event) => {
        if (event.target.type !== 'checkbox') return;
        updateTotals();
        filterChoices();
    });
    picker.querySelector('[data-cost-clear]').addEventListener('click', () => {
        options.forEach((input) => { input.checked = false; });
        selectedOnly.setAttribute('aria-pressed', 'false');
        search.value = '';
        filterChoices();
        updateTotals();
    });
    function filterChoices() {
        const term = normalize(search.value);
        const checked = selectedOnly.getAttribute('aria-pressed') === 'true';
        let matches = 0;
        for (const input of options) {
            const show = (!checked || input.checked) && normalize(input.value).includes(term);
            input.closest('label').hidden = !show;
            if (show) matches++;
        }
        picker.querySelector('[data-cost-empty]').hidden = matches > 0;
    }
    search.addEventListener('input', filterChoices);
    selectedOnly.addEventListener('click', () => {
        selectedOnly.setAttribute('aria-pressed', String(selectedOnly.getAttribute('aria-pressed') !== 'true'));
        filterChoices();
    });

    const activity = document.querySelector('[data-activity]');
    const kinds = activity.querySelector('.fd-kinds');
    if (!kinds) return;
    kinds.hidden = false;
    kinds.addEventListener('click', (event) => {
        const filter = event.target.closest('[data-kind]');
        if (!filter) return;
        const kind = filter.dataset.kind;
        kinds.querySelectorAll('button').forEach((button) => {
            button.setAttribute('aria-pressed', String(button === filter));
        });
        activity.querySelectorAll('[data-activity-kind]').forEach((item) => {
            item.hidden = Boolean(kind && item.dataset.activityKind !== kind);
        });
        activity.querySelector('[data-activity-empty]').hidden = !!activity.querySelector('[data-activity-kind]:not([hidden])');
    });
})();
