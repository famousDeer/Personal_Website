import hashlib
import json
import secrets
import uuid

from django import forms
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.db import IntegrityError, transaction
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.decorators import method_decorator
from django.views import View
from django.views.decorators.csrf import csrf_exempt

from .models import ApplianceSupply, PantryProduct, PushSubscription, SentNotification, ShoppingList, ShoppingListItem
from .services.appliance_supplies import PRODUCT_NAMES, configure_supply, consume_capsule
from .services.push import notify, push_enabled

MESSAGES = {
    'washer': ('Pranie zakończone', 'Można wyjąć pranie z pralki.'),
    'dishwasher': ('Zmywanie zakończone', 'Można opróżnić zmywarkę.'),
}


class SupplyForm(forms.Form):
    product = forms.ModelChoiceField(
        queryset=PantryProduct.objects.filter(
            unit=PantryProduct.UNIT_PIECE, group=None, one_off=False, appliancesupply__isnull=True,
        ).order_by('name', 'brand'),
        required=False, label='Produkt w spiżarni', empty_label='Utwórz nowy produkt',
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    stock = forms.IntegerField(label='Pozostało sztuk', min_value=0, max_value=9999, required=False)
    pack_size = forms.IntegerField(label='Sztuk w paczce', min_value=1, max_value=9999)
    threshold = forms.IntegerField(label='Próg zakupu', min_value=0, max_value=9999, initial=10)
    enabled = forms.BooleanField(required=False, initial=True, label='Odliczaj po każdym cyklu')

    def __init__(self, supply, **kwargs):
        super().__init__(**kwargs)
        if supply:
            del self.fields['product']
            self.initial.update(pack_size=int(supply.product.quantity_per_scan),
                                threshold=int(supply.product.minimum_quantity), enabled=supply.enabled)
            self.fields['stock'].widget.attrs['placeholder'] = str(int(supply.product.current_quantity))
        for field in ('stock', 'pack_size', 'threshold'):
            self.fields[field].widget.attrs.update({'class': 'form-control', 'inputmode': 'numeric'})
        self.fields['enabled'].widget.attrs['class'] = 'form-check-input'


class ApplianceSuppliesView(LoginRequiredMixin, View):
    def get(self, request):
        return self.page(request)

    def post(self, request):
        appliance = request.POST.get('appliance')
        if appliance not in PRODUCT_NAMES:
            return JsonResponse({'error': 'invalid_appliance'}, status=400)
        return self.page(request, appliance)

    def page(self, request, submitted=None):
        supplies = {s.pk: s for s in ApplianceSupply.objects.select_related('product')}
        cards = []
        for key, title in ApplianceSupply.DEVICES:
            supply = supplies.get(key)
            form = SupplyForm(supply, data=request.POST if key == submitted else None, auto_id=f'{key}-%s')
            if form.is_bound and form.is_valid():
                try:
                    configure_supply(key, request.user, **form.cleaned_data)
                except ValueError as exc:
                    form.add_error(None, str(exc))
                except IntegrityError:
                    form.add_error(None, 'Produkt już istnieje lub jest przypisany. Odśwież i wybierz go z listy.')
                else:
                    messages.success(request, f'{title}: zapisano ustawienia kapsułek.')
                    return redirect('cooking:appliance-supplies')
            cards.append({
                'key': key, 'title': title, 'name': PRODUCT_NAMES[key], 'supply': supply,
                'form': form, 'operation_id': uuid.uuid4(),
            })
        return render(request, 'cooking/appliance_supplies.html', {
            'cards': cards, 'connected': bool(settings.HOME_ASSISTANT_APPLIANCE_TOKEN),
            'push_ready': push_enabled() and PushSubscription.objects.filter(user__is_active=True).exists(),
        })


@method_decorator(csrf_exempt, name='dispatch')
class ApplianceFinishedView(View):
    def post(self, request, appliance):
        token = settings.HOME_ASSISTANT_APPLIANCE_TOKEN
        if not token or appliance not in MESSAGES:
            return JsonResponse({'error': 'not_found'}, status=404)

        header = request.headers.get('Authorization', '').encode('utf-8')
        if not secrets.compare_digest(header, f'Bearer {token}'.encode('utf-8')):
            return JsonResponse({'error': 'unauthorized'}, status=401)

        if request.content_type != 'application/json':
            return JsonResponse({'error': 'expected_json'}, status=415)
        raw = request.read(257)
        if len(raw) > 256:
            return JsonResponse({'error': 'body_too_large'}, status=413)
        try:
            data = json.loads(raw)
        except (ValueError, RecursionError):
            return JsonResponse({'error': 'invalid_json'}, status=400)
        cycle_id = data.get('cycle_id') if isinstance(data, dict) else None
        if type(cycle_id) is not int or not 0 < cycle_id < 2**63:
            return JsonResponse({'error': 'invalid_cycle'}, status=400)

        title, body = MESSAGES[appliance]
        kind = f'appliance-{appliance}'
        fingerprint = hashlib.sha256(str(cycle_id).encode()).hexdigest()
        if SentNotification.objects.filter(kind=kind, fingerprint=fingerprint).exists():
            return JsonResponse({'status': 'already_sent'})

        # Zapis stanu kończy się przed wywołaniem Web Push. Awaria telefonu
        # nie cofa cyklu i nie trzyma blokady produktu przez czas wysyłki.
        alert = consume_capsule(appliance, cycle_id)
        badge = None
        if alert:
            body = f'{body} {alert}'
            badge = ShoppingListItem.objects.filter(
                shopping_list__status=ShoppingList.ACTIVE, is_purchased=False,
            ).count()
        with transaction.atomic():
            receipt, created = SentNotification.objects.get_or_create(kind=kind, fingerprint=fingerprint)
            if not created:
                return JsonResponse({'status': 'already_sent'})

            sent = notify(
                kind=kind, title=title, body=body, tag=f'{kind}-{cycle_id}',
                url=reverse('cooking:shopping-app' if alert else 'index'), app_badge=badge,
                subscriptions=PushSubscription.objects.filter(user__is_active=True),
            )
            if not sent:
                # HA ponowi zgłoszenie. Zachowujemy zmiany w nieaktualnych subskrypcjach.
                receipt.delete()
                return JsonResponse({'error': 'push_unavailable'}, status=503)

        return JsonResponse({'status': 'sent', 'devices': sent})
