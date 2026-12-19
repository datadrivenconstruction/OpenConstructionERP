# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""A bill line takes the sum of every measurement linked to it, and only from its own project.

Worked example: a ft2 line with factor 1.1 is fed by lawns of 10, 20 and 30 m2.
The net quantity is 60 m2 = 645.834 ft2, priced 710.4174 ft2. The first lawn
grows to 15 m2: 65 m2 = 699.6535 ft2, priced 769.6189 ft2.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
import pytest_asyncio
from fastapi import HTTPException

from app.modules.boq.measurement_link import (
    CHANGED,
    SKIPPED_FOREIGN,
    SKIPPED_LOCKED,
    SKIPPED_NO_VALUE,
    SKIPPED_OVERRIDDEN,
    SKIPPED_UNIT,
    MeasurementLinkService,
)
from app.modules.boq.models import BOQ, Position
from app.modules.dwg_takeoff.models import DwgAnnotation, DwgDrawing, DwgDrawingVersion, DwgEntityGroup
from app.modules.dwg_takeoff.schemas import DwgAnnotationUpdate, DwgEntityGroupCreate, GroupBoqLinkRequest
from app.modules.dwg_takeoff.service import DwgTakeoffService
from app.modules.markups.schemas import MarkupCreate, MarkupUpdate
from app.modules.markups.service import MarkupsService
from app.modules.takeoff.carry_over import confirm_carried
from app.modules.takeoff.io_import_service import TakeoffImportService
from app.modules.takeoff.models import TakeoffMeasurement
from app.modules.takeoff.schemas import (
    CreateBoqPositionFromMeasurementRequest,
    TakeoffMeasurementCreate,
    TakeoffMeasurementUpdate,
)
from app.modules.takeoff.service import TakeoffService
from tests._pg import transactional_session

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def session():
    async with transactional_session() as s:
        yield s


async def _project(session) -> uuid.UUID:
    from app.modules.projects.models import Project
    from app.modules.users.models import User

    user = User(email=f"sum-{uuid.uuid4().hex[:8]}@test.io", hashed_password="x", full_name="Sum")
    session.add(user)
    await session.flush()
    project = Project(name="Linked sums", owner_id=user.id)
    session.add(project)
    await session.flush()
    return project.id


async def _line(session, project_id, unit: str = "m2", *, locked: bool = False, **extra) -> Position:
    boq = BOQ(project_id=project_id, name="Bill", is_locked=locked)
    session.add(boq)
    await session.flush()
    fields = {"quantity": "7", "unit_rate": "10", "total": "70", **extra}
    row = Position(boq_id=boq.id, ordinal="01.001", description="Line", unit=unit, **fields)
    session.add(row)
    await session.flush()
    return row


async def _shape(session, project_id, value, position=None, **extra) -> TakeoffMeasurement:
    fields = {"type": "area", "measurement_unit": "m2", **extra}
    row = TakeoffMeasurement(
        project_id=project_id,
        measurement_value=None if value is None else Decimal(str(value)),
        linked_boq_position_id=str(position.id) if position is not None else None,
        **fields,
    )
    session.add(row)
    await session.flush()
    return row


async def _quantity(session, position: Position) -> Decimal:
    await session.refresh(position)
    return Decimal(position.quantity)


async def _edit(session, shape: TakeoffMeasurement, value) -> None:
    shape.measurement_value = Decimal(str(value))
    await session.flush()


def _new(project_id, position: Position, **extra) -> TakeoffMeasurementCreate:
    fields = {"type": "area", "measurement_value": 5, "measurement_unit": "m2", **extra}
    return TakeoffMeasurementCreate(project_id=project_id, linked_boq_position_id=str(position.id), **fields)


# ── The sum ─────────────────────────────────────────────────────────────────


