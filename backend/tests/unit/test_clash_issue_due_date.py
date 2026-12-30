"""A clash issue with a due date can be answered."""

import uuid
from datetime import UTC, date, datetime
from types import SimpleNamespace

from app.modules.clash.schemas import ClashIssueRead


def test_a_filled_due_date_is_answered_as_an_iso_day() -> None:
    now = datetime.now(UTC)
    issue = SimpleNamespace(
        id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        signature_hash="abc",
        status="new",
        first_seen_run_id=uuid.uuid4(),
        last_seen_run_id=uuid.uuid4(),
        resolved_run_id=None,
        missing_run_count=0,
        assignee_id=None,
        due_date=date(2026, 3, 5),
        priority="medium",
        server_assigned_id="",
        tags=[],
        signature_quality="strong",
        created_at=now,
        updated_at=now,
    )

    assert ClashIssueRead.model_validate(issue).due_date == "2026-03-05"
