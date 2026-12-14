# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
"""EAC and the capacity CSV."""

from __future__ import annotations

import csv
import io
from datetime import UTC, datetime
from decimal import Decimal

from app.modules.resources.capacity_export import capacity_csv, estimate_at_completion


def test_eac_is_actual_plus_etc() -> None:
    assert estimate_at_completion(Decimal("80"), Decimal("40")) == Decimal("120")
    assert estimate_at_completion(None, Decimal("40")) == Decimal("40")


def _payload(name: str) -> dict:
    return {
        "buckets": [{"index": 0, "start": datetime(2026, 12, 7, tzinfo=UTC), "label": "W50"}],
        "resources": [
            {
                "code": "R1",
                "name": name,
                "resource_type": "person",
                "cells": [
                    {
                        "bucket_index": 0,
                        "allocation_percent": 120,
                        "capacity_percent": 80,
                        "over_allocated": True,
                        "overload_days": 2,
                        "available_days": 4,
                        "projects": [{"project_name": "A", "allocation_percent": 120}],
                    }
                ],
            }
        ],
    }


def test_csv_rows_match_grid_and_formulas_are_neutralised() -> None:
    rows = list(csv.reader(io.StringIO(capacity_csv(_payload("=cmd|' /C calc'!A0")))))
    assert len(rows) == 2
    assert rows[1][1].startswith("'=")
    assert rows[1][5] == "120" and rows[1][6] == "80" and rows[1][7] == "yes"
    assert rows[1][10] == "A 120%"
