"""The log entries answer their extra fields as metadata as well as metadata_."""

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace

from app.modules.fieldreports.schemas import SiteEquipmentLogResponse


def test_equipment_log_answers_both_names() -> None:
    now = datetime.now(UTC)
    row = SimpleNamespace(
        id=uuid.uuid4(),
        field_report_id=uuid.uuid4(),
        equipment_description="Crane",
        equipment_type=None,
        hours_operational="1",
        hours_standby="0",
        hours_breakdown="0",
        operator_name=None,
        metadata_={"a": 1},
        created_at=now,
        updated_at=now,
    )

    answer = SiteEquipmentLogResponse.model_validate(row).model_dump(mode="json", by_alias=True)

    assert answer["metadata"] == answer["metadata_"] == {"a": 1}
