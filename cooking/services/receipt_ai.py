"""Odczyt zdjęcia paragonu przez Claude API (model Haiku).

Od 18.10.2026 to domyślny odczyt zdjęć (receipts.process_receipt); Tesseract
na Pi zostaje awaryjnie, gdy API nie odpowiada. Przycisk „Odczytaj przez AI”
pojawia się, gdy paragon odczytano awaryjnie. Model przepisuje paragon w stałym układzie, który
rozumie zwykły parser (receipt_parser.py), więc słownik domu, rabaty
i kontrola sumy działają tak samo jak przy odczycie lokalnym.

Klucz API w .env (ANTHROPIC_API_KEY); subskrypcja Claude go nie obejmuje -
API rozlicza się osobno w Claude Console. Koszt jednego paragonu na Haiku
to ułamek grosza (szacunek z cennika, 18.10.2026).
"""
from __future__ import annotations

import base64
import io
import json
import logging
import urllib.error
import urllib.request

from django.conf import settings
from PIL import Image, ImageOps

from .receipt_parser import parse_receipt

logger = logging.getLogger(__name__)

API_URL = 'https://api.anthropic.com/v1/messages'
API_VERSION = '2023-06-01'
HAIKU_MODEL = 'claude-haiku-5-5'
SONNET_MODEL = 'claude-sonnet-5-5'
MAX_LONG_EDGE = 2576
TILE_OVERLAP = 96
MAX_TILES_PER_PHOTO = 5       # maks. 4 zdjęcia = 20 obrazów w zapytaniu
MAX_OUTPUT_TOKENS = 6000
RETRY_OUTPUT_TOKENS = 10000

PROMPT = """Przepisz ten polski paragon fiskalny (jedno lub kilka zdjęć tego samego paragonu) dokładnie w poniższym układzie. Nie dodawaj komentarzy ani formatowania Markdown.

<nazwa sklepu, np. Lidl, Biedronka, Aldek>
NIP <10 cyfr, jeśli widać>
Data <RRRR-MM-DD> <GG:MM>
nr wydr.: <numer paragonu, jeśli widać>
PARAGON FISKALNY
<nazwa towaru dokładnie jak na paragonie>   <ilość> x <cena jednostkowa> <wartość> <litera PTU>
<opis rabatu dokładnie jak na paragonie>   -<kwota rabatu>
SUMA PLN <suma towarów po rabatach, przed rozliczeniem kaucji>

Zasady:
- jedna pozycja w jednej linii; ilość z przecinkiem; towar ważony z dopiskiem kg, np. 0,754 kg x 5,99 4,52 C
- kwoty z przecinkiem i dwoma miejscami po przecinku
- rabat, kupon, „Taniej za 2” itp. w osobnej linii bezpośrednio pod pozycją, której dotyczy, kwota ze znakiem minus
- obrazy są w kolejności od góry do dołu; brzegi kolejnych fragmentów tego samego zdjęcia zachodzą na siebie. Przepisz wspólne wiersze tylko raz, ale zachowaj faktycznie powtórzone pozycje
- pomiń linie PTU, sumy VAT, kaucje i ich zwroty, płatność, kody i reklamy
- przepisz wydrukowaną sumę towarów. Jeżeli po niej występuje rozliczenie opakowań zwrotnych, nie używaj późniejszej kwoty płatności
- przepisz widoczne wartości i nie zmieniaj ich, żeby dopasować sumę"""


class ReceiptAiError(Exception):
    pass


class IncompleteReceiptAiError(ReceiptAiError):
    """Claude odpowiedział, ale nie zwrócił pełnej transkrypcji."""


def ai_enabled() -> bool:
    return bool(getattr(settings, 'RECEIPT_AI_ENABLED', False) and getattr(settings, 'ANTHROPIC_API_KEY', ''))


def _encode_image(image) -> dict:
    image.thumbnail((MAX_LONG_EDGE, MAX_LONG_EDGE))
    buffer = io.BytesIO()
    image.save(buffer, format='JPEG', quality=85)
    return {
        'type': 'image',
        'source': {'type': 'base64', 'media_type': 'image/jpeg',
                   'data': base64.b64encode(buffer.getvalue()).decode('ascii')},
    }


def _encode_photo(path):
    with Image.open(path) as source:
        image = ImageOps.exif_transpose(source).convert('RGB')
    if image.height <= MAX_LONG_EDGE or image.height <= 3 * image.width:
        yield _encode_image(image)
        return

    # Zachowaj czytelność długiego e-paragonu. Nakładka pozwala odczytać
    # wiersze przecięte na granicy fragmentów.
    step = MAX_LONG_EDGE - TILE_OVERLAP
    image.thumbnail((MAX_LONG_EDGE, MAX_TILES_PER_PHOTO * step + TILE_OVERLAP))
    for top in range(0, image.height - TILE_OVERLAP, step):
        tile = image.crop((0, top, image.width, min(top + MAX_LONG_EDGE, image.height)))
        yield _encode_image(tile)


