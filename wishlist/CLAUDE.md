# wishlist – tablica życzeń

Zakładka „Życzenia” pod `/zyczenia/` (namespace `wishlist`). Tablica pokazuje
zalogowanym domownikom życzenia aktywnych użytkowników od najnowszego.
Każdy ma jedną listę powiązaną z użytkownikiem, niezależną od konta finansowego.
Wspólną tablicę i listę osoby można przełączyć na spełnione życzenia.

`Wish` edytuje, oznacza jako spełnione, przywraca i usuwa tylko właściciel.
`WishForm` nie przyjmuje właściciela ani stanu. `Reservation` to osobna
rezerwacja jednego prezentu. Autor życzenia jej nie widzi, pozostałe osoby
widzą zajętość, a anulować może tylko rezerwujący. Widoki zmian blokują
wiersz życzenia w transakcji. Spełnienie kasuje rezerwację, cofnięcie
usunięcia przez `utils.undo` odtwarza ją razem z życzeniem.

Testy: `python manage.py test wishlist --settings=config.test_settings`.
