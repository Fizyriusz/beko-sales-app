"""Liczenie postepu i premii zadan - wspolne dla podsumowania i szczegolow zadania.

Typy zadan:
- KONKRETNE_MODELE / MIX_PROWIZJA: sztuki modeli zadania, premia za prog 1 / prog 2.
- MIX_MNOZNIK: bonus jest zapisany przy kazdej sprzedazy (pole Sprzedaz.prowizja).
- ZESTAW: liczba zestawow wpisana przez sprzedawce (ZestawSprzedazy), premia za progi.
- SDA_PUNKTY: punkty za modele SDA; od progu podstawowego stawki podstawowe,
  od progu ekstra stawki ekstra; ponizej progu 0 zl, chyba ze sprzedano
  min. N ekspresow z listy gwarancji - wtedy stawka podstawowa za te ekspresy.
"""
import re
from decimal import Decimal, InvalidOperation

from django.db.models import Q, Sum

from .models import Produkt, Sprzedaz, Zadanie, ZestawSprzedazy

ZERO = Decimal("0.00")


def _premia_progowa(zadanie, wynik):
    """Zwraca (premia, prog_osiagniety) dla progow 1 i 2."""
    if zadanie.prog_2 and wynik >= zadanie.prog_2:
        return zadanie.prog_2_premia or ZERO, zadanie.prog_2
    if zadanie.prog_1 and wynik >= zadanie.prog_1:
        return zadanie.prog_1_premia or ZERO, zadanie.prog_1
    return ZERO, None


def _sprzedaz_sda(zadanie):
    """Sztuki sprzedane w okresie zadania: {produkt_id: sztuki}.

    Liczy produkty z tabeli zadania i (opcjonalnie) produkty BEKO z grup
    towarowych SDA, ktorych nie ma w tabeli - te licza sie za 1 pkt bez stawki.
    """
    pozycje = {p.produkt_id: p for p in zadanie.pozycje_sda.all()}
    warunek = Q(produkt_id__in=list(pozycje))
    grupy = [g.strip() for g in (zadanie.sda_grupy_towarowe or '').split(',') if g.strip()]
    if grupy:
        warunek_grup = Q()
        for g in grupy:
            warunek_grup |= Q(produkt__grupa_towarowa__iexact=g)
        warunek |= warunek_grup & Q(produkt__marka__iexact='BEKO')
    sztuki = (
        Sprzedaz.objects.filter(warunek, data_sprzedazy__range=(zadanie.data_start, zadanie.data_koniec))
        .values('produkt_id').annotate(s=Sum('liczba_sztuk'))
    )
    return pozycje, {r['produkt_id']: r['s'] or 0 for r in sztuki}


def wynik_sda(zadanie):
    """Szczegolowy wynik zadania SDA."""
    pozycje, sztuki = _sprzedaz_sda(zadanie)
    punkty = 0
    ekspresy = 0
    kwota_podst = ZERO
    kwota_ekstra = ZERO
    kwota_gwarancja = ZERO
    for produkt_id, n in sztuki.items():
        poz = pozycje.get(produkt_id)
        if poz is None:
            punkty += n  # SDA spoza tabeli: 1 pkt, bez stawki
            continue
        punkty += n * poz.punkty
        kwota_podst += n * poz.stawka_podstawowa
        kwota_ekstra += n * poz.stawka_ekstra
        if poz.ekspres_gwarancja:
            ekspresy += n
            kwota_gwarancja += n * poz.stawka_podstawowa

    prog_podst = zadanie.sda_prog_podstawowy
    prog_ekstra = zadanie.sda_prog_ekstra
    min_eksp = zadanie.sda_min_ekspresow

    if prog_ekstra and punkty >= prog_ekstra:
        poziom, premia, prog = 'ekstra', kwota_ekstra, prog_ekstra
    elif prog_podst and punkty >= prog_podst:
        poziom, premia, prog = 'podstawowe', kwota_podst, prog_podst
    elif min_eksp and ekspresy >= min_eksp:
        poziom, premia, prog = 'gwarancja', kwota_gwarancja, None
    else:
        poziom, premia, prog = None, ZERO, None

    return {
        'punkty': punkty,
        'ekspresy': ekspresy,
        'poziom': poziom,
        'premia': premia,
        'prog_osiagniety': prog,
        'sztuki': sum(sztuki.values()),
    }


