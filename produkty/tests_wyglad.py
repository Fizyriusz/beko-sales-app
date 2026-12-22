from datetime import date
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from .models import Hala, Produkt, Sprzedaz, TargetHali, Zadanie
from .templatetags.produkty_tags import kwota
from .zadania_logika import postep_zadania


class KwotaTestCase(SimpleTestCase):
    def test_format(self):
        self.assertEqual(kwota(Decimal('33107')), '33\u00a0107,00')
        self.assertEqual(kwota(Decimal('1186.5'), 0), '1\u00a0186')
        self.assertEqual(kwota(None), '0,00')


class WygladTestCase(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('ala', password='x')
        self.client.force_login(self.user)
        self.p = Produkt.objects.create(model='LOD1', marka='BEKO', stawka=Decimal('10'), grupa_towarowa='LOD')
        self.dzis = date.today()
        self.zad = Zadanie.objects.create(
            nazwa='Lodowki', data_start=self.dzis, data_koniec=self.dzis,
            prog_1=2, prog_1_premia=100, prog_2=5, prog_2_premia=300,
        )
        self.zad.produkty.add(self.p)

    def sprzedaj(self, ile):
        Sprzedaz.objects.create(produkt=self.p, liczba_sztuk=ile, data_sprzedazy=self.dzis, user=self.user)

    def test_postep_wskazuje_najblizszy_prog(self):
        self.sprzedaj(1)
        p = postep_zadania(self.zad)
        self.assertEqual((p['cel'], p['procent'], p['brakuje'], p['cel_premia']), (2, 50, 1, 100))
        self.sprzedaj(2)
        p = postep_zadania(self.zad)
        self.assertEqual((p['cel'], p['brakuje'], p['wykonane']), (5, 2, True))
        self.sprzedaj(4)
        p = postep_zadania(self.zad)
        self.assertEqual((p['cel'], p['procent'], p['brakuje']), (5, 100, 0))

    def test_postep_bez_progu(self):
        z = Zadanie.objects.create(nazwa='Bez', data_start=self.dzis, data_koniec=self.dzis)
        self.assertIsNone(postep_zadania(z)['cel'])

    def test_home_sumy(self):
        self.sprzedaj(3)
        r = self.client.get(reverse('produkty:home'))
        for okres in ('dzis', 'tydzien', 'miesiac'):
            self.assertEqual(r.context['sumy'][f'{okres}_szt'], 3)
            self.assertEqual(r.context['sumy'][f'{okres}_kwota'], Decimal('30'))

    def test_home_postep(self):
        self.sprzedaj(1)
        hala = Hala.objects.create(nazwa='H')
        hala.pracownicy.add(self.user)
        TargetHali.objects.create(hala=hala, typ='MIESIAC', rok=self.dzis.year, miesiac=self.dzis.month,
                                  kwartal=1, cel_beko=8, cel_whirlpool=0)
        r = self.client.get(reverse('produkty:home_postep'))
        self.assertContains(r, 'width: 12.5%')
        self.assertContains(r, 'Lodowki')
        self.assertContains(r, 'brakuje 1 szt. do premii 100 zł')

    def test_miesiace_po_polsku(self):
        for nazwa in ('calendar', 'zadania_view'):
            self.assertContains(self.client.get(reverse(f'produkty:{nazwa}', args=[2026, 12])), 'Grudzień 2026')

    def test_reset_wymaga_admina_i_potwierdzenia(self):
        self.sprzedaj(1)
        url = reverse('produkty:reset_sprzedaz')
        self.client.post(url, {'potwierdzenie': 'USUŃ'})
        self.assertEqual(Sprzedaz.objects.count(), 1)
        self.user.is_staff = True
        self.user.save()
        self.client.post(url)
        self.assertEqual(Sprzedaz.objects.count(), 1)
        self.client.post(url, {'potwierdzenie': 'usuń'})
        self.assertEqual(Sprzedaz.objects.count(), 0)
