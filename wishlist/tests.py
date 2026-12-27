from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from utils.undo import SESSION_KEY

from .models import Reservation, Wish


class WishlistTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model().objects
        cls.ola = users.create_user('Ola')
        cls.jan = users.create_user('Jan')
        cls.maja = users.create_user('Maja')
        cls.wish = Wish.objects.create(owner=cls.ola, title='Kurs rysunku')
        cls.board = reverse('wishlist:index')
        cls.person = reverse('wishlist:person', args=[cls.ola.pk])
        cls.add = reverse('wishlist:add')
        cls.edit = reverse('wishlist:edit', args=[cls.wish.pk])
        cls.delete = reverse('wishlist:delete', args=[cls.wish.pk])
        cls.status = reverse('wishlist:status', args=[cls.wish.pk])
        cls.reserve = reverse('wishlist:reserve', args=[cls.wish.pk])
        cls.reservations = reverse('wishlist:reservations')

    def setUp(self):
        self.client.force_login(self.ola)

    def test_login_required_and_actions_post_only(self):
        for url in (self.status, self.delete, self.reserve):
            self.assertEqual(self.client.get(url).status_code, 405)
        self.client.logout()
        for url in (self.board, self.person, self.reservations, self.add, self.edit):
            self.assertRedirects(self.client.get(url), f'{reverse("login")}?next={url}')
        for url in (self.add, self.edit, self.status, self.delete, self.reserve):
            self.assertEqual(self.client.post(url).status_code, 302)
        self.assertNotContains(self.client.get('/'), self.board)

    def test_board_person_and_archive(self):
        other = Wish.objects.create(owner=self.jan, title='Gramofon')
        old = Wish.objects.create(owner=self.ola, title='Rower', fulfilled_at=timezone.now())
        self.assertContains(self.client.get('/'), self.board)
        response = self.client.get(self.board)
        self.assertEqual(list(response.context['page']), [other, self.wish])
        self.assertContains(response, self.edit)
        self.assertNotContains(response, reverse('wishlist:edit', args=[other.pk]))
        self.assertEqual(list(self.client.get(self.person).context['page']), [self.wish])
        archive = self.client.get(self.person, {'widok': 'spelnione'})
        self.assertEqual(list(archive.context['page']), [old])
        self.assertContains(archive, 'Przywróć na listę')

    def test_pagination_keeps_archive_filter(self):
        Wish.objects.bulk_create([
            Wish(owner=self.jan, title=str(n), fulfilled_at=timezone.now()) for n in range(21)
        ])
        response = self.client.get(self.board, {'widok': 'spelnione'})
        self.assertContains(response, '?widok=spelnione&amp;page=2')
        next_page = self.client.get(self.board, {'widok': 'spelnione', 'page': 2})
        self.assertEqual(len(next_page.context['page']), 1)

    def test_add_and_edit_never_accept_another_owner_or_status(self):
        self.assertContains(self.client.get(self.add), 'Dodaj życzenie')
        response = self.client.post(self.add, {
            'title': 'Słuchawki', 'price': '129,90', 'url': 'example.org/sklep',
            'owner': self.jan.pk, 'favorite': 'on', 'fulfilled_at': '2026-01-01',
        })
        self.assertRedirects(response, self.person)
        wish = Wish.objects.get(title='Słuchawki')
        self.assertEqual(wish.owner, self.ola)
        self.assertEqual(wish.price, Decimal('129.90'))
        self.assertEqual(wish.url, 'https://example.org/sklep')
        self.assertTrue(wish.favorite)
        self.assertIsNone(wish.fulfilled_at)
        self.assertContains(self.client.get(self.edit), self.delete)
        response = self.client.post(self.edit, {
            'title': 'Warsztaty', 'owner': self.jan.pk, 'next': self.person,
        })
        self.assertRedirects(response, f'{self.person}#zyczenie-{self.wish.pk}')
        self.wish.refresh_from_db()
        self.assertEqual(self.wish.owner, self.ola)
        self.assertEqual(self.wish.title, 'Warsztaty')

    def test_invalid_input(self):
        for data, field in [
            ({'title': '  '}, 'title'),
            ({'title': 'Buty', 'price': '-2'}, 'price'),
            ({'title': 'Buty', 'url': 'javascript:alert(1)'}, 'url'),
            ({'title': 'Buty', 'url': 'ftp://example.org'}, 'url'),
        ]:
            with self.subTest(field=field):
                response = self.client.post(self.add, data)
                self.assertIn(field, response.context['form'].errors)
        self.assertEqual(Wish.objects.count(), 1)

    def test_cannot_change_another_list_even_with_direct_request(self):
        self.client.force_login(self.jan)
        self.assertNotContains(self.client.get(self.person), self.edit)
        self.assertEqual(self.client.get(self.edit).status_code, 404)
        for url in (self.edit, self.status, self.delete):
            response = self.client.post(url, {'title': 'Nowe', 'stan': 'spelnione', 'owner': self.jan.pk})
            self.assertEqual(response.status_code, 404)
        self.wish.refresh_from_db()
        self.assertEqual(self.wish.title, 'Kurs rysunku')
        self.assertIsNone(self.wish.fulfilled_at)

    def test_reservation_is_hidden_from_owner_and_exclusive(self):
        reserve = {'akcja': 'rezerwuj'}
        self.assertEqual(self.client.post(self.reserve, reserve).status_code, 404)
        self.client.force_login(self.jan)
        self.client.post(self.reserve, reserve)
        self.assertContains(self.client.get(self.reservations), 'Anuluj rezerwację')
        self.client.force_login(self.ola)
        response = self.client.get(self.board)
        self.assertNotContains(response, 'Prezent zarezerwowany')
        self.assertNotContains(response, self.reserve)
        self.assertNotContains(self.client.get(self.reservations), self.wish.title)
        self.client.force_login(self.maja)
        self.assertContains(self.client.get(self.board), 'Prezent zarezerwowany')
        self.client.post(self.reserve, reserve)
        self.assertEqual(self.client.post(self.reserve, {'akcja': 'zwolnij'}).status_code, 404)
        self.assertEqual(Reservation.objects.get().giver, self.jan)
        self.client.force_login(self.jan)
        self.client.post(self.reserve, {'akcja': 'zwolnij'})
        self.assertFalse(Reservation.objects.exists())

    def test_fulfillment_ends_reservation_and_reopening_is_possible(self):
        Reservation.objects.create(wish=self.wish, giver=self.jan)
        self.assertEqual(self.client.post(self.status, {'stan': 'inne'}).status_code, 400)
        self.client.post(self.status, {'stan': 'spelnione'})
        self.assertNotContains(self.client.get(self.board), self.wish.title)
        self.assertFalse(Reservation.objects.exists())
        self.client.force_login(self.jan)
        self.assertEqual(self.client.post(self.reserve, {'akcja': 'rezerwuj'}).status_code, 404)
        self.client.force_login(self.ola)
        self.client.post(self.status, {'stan': 'otwarte'})
        self.assertContains(self.client.get(self.board), self.wish.title)

    def test_undo_restores_reservation_and_wish(self):
        Reservation.objects.create(wish=self.wish, giver=self.jan)
        response = self.client.post(self.delete, {'next': 'https://example.org/'})
        self.assertRedirects(response, self.board)
        self.assertFalse(Wish.objects.exists())
        self.assertFalse(Reservation.objects.exists())
        token = self.client.session[SESSION_KEY][-1]['token']
        self.client.post(reverse('undo', args=[token]))
        self.assertEqual(Wish.objects.get().owner, self.ola)
        self.assertEqual(Reservation.objects.get().giver, self.jan)
