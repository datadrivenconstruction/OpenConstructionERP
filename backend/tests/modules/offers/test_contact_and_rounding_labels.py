"""Offer PDF: an email never breaks mid-word, and the rounding line label is translated."""

from __future__ import annotations

import json
from pathlib import Path

from reportlab.pdfbase.pdfmetrics import stringWidth

from app.modules.offers.pdf import email_or_url_lines

LOCALES = Path(__file__).resolve().parents[3] / "locales"


def test_short_email_stays_whole() -> None:
    assert email_or_url_lines("a@b.com", "Helvetica", 8.5, 200) == ["a@b.com"]


def test_long_email_breaks_only_after_at_or_dot() -> None:
    email = "first.lastname@construction-company-example.co.uk"
    lines = email_or_url_lines(email, "Helvetica", 8.5, 110)
    assert len(lines) > 1
    assert "".join(lines) == email
    assert all(line[-1] in "@./-" for line in lines[:-1])
    assert all(stringWidth(line, "Helvetica", 8.5) <= 110 for line in lines)


def test_blank_gives_no_lines() -> None:
    assert email_or_url_lines("", "Helvetica", 8.5, 100) == []


def test_every_pdf_language_translates_the_rounding_label() -> None:
    for path in sorted(LOCALES.glob("*.json")):
        found = _find(json.loads(path.read_text(encoding="utf-8")), "offer_rounding")
        assert found, path.name
        assert (found == "Rounding") == (path.stem == "en"), path.name


def _find(node: object, key: str) -> str | None:
    if isinstance(node, dict):
        if key in node:
            return str(node[key])
        for v in node.values():
            hit = _find(v, key)
            if hit:
                return hit
    return None
