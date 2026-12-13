"""Rozliczenie miesieczne z maila koordynatora: odczyt wklejonej tabeli i kwartal.

Tabela skopiowana z poczty przychodzi jako jedna komorka na linie:
najpierw wszystkie naglowki, potem wartosci. Puste komorki (np. Dodatkowo,
Komentarz) przy kopiowaniu znikaja, a zestaw kolumn rozni sie miedzy miesiacami
(np. "Warunek" nie zawsze jest). Dlatego wartosci sa dopasowywane do naglowkow
z uwzglednieniem typu (liczba / tekst / TAK-NIE), a pominiete moga byc tylko
kolumny, ktore bywaja puste.
"""
import re
import unicodedata
from decimal import Decimal, InvalidOperation

# naglowek (po normalizacji) -> (pole modelu, typ, czy bywa puste)
# "Bywa puste" tylko tam, gdzie komorka faktycznie zostaje pusta (Warunek, Dodatkowo,
# Komentarz) - inaczej przy samych liczbach dopasowanie mogloby przesunac kolumny.
KOLUMNY = {
    'hala': ('hala', 'text', False),
    'target beko': ('target_beko', 'int', False),
    'target wh': ('target_wh', 'int', False),
    'umowa': ('umowa', 'text', False),
    'stawka': ('stawka', 'num', False),
    'suma godzin': ('godziny', 'num', False),
    'wynagrodzenie za godziny': ('wyn_godziny', 'num', False),
    'warunek': ('warunek', 'text', True),
    'total mda': ('total_mda', 'int', False),
    'sprzedaz mda beko': ('sprzedaz_beko', 'int', False),
    'wykonanie targetu beko': ('wykonanie_beko', 'yesno', False),
    'wynagrodzenie za mda beko': ('wyn_mda_beko', 'num', False),
    'sprzedaz mda wh': ('sprzedaz_wh', 'int', False),
    'wykonanie targetu wh': ('wykonanie_wh', 'yesno', False),
    'wynagrodzenie za mda wh': ('wyn_mda_wh', 'num', False),
    'sprzedaz sda': ('sprzedaz_sda', 'int', False),
    'wynagrodzenie za sda': ('wyn_sda', 'num', False),
    'wynagrodzenie beko bez godzin': ('wyn_beko_bez_godzin', 'num', False),
    'wynagrodzenie wh bez godzin': ('wyn_wh_bez_godzin', 'num', False),
    'dodatkowo': ('dodatkowo', 'num', True),
    'komentarz': ('komentarz', 'text', True),
    'do wyplaty': ('do_wyplaty', 'num', False),
}
POLA_LICZBOWE_INT = {k[0] for k in KOLUMNY.values() if k[1] == 'int'}
POLA_LICZBOWE = {k[0] for k in KOLUMNY.values() if k[1] == 'num'}

_TASK = re.compile(r'^(wykonanie|premia) (task.*)$')
_ZNAKI_PL = str.maketrans('ąćęłńóśźżĄĆĘŁŃÓŚŹŻ', 'acelnoszzACELNOSZZ')


def normalizuj(tekst):
    tekst = unicodedata.normalize('NFC', tekst or '').translate(_ZNAKI_PL).lower()
    return re.sub(r'\s+', ' ', tekst).strip()


def na_liczbe(tekst):
    """'4 000' -> 4000, '25,5' -> 25.5, '72%' -> 72. Zwraca Decimal albo None."""
    if tekst is None:
        return None
    t = re.sub(r'[\s  ]', '', str(tekst)).replace('zł', '').replace('%', '').replace(',', '.')
    if not t:
        return None
    try:
        return Decimal(t)
    except InvalidOperation:
        return None


def _pasuje(typ, wartosc):
    liczba = na_liczbe(wartosc) is not None
    if typ in ('int', 'num'):
        return liczba
    if typ == 'yesno':
        return liczba or normalizuj(wartosc) in ('tak', 'nie', 'yes', 'no')
    if typ == 'text':
        return not liczba or len(wartosc) > 12
    return True


def _opis_kolumny(naglowek):
    n = normalizuj(naglowek)
    if n in KOLUMNY:
        pole, typ, pusta = KOLUMNY[n]
        return {'naglowek': naglowek, 'pole': pole, 'typ': typ, 'pusta': pusta}
    m = _TASK.match(n)
    if m:
        return {'naglowek': naglowek, 'pole': None, 'typ': 'num', 'pusta': False,
                'task': (m.group(1), naglowek.split(None, 1)[1].strip())}
    return None


