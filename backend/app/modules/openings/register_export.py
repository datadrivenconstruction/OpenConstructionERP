# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The approved opening register, in the reader's language, as a workbook or a PDF.

Strings live in ``backend/locales/<code>.json`` under ``document_forms.opening_register``;
a key a language has not translated reads English. The builder is pure.
"""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal
from typing import Any

from app.core.document_forms_i18n import register_form_catalogue
from app.core.register_export import ProjectHeader, RegisterColumn, RegisterDocument, export_filename

__all__ = ["CATALOGUE", "opening_register", "opening_register_filename", "resolve_register_locale"]

CATALOGUE = register_form_catalogue("opening_register")


def resolve_register_locale(locale_param: str | None, accept_language: str | None) -> str:
    """``?locale=``, then ``Accept-Language``, then English."""
    return CATALOGUE.resolve(locale_param, accept_language)


def opening_register_filename(locale: str, extension: str) -> str:
    return export_filename(CATALOGUE.tr(locale, "register_filename"), "opening_register", extension)


def _num(value: Any) -> str:
    if value is None:
        return "?"
    if isinstance(value, Decimal):
        return format(value.normalize(), "f")
    return str(value)


def _size(item: Any) -> str:
    if getattr(item, "shape", "rect") == "round":
        text = f"Ø{_num(item.diameter_mm)}"
    else:
        text = f"{_num(item.width_mm)} x {_num(item.height_mm)}"
    if item.clearance_mm:
        text += f" (+{_num(item.clearance_mm)})"
    return text


def _label(group: str, code: Any, locale: str) -> str:
    key = str(code or "").strip().lower()
    return CATALOGUE.labels.get(group, {}).get(locale, {}).get(key) or key.replace("_", " ")


def _xyz(item: Any) -> str:
    if item.x is None or item.y is None:
        return ""
    return f"{item.x:.2f}, {item.y:.2f}, {(item.z or 0):.2f}"


def opening_register(
    openings: Sequence[Any],
    *,
    project: ProjectHeader,
    locale: str = "en",
    generated: str = "",
) -> RegisterDocument:
    """Describe the register of approved openings, grouped by level and host element by the caller's order."""
    locale = CATALOGUE.normalize(locale)
    tr = CATALOGUE.tr
    columns = [
        RegisterColumn(tr(locale, "col_number"), weight=1.0, xlsx_width=12, nobreak=True),
        RegisterColumn(tr(locale, "col_level"), weight=1.0, xlsx_width=14),
        RegisterColumn(tr(locale, "col_host"), weight=2.2, xlsx_width=32, wrap=True),
        RegisterColumn(tr(locale, "col_title"), weight=2.6, xlsx_width=40, wrap=True),
        RegisterColumn(tr(locale, "col_system"), weight=1.1, xlsx_width=14),
        RegisterColumn(tr(locale, "col_size"), weight=1.3, xlsx_width=18, nobreak=True),
        RegisterColumn(tr(locale, "col_fire"), weight=1.0, xlsx_width=14),
        RegisterColumn(tr(locale, "col_seal"), weight=1.6, xlsx_width=24, wrap=True),
        RegisterColumn(tr(locale, "status"), weight=1.1, xlsx_width=16),
        RegisterColumn(tr(locale, "col_decided"), kind="date", weight=1.1, xlsx_width=14),
        RegisterColumn(tr(locale, "col_requesting"), weight=1.2, xlsx_width=16, pdf=False),
        RegisterColumn(tr(locale, "col_host_stable_id"), weight=1.0, xlsx_width=28, pdf=False),
        RegisterColumn(tr(locale, "col_coordinates"), weight=1.0, xlsx_width=24, pdf=False),
    ]
    rows = [
        [
            item.number,
            item.level or "",
            item.host_element_name or item.host_stable_id or "",
            item.title,
            _label("system", item.penetrating_system, locale),
            _size(item),
            item.fire_rating_required or "",
            item.seal_system or "",
            _label("status", item.status, locale),
            item.decided_at.date() if item.decided_at else None,
            item.requesting_discipline or "",
            item.host_stable_id or "",
            _xyz(item),
        ]
        for item in openings
    ]
    return RegisterDocument(
        title=tr(locale, "register_title"),
        columns=columns,
        rows=rows,
        details=CATALOGUE.register_details(locale, project, count=len(rows)),
        locale=locale,
        number_style=project.number_style,
        generated=generated,
        empty_text=tr(locale, "empty_register"),
        sheet_title="Openings" if locale == "en" else tr(locale, "register_title"),
        **CATALOGUE.furniture(locale, project),
    )
