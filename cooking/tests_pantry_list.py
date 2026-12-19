"""Lista spiżarni „na co dzień”: wiersze z data-*, pasek „dziś”, filtry stanu po stronie serwera."""
import re
from uuid import uuid4
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from .models import PantryBatch, PantryMovement, PantryProduct, ProductGroup, ReceiptAlias
from .services.pantry_batches import add_batch
from .views import PantryListView


class PantryListTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='lista', password='pass12345')
        self.client.force_login(self.user)
        today = timezone.localdate()
        self.in_days = lambda days: today + timedelta(days=days)
        self.yogurt = PantryProduct.objects.create(
            created_by=self.user, name='Jogurt Pilos', category='Nabiał', barcode='5900000000999',
            unit=PantryProduct.UNIT_GRAM, quantity_per_scan=Decimal('400'), current_quantity=Decimal('400'),
        )
        add_batch(self.yogurt, Decimal('400'), self.in_days(1))
        self.milk = PantryProduct.objects.create(
            created_by=self.user, name='Mleko', category='Nabiał', current_quantity=Decimal('2'),
        )
        self.rice = PantryProduct.objects.create(
            created_by=self.user, name='Ryż', category='Produkty suche', barcode='5900000000111',
            current_quantity=Decimal('3'),
        )

    def _rows(self, response):
        """Słownik id produktu → atrybut data-flags wiersza listy."""
        html = response.content.decode()
        return {int(pk): flags for pk, flags in re.findall(r'data-pantry-row="(\d+)"\s+data-flags="([^"]*)"', html)}

    def test_rows_carry_flags_for_client_filters(self):
        page = self.client.get(reverse('cooking:pantry'))
        rows = self._rows(page)
        self.assertEqual(set(rows), {self.yogurt.pk, self.milk.pk, self.rice.pk})
        self.assertIn('expiring', rows[self.yogurt.pk].split())
        self.assertIn('undated', rows[self.milk.pk].split())
        self.assertIn('nobarcode', rows[self.milk.pk].split())
        self.assertNotIn('nobarcode', rows[self.rice.pk].split())
        self.assertContains(page, 'termin: jutro')
        self.assertContains(page, 'id="pantry-row-%d"' % self.milk.pk)
        # Produkt bez terminu ma w wierszu krótki wybór daty.
        self.assertContains(page, 'id="pt-date-%d"' % self.milk.pk)
        self.assertNotContains(page, 'id="pt-date-%d"' % self.yogurt.pk)

    def test_today_bar_counts_and_links(self):
        page = self.client.get(reverse('cooking:pantry'))
        self.assertContains(page, 'id="pantry-today"')
        self.assertEqual(page.context['today_counts']['expiring'], 1)
        self.assertEqual(page.context['today_counts']['undated'], 1)
        self.assertEqual(page.context['today_counts']['nobarcode'], 1)
        self.assertContains(page, 'Zjedz najpierw')
        self.assertContains(page, 'Uzupełnij termin')

        self.client.post(reverse('cooking:pantry-expiry', args=[self.milk.pk]), {'expires_on': self.in_days(30).isoformat()})
        page = self.client.get(reverse('cooking:pantry'))
        self.assertEqual(page.context['today_counts']['undated'], 0)
        self.assertNotContains(page, 'Uzupełnij termin')

    def test_change_batch_expiry_recomputes_eat_first(self):
        batch = self.yogurt.batches.get()
        url = reverse('cooking:pantry-batch-expiry', args=[batch.pk])
        page = self.client.get(reverse('cooking:pantry'))
        self.assertContains(self.client.get(reverse('cooking:pantry-product-details', args=[self.yogurt.pk])), url)
        self.assertEqual(page.context['today_counts']['expiring'], 1)

        response = self.client.post(url, {'expires_on': self.in_days(20).isoformat(), 'next': reverse('cooking:pantry')}, follow=True)
        batch.refresh_from_db()
        self.assertEqual(batch.expires_on, self.in_days(20))
        self.assertEqual(batch.quantity, Decimal('400'))
        self.assertContains(response, 'termin zmieniony')
        self.assertEqual(response.context['today_counts']['expiring'], 0)
        self.assertNotIn('expiring', self._rows(response)[self.yogurt.pk].split())
        self.assertContains(response, 'do %s' % self.in_days(20).strftime('%d.%m'))

    def test_change_batch_expiry_allows_past_date_and_rejects_bad_input(self):
        batch = self.yogurt.batches.get()
        url = reverse('cooking:pantry-batch-expiry', args=[batch.pk])
        for bad in ('', 'jutro', self.in_days(-400).isoformat(), self.in_days(4000).isoformat()):
            self.client.post(url, {'expires_on': bad})
            batch.refresh_from_db()
            self.assertEqual(batch.expires_on, self.in_days(1), bad)

        # Poprawka na termin, który już minął - produkt trafia do „po terminie”.
        self.client.post(url, {'expires_on': self.in_days(-3).isoformat()})
        batch.refresh_from_db()
        self.assertEqual(batch.expires_on, self.in_days(-3))
        page = self.client.get(reverse('cooking:pantry'))
        self.assertIn('expired', self._rows(page)[self.yogurt.pk].split())

    def test_change_batch_expiry_merges_with_same_date(self):
        self.yogurt.current_quantity = Decimal('800')
        self.yogurt.save(update_fields=['current_quantity'])
        later = add_batch(self.yogurt, Decimal('400'), self.in_days(9))
        first = self.yogurt.batches.get(expires_on=self.in_days(1))
        self.client.post(reverse('cooking:pantry-batch-expiry', args=[first.pk]), {'expires_on': self.in_days(9).isoformat()})
        self.assertEqual(list(self.yogurt.batches.values_list('pk', 'quantity')), [(later.pk, Decimal('800'))])

    def test_change_missing_batch_shows_message(self):
        response = self.client.post(
            reverse('cooking:pantry-batch-expiry', args=[999999]), {'expires_on': self.in_days(5).isoformat()}, follow=True,
        )
        self.assertContains(response, 'Tej partii już nie ma')
        self.assertEqual(PantryBatch.objects.count(), 1)

    def test_server_side_status_filters(self):
        url = reverse('cooking:pantry')
        self.assertEqual(set(self._rows(self.client.get(url, {'status': 'expiring'}))), {self.yogurt.pk})
        self.assertEqual(set(self._rows(self.client.get(url, {'status': 'undated'}))), {self.milk.pk})
        self.assertEqual(set(self._rows(self.client.get(url, {'status': 'nobarcode'}))), {self.milk.pk})

    def test_in_stock_matches_visible_row_flags(self):
        url = reverse('cooking:pantry')
        available = {pk for pk, flags in self._rows(self.client.get(url)).items() if 'ok' in flags.split()}
        self.assertNotIn(self.yogurt.pk, available)
        self.assertEqual(set(self._rows(self.client.get(url, {'status': 'ok'}))), available)

    def test_uncategorized_filter_uses_displayed_category(self):
        PantryProduct.objects.filter(pk=self.rice.pk).update(category='')
        page = self.client.get(reverse('cooking:pantry'), {'category': 'Bez kategorii'})
        self.assertEqual(set(self._rows(page)), {self.rice.pk})
        self.assertContains(page, 'data-category="Bez kategorii"')
        self.assertContains(page, 'data-server-clear')

    def test_filter_without_brand_and_show_group_on_list(self):
        group = ProductGroup.objects.create(name='Jogurty naturalne')
        PantryProduct.objects.filter(pk=self.yogurt.pk).update(brand='Pilos', group=group)
        PantryProduct.objects.filter(pk=self.rice.pk).update(brand='   ')

        url = reverse('cooking:pantry')
        page = self.client.get(url)
        rows = self._rows(page)
        self.assertNotIn('nobrand', rows[self.yogurt.pk].split())
        self.assertIn('nobrand', rows[self.rice.pk].split())
        self.assertContains(page, 'Marka: Pilos')
        self.assertContains(page, 'Grupa: Jogurty naturalne')

        filtered = self.client.get(url, {'status': 'nobrand'})
        self.assertEqual(set(self._rows(filtered)), {self.milk.pk, self.rice.pk})

    def test_search_text_includes_receipt_alias(self):
        ReceiptAlias.objects.create(normalized_text='ryz bial 1kg', product=self.rice)
        page = self.client.get(reverse('cooking:pantry'))
        self.assertRegex(page.content.decode(), r'id="pantry-row-%d"[^>]*data-search="[^"]*ryz bial 1kg' % self.rice.pk)

    def test_lazy_index_keeps_every_product_and_full_page_fallback(self):
        url = reverse('cooking:pantry')
        PantryProduct.objects.bulk_create([
            PantryProduct(name=f'Zapas {i:02}', category='Nabiał') for i in range(30)
        ])
        page = self.client.get(url)
        self.assertEqual(len(self._rows(page)), 33)
        self.assertContains(page, 'data-open-detail=', count=PantryListView.INITIAL_ROWS)
        self.assertContains(page, 'data-pantry-load=', count=33 - PantryListView.INITIAL_ROWS)
        self.assertIn('X-Pantry-Batch', page.headers['Vary'])
        full = self.client.get(url, {'pelna': '1'})
        self.assertNotContains(full, 'data-pantry-load=')
        self.assertContains(full, 'data-open-detail=', count=33)
        self.assertEqual(self._rows(page), self._rows(full))
        self.assertEqual(page.context['today_counts'], full.context['today_counts'])
        tiles = self.client.get(url, {'uklad': 'kafelki'})
        self.assertContains(tiles, 'data-pantry-product-id=', count=PantryListView.INITIAL_TILES)
        self.assertNotContains(tiles, 'data-open-detail=')
        groups = self.client.get(url, {'widok': 'grupy'})
        self.assertContains(groups, 'data-pantry-load=', count=33)
        self.assertNotContains(groups, 'data-open-detail=')

    def test_batch_is_scoped_preserves_filters_and_contains_working_forms(self):
        url = reverse('cooking:pantry')
        header = {'HTTP_X_PANTRY_BATCH': f'{self.milk.pk},{self.milk.pk}'}
        page = self.client.get(url, {'status': 'undated'}, **header)
        self.assertEqual(page.headers['X-Pantry-Batch'], '1')
        self.assertIn('no-store', page.headers['Cache-Control'])
        self.assertEqual(set(self._rows(page)), {self.milk.pk})
        self.assertContains(page, 'data-open-detail=', count=1)
        self.assertContains(page, f'name="next" value="{url}?status=undated"')
        self.assertNotContains(page, 'id="pantry-today"')
        self.assertNotContains(page, 'data-pantry-load=')
        self.assertContains(page, 'name="csrfmiddlewaretoken"')
        self.assertRegex(page.content.decode(), r'name="operation_id_purchase" value="[a-f0-9-]{36}"')
        tiles = self.client.get(url, {'uklad': 'kafelki'}, **header)
        self.assertContains(tiles, f'id="product-{self.milk.pk}"', count=1)
        self.assertContains(tiles, 'data-pantry-product-id=', count=1)
        self.assertNotContains(tiles, 'data-open-detail=')
        self.client.logout()
        self.assertEqual(self.client.get(url, **header).status_code, 302)

    def test_quick_stock_ack_is_idempotent_and_does_not_render_the_list(self):
        url = reverse('cooking:pantry-movement', args=[self.yogurt.pk])
        payload = {'movement_type': 'purchase', 'package_count': '2', 'operation_id_purchase': str(uuid4())}
        with CaptureQueriesContext(connection) as queries:
            response = self.client.post(url, payload, HTTP_X_PANTRY_QUICK='1')
        self.assertEqual(response.json(), {'id': self.yogurt.pk, 'packages': 3, 'quantity': '1200.00'})
        self.assertFalse(any('receipt_lines' in q['sql'] for q in queries))
        self.assertFalse(response.templates)
        replay = self.client.post(url, payload, HTTP_X_PANTRY_QUICK='1')
        self.assertEqual(replay.json(), response.json())
        self.assertEqual(self.yogurt.movements.count(), 1)
        consumed = self.client.post(url, {
            'movement_type': 'consume', 'package_count': '4', 'operation_id_consume': str(uuid4()),
        }, HTTP_X_PANTRY_QUICK='1')
        self.assertEqual(consumed.json(), {'id': self.yogurt.pk, 'packages': 0, 'quantity': '0.00'})
        self.assertFalse(self.yogurt.batches.exists())
        self.assertEqual(self.yogurt.movements.count(), 2)

    def test_quick_stock_rejects_bad_requests_without_changing_stock(self):
        url = reverse('cooking:pantry-movement', args=[self.rice.pk])
        for extra in ({}, {'operation_id_purchase': str(uuid4()), 'package_count': '-1'}):
            payload = {'movement_type': 'purchase', 'package_count': '1', **extra}
            response = self.client.post(url, payload, HTTP_X_PANTRY_QUICK='1')
            self.assertEqual(response.status_code, 400)
            self.assertIn('error', response.json())
        self.assertFalse(self.rice.movements.exists())
        self.rice.refresh_from_db()
        self.assertEqual(self.rice.current_quantity, 3)
        self.client.logout()
        self.assertEqual(self.client.post(url, payload, HTTP_X_PANTRY_QUICK='1').status_code, 302)

    def test_bad_batch_never_falls_back_to_full_page(self):
        for value in ('', '0', '-1', '1,x', '9' * 24, ','.join(['1'] * (PantryListView.BATCH_SIZE + 1))):
            page = self.client.get(reverse('cooking:pantry'), HTTP_X_PANTRY_BATCH=value)
            self.assertEqual(page.status_code, 400, value)

    def test_only_real_shortages_get_red_background_in_rows_and_tiles(self):
        group = ProductGroup.objects.create(name='Mleko', minimum_packages=0)
        PantryProduct.objects.filter(pk=self.rice.pk).update(current_quantity=0)
        PantryProduct.objects.filter(pk=self.milk.pk).update(group=group, current_package_count=2)
        covered = PantryProduct.objects.create(name='Inne mleko', group=group)
        gift = PantryProduct.objects.create(name='Prezent', one_off=True)
        ids = f'{self.rice.pk},{covered.pk},{gift.pk}'
        for params in ({}, {'uklad': 'kafelki'}):
            page = self.client.get(reverse('cooking:pantry'), params, HTTP_X_PANTRY_BATCH=ids)
            self.assertRegex(page.content.decode(), rf'is-missing" id="pantry-row-{self.rice.pk}"')
            self.assertContains(page, 'is-missing', count=2 if params else 1)
            self.assertContains(page, 'inna marka w domu' if not params else 'Inna marka w domu')
            self.assertNotIn(self.milk.pk, self._rows(page))

    def test_groups_view_keeps_accordion(self):
        page = self.client.get(reverse('cooking:pantry'), {'widok': 'grupy', 'uklad': 'kafelki'})
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'data-bs-target="#pantry-category-1"')
        self.assertContains(page, 'data-filter-layout="list"', count=1)
        self.assertContains(page, 'data-filter-layout="tiles"', count=1)
        for product in (self.yogurt, self.milk, self.rice):
            self.assertContains(page, f'id="pantry-row-{product.pk}"', count=1)
            self.assertContains(page, f'id="product-{product.pk}"', count=1)

    def test_details_are_loaded_only_on_demand(self):
        pantry = reverse('cooking:pantry')
        url = reverse('cooking:pantry-product-details', args=[self.yogurt.pk])
        for query in ({}, {'widok': 'grupy'}):
            page = self.client.get(pantry, query)
            self.assertContains(page, url)
            self.assertNotContains(page, 'data-pantry-product-id=')
        partial = self.client.get(url, {'next': pantry + '?widok=grupy'}, HTTP_X_PANTRY_DETAIL='1')
        self.assertContains(partial, f'id="product-{self.yogurt.pk}"', count=1)
        self.assertContains(partial, f'name="next" value="{pantry}?widok=grupy"')
        self.assertNotContains(partial, 'id="pantry-products"')
        detail = self.client.get(url)
        self.assertContains(detail, f'id="product-{self.yogurt.pk}"')
        self.assertContains(detail, 'Wróć do spiżarni')
        self.client.logout()
        self.assertEqual(self.client.get(url, HTTP_X_PANTRY_DETAIL='1').status_code, 302)

    def test_product_fragment_updates_group_and_today_without_unrelated_rows(self):
        group = ProductGroup.objects.create(name='Nabiał')
        PantryProduct.objects.filter(pk__in=[self.yogurt.pk, self.milk.pk]).update(group=group)
        pantry = reverse('cooking:pantry')
        page = self.client.post(reverse('cooking:pantry-movement', args=[self.yogurt.pk]), {
            'movement_type': 'consume', 'quantity': '400', 'next': pantry + '?widok=grupy',
        }, HTTP_X_PANTRY_UPDATE='1', HTTP_X_PANTRY_CARD=str(self.yogurt.pk))
        self.assertEqual(page.headers['X-Pantry-Fragment'], '1')
        self.assertEqual(set(self._rows(page)), {self.yogurt.pk, self.milk.pk})
        self.assertContains(page, f'id="product-{self.yogurt.pk}"')
        self.assertNotContains(page, f'id="product-{self.milk.pk}"')
        self.assertContains(page, 'id="pantry-today"')
        self.assertContains(page, 'data-panel-badges')
        self.assertContains(page, 'Zapisano zużycie')
        self.assertFalse(self.yogurt.batches.exists())
        scanned = self.client.get(pantry, HTTP_X_PANTRY_PRODUCTS=str(self.yogurt.pk))
        self.assertEqual(scanned.headers['X-Pantry-Fragment'], '1')
        self.assertEqual(set(self._rows(scanned)), {self.yogurt.pk, self.milk.pk})

    def test_ordinary_edit_returns_fragment_and_regrouping_redirects(self):
        pantry = reverse('cooking:pantry')
        url = reverse('cooking:edit-pantry-product', args=[self.yogurt.pk])
        edited = self.client.post(url, {'next': pantry, 'notes': 'Kupować w piątek'}, HTTP_X_PANTRY_UPDATE='1')
        self.assertEqual(edited.headers['X-Pantry-Fragment'], '1')
        self.assertEqual(set(self._rows(edited)), {self.yogurt.pk})
        self.yogurt.refresh_from_db()
        self.assertEqual(self.yogurt.notes, 'Kupować w piątek')
        renamed = self.client.post(url, {'next': pantry, 'name': 'Inny jogurt'}, HTTP_X_PANTRY_UPDATE='1')
        self.assertRedirects(renamed, pantry, fetch_redirect_response=False)

    def test_server_filter_keeps_full_page_fallback(self):
        pantry = reverse('cooking:pantry')
        filtered = pantry + '?status=expiring'
        changed = self.client.post(reverse('cooking:pantry-movement', args=[self.yogurt.pk]), {
            'movement_type': 'consume', 'quantity': '400', 'next': filtered,
        }, HTTP_X_PANTRY_UPDATE='1', follow=True)
        self.assertNotIn('X-Pantry-Fragment', changed.headers)
        self.assertContains(changed, 'Brak produktów spełniających filtry')

    def test_edit_converts_existing_batch_to_new_unit(self):
        response = self.client.post(reverse('cooking:edit-pantry-product', args=[self.yogurt.pk]), {
            'unit': PantryProduct.UNIT_KILOGRAM,
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.yogurt.batches.get().quantity, Decimal('0.40'))

    def test_batch_reads_are_bulk_and_do_not_reconcile_by_writing(self):
        # Historyczna niespójność: 400 g w partii, ale produkt już zużyty.
        PantryProduct.objects.filter(pk=self.yogurt.pk).update(current_quantity=Decimal('0'))
        with CaptureQueriesContext(connection) as queries:
            response = self.client.get(reverse('cooking:pantry'))
        self.assertEqual(response.context['today_counts']['expiring'], 0)
        batch_queries = [query['sql'] for query in queries if '"pantry_batches"' in query['sql']]
        self.assertEqual(len(batch_queries), 1)
        self.assertTrue(batch_queries[0].lstrip().startswith('SELECT'))
        self.assertEqual(self.yogurt.batches.get().quantity, Decimal('400'))

    def test_pantry_reads_shopping_dates_once_and_keeps_both_windows(self):
        from .views import household_shopping_pattern

        for days in (0, 3, 6, 9, 98, 105, 112, 119, 126, 133, 140, 147, 147):
            PantryMovement.objects.create(product=self.rice, movement_type=PantryMovement.PURCHASE,
                                          quantity=1, occurred_on=self.in_days(-days))
        today = timezone.localdate()
        with self.assertNumQueries(1):
            self.assertEqual(household_shopping_pattern(today), (today.weekday(), 3))
        with CaptureQueriesContext(connection) as queries:
            self.client.get(reverse('cooking:pantry'))
        movements = [query['sql'] for query in queries if 'FROM "pantry_movements"' in query['sql']]
        self.assertEqual(len(movements), 3)
