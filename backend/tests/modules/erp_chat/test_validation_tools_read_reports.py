# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The two chat validation tools read the reports a project really has (issue #959).

``ValidationReportRepository.list_for_project`` returns a plain list. Both
handlers unpacked it as ``(items, total)``, so every call failed, with none, one
or many reports. The real repository runs here: a stub would hide the mismatch.
"""

from __future__ import annotations

import uuid

import pytest

from app.modules.erp_chat import tools
from app.modules.validation.models import ValidationReport
from tests._pg import transactional_session

HANDLERS = [tools.handle_get_validation_results, tools.handle_run_validation]


@pytest.fixture(autouse=True)
def _open_project(monkeypatch) -> None:
    async def allow(session, project_id, user_id) -> None:  # noqa: ANN001
        return None

    monkeypatch.setattr(tools, "_require_project_access", allow)


def _report(project_id: uuid.UUID) -> ValidationReport:
    return ValidationReport(
        project_id=project_id,
        target_type="boq",
        target_id=str(uuid.uuid4()),
        rule_set="boq_quality",
        status="warnings",
        score="0.9",
        total_rules=10,
        passed_count=9,
        warning_count=1,
        error_count=0,
        results=[],
    )


@pytest.mark.parametrize("handler", HANDLERS)
@pytest.mark.parametrize("stored", [0, 1, 2, 3, 12])
async def test_any_number_of_reports_is_listed(handler, stored: int) -> None:
    project_id = uuid.uuid4()
    async with transactional_session(disable_fks=True) as session:
        session.add_all([_report(project_id) for _ in range(stored)])
        session.add(_report(uuid.uuid4()))
        await session.flush()
        result = await handler(session, {"project_id": str(project_id)}, "user-1")

    assert result["renderer"] == "validation_dashboard", result["summary"]
    limit = 10 if handler is tools.handle_get_validation_results else 5
    assert len(result["data"]["reports"]) == min(stored, limit)
    if stored:
        assert result["data"]["total"] == stored
        assert result["data"]["reports"][0]["status"] == "warnings"
    else:
        assert "No validation reports" in result["summary"]