def _dopasuj(kolumny, wartosci):
    """Dopasowanie wartosci do kolumn (programowanie dynamiczne).

    Kazda wartosc trafia do kolumny po kolei; kolumna moze zostac pominieta
    (pusta komorka). Koszt: pominiecie kolumny, ktora bywa pusta = 1, innej = 6;
    wartosc niepasujaca typem = 4. Zwraca liste (kolumna, wartosc) dla dopasowanych.
    """
    n, m = len(kolumny), len(wartosci)
    INF = float('inf')
    koszt = [[INF] * (m + 1) for _ in range(n + 1)]
    skad = [[None] * (m + 1) for _ in range(n + 1)]
    koszt[0][0] = 0
    for i in range(n + 1):
        for j in range(m + 1):
            k = koszt[i][j]
            if k == INF or i == n:
                continue
            kol = kolumny[i]
            pomin = k + (1 if kol['pusta'] else 6)
            if pomin < koszt[i + 1][j]:
                koszt[i + 1][j], skad[i + 1][j] = pomin, (i, j, False)
            if j < m:
                dop = k + (0 if _pasuje(kol['typ'], wartosci[j]) else 4)
                if dop < koszt[i + 1][j + 1]:
                    koszt[i + 1][j + 1], skad[i + 1][j + 1] = dop, (i, j, True)
    if koszt[n][m] == INF:
        return None
    wynik = []
    i, j = n, m
    while i > 0:
        pi, pj, dopasowane = skad[i][j]
        if dopasowane:
            wynik.append((kolumny[pi], wartosci[pj]))
        i, j = pi, pj
    return list(reversed(wynik))


def parsuj_rozliczenie(tekst):
    """Odczytuje tabele rozliczenia wklejona z maila.

    Zwraca (dane, ostrzezenia): dane to slownik pol modelu RozliczenieMiesieczne
    (plus 'zadania' i 'surowe'), ostrzezenia - lista uwag dla uzytkownika.
    """
    linie = [l.strip() for l in (tekst or '').replace('\t', '\n').splitlines()]
    linie = [l for l in linie if l]
    if not linie:
        return None, ["Wklej tabelę z maila."]

    # Naglowki to wszystko do ostatniej linii, ktora wyglada na znany naglowek.
    # "Do wypłaty" to ostatnia kolumna tabeli - jesli jest, konczy naglowki
    # (wartosc moze przypadkiem wygladac jak naglowek, np. hala o nazwie "Hala").
    ostatni = -1
    for i, l in enumerate(linie):
        if _opis_kolumny(l):
            ostatni = i
            if normalizuj(l) == 'do wyplaty':
                break
    if ostatni < 0:
        return None, ["Nie znaleziono nagłówków tabeli (np. „Hala”, „Target BEKO”, „Do wypłaty”). Skopiuj tabelę razem z nagłówkami."]

    ostrzezenia = []
    kolumny = []
    for l in linie[:ostatni + 1]:
        opis = _opis_kolumny(l)
        if opis is None:
            opis = {'naglowek': l, 'pole': None, 'typ': 'any', 'pusta': True}
            ostrzezenia.append(f"Nieznana kolumna „{l}” - zapisana tylko w danych surowych.")
        kolumny.append(opis)
    wartosci = linie[ostatni + 1:]
    if not wartosci:
        return None, ["Brak wiersza z wartościami pod nagłówkami."]

    # Nazwa hali bywa rozbita na kilka linii (np. "Hala" / "Testowa" / "1").
    if kolumny and kolumny[0]['pole'] == 'hala':
        # Kolejne linie tekstowe naleza do nazwy hali (po hali sa juz liczby: targety).
        while len(wartosci) > 1 and na_liczbe(wartosci[1]) is None:
            wartosci[0:2] = [wartosci[0] + ' ' + wartosci[1]]
        # Numer hali na koncu nazwy: po hali musza byc 2 liczby (targety) i tekst (umowa).
        pola = [k['pole'] for k in kolumny[1:4]]
        if (pola == ['target_beko', 'target_wh', 'umowa'] and len(wartosci) > 4
                and all(na_liczbe(v) is not None for v in wartosci[1:4]) and na_liczbe(wartosci[4]) is None):
            wartosci[0:2] = [wartosci[0] + ' ' + wartosci[1]]

    if len(wartosci) > len(kolumny):
        ostrzezenia.append(f"Wartości ({len(wartosci)}) jest więcej niż kolumn ({len(kolumny)}) - wklej tylko swój wiersz.")
        wartosci = wartosci[:len(kolumny)]

    pary = _dopasuj(kolumny, wartosci)
    if pary is None:
        return None, ["Nie udało się dopasować wartości do kolumn."]

    dane = {'zadania': [], 'surowe': {}}
    zadania = {}
    for kol, wartosc in pary:
        dane['surowe'][kol['naglowek']] = wartosc
        if kol.get('task'):
            rodzaj, nazwa = kol['task']
            zadania.setdefault(nazwa, {'nazwa': nazwa, 'wykonanie': None, 'premia': None})
            liczba = na_liczbe(wartosc)
            zadania[nazwa][rodzaj] = float(liczba) if liczba is not None else wartosc
            continue
        pole = kol['pole']
        if not pole:
            continue
        if pole in POLA_LICZBOWE_INT:
            liczba = na_liczbe(wartosc)
            dane[pole] = int(liczba) if liczba is not None else None
        elif pole in POLA_LICZBOWE:
            dane[pole] = na_liczbe(wartosc)
        else:
            dane[pole] = wartosc
    dane['zadania'] = list(zadania.values())
    premie = [Decimal(str(z['premia'])) for z in dane['zadania'] if isinstance(z['premia'], (int, float))]
    if premie:
        dane['premie_zadan'] = sum(premie)
    puste = [k['naglowek'] for k in kolumny if k['naglowek'] not in dane['surowe']]
    if puste:
        ostrzezenia.append("Puste kolumny: " + ", ".join(puste) + ". Sprawdź, czy wszystko trafiło na swoje miejsce.")
    return dane, ostrzezenia


