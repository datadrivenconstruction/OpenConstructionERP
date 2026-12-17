"""A bill position created from or linked to a takeoff measurement follows it.

Worked example (imperial landscape bid): a lawn drawn as 34.5232 m2 goes into
the bill as 371.6043 sq ft, linked. The page is recalibrated and the lawn
becomes four times larger: the linked position moves to 1,486.4172 sq ft with
a history row. When the estimator typed their own quantity after the link,
the takeoff never overwrites it; the difference stays for them to confirm.
"""

from __future__ import annotations

import os
import tempfile
import uuid
from decimal import Decimal
from pathlib import Path

_PREVIOUS_DATA_DIR = os.environ.get("DATA_DIR")
_TMP_DIR = Path(tempfile.mkdtemp(prefix="oe-linked-follow-"))
os.environ["DATA_DIR"] = str(_TMP_DIR)

import pytest  # noqa: E402
import pytest_asyncio  # noqa: E402
from sqlalchemy import select  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncSession  # noqa: E402

import app.modules.boq.models  # noqa: E402, F401
import app.modules.boq.quantity_history_models  # noqa: E402, F401
import app.modules.projects.models  # noqa: E402, F401
import app.modules.takeoff.models  # noqa: E402, F401
import app.modules.users.models  # noqa: E402, F401
from app.modules.boq.measurement_link import (  # noqa: E402
    CHANGED,
    SKIPPED_OVERRIDDEN,
    MeasurementLinkService,
)
from app.modules.boq.models import BOQ, Position  # noqa: E402
from app.modules.boq.quantity_history_models import BOQQuantityHistory  # noqa: E402
from app.modules.takeoff.models import TakeoffMeasurement  # noqa: E402
from app.modules.takeoff.schemas import CreateBoqPositionFromMeasurementRequest  # noqa: E402
from app.modules.takeoff.service import TakeoffService  # noqa: E402

if _PREVIOUS_DATA_DIR is None:
    os.environ.pop("DATA_DIR", None)
else:
    os.environ["DATA_DIR"] = _PREVIOUS_DATA_DIR

from tests._pg import transactional_session  # noqa: E402

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def session():
    async with transactional_session() as s:
        yield s


async def _project(session: AsyncSession) -> uuid.UUID:
    from app.modules.projects.models import Project
    from app.modules.users.models import User

    user = User(email=f"follow-{uuid.uuid4().hex[:8]}@test.io", hashed_password="x", full_name="Follow")
    session.add(user)
    await session.flush()
    project = Project(name="Imperial landscape", owner_id=user.id)
    session.add(project)
    await session.flush()
    return project.id


async def _bill(session: AsyncSession, project_id: uuid.UUID) -> uuid.UUID:
    boq = BOQ(project_id=project_id, name="Bid schedule")
    session.add(boq)
    await session.flush()
    return boq.id


async def _lawn(session: AsyncSession, project_id: uuid.UUID) -> TakeoffMeasurement:
    row = TakeoffMeasurement(
        project_id=project_id,
        type="area",
        page=1,
        annotation="Lawn",
        measurement_value=Decimal("34.5232"),
        measurement_unit="m2",
    )
    session.add(row)
    await session.flush()
    return row


async def _created(session: AsyncSession) -> tuple[TakeoffMeasurement, Position]:
    project_id = await _project(session)
    boq_id = await _bill(session, project_id)
    lawn = await _lawn(session, project_id)
    position, quantity, unit = await TakeoffService(session).create_boq_position_from_measurement(
        lawn, CreateBoqPositionFromMeasurementRequest(boq_id=boq_id, unit="ft2")
    )
    assert unit == "ft2"
    assert Decimal(str(quantity)) == Decimal("371.6043")
    return lawn, position


async def _quantity(session: AsyncSession, position_id: uuid.UUID) -> Decimal:
    position = await session.get(Position, position_id)
    assert position is not None
    await session.refresh(position)
    return Decimal(position.quantity)


async def test_an_imperial_position_is_created_in_square_feet_and_linked(session: AsyncSession) -> None:
    lawn, position = await _created(session)
    assert position.unit == "ft2"
    assert lawn.linked_boq_position_id == str(position.id)
    history = (
        (await session.execute(select(BOQQuantityHistory).where(BOQQuantityHistory.position_id == position.id)))
        .scalars()
        .all()
    )
    assert [h.source for h in history] == ["measurement_link"]


async def test_a_rescaled_measurement_moves_its_linked_position(session: AsyncSession) -> None:
    lawn, position = await _created(session)
    lawn.measurement_value = Decimal("138.0928")  # four times the area after recalibration
    await session.flush()

    change = await MeasurementLinkService(session).sync_measurement(lawn)

    assert change is not None
    assert change.outcome == CHANGED
    assert await _quantity(session, position.id) == Decimal("1486.4171")


async def test_a_hand_typed_quantity_is_kept_and_reported(session: AsyncSession) -> None:
    lawn, position = await _created(session)
    position.quantity = "400"
    await session.flush()
    lawn.measurement_value = Decimal("138.0928")
    await session.flush()

    change = await MeasurementLinkService(session).sync_measurement(lawn)

    assert change is not None
    assert change.outcome == SKIPPED_OVERRIDDEN
    assert await _quantity(session, position.id) == Decimal("400")


async def test_relinking_after_a_hand_edit_makes_the_position_follow_again(session: AsyncSession) -> None:
    lawn, position = await _created(session)
    position.quantity = "400"
    await session.flush()
    await TakeoffService(session).link_measurement_to_boq(lawn.id, str(position.id), existing=lawn, push_quantity=True)
    assert await _quantity(session, position.id) == Decimal("371.6043")

    lawn.measurement_value = Decimal("138.0928")
    await session.flush()
    change = await MeasurementLinkService(session).sync_measurement(lawn)
    assert change is not None
    assert change.outcome == CHANGED


async def test_a_page_rescale_announces_each_changed_measurement(
    session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    project_id = await _project(session)
    row = TakeoffMeasurement(
        project_id=project_id,
        document_id="doc-1",
        type="distance",
        page=1,
        points=[{"x": 0, "y": 0}, {"x": 100, "y": 0}],
        scale_pixels_per_unit=10.0,
        measurement_value=Decimal("10"),
        measurement_unit="m",
    )
    session.add(row)
    await session.flush()
    service = TakeoffService(session)
    seen: list[tuple[str, dict]] = []
    monkeypatch.setattr(service, "_publish_live", lambda name, **data: seen.append((name, data)))

    changed = await service.rescale_page_measurements("doc-1", 1, 5.0)

    assert [r.id for r in changed] == [row.id]
    assert seen == [
        (
            "takeoff.measurement.updated",
            {
                "measurement_id": str(row.id),
                "project_id": str(project_id),
                "document_id": "doc-1",
                "version": int(row.version or 1),
            },
        )
    ]


async def test_imperial_bill_units_take_takeoff_quantities() -> None:
    from app.core.unit_conversion import convert_between

    assert convert_between(Decimal("3"), "pcs", "ea") == Decimal("3")
    assert convert_between(Decimal("7.0151"), "m3", "yd3").quantize(Decimal("0.0001")) == Decimal("9.1754")
    assert convert_between(Decimal("5.588"), "m", "ft").quantize(Decimal("0.0001")) == Decimal("18.3333")
