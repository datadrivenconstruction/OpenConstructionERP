# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Words the payment application prints, shared by its PDF and its workbook.

Written for this platform. The published payment forms are copyrighted, so
neither their certification text nor their artwork is reproduced here; only the
line numbering that contracts refer to is the same.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from app.core.document_forms_i18n import form_strings
from app.core.document_locale import resolve_document_locale, translate
from app.core.regional_format import NumberStyle, date_format_for_language, number_style_for_language

FORM = "payment_application"
DEFAULT_LOCALE = "en"

#: Every language whose locale file translates the form; the rest print English.
_STRINGS: dict[str, dict[str, str]] = form_strings(FORM)
SUPPORTED_LOCALES: tuple[str, ...] = tuple(_STRINGS)

#: Rows of the change order summary every application prints: bucket key and string key.
CHANGE_ROWS: tuple[tuple[str, str], ...] = (
    ("previous", "change_previous"),
    ("this_period", "change_this_period"),
    ("later", "change_later"),
    ("undated", "change_undated"),
)
SIGNATURE_KEYS: tuple[str, ...] = ("signature", "name_and_title", "date")
NOTARY_KEYS: tuple[str, ...] = ("notary_state", "notary_sworn", "notary_public", "notary_commission")


def resolve_locale(locale: str | None, accept_language: str | None = None) -> str:
    """The language the form is printed in: ``?locale=``, then ``Accept-Language``, then English."""
    return resolve_document_locale(locale, accept_language, SUPPORTED_LOCALES, DEFAULT_LOCALE)


def _language(locale: str | None) -> str:
    """The form's language for ``locale``: its primary subtag when the form has it, else English."""
    code = (locale or DEFAULT_LOCALE).replace("_", "-").split("-")[0].strip().lower()
    return code if code in _STRINGS else DEFAULT_LOCALE


def tr(locale: str | None, key: str, **params: Any) -> str:
    """One label of the form in ``locale``, English when the language has none."""
    return translate(_STRINGS, _language(locale), key, DEFAULT_LOCALE, **params)


def number_style(locale: str | None) -> NumberStyle:
    """The separators a reader of ``locale`` expects in an amount."""
    return number_style_for_language(_language(locale))


def date_pattern(locale: str | None, country_pattern: str) -> str:
    """The date order of the document: the project country's for English, the language's otherwise."""
    code = _language(locale)
    return country_pattern if code == DEFAULT_LOCALE else date_format_for_language(code)


def change_rows(app: dict[str, Any], locale: str | None = None) -> list[tuple[str, Decimal, Decimal]]:
    """The change order summary as (label, additions, deductions)."""
    data = app.get("change_order_summary") or {}

    def amount(bucket: str, side: str) -> Decimal:
        return Decimal(str((data.get(bucket) or {}).get(side) or 0))

    return [(tr(locale, label), amount(key, "additions"), amount(key, "deductions")) for key, label in CHANGE_ROWS]
