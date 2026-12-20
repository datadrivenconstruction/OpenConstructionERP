# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""String catalog and locale resolution for the hybrid e-invoice PDF page.

The readable half of a Factur-X / ZUGFeRD hybrid used to be hardcoded English
with ISO dates and decimal points, wrapped around German line texts and party
names. The embedded CII XML is untouched by any of this - its dates and
decimal points are prescribed by the standard and read by machines - but the
page exists precisely for the human who still opens invoices by eye, and that
human reads it in their own conventions.

* **The platform's locale files** - the strings live in
  ``backend/locales/<code>.json`` under ``document_forms.einvoice_pdf`` (English
  is the source of truth), read through :mod:`app.core.document_forms_i18n`.
  A language that translates none of them prints English.
* **Shared resolution** from :mod:`app.core.document_locale` - an explicit
  ``?locale=`` query parameter wins, otherwise the first ``Accept-Language``
  tag whose primary subtag this table has, otherwise ``"en"``.

This module once carried its own copy of that resolution, taken from
``daily_diary.pdf_translations``. Both copies were byte-identical, so a fix
to either reached only one invoice. The rule now lives in one place and the
strings stay here.

English label text is byte-for-byte the pre-i18n page; English numbers gain
thousands grouping (1,240,000.00) and quantities now round to the same four
decimals the embedded XML carries, so page and document can no longer state
two different figures.

Because this table is narrower than the interface's locale list, a reader can
ask for a language it does not hold. The route serving the PDF must then
declare the language it actually rendered in ``Content-Language``.
"""

from __future__ import annotations

from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from app.core.document_forms_i18n import REGISTER_UNRENDERABLE, form_strings
from app.core.document_locale import (
    normalize_document_locale,
    resolve_document_locale,
    translate,
)
from app.modules.einvoice.rules import money_decimals

__all__ = [
    "DEFAULT_PDF_LOCALE",
    "SUPPORTED_PDF_LOCALES",
    "fmt_date",
    "fmt_money",
    "fmt_number",
    "fmt_price",
    "normalize_pdf_locale",
    "resolve_pdf_locale",
    "tr",
]

DEFAULT_PDF_LOCALE = "en"

# ── Catalog ──────────────────────────────────────────────────────────────
# The English values are byte-for-byte the literals the renderer shipped
# with, so an English export stays identical to the pre-i18n output. The
# separators drive :func:`fmt_money` / :func:`fmt_number`, and the date
# format drives :func:`fmt_date` - de-DE reads 1.234,56 and 15.04.2026.

_STRINGS: dict[str, dict[str, str]] = form_strings("einvoice_pdf")

#: Languages the invoice page can actually render: those whose locale file
#: translates part of it, less the ones the PDF layer cannot draw.
SUPPORTED_PDF_LOCALES: tuple[str, ...] = tuple(code for code in _STRINGS if code not in REGISTER_UNRENDERABLE)

# ── Locale resolution ────────────────────────────────────────────────────


def normalize_pdf_locale(value: str | None) -> str:
    """Reduce a locale-ish value to a supported primary subtag.

    Args:
        value: A locale code such as ``"de"``, ``"de-DE"`` or ``"DE"``.
            ``None`` and unsupported values normalise to ``"en"``.

    Returns:
        A member of :data:`SUPPORTED_PDF_LOCALES`.
    """
    return normalize_document_locale(value, SUPPORTED_PDF_LOCALES, DEFAULT_PDF_LOCALE)


def resolve_pdf_locale(locale_param: str | None, accept_language: str | None) -> str:
    """Pick the page language for an HTTP request.

    See :func:`app.core.document_locale.resolve_document_locale` for the
    rule. When this returns ``"en"`` for a reader who asked for something
    else, the route must declare ``Content-Language: en`` so the fallback
    is visible rather than silent.

    Args:
        locale_param: Explicit ``?locale=`` query value, if any.
        accept_language: Raw ``Accept-Language`` header value, if any.

    Returns:
        A member of :data:`SUPPORTED_PDF_LOCALES`.
    """
    return resolve_document_locale(locale_param, accept_language, SUPPORTED_PDF_LOCALES, DEFAULT_PDF_LOCALE)


# ── Catalog lookup ───────────────────────────────────────────────────────


def tr(locale: str, key: str, **params: Any) -> str:
    """Resolve ``key`` for ``locale`` with English fallback.

    Same fallback chain as the daily-diary bundle: requested locale ->
    ``en`` -> the key itself (a bug, but never a crash).

    Args:
        locale: A PDF locale code; unknown codes read the English table.
        key: Catalog key, e.g. ``"net_total"``.
        **params: ``str.format`` interpolation values.

    Returns:
        The resolved, formatted string.
    """
    return translate(_STRINGS, locale, key, DEFAULT_PDF_LOCALE, **params)


# ── Value formatting ─────────────────────────────────────────────────────


def _localize_separators(text: str, locale: str) -> str:
    """Swap the C-locale separators of ``text`` for the locale's own."""
    decimal_sep = tr(locale, "decimal_separator")
    group_sep = tr(locale, "group_separator")
    if decimal_sep == "." and group_sep == ",":
        return text
    return text.replace(",", "\x00").replace(".", decimal_sep).replace("\x00", group_sep)


