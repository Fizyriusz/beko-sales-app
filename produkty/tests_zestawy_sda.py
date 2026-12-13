"""Testy zadan zestawowych i zadania SDA (punkty + stawki podstawowe/ekstra)."""
from datetime import date
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from .models import PozycjaSDA, Produkt, Sprzedaz, Zadanie, ZestawSprzedazy
from .zadania_logika import parsuj_tabele_sda, wynik_zadania

# Fragment tabeli z maila (grudzien 2026): model, indeks (czasem pusty), punkty, stawki.
TABELA_Z_MAILA = """MODEL\tINDEKS TERG\tPUNKTY\tStawki podstawowe\tStawka ekstra
CED7524X\t2126037\t2\t20\t30
CEG5304B\t\t2\t25\t25
CEG7348X\t2085123\t3\t20\t30
CEG8564B\t2126036\t3\t50\t75
CEG8564X\t2126035\t3\t50\t75
VCC34801AW\t552888\t1\t10\t10
"""


class ParserTabeliSDATests(TestCase):
    def test_parsuje_wiersze_z_indeksem_i_bez(self):
        pozycje, bledy = parsuj_tabele_sda(TABELA_Z_MAILA)
        self.assertEqual(bledy, [])
        modele = {p['model']: p for p in pozycje}
        self.assertEqual(len(modele), 6)
        self.assertEqual(modele['CEG5304B']['punkty'], 2)
        self.assertEqual(modele['CEG5304B']['stawka_podstawowa'], Decimal('25'))
        self.assertEqual(modele['CEG8564X']['punkty'], 3)
        self.assertEqual(modele['CEG8564X']['stawka_ekstra'], Decimal('75'))

    def test_zly_wiersz_daje_blad(self):
        _, bledy = parsuj_tabele_sda("CEG8564X 3 50")
        self.assertEqual(len(bledy), 1)