def wynik_zadania(zadanie):
    """Wspolny wynik dowolnego zadania.

    Zwraca slownik: wynik (sztuki / zestawy / punkty), jednostka, premia,
    bonus_mnoznik, prog_osiagniety, wykonane, prog_1, prog_2 oraz szczegoly SDA.
    """
    wynik = {
        'premia': ZERO,
        'bonus_mnoznik': ZERO,
        'prog_osiagniety': None,
        'wykonane': False,
        'prog_1': zadanie.prog_1,
        'prog_2': zadanie.prog_2,
        'jednostka': 'szt.',
        'sda': None,
    }

    if zadanie.typ == Zadanie.Typ.SDA_PUNKTY:
        sda = wynik_sda(zadanie)
        wynik.update({
            'wynik': sda['punkty'],
            'jednostka': 'pkt',
            'premia': sda['premia'],
            'prog_osiagniety': sda['prog_osiagniety'],
            'wykonane': sda['poziom'] is not None,
            'prog_1': zadanie.sda_prog_podstawowy,
            'prog_2': zadanie.sda_prog_ekstra,
            'sda': sda,
        })
        return wynik

    if zadanie.typ == Zadanie.Typ.ZESTAW:
        zestawy = ZestawSprzedazy.objects.filter(
            zadanie=zadanie, data__range=(zadanie.data_start, zadanie.data_koniec)
        ).aggregate(s=Sum('liczba'))['s'] or 0
        premia, prog = _premia_progowa(zadanie, zestawy)
        wynik.update({
            'wynik': zestawy, 'jednostka': 'zest.', 'premia': premia,
            'prog_osiagniety': prog, 'wykonane': prog is not None,
        })
        return wynik

    sprzedaz = Sprzedaz.objects.filter(
        produkt__in=zadanie.produkty.all(),
        data_sprzedazy__range=(zadanie.data_start, zadanie.data_koniec),
    )
    sztuki = sprzedaz.aggregate(s=Sum('liczba_sztuk'))['s'] or 0
    wynik['wynik'] = sztuki

    if zadanie.typ == Zadanie.Typ.MIX_MNOZNIK:
        # Bonus tego typu jest juz zapisany przy kazdej sprzedazy (pole prowizja).
        wynik['bonus_mnoznik'] = sprzedaz.aggregate(s=Sum('prowizja'))['s'] or ZERO
        if zadanie.prog_mix and sztuki >= zadanie.prog_mix:
            wynik['wykonane'] = True
            wynik['prog_osiagniety'] = zadanie.prog_mix
        return wynik

    premia, prog = _premia_progowa(zadanie, sztuki)
    wynik.update({'premia': premia, 'prog_osiagniety': prog, 'wykonane': prog is not None})
    return wynik


def premie_miesiaca(od, do):
    """Premie zaliczonych zadan konczacych sie w okresie (bez bonusow mnoznika,
    bo te sa zapisane przy sprzedazy)."""
    zadania = Zadanie.objects.filter(data_koniec__range=(od, do)).exclude(typ=Zadanie.Typ.MIX_MNOZNIK)
    return sum((wynik_zadania(z)['premia'] for z in zadania), ZERO)


def _sprzedaz_mnoznika(zadanie):
    return Sprzedaz.objects.filter(
        produkt__in=zadanie.produkty.all(),
        data_sprzedazy__range=(zadanie.data_start, zadanie.data_koniec),
    )


def nalicz_bonus(zadanie):
    """Po osiagnieciu progu nalicza bonus mnoznika calej sprzedazy zadania
    (takze wczesniejszej). Zwraca, czy prog jest osiagniety."""
    if zadanie.mnoznik_mix is None or zadanie.prog_mix is None:
        return False
    sprzedaze = _sprzedaz_mnoznika(zadanie)
    if (sprzedaze.aggregate(s=Sum('liczba_sztuk'))['s'] or 0) < zadanie.prog_mix:
        return False
    for s in sprzedaze.select_related('produkt'):
        bonus = s.produkt.stawka * zadanie.mnoznik_mix * s.liczba_sztuk
        if s.prowizja != bonus:
            s.prowizja = bonus
            s.save(update_fields=['prowizja'])
    return True