async def test_editing_one_of_three_shapes_gives_the_sum_of_three(session) -> None:
    project_id = await _project(session)
    line = await _line(session, project_id, "ft2", net_quantity="1", quantity="1.1", quantity_factor="1.1")
    service = TakeoffService(session)
    lawns = [await _shape(session, project_id, v) for v in (10, 20, 30)]
    for lawn in lawns:
        await service.link_measurement_to_boq(lawn.id, str(line.id), existing=lawn, push_quantity=True)
    assert await _quantity(session, line) == Decimal("710.4174")
    assert Decimal(line.net_quantity) == Decimal("645.834")

    await _edit(session, lawns[0], 15)
    links = MeasurementLinkService(session)
    assert (await links.sync_measurement(lawns[0])).outcome == CHANGED
    assert await _quantity(session, line) == Decimal("769.6189")
    assert Decimal(line.total) == Decimal("7696.189")

    await _edit(session, lawns[0], 10)
    result = await links.sync_boq(line.boq_id)
    assert result["counts"] == {CHANGED: 1}
    assert await _quantity(session, line) == Decimal("710.4174")


@pytest.mark.parametrize("how", ["unlink", "delete", "relink", "new line"])
async def test_a_shape_that_leaves_takes_its_share_with_it(session, how) -> None:
    project_id = await _project(session)
    line, other = await _line(session, project_id), await _line(session, project_id)
    service = TakeoffService(session)
    first, second = [await _shape(session, project_id, v) for v in (10, 20)]
    for shape in (first, second):
        await service.link_measurement_to_boq(shape.id, str(line.id), existing=shape, push_quantity=True)
    assert await _quantity(session, line) == Decimal("30")

    if how == "unlink":
        await service.update_measurement(
            first.id, TakeoffMeasurementUpdate(linked_boq_position_id=None), existing=first
        )
    elif how == "delete":
        await service.delete_measurement(first.id, existing=first)
    elif how == "new line":
        body = CreateBoqPositionFromMeasurementRequest(boq_id=line.boq_id)
        await service.create_boq_position_from_measurement(first, body)
    else:
        await service.link_measurement_to_boq(first.id, str(other.id), existing=first, push_quantity=True)
        assert await _quantity(session, other) == Decimal("10")
    assert await _quantity(session, line) == Decimal("20")

    # The last shape leaves: the bill keeps the last figure, it is not zeroed.
    await service.update_measurement(second.id, TakeoffMeasurementUpdate(linked_boq_position_id=None), existing=second)
    assert await _quantity(session, line) == Decimal("20")


@pytest.mark.parametrize(
    ("bad", "outcome"),
    [
        ({"value": None}, SKIPPED_NO_VALUE),
        ({"value": 3, "type": "distance", "measurement_unit": "m"}, SKIPPED_UNIT),
    ],
)
async def test_a_shape_that_cannot_be_summed_stops_the_line_and_is_reported(session, bad, outcome) -> None:
    project_id = await _project(session)
    line = await _line(session, project_id)
    good = await _shape(session, project_id, 10, line)
    stopper = await _shape(session, project_id, bad.pop("value"), line, **bad)
    links = MeasurementLinkService(session)
    assert (await links.sync_measurement(good)).outcome == outcome
    result = await links.sync_boq(line.boq_id)
    assert result["changed"] == []
    [skipped] = result["skipped"]
    assert (skipped["ordinal"], skipped["outcome"], skipped["measurement_id"]) == ("01.001", outcome, str(stopper.id))
    rows = {r["measurement_id"]: (r["quantity"], r["outcome"]) for r in await links.boq_links(line.boq_id)}
    assert rows == {str(good.id): ("10", "ok"), str(stopper.id): (None, outcome)}
    fresh = await _shape(session, project_id, 4)
    with pytest.raises(HTTPException) as exc:
        await TakeoffService(session).link_measurement_to_boq(
            fresh.id, str(line.id), existing=fresh, push_quantity=True
        )
    assert exc.value.status_code == 422
    assert await _quantity(session, line) == Decimal("7")


async def test_openings_rejected_and_unconfirmed_copies_do_not_count(session) -> None:
    project_id = await _project(session)
    line = await _line(session, project_id)
    shape = await _shape(session, project_id, 10, line)
    await _shape(session, project_id, 2, line, is_deduction=True)
    await _shape(session, project_id, 50, line, review_status="rejected")
    await _shape(session, project_id, 12, line, metadata_={"carry_over": {"status": "needs_review"}})
    assert (await MeasurementLinkService(session).sync_measurement(shape)).outcome == CHANGED
    assert await _quantity(session, line) == Decimal("10")


