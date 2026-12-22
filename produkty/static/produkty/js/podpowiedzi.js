// Podpowiedzi modeli. Lista modeli pobierana raz, filtrowanie w przegladarce.
// podpowiedzi(input, {wybrano, wolnyWpis}) - wybrano(model) po kliknieciu lub Enter.
window.podpowiedzi = function (input, opcje) {
    const MAKS = 12;
    let modele = null;
    let widoczne = [];
    let aktywny = 0;
    let ramka = null;

    // Porownanie bez spacji i myslnikow: "akz9s8260" znajdzie "AKZ9S 8260 FB".
    const norm = t => t.toUpperCase().replace(/[\s\-\/.]/g, '');

    const gotowe = fetch(input.dataset.url, {credentials: 'same-origin'})
        .then(r => { if (!r.ok || r.redirected) throw new Error(r.status); return r.json(); })
        .then(d => { modele = d.map(m => ({model: m[0], marka: m[1], klucz: norm(m[0])})); pokaz(); })
        .catch(() => { modele = []; pokaz(); });

    function zamknij() {
        if (ramka) ramka.remove();
        ramka = null;
        widoczne = [];
    }

    function wybierz(model) {
        zamknij();
        opcje.wybrano(model);
    }

    function pokaz() {
        const q = norm(input.value);
        zamknij();
        if (q.length < 2 || modele === null || document.activeElement !== input) return;
        const poczatek = [], srodek = [];
        modele.forEach(m => {
            const i = m.klucz.indexOf(q);
            if (i === 0) poczatek.push(m); else if (i > 0) srodek.push(m);
        });
        widoczne = poczatek.concat(srodek).slice(0, MAKS).map(m => ({model: m.model, opis: m.marka}));
        if (opcje.wolnyWpis && !modele.some(m => m.klucz === q)) {
            widoczne.push({model: input.value.trim().toUpperCase(), opis: 'nie ma w bazie, dodaj tak jak wpisano'});
        }
        if (!widoczne.length) return;
        aktywny = 0;
        ramka = document.createElement('div');
        ramka.className = 'autocomplete-suggestions duze';
        widoczne.forEach((w, i) => {
            const el = document.createElement('div');
            el.className = 'autocomplete-suggestion' + (i === aktywny ? ' active' : '');
            const nazwa = document.createElement('strong');
            nazwa.textContent = w.model;
            el.appendChild(nazwa);
            el.appendChild(document.createTextNode(w.opis ? '  ' + w.opis : ''));
            // mousedown zamiast click: pole nie traci fokusu przed wyborem.
            el.addEventListener('mousedown', e => { e.preventDefault(); wybierz(w.model); });
            ramka.appendChild(el);
        });
        input.parentNode.appendChild(ramka);
    }

    input.addEventListener('input', pokaz);
    input.addEventListener('focus', pokaz);
    input.addEventListener('blur', zamknij);
    input.addEventListener('keydown', e => {
        if (e.key === 'Enter') {
            // Enter wybiera podpowiedz, nigdy nie wysyla formularza w polowie pisania.
            e.preventDefault();
            if (widoczne.length) wybierz(widoczne[aktywny].model);
        } else if (e.key === 'Escape') {
            zamknij();
        } else if ((e.key === 'ArrowDown' || e.key === 'ArrowUp') && ramka) {
            e.preventDefault();
            aktywny = (aktywny + (e.key === 'ArrowDown' ? 1 : -1) + widoczne.length) % widoczne.length;
            [...ramka.children].forEach((el, i) => el.classList.toggle('active', i === aktywny));
            ramka.children[aktywny].scrollIntoView({block: 'nearest'});
        }
    });

    return {gotowe, znajdz: t => (modele || []).find(m => m.klucz === norm(t))};
};
