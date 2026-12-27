from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.mixins import LoginRequiredMixin
from django.http import HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.decorators import method_decorator
from django.views import View
from django.views.decorators.cache import never_cache

from .models import ActivitySettings


def sport_owner(request, owner_id):
    if owner_id is None:
        return request.user
    return get_object_or_404(get_user_model(), pk=owner_id, is_active=True)


def can_edit(user, owner):
    return user == owner or ActivitySettings.objects.filter(user=owner, editors=user).exists()


@method_decorator(never_cache, name='dispatch')
class MembersView(LoginRequiredMixin, View):
    def get(self, request):
        others = get_user_model().objects.filter(is_active=True).exclude(pk=request.user.pk).order_by('username')
        return render(request, 'sport/members.html', {
            'members': others,
            'editors': set(ActivitySettings.for_user(request.user).editors.values_list('pk', flat=True)),
            'editable': set(request.user.editable_sport_profiles.values_list('user_id', flat=True)),
        })

    def post(self, request):
        action = request.POST.get('action')
        member_id = request.POST.get('member', '')
        if action not in ('allow', 'revoke') or not member_id.isdecimal():
            return HttpResponseBadRequest()
        member = get_object_or_404(get_user_model().objects.exclude(pk=request.user.pk),
                                   pk=member_id, is_active=True)
        editors = ActivitySettings.for_user(request.user).editors
        if action == 'allow':
            editors.add(member)
            messages.success(request, f'{member} może teraz edytować Twoje dane sportowe.')
        else:
            editors.remove(member)
            messages.success(request, f'{member} ma teraz tylko podgląd Twoich danych sportowych.')
        return redirect('sport:members')