async def test_a_new_linked_shape_joins_a_line_the_takeoff_already_feeds(session) -> None:
    project_id = await _project(session)
    fed, typed = await _line(session, project_id), await _line(session, project_id)
    service = TakeoffService(session)
    shape = await _shape(session, project_id, 10)
    await service.link_measurement_to_boq(shape.id, str(fed.id), existing=shape, push_quantity=True)
    await service.create_measurement(_new(project_id, fed))
    await service.bulk_create_measurements([_new(project_id, fed), _new(project_id, typed)])
    assert await _quantity(session, fed) == Decimal("20")
    assert await _quantity(session, typed) == Decimal("7")


# ── The project ─────────────────────────────────────────────────────────────


async def test_create_patch_and_bulk_refuse_a_position_of_another_project(session) -> None:
    project_id, foreign_id = await _project(session), await _project(session)
    foreign = await _line(session, foreign_id)
    service = TakeoffService(session)
    shape = await _shape(session, project_id, 10)
    patch = TakeoffMeasurementUpdate(linked_boq_position_id=str(foreign.id))
    for call in (
        service.create_measurement(_new(project_id, foreign)),
        service.bulk_create_measurements([_new(project_id, foreign)]),
        service.update_measurement(shape.id, patch, existing=shape),
        service.link_measurement_to_boq(shape.id, str(foreign.id), existing=shape),
    ):
        with pytest.raises(HTTPException) as exc:
            await call
        assert (exc.value.status_code, exc.value.detail) == (404, "BOQ position not found")
    await session.refresh(shape)
    assert shape.linked_boq_position_id is None
    assert await _quantity(session, foreign) == Decimal("7")


async def test_create_patch_and_bulk_follow_the_unit_rule_and_the_lock(session) -> None:
    project_id = await _project(session)
    metres = await _line(session, project_id, "m")
    service = TakeoffService(session)
    shape = await _shape(session, project_id, 10)
    patch = TakeoffMeasurementUpdate(linked_boq_position_id=str(metres.id))
    for call in (
        service.create_measurement(_new(project_id, metres)),
        service.bulk_create_measurements([_new(project_id, metres)]),
        service.update_measurement(shape.id, patch, existing=shape),
    ):
        with pytest.raises(HTTPException) as exc:
            await call
        assert exc.value.status_code == 422

    # A plain link is bookkeeping and stays allowed on a locked bill, where nothing is written.
    locked = await _line(session, project_id, locked=True)
    created = await service.create_measurement(_new(project_id, locked))
    assert (await MeasurementLinkService(session).sync_measurement(created)).outcome == SKIPPED_LOCKED
    assert await _quantity(session, locked) == Decimal("7")


async def test_an_autosave_that_echoes_a_dead_link_is_still_saved(session) -> None:
    project_id = await _project(session)
    gone = str(uuid.uuid4())
    shape = await _shape(session, project_id, 10)
    shape.linked_boq_position_id = gone
    await session.flush()
    patch = TakeoffMeasurementUpdate(linked_boq_position_id=gone, annotation="Lawn")
    saved = await TakeoffService(session).update_measurement(shape.id, patch, existing=shape)
    assert saved.annotation == "Lawn"


async def test_a_stored_link_across_projects_never_writes(session) -> None:
    project_id, foreign_id = await _project(session), await _project(session)
    line = await _line(session, project_id)
    stray = await _shape(session, foreign_id, 99, line)
    links = MeasurementLinkService(session)
    assert (await links.sync_measurement(stray)).outcome == SKIPPED_FOREIGN
    assert (await links.sync_position(line.id, force=True)).outcome == SKIPPED_FOREIGN
    result = await links.sync_boq(line.boq_id)
    assert (result["counts"], result["skipped"][0]["outcome"]) == ({SKIPPED_FOREIGN: 1}, SKIPPED_FOREIGN)
    assert await links.boq_links(line.boq_id) == []
    assert await _quantity(session, line) == Decimal("7")

    # Next to a shape of the line's own project it neither counts nor blocks.
    own = await _shape(session, project_id, 12, line)
    assert (await links.sync_measurement(own)).outcome == CHANGED
    assert await _quantity(session, line) == Decimal("12")


