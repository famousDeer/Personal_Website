from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models


class Wish(models.Model):
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='wishes')
    title = models.CharField('Życzenie', max_length=160)
    notes = models.TextField('Szczegóły', blank=True, max_length=1500)
    url = models.URLField('Link', blank=True, max_length=1000)
    price = models.DecimalField(
        'Orientacyjna cena (zł)', max_digits=9, decimal_places=2, blank=True, null=True,
        validators=[MinValueValidator(0)],
    )
    favorite = models.BooleanField('Bardzo mi zależy', default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    fulfilled_at = models.DateTimeField(blank=True, null=True)

    class Meta:
        db_table = 'wishlist_wishes'
        ordering = ['-created_at', '-pk']

    def __str__(self):
        return self.title


class Reservation(models.Model):
    wish = models.OneToOneField(Wish, on_delete=models.CASCADE, related_name='reservation')
    giver = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)

    class Meta:
        db_table = 'wishlist_reservations'
