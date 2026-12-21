"""The meeting record PDF prints its fixed labels in the requested language.

The Meetings page "Export PDF" button reaches ``_render_meeting_pdf``, which used to
print English literals ("Meeting Minutes", "Attendees", "Status:") and raw status
codes whatever language the user worked in.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.modules.meetings.router import _render_meeting_pdf
from tests._pdf_probe import drawn_strings


def _meeting() -> SimpleNamespace:
    return SimpleNamespace(
        title="Baubesprechung 12",
        meeting_date="2026-03-10",
        location="Baustelle",
        meeting_type="progress",
        meeting_number="MTG-012",
        status="completed",
        attendees=[{"name": "A. Muster", "company": "Rohbau GmbH", "status": "excused"}],
        agenda_items=[{"topic": "Termine"}],
        action_items=[{"description": "Plan liefern", "owner": "AM", "due_date": "2026-03-20", "status": "open"}],
    )


def _text(pdf: bytes) -> str:
    return " ".join(s for _p, _x, _y, s in drawn_strings(pdf))


@pytest.mark.parametrize(
    ("lang", "expected", "absent"),
    [
        (
            "de",
            ["Besprechungsprotokoll", "Abgeschlossen", "Entschuldigt", "Offen", "Firma"],
            ["Attendees", "Completed"],
        ),
        ("en", ["Meeting Minutes", "Completed", "Excused", "Open", "Company"], []),
    ],
)
def test_labels_follow_the_document_language(lang: str, expected: list[str], absent: list[str]) -> None:
    text = _text(_render_meeting_pdf(_meeting(), "Projekt", "DE", lang))
    for word in expected:
        assert word in text, (lang, word)
    for word in absent:
        assert word not in text, (lang, word)