async def test_markups_and_drawing_groups_refuse_another_project_too(session) -> None:
    project_id, foreign_id = await _project(session), await _project(session)
    foreign, metres = await _line(session, foreign_id), await _line(session, project_id, "m")
    drawing = DwgDrawing(project_id=project_id, name="d", filename="d.dwg", file_format="dwg", file_path="x")
    session.add(drawing)
    await session.flush()
    group = DwgEntityGroupCreate(
        drawing_id=drawing.id, name="g", entity_ids=["1"], metadata={"linked_boq_position_id": str(foreign.id)}
    )
    with pytest.raises(HTTPException) as exc:
        await DwgTakeoffService(session).create_entity_group(group, "")
    assert exc.value.status_code == 404

    def area(position=None) -> MarkupCreate:
        return MarkupCreate(
            project_id=project_id,
            type="area",
            geometry={"points": [{"x": 0, "y": 0}, {"x": 1, "y": 0}, {"x": 1, "y": 1}]},
            measurement_value=5,
            measurement_unit="m2",
            linked_boq_position_id=str(position.id) if position is not None else None,
        )

    markups = MarkupsService(session)
    markup = await markups.create_markup(area(), "u")
    for position, code in ((foreign, 404), (metres, 422)):
        for call in (
            markups.create_markup(area(position), "u"),
            markups.bulk_create_markups([area(position)], "u"),
            markups.update_markup(markup.id, MarkupUpdate(linked_boq_position_id=str(position.id))),
            markups.link_to_boq(markup.id, str(position.id)),
        ):
            with pytest.raises(HTTPException) as refused:
                await call
            assert refused.value.status_code == code


async def test_an_import_follows_the_unit_rule_and_its_undo_takes_the_share_back(session) -> None:
    project_id = await _project(session)
    line, pieces = await _line(session, project_id), await _line(session, project_id, "pcs")
    service, importer = TakeoffService(session), TakeoffImportService(session)
    drawn = await _shape(session, project_id, 10)
    await service.link_measurement_to_boq(drawn.id, str(line.id), existing=drawn, push_quantity=True)
    sheet = {"project_id": project_id, "filename": "r.csv", "user_id": "u"}
    sheet["data"] = b"Subject,Type,Page,Area (m2)\nSlab,Polygon,1,5\n"
    preview = await importer.preview(mapping_raw={}, **sheet)

    async def commit(position: Position) -> dict:
        return await importer.commit(
            mapping_raw=preview["mapping"],
            conditions_raw={"Slab": {"boq_position_id": str(position.id)}},
            document_id=None,
            digest=preview["digest"],
            allow_duplicate=False,
            **sheet,
        )

    with pytest.raises(HTTPException) as exc:
        await commit(pieces)
    assert exc.value.status_code == 422
    batch = await commit(line)
    await MeasurementLinkService(session).sync_position(line.id)
    assert await _quantity(session, line) == Decimal("15")
    await importer.undo(project_id, batch["batch_id"])
    assert await _quantity(session, line) == Decimal("10")


async def test_rejecting_a_linked_proposal_takes_its_share_back(session) -> None:
    project_id = await _project(session)
    line = await _line(session, project_id)
    service = TakeoffService(session)
    kept = await _shape(session, project_id, 10)
    await service.link_measurement_to_boq(kept.id, str(line.id), existing=kept, push_quantity=True)
    proposal = await _shape(session, project_id, 5, line, review_status="proposed", source="ai")
    await MeasurementLinkService(session).sync_position(line.id)
    assert await _quantity(session, line) == Decimal("15")
    await service.review_measurement(proposal.id, action="reject", user_id="u")
    assert await _quantity(session, line) == Decimal("10")


# ── Drawing marks ───────────────────────────────────────────────────────────


