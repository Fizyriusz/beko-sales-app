"""Testy zmian przyspieszajacych strony: lista produktow, formularz zadania, kompresja."""
import gzip
from datetime import date
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from .models import Produkt, Zadanie


class ListaProduktowWierszeTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('jan', password='x')
        self.admin = User.objects.create_user('szef', password='x', is_staff=True)
        self.p = Produkt.objects.create(
            model='B<X>1', marka='BEKO', grupa_towarowa='PRALKI', stawka=Decimal('12.50')
        )

    def test_wiersz_ma_poprawne_linki_i_dane(self):
        self.client.force_login(self.admin)
        html = self.client.get(reverse('produkty:lista_produktow')).content.decode()
        self.assertIn(reverse('produkty:product_edit', args=[self.p.pk]), html)
        self.assertIn(reverse('produkty:historia_sprzedazy_produktu', args=[self.p.pk]), html)
        self.assertIn(reverse('produkty:product_delete', args=[self.p.pk]), html)
        self.assertIn('12,50', html)
        # Nazwa modelu musi byc zabezpieczona (bez wstrzykniecia HTML).
        self.assertIn('B&lt;X&gt;1', html)
        self.assertNotIn('<td>B<X>1</td>', html)

    def test_zwykly_uzytkownik_nie_widzi_usun(self):
        self.client.force_login(self.user)
        html = self.client.get(reverse('produkty:lista_produktow')).content.decode()
        self.assertIn(reverse('produkty:product_edit', args=[self.p.pk]), html)
        self.assertNotIn(reverse('produkty:product_delete', args=[self.p.pk]), html)

    def test_widok_grupowany_ma_wiersze(self):
        self.client.force_login(self.admin)
        html = self.client.get(reverse('produkty:lista_produktow') + '?group=marka').content.decode()
        self.assertIn(reverse('produkty:product_edit', args=[self.p.pk]), html)

    def test_pusta_lista(self):
        self.p.delete()
        self.client.force_login(self.admin)
        html = self.client.get(reverse('produkty:lista_produktow')).content.decode()
        self.assertIn('Brak produktów spełniających kryteria.', html)


class FormularzZadaniaProduktyTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('jan', password='x', is_staff=True)
        self.client.force_login(self.user)
        self.a = Produkt.objects.create(model='AAA', stawka=Decimal('1'))
        self.b = Produkt.objects.create(model='BBB', stawka=Decimal('1'))
        self.zadanie = Zadanie.objects.create(
            nazwa='Test', data_start=date(2026, 12, 1), data_koniec=date(2026, 12, 31),
            typ='KONKRETNE_MODELE', target='ilosc',
        )
        self.zadanie.produkty.set([self.a])

    def test_formularz_nie_renderuje_pelnego_selecta(self):
        html = self.client.get(reverse('produkty:edytuj_zadanie', args=[self.zadanie.pk])).content.decode()
        self.assertNotIn('<option value="%d"' % self.a.pk, html)
        self.assertIn('data-value="%d"' % self.a.pk, html)
        self.assertIn('data-value="%d"' % self.b.pk, html)

    def test_zapis_z_ukrytymi_polami_produkty(self):
        dane = {
            'nazwa': 'Test', 'opis': '', 'data_start': '2026-12-01', 'data_koniec': '2026-12-31',
            'typ': 'KONKRETNE_MODELE', 'target': 'ilosc', 'prog_1': 5, 'prog_1_premia': '100',
            'produkty': [self.a.pk, self.b.pk],
        }
        r = self.client.post(reverse('produkty:edytuj_zadanie', args=[self.zadanie.pk]), dane)
        self.assertEqual(r.status_code, 302, r.content.decode()[:2000])
        self.assertEqual(set(self.zadanie.produkty.values_list('pk', flat=True)), {self.a.pk, self.b.pk})


class KompresjaTests(TestCase):
    def test_strona_jest_kompresowana_gzip(self):
        user = User.objects.create_user('jan', password='x')
        self.client.force_login(user)
        for i in range(300):
            Produkt.objects.create(model=f'M{i:04d}', stawka=Decimal('1'))
        r = self.client.get(reverse('produkty:lista_produktow'), HTTP_ACCEPT_ENCODING='gzip')
        self.assertEqual(r.get('Content-Encoding'), 'gzip')
        self.assertIn('M0299', gzip.decompress(r.content).decode())
