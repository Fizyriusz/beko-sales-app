"""Tempo do celu i prognoza wyplaty za trwajacy miesiac.

Wszystko tutaj to szacunki na podstawie sprzedazy wpisanej w aplikacji.
Oficjalne kwoty sa dopiero w rozliczeniu od koordynatora.
"""
import calendar
import math
from datetime import date, timedelta
from decimal import Decimal

from django.db.models import DecimalField, F, Q, Sum

from .models import (
    GRUPA_BEKO_MARKI, GRUPA_WHIRLPOOL_MARKI, GrafikPracy, PozycjaSDA,
    RozliczenieMiesieczne, Sprzedaz, Zadanie,
)
from .rozliczenia import mnoznik_wyplaty, podsumowanie_kwartalu
from .zadania_logika import wynik_zadania

ZERO = Decimal('0')
# Dni z takim wpisem w notatce grafiku nie sa dniami sprzedazy.
BEZ_SPRZEDAZY = ('URLOP', 'L4', 'CHOROB', 'SZKOLENI')
# Bez grafiku przyjmujemy 5 dni pracy w tygodniu.
UDZIAL_DNI_PRACY = 5 / 7


def _koniec_miesiaca(dzien):
    return dzien.replace(day=calendar.monthrange(dzien.year, dzien.month)[1])


def dni_pracy(uzytkownicy, od, do):
    """Zwraca (liczba dni sprzedazy od-do wlacznie, czy szacunek).

    Miesiac z wgranym grafikiem liczymy z grafiku, pozostale szacujemy.
    """
    if od > do:
        return 0, False
    wpisy = list(GrafikPracy.objects.filter(
        user__in=uzytkownicy, data__range=(od.replace(day=1), _koniec_miesiaca(do))
    ))
    z_grafikiem = {(w.data.year, w.data.month) for w in wpisy}
    dni = {
        w.data for w in wpisy
        if od <= w.data <= do and (w.suma_godzin or w.godzina_rozpoczecia)
        and not any(s in (w.notatka or '').upper() for s in BEZ_SPRZEDAZY)
    }
    bez_grafiku = 0
    dzien = od
    while dzien <= do:
        if (dzien.year, dzien.month) not in z_grafikiem:
            bez_grafiku += 1
        dzien += timedelta(days=1)
    return len(dni) + bez_grafiku * UDZIAL_DNI_PRACY, bez_grafiku > 0


def tempo_do_celu(uzytkownicy, rok, kwartal, brakuje, dzis):
    """Ile sztuk dziennie trzeba do konca kwartalu. None poza trwajacym kwartalem.

    `brakuje` to slownik {nazwa: sztuki}.
    """
    miesiac_konca = kwartal * 3
    poczatek = date(rok, miesiac_konca - 2, 1)
    koniec = _koniec_miesiaca(date(rok, miesiac_konca, 1))
    if not poczatek <= dzis <= koniec:
        return None
    dni, szacunek = dni_pracy(uzytkownicy, dzis, koniec)
    dni = math.ceil(dni)
    return {
        'dni': dni,
        'szacunek': szacunek,
        'dziennie': {k: math.ceil(v / dni) if dni else None for k, v in brakuje.items()},
    }


def _warunek_sda(od, do):
    """Produkty rozliczane w zadaniu SDA - nie licza sie do targetu MDA."""
    zadania = list(Zadanie.objects.filter(typ=Zadanie.Typ.SDA_PUNKTY, data_start__lte=do, data_koniec__gte=od))
    warunek = Q(produkt_id__in=PozycjaSDA.objects.filter(zadanie__in=zadania).values('produkt_id'))
    for z in zadania:
        for grupa in (z.sda_grupy_towarowe or '').split(','):
            if grupa.strip():
                warunek |= Q(produkt__grupa_towarowa__iexact=grupa.strip(), produkt__marka__iexact='BEKO')
    return warunek


