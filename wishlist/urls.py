from django.urls import path

from .views import ReservationView, WishBoardView, WishDeleteView, WishEditView, WishStatusView

app_name = 'wishlist'

urlpatterns = [
    path('', WishBoardView.as_view(), name='index'),
    path('osoba/<int:owner_id>/', WishBoardView.as_view(), name='person'),
    path('rezerwacje/', WishBoardView.as_view(), {'reserved': True}, name='reservations'),
    path('dodaj/', WishEditView.as_view(), name='add'),
    path('<int:pk>/edytuj/', WishEditView.as_view(), name='edit'),
    path('<int:pk>/stan/', WishStatusView.as_view(), name='status'),
    path('<int:pk>/usun/', WishDeleteView.as_view(), name='delete'),
    path('<int:pk>/rezerwacja/', ReservationView.as_view(), name='reserve'),
]
