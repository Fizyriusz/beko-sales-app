from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from .models import GrafikPracy, PozycjaSDA, Produkt, RozliczenieMiesieczne, Sprzedaz, Zadanie
from .prognoza import dni_pracy, prognoza_miesiaca, tempo_do_celu


class Baza(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('ala', password='x')
        self.client.force_login(self.user)
        self.beko = Produkt.objects.create(model='B1', marka='BEKO', stawka=Decimal('10'), grupa_towarowa='X')
        self.wh = Produkt.objects.create(model='W1', marka='INDESIT', stawka=Decimal('20'), grupa_towarowa='X')

    def sprzedaj(self, produkt, ile, dzien, user=None):
        return Sprzedaz.objects.create(produkt=produkt, liczba_sztuk=ile, data_sprzedazy=dzien, user=user or self.user)

    def grafik(self, od, ile, **pola):
        for i in range(ile):
            GrafikPracy.objects.create(user=self.user, data=od + timedelta(days=i), suma_godzin=8, **pola)


class TempoTestCase(Baza):
    def test_z_grafiku_bez_urlopu(self):
        self.grafik(date(2026, 12, 20), 5)
        self.grafik(date(2026, 12, 26), 2, notatka='Urlop')
        self.assertEqual(dni_pracy([self.user], date(2026, 12, 22), date(2026, 12, 31)), (3, False))
        t = tempo_do_celu([self.user], 2026, 4, {'beko': 0, 'whirlpool': 82}, date(2026, 12, 22))
        self.assertEqual((t['dni'], t['dziennie']['whirlpool'], t['dziennie']['beko']), (3, 28, 0))

    def test_bez_grafiku_szacunek(self):
        t = tempo_do_celu([self.user], 2026, 4, {'beko': 80}, date(2026, 12, 18))
        self.assertEqual((t['dni'], t['szacunek'], t['dziennie']['beko']), (10, True, 8))

    def test_poza_kwartalem(self):
        self.assertIsNone(tempo_do_celu([self.user], 2026, 3, {'beko': 1}, date(2026, 12, 22)))

    def test_grafik_bez_kolejnych_dni(self):
        self.grafik(date(2026, 12, 1), 2)
        t = tempo_do_celu([self.user], 2026, 4, {'beko': 5}, date(2026, 12, 22))
        self.assertEqual((t['dni'], t['dziennie']['beko']), (0, None))


class PrognozaTestCase(Baza):
    DZIS = date(2026, 12, 10)

    def test_progi_i_tempo(self):
        self.grafik(date(2026, 12, 1), 20)  # polowa dni pracy za nami
        self.sprzedaj(self.beko, 50, date(2026, 12, 5))
        self.sprzedaj(self.wh, 45, date(2026, 12, 5))
        p = prognoza_miesiaca(self.user, self.DZIS, cele={'BEKO': 100, 'WH': 100})
        b, w = p['marki']['BEKO'], p['marki']['WH']
        self.assertEqual((b['dzis']['wyplata'], b['tempo']['wyplata']), (Decimal('250'), Decimal('1000')))
        self.assertEqual((w['dzis']['wyplata'], w['tempo']['wyplata']), (Decimal('450'), Decimal('1440')))
        self.assertEqual((p['dzis'], p['tempo']), (Decimal('700'), Decimal('2440')))
        self.assertIsNone(p['godziny'])

    def test_godziny_target_z_rozliczenia_i_wyrownanie(self):
        for m, szt in ((10, 72), (11, 113)):
            RozliczenieMiesieczne.objects.create(
                user=self.user, rok=2026, miesiac=m, target_wh=100, sprzedaz_wh=szt,
                wyn_mda_wh=Decimal('500'), stawka=Decimal('30'))
        self.grafik(date(2026, 12, 1), 20)
        self.sprzedaj(self.wh, 60, date(2026, 12, 5))
        p = prognoza_miesiaca(self.user, self.DZIS)
        self.assertEqual(p['marki']['WH']['cel'], 100)
        self.assertEqual((p['godziny']['dzis'], p['godziny']['tempo']), (Decimal('2400'), Decimal('4800')))
        # 72 + 113 + 120 = 305 z 300: pazdziernik (50%) dochodzi do pelnej kwoty.
        self.assertEqual(p['wyrownanie'], Decimal('500'))

    def test_sda_poza_targetem_i_cudza_sprzedaz(self):
        z = Zadanie.objects.create(nazwa='SDA', typ='SDA_PUNKTY', data_start=date(2026, 12, 1),
                                   data_koniec=date(2026, 12, 31), sda_prog_podstawowy=1)
        PozycjaSDA.objects.create(zadanie=z, produkt=self.beko, punkty=1, stawka_podstawowa=7)
        ola = User.objects.create_user('ola')
        self.sprzedaj(self.beko, 1, date(2026, 12, 5))
        self.sprzedaj(self.wh, 3, date(2026, 12, 5), user=ola)
        p = prognoza_miesiaca(self.user, self.DZIS, pracownicy=[self.user, ola])
        self.assertEqual(p['marki']['BEKO']['sztuki'], 0)
        self.assertEqual(p['zadania'], Decimal('7'))
        self.assertEqual((p['marki']['WH']['sztuki'], p['marki']['WH']['kwota']), (3, 0))

    def test_premia_sda_widoczna_na_glownej_w_kalendarzu_i_dniu(self):
        dzis = date.today()
        z = Zadanie.objects.create(nazwa='SDA', typ='SDA_PUNKTY', data_start=dzis.replace(day=1),
                                   data_koniec=dzis, sda_prog_podstawowy=1)
        sda = Produkt.objects.create(model='S1', marka='BEKO', stawka=0, grupa_towarowa='X')
        PozycjaSDA.objects.create(zadanie=z, produkt=sda, punkty=1, stawka_podstawowa=7)
        self.sprzedaj(sda, 1, dzis)
        self.sprzedaj(self.beko, 1, dzis)
        self.assertContains(self.client.get(reverse('produkty:home_postep')), 'data-kwota="17,00 zł"')
        self.assertContains(self.client.get(reverse('produkty:calendar')), 'premie z zadań <strong>7,00 zł')
        self.assertContains(self.client.get(reverse('produkty:daily_sales', args=[dzis.year, dzis.month, dzis.day])),
                            'płatne w zadaniu', count=1)

    def test_strony(self):
        self.assertContains(self.client.get(reverse('produkty:prognoza')), 'Bez wynagrodzenia za godziny')
        self.assertContains(self.client.get(reverse('produkty:home_postep')), 'Prognoza wypłaty')


class PoprawianieSprzedazyTestCase(Baza):
    DZIEN = date(2026, 12, 5)

    def test_modele_json(self):
        self.assertEqual(self.client.get(reverse('produkty:modele_json')).json(), [['B1', 'BEKO'], ['W1', 'INDESIT']])

    def test_pusta_sprzedaz_nie_udaje_sukcesu(self):
        r = self.client.post(reverse('produkty:sprzedaz'), {'data_sprzedazy': '2026-12-05', 'modele_sprzedazy': ' '}, follow=True)
        self.assertContains(r, 'Nic nie zapisano')

    def test_edycja_i_walidacja(self):
        s = self.sprzedaj(self.beko, 1, self.DZIEN)
        url = reverse('produkty:sprzedaz_edytuj', args=[s.id])
        for zle in ({'model': 'NIEMA', 'liczba': '1', 'data': '2026-12-05'},
                    {'model': 'W1', 'liczba': '0', 'data': '2026-12-05'},
                    {'model': 'W1', 'liczba': '1', 'data': 'x'}):
            self.assertContains(self.client.post(url, zle), 'alert-danger')
        r = self.client.post(url, {'model': 'w1', 'liczba': '3', 'data': '2026-12-06'})
        self.assertRedirects(r, reverse('produkty:daily_sales', args=[2026, 12, 6]))
        s.refresh_from_db()
        self.assertEqual((s.produkt, s.liczba_sztuk, s.data_sprzedazy), (self.wh, 3, date(2026, 12, 6)))

    def test_cudzej_nie_mozna_ruszyc(self):
        s = self.sprzedaj(self.beko, 1, self.DZIEN, user=User.objects.create_user('ola'))
        for nazwa in ('sprzedaz_edytuj', 'sprzedaz_usun'):
            self.assertEqual(self.client.post(reverse(f'produkty:{nazwa}', args=[s.id])).status_code, 404)
        self.assertNotContains(self.client.get(reverse('produkty:daily_sales', args=[2026, 12, 5])), 'Popraw B1')

    def test_usuniecie_cofa_bonus_mnoznika(self):
        z = Zadanie.objects.create(nazwa='Mix', typ='MIX_MNOZNIK', data_start=self.DZIEN, data_koniec=self.DZIEN,
                                   prog_mix=3, mnoznik_mix=Decimal('0.5'))
        z.produkty.add(self.beko)
        self.client.post(reverse('produkty:sprzedaz'), {'data_sprzedazy': '2026-12-05', 'modele_sprzedazy': 'B1\nB1\nB1'})
        self.assertEqual([s.prowizja for s in Sprzedaz.objects.all()], [Decimal('5')] * 3)
        a, b, c = Sprzedaz.objects.all()
        # GET nie usuwa.
        self.client.get(reverse('produkty:sprzedaz_usun', args=[a.id]))
        self.assertEqual(Sprzedaz.objects.count(), 3)
        self.client.post(reverse('produkty:sprzedaz_usun', args=[a.id]))
        self.assertEqual([s.prowizja for s in Sprzedaz.objects.all()], [Decimal('0')] * 2)
        # Podniesienie liczby sztuk znowu zalicza prog; bonus rosnie z liczba sztuk.
        self.client.post(reverse('produkty:sprzedaz_edytuj', args=[b.id]), {'model': 'B1', 'liczba': '2', 'data': '2026-12-05'})
        b.refresh_from_db(); c.refresh_from_db()
        self.assertEqual((b.prowizja, c.prowizja), (Decimal('10'), Decimal('5')))
