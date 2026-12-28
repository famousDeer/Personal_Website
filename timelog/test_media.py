import datetime
import json
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone

from . import media, services
from .models import Entry, Category


class MediaTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('viewer')
        self.key = media.SIGNER.sign(self.user.pk)
        self.now = timezone.now().replace(microsecond=0)
        self.data = dict(game='off', xbox='off', xbox_app='', tv='on', app='com.netflix.ninja',
                         cast='playing', cast_app='Netflix', home='home')
        cache.delete(f'timelog-media-{self.user.pk}')

    def sample(self, seconds, **changes):
        with patch('timelog.services.now', return_value=self.now + datetime.timedelta(seconds=seconds)):
            with self.captureOnCommitCallbacks(execute=True):
                response = self.client.post('/czas/api/media/', json.dumps(self.data | changes),
                                            content_type='application/json', HTTP_X_MEDIA_KEY=self.key)
        self.assertEqual(response.status_code, 200)

    def test_auth_and_shape(self):
        self.assertEqual(self.client.post('/czas/api/media/').status_code, 401)
        self.assertEqual(self.client.post('/czas/api/media/', '{}', content_type='application/json',
                                          HTTP_X_MEDIA_KEY=self.key).status_code, 400)

    def test_game_wins_and_switches(self):
        for second in (0, 30, 60):
            self.sample(second, game='on', xbox='on')
        self.sample(90)
        self.sample(120)
        for second in (150, 180):
            self.sample(second, cast_app='YouTube')
        self.assertEqual(list(Entry.objects.values_list('category__name', flat=True)), ['Granie', 'Netflix', 'YouTube'])
        self.assertEqual(Entry.objects.first().end, self.now + datetime.timedelta(seconds=60))
        self.assertFalse(Entry.objects.filter(end=None).exists())

    def test_tv_guards_and_native_apps(self):
        for changes in (dict(tv='off'), dict(home='not_home'), dict(cast='paused'), dict(cast='idle')):
            self.assertIsNone(media.activity(self.data | changes))
        for app, name in [('com.disney.disneyplus', 'Disney+'), ('com.wbd.stream', 'HBO Max'),
                          ('com.amazon.amazonvideo.livingroom', 'Prime Video'), ('com.google.android.youtube.tv', 'YouTube')]:
            self.assertEqual(media.activity(self.data | dict(app=app, cast='off', cast_app='')), name)

    def test_outage_and_manual_timer(self):
        self.sample(0)
        self.sample(120)
        self.assertFalse(Entry.objects.exists())
        category = Category.objects.create(user=self.user, name='Granie')
        manual = services.start_timer(self.user, category, at=self.now + datetime.timedelta(seconds=125))
        self.sample(150, game='on', xbox='on')
        self.sample(180, game='on', xbox='on')
        self.assertEqual(Entry.objects.get(), manual)
        self.assertIsNone(Entry.objects.get().end)

    def test_manual_edit_is_preserved(self):
        self.sample(0)
        self.sample(30)
        Entry.objects.update(source=Entry.MANUAL)
        self.sample(60)
        self.assertEqual(Entry.objects.get().end, self.now + datetime.timedelta(seconds=30))

    def test_confirmed_youtube_replaces_manual_game_and_is_visible(self):
        category = Category.objects.create(user=self.user, name='Granie', is_interruption=True)
        game = services.start_timer(self.user, category, at=self.now - datetime.timedelta(minutes=5))
        youtube = dict(cast_app='YouTube', app='com.google.android.youtube.tv', game='unavailable')
        self.sample(0, **youtube)
        self.assertEqual(services.running_entry(self.user), game)
        self.sample(30, **youtube)
        game.refresh_from_db()
        current = services.running_entry(self.user)
        self.assertEqual(current.category.name, 'YouTube')
        self.assertEqual(game.end, current.start)
        self.client.force_login(self.user)
        self.assertEqual(self.client.get('/czas/stan/?compact=1').json()['running']['name'], 'YouTube')
        self.assertContains(self.client.get('/czas/'), f'data-tl-category="{current.category_id}"')
        self.assertContains(self.client.get('/'), 'Teraz: YouTube')
        self.sample(60, **youtube)
        self.assertEqual(services.stop_timer(self.user), current)
        self.sample(90, **youtube)
        self.sample(120, **youtube)
        self.assertIsNone(services.running_entry(self.user))
        self.assertEqual(Entry.objects.count(), 2)

    def test_manual_work_is_never_replaced(self):
        work = Category.objects.create(user=self.user, name='Praca')
        timer = services.start_timer(self.user, work, at=self.now - datetime.timedelta(minutes=1))
        for second in (0, 30, 60):
            self.sample(second)
        self.assertEqual(services.running_entry(self.user), timer)
        self.assertIsNone(Entry.objects.get().end)

    def test_media_expires_without_heartbeat(self):
        self.sample(0)
        self.sample(30)
        with patch('timelog.services.now', return_value=self.now + datetime.timedelta(seconds=106)):
            self.assertIsNone(services.running_entry(self.user))
        self.assertEqual(Entry.objects.get().end, self.now + datetime.timedelta(seconds=30))
