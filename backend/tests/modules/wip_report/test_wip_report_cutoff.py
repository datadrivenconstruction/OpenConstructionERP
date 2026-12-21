# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""A WIP schedule without an explicit date uses one UTC cut-off for every row and its header."""

from __future__ import annotations

import uuid
from datetime import date
from typing import Any

import pytest

from app.modules.wip_report import service as wip_service
from app.modules.wip_report.service import WipReportService


class _Session:
    def __init__(self, ids: list[uuid.UUID]) -> None:
        self._ids = ids

    async def execute(self, _stmt: Any) -> Any:
        ids = self._ids

        class _Result:
            def scalars(self_inner) -> Any:  # noqa: N805
                class _S:
                    def all(self_s) -> list[uuid.UUID]:  # noqa: N805
                        return ids

                return _S()

        return _Result()


@pytest.mark.asyncio
async def test_rows_and_header_share_one_utc_cut_off(monkeypatch: pytest.MonkeyPatch) -> None:
    fixed = date(2026, 12, 31)
    monkeypatch.setattr(wip_service, "utc_today", lambda: fixed)
    seen: list[date | None] = []

    async def _row(self: WipReportService, project_id: uuid.UUID, as_of: date | None = None) -> dict[str, Any]:
        seen.append(as_of)
        return {"contract_value": 1, "cost_to_date": 0, "currency": "EUR"}

    monkeypatch.setattr(WipReportService, "row", _row)
    monkeypatch.setattr(wip_service.logic, "totals_by_currency", lambda rows: {})
    svc = WipReportService.__new__(WipReportService)
    svc.session = _Session([uuid.uuid4(), uuid.uuid4()])  # type: ignore[assignment]

    data = await svc.portfolio(None)

    # Rows used to receive None and each pick date.today() (server zone) on its own.
    assert seen == [fixed, fixed]
    assert data["as_of"] == fixed
