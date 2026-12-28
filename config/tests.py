from unittest import mock

from django.db.utils import OperationalError
from django.test import TestCase, override_settings


@override_settings(ALLOWED_HOSTS=['raspberrypi.local'])
class HealthCheckTests(TestCase):
    def test_ok_without_allowed_host(self):
        # Healthcheck Dockera pyta 127.0.0.1, którego nie ma w ALLOWED_HOSTS.
        response = self.client.get('/healthz', HTTP_HOST='127.0.0.1:8000')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, b'ok')
        self.assertEqual(response['Cache-Control'], 'no-store')

    def test_other_paths_still_check_host(self):
        response = self.client.get('/accounts/login/', HTTP_HOST='127.0.0.1:8000')
        self.assertEqual(response.status_code, 400)

    def test_database_down_is_503(self):
        with mock.patch('config.health.connection.cursor', side_effect=OperationalError):
            response = self.client.get('/healthz', HTTP_HOST='127.0.0.1:8000')
        self.assertEqual(response.status_code, 503)


class HomeSummaryTests(TestCase):
    """Start: kafelki pokazują bieżący stan modułów zamiast stałych opisów."""

    def setUp(self):
        from django.contrib.auth.models import User
        self.user = User.objects.create_user('ola', password='x')
        self.client.force_login(self.user)

    def test_empty_home_keeps_descriptions(self):
        response = self.client.get('/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['summary'], {
            'finance': None, 'gem': None, 'cars': None, 'cooking': None, 'sport': None, 'timelog': None, 'chores': 0,
        })
        self.assertContains(response, 'Budżet, wydatki, przychody i raporty.')

    @override_settings(HOME_ASSISTANT_URL='https://ha.example.org/dashboard/dom')
    def test_home_assistant_link_only_for_signed_in_users(self):
        self.assertContains(self.client.get('/'), 'href="https://ha.example.org/dashboard/dom"')
        self.client.logout()
        self.assertNotContains(self.client.get('/'), 'ha.example.org')

    def test_home_without_home_assistant_link(self):
        for url in ('', 'javascript:alert(1)'):
            with self.subTest(url=url), self.settings(HOME_ASSISTANT_URL=url):
                self.assertNotContains(self.client.get('/'), 'Home Assistant')

    def test_anonymous_home_has_no_summary(self):
        self.client.logout()
        response = self.client.get('/')
        self.assertEqual(response.status_code, 200)
        self.assertNotIn('summary', response.context)

    def test_calendar_assets_only_on_pages_with_date_inputs(self):
        for path in ('/', '/sport/', '/cooking/', '/cars/', '/finance/dashboard/'):
            with self.subTest(path=path):
                self.assertNotContains(self.client.get(path), 'vendor/flatpickr/')
        for path in ('/finance/expenses/', '/finance/expenses/add/', '/finance/travel/add/', '/cars/add/'):
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertContains(response, 'data-flatpickr="date"')
                self.assertContains(response, 'flatpickr.min.js', count=1)

    def test_finance_month_without_investments(self):
        from decimal import Decimal
        from django.utils import timezone
        from finance.account_utils import ensure_personal_finance_account, get_or_create_monthly_record
        from finance.models import Daily
        today = timezone.localdate()
        account = ensure_personal_finance_account(self.user)
        monthly, _ = get_or_create_monthly_record(user=self.user, account=account, month_date=today.replace(day=1))
        monthly.total_expense = Decimal('1500')
        monthly.total_income = Decimal('4000')
        monthly.save()
        Daily.objects.create(user=self.user, account=account, date=today, title='ETF', cost=Decimal('500'),
                             month=monthly, category='Inwestycje')
        response = self.client.get('/')
        self.assertContains(response, '1000\xa0zł')
        self.assertContains(response, '4000\xa0zł')
        self.assertEqual(response.context['summary']['finance']['spending'], 1000)

    def test_cooking_counts_expiring_and_shopping(self):
        from datetime import timedelta
        from django.utils import timezone
        from cooking.models import PantryBatch, PantryProduct, ShoppingList, ShoppingListItem
        today = timezone.localdate()
        milk = PantryProduct.objects.create(name='Mleko', current_quantity=2)
        PantryBatch.objects.create(product=milk, quantity=1, expires_on=today + timedelta(days=1))
        PantryBatch.objects.create(product=milk, quantity=1, expires_on=today + timedelta(days=2))
        rice = PantryProduct.objects.create(name='Ryż', current_quantity=1)
        PantryBatch.objects.create(product=rice, quantity=1, expires_on=today + timedelta(days=60))
        active = ShoppingList.objects.create(title='Sobota')
        ShoppingListItem.objects.create(shopping_list=active, name='Chleb')
        ShoppingListItem.objects.create(shopping_list=active, name='Ser', is_purchased=True)
        done = ShoppingList.objects.create(title='Stara', status=ShoppingList.COMPLETED)
        ShoppingListItem.objects.create(shopping_list=done, name='Sól')
        response = self.client.get('/')
        self.assertEqual(response.context['summary']['cooking'], {'expiring': 1, 'to_buy': 1})
        self.assertContains(response, '/cooking/pantry/?status=expiring')
        self.assertContains(response, '1 produkt z bliskim terminem')
        self.assertContains(response, '1 pozycja do kupienia')

    def test_home_does_not_count_depleted_batches(self):
        from datetime import timedelta
        from django.utils import timezone
        from cooking.models import PantryBatch, PantryProduct

        today = timezone.localdate()
        empty = PantryProduct.objects.create(name='Mleko', current_quantity=0)
        stocked = PantryProduct.objects.create(name='Jogurt', current_quantity=2)
        PantryBatch.objects.create(product=empty, quantity=1, expires_on=today)
        PantryBatch.objects.create(product=stocked, quantity=1, expires_on=today)
        PantryBatch.objects.create(product=stocked, quantity=2, expires_on=today + timedelta(days=30))
        self.assertIsNone(self.client.get('/').context['summary']['cooking'])
        self.assertEqual(PantryBatch.objects.count(), 3)

    def test_sport_counts_training_days_this_week(self):
        from datetime import timedelta
        from django.utils import timezone
        from habits.models import ActivitySettings, Workout
        today = timezone.localdate()
        monday = today - timedelta(days=today.weekday())
        ActivitySettings.objects.create(user=self.user, weekly_goal=4)
        Workout.objects.create(user=self.user, kind='run', date=monday)
        Workout.objects.create(user=self.user, kind='gym', date=monday)
        Workout.objects.create(user=self.user, kind='swim', date=monday - timedelta(days=1))
        Workout.objects.create(user=self.user, kind='swim', date=monday, is_deleted=True)
        response = self.client.get('/')
        self.assertEqual(response.context['summary']['sport'], {'days': 1, 'goal': 4})
        self.assertContains(response, '1 z 4 dni z treningiem')

    def test_timelog_shows_running_timer_and_waste(self):
        from datetime import timedelta
        from django.utils import timezone
        from timelog.models import Category, Entry
        now = timezone.now()
        waste = Category.objects.create(user=self.user, name='Telefon', value=Category.WASTE)
        work = Category.objects.create(user=self.user, name='Praca')
        with mock.patch('timelog.services.now', return_value=now), \
                mock.patch('django.utils.timezone.localdate', return_value=timezone.localtime(now).date()):
            start = max(now - timedelta(minutes=30), timezone.localtime(now).replace(hour=0, minute=0, second=0, microsecond=0))
            Entry.objects.create(user=self.user, category=waste, start=start, end=now)
            Entry.objects.create(user=self.user, category=work, start=now)
            response = self.client.get('/')
        self.assertContains(response, 'data-home-timer>Teraz: Praca')
        if now - start >= timedelta(minutes=1):
            self.assertContains(response, 'Strata dziś:')

    def test_cars_show_nearest_deadline_within_a_month(self):
        from datetime import timedelta
        from django.utils import timezone
        from cars.models import Cars
        today = timezone.localdate()
        Cars.objects.create(user=self.user, brand='Toyota', model='Corolla', year=2019, odometer=1, price=1,
                            insurance_until=today + timedelta(days=12),
                            inspection_until=today + timedelta(days=200))
        Cars.objects.create(user=self.user, brand='Skoda', model='Fabia', year=2015, odometer=1, price=1,
                            inspection_until=today - timedelta(days=2))
        summary = self.client.get('/').context['summary']
        self.assertEqual(summary['cars'], 'Fabia: przegląd po terminie od 2 dni')

    def test_gem_signal_only_with_brokerage_account_and_cached(self):
        from types import SimpleNamespace
        from django.core.cache import cache
        from finance.models import BrokerageAccount
        cache.clear()
        self.addCleanup(cache.clear)
        gem = {'target': {'asset': SimpleNamespace(ticker='CSPX')}}
        with mock.patch('config.home.build_gem_summary', return_value=gem) as build:
            self.assertIsNone(self.client.get('/').context['summary']['gem'])
            build.assert_not_called()
            BrokerageAccount.objects.create(user=self.user, name='XTB', broker=BrokerageAccount.BROKER_CHOICES[0][0])
            self.assertContains(self.client.get('/'), 'sygnał GEM: CSPX')
            self.client.get('/')
            build.assert_called_once()
