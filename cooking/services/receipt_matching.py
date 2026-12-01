"""Pozycja paragonu → produkt w spiżarni.

Dokładny wpis słownika sklepu lub domu może rozpoznać pozycję. Przy nowych
nazwach podpowiadamy na podstawie nazw produktów, poznanych skrótów, liczby
zatwierdzonych paragonów z tego sklepu, listy zakupów i gramatury.
"""
from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal
from difflib import SequenceMatcher

from django.db.models import Count
from django.db.models.functions import Coalesce

from ..models import (
    PantryMovement, PantryProduct, ProductGroup, Receipt, ReceiptAlias, ReceiptLine, ShoppingList, ShoppingListItem,
)
from .receipt_parser import name_words, normalize_text, package_size

ALIAS_FUZZY_RATIO = 0.9
SUGGESTION_MIN_SCORE = 0.55


@dataclass
class Candidate:
    product: PantryProduct | None = None
    group: ProductGroup | None = None
    score: float = 0.0
    reason: str = ''

    @property
    def label(self):
        return (self.group or self.product).label


def _abbrev_score(line_words: list[str], target_words: list[str]) -> float:
    """Ile słów z paragonu to początki słów nazwy produktu („JOG” → „JOGURT”)."""
    if not line_words or not target_words:
        return 0.0
    used = set()
    hits = 0.0
    for word in line_words:
        for index, target in enumerate(target_words):
            if index in used:
                continue
            if target == word or (len(word) >= 3 and target.startswith(word)) or (
                len(word) >= 4 and SequenceMatcher(None, word, target).ratio() >= 0.8
            ):
                used.add(index)
                hits += 1
                break
    coverage_line = hits / len(line_words)
    coverage_target = hits / len(target_words)
    return 0.7 * coverage_line + 0.3 * coverage_target


def name_score(line_name: str, target_name: str) -> float:
    line_words, target_words = name_words(line_name), name_words(target_name)
    if not line_words or not target_words:
        return 0.0
    ratio = SequenceMatcher(None, ' '.join(line_words), ' '.join(target_words)).ratio()
    return max(ratio * 0.9, _abbrev_score(line_words, target_words))


def _percentages(name):
    return {Decimal(value.replace(',', '.')) for value in re.findall(r'(\d+(?:,\d+)?)\s*%', normalize_text(name))}


def _size_matches(size, product: PantryProduct) -> bool:
    if not size or not product.quantity_per_scan:
        return False
    amount, base, _count = size
    factors = {PantryProduct.UNIT_GRAM: 1000, PantryProduct.UNIT_KILOGRAM: 1,
               PantryProduct.UNIT_MILLILITER: 1000, PantryProduct.UNIT_LITER: 1}
    expected_base = 'kg' if product.unit in (PantryProduct.UNIT_GRAM, PantryProduct.UNIT_KILOGRAM) else 'l'
    if product.unit not in factors or base != expected_base:
        return False
    return amount * factors[product.unit] == product.quantity_per_scan


def store_purchase_counts(store):
    """Ile różnych zatwierdzonych paragonów sklepu zawiera wybrany produkt lub grupę."""
    if not store:
        return {}
    history = ReceiptLine.objects.filter(
        receipt__store=store, receipt__status=Receipt.STATUS_DONE, receipt__duplicate_of=None,
        match_status__in=(ReceiptLine.MATCH_CONFIRMED, ReceiptLine.MATCH_AUTO),
    ).order_by().annotate(target=Coalesce('group_id', 'product_id')).filter(target__isnull=False)
    counts = history.values('group_id', 'target').annotate(visits=Count('receipt_id', distinct=True))
    return {
        ('group' if row['group_id'] else 'product', row['target']): row['visits']
        for row in counts
    }