def prognoza_miesiaca(user, dzis, pracownicy=None, cele=None):
    """Szacunek wyplaty: stan na dzis oraz przy utrzymaniu tempa do konca miesiaca.

    Procent targetu liczy sie ze sprzedazy calej hali (`pracownicy`), a pieniadze
    tylko ze sprzedazy uzytkownika. `cele` to {'BEKO': szt, 'WH': szt} na ten miesiac.
    """
    od, do = dzis.replace(day=1), _koniec_miesiaca(dzis)
    pracownicy = list(pracownicy or [user])
    if user not in pracownicy:
        pracownicy.append(user)
    rozliczenia = list(RozliczenieMiesieczne.objects.filter(user=user))  # od najnowszego
    ostatnie = next((r for r in rozliczenia if (r.rok, r.miesiac) < (dzis.year, dzis.month)), None)

    minelo, _ = dni_pracy([user], od, dzis)
    wszystkie, szacunek_dni = dni_pracy([user], od, do)
    mnoznik_tempa = wszystkie / minelo if minelo else 1

    cele = dict(cele or {})
    for nazwa, pole in (('BEKO', 'target_beko'), ('WH', 'target_wh')):
        if not cele.get(nazwa):
            cele[nazwa] = getattr(ostatnie, pole) if ostatnie else None

    marki = {
        nazwa: {'nazwa': etykieta, 'sztuki': 0, 'kwota': ZERO, 'cel': cele[nazwa]}
        for nazwa, etykieta in (('BEKO', 'Beko'), ('WH', 'Whirlpool'))
    }
    sprzedaz = (
        Sprzedaz.objects.filter(user__in=pracownicy, data_sprzedazy__range=(od, dzis))
        .exclude(_warunek_sda(od, do))
        .values('user_id', 'produkt__marka')
        .annotate(szt=Sum('liczba_sztuk'),
                  kwota=Sum(F('liczba_sztuk') * F('produkt__stawka'), output_field=DecimalField()))
    )
    for w in sprzedaz:
        marka = (w['produkt__marka'] or '').upper()
        grupa = 'BEKO' if marka in GRUPA_BEKO_MARKI else 'WH' if marka in GRUPA_WHIRLPOOL_MARKI else None
        if grupa:
            marki[grupa]['sztuki'] += w['szt'] or 0
            if w['user_id'] == user.id:
                marki[grupa]['kwota'] += w['kwota'] or ZERO

    def wariant(m, razy):
        sztuki = round(m['sztuki'] * razy)
        procent = round(sztuki * 100 / m['cel'], 1) if m['cel'] else None
        # Bez znanego targetu pokazujemy pelna kwote i mowimy o tym na stronie.
        czesc = mnoznik_wyplaty(procent) if procent is not None else Decimal('1')
        return {'sztuki': sztuki, 'procent': procent, 'czesc': int(czesc * 100),
                'wyplata': m['kwota'] * Decimal(str(razy)) * czesc}

    for m in marki.values():
        m['dzis'] = wariant(m, 1)
        m['tempo'] = wariant(m, mnoznik_tempa)

    # Premia za zadanie liczy sie w miesiacu, w ktorym zadanie sie konczy.
    zadania = ZERO
    for z in Zadanie.objects.filter(data_koniec__range=(od, do)).exclude(typ=Zadanie.Typ.MIX_MNOZNIK):
        zadania += wynik_zadania(z)['premia']
    zadania += Sprzedaz.objects.filter(user=user, data_sprzedazy__range=(od, dzis)).aggregate(
        s=Sum('prowizja'))['s'] or ZERO

    stawka = next((r.stawka for r in rozliczenia if r.stawka), None)
    grafik = GrafikPracy.objects.filter(user=user, data__range=(od, do)).aggregate(
        razem=Sum('suma_godzin'), dotad=Sum('suma_godzin', filter=Q(data__lte=dzis)))
    godziny = None
    if stawka and grafik['razem']:
        godziny = {'stawka': stawka, 'liczba': grafik['razem'],
                   'dzis': (grafik['dotad'] or ZERO) * stawka, 'tempo': grafik['razem'] * stawka}

    def suma(ktory):
        return (sum(m[ktory]['wyplata'] for m in marki.values()) + zadania
                + (godziny[ktory] if godziny else ZERO))

    return {
        'marki': marki,
        'zadania': zadania,
        'godziny': godziny,
        'brak_stawki': not stawka,
        'dzis': suma('dzis'),
        'tempo': suma('tempo'),
        'szacunek_dni': szacunek_dni,
        'dni_minelo': round(minelo),
        'dni_razem': round(wszystkie),
        'brak_celu': any(not m['cel'] for m in marki.values()),
        'rozliczony': any((r.rok, r.miesiac) == (dzis.year, dzis.month) for r in rozliczenia),
        'wyrownanie': _wyrownanie(rozliczenia, dzis, marki),
    }


def _wyrownanie(rozliczenia, dzis, marki):
    """Mozliwe wyrownanie za wczesniejsze miesiace kwartalu.

    Tylko w ostatnim miesiacu kwartalu i gdy oba poprzednie sa rozliczone -
    wczesniej nie wiadomo, jak skonczy sie kwartal.
    """
    if dzis.month % 3:
        return None
    poprzednie = [r for r in rozliczenia if r.rok == dzis.year and r.miesiac in (dzis.month - 2, dzis.month - 1)]
    if len(poprzednie) < 2:
        return None
    kwartal = podsumowanie_kwartalu(poprzednie, dzis.year, dzis.month // 3)
    wynik = ZERO
    for nazwa, k in kwartal['marki'].items():
        cel_miesiaca = marki[nazwa]['cel']
        cel = sum(x['target'] or 0 for x in k['miesiace'] if not x.get('brak')) + (cel_miesiaca or 0)
        if not cel_miesiaca or k['suma'] + marki[nazwa]['tempo']['sztuki'] < cel:
            continue
        for x in k['miesiace']:
            if not x.get('brak') and x['procent'] is not None and x['procent'] < 100 and x['pelna'] is not None:
                wynik += x['pelna'] - x['wyplata']
        # Trwajacy miesiac tez doszedlby do pelnej kwoty.
        t = marki[nazwa]['tempo']
        if t['czesc'] < 100:
            wynik += t['wyplata'] * 100 / t['czesc'] - t['wyplata']
    return wynik or None
