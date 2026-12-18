/* Lista spiżarni: wyszukiwanie na żywo, filtry, sortowanie, grupowanie,
 * układ Lista/Kafelki i panel szczegółów pobierany po otwarciu.
 *
 * Wiersze (pantry_row.html) niosą dane w atrybutach data-*: flagi stanu,
 * kategorię, tekst do wyszukiwania i klucze sortowania. Kafelek #product-N
 * jest treścią panelu szczegółów, pobieraną na żądanie. Formularze wysyłają się
 * w tle (app-actions.js, data-partial); po podmianie fragmentów filtry
 * nakładamy jeszcze raz (zdarzenie partial:swapped).
 *
 * Bez JavaScriptu pasek filtrów to zwykły formularz GET (q, status, category).
 */
(function () {
    'use strict';

    let list = document.querySelector('[data-pantry-list]');
    const brandGroups = document.querySelector('[data-brand-group-tools]');
    const toolbar = brandGroups || document.querySelector('[data-pantry-toolbar]');
    if (!toolbar) {
        return;
    }

    const STORAGE_KEY = 'spizarnia-lista';
    const SERVER_STATUS = { low: 'buy', jednorazowe: 'oneoff' };
    const select = (selector, scope = document) => scope.querySelector(selector);
    const selectAll = (selector, scope = document) => [...scope.querySelectorAll(selector)];

    const searchInput = select('[data-filter-search]', toolbar);
    const sortSelect = select('[data-filter-sort]', toolbar);
    const groupedBox = select('[data-filter-grouped]', toolbar);
    const resultLine = select('[data-filter-result]', toolbar);
    const serverClear = select('[data-server-clear]', toolbar);
    let flatSection = list?.querySelector('[data-flat-section]');
    let flatRows = list?.querySelector('[data-flat-rows]');
    let flatTiles = list?.querySelector('[data-flat-tiles]');
    let emptyState = list?.querySelector('[data-filter-empty]');
    const detail = document.querySelector('[data-pantry-detail]');
    const detailBody = detail ? select('[data-pantry-detail-body]', detail) : null;
    const detailTitle = detail ? select('#pantry-detail-title', detail) : null;

    function loadSaved() {
        try {
            return JSON.parse(window.localStorage.getItem(STORAGE_KEY) || '{}') || {};
        } catch (error) {
            return {};
        }
    }

    function save() {
        if (brandGroups) return;
        try {
            window.localStorage.setItem(STORAGE_KEY, JSON.stringify({
                status: serverClear ? '' : state.status, categories: serverClear ? [] : [...state.categories], sort: state.sort,
                grouped: state.grouped,
            }));
        } catch (error) {
            // Tryb prywatny - ustawienia po prostu się nie zapamiętają.
        }
    }

    const saved = loadSaved();
    const params = new URLSearchParams(window.location.search);
    const serverStatus = params.get('status');
    const serverCategory = params.get('category');
    const state = {
        q: (searchInput?.value || '').trim().toLocaleLowerCase('pl'),
        status: serverClear ? (SERVER_STATUS[serverStatus] ?? serverStatus ?? '') : (saved.status || ''),
        categories: new Set(serverClear ? (serverCategory ? [serverCategory] : []) : (saved.categories || [])),
        sort: [...(sortSelect?.options || [])].some((option) => option.value === saved.sort) ? saved.sort : 'category',
        grouped: saved.grouped !== false,
    };

    // Kolejność z serwera (kategorie w ustalonym porządku) - dla sortowania „kategorie”.
    const homeIndex = new Map();
    const homeSection = new Map();
    function indexRows() {
        homeIndex.clear();
        homeSection.clear();
        if (!list) {
            return;
        }
        selectAll('[data-pantry-row]', list).forEach((row, index) => {
            homeIndex.set(row.dataset.pantryRow, index);
            homeSection.set(row.dataset.pantryRow, row.closest('[data-section]')?.dataset.section || '');
        });
    }
    indexRows();

    const cardOf = (id) => document.getElementById(`product-${id}`);
    const sectionOf = (key) => select(`[data-section="${CSS.escape(key)}"]`, list);

    function plural(count, one, few, many) {
        if (count === 1) {
            return one;
        }
        const tens = count % 100;
        return count % 10 >= 2 && count % 10 <= 4 && (tens < 12 || tens > 14) ? few : many;
    }

    function matches(row) {
        const flags = (row.dataset.flags || '').split(' ');
        if (state.status && !flags.includes(state.status)) {
            return false;
        }
        if (state.categories.size && !state.categories.has(row.dataset.category)) {
            return false;
        }
        if (state.q) {
            const words = state.q.split(/\s+/).filter(Boolean);
            const haystack = `${row.dataset.search || ''} ${row.dataset.name || ''}`;
            return words.every((word) => haystack.includes(word));
        }
        return true;
    }

    const SORTS = {
        category: (row) => homeIndex.get(row.dataset.pantryRow) ?? 0,
        name: (row) => row.dataset.name || '',
        stock: (row) => Number(row.dataset.daysLeft || 9999),
        expires: (row) => row.dataset.expires || '9999',
        buy: (row) => row.dataset.buy || '9999',
        last: (row) => row.dataset.last || '0000',
        usage: (row) => Number(row.dataset.usage || 0),
        price: (row) => Number(row.dataset.priceChange || 0),
    };
    const DESCENDING = new Set(['last', 'usage', 'price']);

    function compare(a, b) {
        const key = SORTS[state.sort] || SORTS.category;
        const left = key(a);
        const right = key(b);
        let result;
        if (typeof left === 'number') {
            result = left - right;
        } else {
            result = String(left).localeCompare(String(right), 'pl');
        }
        if (DESCENDING.has(state.sort)) {
            result = -result;
        }
        return result || SORTS.category(a) - SORTS.category(b);
    }

    function placeRows() {
        const rows = selectAll('[data-pantry-row]', list);
        const tails = new Map();
        function place(node, target) {
            const previous = tails.get(target);
            const next = previous ? previous.nextElementSibling : target.firstElementChild;
            if (next !== node) target.insertBefore(node, next);
            tails.set(target, node);
        }
        rows.sort(compare);
        rows.forEach((row) => {
            const id = row.dataset.pantryRow;
            const section = sectionOf(homeSection.get(id));
            const rowsHome = state.grouped ? select('[data-section-rows]', section) : flatRows;
            const tilesHome = state.grouped ? select('[data-section-tiles]', section) : flatTiles;
            place(row, rowsHome);
            const card = cardOf(id);
            if (card && id !== openCardId) {
                place(card, tilesHome);
            }
        });
    }

    function apply(reorder = false) {
        if (!list) {
            if (resultLine) resultLine.textContent = '0 produktów';
            if (serverClear) save();
            return;
        }
        if (brandGroups) {
            return;
        }
        const total = homeIndex.size;
        let visible = 0;
        if (reorder) placeRows();
        selectAll('[data-pantry-row]', list).forEach((row) => {
            const show = matches(row);
            row.hidden = !show;
            const card = cardOf(row.dataset.pantryRow);
            if (card && card.id !== `product-${openCardId}`) {
                card.hidden = !show;
            }
            if (show) {
                visible += 1;
            }
        });
        selectAll('[data-section]', list).forEach((section) => {
            const count = selectAll('[data-pantry-row]', section).filter((row) => !row.hidden).length;
            const counter = select('[data-section-count]', section);
            if (counter) {
                counter.textContent = String(count);
            }
            section.hidden = !state.grouped || count === 0;
        });
        flatSection.hidden = state.grouped || visible === 0;
        emptyState.hidden = visible > 0;
        const filtered = state.q || state.status || state.categories.size;
        resultLine.textContent = filtered && (!serverClear || visible !== total)
            ? `${visible} z ${total} ${plural(total, 'produktu', 'produktów', 'produktów')}`
            : `${total} ${plural(total, 'produkt', 'produkty', 'produktów')}`;
        selectAll('[data-filter-clear]').forEach((button) => {
            button.hidden = !filtered;
        });
        selectAll('[data-filter-status]', toolbar).forEach((chip) => {
            const active = chip.dataset.filterStatus === state.status;
            chip.classList.toggle('is-active', active);
            chip.setAttribute('aria-pressed', String(active));
        });
        selectAll('[data-filter-category]', toolbar).forEach((chip) => {
            const active = state.categories.has(chip.dataset.filterCategory);
            chip.classList.toggle('is-active', active);
            chip.setAttribute('aria-pressed', String(active));
        });
        selectAll('[data-preset]').forEach((item) => {
            item.classList.toggle('is-active', item.dataset.preset === state.status);
        });
        if (sortSelect.value !== state.sort) {
            sortSelect.value = state.sort;
        }
        const extraCount = select('[data-filter-extra-count]', toolbar);
        const extra = state.categories.size + (['undated', 'nobarcode', 'ok', 'oneoff'].includes(state.status) ? 1 : 0);
        if (extraCount) { extraCount.textContent = extra ? `· aktywne: ${extra}` : ''; }
        groupedBox.checked = state.grouped;
        save();
    }

    // --- zdarzenia paska filtrów ------------------------------------------
    toolbar.addEventListener('submit', (event) => {
        if (!serverClear) {
            event.preventDefault();
            return;
        }
        const chip = event.submitter;
        if (chip?.name && chip.value && chip.value === params.get(chip.name)) {
            chip.value = '';
        }
    });
    let searchTimer = null;
    searchInput?.addEventListener('input', () => {
        if (params.get('q')) {
            if (!searchInput.value) toolbar.requestSubmit();
            return;
        }
        window.clearTimeout(searchTimer);
        searchTimer = window.setTimeout(() => {
            state.q = searchInput.value.trim().toLocaleLowerCase('pl');
            apply();
        }, 120);
    });
    toolbar.addEventListener('click', (event) => {
        if (serverClear) return;
        const statusChip = event.target.closest('[data-filter-status]');
        const categoryChip = event.target.closest('[data-filter-category]');
        if (statusChip) {
            event.preventDefault();
            const value = statusChip.dataset.filterStatus;
            state.status = state.status === value ? '' : value;
            apply();
        } else if (categoryChip) {
            event.preventDefault();
            const value = categoryChip.dataset.filterCategory;
            if (state.categories.has(value)) {
                state.categories.delete(value);
            } else {
                state.categories.add(value);
            }
            apply();
        }
    });
    sortSelect?.addEventListener('change', () => {
        state.sort = sortSelect.value;
        apply(true);
    });
    groupedBox?.addEventListener('change', () => {
        state.grouped = groupedBox.checked;
        apply(true);
    });
    document.addEventListener('click', (event) => {
        const clear = event.target.closest('[data-filter-clear]');
        if (clear) {
            event.preventDefault();
            if (serverClear) {
                serverClear.click();
                return;
            }
            state.q = '';
            state.status = '';
            state.categories.clear();
            if (searchInput) {
                searchInput.value = '';
            }
            apply();
            return;
        }
        const preset = event.target.closest('[data-preset]');
        if (preset && !brandGroups) {
            if (serverClear) {
                if (preset.dataset.preset === state.status) {
                    event.preventDefault();
                    serverClear.click();
                }
                return;
            }
            event.preventDefault();
            state.status = state.status === preset.dataset.preset ? '' : preset.dataset.preset;
            apply();
            searchInput?.scrollIntoView({ block: 'center' });
        }
    });

    // Zmiana daty w wierszu („Ważne do…”) zapisuje się od razu.
    document.addEventListener('change', (event) => {
        const field = event.target.closest('[data-autosubmit]');
        if (field && field.value && field.form) {
            field.form.requestSubmit();
        }
    });

    // --- panel szczegółów ---------------------------------------------------
    let openCardId = null;
    let detailRequest = null;

    function returnCard() {
        detailRequest?.abort();
        detailRequest = null;
        openCardId = null;
        detailBody.replaceChildren();
    }

    function openDetail(id) {
        const opener = list && select(`[data-open-detail="${CSS.escape(id)}"]`, list);
        if (!opener || !detailBody || list.dataset.layout !== 'list' || !window.bootstrap?.Offcanvas) {
            return false;
        }
        returnCard();
        const wide = window.matchMedia('(min-width: 768px)').matches;
        detail.classList.toggle('offcanvas-bottom', !wide);
        detail.classList.toggle('offcanvas-end', wide);
        openCardId = id;
        detailTitle.textContent = select('.pt-name', opener)?.textContent.trim() || 'Szczegóły';
        const status = document.createElement('p');
        status.setAttribute('role', 'status');
        status.className = 'text-muted p-3';
        status.textContent = 'Wczytywanie szczegółów…';
        detailBody.replaceChildren(status);
        window.bootstrap.Offcanvas.getOrCreateInstance(detail).show();
        const controller = new AbortController();
        detailRequest = controller;
        fetch(opener.href, {
            headers: { 'X-Pantry-Detail': '1' },
            credentials: 'same-origin',
            signal: controller.signal,
        }).then(async (response) => {
            if (!response.ok || response.redirected) throw new Error('Brak szczegółów');
            const doc = new DOMParser().parseFromString(await response.text(), 'text/html');
            const card = doc.getElementById(`product-${id}`);
            if (!card) throw new Error('Brak szczegółów');
            if (detailRequest === controller) detailBody.replaceChildren(card);
        }).catch(() => {
            if (detailRequest !== controller || controller.signal.aborted) return;
            const retry = document.createElement('a');
            retry.href = opener.href;
            retry.textContent = 'Otwórz szczegóły produktu';
            status.replaceChildren('Nie udało się wczytać panelu. ', retry);
        });
        return true;
    }

    document.addEventListener('click', (event) => {
        const opener = event.target.closest('[data-open-detail]');
        if (opener && list?.contains(opener) && !event.defaultPrevented && !event.metaKey && !event.ctrlKey
            && !event.altKey && !event.shiftKey && openDetail(opener.dataset.openDetail)) {
            event.preventDefault();
        }
    });
    detail?.addEventListener('hide.bs.offcanvas', (event) => {
        // Zachowaj formularz do czasu wysłania zmian z kolejki steppera.
        if (select('[data-manual-movement-form][data-submitting]', detail)) event.preventDefault();
    });
    detail?.addEventListener('hidden.bs.offcanvas', returnCard);

    document.addEventListener('partial:swapped', () => {
        const refreshedList = select('[data-pantry-list]');
        if (refreshedList !== list) {
            const detailId = openCardId;
            if (detailBody) returnCard();
            list = refreshedList;
            flatSection = list?.querySelector('[data-flat-section]');
            flatRows = list?.querySelector('[data-flat-rows]');
            flatTiles = list?.querySelector('[data-flat-tiles]');
            emptyState = list?.querySelector('[data-filter-empty]');
            indexRows();
            if (detailId && !openDetail(detailId)) {
                window.bootstrap.Offcanvas.getInstance(detail)?.hide();
            }
        }
        apply(true);
    });

    apply(!state.grouped || state.sort !== 'category');
})();