def call_claude(paths) -> tuple[str, dict]:
    """Czyta paragon w Claude i w razie potrzeby ponawia odczyt Sonnetem."""
    if not ai_enabled():
        raise ReceiptAiError('Odczyt przez AI jest wyłączony (RECEIPT_AI_ENABLED / ANTHROPIC_API_KEY).')
    content = [part for path in paths for part in _encode_photo(path)]
    content.append({'type': 'text', 'text': PROMPT})
    model = settings.RECEIPT_AI_MODEL
    usage = {}

    try:
        primary_text = _transcribe(model, content, MAX_OUTPUT_TOKENS, usage)
    except IncompleteReceiptAiError:
        if not _is_model(model, HAIKU_MODEL):
            return _transcribe(model, content, RETRY_OUTPUT_TOKENS, usage), usage
        primary_text = ''
        reason = 'brak pełnego tekstu'
    else:
        if not _is_model(model, HAIKU_MODEL):
            return primary_text, usage
        parsed = parse_receipt(primary_text)
        if parsed.lines and parsed.total_matches:
            return primary_text, usage
        reason = 'brak pozycji lub niezgodna suma'
        if not parsed.lines:
            primary_text = ''

    logger.info('Ponawiam odczyt paragonu modelem %s: %s', SONNET_MODEL, reason)
    try:
        sonnet_text = _transcribe(SONNET_MODEL, content, RETRY_OUTPUT_TOKENS, usage)
    except ReceiptAiError as exc:
        if not primary_text:
            raise
        logger.warning('Odczyt zapasowy nieudany, zachowuję wynik Haiku: %s', exc)
        return primary_text, usage

    fallback = parse_receipt(sonnet_text)
    if fallback.lines and (fallback.total_matches or not primary_text):
        return sonnet_text, usage
    if primary_text:
        return primary_text, usage
    raise ReceiptAiError('Claude API nie odczytało żadnej pozycji paragonu.')


def _is_model(model, name):
    return model == name or model.startswith(f'{name}-')


def _transcribe(model, content, token_limit, usage):
    request_data = {
        'model': model,
        'max_tokens': token_limit,
        'messages': [{'role': 'user', 'content': content}],
    }
    if _is_model(model, HAIKU_MODEL):
        request_data['thinking'] = {'type': 'disabled'}
    elif _is_model(model, SONNET_MODEL):
        request_data['thinking'] = {'type': 'between_tools'}

    payload = _request_claude(request_data)
    for key, value in (payload.get('usage') or {}).items():
        if isinstance(value, int):
            usage[key] = usage.get(key, 0) + value
    stop_reason = payload.get('stop_reason')
    text = '\n'.join(
        block.get('text', '') for block in payload.get('content', [])
        if block.get('type') == 'text'
    ).strip()
    if stop_reason == 'refusal':
        raise ReceiptAiError('Claude API odmówiło odczytu paragonu.')
    if stop_reason in ('max_tokens', 'model_context_window_exceeded'):
        raise IncompleteReceiptAiError('Claude API przerwało odczyt przed końcem paragonu (limit tokenów).')
    if not text:
        raise IncompleteReceiptAiError('Claude API nie zwróciło tekstu paragonu.')
    return text


def _request_claude(request_data) -> dict:
    body = json.dumps(request_data).encode('utf-8')
    request = urllib.request.Request(API_URL, data=body, method='POST', headers={
        'x-api-key': settings.ANTHROPIC_API_KEY,
        'anthropic-version': API_VERSION,
        'content-type': 'application/json',
    })
    try:
        with urllib.request.urlopen(request, timeout=settings.RECEIPT_AI_TIMEOUT) as response:
            return json.loads(response.read().decode('utf-8'))
    except urllib.error.HTTPError as exc:
        detail = ''
        try:
            detail = json.loads(exc.read().decode('utf-8')).get('error', {}).get('message', '')
        except (ValueError, AttributeError):
            pass
        logger.warning('Claude API: %s %s', exc.code, detail)
        if exc.code in (401, 403):
            raise ReceiptAiError('Klucz Claude API jest nieprawidłowy albo nie ma uprawnień.') from exc
        if exc.code == 400 and 'credit' in detail.lower():
            raise ReceiptAiError('Brak środków na koncie Claude API - doładuj kredyty w Claude Console.') from exc
        raise ReceiptAiError(f'Claude API odrzuciło zapytanie ({exc.code}).') from exc
    except (urllib.error.URLError, TimeoutError) as exc:
        raise ReceiptAiError('Brak połączenia z Claude API - spróbuj za chwilę.') from exc
