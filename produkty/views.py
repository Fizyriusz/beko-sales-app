from django.shortcuts import render, redirect, get_object_or_404
from django.contrib import messages
from .models import Produkt, Sprzedaz, Zadanie, Ekspozycja, GrupaProduktowa, Marka, KlientCounter, DzienPracy, GrafikPracy, PunktChecklisty, OdpowiedzChecklisty, TopGroup, TopSubGroup, TopListEntry, Alejka, MiejsceProduktu, ObiektMapy, Hala, TargetHali, \
GRUPA_BEKO_MARKI, GRUPA_WHIRLPOOL_MARKI
from . import prognoza as prognoza_mod, rozliczenia as rozliczenia_mod, zadania_json, zadania_logika
from .models import PozycjaSDA, RozliczenieMiesieczne
from .models import ZestawSprzedazy
from .forms import RozliczenieForm, ZadanieForm, ProduktForm, AlejkaForm, ObiektMapyForm, HalaForm, TargetHaliForm
import openpyxl
from openpyxl.utils.exceptions import InvalidFileException
from zipfile import BadZipFile
from decimal import Decimal, InvalidOperation
import logging
from django.utils import timezone
from django.db.models import Sum, Count, F, Q
from collections import defaultdict
from datetime import timedelta, datetime
from rapidfuzz import fuzz, process 
import re
import json
from django.db import models, IntegrityError, transaction
from django.http import HttpResponse, JsonResponse
from django.contrib.auth.decorators import login_required
from django.contrib.admin.views.decorators import staff_member_required
from django.contrib.auth.models import User
from django.contrib.auth import logout

def custom_logout(request):
    logout(request)
    return redirect('login')
from openpyxl.styles import PatternFill, Font, Alignment, Border, Side
from openpyxl.utils import get_column_letter
from io import BytesIO
import calendar

@login_required
def test_template(request):
    try:
        template = get_template('produkty/import_form.html')
        return render(request, 'produkty/import_form.html')  # Jeśli działa, to powinno pokazać poprawny szablon
    except TemplateDoesNotExist:
        return render(request, 'produkty/home.html', {'error': 'Szablon nie istnieje'})

@login_required
def home(request):
    today = datetime.now().date()
    # Tydzień zaczyna się w poniedziałek (weekday() == 0)
    start_of_week = today - timedelta(days=today.weekday())
    end_of_week = start_of_week + timedelta(days=6)
    
    start_of_month = today.replace(day=1)
    # Znajdź ostatni dzień miesiąca
    end_of_month = (start_of_month + timedelta(days=32)).replace(day=1) - timedelta(days=1)

    # Dzis, tydzien i miesiac liczone jednym zapytaniem.
    prowizja = F('liczba_sztuk') * F('produkt__stawka') + F('prowizja')
    okresy = {
        'dzis': (today, today),
        'tydzien': (start_of_week, end_of_week),
        'miesiac': (start_of_month, end_of_month),
    }
    agregaty = {}
    for nazwa, zakres in okresy.items():
        w_okresie = Q(data_sprzedazy__range=zakres)
        agregaty[f'{nazwa}_szt'] = Sum('liczba_sztuk', filter=w_okresie)
        agregaty[f'{nazwa}_kwota'] = Sum(prowizja, filter=w_okresie, output_field=models.DecimalField())
    sumy = Sprzedaz.objects.filter(
        data_sprzedazy__range=(min(start_of_week, start_of_month), max(end_of_week, end_of_month))
    ).aggregate(**agregaty)

    licznik, _ = KlientCounter.objects.get_or_create(data=today)

    context = {
        'sumy': {k: v or 0 for k, v in sumy.items()},
        'licznik_klientow': licznik.liczba_klientow,
        'today': today,
    }

    return render(request, 'produkty/home.html', context)


@login_required
def home_postep(request):
    """Fragment strony glownej: target i trwajace zadania.

    Doczytywany osobno po otwarciu strony, bo wymaga wielu zapytan do bazy,
    a przycisk rejestracji sprzedazy ma byc dostepny od razu.
    """
    today = datetime.now().date()
    hala = request.user.hale.filter(aktywna=True).first()
    target = _postep_kwartalu(hala, today.year, TargetHali.kwartal_dla_miesiaca(today.month)) if hala else None
    zadania = [
        zadania_logika.postep_zadania(z)
        for z in Zadanie.objects.filter(data_start__lte=today, data_koniec__gte=today).order_by('data_koniec', 'nazwa')
    ]
    prognoza_dane = _prognoza(request.user, today, target)
    miesiac = Sprzedaz.objects.filter(
        data_sprzedazy__year=today.year, data_sprzedazy__month=today.month
    ).aggregate(szt=Sum('liczba_sztuk'), sprzedaz=Sum(
        F('liczba_sztuk') * F('produkt__stawka') + F('prowizja'), output_field=models.DecimalField()))
    miesiac = {k: v or 0 for k, v in miesiac.items()}
    miesiac['razem'] = miesiac['sprzedaz'] + prognoza_dane['premie']
    return render(request, 'produkty/_home_postep.html', {
        'target': target, 'zadania': zadania, 'prognoza': prognoza_dane, 'miesiac': miesiac,
    })


def _prognoza(user, today, target):
    cele = pracownicy = None
    if target:
        pracownicy = target['pracownicy']
        wiersz = next(w for w in target['wiersze'] if w['miesiac'] == today.month)
        cele = {'BEKO': wiersz['cel_beko'], 'WH': wiersz['cel_whirlpool']}
    return prognoza_mod.prognoza_miesiaca(user, today, pracownicy, cele)


@login_required
def prognoza(request):
    today = datetime.now().date()
    hala = request.user.hale.filter(aktywna=True).first()
    target = _postep_kwartalu(hala, today.year, TargetHali.kwartal_dla_miesiaca(today.month)) if hala else None
    return render(request, 'produkty/prognoza.html', {
        'p': _prognoza(request.user, today, target), 'miesiac': f'{MIESIACE_PL[today.month]} {today.year}',
    })


# Ustaw logger
logger = logging.getLogger(__name__)

@login_required
def import_excel(request):
    if request.method == 'POST' and 'file' in request.FILES:
        excel_file = request.FILES['file']
        wyzeruj_spoza = request.POST.get('wyzeruj_spoza') == 'on'
        try:
            wb = openpyxl.load_workbook(excel_file)
            sheet = wb.active
        except (InvalidFileException, BadZipFile) as e:
            logger.error(f"Nieprawidłowy plik Excel: {e}")
            return render(request, 'produkty/import_form.html', {
                'error': 'Nieprawidłowy plik Excel. Upewnij się, że przesyłasz prawidłowy plik.'
            })
        except Exception as e:
            logger.error(f"Nieoczekiwany błąd podczas wczytywania pliku: {e}")
            return render(request, 'produkty/import_form.html', {
                'error': 'Wystąpił błąd podczas przetwarzania pliku.'
            })

        import_date = datetime.now().date()
        # Klucz dopasowania = model znormalizowany (bez spacji, WIELKIE litery),
        # spojnie z tym jak modele tworza sie przy sprzedazy. Zapobiega duplikatom
        # i pominietym aktualizacjom stawek.
        existing_products = {}
        for p in Produkt.objects.all():
            existing_products.setdefault((p.model or '').strip().upper(), p)

        products_to_create = []
        products_to_update = []
        models_seen = set()

        for idx, row in enumerate(sheet.iter_rows(min_row=2, values_only=True), start=2):
            if len(row) < 4:
                logger.warning(f"Wiersz {idx} pominięty - niewystarczająca liczba kolumn.")
                continue

            grupa_towarowa, marka, model, stawka = row[0], row[1], row[2], row[3]

            if not model:
                logger.warning(f"Wiersz {idx} pominięty - brak modelu.")
                continue

            model_key = str(model).strip().upper()
            if not model_key or model_key in models_seen:
                continue
            models_seen.add(model_key)

            try:
                if stawka is None or stawka == '':
                    stawka_val = Decimal(0)
                else:
                    stawka_val = Decimal(str(stawka).replace(',', '.'))
            except (TypeError, InvalidOperation, ValueError) as e:
                logger.error(f"Błąd konwersji stawki w wierszu {idx}: {stawka}. Ustawiono 0. Błąd: {e}")
                stawka_val = Decimal(0)

            grupa_val = str(grupa_towarowa).strip() if grupa_towarowa else 'Nieznana'
            marka_val = str(marka).strip() if marka else 'Nieznana'

            if model_key in existing_products:
                p = existing_products[model_key]
                p.stawka = stawka_val
                p.grupa_towarowa = grupa_val
                p.marka = marka_val
                p.data_aktualizacji = import_date
                products_to_update.append(p)
            else:
                products_to_create.append(Produkt(
                    model=model_key,
                    stawka=stawka_val,
                    grupa_towarowa=grupa_val,
                    marka=marka_val,
                    data_aktualizacji=import_date,
                ))

        if products_to_create:
            Produkt.objects.bulk_create(products_to_create, batch_size=500)

        if products_to_update:
            Produkt.objects.bulk_update(
                products_to_update,
                ['stawka', 'grupa_towarowa', 'marka', 'data_aktualizacji'],
                batch_size=500,
            )

        # Modele obecne w bazie, ale nieobecne w tym pliku
        spoza_pliku = [p for key, p in existing_products.items() if key not in models_seen]
        wyzerowane = 0
        if wyzeruj_spoza and spoza_pliku:
            for p in spoza_pliku:
                p.stawka = Decimal(0)
            Produkt.objects.bulk_update(spoza_pliku, ['stawka'], batch_size=500)
            wyzerowane = len(spoza_pliku)

        return render(request, 'produkty/import_success.html', {
            'liczba_nowych': len(products_to_create),
            'liczba_zaktualizowanych': len(products_to_update),
            'liczba_spoza': len(spoza_pliku),
            'wyzerowane': wyzerowane,
            'wyzeruj_spoza': wyzeruj_spoza,
            'data_importu': import_date,
        })
    elif request.method == 'POST':
        # Brak pliku w żądaniu POST
        return render(request, 'produkty/import_form.html', {'error': 'Nie wybrano pliku do importu.'})

    return render(request, 'produkty/import_form.html')

logger = logging.getLogger(__name__)


def _zapisz_sprzedaz_i_zadania(zatwierdzone_modele, data_sprzedazy, nowe_modele_marki=None, user=None):
    if nowe_modele_marki is None:
        nowe_modele_marki = {}

    for model in zatwierdzone_modele:
        marka_val = nowe_modele_marki.get(model, 'Nieznana')
        produkt, created = Produkt.objects.get_or_create(
            model=model,
            defaults={'stawka': 0, 'grupa_towarowa': 'NIEZNANA', 'marka': marka_val}
        )
        if not created and produkt.marka == 'Nieznana' and marka_val != 'Nieznana':
            produkt.marka = marka_val
            produkt.save()
        sprzedaz = Sprzedaz.objects.create(
            produkt=produkt,
            data_sprzedazy=data_sprzedazy,
            liczba_sztuk=1,
            user=user,
        )

        # Tylko zadania obejmujace ten produkt i aktywne w dniu sprzedazy.
        wszystkie_zadania = Zadanie.objects.filter(
            data_start__lte=data_sprzedazy,
            data_koniec__gte=data_sprzedazy,
            produkty=produkt,
        )
        for zadanie in wszystkie_zadania:
            if (zadanie.typ == 'MIX_MNOZNIK'
                    and zadanie.mnoznik_mix is not None
                    and zadanie.prog_mix is not None):
                zadania_logika.nalicz_bonus(zadanie)


@login_required
def sprzedaz(request):
    if request.method == 'POST':
        if 'sugestie_zatwierdzone' in request.POST:
            data_sprzedazy = request.POST.get('data_sprzedazy')

            zatwierdzone_modele = []
            for key in request.POST:
                if key.startswith('model_'):
                    model = request.POST[key].strip().upper()
                    zatwierdzone_modele.append(model)

            nowe_modele_marki = {}
            for key in request.POST:
                if key.startswith('nowy_model_'):
                    model_idx = key.split('_')[-1]
                    model = request.POST[key].strip().upper()
                    marka_nazwa = request.POST.get(f'marka_dla_{model_idx}')
                    if not marka_nazwa:
                        marka_nazwa = 'Nieznana'
                    nowe_modele_marki[model] = marka_nazwa
                    zatwierdzone_modele.append(model)

            _zapisz_sprzedaz_i_zadania(zatwierdzone_modele, data_sprzedazy, nowe_modele_marki, user=request.user)
            zadania_logika.zapisz_zestawy_z_formularza(request.POST, data_sprzedazy, user=request.user)
            return redirect('produkty:sprzedaz_sukces')

        data_sprzedazy = request.POST.get('data_sprzedazy')
        modele_sprzedazy = request.POST.get('modele_sprzedazy')

        if not (modele_sprzedazy or '').strip():
            messages.error(request, 'Nic nie zapisano: nie dodano żadnego modelu.')
            return redirect('produkty:sprzedaz')

        if modele_sprzedazy:
            modele = [model.strip().upper() for model in modele_sprzedazy.split('\n') if model.strip()]
        else:
            modele = []

        wszystkie_modele = Produkt.objects.values_list('model', flat=True)
        marki = Produkt.objects.exclude(marka__isnull=True).exclude(marka='').exclude(marka='Nieznana').exclude(marka='NIEZNANA').values_list('marka', flat=True).distinct().order_by('marka')

        sugestie = []
        zatwierdzone_modele = []
        nieznane_modele = []

        for model in modele:
            if model in wszystkie_modele:
                zatwierdzone_modele.append(model)
            else:
                najlepszy_wynik = process.extractOne(model, wszystkie_modele, scorer=fuzz.ratio)
                if najlepszy_wynik and najlepszy_wynik[1] > 80:
                    sugestie.append((model, najlepszy_wynik[0]))
                else:
                    nieznane_modele.append(model)

        if sugestie or nieznane_modele:
            context = {
                'sugestie': sugestie,
                'nieznane_modele': nieznane_modele,
                'data_sprzedazy': data_sprzedazy,
                'zatwierdzone_modele': zatwierdzone_modele,
                'marki': marki,
                # Zestawy podane w pierwszym kroku przechodza dalej jako ukryte pola.
                'zestawy_pola': [(k, v) for k, v in request.POST.items() if k.startswith('zestaw_')],
            }
            return render(request, 'produkty/sprzedaz_sugestie.html', context)

        _zapisz_sprzedaz_i_zadania(zatwierdzone_modele, data_sprzedazy, user=request.user)
        zadania_logika.zapisz_zestawy_z_formularza(request.POST, data_sprzedazy, user=request.user)
        return redirect('produkty:sprzedaz_sukces')

    prefilled_model = request.GET.get('model', '')
    today_str = timezone.now().date().strftime('%Y-%m-%d')
    # Zadania zestawowe z ostatnich miesiecy - formularz pokazuje pytanie o zestaw
    # tylko dla zadan aktywnych w wybranym dniu (sprawdza to JS po zmianie daty).
    od_kiedy = timezone.now().date() - timedelta(days=90)
    zadania_zestawowe = [
        {'id': z.id, 'nazwa': z.nazwa, 'start': z.data_start.isoformat(), 'koniec': z.data_koniec.isoformat()}
        for z in Zadanie.objects.filter(typ=Zadanie.Typ.ZESTAW, data_koniec__gte=od_kiedy).order_by('nazwa')
    ]
    context = {
        'prefilled_model': prefilled_model,
        'today': today_str,
        'zadania_zestawowe': zadania_zestawowe,
    }
    return render(request, 'produkty/sprzedaz.html', context)

