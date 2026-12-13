"""Zadania w formacie JSON: import (nowe lub aktualizacja) i eksport.

Import przechodzi przez ZadanieForm, wiec obowiazuja te same zasady co przy
recznym dodawaniu (wymagane progi, tabela SDA itd.). Caly import jest
wykonywany w jednej transakcji: jesli ktores zadanie ma blad, nic nie jest zapisywane.
"""
import json
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction

from .forms import ZadanieForm
from .models import Produkt, Zadanie

# Pola przepisywane 1:1 z JSON do formularza.
POLA_PROSTE = [
    'nazwa', 'opis', 'data_start', 'data_koniec', 'target', 'typ',
    'prog_1', 'prog_1_premia', 'prog_2', 'prog_2_premia', 'prog_mix', 'mnoznik_mix',
    'sda_prog_podstawowy', 'sda_prog_ekstra', 'sda_min_ekspresow', 'sda_grupy_towarowe',
]


class BladImportu(Exception):
    def __init__(self, bledy):
        super().__init__('; '.join(bledy))
        self.bledy = bledy


def _liczba(v):
    """Decimal -> int/float do JSON (bez zbednych zer)."""
    if v is None:
        return None
    if isinstance(v, Decimal):
        return int(v) if v == v.to_integral_value() else float(v)
    return v


def zadanie_do_json(z):
    """Slownik zadania w tym samym formacie, ktory przyjmuje import."""
    dane = {
        'nazwa': z.nazwa,
        'opis': z.opis or '',
        'typ': z.typ or Zadanie.Typ.KONKRETNE_MODELE,
        'data_start': z.data_start.isoformat(),
        'data_koniec': z.data_koniec.isoformat(),
    }
    if z.typ == Zadanie.Typ.SDA_PUNKTY:
        dane.update({
            'sda_prog_podstawowy': z.sda_prog_podstawowy,
            'sda_prog_ekstra': z.sda_prog_ekstra,
            'sda_min_ekspresow': z.sda_min_ekspresow,
            'sda_grupy_towarowe': z.sda_grupy_towarowe or '',
        })
        pozycje = list(z.pozycje_sda.select_related('produkt').order_by('produkt__model'))
        dane['ekspresy_gwarancja'] = [p.produkt.model for p in pozycje if p.ekspres_gwarancja]
        dane['sda_tabela'] = [
            {'model': p.produkt.model, 'punkty': p.punkty,
             'stawka_podstawowa': _liczba(p.stawka_podstawowa), 'stawka_ekstra': _liczba(p.stawka_ekstra)}
            for p in pozycje
        ]
        return dane

    dane['target'] = z.target or 'ilosc'
    for pole in ('prog_1', 'prog_1_premia', 'prog_2', 'prog_2_premia'):
        wartosc = _liczba(getattr(z, pole))
        if wartosc is not None:
            dane[pole] = wartosc
    if z.typ in (Zadanie.Typ.MIX_MNOZNIK, Zadanie.Typ.MIX_PROWIZJA):
        dane['prog_mix'] = z.prog_mix
        if z.typ == Zadanie.Typ.MIX_MNOZNIK:
            dane['mnoznik_mix'] = _liczba(z.mnoznik_mix)
    dane['modele'] = list(z.produkty.order_by('model').values_list('model', flat=True))
    return dane


def _tabela_sda_jako_tekst(tabela):
    """sda_tabela moze byc lista obiektow albo tekstem wklejonym z maila."""
    if isinstance(tabela, str):
        return tabela
    wiersze = []
    for i, w in enumerate(tabela or [], start=1):
        if not isinstance(w, dict) or not w.get('model'):
            raise BladImportu([f"sda_tabela, pozycja {i}: brak pola \"model\"."])
        wiersze.append('\t'.join(str(x) for x in (
            w['model'], w.get('punkty', 1), w.get('stawka_podstawowa', 0), w.get('stawka_ekstra', 0),
        )))
    return '\n'.join(wiersze)


