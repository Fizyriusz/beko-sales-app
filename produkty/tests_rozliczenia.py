"""Testy rozliczen miesiecznych od koordynatora i postepu kwartalu."""
from datetime import date
from decimal import Decimal
from pathlib import Path

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from .models import Produkt, RozliczenieMiesieczne, Sprzedaz
from .rozliczenia import mnoznik_wyplaty, parsuj_rozliczenie, podsumowanie_kwartalu

DANE = Path(__file__).parent / 'test_data'
LISTOPAD = (DANE / 'rozliczenie_przyklad_pelne.txt').read_text(encoding='utf-8')
PAZDZIERNIK = (DANE / 'rozliczenie_przyklad_bez_warunku.txt').read_text(encoding='utf-8')


class ParserRozliczeniaTests(TestCase):
    def test_listopad_z_pustymi_kolumnami(self):
        d, ostrzezenia = parsuj_rozliczenie(LISTOPAD)
        self.assertEqual(d['hala'], 'Hala Testowa 1')
        self.assertEqual((d['target_beko'], d['target_wh']), (120, 100))
        self.assertEqual(d['stawka'], Decimal('25.0'))
        self.assertEqual(d['wyn_godziny'], Decimal('4000'))
        self.assertEqual(d['warunek'], 'ok')
        self.assertEqual((d['sprzedaz_beko'], d['wyn_mda_beko']), (216, Decimal('4200')))
        self.assertEqual((d['sprzedaz_wh'], d['wyn_mda_wh']), (113, Decimal('3100')))
        self.assertEqual((d['sprzedaz_sda'], d['wyn_sda']), (42, Decimal('400')))
        self.assertEqual(d['wyn_beko_bez_godzin'], Decimal('5500'))
        self.assertEqual(d['wyn_wh_bez_godzin'], Decimal('3700'))
        self.assertEqual(d['do_wyplaty'], Decimal('13200'))
        self.assertNotIn('dodatkowo', d)
        self.assertEqual(d['premie_zadan'], Decimal('1500'))
        self.assertEqual([z['nazwa'] for z in d['zadania']], ['TASK1 CL', 'TASK2 CK', 'TASK3 DW', 'TASK4 WM'])
        self.assertEqual(d['zadania'][0], {'nazwa': 'TASK1 CL', 'wykonanie': 4.0, 'premia': 0.0})
        self.assertTrue(any('Dodatkowo' in o for o in ostrzezenia))

    def test_pazdziernik_bez_kolumny_warunek(self):
        d, _ = parsuj_rozliczenie(PAZDZIERNIK)
        self.assertEqual((d['sprzedaz_beko'], d['wyn_mda_beko']), (189, Decimal('4300')))
        self.assertEqual((d['sprzedaz_wh'], d['wykonanie_wh'], d['wyn_mda_wh']), (72, '72%', Decimal('1000')))
        self.assertEqual(d['wyn_sda'], Decimal('0'))
        self.assertNotIn('warunek', d)

    def test_wartosci_w_jednej_linii_z_tabulatorami(self):
        naglowki, wartosci = LISTOPAD.strip().split('\n\n')[:30], LISTOPAD.strip().split('\n\n')[30:]
        tekst = '\t'.join(naglowki) + '\n' + '\t'.join(wartosci)
        d, _ = parsuj_rozliczenie(tekst)
        self.assertEqual(d['do_wyplaty'], Decimal('13200'))
        self.assertEqual(d['sprzedaz_wh'], 113)

    def test_nazwa_hali_w_kilku_liniach(self):
        tekst = LISTOPAD.replace('Hala Testowa 1', 'Hala\nTestowa\n1')
        d, _ = parsuj_rozliczenie(tekst)
        self.assertEqual(d['hala'], 'Hala Testowa 1')
        self.assertEqual((d['target_beko'], d['target_wh'], d['umowa']), (120, 100, 'DG'))
        self.assertEqual(d['do_wyplaty'], Decimal('13200'))

    def test_brak_naglowkow(self):
        d, ostrzezenia = parsuj_rozliczenie('120\n100')
        self.assertIsNone(d)
        self.assertTrue(ostrzezenia)


class KwartalTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('jan', password='x')

    def _rozl(self, miesiac, beko, wh, wyn_beko, wyn_wh, tb=120, tw=100):
        return RozliczenieMiesieczne.objects.create(
            user=self.user, rok=2026, miesiac=miesiac, target_beko=tb, target_wh=tw,
            sprzedaz_beko=beko, sprzedaz_wh=wh, wyn_mda_beko=Decimal(wyn_beko), wyn_mda_wh=Decimal(wyn_wh),
        )

    def test_progi_wyplaty(self):
        self.assertEqual(mnoznik_wyplaty(72), Decimal('0.5'))
        self.assertEqual(mnoznik_wyplaty(80), Decimal('0.5'))
        self.assertEqual(mnoznik_wyplaty(85), Decimal('0.8'))
        self.assertEqual(mnoznik_wyplaty(100), Decimal('1'))

    def test_kwartal_w_trakcie(self):
        rozl = [self._rozl(10, 189, 72, 4300, 1000), self._rozl(11, 216, 113, 4200, 3100)]
        k = podsumowanie_kwartalu(rozl, 2026, 4)
        wh = k['marki']['WH']
        self.assertEqual((wh['suma'], wh['cel'], wh['brakuje']), (185, 300, 115))
        self.assertTrue(wh['cel_szacowany'])
        self.assertIsNone(wh['wyrownanie'])
        pazdziernik = wh['miesiace'][0]
        self.assertEqual((pazdziernik['procent'], pazdziernik['mnoznik'], pazdziernik['pelna']), (72.0, Decimal('0.5'), Decimal('2000')))
        self.assertTrue(wh['miesiace'][2]['brak'])
        beko = k['marki']['BEKO']
        self.assertEqual((beko['suma'], beko['cel']), (405, 360))
        self.assertEqual(beko['wyrownanie'], Decimal('0'))

    def test_wyrownanie_po_osiagnieciu_kwartalu(self):
        rozl = [self._rozl(10, 189, 72, 4300, 1000), self._rozl(11, 216, 113, 4200, 3100),
                self._rozl(12, 150, 120, 4000, 3300)]
        wh = podsumowanie_kwartalu(rozl, 2026, 4)['marki']['WH']
        self.assertEqual((wh['suma'], wh['cel']), (305, 300))
        self.assertEqual(wh['wyrownanie'], Decimal('1000'))  # 2000 - 1000


class WidokiRozliczenTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('jan', password='x')
        self.client.force_login(self.user)

    def _zapisz(self, tekst, rok=2026, miesiac=11):
        r = self.client.post(reverse('produkty:rozliczenie_dodaj'), {'wczytaj': '1', 'tabela': tekst, 'rok': rok, 'miesiac': miesiac})
        self.assertEqual(r.status_code, 200)
        form = r.context['form']
        dane = {}
        for nazwa, pole in form.fields.items():
            wartosc = form[nazwa].value()
            dane[nazwa] = '' if wartosc is None else wartosc
        dane['zadania_json'] = r.context['zadania_json']
        dane['surowe_json'] = r.context['surowe_json']
        return self.client.post(reverse('produkty:rozliczenie_dodaj'), dane)

    def test_wklejenie_i_zapis(self):
        r = self._zapisz(LISTOPAD)
        self.assertEqual(r.status_code, 302)
        rozl = RozliczenieMiesieczne.objects.get()
        self.assertEqual((rozl.rok, rozl.miesiac, rozl.user), (2026, 11, self.user))
        self.assertEqual(rozl.do_wyplaty, Decimal('13200'))
        self.assertEqual(len(rozl.zadania), 4)
        self.assertEqual(rozl.surowe['Sprzedaż MDA WH'], '113')

    def test_ponowne_wklejenie_nadpisuje_miesiac(self):
        self._zapisz(LISTOPAD)
        self._zapisz(LISTOPAD.replace('13 200', '13 400'))
        self.assertEqual(RozliczenieMiesieczne.objects.count(), 1)
        self.assertEqual(RozliczenieMiesieczne.objects.get().do_wyplaty, Decimal('13400'))

    def test_lista_porownuje_z_aplikacja(self):
        self._zapisz(LISTOPAD)
        p = Produkt.objects.create(model='B1', marka='BEKO', grupa_towarowa='PRALKI', stawka=1)
        Sprzedaz.objects.create(produkt=p, liczba_sztuk=210, data_sprzedazy=date(2026, 11, 5), user=self.user)
        r = self.client.get(reverse('produkty:rozliczenia'))
        self.assertContains(r, 'brakuje 6 wpisów w aplikacji')
        self.assertContains(r, 'Kwartał 4 / 2026')

    def test_cudze_rozliczenie_niedostepne(self):
        inny = User.objects.create_user('ola', password='x')
        rozl = RozliczenieMiesieczne.objects.create(user=inny, rok=2026, miesiac=11)
        self.assertEqual(self.client.get(reverse('produkty:rozliczenie_edytuj', args=[rozl.id])).status_code, 404)
        self.client.post(reverse('produkty:rozliczenie_usun', args=[rozl.id]))
        self.assertTrue(RozliczenieMiesieczne.objects.filter(id=rozl.id).exists())

    def test_edycja_i_usuniecie(self):
        self._zapisz(LISTOPAD)
        rozl = RozliczenieMiesieczne.objects.get()
        r = self.client.get(reverse('produkty:rozliczenie_edytuj', args=[rozl.id]))
        self.assertContains(r, 'TASK2 CK')
        self.client.post(reverse('produkty:rozliczenie_usun', args=[rozl.id]))
        self.assertFalse(RozliczenieMiesieczne.objects.exists())

    def test_miesiac_bez_rozliczenia_pokazuje_sprzedaz_z_aplikacji(self):
        from unittest import mock
        self._zapisz(LISTOPAD)
        p = Produkt.objects.create(model='W1', marka='WHIRLPOOL', grupa_towarowa='PRALKI', stawka=1)
        Sprzedaz.objects.create(produkt=p, liczba_sztuk=50, data_sprzedazy=date(2026, 12, 5), user=self.user)
        with mock.patch('produkty.views.timezone.now') as now:
            from datetime import datetime, timezone as tz
            now.return_value = datetime(2026, 12, 13, 12, 0, tzinfo=tz.utc)
            r = self.client.get(reverse('produkty:rozliczenia'))
        wh = next(k for k in r.context['kwartaly'] if k['kwartal'] == 4)['marki']['WH']
        self.assertEqual(wh['miesiace'][2]['app'], 50)
        self.assertEqual((wh['brakuje'], wh['brakuje_po_aplikacji']), (187, 137))
        self.assertContains(r, 'w aplikacji: <strong>50 szt.</strong>')

