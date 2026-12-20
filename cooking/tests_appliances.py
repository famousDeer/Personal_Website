from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import connections
from django.test import Client, TestCase, TransactionTestCase, override_settings, skipUnlessDBFeature
from django.urls import reverse

from .models import (
    ApplianceSupply, PantryMovement, PantryProduct, PushSubscription, SentNotification, ShoppingList, ShoppingListItem,
)
from .services.appliance_supplies import configure_supply, consume_capsule
from .services.shopping_sync import set_item_purchased


@override_settings(
    HOME_ASSISTANT_APPLIANCE_TOKEN='test-token',
    VAPID_PUBLIC_KEY='publiczny',
    VAPID_PRIVATE_KEY='prywatny',
)
class ApplianceFinishedTests(TestCase):
    def setUp(self):
        user_model = get_user_model()
        user = user_model.objects.create_user(username='anna')
        inactive = user_model.objects.create_user(username='nieaktywny', is_active=False)
        self.phone = self.subscribe(user, 'anna')
        self.subscribe(inactive, 'nieaktywny')
        self.client = Client(enforce_csrf_checks=True)

    def subscribe(self, user, name):
        return PushSubscription.objects.create(
            user=user, endpoint=f'https://push.example.test/{name}', p256dh='klucz', auth='sekret',
        )

    def post(self, appliance='washer', data=None, token='test-token', content_type='application/json'):
        return self.client.post(
            reverse('cooking:appliance-finished', args=[appliance]),
            {'cycle_id': 123} if data is None else data,
            content_type=content_type, headers={'Authorization': f'Bearer {token}'},
        )

    def test_separate_messages_and_one_notification_per_cycle(self):
        with patch('cooking.services.push.send_to_subscription', return_value=True) as send:
            self.assertEqual(self.post().json(), {'status': 'sent', 'devices': 1})
            self.assertEqual(self.post().json(), {'status': 'already_sent'})
            self.assertEqual(self.post('dishwasher').json(), {'status': 'sent', 'devices': 1})
            self.assertEqual(self.post(data={'cycle_id': 124}).json()['status'], 'sent')

        self.assertEqual(send.call_count, 3)
        self.assertEqual(
            [(call.args[0].pk, call.args[1]['title']) for call in send.call_args_list],
            [(self.phone.pk, 'Pranie zakończone'), (self.phone.pk, 'Zmywanie zakończone'),
             (self.phone.pk, 'Pranie zakończone')],
        )
        for call in send.call_args_list:
            self.assertEqual(call.args[1]['url'], reverse('index'))
            self.assertNotIn('app_badge', call.args[1])
        self.assertEqual(len({call.args[1]['tag'] for call in send.call_args_list}), 3)

    def test_retries_same_cycle_if_no_phone_received_it(self):
        with patch('cooking.services.push.send_to_subscription', side_effect=[False, True]) as send:
            self.assertEqual(self.post().status_code, 503)
            self.assertFalse(SentNotification.objects.exists())
            self.assertEqual(self.post().json(), {'status': 'sent', 'devices': 1})
            self.assertEqual(self.post().json(), {'status': 'already_sent'})
        self.assertEqual(send.call_count, 2)

    def test_rejects_unknown_appliance_bad_token_and_invalid_payload(self):
        with patch('cooking.services.push.send_to_subscription') as send:
            self.assertEqual(self.post('other').status_code, 404)
            self.assertEqual(self.post(token='wrong').status_code, 401)
            self.assertEqual(self.post(content_type='text/plain').status_code, 415)
            self.assertEqual(self.post(data='{' * 257).status_code, 413)
            for data in ('not JSON', '[]', {}, {'cycle_id': True}, {'cycle_id': -1}, {'cycle_id': '123'}):
                with self.subTest(data=data):
                    self.assertEqual(self.post(data=data).status_code, 400)
            send.assert_not_called()

    @override_settings(HOME_ASSISTANT_APPLIANCE_TOKEN='')
    def test_disabled_without_token(self):
        self.assertEqual(self.post().status_code, 404)

    def setup_supply(self, appliance='washer', stock=6, pack=20, threshold=5):
        configure_supply(appliance, self.phone.user, stock=stock, pack_size=pack, threshold=threshold, enabled=True)
        return ApplianceSupply.objects.get(pk=appliance).product

    @patch('cooking.services.push.send_to_subscription', side_effect=[False, True, True, True])
    def test_one_capsule_even_if_push_is_retried_and_only_one_alert_until_refill(self, send):
        product = self.setup_supply()
        target = ShoppingList.objects.create(title='Zakupy')
        ShoppingList.objects.create(title='Inne zakupy')
        self.assertEqual(self.post().status_code, 503)
        product.refresh_from_db()
        self.assertEqual((product.current_quantity, product.current_package_count), (5, 1))
        item = target.items.get()
        self.assertEqual((item.pantry_product, item.unit, item.quantity), (product, 'szt', 20))
        self.assertEqual(self.post().json()['status'], 'sent')
        self.assertEqual(self.post().json()['status'], 'already_sent')
        self.assertEqual(send.call_args_list[0].args[1], send.call_args_list[1].args[1])
        payload = send.call_args.args[1]
        self.assertIn('Kapsułki do prania: 5 szt.', payload['body'])
        self.assertEqual(payload['url'], reverse('cooking:shopping-app'))
        self.assertEqual(payload['app_badge'], 1)
        self.post(data={'cycle_id': 124})
        self.assertNotIn('Kapsułki', send.call_args.args[1]['body'])
        self.assertEqual(ShoppingListItem.objects.count(), 1)
        self.assertEqual(product.movements.filter(movement_type=PantryMovement.CONSUME).count(), 2)
        self.assertEqual(set_item_purchased(item, True, user=self.phone.user), '')
        product.refresh_from_db()
        self.assertEqual((product.current_quantity, product.current_package_count), (24, 2))
        PantryProduct.objects.filter(pk=product.pk).update(current_quantity=6, current_package_count=1)
        self.post(data={'cycle_id': 125})
        self.assertIn('Kapsułki', send.call_args.args[1]['body'])
        self.assertEqual(target.items.filter(is_purchased=False).count(), 1)

    @patch('cooking.services.push.send_to_subscription', return_value=True)
    def test_devices_have_independent_stock_and_zero_is_a_floor(self, send):
        washer = self.setup_supply(stock=21)
        dishwasher = self.setup_supply('dishwasher', stock=1, threshold=0)
        self.post()
        self.post('dishwasher')
        self.post('dishwasher', {'cycle_id': 124})
        washer.refresh_from_db()
        dishwasher.refresh_from_db()
        self.assertEqual((washer.current_quantity, washer.current_package_count), (20, 1))
        self.assertEqual((dishwasher.current_quantity, dishwasher.current_package_count), (0, 0))
        self.assertEqual(dishwasher.movements.filter(movement_type=PantryMovement.CONSUME).count(), 1)
        self.assertEqual(ShoppingList.objects.get().items.get().pantry_product, dishwasher)
        self.assertIn('Kapsułki do zmywarki: 0 szt.', send.call_args_list[1].args[1]['body'])

    @patch('cooking.services.push.send_to_subscription', return_value=True)
    def test_matching_unchecked_item_on_another_list_and_stale_cycle(self, send):
        product = self.setup_supply()
        target = ShoppingList.objects.create(title='Sklep')
        target.items.create(name=product.name.upper(), quantity=30)
        self.post()
        self.assertIn('Już na liście', send.call_args.args[1]['body'])
        SentNotification.objects.all().delete()
        self.post(data={'cycle_id': 122})
        product.refresh_from_db()
        self.assertEqual(product.current_quantity, 5)
        self.assertEqual(ShoppingListItem.objects.get().quantity, 30)

    @patch('cooking.services.push.send_to_subscription', return_value=True)
    def test_settings_create_pause_and_change_without_overwriting_live_quantity(self, send):
        url = reverse('cooking:appliance-supplies')
        browser = Client()
        self.assertEqual(browser.get(url).status_code, 302)
        browser.force_login(self.phone.user)
        self.assertContains(browser.get(reverse('cooking:pantry')), url)
        self.assertContains(browser.get(url), 'Do ustawienia', count=2)
        data = {'appliance': 'washer', 'stock': '12', 'threshold': '5', 'pack_size': '20', 'enabled': 'on'}
        for invalid in ({'stock': '-1'}, {'stock': ''}, {'pack_size': '0'}, {'threshold': '-1'}):
            browser.post(url, {**data, **invalid})
            self.assertFalse(ApplianceSupply.objects.exists())
        self.assertRedirects(browser.post(url, data), url)
        product = ApplianceSupply.objects.get(pk='washer').product
        self.assertContains(browser.get(url), '+ Dodaj paczkę')
        self.post(token='bad')
        self.post()
        del data['enabled']
        self.assertRedirects(browser.post(url, {**data, 'stock': '', 'threshold': '7'}), url)
        self.post(data={'cycle_id': 124})
        product.refresh_from_db()
        self.assertEqual((product.current_quantity, product.minimum_quantity), (11, 7))
        self.assertEqual(send.call_count, 2)
        self.assertFalse(ShoppingListItem.objects.exists())

    def test_configure_existing_product_and_no_push_subscriptions(self):
        product = PantryProduct.objects.create(name='Kapsułki', current_quantity=3, current_package_count=3)
        browser = Client()
        browser.force_login(self.phone.user)
        url = reverse('cooking:appliance-supplies')
        data = {'appliance': 'dishwasher', 'product': product.pk, 'pack_size': 25, 'threshold': 3, 'enabled': 'on'}
        self.assertRedirects(browser.post(url, data), url)
        browser.post(url, {**data, 'appliance': 'washer'})
        self.assertEqual(ApplianceSupply.objects.count(), 1)
        PushSubscription.objects.all().delete()
        for _ in range(2):
            self.assertEqual(self.post('dishwasher').status_code, 503)
        product.refresh_from_db()
        self.assertEqual((product.current_quantity, product.current_package_count), (2, 1))
        self.assertEqual(ShoppingListItem.objects.get().quantity, 25)


@skipUnlessDBFeature('has_select_for_update')
class ConcurrentSuppliesTests(TransactionTestCase):
    def test_two_devices_and_a_retry_create_one_list_with_two_items(self):
        for key, _ in ApplianceSupply.DEVICES:
            configure_supply(key, None, stock=11, pack_size=35, threshold=10, enabled=True)
        barrier = Barrier(3)

        def finish(key):
            try:
                barrier.wait(timeout=10)
                return consume_capsule(key, 123)
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=3) as pool:
            alerts = list(pool.map(finish, ['washer', 'dishwasher', 'washer']))
        self.assertEqual(alerts[0], alerts[2])
        self.assertEqual(ShoppingList.objects.get().items.count(), 2)
        self.assertEqual(PantryProduct.objects.filter(current_quantity=10).count(), 2)
        self.assertEqual(PantryMovement.objects.filter(movement_type=PantryMovement.CONSUME).count(), 2)