def przelicz_bonusy(zmiany):
    """Po poprawce lub usunieciu sprzedazy: zmiany = [(produkt, dzien), ...].

    Zadanie, ktore spadlo ponizej progu, traci naliczone bonusy.
    """
    mnozniki = Zadanie.objects.filter(typ=Zadanie.Typ.MIX_MNOZNIK).order_by('id')
    dotkniete = {}
    for produkt, dzien in zmiany:
        for z in mnozniki.filter(produkty=produkt, data_start__lte=dzien, data_koniec__gte=dzien):
            dotkniete[z.id] = z
    for z in dotkniete.values():
        if nalicz_bonus(z):
            continue
        _sprzedaz_mnoznika(z).update(prowizja=ZERO)
        # Te same sprzedaze moga miec bonus z innego, zaliczonego zadania.
        for inne in mnozniki.filter(data_start__lte=z.data_koniec, data_koniec__gte=z.data_start).exclude(id=z.id):
            nalicz_bonus(inne)


def postep_zadania(zadanie):
    """Wynik zadania razem z droga do najblizszego progu - do paskow postepu."""
    w = wynik_zadania(zadanie)
    if zadanie.typ == Zadanie.Typ.MIX_MNOZNIK:
        progi = [(zadanie.prog_mix, None)]
    elif zadanie.typ == Zadanie.Typ.SDA_PUNKTY:
        progi = [(w['prog_1'], None), (w['prog_2'], None)]
    else:
        progi = [(zadanie.prog_1, zadanie.prog_1_premia), (zadanie.prog_2, zadanie.prog_2_premia)]
    progi = sorted((p for p in progi if p[0]), key=lambda p: p[0])

    w.update({'zadanie': zadanie, 'progi': [p[0] for p in progi],
              'cel': None, 'cel_premia': None, 'procent': None, 'brakuje': 0})
    if progi:
        # Najblizszy nieosiagniety prog, a gdy wszystkie zaliczone - ostatni.
        cel, premia = next((p for p in progi if p[0] > w['wynik']), progi[-1])
        w.update({'cel': cel, 'cel_premia': premia,
                  'procent': min(100, int(w['wynik'] * 100 / cel)),
                  'brakuje': max(cel - w['wynik'], 0)})
    return w


# ==== Wklejanie tabeli SDA z maila ====

_LICZBA = re.compile(r'^\d+(?:[.,]\d+)?$')
_MODEL = re.compile(r'^[A-Z0-9][A-Z0-9\-/.]*$')


def _wyglada_na_model(tekst):
    # Model ma litery i cyfry (np. CEG8564X). Naglowki ("MODEL") i same liczby odpadaja.
    return bool(_MODEL.match(tekst)) and any(c.isdigit() for c in tekst) and any(c.isalpha() for c in tekst)


def _na_decimal(tekst):
    try:
        return Decimal(tekst.replace(',', '.'))
    except (InvalidOperation, AttributeError):
        return None


def parsuj_tabele_sda(tekst):
    """Parsuje tabele skopiowana z maila.

    Obslugiwane wiersze (kolumny oddzielone tabulatorem albo spacjami):
        MODEL  [INDEKS]  PUNKTY  STAWKA_PODSTAWOWA  STAWKA_EKSTRA
    Kolumna INDEKS bywa pusta - wtedy w wierszu sa tylko 3 liczby.
    Wiersze bez modelu (naglowki, puste linie) sa pomijane.

    Zwraca (pozycje, bledy): pozycje to lista slownikow
    {model, punkty, stawka_podstawowa, stawka_ekstra}, bledy to lista
    opisow wierszy, ktorych nie dalo sie odczytac.
    """
    pozycje = []
    bledy = []
    widziane = set()
    for nr, linia in enumerate((tekst or '').splitlines(), start=1):
        tokeny = linia.replace('\t', ' ').split()
        if not tokeny:
            continue
        model = tokeny[0].strip().upper()
        if not _wyglada_na_model(model):
            continue  # naglowek albo smieci
        liczby = [t for t in tokeny[1:] if _LICZBA.match(t)]
        if len(liczby) >= 4:
            liczby = liczby[-3:]  # pierwsza liczba to indeks sklepu
        if len(liczby) != 3:
            bledy.append(f"Wiersz {nr}: „{linia.strip()}” - oczekiwano: punkty, stawka podstawowa, stawka ekstra.")
            continue
        punkty = _na_decimal(liczby[0])
        podst = _na_decimal(liczby[1])
        ekstra = _na_decimal(liczby[2])
        if punkty is None or podst is None or ekstra is None or punkty != punkty.to_integral_value():
            bledy.append(f"Wiersz {nr}: „{linia.strip()}” - niepoprawne liczby.")
            continue
        if model in widziane:
            continue
        widziane.add(model)
        pozycje.append({
            'model': model,
            'punkty': int(punkty),
            'stawka_podstawowa': podst,
            'stawka_ekstra': ekstra,
        })
    return pozycje, bledy