# ==== Kwartal i wyrownanie ====

def mnoznik_wyplaty(procent):
    """Czesc pelnej kwoty za marke wg wykonania targetu: do 80% -> 50%, 81-99% -> 80%, od 100% -> 100%."""
    if procent is None:
        return None
    if procent >= 100:
        return Decimal('1')
    if procent > 80:
        return Decimal('0.8')
    return Decimal('0.5')


def _marka(r, sprzedaz, target, wyplata):
    procent = round(sprzedaz * 100 / target, 1) if (sprzedaz is not None and target) else None
    mn = mnoznik_wyplaty(procent)
    pelna = None
    if wyplata is not None and mn:
        pelna = (wyplata / mn).quantize(Decimal('1'))
    return {'sprzedaz': sprzedaz, 'target': target, 'procent': procent,
            'mnoznik': mn, 'wyplata': wyplata, 'pelna': pelna}


def podsumowanie_kwartalu(rozliczenia, rok, kwartal):
    """Postep kwartalu na oficjalnych liczbach i szacunek wyrownania dla BEKO i WH.

    Wyrownanie to szacunek: jesli suma kwartalu osiagnie 100% celu, za miesiace
    ponizej 100% doliczamy roznice do pelnej kwoty (pelna = wyplata / mnoznik).
    """
    miesiace = [3 * (kwartal - 1) + i for i in (1, 2, 3)]
    po_miesiacu = {r.miesiac: r for r in rozliczenia if r.rok == rok and r.miesiac in miesiace}
    wiersze = []
    marki = {}
    for nazwa, pole_s, pole_t, pole_w in (
        ('BEKO', 'sprzedaz_beko', 'target_beko', 'wyn_mda_beko'),
        ('WH', 'sprzedaz_wh', 'target_wh', 'wyn_mda_wh'),
    ):
        suma = 0
        cel = 0
        ostatni_target = None
        miesiace_marki = []
        for m in miesiace:
            r = po_miesiacu.get(m)
            if r is None:
                miesiace_marki.append({'miesiac': m, 'brak': True})
                continue
            s, t = getattr(r, pole_s), getattr(r, pole_t)
            wpis = _marka(r, s, t, getattr(r, pole_w))
            wpis['miesiac'] = m
            miesiace_marki.append(wpis)
            suma += s or 0
            if t:
                cel += t
                ostatni_target = t
        brakujace = sum(1 for x in miesiace_marki if x.get('brak'))
        cel_pelny = cel + (ostatni_target or 0) * brakujace
        procent = round(suma * 100 / cel_pelny, 1) if cel_pelny else None
        wyrownanie = None
        if cel_pelny and suma >= cel_pelny:
            wyrownanie = sum(
                (x['pelna'] - x['wyplata']) for x in miesiace_marki
                if not x.get('brak') and x['procent'] is not None and x['procent'] < 100
                and x['pelna'] is not None and x['wyplata'] is not None
            ) or Decimal('0')
        marki[nazwa] = {
            'miesiace': miesiace_marki,
            'suma': suma,
            'cel': cel_pelny,
            'cel_szacowany': brakujace > 0,
            'procent': procent,
            'brakuje': max(cel_pelny - suma, 0) if cel_pelny else None,
            'wyrownanie': wyrownanie,
        }
    for m in miesiace:
        wiersze.append({'miesiac': m, 'rozliczenie': po_miesiacu.get(m)})
    return {'rok': rok, 'kwartal': kwartal, 'miesiace': wiersze, 'marki': marki,
            'ma_dane': bool(po_miesiacu)}
