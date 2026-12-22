// Rejestracja sprzedazy: lista wybranych modeli z liczba sztuk.
// Zrodlem prawdy jest pole tekstowe (jedna linia = jedna sztuka) - to ono idzie na serwer.
document.addEventListener('DOMContentLoaded', function () {
    const szukaj = document.getElementById('szukaj-modelu');
    const pole = document.getElementById('modele_sprzedazy');
    const koszyk = document.getElementById('koszyk');
    const zapisz = document.getElementById('zapisz-sprzedaz');
    const blad = document.getElementById('blad-sprzedazy');

    const linie = () => pole.value.split('\n').map(l => l.trim().toUpperCase()).filter(Boolean);

    function ustaw(lista) {
        pole.value = lista.join('\n');
        rysuj();
    }

    function przycisk(tekst, opis, akcja) {
        const b = document.createElement('button');
        b.type = 'button';
        b.className = 'btn btn-outline-secondary';
        b.textContent = tekst;
        b.setAttribute('aria-label', opis);
        b.addEventListener('click', akcja);
        return b;
    }

    function rysuj() {
        const ile = new Map();
        linie().forEach(m => ile.set(m, (ile.get(m) || 0) + 1));
        koszyk.innerHTML = '';
        ile.forEach((n, model) => {
            const wiersz = document.createElement('div');
            wiersz.className = 'pozycja-koszyka';
            const nazwa = document.createElement('span');
            nazwa.className = 'model';
            nazwa.textContent = model;
            const liczba = document.createElement('span');
            liczba.className = 'ile';
            liczba.textContent = n;
            wiersz.append(
                nazwa,
                przycisk('−', 'Mniej: ' + model, () => {
                    const l = linie();
                    l.splice(l.lastIndexOf(model), 1);
                    ustaw(l);
                }),
                liczba,
                przycisk('+', 'Więcej: ' + model, () => ustaw(linie().concat(model)))
            );
            koszyk.appendChild(wiersz);
        });
        const razem = linie().length;
        zapisz.textContent = razem ? 'Zapisz sprzedaż (' + razem + ' szt.)' : 'Zapisz sprzedaż';
        if (razem) blad.textContent = '';
    }

    function dodaj(model) {
        ustaw(linie().concat(model.toUpperCase()));
        szukaj.value = '';
        szukaj.focus();
    }

    const modele = podpowiedzi(szukaj, {wybrano: dodaj, wolnyWpis: true});
    pole.addEventListener('input', rysuj);

    pole.form.addEventListener('submit', e => {
        // Model wpisany, ale niewybrany z listy, nie moze przepasc po cichu.
        const reszta = szukaj.value.trim();
        if (reszta) {
            const trafiony = modele.znajdz(reszta);
            if (trafiony) {
                pole.value = linie().concat(trafiony.model.toUpperCase()).join('\n');
                szukaj.value = '';
                rysuj();
            } else {
                e.preventDefault();
                blad.textContent = 'Wybierz z listy model „' + reszta + '” albo wyczyść pole.';
                szukaj.focus();
                return;
            }
        }
        if (!linie().length) {
            e.preventDefault();
            blad.textContent = 'Dodaj przynajmniej jeden model.';
            szukaj.focus();
        }
    });

    rysuj();
});