def fmt_money(value: Decimal, currency: str, locale: str) -> str:
    """A document amount with thousands grouping in the locale's separators.

    ``Decimal("1240000")`` renders as ``1,240,000.00`` in English and
    ``1.240.000,00`` in German. The currency decides the decimal places,
    exactly as the XML's ``_money`` does, so page and document agree on
    every figure.

    Args:
        value: The amount.
        currency: ISO 4217 code deciding the decimal places.
        locale: A supported PDF locale.

    Returns:
        The formatted amount, without a currency symbol.
    """
    places = money_decimals(currency)
    quantized = value.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)
    return _localize_separators(f"{quantized:,.{places}f}", locale)


def fmt_price(value: Decimal, currency: str, locale: str) -> str:
    """A net unit price (BT-146): the currency's decimals, more when the XML carries more.

    The embedded document writes the price with up to four decimals, so a page
    that rounded it to cents would state a different price from the XML.

    Args:
        value: The unit price.
        currency: ISO 4217 code deciding the minimum decimal places.
        locale: A supported PDF locale.

    Returns:
        The grouped price in the locale's separators, without a currency symbol.
    """
    q = value.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP).normalize()
    exponent = q.as_tuple().exponent
    places = max(money_decimals(currency), -exponent if isinstance(exponent, int) and exponent < 0 else 0)
    return _localize_separators(f"{q:,.{places}f}", locale)


def fmt_number(value: Decimal, locale: str) -> str:
    """A quantity or unit price: up to four decimals, trailing zeros trimmed.

    Args:
        value: The number.
        locale: A supported PDF locale.

    Returns:
        The formatted number in the locale's separators, without grouping -
        quantities read as counts, not as money.
    """
    q = value.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP).normalize()
    # normalize() can yield exponent form for integers (e.g. 5E+1); expand it.
    return _localize_separators(f"{q:f}", locale)


def fmt_date(iso: str, locale: str) -> str:
    """Render an ISO ``YYYY-MM-DD`` string in the locale's date format.

    The English format is ISO itself, so English output is unchanged.
    Non-ISO input is returned as-is - the renderer must never crash on a
    malformed stored date; the validation rules report those separately.

    Args:
        iso: The stored date string.
        locale: A supported PDF locale.

    Returns:
        The formatted date, or ``iso`` unchanged when unparseable.
    """
    try:
        parsed = date.fromisoformat((iso or "").strip()[:10])
    except ValueError:
        return iso
    return parsed.strftime(tr(locale, "date_format"))