class ZadanieSDATests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('jan', password='x', is_staff=True)
        self.client.force_login(self.user)

    def _utworz_przez_formularz(self):
        r = self.client.post(reverse('produkty:nowe_zadanie'), {
            'nazwa': 'SDA grudzien', 'opis': '',
            'data_start': '2026-12-01', 'data_koniec': '2026-12-31',
            'typ': 'SDA_PUNKTY', 'target': 'ilosc',
            'sda_prog_podstawowy': 40, 'sda_prog_ekstra': 50, 'sda_min_ekspresow': 5,
            'ekspresy_gwarancja': 'CEG8564X, CEG8564B, CEG7348DX, CEG7348X',
            'tabela_sda': TABELA_Z_MAILA,
        })
        self.assertEqual(r.status_code, 302, r.content.decode()[:3000])
        return Zadanie.objects.get(nazwa='SDA grudzien')

    def _sprzedaj(self, model, n, dzien=date(2026, 12, 10)):
        Sprzedaz.objects.create(produkt=Produkt.objects.get(model=model), liczba_sztuk=n, data_sprzedazy=dzien)

    def test_formularz_tworzy_tabele_i_produkty(self):
        z = self._utworz_przez_formularz()
        # 6 modeli z tabeli + CEG7348DX z listy gwarancji (brak w tabeli).
        self.assertEqual(z.pozycje_sda.count(), 7)
        self.assertEqual(z.produkty.count(), 7)
        self.assertTrue(PozycjaSDA.objects.get(zadanie=z, produkt__model='CEG7348DX').ekspres_gwarancja)
        self.assertFalse(PozycjaSDA.objects.get(zadanie=z, produkt__model='CED7524X').ekspres_gwarancja)
        nowy = Produkt.objects.get(model='CEG5304B')
        self.assertEqual(nowy.stawka, 0)
        self.assertEqual(nowy.marka, 'BEKO')

    def test_ponizej_progu_zero_zl(self):
        z = self._utworz_przez_formularz()
        self._sprzedaj('CED7524X', 5)  # 10 pkt
        w = wynik_zadania(z)
        self.assertEqual(w['wynik'], 10)
        self.assertEqual(w['premia'], Decimal('0'))
        self.assertFalse(w['wykonane'])

    def test_gwarancja_za_5_ekspresow(self):
        z = self._utworz_przez_formularz()
        self._sprzedaj('CEG8564X', 3)  # 9 pkt
        self._sprzedaj('CEG7348X', 2)  # 6 pkt
        self._sprzedaj('VCC34801AW', 1)  # 1 pkt, nie ekspres
        w = wynik_zadania(z)
        self.assertEqual(w['wynik'], 16)
        self.assertEqual(w['sda']['poziom'], 'gwarancja')
        # Stawka podstawowa tylko za ekspresy: 3*50 + 2*20.
        self.assertEqual(w['premia'], Decimal('190'))

    def test_stawki_podstawowe_od_40_pkt(self):
        z = self._utworz_przez_formularz()
        self._sprzedaj('CED7524X', 20)  # 40 pkt
        self._sprzedaj('VCC34801AW', 2)  # 2 pkt -> 42
        w = wynik_zadania(z)
        self.assertEqual(w['sda']['poziom'], 'podstawowe')
        self.assertEqual(w['premia'], Decimal('420'))  # 20*20 + 2*10

    def test_stawki_ekstra_od_50_pkt(self):
        z = self._utworz_przez_formularz()
        self._sprzedaj('CED7524X', 25)  # 50 pkt
        w = wynik_zadania(z)
        self.assertEqual(w['sda']['poziom'], 'ekstra')
        self.assertEqual(w['premia'], Decimal('750'))  # 25*30

    def test_sprzedaz_poza_okresem_nie_liczy_sie(self):
        z = self._utworz_przez_formularz()
        self._sprzedaj('CED7524X', 25, dzien=date(2026, 11, 30))
        self.assertEqual(wynik_zadania(z)['wynik'], 0)

    def test_grupy_towarowe_licza_sie_za_1_pkt(self):
        z = self._utworz_przez_formularz()
        z.sda_grupy_towarowe = 'ODKURZACZE'
        z.save()
        inny = Produkt.objects.create(model='VRX1234', marka='BEKO', grupa_towarowa='Odkurzacze', stawka=0)
        obcy = Produkt.objects.create(model='XYZ999', marka='BOSCH', grupa_towarowa='ODKURZACZE', stawka=0)
        Sprzedaz.objects.create(produkt=inny, liczba_sztuk=3, data_sprzedazy=date(2026, 12, 5))
        Sprzedaz.objects.create(produkt=obcy, liczba_sztuk=3, data_sprzedazy=date(2026, 12, 5))
        self.assertEqual(wynik_zadania(z)['wynik'], 3)

    def test_edycja_pokazuje_tabele_do_poprawy(self):
        z = self._utworz_przez_formularz()
        html = self.client.get(reverse('produkty:edytuj_zadanie', args=[z.id])).content.decode()
        self.assertIn('CEG8564X\t3\t50.00\t75.00', html)
        self.assertIn('CEG7348DX', html)

    def test_podsumowanie_i_szczegoly(self):
        z = self._utworz_przez_formularz()
        self._sprzedaj('CED7524X', 25)
        r = self.client.get(reverse('produkty:podsumowanie_sprzedazy'), {'data_od': '2026-12-01', 'data_do': '2026-12-31'})
        zadanie = next(t for t in r.context['task_rewards'] if t['id'] == z.id)
        self.assertEqual(zadanie['premia'], Decimal('750'))
        self.assertEqual(r.context['premie_progowe'], Decimal('750'))
        r = self.client.get(reverse('produkty:szczegoly_zadania', args=[z.id]))
        self.assertContains(r, 'Punkty SDA')
        self.assertContains(r, 'CED7524X')
        r = self.client.get(reverse('produkty:zadania_view', args=[2026, 12]))
        self.assertContains(r, '40 pkt')
        self.assertContains(r, '50 pkt')

    def test_ostrzezenie_przy_stawce_produktu(self):
        Produkt.objects.create(model='CEG8564X', marka='BEKO', grupa_towarowa='SDA', stawka=Decimal('15'))
        r = self.client.post(reverse('produkty:nowe_zadanie'), {
            'nazwa': 'SDA', 'data_start': '2026-12-01', 'data_koniec': '2026-12-31',
            'typ': 'SDA_PUNKTY', 'target': 'ilosc', 'sda_prog_podstawowy': 40, 'sda_prog_ekstra': 50,
            'tabela_sda': TABELA_Z_MAILA,
        }, follow=True)
        self.assertContains(r, 'podwójnie')

    def test_brak_tabeli_to_blad(self):
        r = self.client.post(reverse('produkty:nowe_zadanie'), {
            'nazwa': 'SDA', 'data_start': '2026-12-01', 'data_koniec': '2026-12-31',
            'typ': 'SDA_PUNKTY', 'target': 'ilosc', 'sda_prog_podstawowy': 40, 'sda_prog_ekstra': 50,
            'tabela_sda': '',
        })
        self.assertEqual(r.status_code, 200)
        self.assertFalse(Zadanie.objects.exists())


class ZadanieZestawoweTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('jan', password='x', is_staff=True)
        self.client.force_login(self.user)
        self.piekarnik = Produkt.objects.create(model='OMK58CU1SX', marka='WHIRLPOOL', grupa_towarowa='OVEN', stawka=Decimal('10'))
        self.zadanie = Zadanie.objects.create(
            nazwa='Zestaw piekarnik + plyta', data_start=date(2026, 11, 1), data_koniec=date(2026, 11, 30),
            typ=Zadanie.Typ.ZESTAW, prog_1=5, prog_1_premia=Decimal('300'), prog_2=8, prog_2_premia=Decimal('500'),
        )

    def test_formularz_zadania_zestawowego(self):
        r = self.client.post(reverse('produkty:nowe_zadanie'), {
            'nazwa': 'Zestawy', 'data_start': '2026-12-01', 'data_koniec': '2026-12-31',
            'typ': 'ZESTAW', 'target': 'ilosc', 'prog_1': 5, 'prog_1_premia': '300',
        })
        self.assertEqual(r.status_code, 302, r.content.decode()[:2000])

    def test_formularz_sprzedazy_przekazuje_zadania_zestawowe(self):
        r = self.client.get(reverse('produkty:sprzedaz'))
        self.assertContains(r, 'zadania-zestawowe')
        self.assertContains(r, 'Zestaw piekarnik + plyta')

    def test_rejestracja_sprzedazy_z_zestawem(self):
        r = self.client.post(reverse('produkty:sprzedaz'), {
            'data_sprzedazy': '2026-11-10', 'modele_sprzedazy': 'OMK58CU1SX',
            'zestaw_tak_%d' % self.zadanie.id: 'on', 'zestaw_%d' % self.zadanie.id: '2',
        })
        self.assertEqual(r.status_code, 302)
        self.assertEqual(ZestawSprzedazy.objects.get().liczba, 2)
        self.assertEqual(ZestawSprzedazy.objects.get().user, self.user)

    def test_zestaw_poza_okresem_zadania_nie_jest_zapisany(self):
        self.client.post(reverse('produkty:sprzedaz'), {
            'data_sprzedazy': '2026-12-10', 'modele_sprzedazy': 'OMK58CU1SX',
            'zestaw_%d' % self.zadanie.id: '2',
        })
        self.assertFalse(ZestawSprzedazy.objects.exists())

    def test_zestaw_przechodzi_przez_krok_sugestii(self):
        r = self.client.post(reverse('produkty:sprzedaz'), {
            'data_sprzedazy': '2026-11-10', 'modele_sprzedazy': 'OMK58CU1SX\nNOWYMODEL123',
            'zestaw_%d' % self.zadanie.id: '1',
        })
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'name="zestaw_%d" value="1"' % self.zadanie.id)
        self.assertFalse(ZestawSprzedazy.objects.exists())
        r = self.client.post(reverse('produkty:sprzedaz'), {
            'sugestie_zatwierdzone': '1', 'data_sprzedazy': '2026-11-10',
            'model_1': 'OMK58CU1SX', 'nowy_model_1': 'NOWYMODEL123', 'marka_dla_1': 'BEKO',
            'zestaw_%d' % self.zadanie.id: '1',
        })
        self.assertEqual(r.status_code, 302)
        self.assertEqual(ZestawSprzedazy.objects.get().liczba, 1)

    def test_progi_liczone_w_zestawach(self):
        ZestawSprzedazy.objects.create(zadanie=self.zadanie, data=date(2026, 11, 3), liczba=3)
        ZestawSprzedazy.objects.create(zadanie=self.zadanie, data=date(2026, 11, 20), liczba=2)
        w = wynik_zadania(self.zadanie)
        self.assertEqual(w['wynik'], 5)
        self.assertEqual(w['premia'], Decimal('300'))
        ZestawSprzedazy.objects.create(zadanie=self.zadanie, data=date(2026, 11, 21), liczba=3)
        self.assertEqual(wynik_zadania(self.zadanie)['premia'], Decimal('500'))

    def test_reczne_dodanie_i_usuniecie_zestawu(self):
        url = reverse('produkty:zestaw_dodaj', args=[self.zadanie.id])
        self.client.post(url, {'data': '2026-11-05', 'liczba': '2'})
        self.client.post(url, {'data': '2026-12-05', 'liczba': '2'})  # poza okresem
        self.assertEqual(ZestawSprzedazy.objects.count(), 1)
        zestaw = ZestawSprzedazy.objects.get()
        r = self.client.get(reverse('produkty:szczegoly_zadania', args=[self.zadanie.id]))
        self.assertContains(r, 'Sprzedane zestawy')
        self.client.post(reverse('produkty:zestaw_usun', args=[zestaw.id]))
        self.assertFalse(ZestawSprzedazy.objects.exists())

    def test_usuniecie_sprzedazy_dnia_usuwa_zestawy(self):
        ZestawSprzedazy.objects.create(zadanie=self.zadanie, data=date(2026, 11, 3), liczba=1)
        self.client.post(reverse('produkty:delete_sales_for_day'), {'date': '2026-11-03'})
        self.assertFalse(ZestawSprzedazy.objects.exists())
