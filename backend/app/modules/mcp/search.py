# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""BM25 ranking of tool descriptions, so an agent finds a tool without loading every schema.

Tiny and dependency free: tools are few (tens), so the index is rebuilt per call.
Field weights follow how an agent phrases a need: the tool name and title are the
strongest signal, keywords next, the prose description last.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass

_WORD = re.compile(r"[a-z0-9]+")
_K1 = 1.5
_B = 0.75
# name / title repeat so a term found there outweighs the same term in a long description.
_FIELD_WEIGHTS = (("name", 4), ("title", 3), ("keywords", 3), ("description", 1))


def tokenize(text: str) -> list[str]:
    """Lower-case alphanumeric words, snake_case split, plural ``s`` folded (``measurements`` == ``measurement``)."""
    words = _WORD.findall(text.lower().replace("_", " "))
    return [w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w for w in words]


@dataclass(frozen=True)
class SearchDoc:
    """One searchable item."""

    key: str
    name: str
    title: str
    keywords: str
    description: str


def rank(docs: list[SearchDoc], query: str, limit: int = 8) -> list[tuple[SearchDoc, float]]:
    """Documents ordered by BM25 score for ``query``; documents scoring zero are dropped."""
    terms = tokenize(query)
    if not terms or not docs:
        return []
    bags: list[Counter[str]] = []
    for doc in docs:
        bag: Counter[str] = Counter()
        for field, weight in _FIELD_WEIGHTS:
            for tok in tokenize(getattr(doc, field)):
                bag[tok] += weight
        bags.append(bag)
    lengths = [sum(b.values()) for b in bags]
    avg = (sum(lengths) / len(lengths)) or 1.0
    n = len(docs)
    scored: list[tuple[SearchDoc, float]] = []
    for doc, bag, length in zip(docs, bags, lengths, strict=True):
        score = 0.0
        for term in set(terms):
            tf = bag.get(term, 0)
            if not tf:
                continue
            df = sum(1 for b in bags if term in b)
            idf = math.log(1 + (n - df + 0.5) / (df + 0.5))
            score += idf * tf * (_K1 + 1) / (tf + _K1 * (1 - _B + _B * length / avg))
        if score > 0:
            scored.append((doc, round(score, 4)))
    scored.sort(key=lambda pair: (-pair[1], pair[0].name))
    return scored[:limit]
