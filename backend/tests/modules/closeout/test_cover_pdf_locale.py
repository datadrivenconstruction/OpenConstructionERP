"""The closeout cover sheet is written in the reader's language."""

from __future__ import annotations

import pytest

from app.modules.closeout import cover_pdf
from app.modules.closeout.cover_pdf import CATALOGUE, render_cover_pdf


def _summary() -> dict:
    return {
        "project_name": "Plant",
        "project_type": "industrial",
        "title": None,
        "completeness_pct": 50,
        "required_slot_count": 2,
        "delivered_slot_count": 1,
        "ready": False,
        "gaps": ["Fire certificate"],
        "slots": [{"title": "Fire certificate", "status": "verified", "evidence": "-", "verified_at": "-"}],
        "built_at": "2026-12-19",
    }


class _Capture:
    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.texts: list[str] = []
        original = cover_pdf._safe_para

        def spy(text: object, style: object):
            self.texts.append("" if text is None else str(text))
            return original(text, style)

        monkeypatch.setattr(cover_pdf, "_safe_para", spy)


def test_english_cover(monkeypatch: pytest.MonkeyPatch) -> None:
    cap = _Capture(monkeypatch)
    assert render_cover_pdf(_summary()).startswith(b"%PDF")
    assert "Digital handover & closeout package" in cap.texts
    assert "50% complete - 1 required item(s) outstanding" in cap.texts
    assert "Checklist" in cap.texts
    assert "Verified" in cap.texts


def test_german_cover(monkeypatch: pytest.MonkeyPatch) -> None:
    cap = _Capture(monkeypatch)
    assert render_cover_pdf(_summary(), "de").startswith(b"%PDF")
    assert "Digitale Übergabe und Abschlusspaket" in cap.texts
    assert "50 % vollständig - 1 erforderliche Position(en) offen" in cap.texts
    assert "Checkliste" in cap.texts
    assert "Geprüft" in cap.texts
    assert "Projektart: industrial   |   Erstellt: 2026-12-19" in cap.texts
    assert "Offene erforderliche Positionen" in cap.texts


def test_report_kind_takes_the_localized_title(monkeypatch: pytest.MonkeyPatch) -> None:
    cap = _Capture(monkeypatch)
    summary = {**_summary(), "project_name": None, "kind": "punch"}
    render_cover_pdf(summary, "ru")
    assert "Подтверждение устранения замечаний" in cap.texts


def test_unknown_language_prints_english(monkeypatch: pytest.MonkeyPatch) -> None:
    cap = _Capture(monkeypatch)
    render_cover_pdf(_summary(), "xx")
    assert "Checklist" in cap.texts


def test_catalogue_covers_five_languages() -> None:
    assert {"en", "de", "ru", "fr", "es"} <= set(CATALOGUE.supported)
    assert CATALOGUE.resolve(None, "fr-CH,en;q=0.5") == "fr"


def test_build_route_resolves_the_language() -> None:
    from app.modules.closeout.router import resolve_closeout_locale

    assert resolve_closeout_locale("de", None) == "de"
    assert resolve_closeout_locale(None, "es-ES,en;q=0.5") == "es"
    assert resolve_closeout_locale("xx", None) == "en"
