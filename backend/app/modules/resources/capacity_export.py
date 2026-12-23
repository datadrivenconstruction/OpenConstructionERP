# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
"""Effort forecast (EAC) and the CSV form of the portfolio capacity grid."""

from __future__ import annotations

import csv
import io
from decimal import Decimal
from typing import Any

from app.core.csv_safety import neutralise_formula


def estimate_at_completion(actual_h: Decimal | None, etc_h: Decimal | None) -> Decimal:
    """EAC = actual + estimate to complete; missing parts count as zero."""
    return (actual_h or Decimal("0")) + (etc_h or Decimal("0"))


def _project_label(share: dict[str, Any]) -> str:
    if share.get("masked"):
        return "Restricted project"
    if share.get("inactive"):
        return "Inactive project"
    return str(share["project_name"])


def capacity_csv(payload: dict[str, Any]) -> str:
    """One row per resource and bucket, same numbers as the on-screen grid."""
    buckets = {b["index"]: b for b in payload["buckets"]}
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\r\n")
    w.writerow(
        [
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
        ]
    )
    for row in payload["resources"]:
        for cell in row["cells"]:
            b = buckets.get(cell["bucket_index"], {})
            cap = cell.get("capacity_percent")
            projects = "; ".join(f"{_project_label(p)} {p['allocation_percent']}%" for p in cell.get("projects", []))
            w.writerow(
                [
                    neutralise_formula(v)
                    for v in (
                        row["code"],
                        row["name"],
                        row["resource_type"],
                        b.get("label", ""),
                        b["start"].isoformat() if b.get("start") else "",
                        cell["allocation_percent"],
                        "" if cap is None else cap,
                        "yes" if cell.get("over_allocated") else "no",
                        cell.get("overload_days", 0),
                        cell.get("available_days", 0),
                        projects,
                    )
                ]
            )
    return out.getvalue()
