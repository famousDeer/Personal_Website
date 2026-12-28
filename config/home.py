"""Stan modułów na stronie Start (`templates/home.html`).

Podsumowania bez danych zostają przy stałym opisie modułu.
"""
from datetime import timedelta

from django.core.cache import cache
from django.db.models import F, Q, Sum
from django.utils import timezone
from django.utils.formats import date_format

from cars.models import Cars
from chores.models import Chore
from cooking.models import PantryBatch, ShoppingList, ShoppingListItem
from cooking.services.pantry_batches import EAT_FIRST_DAYS
from finance.account_utils import get_active_finance_account
from finance.investment_funding import INVESTMENT_CATEGORY
from finance.gem import build_gem_summary
from finance.models import BrokerageAccount, Monthly
from habits.models import ActivitySettings, Workout
from timelog import services as timelog_services
from timelog.models import Category
from timelog.templatetags.timelog import hm
from utils.tools import month_start

GEM_CACHE_KEY = 'home-gem-signal'


def home_summary(request):
    today = timezone.localdate()
    return {
        'finance': _finance(request, today),
        'gem': _gem(request.user),
        'cars': _cars(request.user, today),
        'cooking': _cooking(today),
        'sport': _sport(request.user, today),
        'timelog': _timelog(request.user, today),
        'chores': Chore.objects.filter(
            assignees=request.user, completed_at__isnull=True,
        ).count(),
    }


def _finance(request, today):
    account = get_active_finance_account(request)
    monthly = Monthly.objects.filter(account=account, date=month_start(today)).annotate(
        invested=Sum('daily_entries__cost', default=0, filter=Q(
            daily_entries__account=account, daily_entries__category=INVESTMENT_CATEGORY,
        )),
    ).first()
    if not monthly or not (monthly.total_expense or monthly.total_income):
        return None
    # Jak na panelu finansowym: inwestycje to nie wydatki na życie.
    month_name = date_format(today, 'F').capitalize()
    return {'month': month_name, 'spending': monthly.total_expense - monthly.invested, 'income': monthly.total_income}


def _gem(user):
    """Sygnał GEM dla osób z kontem maklerskim. Wynik jest wspólny dla domu
    i liczony z kilku lat notowań, więc trzymamy go godzinę w cache."""
    if not BrokerageAccount.objects.filter(user=user).exists():
        return None
    signal = cache.get(GEM_CACHE_KEY)
    if signal is None:
        target = build_gem_summary()['target']
        signal = target['asset'].ticker if target else ''
        cache.set(GEM_CACHE_KEY, signal, 60 * 60)
    return f'sygnał GEM: {signal}' if signal else None


def _cars(user, today):
    soon = [
        (deadline['date'], f'{car.model}: {deadline["text"]}')
        for car in Cars.objects.filter(user=user).only('model', 'insurance_until', 'inspection_until').order_by()
        for deadline in car.deadlines(today)
        if deadline['soon']
    ]
    return min(soon)[1] if soon else None


def _cooking(today):
    limit = today + timedelta(days=EAT_FIRST_DAYS)
    expiring = (
        PantryBatch.objects.filter(product__current_quantity__gt=0, quantity__gt=0)
        .values('product_id', 'product__current_quantity')
        .annotate(soon=Sum('quantity', filter=Q(expires_on__lte=limit), default=0),
                  later=Sum('quantity', filter=Q(expires_on__gt=limit), default=0))
        .filter(soon__gt=0, later__lt=F('product__current_quantity')).count()
    )
    to_buy = ShoppingListItem.objects.filter(
        shopping_list__status=ShoppingList.ACTIVE, is_purchased=False,
    ).count()
    return {'expiring': expiring, 'to_buy': to_buy} if expiring or to_buy else None


def _sport(user, today):
    monday = today - timedelta(days=today.weekday())
    days = (
        Workout.objects
        .filter(user=user, is_deleted=False, date__gte=monday, date__lte=monday + timedelta(days=6))
        .values('date').distinct().count()
    )
    goal = ActivitySettings.objects.filter(user=user).values_list('weekly_goal', flat=True).first()
    if goal is None and not days:
        return None
    if goal is None:
        goal = ActivitySettings._meta.get_field('weekly_goal').default
    return {'days': days, 'goal': goal}


def _timelog(user, today):
    data = timelog_services.day_data(user, today)
    running = next((entry for entry in reversed(data['entries']) if entry.end is None), None)
    if not running:
        running = timelog_services.active_media(user)
    waste = sum(seconds for category, seconds in data['totals'] if category.value == Category.WASTE)
    if not running and waste < 60:
        return None
    return {'running': running.category.name if running else None, 'waste': hm(waste) if waste >= 60 else None}
