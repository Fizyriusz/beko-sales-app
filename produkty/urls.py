from django.urls import path
from . import views

app_name = 'produkty'  # Dodaj to, aby ustawić namespace dla aplikacji

urlpatterns = [
    path('produkty/', views.lista_produktow, name='lista_produktow'),
    path('produkty/grupy-marki/', views.grupy_marki_przeglad, name='grupy_marki'),
    path('produkty/zamiana-marka-grupa/', views.zamiana_marka_grupa, name='zamiana_marka_grupa'),

    # Hale i targety
    path('hale/', views.hale_lista, name='hale_lista'),
    path('hale/<int:hala_id>/edytuj/', views.hala_edytuj, name='hala_edytuj'),
    path('hale/<int:hala_id>/usun/', views.hala_usun, name='hala_usun'),
    path('hale/target/<int:target_id>/usun/', views.target_usun, name='target_usun'),
    path('target/', views.realizacja_targetu, name='realizacja_targetu'),
    path('target/<int:hala_id>/', views.realizacja_targetu, name='realizacja_targetu_hali'),
    path('hale/przypisz-sprzedaze/', views.przypisz_sprzedaze, name='przypisz_sprzedaze'),

    # Mapa marketu
    path('mapa/', views.mapa_marketu, name='mapa_marketu'),
    path('mapa/druk/', views.mapa_druk, name='mapa_druk'),
    path('mapa/zarzadzaj/', views.mapa_zarzadzaj, name='mapa_zarzadzaj'),
    path('mapa/obiekt/<int:obiekt_id>/edytuj/', views.obiekt_edytuj, name='obiekt_edytuj'),
    path('mapa/obiekt/<int:obiekt_id>/usun/', views.obiekt_usun, name='obiekt_usun'),
    path('mapa/alejka/<int:alejka_id>/edytuj/', views.alejka_edytuj, name='alejka_edytuj'),
    path('mapa/alejka/<int:alejka_id>/usun/', views.alejka_usun, name='alejka_usun'),
    path('mapa/alejka/<int:alejka_id>/produkt/dodaj/', views.miejsce_dodaj, name='miejsce_dodaj'),
    path('mapa/miejsce/<int:miejsce_id>/usun/', views.miejsce_usun, name='miejsce_usun'),
    path('produkty/edit/<int:product_id>/', views.product_edit, name='product_edit'),
    path('produkty/delete/<int:product_id>/', views.product_delete, name='product_delete'),
    path('produkty/polacz/', views.polacz_produkty, name='polacz_produkty'),
    path('', views.home, name='home'),
    path('postep/', views.home_postep, name='home_postep'),
    path('import/', views.import_excel, name='import_excel'),
    path('test/', views.test_template, name='test_template'),
    path('sprzedaz/', views.sprzedaz, name='sprzedaz'),
    path('modele.json', views.modele_json, name='modele_json'),
    path('prognoza/', views.prognoza, name='prognoza'),
    path('sprzedaz/<int:sprzedaz_id>/edytuj/', views.sprzedaz_edytuj, name='sprzedaz_edytuj'),
    path('sprzedaz/<int:sprzedaz_id>/usun/', views.sprzedaz_usun, name='sprzedaz_usun'),
    path('sprzedaz/sukces/', views.sprzedaz_sukces, name='sprzedaz_sukces'),
    path('podsumowanie/', views.podsumowanie_sprzedazy, name='podsumowanie_sprzedazy'),
    path('podsumowanie/reset/', views.reset_sprzedaz, name='reset_sprzedaz'),
    path('wyciagnij_liste_modeli/', views.wyciagnij_liste_modeli, name='wyciagnij_liste_modeli'),  # Nowy widok wyciągania listy modeli
    path('polecane-modele/', views.polecane_modele, name='polecane_modele'),
    path('polecane-modele/<int:year>/<int:month>/', views.polecane_modele, name='polecane_modele'),

    # Kalendarz
    path('calendar/', views.calendar_view, name='calendar'),
    path('calendar/<int:year>/<int:month>/', views.calendar_view, name='calendar'),
    path('calendar/<int:year>/<int:month>/<int:day>/', views.daily_sales_view, name='daily_sales'),

    # Zadania
    path('zadania/', views.zadania_management, name='zadania_management'),
    path('zadania/<int:year>/<int:month>/', views.zadania_view, name='zadania_view'),
    path('zadania/nowe/', views.zadanie_dodaj, name='nowe_zadanie'),
    path('zadania/edytuj/<int:zadanie_id>/', views.zadanie_edytuj, name='edytuj_zadanie'),
    path('zadania/usun/<int:zadanie_id>/', views.zadanie_usun, name='usun_zadanie'),
    path('zadania/<int:zadanie_id>/', views.szczegoly_zadania, name='szczegoly_zadania'),
    path('zadania/<int:zadanie_id>/zestaw/dodaj/', views.zestaw_dodaj, name='zestaw_dodaj'),
    path('zadania/<int:zadanie_id>/json/', views.zadanie_json, name='zadanie_json'),
    path('zadania/json/<int:year>/<int:month>/', views.zadania_json_miesiac, name='zadania_json_miesiac'),
    path('zadania/zestaw/<int:zestaw_id>/usun/', views.zestaw_usun, name='zestaw_usun'),
    path('rozliczenia/', views.rozliczenia, name='rozliczenia'),
    path('rozliczenia/dodaj/', views.rozliczenie_dodaj, name='rozliczenie_dodaj'),
    path('rozliczenia/<int:rozliczenie_id>/edytuj/', views.rozliczenie_dodaj, name='rozliczenie_edytuj'),
    path('rozliczenia/<int:rozliczenie_id>/usun/', views.rozliczenie_usun, name='rozliczenie_usun'),

    path('ekspozycja/<int:grupa_id>/', views.ekspozycja_form, name='ekspozycja_form'),
    path('ekspozycja-summary/', views.ekspozycja_summary, name='ekspozycja_summary'),
    path('ekspozycja-export/', views.eksportuj_ekspozycje_xlsx, name='ekspozycja_export'),
    path('klienci/', views.klienci, name='klienci'),
    path('klienci/zmien/<str:operacja>/', views.zmien_licznik, name='zmien_licznik'),
    path('import/delete-all/', views.delete_all_models, name='delete_all_models'),
    path('admin/delete-sales/', views.delete_sales_for_day, name='delete_sales_for_day'),
    
    # Otwarcie/Zamkniecie dnia
    path('dzien/otwarcie/', views.otwarcie_dnia, name='otwarcie_dnia'),
    path('dzien/zamkniecie/', views.zamkniecie_dnia, name='zamkniecie_dnia'),
    path('dzien/checklista/', views.checklista_podglad, name='checklista_podglad'),
    
    # Grafik
    path('grafik/', views.grafik_view, name='grafik'),
    path('grafik/import/', views.import_grafiku, name='import_grafiku'),

    # Hub Wiedzy
    path('hub-wiedzy/', views.hub_wiedzy, name='hub_wiedzy'),
    path('hub-wiedzy/funkcja/dodaj/', views.funkcja_dodaj, name='funkcja_dodaj'),
    path('hub-wiedzy/funkcja/<int:funkcja_id>/', views.funkcja_szczegoly, name='funkcja_szczegoly'),
    path('hub-wiedzy/funkcja/edytuj/<int:funkcja_id>/', views.funkcja_edytuj, name='funkcja_edytuj'),
    path('hub-wiedzy/podpowiedz/dodaj/', views.podpowiedz_dodaj, name='podpowiedz_dodaj'),
    path('hub-wiedzy/podpowiedz/<int:podpowiedz_id>/', views.podpowiedz_szczegoly, name='podpowiedz_szczegoly'),
    path('hub-wiedzy/podpowiedz/edytuj/<int:podpowiedz_id>/', views.podpowiedz_edytuj, name='podpowiedz_edytuj'),
    
    # Historia Sprzedazy
    path('produkt/<int:produkt_id>/historia/', views.historia_sprzedazy_produktu, name='historia_sprzedazy_produktu'),

    # Konta
    path('konta/', views.konta_lista, name='konta_lista'),
    path('konta/dodaj/', views.konto_dodaj, name='konto_dodaj'),
    path('konta/edytuj/<int:user_id>/', views.konto_edytuj, name='konto_edytuj'),
    path('konta/usun/<int:user_id>/', views.konto_usun, name='konto_usun'),

    # Lista TOP
    path('top-lista/', views.top_lista, name='top_lista'),
    path('top-lista/zapisz/<int:subgrupa_id>/', views.top_lista_zapisz, name='top_lista_zapisz'),
    path('top-lista/manage/', views.top_lista_manage, name='top_lista_manage'),
    path('top-lista/manage/group/add/', views.top_lista_group_add, name='top_lista_group_add'),
    path('top-lista/manage/subgroup/add/', views.top_lista_subgroup_add, name='top_lista_subgroup_add'),
    path('top-lista/manage/group/delete/<int:group_id>/', views.top_lista_delete_group, name='top_lista_delete_group'),
    path('top-lista/manage/subgroup/delete/<int:subgroup_id>/', views.top_lista_delete_subgroup, name='top_lista_delete_subgroup'),
]