@login_required
def modele_json(request):
    """Wszystkie modele do podpowiedzi: [[model, marka], ...]. Filtruje przegladarka."""
    modele = [[m, marka or ''] for m, marka in Produkt.objects.order_by('model').values_list('model', 'marka')]
    odpowiedz = JsonResponse(modele, safe=False)
    odpowiedz['Cache-Control'] = 'private, max-age=300'
    return odpowiedz


def _sprzedaz_do_zmiany(request, sprzedaz_id):
    """Sprzedaz moze zmienic jej autor albo admin."""
    dostepne = Sprzedaz.objects.select_related('produkt')
    if not request.user.is_staff:
        dostepne = dostepne.filter(user=request.user)
    return get_object_or_404(dostepne, id=sprzedaz_id)


@login_required
def sprzedaz_edytuj(request, sprzedaz_id):
    wpis = _sprzedaz_do_zmiany(request, sprzedaz_id)
    dane = {'model': wpis.produkt.model, 'liczba': wpis.liczba_sztuk, 'data': wpis.data_sprzedazy.isoformat()}
    blad = None
    if request.method == 'POST':
        dane = {k: request.POST.get(k, '').strip() for k in dane}
        produkt = Produkt.objects.filter(model__iexact=dane['model']).first()
        try:
            dzien = datetime.strptime(dane['data'], '%Y-%m-%d').date()
        except ValueError:
            dzien = None
        if produkt is None:
            blad = 'Nie ma takiego modelu w bazie. Wybierz model z podpowiedzi.'
        elif dzien is None:
            blad = 'Podaj poprawną datę.'
        elif not dane['liczba'].isdecimal() or not 1 <= int(dane['liczba']) <= 1000:
            blad = 'Liczba sztuk musi być od 1 do 1000.'
        else:
            stary = (wpis.produkt, wpis.data_sprzedazy)
            if stary != (produkt, dzien):
                wpis.prowizja = 0  # bonus nalezal do starego modelu / dnia
            wpis.produkt, wpis.data_sprzedazy, wpis.liczba_sztuk = produkt, dzien, int(dane['liczba'])
            with transaction.atomic():
                wpis.save()
                zadania_logika.przelicz_bonusy([stary, (produkt, dzien)])
            messages.success(request, f'Poprawiono: {produkt.model}, {wpis.liczba_sztuk} szt.')
            return redirect('produkty:daily_sales', dzien.year, dzien.month, dzien.day)
    return render(request, 'produkty/sprzedaz_edytuj.html', {'wpis': wpis, 'dane': dane, 'blad': blad})


@login_required
def sprzedaz_usun(request, sprzedaz_id):
    wpis = _sprzedaz_do_zmiany(request, sprzedaz_id)
    dzien = wpis.data_sprzedazy
    if request.method == 'POST':
        with transaction.atomic():
            wpis.delete()
            zadania_logika.przelicz_bonusy([(wpis.produkt, dzien)])
        messages.success(request, f'Usunięto: {wpis.produkt.model}, {wpis.liczba_sztuk} szt.')
    return redirect('produkty:daily_sales', dzien.year, dzien.month, dzien.day)


@login_required
def sprzedaz_sukces(request):
    return render(request, 'produkty/sprzedaz_sukces.html')

@login_required
def podsumowanie_sprzedazy(request):
    data_od_str = request.GET.get('data_od')
    data_do_str = request.GET.get('data_do')
    produkt_nazwa = request.GET.get('produkt')
    marka_nazwa = request.GET.get('marka')

    # Normalize empty strings to None
    if not data_od_str:
        data_od_str = None
    if not data_do_str:
        data_do_str = None

    if not data_od_str and not data_do_str:
        today = datetime.now().date()
        start_of_month = today.replace(day=1)
        end_of_month = (start_of_month + timedelta(days=32)).replace(day=1) - timedelta(days=1)
        
        data_od = start_of_month
        data_do = end_of_month
    else:
        try:
            data_od = datetime.strptime(data_od_str, '%Y-%m-%d').date() if data_od_str else None
        except ValueError:
            data_od = None
        try:
            data_do = datetime.strptime(data_do_str, '%Y-%m-%d').date() if data_do_str else None
        except ValueError:
            data_do = None

    # Base monthly navigation on data_od if available, otherwise today
    base_date = data_od if data_od else datetime.now().date()
    current_month_start = base_date.replace(day=1)
    
    prev_month_end = current_month_start - timedelta(days=1)
    prev_month_start = prev_month_end.replace(day=1)

    next_month_start = (current_month_start + timedelta(days=32)).replace(day=1)
    next_month_end = (next_month_start + timedelta(days=32)).replace(day=1) - timedelta(days=1)

    sprzedaz_qs = Sprzedaz.objects.select_related('produkt').all()

    if data_od:
        sprzedaz_qs = sprzedaz_qs.filter(data_sprzedazy__gte=data_od)
    if data_do:
        sprzedaz_qs = sprzedaz_qs.filter(data_sprzedazy__lte=data_do)
    if produkt_nazwa:
        sprzedaz_qs = sprzedaz_qs.filter(produkt__model__icontains=produkt_nazwa)
    if marka_nazwa:
        sprzedaz_qs = sprzedaz_qs.filter(produkt__marka__icontains=marka_nazwa)

    # Annotate with the commission for each sale.
    # Prowizja = baza (liczba_sztuk * stawka) + bonus z zadan (pole prowizja),
    # spojnie z widokiem dziennym (daily_sales_view).
    sprzedaz_annotated = sprzedaz_qs.annotate(
        prowizja_baza=models.F('liczba_sztuk') * models.F('produkt__stawka'),
        obliczona_prowizja=models.F('liczba_sztuk') * models.F('produkt__stawka') + models.F('prowizja'),
    )

    sprzedaz_podsumowanie = (
        sprzedaz_annotated
        .values('produkt__marka', 'produkt__model', 'produkt__stawka')
        .annotate(
            liczba_sztuk=Sum('liczba_sztuk'),
            suma_prowizji=Sum('obliczona_prowizja')
        )
        .order_by('-suma_prowizji')
    )

    # Dictionary for tests
    sprzedaz_dict = {}
    for s in sprzedaz_podsumowanie:
        marka = s['produkt__marka'] or ''
        model = s['produkt__model'] or ''
        key = f"{marka}_{model}"
        sprzedaz_dict[key] = {
            'marka': marka,
            'model': model,
            'stawka': s['produkt__stawka'],
            'suma_prowizji': s['suma_prowizji'],
            'liczba_sztuk': s['liczba_sztuk']
        }

    # ==== Zadania: premie progowe i bonusy mnoznikowe ====
    # Wczesniej pokazywaly sie tylko zadania z premia progowa > 0, wiec zadania
    # typu "Mix mnoznik" (bonus naliczany per sprzedaz) nigdy nie byly widoczne,
    # tak samo jak zadania wykonane, ale bez ustawionej kwoty premii.
    zakres_od = data_od or data_do
    zakres_do = data_do or data_od

    task_rewards = []
    premie_progowe = Decimal("0.00")

    if zakres_od and zakres_do:
        tasks = Zadanie.objects.filter(
            data_start__lte=zakres_do, data_koniec__gte=zakres_od
        ).prefetch_related('produkty')

        for task in tasks:
            w = zadania_logika.wynik_zadania(task)
            premia = w['premia']
            bonus_mnoznik = w['bonus_mnoznik']
            premie_progowe += premia

            task_rewards.append({
                'id': task.id,
                'nazwa': task.nazwa,
                'typ': task.get_typ_display(),
                'sprzedane': w['wynik'],
                'jednostka': w['jednostka'],
                'prog_1': w['prog_1'],
                'prog_2': w['prog_2'],
                'prog_mix': task.prog_mix,
                'prog_osiagniety': w['prog_osiagniety'],
                'premia': premia,
                'bonus_mnoznik': bonus_mnoznik,
                'zarobek': premia + bonus_mnoznik,
                'wykonane': w['wykonane'],
                'sda': w['sda'],
                'data_start': task.data_start,
                'data_koniec': task.data_koniec,
            })

        # Wykonane na gorze, potem wedlug zarobku.
        task_rewards.sort(key=lambda t: (not t['wykonane'], -t['zarobek'], t['nazwa']))

    zadania_wykonane = [t for t in task_rewards if t['wykonane']]

    grupa_beko_marki = list(GRUPA_BEKO_MARKI)
    grupa_whirlpool_marki = list(GRUPA_WHIRLPOOL_MARKI)

    grupa_beko = []
    grupa_whirlpool = []
    inne = []

    for s in sprzedaz_podsumowanie:
        marka = s['produkt__marka'].upper() if s['produkt__marka'] else ''
        if marka in grupa_beko_marki:
            grupa_beko.append(s)
        elif marka in grupa_whirlpool_marki:
            grupa_whirlpool.append(s)
        else:
            inne.append(s)

    def _podsumuj(wiersze):
        return {
            'sztuki': sum(w['liczba_sztuk'] or 0 for w in wiersze),
            'prowizja': sum((w['suma_prowizji'] or Decimal('0.00')) for w in wiersze),
            'modele': len(wiersze),
        }

    suma_beko = _podsumuj(grupa_beko)
    suma_whirlpool = _podsumuj(grupa_whirlpool)
    suma_inne = _podsumuj(inne)

    agregaty = sprzedaz_annotated.aggregate(
        calkowita_liczba_sztuk=Sum('liczba_sztuk'),
        calkowita_prowizja=Sum('obliczona_prowizja'),
        suma_bazowa=Sum('prowizja_baza'),
        suma_bonusow=Sum('prowizja'),
    )

    # Rozbicie zarobku: sama sprzedaz vs zadania vs suma.
    # Bonus mnoznikowy jest zapisany przy sprzedazy (pole prowizja), a premie
    # progowe licza sie osobno - dzieki temu nic nie jest liczone podwojnie.
    prowizja_ze_sprzedazy = agregaty['suma_bazowa'] or Decimal("0.00")
    bonus_mnoznikowy = agregaty['suma_bonusow'] or Decimal("0.00")
    prowizja_z_zadan = bonus_mnoznikowy + premie_progowe
    suma_calkowita = prowizja_ze_sprzedazy + prowizja_z_zadan

    # Postep targetu hali dla kwartalu obejmujacego wybrany okres.
    postep_targetu = None
    hale_uzytkownika = request.user.hale.filter(aktywna=True) if request.user.is_authenticated else Hala.objects.none()
    hala_uzytkownika = hale_uzytkownika.first()
    if hala_uzytkownika:
        baza = data_od or datetime.now().date()
        postep_targetu = _postep_kwartalu(
            hala_uzytkownika, baza.year, TargetHali.kwartal_dla_miesiaca(baza.month)
        )

    # Pobranie unikalnych marek dla filtra
    dostepne_marki = Produkt.objects.exclude(marka__isnull=True).exclude(marka='').exclude(marka='Nieznana').exclude(marka='NIEZNANA').values_list('marka', flat=True).distinct().order_by('marka')

    context = {
        'grupa_beko': grupa_beko,
        'grupa_whirlpool': grupa_whirlpool,
        'grupa_inne': inne,
        'suma_beko': suma_beko,
        'suma_whirlpool': suma_whirlpool,
        'suma_inne': suma_inne,
        'grupa_beko_marki': grupa_beko_marki,
        'grupa_whirlpool_marki': grupa_whirlpool_marki,
        'postep_targetu': postep_targetu,
        'liczba_sztuk': agregaty['calkowita_liczba_sztuk'] or 0,
        'calkowita_prowizja': agregaty['calkowita_prowizja'] or 0,
        'prowizja_ze_sprzedazy': prowizja_ze_sprzedazy,
        'bonus_mnoznikowy': bonus_mnoznikowy,
        'premie_progowe': premie_progowe,
        'prowizja_z_zadan': prowizja_z_zadan,
        'suma_calkowita': suma_calkowita,
        'zadania_wykonane': zadania_wykonane,
        'data_od': data_od,
        'data_do': data_do,
        'produkt': produkt_nazwa or '',
        'marka': marka_nazwa or '',
        'prev_month_data_od': prev_month_start.strftime('%Y-%m-%d'),
        'prev_month_data_do': prev_month_end.strftime('%Y-%m-%d'),
        'next_month_data_od': next_month_start.strftime('%Y-%m-%d'),
        'next_month_data_do': next_month_end.strftime('%Y-%m-%d'),
        'sprzedaz': sprzedaz_dict,
        'task_rewards': task_rewards,
        'dostepne_marki': dostepne_marki,
    }

    return render(request, 'produkty/podsumowanie_sprzedazy.html', context)

@login_required
def wyciagnij_liste_modeli(request):
    if request.method == 'POST':
        tekst = request.POST.get('tekst_sprzedazy', '')
        # Wyciągnięcie sekcji MOJE
        wzorzec_moje = re.compile(r'MOJE\s*(.*?)\s*(INNE|$)', re.S)
        wynik_moje = wzorzec_moje.search(tekst)
        if wynik_moje:
            lista_modeli = wynik_moje.group(1).split('\n')
            # Filtrowanie tylko rzeczywistych modeli (np. brak spacji, tylko duże litery i cyfry)
            lista_modeli = [
                model.strip() for model in lista_modeli
                if re.match(r'^[A-Z0-9]+$', model.strip())
            ]
        else:
            lista_modeli = []

        context = {'lista_modeli': lista_modeli}
        return render(request, 'produkty/wyciagnij_liste_modeli.html', context)
    else:
        return render(request, 'produkty/wyciagnij_liste_modeli.html')



