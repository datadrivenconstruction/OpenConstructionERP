# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""A field a register saves and its response schema declares reaches the response.

The builders list their fields by hand, so a column added later reads back as
null although it was saved. Every shared field is compared here instead.
"""

from __future__ import annotations

import sys
import uuid
from collections.abc import Callable
from datetime import UTC, date, datetime
from decimal import Decimal
from types import SimpleNamespace
from typing import Any, get_type_hints

import pytest
from pydantic import BaseModel
from sqlalchemy import JSON, inspect

from app.database import GUID
from app.modules.bim_hub.models import BIMElementGroup
from app.modules.bim_hub.service import BIMHubService
from app.modules.changeorders import router as changeorders
from app.modules.changeorders.models import ChangeOrder
from app.modules.commissioning import router as commissioning
from app.modules.commissioning.models import CxChecklist, CxSystem
from app.modules.documents import router as documents
from app.modules.documents.models import ProjectPhoto
from app.modules.dwg_takeoff import router as dwg_takeoff
from app.modules.dwg_takeoff.models import DwgAnnotation
from app.modules.field_time import router as field_time
from app.modules.field_time.models import FieldTimesheetLine
from app.modules.inspections import router as inspections
from app.modules.inspections.models import QualityInspection
from app.modules.markups import router as markups
from app.modules.markups.models import Markup
from app.modules.ncr import router as ncr
from app.modules.ncr.models import NCR
from app.modules.punchlist import router as punchlist
from app.modules.punchlist.models import PunchItem
from app.modules.rfi import router as rfi
from app.modules.rfi.models import RFI
from app.modules.safety import router as safety
from app.modules.safety.models import SafetyIncident
from app.modules.tasks import router as tasks
from app.modules.tasks.models import Task
from app.modules.tendering import router as tendering
from app.modules.tendering.models import TenderBid, TenderPackage

BUILDERS: list[tuple[type, Callable[[Any], BaseModel]]] = [
    (NCR, ncr._to_response),
    (PunchItem, punchlist._item_to_response),
    (QualityInspection, inspections._to_response),
    (RFI, rfi._to_response),
    (SafetyIncident, safety._incident_to_response),
    (ChangeOrder, changeorders._order_to_response),
    (ChangeOrder, changeorders._order_to_with_items),
    (ProjectPhoto, documents._photo_to_response),
    (FieldTimesheetLine, field_time._line_to_response),
    (CxSystem, commissioning._system_to_response),
    (CxChecklist, commissioning._checklist_to_response),
    (TenderBid, tendering._bid_to_response),
    (TenderPackage, tendering._package_with_bids),
    (Task, tasks._to_response),
    (Markup, markups._markup_to_response),
    (DwgAnnotation, dwg_takeoff._annotation_to_response),
    (BIMElementGroup, BIMHubService._group_to_response),
]


def _sample(column: Any) -> Any:
    if isinstance(column.type, GUID):
        return uuid.UUID(int=7)
    if isinstance(column.type, JSON):
        return []
    kind = getattr(column.type, "impl_instance", column.type).python_type
    return {
        str: "7",
        bool: True,
        int: 7,
        float: 7.0,
        Decimal: Decimal("7"),
        datetime: datetime(2026, 1, 2, tzinfo=UTC),
        date: date(2026, 1, 2),
    }[kind]


@pytest.mark.parametrize(("model", "build"), BUILDERS, ids=lambda v: getattr(v, "__name__", ""))
def test_every_shared_field_is_passed(
    model: type, build: Callable[[Any], BaseModel], monkeypatch: pytest.MonkeyPatch
) -> None:
    row = {attr.key: _sample(attr.columns[0]) for attr in inspect(model).column_attrs}
    row |= {"items": [], "bids": []}
    schema = get_type_hints(build)["return"]
    # Record what is passed: sample values need not satisfy the schema's own formats.
    passed: dict[str, Any] = {}
    monkeypatch.setattr(sys.modules[build.__module__], schema.__name__, lambda **fields: passed.update(fields))
    build(SimpleNamespace(**row))
    shared = {name for name in schema.model_fields if name in row or f"{name}_" in row}
    assert {name for name in shared if not passed.keys() & {name, f"{name}_"}} == set()


def test_the_values_named_by_the_reports_survive() -> None:
    where, anchor = uuid.uuid4(), {"kind": "sheet"}
    incident = SafetyIncident(
        id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        incident_number="INC-1",
        title="Fall from ladder",
        incident_date="2026-01-02",
        incident_type="injury",
        severity="minor",
        description="d",
        days_lost=0,
        reported_to_regulator=False,
        status="reported",
        osha_recordable=True,
        osha_case_number="26-001",
        days_away=4,
        days_restricted=2,
        root_cause_tags=["access"],
        metadata_={},
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )
    out = safety._incident_to_response(incident)
    assert (out.title, out.osha_recordable, out.osha_case_number) == ("Fall from ladder", True, "26-001")
    assert (out.days_away, out.days_restricted, out.root_cause_tags) == (4, 2, ["access"])

    report = NCR(
        id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        ncr_number="NCR-1",
        title="t",
        description="d",
        ncr_type="material",
        severity="minor",
        status="identified",
        location_id=where,
        package_ref="PK-7",
        location_anchor=anchor,
        linked_document_ids=["doc"],
        metadata_={},
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )
    seen = ncr._to_response(report)
    assert (seen.location_id, seen.package_ref) == (where, "PK-7")
    assert (seen.location_anchor, seen.linked_document_ids) == (anchor, ["doc"])
