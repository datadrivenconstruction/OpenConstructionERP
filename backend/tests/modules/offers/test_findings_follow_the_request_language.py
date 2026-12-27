"""Offer findings come out in the request's language, and every catalogue can say all of them."""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from string import Formatter
from typing import Any

import pytest

import app.core.validation.messages as messages_pkg
from app.core.i18n import set_locale
from app.modules.offers import validators

DIR = Path(messages_pkg.__file__).parent
LOCALES = sorted(p.stem for p in DIR.glob("*.json"))
USED_KEYS = set(re.findall(r'_t\(\s*"(\w+)"', Path(validators.__file__).read_text(encoding="utf-8")))


def _offer(locale: str) -> dict[str, str]:
    return json.loads((DIR / f"{locale}.json").read_text(encoding="utf-8"))["offer"]


def _fields(template: str) -> list[str]:
    return sorted(f for _, f, _, _ in Formatter().parse(template) if f is not None)


@pytest.mark.parametrize("locale", LOCALES)
def test_every_catalogue_answers_every_offer_message(locale: str) -> None:
    en, got = _offer("en"), _offer(locale)
    assert set(en) == USED_KEYS
    assert set(got) == set(en)
    for key, source in en.items():
        assert got[key].strip(), key
        assert _fields(got[key]) == _fields(source), key
        if locale != "en":
            assert got[key] != source, key


_SNAPSHOT: dict[str, Any] = {
    "offer": {
        "status": "draft",
        "number": "OF-2026-001",
        "texts": {"payment_terms": {"body": "Within {nonsense} days."}},
        "schedule": [{"code": "R1", "net": "-1"}],
    },
    "pack": {},
    "facts": {"number_taken": True},
}


def _messages(locale: str) -> dict[str, str]:
    async def run() -> dict[str, str]:
        set_locale(locale)
        return {r.rule_id: r.message for r in await validators.evaluate(_SNAPSHOT)}

    return asyncio.run(run())


@pytest.mark.parametrize(
    ("locale", "customer", "number", "placeholder"),
    [
        (
            "en",
            "The offer has no customer. Pick a contact.",
            "Offer number OF-2026-001 is already used.",
            'Text "payment_terms" uses unknown placeholder {nonsense}.',
        ),
        (
            "de",
            "Dem Angebot ist kein Kunde zugeordnet. Wählen Sie einen Kontakt aus.",
            "Die Angebotsnummer OF-2026-001 ist bereits vergeben.",
            "Der Text „payment_terms“ verwendet den unbekannten Platzhalter {nonsense}.",
        ),
        (
            "fr",
            "Le devis n'a pas de client. Choisissez un contact.",
            "Le numéro de devis OF-2026-001 est déjà utilisé.",
            "Le texte « payment_terms » utilise une variable inconnue {nonsense}.",
        ),
    ],
)
def test_findings_are_in_the_request_language(locale: str, customer: str, number: str, placeholder: str) -> None:
    got = _messages(locale)
    assert got["offer.customer_present"] == customer
    assert got["offer.number_unique"] == number
    assert got["offer.placeholders_resolved"] == placeholder