@login_required
def ekspozycja_form(request, grupa_id):
    grupa = get_object_or_404(GrupaProduktowa, id=grupa_id)
    marki = Marka.objects.all()

    # Pobierz wszystkie grupy w kolejności po ID
    wszystkie_grupy = list(GrupaProduktowa.objects.order_by('id'))
    obecny_index = wszystkie_grupy.index(grupa)

    # Określ poprzednią i następną grupę
    poprzednia_grupa = wszystkie_grupy[obecny_index - 1] if obecny_index > 0 else None
    nastepna_grupa = wszystkie_grupy[obecny_index + 1] if obecny_index < len(wszystkie_grupy) - 1 else None

    if request.method == 'POST':
        # Usuń istniejące rekordy dla tej grupy, aby uniknąć duplikatów
        Ekspozycja.objects.filter(grupa=grupa).delete()

        for marka in marki:
            liczba = int(request.POST.get(f'marka_{marka.id}', 0))
            Ekspozycja.objects.create(
                grupa=grupa,
                marka=marka,
                liczba=liczba
            )
        
        # Przejdź do następnej grupy lub wyświetl podsumowanie
        if nastepna_grupa:
            return redirect('produkty:ekspozycja_form', grupa_id=nastepna_grupa.id)
        return redirect('produkty:ekspozycja_summary')

    return render(request, 'produkty/ekspozycja_form.html', {
        'grupa': grupa,
        'marki': marki,
        'poprzednia_grupa': poprzednia_grupa,
    })

        
@login_required
def ekspozycja_summary(request):
    # Pobierz wszystkie dane ekspozycji z bazy danych
    ekspozycje = Ekspozycja.objects.select_related('grupa', 'marka').all()

    # Przygotuj dane do wyświetlenia w podsumowaniu
    grupy = GrupaProduktowa.objects.all()

    dane_podsumowania = []
    for grupa in grupy:
        marki_ekspozycji = ekspozycje.filter(grupa=grupa)
        dane_podsumowania.append({
            'grupa': grupa.nazwa,
            'marki': marki_ekspozycji,
        })

    return render(request, 'produkty/ekspozycja_summary.html', {
        'dane_podsumowania': dane_podsumowania,
    })

@staff_member_required
def reset_sprzedaz(request):
    """Kasuje cala sprzedaz wszystkich kont - tylko admin i po wpisaniu slowa USUN."""
    if request.method == 'POST':
        if request.POST.get('potwierdzenie', '').strip().upper() not in ('USUŃ', 'USUN'):
            messages.error(request, 'Nic nie usunięto. Aby skasować sprzedaż, wpisz słowo USUŃ.')
            return redirect('produkty:podsumowanie_sprzedazy')
        Sprzedaz.objects.all().delete()
        messages.success(request, 'Usunięto całą sprzedaż.')
        return redirect('produkty:podsumowanie_sprzedazy')
    return redirect('produkty:podsumowanie_sprzedazy')

@login_required
def klienci(request):
    today = timezone.now().date()
    counter, created = KlientCounter.objects.get_or_create(data=today)
    
    context = {
        'counter': counter,
    }
    return render(request, 'produkty/klienci.html', context)

@login_required
def zmien_licznik(request, operacja):
    if request.method == 'POST':
        today = timezone.now().date()
        counter, created = KlientCounter.objects.get_or_create(data=today)
        
        if operacja == 'plus':
            counter.liczba_klientow += 1
        elif operacja == 'minus' and counter.liczba_klientow > 0:
            counter.liczba_klientow -= 1
            
        counter.save()
        
        if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
            return JsonResponse({'liczba_klientow': counter.liczba_klientow})
        
    return redirect('produkty:klienci')

@login_required
def eksportuj_ekspozycje_xlsx(request):
    # Tworzenie nowego arkusza Excel
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Ekspozycja"
    
    # Pobieranie danych
    grupy = GrupaProduktowa.objects.all().order_by('id')
    marki = Marka.objects.all().order_by('id')
    ekspozycje = Ekspozycja.objects.select_related('grupa', 'marka').all()
    
    # Stylizacja
    header_fill = PatternFill(start_color="2C3E50", end_color="2C3E50", fill_type="solid")
    header_font = Font(color="FFFFFF", bold=True)
    header_alignment = Alignment(horizontal='center', vertical='center')
    thin_border = Border(left=Side(style='thin'), right=Side(style='thin'), top=Side(style='thin'), bottom=Side(style='thin'))
    
    # Nagłówki
    ws['A1'] = "Lista TOTAL duża AGD udziały producentów"
    ws['A1'].font = Font(bold=True)
    ws.merge_cells('A1:BV1')
    
    ws['A2'] = "Kategoria"
    ws['A2'].fill = header_fill
    ws['A2'].font = header_font
    ws['A2'].alignment = header_alignment
    ws['A2'].border = thin_border
    
    ws['B2'] = "Produkty TOTAL suma"
    ws['B2'].fill = header_fill
    ws['B2'].font = header_font
    ws['B2'].alignment = header_alignment
    ws['B2'].border = thin_border
    
    # Dodawanie nagłówków marek
    col_index = 3
    for marka in marki:
        col_letter = get_column_letter(col_index)
        ws[f'{col_letter}2'] = f"{marka.nazwa} ilość"
        ws[f'{col_letter}2'].fill = header_fill
        ws[f'{col_letter}2'].font = header_font
        ws[f'{col_letter}2'].alignment = header_alignment
        ws[f'{col_letter}2'].border = thin_border
        
        col_letter = get_column_letter(col_index + 1)
        ws[f'{col_letter}2'] = f"{marka.nazwa} %"
        ws[f'{col_letter}2'].fill = header_fill
        ws[f'{col_letter}2'].font = header_font
        ws[f'{col_letter}2'].alignment = header_alignment
        ws[f'{col_letter}2'].border = thin_border
        
        col_index += 2
    
    # Wypełnianie danymi
    row_index = 3
    for grupa in grupy:
        # Nazwa grupy
        ws[f'A{row_index}'] = grupa.nazwa
        ws[f'A{row_index}'].border = thin_border
        
        # Obliczanie sumy dla grupy
        suma_grupa = sum([ekspozycja.liczba for ekspozycja in ekspozycje.filter(grupa=grupa)])
        ws[f'B{row_index}'] = suma_grupa
        ws[f'B{row_index}'].border = thin_border
        
        # Wypełnianie danymi dla każdej marki
        col_index = 3
        for marka in marki:
            try:
                ekspozycja = ekspozycje.get(grupa=grupa, marka=marka)
                liczba = ekspozycja.liczba
            except Ekspozycja.DoesNotExist:
                liczba = 0
            
            # Ilość
            col_letter = get_column_letter(col_index)
            ws[f'{col_letter}{row_index}'] = liczba
            ws[f'{col_letter}{row_index}'].border = thin_border
            
            # Procent
            col_letter = get_column_letter(col_index + 1)
            if suma_grupa > 0:
                procent = (liczba / suma_grupa) * 100
                ws[f'{col_letter}{row_index}'] = f"{procent:.1f}%"
            else:
                ws[f'{col_letter}{row_index}'] = "#DIV/0!"
            ws[f'{col_letter}{row_index}'].border = thin_border
            
            col_index += 2
        
        row_index += 1
    
    # Dodawanie wiersza podsumowania
    ws[f'A{row_index}'] = "Udziały producenta w ekspozycji produktów TOTAL"
    ws[f'A{row_index}'].border = thin_border
    
    # Obliczanie sumy całkowitej
    suma_total = sum([ekspozycja.liczba for ekspozycja in ekspozycje])
    ws[f'B{row_index}'] = suma_total
    ws[f'B{row_index}'].border = thin_border
    
    # Wypełnianie podsumowania dla każdej marki
    col_index = 3
    for marka in marki:
        suma_marka = sum([ekspozycja.liczba for ekspozycja in ekspozycje.filter(marka=marka)])
        
        # Ilość
        col_letter = get_column_letter(col_index)
        ws[f'{col_letter}{row_index}'] = suma_marka
        ws[f'{col_letter}{row_index}'].border = thin_border
        
        # Procent
        col_letter = get_column_letter(col_index + 1)
        if suma_total > 0:
            procent = (suma_marka / suma_total) * 100
            ws[f'{col_letter}{row_index}'] = f"{procent:.1f}%"
        else:
            ws[f'{col_letter}{row_index}'] = "#DIV/0!"
        ws[f'{col_letter}{row_index}'].border = thin_border
        
        col_index += 2
    
    # Dostosowanie szerokości kolumn
    for col in range(1, col_index):
        ws.column_dimensions[get_column_letter(col)].width = 15
    
    # Zapisywanie do bufora i zwracanie jako odpowiedź HTTP
    buffer = BytesIO()
    wb.save(buffer)
    buffer.seek(0)
    
    response = HttpResponse(
        buffer.getvalue(),
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    )
    response['Content-Disposition'] = 'attachment; filename=ekspozycja.xlsx'
    
    return response

@login_required
def delete_all_models(request):
    if request.method == 'POST':
        # Usuwanie wszystkich produktów
        Produkt.objects.all().delete()
        return render(request, 'produkty/import_success.html', {'message': 'Wszystkie modele zostały usunięte.'})
    
    # Jeśli nie jest to POST, przekieruj na stronę importu
    return redirect('produkty:import_excel')

@login_required
def zadania_management(request):
    """Widok do zarządzania zadaniami"""
    today = datetime.now().date()
    return redirect('produkty:zadania_view', year=today.year, month=today.month)

@login_required
def zadania_view(request, year, month):
    """Widok do wyświetlania zadań w ujęciu miesięcznym"""
    first_day_of_month = datetime(year, month, 1)
    last_day_of_month = (first_day_of_month + timedelta(days=32)).replace(day=1) - timedelta(days=1)

    # Zadanie pokazujemy w danym miesiacu, jesli jego okres nachodzi na ten
    # miesiac (obsluguje zadania rozpiete na przelomie miesiecy).
    zadania = Zadanie.objects.filter(
        data_start__lte=last_day_of_month,
        data_koniec__gte=first_day_of_month,
    ).order_by('-data_start')

    prev_month_date = first_day_of_month - timedelta(days=1)
    next_month_date = (first_day_of_month + timedelta(days=32)).replace(day=1)

    context = {
        'zadania': [zadania_logika.postep_zadania(z) for z in zadania],
        'year': year,
        'month': month,
        'month_name': MIESIACE_PL[month],
        'prev_year': prev_month_date.year,
        'prev_month': prev_month_date.month,
        'next_year': next_month_date.year,
        'next_month': next_month_date.month,
    }
    return render(request, 'produkty/zadania.html', context)


def _zapisz_zadanie_z_formularza(request, form):
    """Zapis zadania; dla SDA dodatkowo zapisuje tabele punktow i stawek."""
    zadanie = form.save()
    if zadanie.typ == Zadanie.Typ.SDA_PUNKTY and form.pozycje_sda is not None:
        ze_stawka = zadania_logika.zapisz_pozycje_sda(
            zadanie, form.pozycje_sda, getattr(form, 'ekspresy_lista', [])
        )
        if ze_stawka:
            messages.warning(
                request,
                "Te modele SDA mają w liście produktów stawkę większą od 0, więc ich prowizja "
                "może liczyć się podwójnie (stawka produktu + zadanie SDA): " + ", ".join(ze_stawka)
                + ". Jeśli za SDA płacą tylko stawki z zadania, ustaw im stawkę 0 w liście produktów.",
            )
    return zadanie


def _produkty_do_wyboru():
    """Lekka lista produktow do wybieraka w formularzu zadania (tylko id i model)."""
    return list(Produkt.objects.only('id', 'model').order_by('model'))


def _wybrane_produkty(request, domyslne):
    """Zbior id wybranych produktow.

    Po nieudanym zapisie (POST z bledem) bierzemy wybor z formularza,
    zeby uzytkownik nie musial wybierac produktow od nowa.
    """
    if request.method == 'POST':
        wybrane = set()
        for pk in request.POST.getlist('produkty'):
            try:
                wybrane.add(int(pk))
            except (TypeError, ValueError):
                pass
        return wybrane
    return set(domyslne)


@login_required
def zadanie_dodaj(request):
    """Widok do dodawania nowego zadania (recznie albo z JSON)."""
    json_tekst = ''
    json_bledy = []
    if request.method == 'POST' and 'zadanie_json' in request.POST:
        json_tekst = request.POST.get('zadanie_json', '')
        form = ZadanieForm()
        try:
            wyniki = zadania_json.importuj(json_tekst, lambda f: _zapisz_zadanie_z_formularza(request, f))
        except zadania_json.BladImportu as e:
            json_bledy = e.bledy
        else:
            _komunikat_importu(request, wyniki)
            pierwsze = wyniki[0][0]
            return redirect('produkty:zadania_view', year=pierwsze.data_start.year, month=pierwsze.data_start.month)
    elif request.method == 'POST':
        form = ZadanieForm(request.POST)
        if form.is_valid():
            zadanie = _zapisz_zadanie_z_formularza(request, form)
            return redirect('produkty:zadania_view', year=zadanie.data_start.year, month=zadanie.data_start.month)
    else:
        form = ZadanieForm()

    return render(request, 'produkty/zadanie_form.html', {
        'form': form,
        'produkty_lista': _produkty_do_wyboru(),
        'selected_products_pks': _wybrane_produkty(request, []),
        'json_tekst': json_tekst,
        'json_bledy': json_bledy,
    })


def _komunikat_importu(request, wyniki):
    utworzone = [z.nazwa for z, stan in wyniki if stan == 'utworzone']
    zaktualizowane = [z.nazwa for z, stan in wyniki if stan == 'zaktualizowane']
    if utworzone:
        messages.success(request, f"Dodano zadania ({len(utworzone)}): " + ", ".join(utworzone))
    if zaktualizowane:
        messages.info(request, f"Zaktualizowano istniejące zadania ({len(zaktualizowane)}): " + ", ".join(zaktualizowane))


