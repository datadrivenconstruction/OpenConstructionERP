"""Matrix xlsx export and the read-permission gate on the set exports."""

from __future__ import annotations

import io
import uuid

import openpyxl

from app.modules.requirements.excel_io import export_matrix_xlsx
from app.modules.requirements.router import router


def test_matrix_workbook_has_one_column_per_deliverable_type() -> None:
    sid = uuid.uuid4()
    payload = {
        "deliverable_types": ["model", "drawing"],
        "rows": [
            {
                "requirement_set_id": sid,
                "entity": "Wall",
                "attribute": "FireRating",
                "priority": "must",
                "coverage_pct": 50.0,
                "cells": {
                    "model": {"status": "accepted", "lod": "300", "loi": "3"},
                    "drawing": {"status": "missing", "lod": None, "loi": None},
                },
            }
        ],
    }
    wb = openpyxl.load_workbook(io.BytesIO(export_matrix_xlsx(payload, {sid: "Set A"})))
    rows = list(wb.active.iter_rows(values_only=True))
    assert rows[0] == ("set", "entity", "attribute", "priority", "model", "drawing", "coverage_pct")
    assert rows[1] == ("Set A", "Wall", "FireRating", "must", "accepted [300/3]", "missing", 50.0)


def _perms(path_part: str) -> set[str]:
    out: set[str] = set()
    for route in router.routes:
        if path_part in getattr(route, "path", ""):
            for dep in route.dependant.dependencies:
                perm = getattr(dep.call, "permission", None)
                if perm:
                    out.add(perm)
    return out


def test_set_exports_require_read_permission() -> None:
    for part in ("/{set_id}/export/", "/{set_id}/export.{ext}", "/matrix/export.xlsx"):
        assert "requirements.read" in _perms(part), part
