"""Kapsułki: jedno zakończenie cyklu zużywa sztukę, nie całą paczkę."""
from decimal import Decimal

from django.db import transaction
from django.db.models import Q

from ..models import ApplianceSupply, PantryMovement, PantryProduct, ShoppingList, ShoppingListItem
from .categories import category_for_code
from .pantry_batches import reconcile
from .pantry_quantities import sync_package_count_from_quantity

PRODUCT_NAMES = {
    ApplianceSupply.WASHER: 'Kapsułki do prania',
    ApplianceSupply.DISHWASHER: 'Kapsułki do zmywarki',
}


@transaction.atomic
def configure_supply(appliance, user, *, stock, pack_size, threshold, enabled, product=None):
    supply = ApplianceSupply.objects.select_for_update().filter(pk=appliance).first()
    if supply or product:
        product = PantryProduct.objects.select_for_update().get(pk=supply.product_id if supply else product.pk)
        if product.unit != PantryProduct.UNIT_PIECE or product.group_id or product.skips_restock:
            raise ValueError('Wybierz produkt w sztukach, bez grupy i z włączonym uzupełnianiem.')
    else:
        if stock is None:
            raise ValueError('Podaj początkową liczbę kapsułek.')
        product = PantryProduct(
            name=PRODUCT_NAMES[appliance], created_by=user, category=category_for_code('chemia'),
        )
    before = product.current_quantity
    product.quantity_per_scan = Decimal(pack_size)
    product.minimum_quantity = Decimal(threshold)
    if stock is not None:
        product.current_quantity = Decimal(stock)
    sync_package_count_from_quantity(product)
    product.save()
    if before != product.current_quantity:
        reconcile(product)
        PantryMovement.objects.create(
            product=product, movement_type=PantryMovement.ADJUST,
            quantity=product.current_quantity - before, note='Ustawienie zapasu kapsułek',
        )
    if not supply:
        ApplianceSupply.objects.create(appliance=appliance, product=product, enabled=enabled)
        return
    supply.enabled = enabled
    if product.current_quantity > threshold:
        supply.low_notified = False
    supply.save(update_fields=['enabled', 'low_notified'])


def _add_to_shopping(product):
    pending = ShoppingListItem.objects.filter(
        shopping_list__status=ShoppingList.ACTIVE, is_purchased=False,
    )
    if pending.filter(Q(pantry_product=product) | Q(name__iexact=product.label) | Q(name__iexact=product.name)).exists():
        return 'Już na liście zakupów.'
    target = ShoppingList.objects.select_for_update().filter(
        status=ShoppingList.ACTIVE, title__iexact='Zakupy',
    ).first()
    if not target:
        target = ShoppingList.objects.create(title='Zakupy', source=ShoppingList.AUTOMATIC)
    # Odhaczenie na telefonie dodaje ilość w jednostce produktu, czyli sztuki.
    target.items.create(
        pantry_product=product, name=product.label[:160], category=product.category,
        quantity=product.quantity_per_scan, unit=PantryProduct.UNIT_PIECE,
        note='1 opakowanie',
    )
    target.save(update_fields=['updated_at'])
    return 'Dodano opakowanie do listy „Zakupy”.'


@transaction.atomic
def consume_capsule(appliance, cycle_id):
    # Stała kolejność blokad dwóch ustawień także wtedy, gdy oba urządzenia
    # kończą jednocześnie, a pierwsza lista „Zakupy” dopiero ma powstać.
    supplies = {s.pk: s for s in ApplianceSupply.objects.select_for_update().order_by('pk')}
    supply = supplies.get(appliance)
    if supply is None:
        return ''
    if cycle_id <= supply.last_cycle_id:
        return supply.last_alert if cycle_id == supply.last_cycle_id else ''
    supply.last_cycle_id = cycle_id
    supply.last_alert = ''
    if supply.enabled:
        product = PantryProduct.objects.select_for_update().get(pk=supply.product_id)
        if product.unit == PantryProduct.UNIT_PIECE and not product.group_id:
            _consume(supply, product)
    supply.save(update_fields=['last_cycle_id', 'last_alert', 'low_notified'])
    return supply.last_alert


def _consume(supply, product):
    before = product.current_quantity
    if before > product.minimum_quantity:
        supply.low_notified = False
    if before >= 1:
        packages = product.current_package_count
        product.current_quantity -= 1
        sync_package_count_from_quantity(product)
        product.save(update_fields=['current_quantity', 'current_package_count', 'updated_at'])
        reconcile(product)
        PantryMovement.objects.create(
            product=product, movement_type=PantryMovement.CONSUME, quantity=1,
            package_count=max(0, packages - product.current_package_count),
            note=f'{supply.get_appliance_display()} · zakończenie cyklu {supply.last_cycle_id}',
        )
    if product.current_quantity <= product.minimum_quantity and not supply.low_notified and not product.skips_restock:
        result = _add_to_shopping(product)
        supply.last_alert = f'{PRODUCT_NAMES[supply.pk]}: {int(product.current_quantity)} szt. {result}'
        supply.low_notified = True
