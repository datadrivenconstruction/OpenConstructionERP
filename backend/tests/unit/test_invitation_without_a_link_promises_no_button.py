"""An invitation sent without a link says what the recipient can do (issue 941)."""

from __future__ import annotations

import html

import pytest

from app.core.letter_templates import LetterText
from app.modules.tendering.invitation_email import _TABLES, SUPPORTED_LOCALES, invitation_html


def _page(locale: str, action_url: str, text: LetterText | None = None) -> str:
    return invitation_html(
        locale=locale,
        company_name="Muster Bau",
        package_name="RFQ-1 Roofing",
        project_name="North",
        description="",
        deadline="2027-01-15",
        custom_message=None,
        action_url=action_url,
        text=text,
    )


@pytest.mark.parametrize("locale", SUPPORTED_LOCALES)
def test_no_button_is_promised_and_the_reply_route_is_given(locale: str) -> None:
    page = _page(locale, "")
    assert html.escape(_TABLES[locale]["link_help"]) not in page
    assert html.escape(_TABLES[locale]["no_link"]) in page


def test_the_paragraph_stays_when_there_is_a_link() -> None:
    assert html.escape(_TABLES["en"]["link_help"]) in _page("en", "https://example.com/x")


def test_a_saved_template_that_kept_the_paragraph_drops_it_too() -> None:
    saved = LetterText(
        subject="{package}",
        heading="Tender",
        body="Hello {bidder},\r\n\r\n" + _TABLES["de"]["link_help"] + "\r\n\r\nPlease price {package}.",
        closing="Regards",
    )
    page = _page("en", "", saved)
    assert html.escape(_TABLES["de"]["link_help"]) not in page
    assert "Please price" in page