class MatchContext:
    """Wspólne dane dla wszystkich linii jednego paragonu (jedno zapytanie na typ)."""

    def __init__(self, purchased_on, store):
        self.store_id = store.pk if store else None
        self.exact_aliases = {}
        self.aliases_by_prefix = defaultdict(list)
        for alias in ReceiptAlias.objects.only('store_id', 'normalized_text', 'product_id', 'group_id', 'ambiguous', 'ignore'):
            if alias.store_id in (None, self.store_id):
                self.exact_aliases[alias.store_id, alias.normalized_text] = alias
            if not alias.ambiguous and not alias.ignore and (alias.product_id or alias.group_id):
                self.aliases_by_prefix[alias.normalized_text[:2]].append(alias)

        self.frequency = store_purchase_counts(store)
        self.products = list(PantryProduct.objects.select_related('group'))
        self.groups = list(ProductGroup.objects.all())
        linked = PantryMovement.objects.filter(receipt_lines__isnull=False).values('pk')
        self.bought_today = set(
            PantryMovement.objects.filter(
                movement_type=PantryMovement.PURCHASE, occurred_on=purchased_on,
            ).exclude(pk__in=linked).values_list('product_id', flat=True)
        )
        items = ShoppingListItem.objects.filter(shopping_list__status=ShoppingList.ACTIVE)
        self.listed_products = set(items.exclude(pantry_product=None).values_list('pantry_product_id', flat=True))
        self.listed_groups = set(items.exclude(pantry_group=None).values_list('pantry_group_id', flat=True))

    def exact_alias(self, normalized):
        return self.exact_aliases.get((self.store_id, normalized)) or self.exact_aliases.get((None, normalized))

    def alias_scores(self, normalized):
        """Podobny skrót lub nazwa z innej sieci to tylko podpowiedź.
        Cyfry rozróżniają m.in. stężenia, gramatury i wielopaki."""
        scores = {}
        numbers = re.findall(r'\d+(?:,\d+)?%?', normalized)
        size = package_size(normalized)
        for alias in self.aliases_by_prefix.get(normalized[:2], ()):
            text = alias.normalized_text
            if text == normalized:
                similarity = 1.0
            elif size == package_size(text) and numbers == re.findall(r'\d+(?:,\d+)?%?', text):
                similarity = SequenceMatcher(None, normalized, text).ratio()
            else:
                continue
            if similarity >= ALIAS_FUZZY_RATIO:
                key = ('group', alias.group_id) if alias.group_id else ('product', alias.product_id)
                score = similarity + (0.08 if alias.store_id == self.store_id else 0)
                scores[key] = max(score, scores.get(key, 0))
        return scores

    def store_bonus(self, key):
        # Kolejne wizyty rozstrzygają podobne nazwy, ale bonus zawsze jest mniejszy niż 0,15.
        visits = self.frequency.get(key, 0)
        return 0.15 * visits / (visits + 2)


def suggest(line_name: str, context: MatchContext) -> Candidate | None:
    if not name_words(line_name):
        return None
    normalized = normalize_text(line_name)
    percentages = _percentages(normalized)
    size = package_size(line_name)
    aliases = context.alias_scores(normalized)
    candidates = []
    for product in context.products:
        # Paragon często podaje firmę („MASLO LACIATE”) - liczy się lepsza ocena.
        if percentages:
            product_percentages = _percentages(product.name)
            if product_percentages and percentages != product_percentages:
                continue
        score = name_score(line_name, product.name)
        if product.brand:
            score = max(score, name_score(line_name, product.label))
        key = ('product', product.pk)
        score = max(score, aliases.get(key, 0))
        if score < 0.3:
            continue
        # Sama popularność nie wprowadza słabo dopasowanej nazwy do propozycji.
        if score >= SUGGESTION_MIN_SCORE:
            score += context.store_bonus(key)
        reasons = []
        if product.pk in context.bought_today:
            score += 0.25
            reasons.append('dodane dziś')
        if product.pk in context.listed_products or product.group_id in context.listed_groups:
            score += 0.15
            reasons.append('na liście zakupów')
        if _size_matches(size, product):
            score += 0.18
            reasons.append('ta sama gramatura')
        candidates.append(Candidate(product=product, score=score, reason=', '.join(reasons)))
    for group in context.groups:
        key = ('group', group.pk)
        score = max(name_score(line_name, group.name), aliases.get(key, 0))
        if score >= SUGGESTION_MIN_SCORE:
            score += context.store_bonus(key)
        if group.pk in context.listed_groups:
            score += 0.15
        candidates.append(Candidate(group=group, score=score, reason='grupa produktów'))
    candidates.sort(key=lambda candidate: candidate.score, reverse=True)
    if not candidates or candidates[0].score < SUGGESTION_MIN_SCORE:
        return None
    best = candidates[0]
    if len(candidates) > 1 and best.score - candidates[1].score < 0.02:
        return None
    return best


def normalized_for_alias(name: str) -> str:
    return normalize_text(name)