async def _drawing(session, project_id, units: str = "mm", scale: float = 1.0) -> DwgDrawing:
    row = DwgDrawing(
        project_id=project_id, name="d", filename="d.dwg", file_format="dwg", file_path="", scale_denominator=scale
    )
    session.add(row)
    await session.flush()
    session.add(DwgDrawingVersion(drawing_id=row.id, version_number=1, units=units, status="ready"))
    await session.flush()
    return row


async def _mark(session, drawing, kind: str, value, unit: str = "mm", position=None, **extra) -> DwgAnnotation:
    row = DwgAnnotation(
        project_id=drawing.project_id,
        drawing_id=drawing.id,
        annotation_type=kind,
        geometry={"points": []},
        measurement_value=None if value is None else Decimal(str(value)),
        measurement_unit=unit,
        linked_boq_position_id=str(position.id) if position is not None else None,
        **extra,
    )
    session.add(row)
    await session.flush()
    return row


async def test_marks_of_two_drawings_and_a_pdf_shape_add_up(session) -> None:
    """2 m drawn in mm + 3 m drawn in m + a 4 m pin + 5 m on the PDF = 14 m, priced x 1.1 = 15.4."""
    project_id = await _project(session)
    line = await _line(session, project_id, "m", net_quantity="1", quantity="1.1", quantity_factor="1.1")
    dwg, pdf = DwgTakeoffService(session), TakeoffService(session)
    plan, detail = await _drawing(session, project_id), await _drawing(session, project_id, "m")
    marks = [
        await _mark(session, plan, "distance", 2000),
        await _mark(session, detail, "line", 3, "m"),
        await _mark(session, plan, "text_pin", 4, "m"),
    ]
    for mark in marks:
        await dwg.link_annotation_to_boq(mark.id, str(line.id), push_quantity=True)
    assert await _quantity(session, line) == Decimal("9.9")
    kerb = await _shape(session, project_id, 5, type="distance", measurement_unit="m")
    await pdf.link_measurement_to_boq(kerb.id, str(line.id), existing=kerb, push_quantity=True)
    assert (await _quantity(session, line), Decimal(line.net_quantity)) == (Decimal("15.4"), Decimal("14"))
    rows = await MeasurementLinkService(session).boq_links(line.boq_id)
    assert sorted(Decimal(r["quantity"]) for r in rows) == [2, 3, 4, 5]

    await dwg.update_annotation(marks[0].id, DwgAnnotationUpdate(measurement_value=3000))
    assert Decimal((await _fresh(session, line)).net_quantity) == Decimal("15")
    await dwg.update_drawing_scale(plan.id, scale_denominator=2, scale_mode="custom")
    assert Decimal((await _fresh(session, line)).net_quantity) == Decimal("18")
    await dwg.update_annotation(marks[1].id, DwgAnnotationUpdate(linked_boq_position_id=None))
    assert Decimal((await _fresh(session, line)).net_quantity) == Decimal("15")
    await dwg.delete_annotation(marks[2].id)
    assert Decimal((await _fresh(session, line)).net_quantity) == Decimal("11")
    await dwg.delete_drawing(plan.id)
    assert Decimal((await _fresh(session, line)).net_quantity) == Decimal("5")


async def test_each_push_of_a_group_of_marks_writes_the_sum_not_the_last_mark(session) -> None:
    """Marks of 4, 3 and 5 m pushed one after another leave 4, 7 and 12 m, never the last mark alone."""
    project_id = await _project(session)
    line = await _line(session, project_id, "m")
    drawing = await _drawing(session, project_id, "m")
    service = DwgTakeoffService(session)
    seen = []
    for value in (4, 3, 5):
        mark = await _mark(session, drawing, "distance", value, "m")
        await service.link_annotation_to_boq(mark.id, str(line.id), push_quantity=True)
        seen.append(await _quantity(session, line))
    assert seen == [Decimal("4"), Decimal("7"), Decimal("12")]


async def _fresh(session, position: Position) -> Position:
    await session.refresh(position)
    return position