def _dane_formularza(item):
    if not isinstance(item, dict):
        raise BladImportu(["Każde zadanie musi być obiektem w nawiasach { }."])
    dane = {k: item[k] for k in POLA_PROSTE if item.get(k) is not None}
    dane.setdefault('typ', Zadanie.Typ.KONKRETNE_MODELE)
    dane.setdefault('target', 'ilosc')
    dane.setdefault('opis', '')

    if dane['typ'] == Zadanie.Typ.SDA_PUNKTY:
        dane['tabela_sda'] = _tabela_sda_jako_tekst(item.get('sda_tabela'))
        ekspresy = item.get('ekspresy_gwarancja') or []
        dane['ekspresy_gwarancja'] = ', '.join(ekspresy) if isinstance(ekspresy, list) else str(ekspresy)
        dane['produkty'] = []
    else:
        modele = item.get('modele') or []
        if not isinstance(modele, list):
            raise BladImportu(["Pole \"modele\" musi być listą, np. [\"MODEL1\", \"MODEL2\"]."])
        ids = []
        for model in modele:
            nazwa = str(model).strip().upper()
            if not nazwa:
                continue
            produkt, _ = Produkt.objects.get_or_create(
                model=nazwa,
                defaults={'stawka': 0, 'grupa_towarowa': 'NIEZNANA', 'marka': 'Nieznana'},
            )
            ids.append(produkt.pk)
        dane['produkty'] = ids
    return dane


def importuj(tekst, zapisz, instancja=None):
    """Importuje jedno zadanie albo liste zadan.

    zapisz(form) zapisuje poprawny formularz (np. z tabela SDA) i zwraca zadanie.
    Bez `instancja` zadanie o tej samej nazwie i datach jest aktualizowane,
    inne sa tworzone. Z `instancja` (edycja) JSON musi zawierac jedno zadanie.
    Zwraca liste (zadanie, 'utworzone' | 'zaktualizowane'). Przy bledzie: BladImportu.
    """
    try:
        dane = json.loads(tekst)
    except json.JSONDecodeError as e:
        raise BladImportu([f"Nieprawidłowy JSON (wiersz {e.lineno}, kolumna {e.colno}): {e.msg}."])

    elementy = dane if isinstance(dane, list) else [dane]
    if not elementy:
        raise BladImportu(["JSON nie zawiera żadnego zadania."])
    if instancja is not None and len(elementy) != 1:
        raise BladImportu(["Przy edycji JSON musi zawierać dokładnie jedno zadanie."])

    wyniki = []
    bledy = []
    with transaction.atomic():
        for nr, item in enumerate(elementy, start=1):
            etykieta = f"Zadanie {nr}" + (f" „{item.get('nazwa')}”" if isinstance(item, dict) and item.get('nazwa') else '')
            try:
                dane_form = _dane_formularza(item)
            except BladImportu as e:
                bledy.extend(f"{etykieta}: {b}" for b in e.bledy)
                continue
            cel = instancja
            if cel is None and dane_form.get('nazwa') and dane_form.get('data_start') and dane_form.get('data_koniec'):
                try:
                    cel = Zadanie.objects.filter(
                        nazwa=dane_form['nazwa'], data_start=dane_form['data_start'],
                        data_koniec=dane_form['data_koniec'],
                    ).first()
                except (ValidationError, ValueError, TypeError):
                    cel = None  # zla data - formularz pokaze blad
            form = ZadanieForm(dane_form, instance=cel)
            if not form.is_valid():
                for pole, lista in form.errors.items():
                    nazwa_pola = 'ogólne' if pole == '__all__' else pole
                    bledy.extend(f"{etykieta}, pole {nazwa_pola}: {b}" for b in lista)
                continue
            wyniki.append((zapisz(form), 'zaktualizowane' if cel else 'utworzone'))
        if bledy:
            transaction.set_rollback(True)
            raise BladImportu(bledy)
    return wyniki


def jako_tekst(dane):
    return json.dumps(dane, ensure_ascii=False, indent=2)
