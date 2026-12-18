"""Terminy przydatności: partie produktu (PantryBatch).

Zasady (decyzje domu, 17-18.10.2026):
- termin jest obowiązkowy tylko w kategoriach z ``requires_expiry`` (nabiał),
  wpisuje się go przy wkładaniu do szafki - bez szacowania;
- nie pytamy „zużyte czy wyrzucone” - zużycie zdejmuje po prostu partię
  z najkrótszym terminem.

Stan produktu liczy ``current_quantity`` (wszystkie dotychczasowe ścieżki:
skaner, lista zakupów, gotowanie, ręczne +/-). Partie się do niego dopasowują:
``reconcile`` przycina je od najkrótszego terminu podczas zapisu zużycia.
Odczyt starszych niespójnych danych stosuje tę samą regułę bez zapisu.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from ..models import PantryBatch, PantryCategory, PantryProduct
from .pantry_editing import convert_to_unit

EAT_FIRST_DAYS = 3
QUICK_OFFSETS = (3, 7, 10, 14, 21)
MAX_DAYS_AHEAD = 3 * 365
MAX_DAYS_BACK = 365


def expiry_category_names() -> set[str]:
    return set(PantryCategory.objects.filter(requires_expiry=True).values_list('name', flat=True))


def requires_expiry(product: PantryProduct, names: set[str] | None = None) -> bool:
    names = expiry_category_names() if names is None else names
    return bool(product.category) and product.category in names


def parse_expiry(value, allow_past: bool = False) -> date | None:
    """Data z formularza (RRRR-MM-DD). Pusta → None; przeszłość dalej niż wczoraj
    i daty absurdalnie odległe są błędem. ``allow_past`` (poprawka daty partii)
    przyjmuje też termin, który już minął - do roku wstecz."""
    value = str(value or '').strip()
    if not value:
        return None
    try:
        parsed = date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError('Podaj poprawną datę przydatności.') from exc
    today = timezone.localdate()
    if parsed < today - timedelta(days=MAX_DAYS_BACK if allow_past else 1):
        raise ValueError('Ten termin już minął - sprawdź datę.')
    if parsed > today + timedelta(days=MAX_DAYS_AHEAD):
        raise ValueError('Termin jest zbyt odległy - sprawdź datę.')
    return parsed


def dated_quantity(product: PantryProduct) -> Decimal:
    return product.batches.aggregate(total=Sum('quantity'))['total'] or Decimal('0')


def undated_quantity(product: PantryProduct) -> Decimal:
    return max(product.current_quantity - dated_quantity(product), Decimal('0'))


def _batch_reductions(batches, stock):
    excess = sum((batch.quantity for batch in batches), Decimal('0')) - max(stock, Decimal('0'))
    for batch in batches:
        if excess <= 0:
            break
        take = min(batch.quantity, excess)
        excess -= take
        yield batch, take


def reconcile(product: PantryProduct) -> None:
    """Przycina partie do stanu produktu, zaczynając od najkrótszego terminu."""
    batches = list(product.batches.order_by('expires_on', 'created_at', 'pk'))
    for batch, take in _batch_reductions(batches, product.current_quantity):
        if take >= batch.quantity:
            batch.delete()
        else:
            batch.quantity -= take
            batch.save(update_fields=['quantity'])


def convert_batch_quantities(product, old_unit, new_unit):
    batches = list(product.batches.all())
    kept, removed = [], []
    for batch in batches:
        batch.quantity = convert_to_unit(batch.quantity, old_unit, new_unit)
        if batch.quantity:
            kept.append(batch)
        else:
            removed.append(batch.pk)
    if removed:
        PantryBatch.objects.filter(pk__in=removed).delete()
    if kept:
        PantryBatch.objects.bulk_update(kept, ['quantity'])


@transaction.atomic
def add_batch(product: PantryProduct, quantity: Decimal, expires_on: date, purchased_on: date | None = None):
    """Nowa partia po dodaniu do stanu (skaner „Dodano”, rozpakowanie zakupów)."""
    if quantity <= 0 or expires_on is None:
        return None
    reconcile(product)
    quantity = min(quantity, undated_quantity(product)) or quantity
    batch = PantryBatch.objects.create(
        product=product, quantity=quantity, expires_on=expires_on,
        purchased_on=purchased_on or timezone.localdate(),
    )
    reconcile(product)
    return batch


@transaction.atomic
def date_undated_stock(product: PantryProduct, expires_on: date):
    """Termin dla całej ilości bez daty („Uzupełnij termin”)."""
    product = PantryProduct.objects.select_for_update().get(pk=product.pk)
    reconcile(product)
    quantity = undated_quantity(product)
    if quantity <= 0:
        return None
    return PantryBatch.objects.create(product=product, quantity=quantity, expires_on=expires_on)


@transaction.atomic
def change_batch_expiry(batch: PantryBatch, expires_on: date) -> PantryBatch | None:
    """Poprawka daty istniejącej partii (pomyłka przy wpisywaniu). Jeśli produkt
    ma już partię z tą datą, ilości się łączą - jedna data, jedna pozycja."""
    PantryProduct.objects.select_for_update().only('pk').get(pk=batch.product_id)
    batch = PantryBatch.objects.select_for_update().filter(pk=batch.pk).first()
    if batch is None:
        return None
    if batch.expires_on == expires_on:
        return batch
    twin = (
        PantryBatch.objects.select_for_update()
        .filter(product_id=batch.product_id, expires_on=expires_on).exclude(pk=batch.pk).first()
    )
    if twin:
        twin.quantity += batch.quantity
        twin.save(update_fields=['quantity'])
        batch.delete()
        return twin
    batch.expires_on = expires_on
    batch.save(update_fields=['expires_on'])
    return batch


@dataclass
class ExpiryOverview:
    eat_first: list          # partie z terminem do EAT_FIRST_DAYS dni (i przeterminowane)
    missing: list            # produkty z obowiązkowym terminem, które mają ilość bez daty
    batches_by_product: dict


def product_batches(products):
    """Jedno zapytanie dla widoku. Projekcja przycina również starsze niespójne partie."""
    grouped = defaultdict(list)
    for batch in PantryBatch.objects.filter(product__in=products).order_by('expires_on', 'created_at', 'pk'):
        grouped[batch.product_id].append(batch)
    for product in products:
        batches = grouped.get(product.pk, [])
        for batch, take in _batch_reductions(batches, product.current_quantity):
            batch.quantity -= take
        if batches:
            grouped[product.pk] = [batch for batch in batches if batch.quantity > 0]
    return grouped


def expiry_overview(products=None, *, names=None) -> ExpiryOverview:
    if names is None:
        names = expiry_category_names()
    products = list(products if products is not None else PantryProduct.objects.all())
    grouped = product_batches(products)
    limit = timezone.localdate() + timedelta(days=EAT_FIRST_DAYS)
    eat_first, missing = [], []
    for product in products:
        batches = grouped.get(product.pk, [])
        for batch in batches:
            if batch.expires_on <= limit:
                batch.product = product
                eat_first.append(batch)
        if requires_expiry(product, names) and product.current_quantity > sum(batch.quantity for batch in batches):
            missing.append(product)
    eat_first.sort(key=lambda batch: (batch.expires_on, batch.product.name))
    return ExpiryOverview(eat_first=eat_first, missing=missing, batches_by_product=grouped)


def nearest_expiry(product: PantryProduct):
    batch = product.batches.order_by('expires_on').first()
    return batch.expires_on if batch else None


def quick_dates(today: date | None = None):
    """Gotowe przyciski „ważne do”: pt 24.10 itd. - jedno dotknięcie zamiast kalendarza."""
    today = today or timezone.localdate()
    return [today + timedelta(days=offset) for offset in QUICK_OFFSETS]