@login_required
def zadanie_edytuj(request, zadanie_id):
    """Widok do edycji istniejącego zadania (formularzem albo przez JSON)."""
    zadanie = get_object_or_404(Zadanie, id=zadanie_id)
    json_tekst = None
    json_bledy = []

    if request.method == 'POST' and 'zadanie_json' in request.POST:
        json_tekst = request.POST.get('zadanie_json', '')
        form = ZadanieForm(instance=zadanie)
        try:
            wyniki = zadania_json.importuj(
                json_tekst, lambda f: _zapisz_zadanie_z_formularza(request, f), instancja=zadanie
            )
        except zadania_json.BladImportu as e:
            json_bledy = e.bledy
        else:
            _komunikat_importu(request, wyniki)
            zadanie = wyniki[0][0]
            return redirect('produkty:zadania_view', year=zadanie.data_start.year, month=zadanie.data_start.month)
    elif request.method == 'POST':
        form = ZadanieForm(request.POST, instance=zadanie)
        if form.is_valid():
            zadanie = _zapisz_zadanie_z_formularza(request, form)
            return redirect('produkty:zadania_view', year=zadanie.data_start.year, month=zadanie.data_start.month)
    else:
        form = ZadanieForm(instance=zadanie)

    if json_tekst is None:
        json_tekst = zadania_json.jako_tekst(zadania_json.zadanie_do_json(zadanie))

    selected_products_pks = _wybrane_produkty(
        request, zadanie.produkty.values_list('pk', flat=True)
    )

    return render(request, 'produkty/zadanie_form.html', {
        'form': form,
        'zadanie': zadanie,
        'produkty_lista': _produkty_do_wyboru(),
        'selected_products_pks': selected_products_pks,
        'json_tekst': json_tekst,
        'json_bledy': json_bledy,
    })


@login_required
def zadanie_json(request, zadanie_id):
    """Podglad JSON jednego zadania (do skopiowania, np. na kolejny miesiac)."""
    zadanie = get_object_or_404(Zadanie, id=zadanie_id)
    return render(request, 'produkty/zadania_json.html', {
        'tytul': f"JSON zadania: {zadanie.nazwa}",
        'json_tekst': zadania_json.jako_tekst(zadania_json.zadanie_do_json(zadanie)),
        'powrot_rok': zadanie.data_start.year,
        'powrot_miesiac': zadanie.data_start.month,
    })


@login_required
def zadania_json_miesiac(request, year, month):
    """JSON wszystkich zadan miesiaca (lista) - mozna go wkleic jako import."""
    from datetime import date
    import calendar as _cal
    poczatek = date(year, month, 1)
    koniec = date(year, month, _cal.monthrange(year, month)[1])
    zadania = Zadanie.objects.filter(data_start__lte=koniec, data_koniec__gte=poczatek).order_by('data_start', 'nazwa')
    return render(request, 'produkty/zadania_json.html', {
        'tytul': f"JSON zadań: {month:02d}.{year}",
        'json_tekst': zadania_json.jako_tekst([zadania_json.zadanie_do_json(z) for z in zadania]),
        'powrot_rok': year,
        'powrot_miesiac': month,
    })


@login_required
def zadanie_usun(request, zadanie_id):
    """Widok do usuwania zadania"""
    zadanie = get_object_or_404(Zadanie, id=zadanie_id)
    
    if request.method == 'POST':
        month = zadanie.data_start.month
        year = zadanie.data_start.year
        zadanie.delete()
        return redirect('produkty:zadania_view', year=year, month=month)
    
    return render(request, 'produkty/zadanie_usun.html', {'zadanie': zadanie})

@login_required
def szczegoly_zadania(request, zadanie_id):
    zadanie = get_object_or_404(Zadanie, id=zadanie_id)
    modele_w_zadaniu = zadanie.produkty.all()

    sprzedaz_w_okresie = Sprzedaz.objects.filter(
        produkt__in=modele_w_zadaniu,
        data_sprzedazy__range=(zadanie.data_start, zadanie.data_koniec)
    )

    wynik = zadania_logika.postep_zadania(zadanie)
    postep = wynik['wynik']
    prog_1_status = bool(wynik['prog_1'] and postep >= wynik['prog_1'])
    prog_2_status = bool(wynik['prog_2'] and postep >= wynik['prog_2'])

    # Zadanie zestawowe: lista wpisanych zestawow (z mozliwoscia usuniecia).
    zestawy = []
    if zadanie.typ == Zadanie.Typ.ZESTAW:
        zestawy = list(zadanie.zestawy.select_related('user').all())

    # Zadanie SDA: tabela modeli z punktami, stawkami i sprzedanymi sztukami.
    pozycje_sda = []
    if zadanie.typ == Zadanie.Typ.SDA_PUNKTY:
        sztuki_sda = dict(
            sprzedaz_w_okresie.values_list('produkt').annotate(s=Sum('liczba_sztuk'))
        )
        for poz in zadanie.pozycje_sda.select_related('produkt'):
            n = sztuki_sda.get(poz.produkt_id, 0)
            pozycje_sda.append({'poz': poz, 'sztuki': n, 'punkty': n * poz.punkty})

    sprzedane_modele = sprzedaz_w_okresie.values('produkt__model', 'produkt__marka').annotate(
        ilosc=Sum('liczba_sztuk')
    ).order_by('-ilosc')

    # Analiza historyczna
    days = request.GET.get('days', '90')
    if days not in ['30', '60', '90']:
        days = '90'
    days_int = int(days)
    
    from datetime import datetime, timedelta
    today_date = datetime.now().date()
    start_date_hist = today_date - timedelta(days=days_int)
    
    historyczne_sprzedaze = Sprzedaz.objects.filter(
        produkt__in=modele_w_zadaniu,
        data_sprzedazy__range=(start_date_hist, today_date)
    ).values('produkt').annotate(ilosc=Sum('liczba_sztuk'))
    
    historia_dict = {item['produkt']: item['ilosc'] for item in historyczne_sprzedaze}

    # Sprzedaz DOKLADNIE w okresie zadania, per produkt - to wlasnie liczy sie do postepu.
    w_okresie_qs = sprzedaz_w_okresie.values('produkt').annotate(ilosc=Sum('liczba_sztuk'))
    w_okresie_dict = {item['produkt']: item['ilosc'] for item in w_okresie_qs}

    analiza_dane = []
    for prod in modele_w_zadaniu:
        sztuk = historia_dict.get(prod.id, 0)
        analiza_dane.append({
            'produkt': prod,
            'sztuk': sztuk,
            'w_okresie': w_okresie_dict.get(prod.id, 0),
        })
    analiza_dane.sort(key=lambda x: x['sztuk'], reverse=True)

    # Wskazowka diagnostyczna: sa sprzedaze modeli zadania w ostatnim okresie,
    # ale postep = 0 -> najpewniej sprzedaz ma date spoza okresu zadania.
    ma_sprzedaz_historyczna = any(item['sztuk'] > 0 for item in analiza_dane)

    context = {
        'zadanie': zadanie,
        'postep': postep,
        'sprzedane_modele': sprzedane_modele,
        'modele_w_zadaniu': modele_w_zadaniu,
        'prog_1_status': prog_1_status,
        'prog_2_status': prog_2_status,
        'analiza_dane': analiza_dane,
        'selected_days': days_int,
        'ma_sprzedaz_historyczna': ma_sprzedaz_historyczna,
        'wynik': wynik,
        'zestawy': zestawy,
        'pozycje_sda': pozycje_sda,
        'dzisiaj': timezone.now().date().isoformat(),
    }

    return render(request, 'produkty/szczegoly_zadania.html', context)


@login_required
def zestaw_dodaj(request, zadanie_id):
    """Reczne dopisanie zestawow do zadania zestawowego (np. za wczesniejszy dzien)."""
    zadanie = get_object_or_404(Zadanie, id=zadanie_id, typ=Zadanie.Typ.ZESTAW)
    if request.method == 'POST':
        try:
            dzien = datetime.strptime(request.POST.get('data', ''), '%Y-%m-%d').date()
            liczba = int(request.POST.get('liczba', ''))
        except ValueError:
            messages.error(request, "Podaj poprawną datę i liczbę zestawów.")
            return redirect('produkty:szczegoly_zadania', zadanie_id=zadanie.id)
        if liczba <= 0:
            messages.error(request, "Liczba zestawów musi być większa od 0.")
        elif not (zadanie.data_start <= dzien <= zadanie.data_koniec):
            messages.error(request, f"Data musi być w okresie zadania ({zadanie.data_start} – {zadanie.data_koniec}).")
        else:
            ZestawSprzedazy.objects.create(zadanie=zadanie, data=dzien, liczba=liczba, user=request.user)
            messages.success(request, f"Dodano {liczba} zest. z dnia {dzien}.")
    return redirect('produkty:szczegoly_zadania', zadanie_id=zadanie.id)


@login_required
def zestaw_usun(request, zestaw_id):
    zestaw = get_object_or_404(ZestawSprzedazy, id=zestaw_id)
    zadanie_id = zestaw.zadanie_id
    if request.method == 'POST':
        zestaw.delete()
        messages.success(request, "Usunięto wpis zestawu.")
    return redirect('produkty:szczegoly_zadania', zadanie_id=zadanie_id)

@login_required
def otwarcie_dnia(request):
    import datetime
    today = datetime.date.today()
    from django.utils import timezone
    from django.contrib import messages
    
    dzien, created = DzienPracy.objects.get_or_create(
        user=request.user,
        data=today,
        defaults={'czas_otwarcia': timezone.now()}
    )
    if created:
        messages.success(request, "Pomyślnie rozpoczęto dzień pracy!")
    else:
        messages.info(request, "Dzień pracy został już rozpoczęty wcześniej.")
    return redirect('produkty:home')

@login_required
def zamkniecie_dnia(request):
    import datetime
    from django.utils import timezone
    from django.contrib import messages
    today = datetime.date.today()
    
    dzien = DzienPracy.objects.filter(user=request.user, data=today).first()
    if not dzien:
        return redirect('produkty:otwarcie_dnia')
        
    # Unikamy dublowania punktów o tej samej treści w bazie danych
    all_punkty = list(PunktChecklisty.objects.filter(aktywny=True))
    seen_texts = set()
    punkty = []
    for p in all_punkty:
        if p.tekst not in seen_texts:
            seen_texts.add(p.tekst)
            punkty.append(p)
    
    if request.method == 'POST':
        notatka = request.POST.get('notatka_sprzedaz', '')
        dzien.notatka_sprzedaz = notatka
        dzien.czas_zamkniecia = timezone.now()
        dzien.save()
        
        for punkt in punkty:
            wykonano = request.POST.get(f'punkt_{punkt.id}') == 'on'
            OdpowiedzChecklisty.objects.update_or_create(
                dzien_pracy=dzien,
                punkt=punkt,
                defaults={'wykonano': wykonano}
            )
            
        messages.success(request, "Dzień pracy został pomyślnie zakończony, a raport zapisany!")
        return redirect('produkty:home')
        
    odpowiedzi = OdpowiedzChecklisty.objects.filter(dzien_pracy=dzien)
    odp_dict = {o.punkt_id: o.wykonano for o in odpowiedzi}
    
    # Obliczanie postępu w zadaniach
    zadania_progress = []
    dzisiejsze_sprzedaze = Sprzedaz.objects.filter(data_sprzedazy=today)
    
    aktywne_zadania = Zadanie.objects.filter(data_start__lte=today, data_koniec__gte=today)
    for zadanie in aktywne_zadania:
        # Zlicz ile sztuk z produktów w zadaniu sprzedano dzisiaj
        sprzedane_dzis = dzisiejsze_sprzedaze.filter(produkt__in=zadanie.produkty.all()).aggregate(models.Sum('liczba_sztuk'))['liczba_sztuk__sum'] or 0
        if sprzedane_dzis > 0:
            zadania_progress.append({
                'zadanie': zadanie.nazwa,
                'sztuki': sprzedane_dzis
            })
    
    context = {
        'dzien': dzien,
        'punkty': punkty,
        'odp_dict': odp_dict,
        'zadania_progress': zadania_progress
    }
    return render(request, 'produkty/zamkniecie_dnia.html', context)

@login_required
def checklista_podglad(request):
    import datetime
    today = datetime.date.today()
    dzien = DzienPracy.objects.filter(user=request.user, data=today).first()
    
    if not dzien:
        messages.warning(request, "Musisz rozpocząć dzień pracy, aby podejrzeć checklistę.")
        return redirect('produkty:home')
        
    all_punkty = list(PunktChecklisty.objects.filter(aktywny=True))
    seen_texts = set()
    punkty = []
    for p in all_punkty:
        if p.tekst not in seen_texts:
            seen_texts.add(p.tekst)
            punkty.append(p)
            
    odpowiedzi = OdpowiedzChecklisty.objects.filter(dzien_pracy=dzien)
    odp_dict = {o.punkt_id: o.wykonano for o in odpowiedzi}
    
    if request.method == 'POST':
        for punkt in punkty:
            wykonano = request.POST.get(f'punkt_{punkt.id}') == 'on'
            OdpowiedzChecklisty.objects.update_or_create(
                dzien_pracy=dzien,
                punkt=punkt,
                defaults={'wykonano': wykonano}
            )
        messages.success(request, "Checklista została zaktualizowana.")
        return redirect('produkty:checklista_podglad')

    return render(request, 'produkty/checklista_podglad.html', {
        'dzien': dzien,
        'punkty': punkty,
        'odp_dict': odp_dict
    })

@login_required
def grafik_view(request):
    import datetime
    today = datetime.date.today()
    month = int(request.GET.get('month', today.month))
    year = int(request.GET.get('year', today.year))
    
    is_admin = request.user.is_superuser or request.user.is_staff
    
    if is_admin:
        wybrany_user = request.GET.get('user', request.user.id)
        try:
            wybrany_user_id = int(wybrany_user) if wybrany_user else request.user.id
        except ValueError:
            wybrany_user_id = request.user.id
        grafik = GrafikPracy.objects.filter(data__year=year, data__month=month, user_id=wybrany_user_id).order_by('data')
        users = User.objects.all()
    else:
        grafik = GrafikPracy.objects.filter(user=request.user, data__year=year, data__month=month).order_by('data')
        users = None
        wybrany_user_id = request.user.id

    context = {
        'grafik': grafik,
        'year': year,
        'month': month,
        'is_admin': is_admin,
        'users': users,
        'wybrany_user': wybrany_user_id
    }
    return render(request, 'produkty/grafik.html', context)