def parsuj_liste_modeli(tekst):
    """Lista modeli oddzielonych przecinkami, spacjami lub nowymi liniami."""
    return [m.strip().upper() for m in re.split(r'[\s,;]+', tekst or '') if m.strip()]


def zapisz_pozycje_sda(zadanie, pozycje, ekspresy_gwarancja):
    """Zastepuje tabele SDA zadania i ustawia liste produktow zadania.

    Brakujace produkty sa tworzone (marka BEKO, grupa SDA, stawka 0).
    Ekspresy z listy gwarancji, ktorych nie ma w tabeli, dostaja 1 pkt
    i stawki 0 - trzeba je wtedy uzupelnic.
    Zwraca liste modeli, ktore maja w bazie stawke > 0 (ryzyko podwojnego liczenia).
    """
    from .models import PozycjaSDA

    gwarancja = set(ekspresy_gwarancja)
    wszystkie = {p['model']: p for p in pozycje}
    for model in gwarancja:
        wszystkie.setdefault(model, {
            'model': model, 'punkty': 1, 'stawka_podstawowa': ZERO, 'stawka_ekstra': ZERO,
        })

    zadanie.pozycje_sda.all().delete()
    produkty = []
    ze_stawka = []
    for model, dane in wszystkie.items():
        produkt, _ = Produkt.objects.get_or_create(
            model=model,
            defaults={'stawka': 0, 'grupa_towarowa': 'SDA', 'marka': 'BEKO'},
        )
        if produkt.stawka and produkt.stawka > 0:
            ze_stawka.append(model)
        PozycjaSDA.objects.create(
            zadanie=zadanie, produkt=produkt, punkty=dane['punkty'],
            stawka_podstawowa=dane['stawka_podstawowa'], stawka_ekstra=dane['stawka_ekstra'],
            ekspres_gwarancja=model in gwarancja,
        )
        produkty.append(produkt)
    zadanie.produkty.set(produkty)
    return sorted(ze_stawka)


def tabela_sda_jako_tekst(zadanie):
    """Tabela SDA zadania w formacie do ponownego wklejenia (edycja zadania)."""
    wiersze = []
    for p in zadanie.pozycje_sda.select_related('produkt').order_by('produkt__model'):
        wiersze.append(f"{p.produkt.model}\t{p.punkty}\t{p.stawka_podstawowa}\t{p.stawka_ekstra}")
    return '\n'.join(wiersze)


def ekspresy_jako_tekst(zadanie):
    return ', '.join(
        zadanie.pozycje_sda.filter(ekspres_gwarancja=True)
        .order_by('produkt__model').values_list('produkt__model', flat=True)
    )


def aktywne_zadania_zestawowe(dzien):
    return Zadanie.objects.filter(
        typ=Zadanie.Typ.ZESTAW, data_start__lte=dzien, data_koniec__gte=dzien,
    ).order_by('nazwa')


def zapisz_zestawy_z_formularza(post, dzien, user=None):
    """Zapisuje zestawy podane przy rejestracji sprzedazy (pola zestaw_<id_zadania>).

    Liczy sie tylko zadanie zestawowe aktywne w dniu sprzedazy. Zwraca liczbe zapisanych zestawow.
    """
    if not dzien:
        return 0
    aktywne = {z.id: z for z in aktywne_zadania_zestawowe(dzien)}
    zapisane = 0
    for klucz, wartosc in post.items():
        if not klucz.startswith('zestaw_'):
            continue
        try:
            zadanie_id = int(klucz[len('zestaw_'):])
            liczba = int(wartosc)
        except (TypeError, ValueError):
            continue
        if liczba <= 0 or zadanie_id not in aktywne:
            continue
        ZestawSprzedazy.objects.create(zadanie=aktywne[zadanie_id], data=dzien, liczba=liczba, user=user)
        zapisane += liczba
    return zapisane
