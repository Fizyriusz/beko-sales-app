from decimal import Decimal, InvalidOperation

from django.urls import reverse
from django.utils.formats import localize
from django.utils.html import escape
from django.utils.safestring import mark_safe
from django import template

register = template.Library()

@register.filter
def get_item(dictionary, key):
    return dictionary.get(key)


@register.filter
def kwota(wartosc, miejsca=2):
    """Kwota czytelna dla czlowieka: 33107 -> '33 107,00' (twarda spacja co tysiac)."""
    try:
        tekst = f'{Decimal(str(wartosc or 0)):,.{int(miejsca)}f}'
    except (InvalidOperation, ValueError):
        return wartosc
    return tekst.replace(',', '\u00a0').replace('.', ',')


@register.simple_tag(takes_context=True)
def query_transform(context, **kwargs):
    query = context['request'].GET.copy()
    for k, v in kwargs.items():
        query[k] = v
    return query.urlencode()


@register.simple_tag(takes_context=True)
def wiersze_produktow(context, produkty):
    """Renderuje wiersze tabeli produktow w Pythonie zamiast w petli szablonu.

    Lista produktow potrafi miec kilka tysiecy wierszy. Petla szablonu z trzema
    tagami {% url %} na wiersz byla glowna przyczyna wolnego ladowania strony.
    Tu adresy sa liczone raz, a wiersze sklejane w jeden napis.
    Wynik jest taki sam jak w poprzednim szablonie (te same kolumny i linki).
    """
    user = context.get('user')
    is_staff = bool(user and user.is_staff)
    # Adresy liczone raz, z nietypowa liczba jako znacznikiem miejsca na id produktu.
    znacznik = 987654321
    edit_url = reverse('produkty:product_edit', args=[znacznik])
    historia_url = reverse('produkty:historia_sprzedazy_produktu', args=[znacznik])
    delete_url = reverse('produkty:product_delete', args=[znacznik])

    def adres(wzor, pk):
        return wzor.replace(str(znacznik), str(pk), 1)

    wiersze = []
    for p in produkty:
        data = localize(p.data_aktualizacji) if p.data_aktualizacji else '—'
        usun = (
            f'<a href="{adres(delete_url, p.pk)}" class="btn btn-sm btn-outline-danger">Usuń</a>'
            if is_staff else ''
        )
        wiersze.append(
            f'<tr data-model="{escape((p.model or "").lower())}">'
            f'<td>{escape(p.model)}</td>'
            f'<td>{escape(p.marka)}</td>'
            f'<td>{escape(p.grupa_towarowa)}</td>'
            f'<td>{escape(localize(p.stawka))}</td>'
            f'<td><small>{escape(data)}</small></td>'
            f'<td><a href="{adres(edit_url, p.pk)}" class="btn btn-sm btn-warning">Edytuj</a> '
            f'<a href="{adres(historia_url, p.pk)}" class="btn btn-sm btn-info text-white">'
            f'<i class="fas fa-history"></i> Historia</a> {usun}</td>'
            f'</tr>'
        )
    return mark_safe('\n'.join(wiersze))
