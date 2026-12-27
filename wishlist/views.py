from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Q
from django.http import HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views import View

from utils.navigation import redirect_back, safe_next
from utils.undo import delete_with_undo

from .forms import WishForm
from .models import Reservation, Wish


class WishBoardView(LoginRequiredMixin, View):
    def get(self, request, owner_id=None, reserved=False):
        people = get_user_model().objects.filter(is_active=True)
        owner = get_object_or_404(people, pk=owner_id) if owner_id is not None else None
        fulfilled = not reserved and request.GET.get('widok') == 'spelnione'
        wishes = Wish.objects.select_related('owner', 'reservation').filter(
            owner__is_active=True, fulfilled_at__isnull=not fulfilled,
        )
        if owner:
            wishes = wishes.filter(owner=owner)
        if reserved:
            wishes = wishes.filter(reservation__giver=request.user)
        if fulfilled:
            wishes = wishes.order_by('-fulfilled_at', '-pk')
        return render(request, 'wishlist/board.html', {
            'page': Paginator(wishes, 20).get_page(request.GET.get('page')),
            'owner': owner,
            'reserved': reserved,
            'fulfilled': fulfilled,
            'people': people.exclude(pk=request.user.pk).annotate(
                open_count=Count('wishes', filter=Q(wishes__fulfilled_at__isnull=True)),
            ).order_by('username'),
        })


class WishEditView(LoginRequiredMixin, View):
    def get(self, request, pk=None):
        wish = get_object_or_404(Wish, pk=pk, owner=request.user) if pk is not None else None
        return self.render_form(request, WishForm(instance=wish))

    @transaction.atomic
    def post(self, request, pk=None):
        wish = None
        if pk is not None:
            wish = get_object_or_404(Wish.objects.select_for_update(), pk=pk, owner=request.user)
        form = WishForm(request.POST, instance=wish)
        if not form.is_valid():
            return self.render_form(request, form)
        form.instance.owner = request.user
        saved = form.save()
        if wish:
            messages.success(request, 'Zapisano zmiany.')
            return redirect_back(request, 'wishlist:index', anchor=f'zyczenie-{saved.pk}')
        messages.success(request, 'Dodano życzenie do Twojej listy.')
        return redirect('wishlist:person', owner_id=request.user.pk)

    def render_form(self, request, form):
        return render(request, 'wishlist/form.html', {
            'form': form, 'back': safe_next(request, 'wishlist:index'),
        })


class WishStatusView(LoginRequiredMixin, View):
    @transaction.atomic
    def post(self, request, pk):
        wish = get_object_or_404(Wish.objects.select_for_update(), pk=pk, owner=request.user)
        state = request.POST.get('stan')
        if state not in ('spelnione', 'otwarte'):
            return HttpResponseBadRequest('Nieprawidłowy stan życzenia.')
        fulfilled = state == 'spelnione'
        if fulfilled != bool(wish.fulfilled_at):
            wish.fulfilled_at = timezone.now() if fulfilled else None
            wish.save(update_fields=['fulfilled_at'])
            if fulfilled:
                Reservation.objects.filter(wish=wish).delete()
        messages.success(request, 'Przeniesiono do spełnionych.' if fulfilled else 'Przywrócono na listę.')
        return redirect_back(request, 'wishlist:index')


class WishDeleteView(LoginRequiredMixin, View):
    @transaction.atomic
    def post(self, request, pk):
        wish = get_object_or_404(Wish.objects.select_for_update(), pk=pk, owner=request.user)
        delete_with_undo(request, wish, 'Usunięto życzenie.')
        return redirect_back(request, 'wishlist:index')


class ReservationView(LoginRequiredMixin, View):
    @transaction.atomic
    def post(self, request, pk):
        # Ten sam wiersz blokujemy przy spełnianiu i usuwaniu życzenia.
        wish = get_object_or_404(
            Wish.objects.select_for_update().exclude(owner=request.user),
            pk=pk, owner__is_active=True, fulfilled_at__isnull=True,
        )
        action = request.POST.get('akcja')
        if action == 'rezerwuj':
            reservation, _ = Reservation.objects.get_or_create(wish=wish, defaults={'giver': request.user})
            if reservation.giver_id == request.user.pk:
                messages.success(request, 'Prezent zarezerwowany. Autor życzenia tego nie widzi.')
            else:
                messages.info(request, 'Ktoś już zarezerwował ten prezent.')
        elif action == 'zwolnij':
            reservation = get_object_or_404(Reservation, wish=wish, giver=request.user)
            reservation.delete()
            messages.success(request, 'Anulowano rezerwację.')
        else:
            return HttpResponseBadRequest('Nieprawidłowa akcja rezerwacji.')
        return redirect_back(request, 'wishlist:index', anchor=f'zyczenie-{pk}')
