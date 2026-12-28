from django.conf import settings
from django.shortcuts import render
from django.views.decorators.csrf import requires_csrf_token

from config.home import home_summary


@requires_csrf_token
def csrf_failure(request, reason=''):
    return render(
        request,
        '403_csrf.html',
        {'reason': reason},
        status=403,
    )


def home(request):
    context = {}
    if request.user.is_authenticated:
        context['summary'] = home_summary(request)
        if settings.HOME_ASSISTANT_URL.startswith(('http://', 'https://')):
            context['home_assistant_url'] = settings.HOME_ASSISTANT_URL
    return render(request, 'home.html', context)
