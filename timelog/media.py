"""Próbki z Home Assistanta. Zapisujemy tylko potwierdzony czas, bez otwartego stopera."""
import datetime
import json

from django.contrib.auth import get_user_model
from django.core import signing
from django.core.cache import cache
from django.db import transaction
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from . import services
from .models import Category, Entry

SIGNER = signing.Signer(salt='timelog.ha.media.v1')
FIELDS = ('game', 'xbox', 'tv', 'app', 'cast', 'cast_app', 'home', 'xbox_app')
SERVICES = (
    ('YouTube Music', ('youtubemusic', 'youtubetvmusic')),
    ('YouTube', ('youtube', 'smarttube')),
    ('Netflix', ('netflix',)),
    ('Disney+', ('disneyplus', 'disney+', 'disney plus')),
    ('HBO Max', ('hbomax', 'hbo max', 'wbd.stream', 'hbo.hbonow', 'max')),
    ('Prime Video', ('primevideo', 'prime video', 'amazonvideo', 'amazon.avod', 'amazon.firebat')),
    ('Apple TV+', ('apple tv', 'appletv', 'apple.atve')),
    ('SkyShowtime', ('skyshowtime',)),
    ('CANAL+', ('canal+', 'canalplus', 'mycanal')),
    ('Player', ('pl.tvn.player', 'player.pl', 'player')),
    ('Polsat Box Go', ('polsatboxgo', 'polsat box go', 'ipla')),
    ('TVP VOD', ('tvp.vod', 'tvp vod', 'vod.tvp', 'tvpvod')),
    ('Twitch', ('twitch',)),
)


MEDIA_NAMES = {'Granie', 'TV – inne', *(name for name, _ in SERVICES)}


def provider(app):
    app = app.strip().lower()
    for name, aliases in SERVICES:
        if any(app == alias or (alias not in ('max', 'player') and alias in app) for alias in aliases):
            return name
    return None


def activity(data):
    if data['game'] == 'on' and data['xbox'] != 'off':
        return 'Granie'
    if data['home'] != 'home' or data['tv'] != 'on':
        return None
    if data['cast'] == 'playing':
        return provider(data['cast_app']) or provider(data['app']) or 'TV – inne'
    if data['cast'] in ('paused', 'unknown', 'unavailable', 'buffering'):
        return None
    # Niektóre aplikacje natywne nie udostępniają stanu odtwarzania przez Cast.
    app = provider(data['app'])
    if app and data['cast'] in ('off', 'idle') and not provider(data['cast_app']):
        return app
    return None


@transaction.atomic
def record(user_id, data):
    user = get_user_model().objects.select_for_update().get(pk=user_id, is_active=True)
    now = services.now()
    key = f'timelog-media-{user.pk}'
    previous = cache.get(key)
    name = activity(data)
    running = Entry.objects.filter(user=user, end__isnull=True).select_related('category').first()
    if running and (running.source != Entry.TIMER or running.category.name not in MEDIA_NAMES
                    or running.category.name == name or (name != 'Granie' and data['cast'] != 'playing')):
        name = None
    if previous and name and previous.get('blocked') == name:
        cache.set(key, {'at': now, 'name': None, 'blocked': name, 'data': data}, 100)
        return
    sample = {'at': now, 'name': name, 'data': data}

    def save():
        cache.set(key, sample, 100)

    transaction.on_commit(save)
    if not name or not previous or previous['name'] != name:
        return
    start = previous['at']
    if not datetime.timedelta(0) < now - start <= datetime.timedelta(seconds=75):
        return
    if running and (running.start >= start or previous.get('id')):
        return
    # Nawet krótki ręczny wpis między próbkami rozdziela sesje.
    if Entry.objects.filter(user=user, start__lt=now, end__gt=start).exists():
        return
    if previous.get('id'):
        updated = Entry.objects.filter(
            user=user, pk=previous['id'], end=start, source=Entry.TIMER,
            external_id__startswith='ha:', category__name=name, category__is_archived=False,
        ).update(end=now)
        if updated:
            sample['id'] = previous['id']
        else:
            sample['name'] = None
        return
    category, _ = Category.objects.get_or_create(
        user=user, name=name, defaults={
            'icon': 'bi-controller' if name == 'Granie' else 'bi-tv',
            'color': 8, 'value': Category.WASTE, 'position': 100,
        })
    if category.is_archived:
        return
    if running:
        running.end = start
        running.save(update_fields=['end'])
    entry = Entry.objects.create(
        user=user, category=category, start=start, end=now, source=Entry.TIMER,
        external_id=f'ha:{int(start.timestamp())}', note='Home Assistant · ' + (
            'Xbox' if name == 'Granie' else 'TCL' if data['cast'] == 'playing' else 'TCL (aktywna aplikacja)'))
    sample['id'] = entry.pk


@csrf_exempt
@require_POST
def media_sample(request):
    try:
        user_id = int(SIGNER.unsign(request.headers.get('X-Media-Key', '')))
    except (signing.BadSignature, ValueError):
        return JsonResponse({'ok': False}, status=401)
    try:
        data = json.loads(request.body)
    except ValueError:
        data = None
    if not isinstance(data, dict) or not all(isinstance(data.get(k), str) and len(data[k]) <= 200 for k in FIELDS):
        return JsonResponse({'ok': False}, status=400)
    try:
        record(user_id, {k: data[k] for k in FIELDS})
    except get_user_model().DoesNotExist:
        return JsonResponse({'ok': False}, status=401)
    return JsonResponse({'ok': True})
