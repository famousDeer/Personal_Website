from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from habits.models import BodyMeasurement


class MeasurementTests(TestCase):
    url = reverse('sport:measurements')

    def setUp(self):
        self.user = get_user_model().objects.create_user(username='tester')
        self.client.force_login(self.user)
        self.today = timezone.localdate()

    def test_login_and_private_history(self):
        other = get_user_model().objects.create_user(username='other')
        row = BodyMeasurement.objects.create(user=other, day=self.today, weight=85)
        edit = reverse('sport:measurement-edit', args=[row.pk])
        response = self.client.get(self.url)
        self.assertEqual(response.context['history'], [])
        self.assertFalse(any(response.context['series'].values()))
        self.assertIn('no-store', response['Cache-Control'])
        self.assertEqual(self.client.get(edit).status_code, 404)
        for data in ({'day': self.today, 'weight': 80}, {'delete': ''}):
            self.assertEqual(self.client.post(edit, data).status_code, 404)
        row.refresh_from_db()
        self.assertEqual(row.weight, 85)
        self.client.logout()
        self.assertEqual(self.client.get(self.url).status_code, 302)
        self.assertEqual(self.client.post(self.url, {'day': self.today, 'weight': 70}).status_code, 302)

    def test_partial_measurements_and_independent_changes(self):
        start = self.today - timedelta(days=10)
        middle = self.today - timedelta(days=6)
        for data in [
            {'day': self.today, 'weight': '76,25'},
            {'day': start, 'weight': '78.5', 'waist': '88'},
            {'day': middle, 'waist': '86,5', 'left_calf': '34'},
        ]:
            self.assertRedirects(self.client.post(self.url, data), self.url)
        response = self.client.get(self.url, {'metric': 'waist'})
        self.assertContains(response, 'data-measure-chart')
        self.assertEqual(response.context['series']['waist'], [
            {'day': start.isoformat(), 'value': 88}, {'day': middle.isoformat(), 'value': 86.5},
        ])
        self.assertEqual(response.context['series']['weight'], [
            {'day': start.isoformat(), 'value': 78.5}, {'day': self.today.isoformat(), 'value': 76.25},
        ])
        self.assertEqual(response.context['series']['right_calf'], [])
        self.assertContains(response, 'data-metric="waist"')
        self.assertContains(response, 'sport/js/measurements.js')
        metrics = response.context['metrics']
        self.assertEqual(metrics['weight']['change'], Decimal('-2.25'))
        self.assertEqual(metrics['waist']['change'], Decimal('-1.5'))
        self.assertEqual(metrics['waist']['day'], middle)
        self.assertIsNone(metrics['left_calf']['change'])
        self.assertIsNone(metrics['right_calf']['latest'])

    def test_all_circumferences_edit_and_delete(self):
        names = ('left_biceps', 'right_biceps', 'chest', 'waist', 'hips',
                 'left_thigh', 'right_thigh', 'left_calf', 'right_calf')
        values = {name: 30 + index for index, name in enumerate(names)}
        self.assertRedirects(self.client.post(self.url, {'day': self.today, **values}), self.url)
        row = BodyMeasurement.objects.get()
        for name, value in values.items():
            self.assertEqual(getattr(row, name), value)
        edit = reverse('sport:measurement-edit', args=[row.pk])
        self.assertContains(self.client.get(edit), self.today.isoformat())
        self.assertRedirects(self.client.post(edit, {'day': self.today, 'weight': 78}), self.url)
        row.refresh_from_db()
        self.assertEqual(row.weight, 78)
        self.assertIsNone(row.chest)
        self.assertRedirects(self.client.post(edit, {'delete': ''}), self.url)
        self.assertFalse(BodyMeasurement.objects.exists())

    def test_invalid_or_duplicate_day(self):
        for data in ({}, {'weight': '-1'}, {'hips': '0'}, {'chest': 'abc'},
                     {'day': self.today + timedelta(days=1), 'weight': 76}):
            response = self.client.post(self.url, {'day': self.today, **data})
            self.assertTrue(response.context['form'].errors)
        self.assertFalse(BodyMeasurement.objects.exists())
        BodyMeasurement.objects.create(user=self.user, day=self.today, weight=70)
        response = self.client.post(self.url, {'day': self.today, 'waist': 85})
        self.assertContains(response, 'Masz już wpis')
        self.assertEqual(BodyMeasurement.objects.get().weight, 70)