@pytest.mark.parametrize(
    ("kind", "value", "outcome"), [("distance", None, SKIPPED_NO_VALUE), ("area", 5, SKIPPED_UNIT)]
)
async def test_a_mark_that_cannot_be_summed_blocks_the_line(session, kind, value, outcome) -> None:
    project_id = await _project(session)
    line = await _line(session, project_id, "m")
    drawing = await _drawing(session, project_id, "m")
    stopper = await _mark(session, drawing, kind, value, "m", line)
    good = await _mark(session, drawing, "distance", 4, "m")
    with pytest.raises(HTTPException) as exc:
        await DwgTakeoffService(session).link_annotation_to_boq(good.id, str(line.id), push_quantity=True)
    assert exc.value.status_code == 422
    await session.refresh(good)
    assert good.linked_boq_position_id is None
    [skipped] = (await MeasurementLinkService(session).sync_boq(line.boq_id))["skipped"]
    assert (skipped["outcome"], skipped["measurement_id"]) == (outcome, str(stopper.id))
    assert await _quantity(session, line) == Decimal("7")


async def test_a_note_without_a_value_does_not_block(session) -> None:
    project_id = await _project(session)
    line = await _line(session, project_id, "m")
    drawing = await _drawing(session, project_id, "m")
    await _mark(session, drawing, "text_pin", None, "", line)
    length = await _mark(session, drawing, "distance", 4, "m")
    await DwgTakeoffService(session).link_annotation_to_boq(length.id, str(line.id), push_quantity=True)
    assert await _quantity(session, line) == Decimal("4")


async def test_a_hand_edit_and_a_group_quantity_survive_a_changed_mark(session) -> None:
    project_id = await _project(session)
    typed, grouped = await _line(session, project_id, "m"), await _line(session, project_id, "m")
    drawing = await _drawing(session, project_id, "m")
    service, links = DwgTakeoffService(session), MeasurementLinkService(session)
    first = await _mark(session, drawing, "distance", 4, "m")
    await service.link_annotation_to_boq(first.id, str(typed.id), push_quantity=True)
    typed.quantity = "50"
    await session.flush()
    await service.update_annotation(first.id, DwgAnnotationUpdate(measurement_value=6))
    assert await _quantity(session, typed) == Decimal("50")

    await _mark(session, drawing, "distance", 4, "m", grouped)
    group = DwgEntityGroup(drawing_id=drawing.id, name="G", entity_ids=["1"])
    session.add(group)
    await session.flush()
    await service.link_group_to_boq(
        group.id, GroupBoqLinkRequest(position_id=str(grouped.id), quantity=Decimal("30"), unit="m")
    )
    assert (await links.sync_position(grouped.id)).outcome == SKIPPED_OVERRIDDEN
    assert await _quantity(session, grouped) == Decimal("30")


async def test_confirming_a_carried_copy_updates_the_line_at_once(session) -> None:
    project_id = await _project(session)
    line = await _line(session, project_id)
    service = TakeoffService(session)
    old, other = await _shape(session, project_id, 10), await _shape(session, project_id, 3)
    for shape in (old, other):
        await service.link_measurement_to_boq(shape.id, str(line.id), existing=shape, push_quantity=True)
    carry = {"carry_over": {"status": "needs_review", "from_measurement_id": str(old.id)}}
    copy = await _shape(session, project_id, 12, line, metadata_=carry)
    done = await confirm_carried(service, project_id, [str(copy.id)], user_id="u")
    assert (done["confirmed"], done["pushed"]) == (1, 0)
    assert await _quantity(session, line) == Decimal("15")


async def test_a_mark_linked_before_the_history_existed_waits_for_the_explicit_update(session) -> None:
    project_id = await _project(session)
    line = await _line(session, project_id, "m", quantity="50")
    drawing = await _drawing(session, project_id, "m")
    mark = await _mark(session, drawing, "distance", 4, "m", line)
    await DwgTakeoffService(session).update_annotation(mark.id, DwgAnnotationUpdate(measurement_value=6))
    assert await _quantity(session, line) == Decimal("50")

    await MeasurementLinkService(session).sync_position(line.id, force=True)
    assert await _quantity(session, line) == Decimal("6")
