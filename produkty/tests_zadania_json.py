"""Testy importu i eksportu zadan w JSON."""
import json
from decimal import Decimal
from pathlib import Path

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from .models import PozycjaSDA, Zadanie

GRUDZIEN = (Path(__file__).parent / 'test_data' / 'zadania_grudzien_2026.json').read_text(encoding='utf-8')


class ImportJsonTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('jan', password='x', is_staff=True)
        self.client.force_login(self.user)

    def _importuj(self, tekst, url=None):
        return self.client.post(url or reverse('produkty:nowe_zadanie'), {'zadanie_json': tekst}, follow=True)

    def test_import_zadan_na_grudzien(self):
        r = self._importuj(GRUDZIEN)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(Zadanie.objects.count(), 5)
        chlodnictwo = Zadanie.objects.get(nazwa__startswith='TASK 1')
        self.assertEqual((chlodnictwo.prog_1, chlodnictwo.prog_1_premia), (5, Decimal('300')))
        self.assertEqual((chlodnictwo.prog_2, chlodnictwo.prog_2_premia), (8, Decimal('500')))
        self.assertEqual(chlodnictwo.produkty.count(), 4)
        self.assertEqual(Zadanie.objects.get(nazwa__startswith='TASK 2').produkty.count(), 9)
        sda = Zadanie.objects.get(typ='SDA_PUNKTY')
        self.assertEqual((sda.sda_prog_podstawowy, sda.sda_prog_ekstra, sda.sda_min_ekspresow), (40, 50, 5))
        self.assertEqual(sda.pozycje_sda.count(), 36)  # 35 z tabeli + CEG7348DX z listy gwarancji
        self.assertEqual(PozycjaSDA.objects.filter(zadanie=sda, ekspres_gwarancja=True).count(), 4)
        poz = PozycjaSDA.objects.get(zadanie=sda, produkt__model='CEG6604B')
        self.assertEqual((poz.punkty, poz.stawka_podstawowa, poz.stawka_ekstra), (2, Decimal('30'), Decimal('50')))
        self.assertContains(r, 'Dodano zadania (5)')

    def test_ponowny_import_aktualizuje_zamiast_dublowac(self):
        self._importuj(GRUDZIEN)
        dane = json.loads(GRUDZIEN)
        dane[0]['prog_1_premia'] = 350
        r = self._importuj(json.dumps(dane))
        self.assertEqual(Zadanie.objects.count(), 5)
        self.assertEqual(Zadanie.objects.get(nazwa__startswith='TASK 1').prog_1_premia, Decimal('350'))
        self.assertContains(r, 'Zaktualizowano istniejące zadania (5)')

    def test_blad_w_jednym_zadaniu_nic_nie_zapisuje(self):
        dane = json.loads(GRUDZIEN)
        del dane[1]['prog_1']
        r = self._importuj(json.dumps(dane))
        self.assertEqual(Zadanie.objects.count(), 0)
        self.assertContains(r, 'Nic nie zostało zapisane')
        self.assertContains(r, 'pole prog_1')

    def test_zly_json(self):
        r = self._importuj('{"nazwa": "x",')
        self.assertContains(r, 'Nieprawidłowy JSON')
        self.assertEqual(Zadanie.objects.count(), 0)

    def test_zestaw_przez_json(self):
        self._importuj(json.dumps({
            'nazwa': 'Zestawy', 'typ': 'ZESTAW', 'data_start': '2026-11-01', 'data_koniec': '2026-11-30',
            'prog_1': 5, 'prog_1_premia': 300, 'prog_2': 8, 'prog_2_premia': 500,
        }))
        z = Zadanie.objects.get()
        self.assertEqual((z.typ, z.prog_2_premia), ('ZESTAW', Decimal('500')))

    def test_mix_mnoznik_przez_json(self):
        self._importuj(json.dumps({
            'nazwa': 'Mix', 'typ': 'MIX_MNOZNIK', 'data_start': '2026-12-01', 'data_koniec': '2026-12-31',
            'prog_mix': 4, 'mnoznik_mix': 1.5, 'modele': ['ABC123'],
        }))
        z = Zadanie.objects.get()
        self.assertEqual((z.prog_mix, z.mnoznik_mix, z.produkty.count()), (4, Decimal('1.5'), 1))

    def test_sda_tabela_jako_tekst_z_maila(self):
        self._importuj(json.dumps({
            'nazwa': 'SDA', 'typ': 'SDA_PUNKTY', 'data_start': '2026-12-01', 'data_koniec': '2026-12-31',
            'sda_prog_podstawowy': 40, 'sda_prog_ekstra': 50,
            'sda_tabela': 'CEG8564X 2126035 3 50 75\nCEG5304B 2 25 25',
        }))
        self.assertEqual(Zadanie.objects.get().pozycje_sda.count(), 2)

    def test_edycja_przez_json_i_eksport(self):
        self._importuj(GRUDZIEN)
        sda = Zadanie.objects.get(typ='SDA_PUNKTY')
        url = reverse('produkty:edytuj_zadanie', args=[sda.id])
        r = self.client.get(url)
        self.assertContains(r, '&quot;sda_tabela&quot;')
        dane = json.loads(self.client.get(url).context['json_tekst'])
        dane['sda_prog_ekstra'] = 55
        dane['nazwa'] = 'SDA po zmianie'
        self.client.post(url, {'zadanie_json': json.dumps(dane)})
        sda.refresh_from_db()
        self.assertEqual((sda.nazwa, sda.sda_prog_ekstra), ('SDA po zmianie', 55))
        self.assertEqual(sda.pozycje_sda.count(), 36)
        self.assertEqual(Zadanie.objects.count(), 5)

    def test_edycja_przez_json_wymaga_jednego_zadania(self):
        self._importuj(GRUDZIEN)
        z = Zadanie.objects.first()
        r = self.client.post(reverse('produkty:edytuj_zadanie', args=[z.id]), {'zadanie_json': GRUDZIEN})
        self.assertContains(r, 'dokładnie jedno zadanie')

    def test_eksport_miesiaca_mozna_zaimportowac_ponownie(self):
        self._importuj(GRUDZIEN)
        r = self.client.get(reverse('produkty:zadania_json_miesiac', args=[2026, 12]))
        dane = json.loads(r.context['json_tekst'])
        self.assertEqual(len(dane), 5)
        for d in dane:
            d['data_start'], d['data_koniec'] = '2027-01-01', '2027-01-31'
        self._importuj(json.dumps(dane))
        self.assertEqual(Zadanie.objects.filter(data_start='2027-01-01').count(), 5)
        styczen_sda = Zadanie.objects.get(typ='SDA_PUNKTY', data_start='2027-01-01')
        self.assertEqual(styczen_sda.pozycje_sda.count(), 36)

    def test_lista_zadan_ma_przyciski_json(self):
        self._importuj(GRUDZIEN)
        z = Zadanie.objects.first()
        r = self.client.get(reverse('produkty:zadania_view', args=[2026, 12]))
        self.assertContains(r, reverse('produkty:zadanie_json', args=[z.id]))
        self.assertContains(r, reverse('produkty:zadania_json_miesiac', args=[2026, 12]))
        r = self.client.get(reverse('produkty:zadanie_json', args=[z.id]))
        self.assertContains(r, 'Kopiuj do schowka')
