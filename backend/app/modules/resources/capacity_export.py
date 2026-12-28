# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
"""CSV and Excel form of the portfolio capacity grid, built from the same rows."""

from __future__ import annotations

import csv
import io
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from app.core.csv_safety import neutralise_formula
from app.core.register_export import (
    FORM_FURNITURE,
    DocumentCatalogue,
    RegisterColumn,
    RegisterDocument,
    build_register_xlsx,
)

CSV_COLUMNS = (
    "resource_code",
    "resource_name",
    "resource_type",
    "bucket",
    "bucket_start",
    "allocation_percent",
    "capacity_percent",
    "over_allocated",
    "overload_days",
    "available_days",
    "projects",
)

CATALOGUE = DocumentCatalogue(
    {
        "en": {
            "title": "Capacity Planning",
            "period": "Period",
            "as_of": "As of",
            "resource_code": "Code",
            "resource_name": "Resource",
            "resource_type": "Type",
            "bucket": "Period",
            "bucket_start": "Starts on",
            "allocation_percent": "Booked (%)",
            "capacity_percent": "Capacity (%)",
            "over_allocated": "Over-allocated",
            "overload_days": "Overloaded days",
            "available_days": "Available days",
            "projects": "Projects",
            "restricted": "Restricted project",
            "inactive": "Inactive project",
            "unassigned": "Unassigned",
        },
        "de": {
            "title": "Kapazitätsplanung",
            "period": "Zeitraum",
            "as_of": "Stand",
            "resource_code": "Code",
            "resource_name": "Ressource",
            "resource_type": "Art",
            "bucket": "Abschnitt",
            "bucket_start": "Beginnt am",
            "allocation_percent": "Gebucht (%)",
            "capacity_percent": "Kapazität (%)",
            "over_allocated": "Überbucht",
            "overload_days": "Überlastete Tage",
            "available_days": "Verfügbare Tage",
            "projects": "Projekte",
            "restricted": "Projekt ohne Zugriff",
            "inactive": "Inaktives Projekt",
            "unassigned": "Ohne Projekt",
        },
        "ru": {
            "title": "Планирование загрузки",
            "period": "Период",
            "as_of": "По состоянию на",
            "resource_code": "Код",
            "resource_name": "Ресурс",
            "resource_type": "Тип",
            "bucket": "Интервал",
            "bucket_start": "Начало",
            "allocation_percent": "Загрузка (%)",
            "capacity_percent": "Доступность (%)",
            "over_allocated": "Перегрузка",
            "overload_days": "Дней с перегрузкой",
            "available_days": "Доступных дней",
            "projects": "Проекты",
            "restricted": "Проект без доступа",
            "inactive": "Неактивный проект",
            "unassigned": "Без проекта",
        },
        "tr": {
            "title": "Kapasite Planlama",
            "period": "Dönem",
            "as_of": "Durum tarihi",
            "resource_code": "Kod",
            "resource_name": "Kaynak",
            "resource_type": "Tür",
            "bucket": "Aralık",
            "bucket_start": "Başlangıç",
            "allocation_percent": "Ayrılan (%)",
            "capacity_percent": "Kapasite (%)",
            "over_allocated": "Aşırı yüklü",
            "overload_days": "Aşırı yüklü gün",
            "available_days": "Uygun gün",
            "projects": "Projeler",
            "restricted": "Erişim dışı proje",
            "inactive": "Etkin olmayan proje",
            "unassigned": "Projesiz",
        },
    },
    {
        "type": {
            "en": {"person": "Person", "crew": "Crew", "equipment": "Equipment", "subcontractor": "Subcontractor"},
            "de": {"person": "Person", "crew": "Kolonne", "equipment": "Gerät", "subcontractor": "Nachunternehmer"},
            "ru": {"person": "Сотрудник", "crew": "Бригада", "equipment": "Техника", "subcontractor": "Субподрядчик"},
            "tr": {"person": "Kişi", "crew": "Ekip", "equipment": "Ekipman", "subcontractor": "Alt yüklenici"},
        }
    },
    furniture=FORM_FURNITURE,
)


def _project_label(share: dict[str, Any], tr: Callable[[str], str]) -> str:
    if share.get("masked"):
        return tr("restricted")
    if share.get("inactive"):
        return tr("inactive")
    if "project_id" in share and share["project_id"] is None:
        return tr("unassigned")
    return str(share["project_name"])


def capacity_rows(payload: dict[str, Any], tr: Callable[[str], str]) -> list[list[Any]]:
    """One raw row per resource and bucket, in ``CSV_COLUMNS`` order; both file formats write these."""
    buckets = {b["index"]: b for b in payload["buckets"]}
    rows: list[list[Any]] = []
    for row in payload["resources"]:
        for cell in row["cells"]:
            b = buckets.get(cell["bucket_index"], {})
            rows.append(
                [
                    row["code"],
                    row["name"],
                    row["resource_type"],
                    b.get("label", ""),
                    b.get("start"),
                    cell["allocation_percent"],
                    cell.get("capacity_percent"),
                    bool(cell.get("over_allocated")),
                    cell.get("overload_days", 0),
                    cell.get("available_days", 0),
                    "; ".join(f"{_project_label(p, tr)} {p['allocation_percent']}%" for p in cell.get("projects", [])),
                ]
            )
    return rows


def _csv_value(value: Any) -> Any:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, datetime):
        return value.isoformat()
    return neutralise_formula(value)


def capacity_csv(payload: dict[str, Any]) -> str:
    """One row per resource and bucket, same numbers as the on-screen grid."""
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\r\n")
    w.writerow(CSV_COLUMNS)
    for row in capacity_rows(payload, lambda key: CATALOGUE.tr("en", key)):
        w.writerow([_csv_value(v) for v in row])
    return out.getvalue()


_KINDS = {
    "bucket_start": ("date", 13.0),
    "allocation_percent": ("count", 12.0),
    "capacity_percent": ("count", 12.0),
    "overload_days": ("count", 12.0),
    "available_days": ("count", 12.0),
    "resource_name": ("text", 28.0),
    "projects": ("text", 48.0),
}


def capacity_xlsx(payload: dict[str, Any], *, locale: str = "en", as_of: datetime | None = None) -> bytes:
    """The same rows as a workbook: numbers as numbers, the period and the as-of time above the table."""
    lang = CATALOGUE.normalize(locale)

    def tr(key: str) -> str:
        return CATALOGUE.tr(lang, key)

    type_index, over_index = CSV_COLUMNS.index("resource_type"), CSV_COLUMNS.index("over_allocated")
    rows = capacity_rows(payload, tr)
    for row in rows:
        row[type_index] = CATALOGUE.label("type", row[type_index], lang)
        row[over_index] = CATALOGUE.yes_no(row[over_index], lang)
    date_format = tr("date_format")
    # The window ends at an exclusive instant; people read the last day it covers.
    last_day = payload["end"] - timedelta(microseconds=1)
    period = f"{payload['start'].strftime(date_format)} - {last_day.strftime(date_format)}"
    document = RegisterDocument(
        title=tr("title"),
        columns=[
            RegisterColumn(tr(key), kind=_KINDS.get(key, ("text", 16.0))[0], xlsx_width=_KINDS.get(key, ("", 16.0))[1])
            for key in CSV_COLUMNS
        ],
        rows=rows,
        details=[
            (tr("period"), period),
            (tr("as_of"), (as_of or datetime.now(tz=UTC)).strftime(tr("datetime_format"))),
        ],
        locale=lang,
        date_format=date_format,
    )
    return build_register_xlsx(document).getvalue()
