# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""A takeoff link states the quantity in the position's unit, or refuses with a 422 the user can read."""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
import pytest_asyncio
from fastapi import HTTPException

from app.modules.boq.link_quantity import (
    DIMENSION,
    LUMP_SUM,
    UNKNOWN_UNIT,
    LinkUnitMismatchError,
    resolve_link_quantity,
)
from app.modules.boq.models import BOQ, Position
from app.modules.dwg_takeoff.models import DwgAnnotation, DwgDrawing, DwgEntityGroup
from app.modules.dwg_takeoff.schemas import GroupBoqLinkRequest
from app.modules.dwg_takeoff.service import DwgTakeoffService
from app.modules.takeoff.models import TakeoffMeasurement
from app.modules.takeoff.service import TakeoffService
from tests._pg import transactional_session

# ── The rule ────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("value", "measured", "unit", "expected"),
    [
        ("586", "sq ft", "m2", "54.4412"),
        ("54.441233", "m2", "ft2", "586.0000"),
        ("54.441233", "m²", "sqft", "586.0000"),
        ("100", "ft", "m", "30.4800"),
        ("30.48", "m", "ft", "100.0000"),
        ("30.48", "m", "lf", "100.0000"),
        ("7.5", "m", "lm", "7.5"),
        ("12.345678", "m2", "M²", "12.345678"),
        ("3", "pcs", "ea", "3"),
    ],
)
def test_same_dimension_is_restated_in_the_position_unit(value, measured, unit, expected) -> None:
    linked = resolve_link_quantity(Decimal(value), measured, unit)
    assert linked.quantity == Decimal(expected)
    assert linked.unit == unit


@pytest.mark.parametrize(
    ("measured", "unit", "reason"),
    [
        ("m2", "m", DIMENSION),
        ("pcs", "m3", DIMENSION),
        ("m", "kg", DIMENSION),
        ("m2", "lsum", LUMP_SUM),
        ("pcs", "Lump sum", LUMP_SUM),
        ("m2", "set", UNKNOWN_UNIT),
        (None, "m2", UNKNOWN_UNIT),
        (None, "", UNKNOWN_UNIT),
    ],
)
def test_what_the_position_cannot_hold_is_refused(measured, unit, reason) -> None:
    with pytest.raises(LinkUnitMismatchError) as exc:
        resolve_link_quantity(1, measured, unit)
    assert exc.value.reason == reason


def test_a_line_without_a_unit_takes_the_measured_one() -> None:
    linked = resolve_link_quantity(Decimal("5"), "m2", " ")
    assert (linked.quantity, linked.unit) == (Decimal("5"), "m2")


# ── The endpoints' services ─────────────────────────────────────────────────


@pytest_asyncio.fixture
async def session():
    async with transactional_session() as s:
        yield s


async def _project(session) -> uuid.UUID:
    from app.modules.projects.models import Project
    from app.modules.users.models import User

    user = User(email=f"link-units-{uuid.uuid4().hex[:8]}@test.io", hashed_password="x", full_name="Units")
    session.add(user)
    await session.flush()
    project = Project(name="Link units", owner_id=user.id)
    session.add(project)
    await session.flush()
    return project.id


async def _position(session, project_id: uuid.UUID, unit: str, **extra) -> uuid.UUID:
    boq = BOQ(project_id=project_id, name="Bill")
    session.add(boq)
    await session.flush()
    fields = {"quantity": "7", "unit_rate": "10", "total": "70", **extra}
    row = Position(boq_id=boq.id, ordinal="01.001", description="Line", unit=unit, **fields)
    session.add(row)
    await session.flush()
    return row.id


async def _read(session, position_id: uuid.UUID) -> Position:
    row = await session.get(Position, position_id)
    await session.refresh(row)
    return row


async def _measurement(session, project_id, **fields) -> TakeoffMeasurement:
    row = TakeoffMeasurement(project_id=project_id, **fields)
    session.add(row)
    await session.flush()
    return row


async def _drawing(session, project_id) -> uuid.UUID:
    row = DwgDrawing(project_id=project_id, name="d", filename="d.dwg", file_format="dwg", file_path="x")
    session.add(row)
    await session.flush()
    return row.id


async def _annotation(session, project_id, value: str, unit: str) -> DwgAnnotation:
    row = DwgAnnotation(
        project_id=project_id,
        drawing_id=await _drawing(session, project_id),
        annotation_type="text_pin",
        geometry={"points": []},
        measurement_value=Decimal(value),
        measurement_unit=unit,
    )
    session.add(row)
    await session.flush()
    return row


@pytest.mark.asyncio
async def test_pdf_push_converts_into_the_position_unit(session) -> None:
    project_id = await _project(session)
    position_id = await _position(session, project_id, "ft2")
    area = await _measurement(
        session, project_id, type="area", measurement_value=Decimal("54.441233"), measurement_unit="m2"
    )
    await TakeoffService(session).link_measurement_to_boq(area.id, str(position_id), existing=area, push_quantity=True)
    row = await _read(session, position_id)
    assert (Decimal(row.quantity), row.unit, Decimal(row.total)) == (Decimal("586"), "ft2", Decimal("5860"))


