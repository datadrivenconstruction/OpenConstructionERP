"""The GAEB upload refusals read in the user's language in every backend locale."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.core.i18n import t

_LOCALES = sorted((Path(__file__).resolve().parents[2] / "locales").glob("*.json"))
_KEYS = ("api_errors.gaeb_file_type_unsupported", "api_errors.upload_empty")


@pytest.mark.parametrize("path", _LOCALES, ids=lambda p: p.stem)
def test_every_locale_states_both_refusals(path: Path) -> None:
    errors = json.loads(path.read_text(encoding="utf-8"))["api_errors"]
    assert errors["gaeb_file_type_unsupported"].count(".x8") == 4
    assert errors["upload_empty"].strip()


def test_a_german_user_reads_german() -> None:
    assert t(_KEYS[0], "de").startswith("Dateityp nicht unterstützt")
    assert t(_KEYS[1], "de") == "Die hochgeladene Datei ist leer."
    assert t(_KEYS[1], "en") == "The uploaded file is empty."