@login_required
def import_grafiku(request):
    if request.method == 'POST' and 'file' in request.FILES:
        excel_file = request.FILES['file']
        user_id = request.POST.get('user_id', request.user.id)
        
        if not (request.user.is_superuser or request.user.is_staff):
            user_id = request.user.id
            
        try:
            wb = openpyxl.load_workbook(excel_file, data_only=True)
            sheet = wb.active
        except Exception as e:
            logger.error(f"Error loading excel: {e}")
            users = User.objects.all() if (request.user.is_superuser or request.user.is_staff) else None
            return render(request, 'produkty/import_grafiku.html', {'error': 'Nieprawidłowy plik.', 'users': users})
            
        import datetime as dt_mod
        from datetime import datetime, time
        from django.contrib.auth.models import User
        user_obj = User.objects.get(id=user_id)
        
        def parse_date(val):
            if isinstance(val, datetime):
                return val.date()
            if isinstance(val, dt_mod.date):
                return val
            if isinstance(val, str) and val.strip():
                clean_val = val.strip()
                for fmt in ('%Y-%m-%d', '%d.%m.%Y', '%Y/%m/%d'):
                    try:
                        return datetime.strptime(clean_val, fmt).date()
                    except ValueError:
                        continue
            return None

        def parse_time(val):
            if isinstance(val, time): 
                return val
            if isinstance(val, datetime): 
                return val.time()
            if isinstance(val, (int, float)) and 0 <= val <= 1:
                total_seconds = int(round(val * 86400))
                hours = (total_seconds // 3600) % 24
                minutes = (total_seconds % 3600) // 60
                return time(hours, minutes)
            if isinstance(val, str) and val.strip():
                val_str = val.strip()
                for fmt in ('%H:%M:%S', '%H:%M', '%I:%M %p', '%I:%M%p'):
                    try: 
                        return datetime.strptime(val_str, fmt).time()
                    except ValueError: 
                        continue
            return None

        # Dynamically detect which column contains the date
        date_col = -1
        for row in sheet.iter_rows(min_row=1, max_row=15, values_only=True):
            if not row:
                continue
            for idx in range(min(len(row), 3)): # Check columns A, B, C (0, 1, 2)
                if parse_date(row[idx]) is not None:
                    date_col = idx
                    break
            if date_col != -1:
                break

        if date_col == -1:
            date_col = 1 # fallback to column B

        for row in sheet.iter_rows(min_row=1, values_only=True):
            if len(row) <= date_col:
                continue
                
            data_val = parse_date(row[date_col])
            if not data_val:
                continue
                
            start_val = row[date_col + 1] if len(row) > date_col + 1 else None
            koniec_val = row[date_col + 2] if len(row) > date_col + 2 else None
            suma_val = row[date_col + 3] if len(row) > date_col + 3 else None
            notatka_val = row[date_col + 4] if len(row) > date_col + 4 else ''
            
            start_time = parse_time(start_val)
            koniec_time = parse_time(koniec_val)
            
            suma_dec = None
            if suma_val:
                try:
                    suma_dec = Decimal(str(suma_val).replace(',', '.'))
                except:
                    pass
                    
            GrafikPracy.objects.update_or_create(
                user=user_obj,
                data=data_val,
                defaults={
                    'godzina_rozpoczecia': start_time,
                    'godzina_zakonczenia': koniec_time,
                    'suma_godzin': suma_dec,
                    'notatka': str(notatka_val) if notatka_val else ''
                }
            )
            
        return redirect('produkty:grafik')
    
    from django.contrib.auth.models import User
    users = User.objects.all() if (request.user.is_superuser or request.user.is_staff) else None
    return render(request, 'produkty/import_grafiku.html', {'users': users})

@login_required
def calendar_view(request, year=None, month=None):
    today = datetime.now().date()
    if year is None or month is None:
        year = today.year
        month = today.month

    # Pobieranie sprzedaży dla danego miesiąca i obliczanie prowizji
    sales_in_month = Sprzedaz.objects.filter(
        data_sprzedazy__year=year,
        data_sprzedazy__month=month
    ).annotate(
        commission=models.F('liczba_sztuk') * models.F('produkt__stawka') + models.F('prowizja')
    ).values('data_sprzedazy').annotate(
        total_items=Sum('liczba_sztuk'),
        total_commission=Sum('commission')
    ).order_by('data_sprzedazy')

    sales_by_day = {
        sale['data_sprzedazy'].day: {
            'total_items': sale['total_items'],
            'total_commission': sale['total_commission']
        } for sale in sales_in_month
    }

    # Status dni pracy (otwarty/zamkniety) dla zalogowanego uzytkownika
    dni_pracy = DzienPracy.objects.filter(
        user=request.user, data__year=year, data__month=month
    )
    work_days = {
        dp.data.day: {
            'zamkniety': dp.czas_zamkniecia is not None,
        } for dp in dni_pracy
    }

    # Ustawienia kalendarza
    cal = calendar.Calendar()
    month_days = cal.monthdayscalendar(year, month)

    # Poprzedni i następny miesiąc
    first_day_of_month = datetime(year, month, 1)
    prev_month_date = first_day_of_month - timedelta(days=1)
    next_month_date = (first_day_of_month + timedelta(days=32)).replace(day=1)

    context = {
        'year': year,
        'month': month,
        'month_name': MIESIACE_PL[month],
        'month_days': month_days,
        'sales_by_day': sales_by_day,
        'suma_sztuk': sum(d['total_items'] or 0 for d in sales_by_day.values()),
        'suma_prowizji': sum(d['total_commission'] or 0 for d in sales_by_day.values()),
        'premie': zadania_logika.premie_miesiaca(
            first_day_of_month.date(), next_month_date.date() - timedelta(days=1)),
        'work_days': work_days,
        'today': today,
        'prev_year': prev_month_date.year,
        'prev_month': prev_month_date.month,
        'next_year': next_month_date.year,
        'next_month': next_month_date.month,
    }
    return render(request, 'produkty/calendar.html', context)



@login_required

def daily_sales_view(request, year, month, day):
    date_of_sales = datetime(year, month, day).date()
    sales = Sprzedaz.objects.filter(data_sprzedazy=date_of_sales).select_related('produkt', 'user').order_by('produkt__model', 'id').annotate(
        total_commission=models.F('liczba_sztuk') * models.F('produkt__stawka') + models.F('prowizja')
    )

    totals = sales.aggregate(
        total_items_sum=Sum('liczba_sztuk'),
        total_commission_sum=Sum('total_commission')
    )

    context = {
        'date_of_sales': date_of_sales,
        # Drobne AGD: pieniadze sa w zadaniu, nie w stawce produktu.
        'produkty_sda': set(PozycjaSDA.objects.filter(
            zadanie__data_start__lte=date_of_sales, zadanie__data_koniec__gte=date_of_sales,
        ).values_list('produkt_id', flat=True)),
        'sales': sales,
        'total_items': totals['total_items_sum'],
        'total_commission': totals['total_commission_sum'],
    }
    return render(request, 'produkty/daily_sales.html', context)



@staff_member_required

def delete_sales_for_day(request):

    message = ''

    if request.method == 'POST':

        date_str = request.POST.get('date')

        if date_str:

            try:

                date_to_delete = datetime.strptime(date_str, '%Y-%m-%d').date()

                sales_to_delete = Sprzedaz.objects.filter(data_sprzedazy=date_to_delete)

                count = sales_to_delete.count()

                sales_to_delete.delete()

                # Zestawy z tego dnia tez znikaja - inaczej zostalyby bez sprzedazy.
                zestawy_usuniete, _ = ZestawSprzedazy.objects.filter(data=date_to_delete).delete()

                message = f'Pomyślnie usunięto {count} rekordów sprzedaży z dnia {date_to_delete}.'
                if zestawy_usuniete:
                    message += f' Usunięto też {zestawy_usuniete} wpisów zestawów.'

            except ValueError:

                message = 'Nieprawidłowy format daty. Użyj formatu YYYY-MM-DD.'

        else:

            message = 'Proszę wybrać datę.'



    return render(request, 'produkty/delete_sales_for_day.html', {'message': message})

@login_required
def lista_produktow(request):
    produkty = Produkt.objects.all()

    # Filtering
    model_filter = request.GET.get('model', '')
    marka_filter = request.GET.get('marka', '')
    grupa_towarowa_filter = request.GET.get('grupa_towarowa', '')
    prowizja_od = request.GET.get('prowizja_od', '')
    prowizja_do = request.GET.get('prowizja_do', '')

    if model_filter:
        produkty = produkty.filter(model__icontains=model_filter)
    if marka_filter:
        produkty = produkty.filter(marka__icontains=marka_filter)
    if grupa_towarowa_filter:
        produkty = produkty.filter(grupa_towarowa__icontains=grupa_towarowa_filter)
    if prowizja_od:
        try:
            produkty = produkty.filter(stawka__gte=Decimal(prowizja_od))
        except (InvalidOperation, ValueError):
            pass  # Ignore invalid decimal values
    if prowizja_do:
        try:
            produkty = produkty.filter(stawka__lte=Decimal(prowizja_do))
        except (InvalidOperation, ValueError):
            pass  # Ignore invalid decimal values

    # Grouping
    group_by = request.GET.get('group', None)
    grouped_produkty = None

    if group_by in ['marka', 'grupa_towarowa']:
        grouped_produkty = defaultdict(list)
        for produkt in produkty.order_by(group_by):
            grouped_produkty[getattr(produkt, group_by)].append(produkt)
        # Sort the groups by key, handling None values
        grouped_produkty = dict(sorted(grouped_produkty.items(), key=lambda item: (item[0] is None, item[0])))

    # Sorting
    sort_by = request.GET.get('sort', 'model')
    if sort_by not in ['model', 'marka', 'stawka', 'grupa_towarowa']:
        sort_by = 'model'
    
    direction = request.GET.get('dir', 'asc')
    if direction == 'desc':
        sort_by = f'-{sort_by}'
    
    if not grouped_produkty:
        produkty = produkty.order_by(sort_by)

    # Listy do filtrow rozwijanych (grupy towarowe i marki) - liczone z calej bazy,
    # nie z przefiltrowanego zbioru, zeby zawsze mozna bylo wybrac dowolna wartosc.
    dostepne_grupy = (
        Produkt.objects.exclude(grupa_towarowa__isnull=True).exclude(grupa_towarowa='')
        .values_list('grupa_towarowa', flat=True).distinct().order_by('grupa_towarowa')
    )
    dostepne_marki = (
        Produkt.objects.exclude(marka__isnull=True).exclude(marka='')
        .values_list('marka', flat=True).distinct().order_by('marka')
    )

    context = {
        'produkty': produkty,
        'grouped_produkty': grouped_produkty,
        'group_by': group_by,
        'model_filter': model_filter,
        'marka_filter': marka_filter,
        'grupa_towarowa_filter': grupa_towarowa_filter,
        'prowizja_od': prowizja_od,
        'prowizja_do': prowizja_do,
        'sort': request.GET.get('sort', 'model'),
        'dir': request.GET.get('dir', 'asc'),
        'dostepne_grupy': dostepne_grupy,
        'dostepne_marki': dostepne_marki,
    }
    return render(request, 'produkty/lista_produktow.html', context)

@staff_member_required
def grupy_marki_przeglad(request):
    """Przeglad samych grup towarowych i marek (z licznikami) - do wychwycenia
    i poprawy blednie zapisanych wartosci. Kazda pozycja linkuje do listy
    produktow przefiltrowanej po tej wartosci."""
    grupy = (
        Produkt.objects.values('grupa_towarowa')
        .annotate(liczba=Count('id'))
        .order_by('grupa_towarowa')
    )
    marki = (
        Produkt.objects.values('marka')
        .annotate(liczba=Count('id'))
        .order_by('marka')
    )
    context = {
        'grupy': grupy,
        'marki': marki,
        'liczba_grup': grupy.count(),
        'liczba_marek': marki.count(),
    }
    return render(request, 'produkty/grupy_marki.html', context)

@staff_member_required
def zamiana_marka_grupa(request):
    """Narzedzie admina do masowej zamiany pol marka <-> grupa_towarowa.
    Czesty problem importu: produkt zapisuje sie jako marka='COOLING',
    grupa='BEKO' zamiast odwrotnie. Uzytkownik zaznacza grupy i/lub marki,
    widzi podglad, a dopiero potem potwierdza zamiane."""
    grupy = (
        Produkt.objects.exclude(grupa_towarowa__isnull=True).exclude(grupa_towarowa='')
        .values('grupa_towarowa').annotate(liczba=Count('id')).order_by('grupa_towarowa')
    )
    marki = (
        Produkt.objects.exclude(marka__isnull=True).exclude(marka='')
        .values('marka').annotate(liczba=Count('id')).order_by('marka')
    )
    context = {'grupy': grupy, 'marki': marki}

    if request.method == 'POST':
        wybrane_grupy = request.POST.getlist('grupa')
        wybrane_marki = request.POST.getlist('marka')
        akcja = request.POST.get('akcja')

        if not wybrane_grupy and not wybrane_marki:
            messages.error(request, "Nie zaznaczono żadnej grupy ani marki.")
            return render(request, 'produkty/zamiana_marka_grupa.html', context)

        # Produkty pasujace po WYBRANEJ grupie LUB po wybranej marce.
        q = Q()
        if wybrane_grupy:
            q |= Q(grupa_towarowa__in=wybrane_grupy)
        if wybrane_marki:
            q |= Q(marka__in=wybrane_marki)
        produkty_do_zmiany = Produkt.objects.filter(q).order_by('model')

        context['wybrane_grupy'] = wybrane_grupy
        context['wybrane_marki'] = wybrane_marki

        if akcja == 'zamien':
            count = 0
            for p in produkty_do_zmiany:
                p.marka, p.grupa_towarowa = p.grupa_towarowa, p.marka
                p.save(update_fields=['marka', 'grupa_towarowa'])
                count += 1
            messages.success(request, f"Zamieniono markę z grupą towarową dla {count} produktów.")
            return redirect('produkty:zamiana_marka_grupa')

        # akcja == 'podglad'
        context['pokaz_podglad'] = True
        context['podglad'] = produkty_do_zmiany
        context['liczba_podglad'] = produkty_do_zmiany.count()

    return render(request, 'produkty/zamiana_marka_grupa.html', context)


# ==== Mapa marketu (widok 2D z lotu ptaka) ====

# Marki wlasne - wyrozniane kolorem na mapie.
MOJE_MARKI = {'BEKO', 'WHIRLPOOL', 'GRUNDIG', 'INDESIT'}


def _mapa_dane():
    """Wspolne dane mapy dla podgladu i wersji do druku/PDF."""
    alejki = Alejka.objects.filter(aktywna=True).prefetch_related('miejsca__produkt')

    def _strona(alejka, strona):
        wynik = []
        for m in alejka.miejsca.all():
            if m.strona != strona:
                continue
            marka = (m.wyswietlana_marka or '')
            wynik.append({
                'marka': marka,
                'model': m.wyswietlany_model,
                'moja_marka': marka.strip().upper() in MOJE_MARKI,
                'z_katalogu': bool(m.produkt_id),
            })
        return wynik

    alejki_json = [
        {
            'id': a.id,
            'nazwa': a.nazwa,
            'opis': a.opis,
            'orientacja': a.orientacja,
            'dlugosc': a.dlugosc,
            'x': a.pozycja_x,
            'y': a.pozycja_y,
            'lewa': _strona(a, 'L'),
            'prawa': _strona(a, 'P'),
        }
        for a in alejki
    ]
    obiekty_json = [
        {
            'id': o.id,
            'nazwa': o.nazwa,
            'opis': o.opis,
            'typ': o.get_typ_display(),
            'x': o.pozycja_x,
            'y': o.pozycja_y,
            'w': o.szerokosc,
            'h': o.wysokosc,
        }
        for o in ObiektMapy.objects.filter(aktywny=True)
    ]
    return alejki_json, obiekty_json


@login_required
def mapa_marketu(request):
    """Podglad wszystkich alejek z lotu ptaka + szczegoly (opis, produkty)."""
    alejki_json, obiekty_json = _mapa_dane()
    return render(request, 'produkty/mapa_marketu.html', {
        'alejki_json': alejki_json,
        'obiekty_json': obiekty_json,
        'ma_alejki': bool(alejki_json or obiekty_json),
        'moje_marki': sorted(MOJE_MARKI),
    })


@login_required
def mapa_druk(request):
    """Wersja mapy do druku / zapisu jako PDF (do wyslania firmie)."""
    alejki_json, obiekty_json = _mapa_dane()
    return render(request, 'produkty/mapa_druk.html', {
        'alejki_json': alejki_json,
        'obiekty_json': obiekty_json,
        'ma_alejki': bool(alejki_json or obiekty_json),
        'moje_marki': sorted(MOJE_MARKI),
        'data_wydruku': datetime.now().date(),
    })


@staff_member_required
def mapa_zarzadzaj(request):
    """Lista alejek i obiektow mapy + dodawanie nowych."""
    form = AlejkaForm()
    obiekt_form = ObiektMapyForm()

    if request.method == 'POST':
        if request.POST.get('typ_formularza') == 'obiekt':
            obiekt_form = ObiektMapyForm(request.POST)
            if obiekt_form.is_valid():
                obiekt_form.save()
                messages.success(request, "Dodano obiekt / wykluczenie na mapie.")
                return redirect('produkty:mapa_zarzadzaj')
        else:
            form = AlejkaForm(request.POST)
            if form.is_valid():
                form.save()
                messages.success(request, "Dodano alejkę.")
                return redirect('produkty:mapa_zarzadzaj')

    return render(request, 'produkty/mapa_zarzadzaj.html', {
        'form': form,
        'obiekt_form': obiekt_form,
        'alejki': Alejka.objects.all().prefetch_related('miejsca'),
        'obiekty': ObiektMapy.objects.all(),
    })


@staff_member_required
def obiekt_edytuj(request, obiekt_id):
    obiekt = get_object_or_404(ObiektMapy, id=obiekt_id)
    if request.method == 'POST':
        form = ObiektMapyForm(request.POST, instance=obiekt)
        if form.is_valid():
            form.save()
            messages.success(request, "Zapisano obiekt.")
            return redirect('produkty:mapa_zarzadzaj')
    else:
        form = ObiektMapyForm(instance=obiekt)
    return render(request, 'produkty/obiekt_edytuj.html', {'obiekt': obiekt, 'form': form})


@staff_member_required
def obiekt_usun(request, obiekt_id):
    obiekt = get_object_or_404(ObiektMapy, id=obiekt_id)
    if request.method == 'POST':
        obiekt.delete()
        messages.success(request, "Usunięto obiekt z mapy.")
    return redirect('produkty:mapa_zarzadzaj')

@staff_member_required
def alejka_edytuj(request, alejka_id):
    """Edycja alejki oraz zarzadzanie produktami w niej."""
    alejka = get_object_or_404(Alejka, id=alejka_id)
    if request.method == 'POST':
        form = AlejkaForm(request.POST, instance=alejka)
        if form.is_valid():
            form.save()
            messages.success(request, "Zapisano alejkę.")
            return redirect('produkty:alejka_edytuj', alejka_id=alejka.id)
    else:
        form = AlejkaForm(instance=alejka)
    return render(request, 'produkty/alejka_edytuj.html', {
        'alejka': alejka,
        'form': form,
        'produkty': Produkt.objects.order_by('model'),
        'miejsca': alejka.miejsca.select_related('produkt').all(),
    })

@staff_member_required
def alejka_usun(request, alejka_id):
    alejka = get_object_or_404(Alejka, id=alejka_id)
    if request.method == 'POST':
        alejka.delete()
        messages.success(request, "Usunięto alejkę.")
        return redirect('produkty:mapa_zarzadzaj')
    return render(request, 'produkty/alejka_usun.html', {'alejka': alejka})

@staff_member_required
def miejsce_dodaj(request, alejka_id):
    """Dodanie produktu do alejki: z katalogu ALBO recznie (marka + model),
    co pozwala umiescic na mapie produkty spoza moich marek."""
    alejka = get_object_or_404(Alejka, id=alejka_id)
    if request.method == 'POST':
        strona = request.POST.get('strona', 'L')
        if strona not in ('L', 'P'):
            strona = 'L'
        try:
            pozycja = int(request.POST.get('pozycja') or 0)
        except (TypeError, ValueError):
            pozycja = 0

        produkt_id = request.POST.get('produkt')
        marka_tekst = (request.POST.get('marka_tekst') or '').strip()
        model_tekst = (request.POST.get('model_tekst') or '').strip()

        if produkt_id:
            produkt = get_object_or_404(Produkt, id=produkt_id)
            MiejsceProduktu.objects.create(
                alejka=alejka, produkt=produkt, strona=strona, pozycja=pozycja,
            )
            messages.success(request, "Dodano produkt z katalogu do alejki.")
        elif model_tekst:
            MiejsceProduktu.objects.create(
                alejka=alejka, produkt=None, strona=strona, pozycja=pozycja,
                marka_tekst=marka_tekst or 'INNA', model_tekst=model_tekst,
            )
            messages.success(request, "Dodano produkt spoza katalogu do alejki.")
        else:
            messages.error(request, "Wybierz produkt z katalogu albo wpisz model ręcznie.")
    return redirect('produkty:alejka_edytuj', alejka_id=alejka.id)

@staff_member_required
def miejsce_usun(request, miejsce_id):
    miejsce = get_object_or_404(MiejsceProduktu, id=miejsce_id)
    alejka_id = miejsce.alejka_id
    if request.method == 'POST':
        miejsce.delete()
        messages.success(request, "Usunięto produkt z alejki.")
    return redirect('produkty:alejka_edytuj', alejka_id=alejka_id)

@login_required
def product_edit(request, product_id):
    produkt = get_object_or_404(Produkt, pk=product_id)
    if request.method == 'POST':
        form = ProduktForm(request.POST, instance=produkt)
        if form.is_valid():
            form.save()
            return redirect('produkty:lista_produktow')
    else:
        form = ProduktForm(instance=produkt)
    return render(request, 'produkty/product_edit.html', {'form': form})

@staff_member_required
def product_delete(request, product_id):
    """Usuwanie pojedynczego produktu. UWAGA: kasuje tez powiazane sprzedaze
    (FK on_delete=CASCADE) - szablon ostrzega i pokazuje ich liczbe."""
    produkt = get_object_or_404(Produkt, pk=product_id)
    liczba_sprzedazy = Sprzedaz.objects.filter(produkt=produkt).count()
    if request.method == 'POST':
        model_name = produkt.model
        produkt.delete()
        messages.success(
            request,
            f"Usunięto produkt {model_name} wraz z {liczba_sprzedazy} rekordami sprzedaży."
        )
        return redirect('produkty:lista_produktow')
    return render(request, 'produkty/product_delete.html', {
        'produkt': produkt,
        'liczba_sprzedazy': liczba_sprzedazy,
    })

@staff_member_required
def polacz_produkty(request):
    """Laczenie duplikatow: przenosi historie sprzedazy (oraz przypisania do
    zadan, funkcji i mapy) z produktu zrodlowego na docelowy, po czym usuwa
    zrodlowy. Dwuetapowo: podglad -> potwierdzenie."""
    produkty = Produkt.objects.annotate(liczba_sprzedazy=Count('sprzedaz')).order_by('model')
    context = {'produkty': produkty}

    if request.method == 'POST':
        source_id = request.POST.get('source')
        target_id = request.POST.get('target')
        akcja = request.POST.get('akcja')

        if not source_id or not target_id:
            messages.error(request, "Wybierz oba produkty (źródłowy i docelowy).")
            return render(request, 'produkty/polacz_produkty.html', context)
        if source_id == target_id:
            messages.error(request, "Produkt źródłowy i docelowy muszą być różne.")
            return render(request, 'produkty/polacz_produkty.html', context)

        source = get_object_or_404(Produkt, id=source_id)
        target = get_object_or_404(Produkt, id=target_id)
        source_sprzedaz = Sprzedaz.objects.filter(produkt=source).count()

        if akcja == 'polacz':
            Sprzedaz.objects.filter(produkt=source).update(produkt=target)
            for z in source.zadania.all():
                z.produkty.add(target)
            for f in source.funkcje.all():
                f.produkty.add(target)
            MiejsceProduktu.objects.filter(produkt=source).update(produkt=target)
            source_model = source.model
            source.delete()
            messages.success(
                request,
                f"Połączono: {source_model} -> {target.model}. "
                f"Przeniesiono {source_sprzedaz} rekordów sprzedaży, usunięto duplikat."
            )
            return redirect('produkty:polacz_produkty')

        # akcja == 'podglad'
        context.update({
            'pokaz_podglad': True,
            'source': source,
            'target': target,
            'source_sprzedaz': source_sprzedaz,
            'target_sprzedaz': Sprzedaz.objects.filter(produkt=target).count(),
        })

    return render(request, 'produkty/polacz_produkty.html', context)

from .models import Funkcja, Podpowiedz

@login_required
def hub_wiedzy(request):
    funkcje = Funkcja.objects.all().order_by('nazwa')
    podpowiedzi = Podpowiedz.objects.all().order_by('tytul')
    return render(request, 'produkty/hub_wiedzy.html', {'funkcje': funkcje, 'podpowiedzi': podpowiedzi})

@login_required
def funkcja_szczegoly(request, funkcja_id):
    funkcja = get_object_or_404(Funkcja, id=funkcja_id)
    produkty = funkcja.produkty.all().order_by('grupa_towarowa', 'model')
    return render(request, 'produkty/funkcja_szczegoly.html', {'funkcja': funkcja, 'produkty': produkty})

@login_required
def podpowiedz_szczegoly(request, podpowiedz_id):
    podpowiedz = get_object_or_404(Podpowiedz, id=podpowiedz_id)
    return render(request, 'produkty/podpowiedz_szczegoly.html', {'podpowiedz': podpowiedz})

@login_required
def historia_sprzedazy_produktu(request, produkt_id):
    produkt = get_object_or_404(Produkt, id=produkt_id)
    sprzedaz_list = list(Sprzedaz.objects.filter(produkt=produkt).order_by('-data_sprzedazy'))
    suma_sztuk = 0
    suma_prowizji = Decimal('0.00')
    stawka = produkt.stawka or Decimal('0.00')
    for s in sprzedaz_list:
        # Prowizja za 1 szt. = bazowa stawka produktu + ewentualny bonus z zadania.
        s.prowizja_za_sztuke = stawka + (s.prowizja or Decimal('0.00'))
        s.prowizja_calkowita = s.liczba_sztuk * stawka + (s.prowizja or Decimal('0.00'))
        suma_sztuk += s.liczba_sztuk
        suma_prowizji += s.prowizja_calkowita
    return render(request, 'produkty/historia_sprzedazy_produktu.html', {
        'produkt': produkt,
        'sprzedaz_list': sprzedaz_list,
        'suma_sztuk': suma_sztuk,
        'suma_prowizji': suma_prowizji,
    })

from .forms import UserCreateForm, UserEditForm

@staff_member_required
def konta_lista(request):
    konta = User.objects.all().order_by('username')
    return render(request, 'produkty/konta_lista.html', {'konta': konta})

@staff_member_required
def konto_dodaj(request):
    if request.method == 'POST':
        form = UserCreateForm(request.POST)
        if form.is_valid():
            form.save()
            messages.success(request, 'Konto zostało utworzone pomyślnie.')
            return redirect('produkty:konta_lista')
    else:
        form = UserCreateForm()
    return render(request, 'produkty/konto_form.html', {'form': form, 'akcja': 'Dodaj'})

@staff_member_required
def konto_edytuj(request, user_id):
    konta_user = get_object_or_404(User, id=user_id)
    if request.method == 'POST':
        form = UserEditForm(request.POST, instance=konta_user)
        if form.is_valid():
            form.save()
            messages.success(request, 'Zaktualizowano dane konta.')
            return redirect('produkty:konta_lista')
    else:
        form = UserEditForm(instance=konta_user)
    return render(request, 'produkty/konto_form.html', {'form': form, 'akcja': 'Edytuj'})

@staff_member_required
def konto_usun(request, user_id):
    konta_user = get_object_or_404(User, id=user_id)
    if request.method == 'POST':
        if konta_user != request.user and not konta_user.is_superuser:
            konta_user.delete()
            messages.success(request, 'Konto zostało usunięte.')
        else:
            messages.error(request, 'Nie możesz usunąć tego konta.')
        return redirect('produkty:konta_lista')
    return render(request, 'produkty/konto_usun.html', {'konta_user': konta_user})

from .forms import FunkcjaForm, PodpowiedzForm

@staff_member_required
def funkcja_dodaj(request):
    if request.method == 'POST':
        form = FunkcjaForm(request.POST)
        if form.is_valid():
            form.save()
            messages.success(request, 'Funkcja została dodana.')
            return redirect('produkty:hub_wiedzy')
    else:
        form = FunkcjaForm()
    return render(request, 'produkty/formularz_wiedzy.html', {'form': form, 'akcja': 'Dodaj', 'typ': 'Funkcję'})

@staff_member_required
def funkcja_edytuj(request, funkcja_id):
    funkcja = get_object_or_404(Funkcja, id=funkcja_id)
    if request.method == 'POST':
        form = FunkcjaForm(request.POST, instance=funkcja)
        if form.is_valid():
            form.save()
            messages.success(request, 'Zaktualizowano funkcję.')
            return redirect('produkty:funkcja_szczegoly', funkcja_id=funkcja.id)
    else:
        form = FunkcjaForm(instance=funkcja)
    return render(request, 'produkty/formularz_wiedzy.html', {'form': form, 'akcja': 'Edytuj', 'typ': 'Funkcję'})

@staff_member_required
def podpowiedz_dodaj(request):
    if request.method == 'POST':
        form = PodpowiedzForm(request.POST)
        if form.is_valid():
            form.save()
            messages.success(request, 'Podpowiedź została dodana.')
            return redirect('produkty:hub_wiedzy')
    else:
        form = PodpowiedzForm()
    return render(request, 'produkty/formularz_wiedzy.html', {'form': form, 'akcja': 'Dodaj', 'typ': 'Podpowiedź'})

@staff_member_required
def podpowiedz_edytuj(request, podpowiedz_id):
    podpowiedz = get_object_or_404(Podpowiedz, id=podpowiedz_id)
    if request.method == 'POST':
        form = PodpowiedzForm(request.POST, instance=podpowiedz)
        if form.is_valid():
            form.save()
            messages.success(request, 'Zaktualizowano podpowiedź.')
            return redirect('produkty:podpowiedz_szczegoly', podpowiedz_id=podpowiedz.id)
    else:
        form = PodpowiedzForm(instance=podpowiedz)
    return render(request, 'produkty/formularz_wiedzy.html', {'form': form, 'akcja': 'Edytuj', 'typ': 'Podpowiedź'})

import json
from collections import defaultdict
from django.http import JsonResponse

def ensure_default_subgroups():
    grupy_bez_subgrup = TopGroup.objects.filter(subgrupy__isnull=True)
    for grupa in grupy_bez_subgrup:
        TopSubGroup.objects.create(grupa=grupa, nazwa=grupa.nazwa, kolejnosc=0)

@login_required
def top_lista(request):
    ensure_default_subgroups()
    aktywne_grupy = TopGroup.objects.filter(aktywna=True).prefetch_related('subgrupy')
    wszystkie_modele = list(Produkt.objects.values_list('model', flat=True))
    
    # Przekazujemy wszystkie wpisy dla bieżącego użytkownika jako słownik {subgrupa_id: [wpisy]}
    wpisy_usera = TopListEntry.objects.filter(user=request.user).order_by('pozycja')
    wpisy_dict = defaultdict(list)
    for wpis in wpisy_usera:
        wpisy_dict[wpis.subgrupa_id].append({'pozycja': wpis.pozycja, 'model_tekst': wpis.model_tekst})
        
    return render(request, 'produkty/top_lista.html', {
        'aktywne_grupy': aktywne_grupy,
        'all_models_json': json.dumps(wszystkie_modele),
        'wpisy_dict': json.dumps(dict(wpisy_dict))
    })

@login_required
def top_lista_zapisz(request, subgrupa_id):
    if request.method == 'POST':
        subgrupa = get_object_or_404(TopSubGroup, id=subgrupa_id)
        # Parse JSON z requesta (spodziewamy się [{pozycja: 1, model: "X"}, ...])
        try:
            dane = json.loads(request.body)
            # Kasujemy stare wpisy dla tej podgrupy i usera
            TopListEntry.objects.filter(user=request.user, subgrupa=subgrupa).delete()
            # Tworzymy nowe
            nowe_wpisy = []
            for item in dane:
                model = item.get('model', '').strip().upper()
                pozycja = item.get('pozycja')
                if model and pozycja:
                    nowe_wpisy.append(TopListEntry(
                        user=request.user,
                        subgrupa=subgrupa,
                        pozycja=pozycja,
                        model_tekst=model
                    ))
            TopListEntry.objects.bulk_create(nowe_wpisy)
            return JsonResponse({'status': 'success'})
        except Exception as e:
            return JsonResponse({'status': 'error', 'msg': str(e)}, status=400)
    return JsonResponse({'status': 'error', 'msg': 'Invalid method'}, status=405)

@staff_member_required
def top_lista_manage(request):
    ensure_default_subgroups()
    grupy = TopGroup.objects.all().prefetch_related('subgrupy')
    return render(request, 'produkty/top_lista_manage.html', {'grupy': grupy})

@staff_member_required
def top_lista_group_add(request):
    if request.method == 'POST':
        nazwa = request.POST.get('nazwa', '').strip()
        kolejnosc = request.POST.get('kolejnosc', 0)
        if nazwa:
            TopGroup.objects.create(nazwa=nazwa, kolejnosc=kolejnosc)
            messages.success(request, 'Dodano grupę TOP.')
    return redirect('produkty:top_lista_manage')

@staff_member_required
def top_lista_subgroup_add(request):
    if request.method == 'POST':
        grupa_id = request.POST.get('grupa_id')
        nazwa = request.POST.get('nazwa', '').strip()
        kolejnosc = request.POST.get('kolejnosc', 0)
        if grupa_id and nazwa:
            grupa = get_object_or_404(TopGroup, id=grupa_id)
            TopSubGroup.objects.create(grupa=grupa, nazwa=nazwa, kolejnosc=kolejnosc)
            messages.success(request, 'Dodano podgrupę TOP.')
    return redirect('produkty:top_lista_manage')

@staff_member_required
def top_lista_delete_group(request, group_id):
    grupa = get_object_or_404(TopGroup, id=group_id)
    grupa.delete()
    messages.success(request, 'Usunięto grupę.')
    return redirect('produkty:top_lista_manage')

@staff_member_required
def top_lista_delete_subgroup(request, subgroup_id):
    subgrupa = get_object_or_404(TopSubGroup, id=subgroup_id)
    subgrupa.delete()
    messages.success(request, 'Usunięto podgrupę.')
    return redirect('produkty:top_lista_manage')


@login_required
def polecane_modele(request, year=None, month=None):
    # Determine the target month and year
    if year is None or month is None:
        today = timezone.now().date()
        year = today.year
        month = today.month

    from datetime import date
    import calendar
    
    current_month_start = date(year, month, 1)
    
    prev_month_end = current_month_start - timedelta(days=1)
    prev_year = prev_month_end.year
    prev_month = prev_month_end.month
    
    next_month_start = (current_month_start + timedelta(days=32)).replace(day=1)
    next_year = next_month_start.year
    next_month = next_month_start.month
    
    last_day_of_month = calendar.monthrange(year, month)[1]
    month_end_date = date(year, month, last_day_of_month)
    
    # 1. Fetch all products
    products = Produkt.objects.all()
    
    # 2. Historical sales for the target calendar month (across all years)
    sales_by_product_month = (
        Sprzedaz.objects.filter(data_sprzedazy__month=month)
        .values('produkt_id')
        .annotate(total_qty=Sum('liczba_sztuk'))
    )
    month_sales_dict = {item['produkt_id']: item['total_qty'] for item in sales_by_product_month}
    
    # 3. Total historical sales (all time)
    sales_by_product_total = (
        Sprzedaz.objects.values('produkt_id')
        .annotate(total_qty=Sum('liczba_sztuk'))
    )
    total_sales_dict = {item['produkt_id']: item['total_qty'] for item in sales_by_product_total}
    
    # 4. Active tasks in the target month
    active_tasks = Zadanie.objects.filter(
        data_start__lte=month_end_date,
        data_koniec__gte=current_month_start
    ).prefetch_related('produkty')
    
    # Map products to their active tasks
    product_to_tasks = defaultdict(list)
    for task in active_tasks:
        for p in task.produkty.all():
            product_to_tasks[p.id].append(task)
            
    # Group recommendations
    recommendations_raw = defaultdict(lambda: defaultdict(list))
    
    for p in products:
        prowizja_rate = p.stawka or Decimal('0.00')
        month_sales = month_sales_dict.get(p.id, 0)
        total_sales = total_sales_dict.get(p.id, 0)
        tasks = product_to_tasks.get(p.id, [])
        is_active_in_task = len(tasks) > 0
        
        # Scoring logic
        score = float(prowizja_rate) * 1.0 + float(month_sales) * 5.0 + float(total_sales) * 1.0 + (50.0 if is_active_in_task else 0.0)
        
        task_info = []
        for t in tasks:
            task_type = t.get_typ_display() if hasattr(t, 'get_typ_display') else t.typ
            task_info.append(f"{t.nazwa} ({task_type})")
            
        group_name = p.grupa_towarowa.strip().upper() if p.grupa_towarowa else 'INNE'
        brand_name = p.marka.strip().upper() if p.marka else 'INNE'
        
        recommendations_raw[group_name][brand_name].append({
            'id': p.id,
            'model': p.model,
            'stawka': prowizja_rate,
            'month_sales': month_sales,
            'total_sales': total_sales,
            'tasks': task_info,
            'score': score
        })
        
    # Sort and take top 4 for each group + brand
    grouped_recommendations = {}
    for group_name, brands in recommendations_raw.items():
        grouped_recommendations[group_name] = {}
        for brand_name, items in brands.items():
            sorted_items = sorted(
                items,
                key=lambda x: (-x['score'], -float(x['stawka']), -x['total_sales'], x['model'])
            )
            grouped_recommendations[group_name][brand_name] = sorted_items[:4]
            
    grouped_recommendations = {
        g: b for g, b in grouped_recommendations.items() if b
    }
    
    # Sort groups and brands alphabetically
    sorted_recommendations = sorted(
        [
            (
                g,
                sorted(
                    [(b, items) for b, items in brands.items()],
                    key=lambda x: x[0]
                )
            )
            for g, brands in grouped_recommendations.items()
        ],
        key=lambda x: x[0]
    )
    
    # Translate month name to Polish
    months_pl = {
        1: 'Styczeń', 2: 'Luty', 3: 'Marzec', 4: 'Kwiecień', 5: 'Maj', 6: 'Czerwiec',
        7: 'Lipiec', 8: 'Sierpień', 9: 'Wrzesień', 10: 'Październik', 11: 'Listopad', 12: 'Grudzień'
    }
    month_name_pl = f"{months_pl.get(month, '')} {year}"
    
    context = {
        'recommendations': sorted_recommendations,
        'year': year,
        'month': month,
        'month_name': month_name_pl,
        'prev_year': prev_year,
        'prev_month': prev_month,
        'next_year': next_year,
        'next_month': next_month,
    }
    return render(request, 'produkty/polecane_modele.html', context)


# ==== Hale i targety ====

MIESIACE_PL = {
    1: 'Styczeń', 2: 'Luty', 3: 'Marzec', 4: 'Kwiecień', 5: 'Maj', 6: 'Czerwiec',
    7: 'Lipiec', 8: 'Sierpień', 9: 'Wrzesień', 10: 'Październik', 11: 'Listopad', 12: 'Grudzień',
}


def _q_marki(marki):
    """Warunek dopasowania marki niezaleznie od wielkosci liter."""
    q = Q()
    for m in marki:
        q |= Q(produkt__marka__iexact=m)
    return q


def _sprzedaz_grup(data_od, data_do, uzytkownicy=None):
    """Zwraca (sztuki_beko, sztuki_whirlpool) w okresie.
    Grupa Beko = BEKO + GRUNDIG, grupa Whirlpool = WHIRLPOOL + HOTPOINT + INDESIT.
    Gdy podano uzytkownikow, liczy tylko ich sprzedaz (rozliczenie hali)."""
    qs = Sprzedaz.objects.filter(data_sprzedazy__gte=data_od, data_sprzedazy__lte=data_do)
    if uzytkownicy is not None:
        qs = qs.filter(user__in=uzytkownicy)

    def suma(marki):
        return qs.filter(_q_marki(marki)).aggregate(s=Sum('liczba_sztuk'))['s'] or 0

    return suma(GRUPA_BEKO_MARKI), suma(GRUPA_WHIRLPOOL_MARKI)


def _procent(realizacja, cel):
    if not cel:
        return None
    return round(realizacja * 100.0 / cel, 1)


def _zakres_miesiaca(rok, miesiac):
    from datetime import date as _date
    ostatni = calendar.monthrange(rok, miesiac)[1]
    return _date(rok, miesiac, 1), _date(rok, miesiac, ostatni)


def _postep_kwartalu(hala, rok, kwartal):
    """Realizacja targetu hali w danym kwartale.
    Obsluguje oba tryby: cele miesieczne (suma = rozliczenie kwartalne)
    oraz jeden cel na caly kwartal."""
    pracownicy = list(hala.pracownicy.all())
    miesiace = TargetHali.miesiace_kwartalu(kwartal)

    targety_mies = {
        t.miesiac: t for t in hala.targety.filter(rok=rok, miesiac__in=miesiace)
    }
    target_kw = hala.targety.filter(rok=rok, kwartal=kwartal, miesiac__isnull=True).first()

    # Oficjalne rozliczenia od koordynatora (wklejone z maila) maja pierwszenstwo
    # przed sprzedaza wpisana w aplikacji - to one licza sie do wyplaty.
    rozliczenia_mies = defaultdict(list)
    for r in RozliczenieMiesieczne.objects.filter(user__in=pracownicy, rok=rok, miesiac__in=miesiace):
        rozliczenia_mies[r.miesiac].append(r)

    wiersze = []
    suma_cel_b = suma_cel_w = suma_real_b = suma_real_w = 0
    for m in miesiace:
        data_od, data_do = _zakres_miesiaca(rok, m)
        app_b, app_w = _sprzedaz_grup(data_od, data_do, pracownicy)
        real_b, real_w = app_b, app_w
        oficjalne = [r for r in rozliczenia_mies.get(m, []) if r.sprzedaz_beko is not None or r.sprzedaz_wh is not None]
        if oficjalne:
            real_b = sum(r.sprzedaz_beko or 0 for r in oficjalne)
            real_w = sum(r.sprzedaz_wh or 0 for r in oficjalne)
        t = targety_mies.get(m)
        cel_b = t.cel_beko if t else 0
        cel_w = t.cel_whirlpool if t else 0
        if t is None and oficjalne:
            # Brak targetu ustawionego w aplikacji - bierzemy target z rozliczenia.
            cel_b = sum(r.target_beko or 0 for r in oficjalne)
            cel_w = sum(r.target_wh or 0 for r in oficjalne)
        wiersze.append({
            'miesiac': m,
            'nazwa': MIESIACE_PL[m],
            'cel_beko': cel_b,
            'cel_whirlpool': cel_w,
            'real_beko': real_b,
            'real_whirlpool': real_w,
            'proc_beko': _procent(real_b, cel_b),
            'proc_whirlpool': _procent(real_w, cel_w),
            'ma_target': t is not None or bool(oficjalne),
            'oficjalne': bool(oficjalne),
            'app_beko': app_b,
            'app_whirlpool': app_w,
        })
        suma_cel_b += cel_b
        suma_cel_w += cel_w
        suma_real_b += real_b
        suma_real_w += real_w

    # Gdy ustawiono target kwartalny, on jest celem rozliczeniowym kwartalu.
    if target_kw:
        suma_cel_b = target_kw.cel_beko
        suma_cel_w = target_kw.cel_whirlpool

    brakuje = {'beko': max(suma_cel_b - suma_real_b, 0), 'whirlpool': max(suma_cel_w - suma_real_w, 0)}

    return {
        'hala': hala,
        'rok': rok,
        'kwartal': kwartal,
        'wiersze': wiersze,
        'target_kwartalny': target_kw,
        'suma': {
            'cel_beko': suma_cel_b,
            'cel_whirlpool': suma_cel_w,
            'real_beko': suma_real_b,
            'real_whirlpool': suma_real_w,
            'proc_beko': _procent(suma_real_b, suma_cel_b),
            'proc_whirlpool': _procent(suma_real_w, suma_cel_w),
            'brakuje_beko': brakuje['beko'],
            'brakuje_whirlpool': brakuje['whirlpool'],
        },
        'pracownicy': pracownicy,
        'tempo': prognoza_mod.tempo_do_celu(pracownicy, rok, kwartal, brakuje, datetime.now().date()),
        'liczba_pracownikow': len(pracownicy),
        'ma_oficjalne': any(w['oficjalne'] for w in wiersze),
    }


@staff_member_required
def hale_lista(request):
    """Lista hal + dodawanie nowej (z przypisaniem pracownikow)."""
    if request.method == 'POST':
        form = HalaForm(request.POST)
        if form.is_valid():
            hala = form.save()
            messages.success(request, f"Dodano halę „{hala.nazwa}”.")
            return redirect('produkty:hala_edytuj', hala_id=hala.id)
    else:
        form = HalaForm()
    return render(request, 'produkty/hale_lista.html', {
        'form': form,
        'hale': Hala.objects.all().prefetch_related('pracownicy', 'targety'),
    })


@staff_member_required
def hala_edytuj(request, hala_id):
    """Edycja hali (dane, pracownicy) oraz zarzadzanie jej targetami."""
    hala = get_object_or_404(Hala, id=hala_id)
    dzis = datetime.now().date()

    form = HalaForm(instance=hala)
    target_form = TargetHaliForm(initial={
        'rok': dzis.year,
        'kwartal': TargetHali.kwartal_dla_miesiaca(dzis.month),
        'miesiac': dzis.month,
    })

    if request.method == 'POST':
        if request.POST.get('typ_formularza') == 'target':
            target_form = TargetHaliForm(request.POST)
            if target_form.is_valid():
                target = target_form.save(commit=False)
                target.hala = hala
                try:
                    target.save()
                    messages.success(request, "Zapisano target.")
                    return redirect('produkty:hala_edytuj', hala_id=hala.id)
                except IntegrityError:
                    target_form.add_error(None, "Target dla tego okresu już istnieje — usuń go najpierw albo zmień okres.")
        else:
            form = HalaForm(request.POST, instance=hala)
            if form.is_valid():
                form.save()
                messages.success(request, "Zapisano halę.")
                return redirect('produkty:hala_edytuj', hala_id=hala.id)

    return render(request, 'produkty/hala_edytuj.html', {
        'hala': hala,
        'form': form,
        'target_form': target_form,
        'targety': hala.targety.all(),
        'miesiace_pl': MIESIACE_PL,
    })


@staff_member_required
def hala_usun(request, hala_id):
    hala = get_object_or_404(Hala, id=hala_id)
    if request.method == 'POST':
        nazwa = hala.nazwa
        hala.delete()
        messages.success(request, f"Usunięto halę „{nazwa}” wraz z jej targetami. Sprzedaż i konta pozostały bez zmian.")
        return redirect('produkty:hale_lista')
    return render(request, 'produkty/hala_usun.html', {
        'hala': hala,
        'liczba_targetow': hala.targety.count(),
    })


@staff_member_required
def target_usun(request, target_id):
    target = get_object_or_404(TargetHali, id=target_id)
    hala_id = target.hala_id
    if request.method == 'POST':
        target.delete()
        messages.success(request, "Usunięto target.")
    return redirect('produkty:hala_edytuj', hala_id=hala_id)


@login_required
def realizacja_targetu(request, hala_id=None):
    """Podglad wykonania targetu. Admin moze wybrac dowolna hale,
    zwykly uzytkownik widzi hale, do ktorych jest przypisany."""
    dzis = datetime.now().date()
    try:
        rok = int(request.GET.get('rok') or dzis.year)
    except (TypeError, ValueError):
        rok = dzis.year
    try:
        kwartal = int(request.GET.get('kwartal') or TargetHali.kwartal_dla_miesiaca(dzis.month))
    except (TypeError, ValueError):
        kwartal = TargetHali.kwartal_dla_miesiaca(dzis.month)
    if kwartal not in (1, 2, 3, 4):
        kwartal = TargetHali.kwartal_dla_miesiaca(dzis.month)

    if request.user.is_staff:
        dostepne_hale = Hala.objects.filter(aktywna=True)
    else:
        dostepne_hale = request.user.hale.filter(aktywna=True)

    hala = None
    if hala_id:
        hala = get_object_or_404(dostepne_hale, id=hala_id)
    elif dostepne_hale.exists():
        hala = dostepne_hale.first()

    postep = _postep_kwartalu(hala, rok, kwartal) if hala else None

    return render(request, 'produkty/realizacja_targetu.html', {
        'postep': postep,
        'hala': hala,
        'dostepne_hale': dostepne_hale,
        'rok': rok,
        'kwartal': kwartal,
        'lata': range(dzis.year - 2, dzis.year + 2),
        'kwartaly': [1, 2, 3, 4],
        'grupa_beko_marki': GRUPA_BEKO_MARKI,
        'grupa_whirlpool_marki': GRUPA_WHIRLPOOL_MARKI,
    })


@staff_member_required
def przypisz_sprzedaze(request):
    """Sprzedaz zapisana przed wprowadzeniem hal nie ma przypisanego sprzedawcy,
    wiec nie liczy sie do targetow. Tu mozna ja hurtowo przypisac do konta."""
    bez_uzytkownika = Sprzedaz.objects.filter(user__isnull=True)
    context = {
        'liczba_bez_uzytkownika': bez_uzytkownika.count(),
        'konta': User.objects.order_by('username'),
    }

    if request.method == 'POST':
        user_id = request.POST.get('user')
        if not user_id:
            messages.error(request, "Wybierz konto, do którego przypisać sprzedaż.")
        else:
            cel = get_object_or_404(User, id=user_id)
            ile = bez_uzytkownika.update(user=cel)
            messages.success(request, f"Przypisano {ile} rekordów sprzedaży do konta {cel.username}.")
            return redirect('produkty:przypisz_sprzedaze')

    return render(request, 'produkty/przypisz_sprzedaze.html', context)


# ==== Rozliczenia miesieczne od koordynatora ====

MIESIACE_KROTKO = {i: n for i, n in enumerate(
    ['', 'Styczeń', 'Luty', 'Marzec', 'Kwiecień', 'Maj', 'Czerwiec', 'Lipiec', 'Sierpień',
     'Wrzesień', 'Październik', 'Listopad', 'Grudzień'])}


@login_required
def rozliczenia(request):
    """Lista rozliczen i postep kwartalow na oficjalnych liczbach."""
    wszystkie = list(RozliczenieMiesieczne.objects.filter(user=request.user))
    kwartaly = sorted({(r.rok, TargetHali.kwartal_dla_miesiaca(r.miesiac)) for r in wszystkie}, reverse=True)
    dzis = timezone.now().date()
    biezacy = (dzis.year, TargetHali.kwartal_dla_miesiaca(dzis.month))
    if biezacy not in kwartaly:
        kwartaly.insert(0, biezacy)

    # Porownanie z aplikacja: ile sztuk BEKO/WH jest wpisanych w aplikacji w tym miesiacu.
    for r in wszystkie:
        od, do = _zakres_miesiaca(r.rok, r.miesiac)
        r.app_beko, r.app_wh = _sprzedaz_grup(od, do, uzytkownicy=[request.user])
        r.roznica_beko = (r.sprzedaz_beko - r.app_beko) if r.sprzedaz_beko is not None else None
        r.roznica_wh = (r.sprzedaz_wh - r.app_wh) if r.sprzedaz_wh is not None else None
        r.nazwa_miesiaca = MIESIACE_KROTKO[r.miesiac]

    podsumowania = []
    for rok, kw in kwartaly:
        p = rozliczenia_mod.podsumowanie_kwartalu(wszystkie, rok, kw)
        for nazwa_marki, marka in p['marki'].items():
            z_aplikacji = 0
            for x in marka['miesiace']:
                x['nazwa'] = MIESIACE_KROTKO[x['miesiac']]
                if x.get('brak') and (rok, x['miesiac']) <= (dzis.year, dzis.month):
                    # Miesiac bez rozliczenia (np. trwajacy): sprzedaz wpisana w aplikacji.
                    od, do = _zakres_miesiaca(rok, x['miesiac'])
                    beko, wh = _sprzedaz_grup(od, do, uzytkownicy=[request.user])
                    x['app'] = beko if nazwa_marki == 'BEKO' else wh
                    z_aplikacji += x['app']
            marka['z_aplikacji'] = z_aplikacji
            if marka['brakuje'] is not None and z_aplikacji:
                marka['brakuje_po_aplikacji'] = max(marka['brakuje'] - z_aplikacji, 0)
        podsumowania.append(p)

    return render(request, 'produkty/rozliczenia.html', {
        'rozliczenia': wszystkie,
        'kwartaly': podsumowania,
    })


def _rozliczenie_kontekst(request, form, ostrzezenia=None, zadania=None, surowe=None, wklejone='', rozliczenie=None):
    return render(request, 'produkty/rozliczenie_form.html', {
        'form': form,
        'ostrzezenia': ostrzezenia or [],
        'zadania': zadania or [],
        'zadania_json': json.dumps(zadania or [], ensure_ascii=False),
        'surowe_json': json.dumps(surowe or {}, ensure_ascii=False),
        'wklejone': wklejone,
        'rozliczenie': rozliczenie,
    })


def _domyslny_miesiac():
    """Rozliczenie przychodzi zwykle za poprzedni miesiac."""
    dzis = timezone.now().date().replace(day=1) - timedelta(days=1)
    return dzis.year, dzis.month


@login_required
def rozliczenie_dodaj(request, rozliczenie_id=None):
    """Dodanie/edycja rozliczenia: wklejenie tabeli z maila -> podglad pol -> zapis."""
    rozliczenie = None
    if rozliczenie_id is not None:
        rozliczenie = get_object_or_404(RozliczenieMiesieczne, id=rozliczenie_id, user=request.user)

    if request.method == 'POST' and 'wczytaj' in request.POST:
        wklejone = request.POST.get('tabela', '')
        dane, ostrzezenia = rozliczenia_mod.parsuj_rozliczenie(wklejone)
        initial = {'rok': request.POST.get('rok'), 'miesiac': request.POST.get('miesiac')}
        if rozliczenie:
            initial = {'rok': rozliczenie.rok, 'miesiac': rozliczenie.miesiac}
        if dane is None:
            form = RozliczenieForm(instance=rozliczenie, initial=initial)
            return _rozliczenie_kontekst(request, form, ostrzezenia, wklejone=wklejone, rozliczenie=rozliczenie)
        zadania_lista = dane.pop('zadania', [])
        surowe = dane.pop('surowe', {})
        initial.update(dane)
        form = RozliczenieForm(instance=rozliczenie, initial=initial)
        return _rozliczenie_kontekst(request, form, ostrzezenia, zadania_lista, surowe, wklejone, rozliczenie)

    if request.method == 'POST':
        form = RozliczenieForm(request.POST, instance=rozliczenie)
        try:
            zadania_lista = json.loads(request.POST.get('zadania_json') or '[]')
            surowe = json.loads(request.POST.get('surowe_json') or '{}')
        except json.JSONDecodeError:
            zadania_lista, surowe = [], {}
        if form.is_valid():
            istniejace = RozliczenieMiesieczne.objects.filter(
                user=request.user, rok=form.cleaned_data['rok'], miesiac=form.cleaned_data['miesiac'],
            ).exclude(pk=rozliczenie.pk if rozliczenie else None).first()
            if istniejace and rozliczenie is None:
                # Ponowne wklejenie tego samego miesiaca nadpisuje poprzednie rozliczenie.
                form = RozliczenieForm(request.POST, instance=istniejace)
                form.is_valid()
            elif istniejace:
                form.add_error('miesiac', "Masz już rozliczenie za ten miesiąc.")
            if form.is_valid():
                obiekt = form.save(commit=False)
                obiekt.user = request.user
                if zadania_lista or not obiekt.pk:
                    obiekt.zadania = zadania_lista
                if surowe or not obiekt.pk:
                    obiekt.surowe = surowe
                obiekt.save()
                messages.success(request, f"Zapisano rozliczenie za {obiekt.miesiac:02d}.{obiekt.rok}.")
                return redirect('produkty:rozliczenia')
        return _rozliczenie_kontekst(request, form, zadania=zadania_lista, surowe=surowe, rozliczenie=rozliczenie)

    if rozliczenie:
        form = RozliczenieForm(instance=rozliczenie)
        return _rozliczenie_kontekst(request, form, zadania=rozliczenie.zadania, surowe=rozliczenie.surowe,
                                     rozliczenie=rozliczenie)
    rok, miesiac = _domyslny_miesiac()
    form = RozliczenieForm(initial={'rok': rok, 'miesiac': miesiac})
    return _rozliczenie_kontekst(request, form)


@login_required
def rozliczenie_usun(request, rozliczenie_id):
    rozliczenie = get_object_or_404(RozliczenieMiesieczne, id=rozliczenie_id, user=request.user)
    if request.method == 'POST':
        rozliczenie.delete()
        messages.success(request, "Usunięto rozliczenie.")
    return redirect('produkty:rozliczenia')
