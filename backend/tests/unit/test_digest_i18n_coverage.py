"""Every backend locale carries the full digest wording with identical placeholders."""

from __future__ import annotations

import re
from pathlib import Path

from app.modules.notifications import digest_i18n as d

_LOCALES = Path(__file__).resolve().parents[2] / "locales"
_PLACEHOLDER = re.compile(r"\{(\w+)\}")


def _backend_locales() -> set[str]:
    return {p.stem for p in _LOCALES.glob("*.json")}


def test_every_backend_locale_has_digest_wording():
    assert _backend_locales() - set(d.digest_locales()) == set()


def test_every_locale_has_every_key_with_identical_placeholders():
    problems = []
    for lang, table in d._CATALOGUE.items():
        if set(table) != set(d._EN):
            problems.append(f"{lang}: keys differ {set(d._EN) ^ set(table)}")
            continue
        for key, en_text in d._EN.items():
            text = table[key]
            if not text.strip():
                problems.append(f"{lang}.{key}: empty")
            elif sorted(_PLACEHOLDER.findall(text)) != sorted(_PLACEHOLDER.findall(en_text)):
                problems.append(f"{lang}.{key}: placeholders differ")
    assert problems == []


def test_unknown_language_falls_back_to_english():
    assert d.dt("no_project", "xx") == d._EN["no_project"]