@pytest.mark.asyncio
@pytest.mark.parametrize("unit", ["m", "m3", "lsum"])
async def test_pdf_push_into_another_dimension_is_a_422_and_links_nothing(session, unit) -> None:
    project_id = await _project(session)
    position_id = await _position(session, project_id, unit)
    area = await _measurement(session, project_id, type="area", measurement_value=Decimal("586"), measurement_unit="m2")
    with pytest.raises(HTTPException) as exc:
        await TakeoffService(session).link_measurement_to_boq(
            area.id, str(position_id), existing=area, push_quantity=True
        )
    assert exc.value.status_code == 422
    assert "01.001" in exc.value.detail
    assert "create a new one" in exc.value.detail
    assert Decimal((await _read(session, position_id)).quantity) == Decimal("7")
    await session.refresh(area)
    assert area.linked_boq_position_id is None


@pytest.mark.asyncio
async def test_pdf_push_multiplies_by_the_line_factor(session) -> None:
    project_id = await _project(session)
    position_id = await _position(
        session, project_id, "ft2", quantity="110", net_quantity="100", quantity_factor="1.1", total="1100"
    )
    area = await _measurement(
        session, project_id, type="area", measurement_value=Decimal("54.441233"), measurement_unit="m2"
    )
    await TakeoffService(session).link_measurement_to_boq(area.id, str(position_id), existing=area, push_quantity=True)
    row = await _read(session, position_id)
    assert Decimal(row.net_quantity) == Decimal("586")
    assert Decimal(row.quantity) == Decimal("644.6")
    assert Decimal(row.total) == Decimal("6446")


@pytest.mark.asyncio
async def test_a_priced_line_without_a_unit_takes_the_measured_unit(session) -> None:
    project_id = await _project(session)
    position_id = await _position(session, project_id, "")
    run = await _measurement(
        session, project_id, type="distance", measurement_value=Decimal("12.5"), measurement_unit="m"
    )
    await TakeoffService(session).link_measurement_to_boq(run.id, str(position_id), existing=run, push_quantity=True)
    row = await _read(session, position_id)
    assert (Decimal(row.quantity), row.unit) == (Decimal("12.5"), "m")


@pytest.mark.asyncio
async def test_a_section_header_takes_no_quantity(session) -> None:
    project_id = await _project(session)
    position_id = await _position(session, project_id, "section", quantity="0", unit_rate="0", total="0")
    run = await _measurement(
        session, project_id, type="distance", measurement_value=Decimal("12.5"), measurement_unit="m"
    )
    with pytest.raises(HTTPException) as exc:
        await TakeoffService(session).link_measurement_to_boq(
            run.id, str(position_id), existing=run, push_quantity=True
        )
    assert exc.value.status_code == 422


@pytest.mark.asyncio
async def test_dwg_push_converts_or_refuses(session) -> None:
    project_id = await _project(session)
    feet = await _position(session, project_id, "ft")
    length = await _annotation(session, project_id, "30.48", "m")
    await DwgTakeoffService(session).link_annotation_to_boq(length.id, str(feet), push_quantity=True)
    assert Decimal((await _read(session, feet)).quantity) == Decimal("100")

    metres = await _position(session, project_id, "m")
    area = await _annotation(session, project_id, "586", "m2")
    with pytest.raises(HTTPException) as exc:
        await DwgTakeoffService(session).link_annotation_to_boq(area.id, str(metres), push_quantity=True)
    assert exc.value.status_code == 422
    assert Decimal((await _read(session, metres)).quantity) == Decimal("7")
    await session.refresh(area)
    assert area.linked_boq_position_id is None


@pytest.mark.asyncio
async def test_dwg_group_link_follows_the_same_rule(session) -> None:
    project_id = await _project(session)
    group = DwgEntityGroup(drawing_id=await _drawing(session, project_id), name="G", entity_ids=["1", "2"])
    session.add(group)
    await session.flush()
    service = DwgTakeoffService(session)

    square_feet = await _position(session, project_id, "ft2")
    linked = await service.link_group_to_boq(
        group.id, GroupBoqLinkRequest(position_id=str(square_feet), quantity=Decimal("54.441233"), unit="m2")
    )
    row = await _read(session, square_feet)
    assert (Decimal(row.quantity), row.unit) == (Decimal("586"), "ft2")
    assert linked.metadata_["linked_boq_position_id"] == str(square_feet)

    metres = await _position(session, project_id, "m")
    with pytest.raises(HTTPException) as exc:
        await service.link_group_to_boq(
            group.id, GroupBoqLinkRequest(position_id=str(metres), quantity=Decimal("586"), unit="m2")
        )
    assert exc.value.status_code == 422
    row = await _read(session, metres)
    assert (Decimal(row.quantity), row.unit) == (Decimal("7"), "m")


@pytest.mark.asyncio
async def test_what_the_dwg_services_return_can_be_serialized(session) -> None:
    """The routers build the response synchronously, so nothing returned may be expired."""
    from app.modules.dwg_takeoff.router import _annotation_to_response, _group_to_response

    project_id = await _project(session)
    metres = await _position(session, project_id, "m")
    length = await _annotation(session, project_id, "5", "m")
    service = DwgTakeoffService(session)
    item = await service.link_annotation_to_boq(length.id, str(metres), push_quantity=True)
    assert _annotation_to_response(item).linked_boq_position_id == str(metres)

    group = DwgEntityGroup(drawing_id=await _drawing(session, project_id), name="G", entity_ids=["1"])
    session.add(group)
    await session.flush()
    request = GroupBoqLinkRequest(position_id=str(metres), quantity=Decimal("6"), unit="m")
    assert _group_to_response(await service.link_group_to_boq(group.id, request)).entity_ids == ["1"]
