from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from habits.models import ActivitySettings, BodyMeasurement, DailyHealth, Workout, WorkoutRoute
from habits.tests.test_activity import workout_payload
from utils.undo import SESSION_KEY


class SportSharingTests(TestCase):
    def setUp(self):
        self.owner = get_user_model().objects.create_user('owner')
        self.viewer = get_user_model().objects.create_user('viewer')
        self.other = get_user_model().objects.create_user('other')
        self.client.force_login(self.viewer)
        self.owner_client = Client()
        self.owner_client.force_login(self.owner)
        self.members = reverse('sport:members')
        self.today = timezone.localdate()
        self.row = BodyMeasurement.objects.create(user=self.owner, day=self.today, weight=81)
        self.measurements = self.url('measurements')
        self.edit = self.url('measurement-edit', self.row.pk)

    def url(self, name, *args):
        return reverse('sport:member-' + name, args=[self.owner.pk, *args])

    def grant(self, action='allow'):
        response = self.owner_client.post(self.members, {'member': self.viewer.pk, 'action': action})
        self.assertRedirects(response, self.members)

    def sync(self, *ops, actor=None):
        return self.client.post(self.url('sync'), {'user_id': actor or self.viewer.pk, 'ops': ops},
                                content_type='application/json')

    def test_view_includes_only_selected_profile_without_connections(self):
        workout = Workout.objects.create(user=self.owner, date=self.today, kind='run')
        WorkoutRoute.objects.create(workout=workout, points=[[50, 20]])
        Workout.objects.create(user=self.viewer, date=self.today, kind='gym')
        DailyHealth.objects.create(user=self.owner, date=self.today, steps=5000)
        ActivitySettings.objects.create(user=self.owner, hevy_api_key='secret', garmin_error='private')
        response = self.client.get(reverse('sport:member', args=[self.owner.pk]))
        self.assertContains(response, 'Tylko podgląd')
        self.assertContains(response, 'data-act-goal disabled')
        self.assertContains(response, 'member-config')
        self.assertNotContains(response, 'id="activity-config"')
        self.assertEqual(response['Cache-Control'], 'no-store')
        response = self.client.get(self.url('snapshot'))
        self.assertNotContains(response, 'secret')
        self.assertNotContains(response, 'private')
        data = response.json()
        self.assertFalse(data['can_edit'])
        self.assertEqual(data['user_id'], self.viewer.pk)
        self.assertEqual([w['uid'] for w in data['snapshot']['workouts']], [workout.uid])
        self.assertEqual(data['snapshot']['health'][0]['steps'], 5000)
        self.assertEqual(self.client.get(self.url('route', workout.uid)).json()['points'], [[50, 20]])
        response = self.client.get(self.measurements)
        self.assertContains(response, '81 kg')
        self.assertNotContains(response, 'Zapisz pomiar')
        self.assertNotContains(response, 'Edytuj')
        self.assertEqual(self.client.post(self.measurements, {}).status_code, 403)
        self.assertEqual(self.client.post(self.edit, {'delete': ''}).status_code, 403)
        self.assertEqual(self.sync({'type': 'goal', 'value': 4}).status_code, 403)

    def test_grant_is_directional_and_revocable(self):
        self.grant()
        self.assertContains(self.client.get(self.members), 'Możesz edytować ten profil')
        self.assertFalse(self.owner_client.get(reverse('sport:member-snapshot', args=[self.viewer.pk])).json()['can_edit'])
        self.assertEqual(self.sync(actor=self.owner.pk).status_code, 409)
        response = self.sync({'type': 'goal', 'value': 5}, {'type': 'save', 'workout': workout_payload()})
        self.assertTrue(all(result['ok'] for result in response.json()['results']))
        self.assertEqual(Workout.objects.get().user, self.owner)
        self.assertEqual(ActivitySettings.objects.get(user=self.owner).weekly_goal, 5)
        self.assertEqual(self.client.post(reverse('sport:member-sync', args=[self.other.pk]), {},
                                          content_type='application/json').status_code, 403)
        self.grant('revoke')
        self.assertEqual(self.sync({'type': 'delete', 'uid': Workout.objects.get().uid}).status_code, 403)
        self.assertTrue(Workout.objects.exists())

    def test_measurement_edit_and_undo_require_current_permission(self):
        self.grant()
        self.assertContains(self.client.get(self.measurements), self.edit)
        self.assertRedirects(self.client.post(self.edit, {'day': self.today, 'weight': 80}), self.measurements)
        self.row.refresh_from_db()
        self.assertEqual(self.row.weight, 80)
        self.assertRedirects(self.client.post(self.edit, {'delete': ''}), self.measurements)
        token = self.client.session[SESSION_KEY][-1]['token']
        self.grant('revoke')
        self.assertEqual(self.client.post(reverse('undo', args=[token])).status_code, 403)
        self.assertFalse(BodyMeasurement.objects.exists())

    def test_only_logged_in_active_profiles(self):
        self.owner.is_active = False
        self.owner.save()
        self.assertEqual(self.client.get(self.measurements).status_code, 404)
        self.assertEqual(self.client.get(self.url('snapshot')).status_code, 404)
        self.client.logout()
        self.assertEqual(self.client.get(self.members).status_code, 302)
        self.assertEqual(self.client.get(self.url('snapshot')).status_code, 401)
