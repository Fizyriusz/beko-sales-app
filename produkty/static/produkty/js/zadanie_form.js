document.addEventListener('DOMContentLoaded', function() {
    const availableProductsContainer = document.getElementById('available-products');
    const selectedProductsContainer = document.getElementById('selected-products');
    const productFilter = document.getElementById('product-filter');
    const form = productFilter ? productFilter.closest('form') : null;

    // Lista produktow przychodzi z serwera juz posortowana po modelu.
    // Przy przenoszeniu wstawiamy element w odpowiednie miejsce, zamiast
    // sortowac i przebudowywac cala liste (to bylo wolne przy tysiacach produktow).
    const collator = new Intl.Collator('pl');

    function insertSorted(container, item) {
        const text = item.textContent;
        const children = container.children;
        let lo = 0, hi = children.length;
        while (lo < hi) {
            const mid = (lo + hi) >> 1;
            if (collator.compare(children[mid].textContent, text) <= 0) lo = mid + 1; else hi = mid;
        }
        container.insertBefore(item, children[lo] || null);
    }

    function matchesFilter(item) {
        const filterText = productFilter.value.trim().toLowerCase();
        return filterText === '' || item.textContent.toLowerCase().includes(filterText);
    }

    function applyFilter() {
        Array.from(availableProductsContainer.children).forEach(item => {
            item.style.display = matchesFilter(item) ? '' : 'none';
        });
    }

    function onListClick(event) {
        const item = event.target.closest('.list-group-item');
        if (!item) return;
        event.preventDefault();
        const toSelected = item.parentElement === availableProductsContainer;
        const target = toSelected ? selectedProductsContainer : availableProductsContainer;
        insertSorted(target, item);
        item.style.display = toSelected || matchesFilter(item) ? '' : 'none';
    }

    if (availableProductsContainer && selectedProductsContainer && productFilter) {
        availableProductsContainer.addEventListener('click', onListClick);
        selectedProductsContainer.addEventListener('click', onListClick);
        productFilter.addEventListener('input', applyFilter);
        applyFilter();
    }

    if (form && selectedProductsContainer) {
        form.addEventListener('submit', function() {
            // Usun stare ukryte pola i dodaj po jednym dla kazdego wybranego produktu.
            form.querySelectorAll('input[type="hidden"][name="produkty"]').forEach(el => el.remove());
            Array.from(selectedProductsContainer.children).forEach(item => {
                const input = document.createElement('input');
                input.type = 'hidden';
                input.name = 'produkty';
                input.value = item.dataset.value;
                form.appendChild(input);
            });
        });
    }


    // Pokazywanie sekcji zaleznie od typu zadania.
    // Sekcje sa tylko ukrywane (display:none), a nie usuwane z formularza,
    // wiec zapisane wartosci nie sa kasowane przy zapisie.
    const typSelect = document.getElementById('id_typ');
    const sekcjaProgi = document.getElementById('sekcja-progi');
    const sekcjaMix = document.getElementById('sekcja-mix');
    const poleMnoznik = document.getElementById('pole-mnoznik');
    const sekcjaSda = document.getElementById('sekcja-sda');
    const sekcjaProdukty = document.getElementById('sekcja-produkty');
    const infoZestaw = document.getElementById('info-zestaw');
    const progiJednostka = document.getElementById('progi-jednostka');

    function przelaczSekcje() {
        if (!typSelect) return;
        const typ = typSelect.value;
        const sda = typ === 'SDA_PUNKTY';
        const zestaw = typ === 'ZESTAW';
        const pokazProgi = typ !== 'MIX_MNOZNIK' && !sda;
        const pokazMix = typ === 'MIX_MNOZNIK' || typ === 'MIX_PROWIZJA';
        const pokazMnoznik = typ === 'MIX_MNOZNIK';

        // SDA ma wlasna tabele modeli (wklejana z maila), wiec wybierak produktow jest zbedny.
        if (sekcjaSda) sekcjaSda.style.display = sda ? '' : 'none';
        if (sekcjaProdukty) sekcjaProdukty.style.display = sda ? 'none' : '';
        if (infoZestaw) infoZestaw.style.display = zestaw ? '' : 'none';
        if (progiJednostka) progiJednostka.textContent = zestaw ? '(progi liczone w zestawach)' : '';

        if (sekcjaProgi) sekcjaProgi.style.display = pokazProgi ? '' : 'none';
        if (sekcjaMix) sekcjaMix.style.display = pokazMix ? '' : 'none';
        if (poleMnoznik) poleMnoznik.style.display = pokazMnoznik ? '' : 'none';
    }

    if (typSelect) {
        typSelect.addEventListener('change', przelaczSekcje);
        przelaczSekcje();
    }
});
