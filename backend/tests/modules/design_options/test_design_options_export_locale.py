"""The option appraisal workbook is written in the reader's language."""

from __future__ import annotations

import uuid
from io import BytesIO

from openpyxl import load_workbook

from app.modules.design_options.exporters import (
    CATALOGUE,
    build_option_appraisal_workbook,
    option_appraisal_filename,
)
from app.modules.design_options.schemas import (
    DesignOptionComparisonResponse,
    DesignOptionFairness,
    DesignOptionFairnessWarning,
    DesignOptionRecommendation,
)


def _comparison() -> DesignOptionComparisonResponse:
    return DesignOptionComparisonResponse(
        set_id=uuid.uuid4(),
        set_name="Tower",
        comparison_currency="EUR",
        recommendation=DesignOptionRecommendation(reason_key="designOptions.recommendation.none"),
        fairness=DesignOptionFairness(
            status="warnings",
            warnings=[DesignOptionFairnessWarning(key="designOptions.fairness.singleOption", severity="warning")],
        ),
    )


def _cells(locale: str | None) -> tuple[list[str], list[str]]:
    wb = load_workbook(BytesIO(build_option_appraisal_workbook(_comparison(), locale=locale)))
    text = [str(c.value) for ws in wb.worksheets for row in ws.iter_rows() for c in row if c.value is not None]
    return wb.sheetnames, text


def test_english_is_the_default() -> None:
    names, text = _cells(None)
    assert names == ["Option Appraisal", "By Trade"]
    assert "Design Option Appraisal - Tower" in text
    assert "Fairness check: Warnings" in text
    assert "Only one option in the set, so there is nothing to compare against." in text


def test_german_workbook_has_german_labels() -> None:
    names, text = _cells("de-DE")
    assert names == ["Variantenbewertung", "Nach Gewerk"]
    assert "Bewertung der Planungsvarianten - Tower" in text
    assert "Fairness-Prüfung: Warnungen" in text
    assert "Warnung" in text
    assert "Der Satz enthält nur eine Variante, es gibt nichts zu vergleichen." in text
    assert "Empfehlung" in text


def test_unknown_language_prints_english() -> None:
    assert _cells("xx")[0] == ["Option Appraisal", "By Trade"]


def test_every_listed_language_has_the_same_keys() -> None:
    assert {"en", "de", "ru", "fr", "es"} <= set(CATALOGUE.supported)
    for code in CATALOGUE.supported:
        assert set(CATALOGUE.strings[code]) >= set(CATALOGUE.strings["en"])


def test_filename_follows_the_language() -> None:
    assert option_appraisal_filename("Tower") == "Design Option Appraisal - Tower.xlsx"
    assert option_appraisal_filename("Tower", "de") == "Bewertung der Planungsvarianten - Tower.xlsx"
    assert option_appraisal_filename("", "fr").endswith("- evaluation.xlsx")
