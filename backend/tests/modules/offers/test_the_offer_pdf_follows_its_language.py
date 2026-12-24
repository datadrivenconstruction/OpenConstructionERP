"""Generated wording on the offer PDF is in the document language, whatever the interface speaks."""

from __future__ import annotations

import pytest

from app.core import i18n
from app.modules.offers import pdf as offer_pdf
from app.modules.offers import pricing
from tests.modules.offers.test_the_offer_pdf_reads_cleanly import _data, _item, _pages


def test_the_page_footer_is_in_the_document_language() -> None:
    before = i18n.get_locale()
    i18n.load_translations()
    i18n.set_locale("en")
    try:
        text = "\n".join(_pages(_data([_item("1", "Flagstone")], locale="fr")))
        assert "Page 1 sur 1" in text
        assert "Généré" in text
        assert i18n.get_locale() == "en"
    finally:
        i18n.set_locale(before)


@pytest.mark.parametrize(
    ("due", "days", "expected"),
    [
        ({"type": "signing"}, 0, "À la signature"),
        ({"type": "acceptance"}, 0, "À la réception des travaux"),
        ({"type": "acceptance"}, 14, "14 jours après la réception des travaux"),
        ({"type": "activity"}, 0, "À la fin de la tâche liée"),
        ({"type": "activity"}, 7, "7 jours après la fin de la tâche liée"),
        ({"type": "completion"}, 0, "À l'achèvement"),
        ({"type": "date", "date": "2027-03-05"}, 0, pricing.format_date("2027-03-05", "fr")),
        ({"type": "date"}, 0, ""),
    ],
)
def test_when_an_instalment_falls_due(due: dict, days: int, expected: str) -> None:
    assert offer_pdf._due_text({"due": due, "lag_days": days}, offer_pdf._labels("fr"), "fr") == expected


def test_french_column_headings_are_not_repeated() -> None:
    labels = offer_pdf._labels("fr")
    assert labels["offer_instalment"] != labels["offer_due"]
    assert labels["offer_project"] != labels["offer_site"]
