# Home Assistant

## Kafelek na stronie głównej

Ustaw w konfiguracji strony `HOME_ASSISTANT_URL` na adres panelu otwierany
w przeglądarce, np. `https://ha.example.org/dashboard/dom`. Użyj adresu bez
hasła i tokenu. Po ponownym utworzeniu kontenera `web` link zobaczą wszyscy
zalogowani domownicy. Panel otwiera się w tej samej karcie i wymaga własnej
sesji Home Assistanta. Pusta wartość ukrywa kafelek.

## Pralka i zmywarka w Home Assistant

Gniazdka Meross MSS315 dostarczają pomiar mocy. Home Assistant co minutę odczytuje
czujniki i wykrywa cykle. Po ich zakończeniu domowa strona wysyła Web Push na
urządzenia domowników z aktywnymi kontami i włączonymi powiadomieniami aplikacji zakupów.

## Gniazdka

1. Jeśli na Pi działa już inny system z Dockerem, zainstaluj obok strony
   [Home Assistant Container](https://www.home-assistant.io/installation/raspberrypi/#install-home-assistant-container).
   W przypadku tego wariantu odczyt mocy z MSS315 można skonfigurować przez
   [Meross LAN](https://github.com/krahabb/meross_lan). Dodaj integrację w HA
   i połącz ją z gniazdkami. Obecne parowanie w Apple Dom może zostać.
2. Jeśli masz już Home Assistant OS z obsługą Matter, możesz zamiast tego
   [udostępnić akcesoria w Matter](https://www.home-assistant.io/integrations/matter/#adding-a-matter-device-to-home-assistant).
   W ustawieniach danego gniazdka w Apple Dom wybierz „Włącz tryb parowania”.
   Dodaj gniazdko w HA jako urządzenie Matter już używane w innej aplikacji.
3. W narzędziach deweloperskich HA sprawdź, czy masz **dwie encje mocy** i czy
   ich wartości zmieniają się w trakcie pracy. Szukaj pomiaru w W lub kW.
   Jeżeli po Matter widać tylko przełącznik, użyj Meross LAN, który obsługuje MSS315.

## Połączenie ze stroną

1. Wygeneruj dedykowany klucz poleceniem `openssl rand -hex 32`. Zapisz go
   w produkcyjnym `.env` strony jako `HOME_ASSISTANT_APPLIANCE_TOKEN` i przy
   wdrożeniu odtwórz kontener `web`, aby wczytał zmienną.
2. Skopiuj [appliance_cycle.yaml](appliance_cycle.yaml) do katalogu konfiguracji HA
   jako `blueprints/automation/website-finance/appliance_cycle.yaml`.
   Skopiuj [website_finance.yaml](website_finance.yaml) do `packages/website_finance.yaml`.
3. Jeśli nie masz jeszcze [pakietów](https://www.home-assistant.io/docs/configuration/packages/),
   dodaj do istniejącego klucza `homeassistant` w `configuration.yaml`:

   ```yaml
   homeassistant:
     packages: !include_dir_named packages
   ```

4. Dopisz do `secrets.yaml` Home Assistant poniższe wartości, zastępując adres
   strony, klucz i nazwy encji. Zostaw `{{ appliance }}` w adresie:

   ```yaml
   website_finance_appliance_url: "https://ADRES-STRONY/cooking/api/appliances/{{ appliance }}/finished/"
   website_finance_appliance_authorization: "Bearer TU_WKLEJ_KLUCZ"
   website_finance_washer_power: sensor.pralka_power
   website_finance_dishwasher_power: sensor.zmywarka_power
   ```

5. Użyj adresu HTTPS z certyfikatem zaufanym w **Home Assistant**. Przy lokalnym
   certyfikacie Caddy pobierz plik CA z `https://ADRES-STRONY/certyfikat`
   zgodnie z [instrukcją strony](../../README.md#https-and-the-camera-in-the-pantry-scanner). Dla HA
   Container dołącz certyfikat Caddy do kopii publicznego pakietu CA HA
   (jego ścieżkę w kontenerze podaje `python -m certifi`). Zapisz połączony
   plik PEM w katalogu konfiguracji HA. W kontenerze HA ustaw
   `REQUESTS_CA_BUNDLE=/config/website-finance-ca.pem`, wskazując ten plik.
6. Sprawdź konfigurację HA i uruchom go ponownie. W narzędziach deweloperskich
   możesz wywołać `rest_command.website_finance_appliance_finished` z danymi
   `appliance: washer` i `cycle_id: 1`, żeby wysłać próbne powiadomienie do
   domowników. Odpowiedź 200 oznacza wysyłkę na co najmniej jedno urządzenie
   lub wcześniej obsłużony identyfikator. Status 503 oznacza, że żaden telefon
   nie przyjął powiadomienia albo wysyłka Web Push jest wyłączona.

## Kapsułki w spiżarni

W **Spiżarnia → Więcej → Kapsułki i urządzenia** ustaw osobno pralkę i zmywarkę.
Podaj liczbę pozostałych sztuk, wielkość paczki i próg zakupu (domyślnie 10).
Możesz też wskazać istniejący produkt w sztukach bez grupy marek.
Pozostawienie pustego stanu przy edycji zachowuje bieżący zapas.

Każdy zakończony cykl zużywa jedną sztukę. Gdy stan osiągnie próg lub jest
niższy, powiadomienie o końcu cyklu zawiera stan kapsułek i otwiera zakupy.
Jedna paczka trafia na aktywną listę „Zakupy” (w razie potrzeby powstaje nowa).
Nie dublujemy nieodhaczonej pozycji z aktywnej listy. Kolejny alert pojawi się
po uzupełnieniu powyżej progu i ponownym spadku. Przy innym rozmiarze paczki
zmień ilość na liście **przed odhaczeniem** albo wpisz ją w panelu i użyj
„Dodaj paczkę” — nie wykonuj obu czynności dla tego samego zakupu.

Nie zmieniaj formatu `cycle_id`: to rosnący czas rozpoczęcia z dostarczonego
blueprintu. Ponowienie po błędzie push nie zużywa kolejnej sztuki.
Przed próbnym wywołaniem z HA wyłącz odliczanie w panelu urządzenia;
nie używaj przyszłych dat jako identyfikatorów testowych.

## Strojenie cyklu

Domyślne progi to 20 W startu i 3 W spoczynku. Rozpoczęcie wymaga dwóch
kolejnych odczytów co najmniej na poziomie progu startu. Powiadomienie wymaga 7 minut niskiego
poboru dla pralki lub 15 minut dla zmywarki. Po pierwszym pełnym cyklu można
zmienić `start_watts`, `idle_watts` i `idle_minutes` osobno dla obu automatów
w `website_finance.yaml`. Jeżeli moc spada nisko podczas suszenia, ustaw dłuższy
czas niż ta przerwa. Wykrycie końca jest możliwe wtedy, gdy pobór po zakończeniu
różni się od poboru w trakcie dłuższych przerw w cyklu.

Brak pomiaru i przerwa w odczytach przerywają odliczanie spoczynku. Po nieudanej
wysyłce HA próbuje ponownie w kolejnych minutach, gdy urządzenie pozostaje
w spoczynku. Strona rozpoznaje ponowione zgłoszenie tego samego cyklu osobno dla
pralki i zmywarki. Automatyzacja wyłącznie odczytuje czujniki mocy i zgłasza
zakończenie cyklu.

## Czas gry i oglądania

Pakiet `timelog_media.yaml` działa na Pi z siecią hosta HA i Django pod
`127.0.0.1:8000`. Wymaga tego adresu w ALLOWED_HOSTS oraz wspólnego cache
workerów Django. Skopiuj pakiet do `/config/packages/` i dopasuj identyfikatory
profilu Xbox, konsoli, Android TV, Cast i osoby. Obok configuration.yaml zapisz
w `timelog_media_key.txt` (prawa 600) sam wynik `SIGNER.sign(user.pk)` dla
docelowego użytkownika z `timelog.media` w produkcyjnym Django. Nie używaj
klucza Skrótów. Po sprawdzeniu konfiguracji uruchom ponownie HA.

Co 30 sekund HA wysyła stan profilu i odtwarzaczy. Gra ma pierwszeństwo.
Telewizja wymaga obecności w domu i włączonego TV. Cast rozpoznaje odtwarzanie,
a przy braku aktywnej sesji Cast rozpoznana aplikacja natywna pozwala jedynie
oszacować czas (w tym przeglądanie katalogu). Pauza i brak danych przerywają naliczanie. Dwa zgodne odczyty gry lub
odtwarzania Cast mogą przełączyć ręczny stoper innej kategorii multimediów.
Pozostałe czynności zachowują pierwszeństwo. Widok stopera aktualizuje się
co 20 s. Stop wstrzymuje automatyczną sesję do zmiany sygnału.
Wyłącz automatyzację „Czas – Xbox i telewizor”, aby wstrzymać wysyłanie.
