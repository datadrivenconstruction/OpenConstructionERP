# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""PG: the subcontractor price round (T11, T12) on a real bill.

Packages from picked positions with drawing excerpts, a priced workbook coming back by hidden id,
the levelling gap of a bidder that skipped a line, awards by section that write the prices to the
bill with their source, and the deadline reminders.

Gated by ``OE_TEST_DB=pg`` (see conftest).
"""

from __future__ import annotations

import io
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from fastapi import HTTPException
from openpyxl import load_workbook

from app.modules.boq.service import BOQService, exportable_positions
from app.modules.documents.models import Document
from app.modules.tendering.bid_portal import BidPortalService
from app.modules.tendering.models import TenderBidInvitation
from app.modules.tendering.reminders import ReminderService
from app.modules.tendering.schemas import CreatePackageFromBOQData, PackageExcerpt
from app.modules.tendering.scope_excerpts import ExcerptService
from app.modules.tendering.section_award import SectionAwardService
from app.modules.tendering.service import TenderingService, _positions_in_scope
from app.modules.tendering.workbooks import bidder_lines, render_bidder_xlsx
from app.modules.tendering.xlsx_import import XlsxBidImportService
from tests.pg.tender_award_fixtures import _bid, _bill, _package, _project

pytestmark = pytest.mark.asyncio


def _ten_lines():
    rows = [("s1", "01", "Groundworks", "", None), ("s2", "02", "Paving", "", None)]
    for i in range(1, 6):
        rows.append((f"a{i}", f"01.0{i}", f"Earth item {i}", "m3", "s1"))
    for i in range(1, 6):
        rows.append((f"b{i}", f"02.0{i}", f"Paving item {i}", "m2", "s2"))
    return rows


def _items(pos, keys, rate, skip=()):
    return [{"position_id": str(pos[k].id), "unit_rate": str(rate), "quantity": "10"} for k in keys if k not in skip]


async def test_a_package_can_be_raised_over_picked_positions(pg_session) -> None:
    project = await _project(pg_session)
    boq, pos = await _bill(pg_session, project, _ten_lines())
    svc = TenderingService(pg_session)

    package = await svc.create_package_from_boq(
        CreatePackageFromBOQData(
            project_id=project.id,
            boq_id=boq.id,
            position_ids=[pos["a2"].id, pos["b4"].id],
            package_name="Two lines",
        )
    )

    assert {r["position_id"] for r in package.metadata_["line_item_template"]} == {
        str(pos["a2"].id),
        str(pos["b4"].id),
    }
    assert package.metadata_["source_position_ids"] == [str(pos["a2"].id), str(pos["b4"].id)]
    assert package.metadata_["source_section_ids"] == []

    mixed = await svc.create_package_from_boq(
        CreatePackageFromBOQData(
            project_id=project.id,
            boq_id=boq.id,
            section_ids=[pos["s2"].id],
            position_ids=[pos["a1"].id],
            package_name="Paving and one line",
        )
    )
    assert len(mixed.metadata_["line_item_template"]) == 7, "section 02 with its five lines, plus the picked line"

    with pytest.raises(HTTPException) as exc:
        await svc.create_package_from_boq(
            CreatePackageFromBOQData(
                project_id=project.id, boq_id=boq.id, position_ids=[uuid.uuid4()], package_name="Stray"
            )
        )
    assert exc.value.status_code == 422


async def test_drawing_excerpts_attach_their_document_and_reach_the_bidder(pg_session) -> None:
    project = await _project(pg_session)
    boq, pos = await _bill(pg_session, project, _ten_lines())
    doc = Document(project_id=project.id, name="Paving plan.pdf")
    pg_session.add(doc)
    await pg_session.flush()
    svc = TenderingService(pg_session)
    package = await svc.create_package_from_boq(
        CreatePackageFromBOQData(
            project_id=project.id,
            boq_id=boq.id,
            section_ids=[pos["s2"].id],
            package_name="Paving",
            excerpts=[PackageExcerpt(document_id=doc.id, page=3, label="Paving plan", position_ids=[pos["b1"].id])],
        )
    )

    from app.modules.tendering.award_exchange import AwardExchangeService

    pairs = await AwardExchangeService(pg_session).package_documents(package)
    assert [d.id for _, d in pairs] == [doc.id]
    view = await BidPortalService(pg_session)._excerpts(package, {d.id: link.id for link, d in pairs})
    assert [(e.page, e.label, e.ordinals) for e in view] == [(3, "Paving plan", ["02.01"])]
    assert view[0].document_id == pairs[0][0].id

    with pytest.raises(HTTPException) as exc:
        await ExcerptService(pg_session).set_excerpts(
            package, [PackageExcerpt(document_id=doc.id, position_ids=[pos["a1"].id])], None
        )
    assert exc.value.status_code == 422, "an excerpt may only name lines of the package"


async def test_t11_a_skipped_line_shows_in_levelling_and_section_awards_write_back_with_source(pg_session) -> None:
    project = await _project(pg_session)
    boq, pos = await _bill(pg_session, project, _ten_lines())
    package = await _package(pg_session, project, boq)
    lines = [f"a{i}" for i in range(1, 6)] + [f"b{i}" for i in range(1, 6)]
    low = await _bid(pg_session, package, "Lowbau", "900", _items(pos, lines, 30, skip=("b3",)))
    full = await _bid(pg_session, package, "Fullbau", "1300", _items(pos, lines, 40))
    svc = TenderingService(pg_session)

    matrix = await svc.get_leveling_matrix(package.id)
    row = next(r for r in matrix.rows if r.position_id == str(pos["b3"].id))
    cells = {c.company_name: c for c in row.cells}
    assert cells["Lowbau"].status == "imputed", "the line Lowbau skipped must be flagged as a gap"
    assert cells["Fullbau"].status != "imputed"

    awards = SectionAwardService(pg_session)
    before = await awards.status(package.id)
    assert before["complete"] is False and len(before["open_sections"]) == 2

    first = await awards.award(package.id, [(pos["s1"].id, low.id)], awarded_by=str(uuid.uuid4()))
    assert first["complete"] is False
    second = await awards.award(package.id, [(pos["s2"].id, low.id)])
    skipped = second["results"][0]
    assert skipped["positions_updated"] == 4 and skipped["positions_unpriced"] == 1
    assert skipped["unpriced_position_ids"] == [str(pos["b3"].id)]

    third = await awards.award(package.id, [(pos["s2"].id, full.id)])
    assert third["complete"] is True and third["open_sections"] == []

    for key in ("a1", "a5"):
        await pg_session.refresh(pos[key])
        assert Decimal(pos[key].unit_rate) == Decimal("30")
        assert Decimal(pos[key].total) == Decimal("300")
        assert pos[key].price_basis == "quotation"
        source = pos[key].metadata_["unit_price_source"]
        assert source["kind"] == "tender_award" and source["company_name"] == "Lowbau"
        assert source["bid_id"] == str(low.id) and source["package_id"] == str(package.id)
        assert pos[key].metadata_["pricing_mode"] == "unit_price"
    await pg_session.refresh(pos["b3"])
    assert Decimal(pos["b3"].unit_rate) == Decimal("40"), "a re-award to Fullbau prices the line Lowbau skipped"
    assert pos["b3"].metadata_["unit_price_source"]["company_name"] == "Fullbau"

    await pg_session.refresh(package)
    assert package.metadata_["section_awards"][str(pos["s1"].id)]["company_name"] == "Lowbau"
    assert package.metadata_["section_awards"][str(pos["s2"].id)]["company_name"] == "Fullbau"
    assert package.status == "evaluating", "the package itself is closed by the whole-package award, not here"


async def test_a_section_award_refuses_a_stranger_bid_a_locked_bill_and_a_decided_package(pg_session) -> None:
    project = await _project(pg_session)
    boq, pos = await _bill(pg_session, project, _ten_lines())
    package = await _package(pg_session, project, boq)
    other_boq, other_pos = await _bill(pg_session, project, _ten_lines())
    other_package = await _package(pg_session, project, other_boq)
    stranger = await _bid(pg_session, other_package, "Elsewhere", "1", _items(other_pos, ["a1"], 5))
    awards = SectionAwardService(pg_session)

    with pytest.raises(HTTPException) as exc:
        await awards.award(package.id, [(pos["s1"].id, stranger.id)])
    assert exc.value.status_code == 400

    with pytest.raises(HTTPException) as exc2:
        await awards.award(package.id, [(pos["a1"].id, stranger.id)])
    assert exc2.value.status_code == 422, "a position is not a section"

    package.status = "awarded"
    await pg_session.flush()
    with pytest.raises(HTTPException) as exc3:
        await awards.award(package.id, [(pos["s1"].id, stranger.id)])
    assert exc3.value.status_code == 409


async def test_a_whole_package_award_names_the_source_on_every_line_it_prices(pg_session) -> None:
    project = await _project(pg_session)
    boq, pos = await _bill(pg_session, project, [("wall", "01", "Wall", "m3", None)])
    package = await _package(pg_session, project, boq)
    bid = await _bid(
        pg_session, package, "Rheinbeton", "700", [{"position_id": str(pos["wall"].id), "unit_rate": "70"}]
    )

    await TenderingService(pg_session).apply_winner(package.id, bid.id, awarded_by=str(uuid.uuid4()))

    await pg_session.refresh(pos["wall"])
    assert pos["wall"].price_basis == "quotation"
    assert pos["wall"].metadata_["unit_price_source"]["company_name"] == "Rheinbeton"
    assert pos["wall"].metadata_["unit_price_source"]["bid_id"] == str(bid.id)


async def test_t12_workbook_round_trip_matches_every_line_and_reports_unmatched_rows(pg_session) -> None:
    project = await _project(pg_session)
    boq, pos = await _bill(pg_session, project, _ten_lines())
    package = await _package(pg_session, project, boq)
    boq_data = await BOQService(pg_session).get_boq_with_positions(boq.id)
    positions = exportable_positions(boq_data.positions)
    lines = bidder_lines(positions, _positions_in_scope(positions, package.metadata_))
    data = render_bidder_xlsx(
        lines, project_name="P", package_name=package.name, currency="EUR", deadline="", locale="en"
    )

    wb = load_workbook(io.BytesIO(data))
    ws = wb.active
    rows = {str(ws.cell(row=r, column=8).value): r for r in range(1, ws.max_row + 1)}
    priced = [pos[k] for k in pos if k.startswith(("a", "b"))]
    for n, position in enumerate(priced, start=1):
        ws.cell(row=rows[str(position.id)], column=5, value=10 + n)
    stray = ws.max_row + 2
    ws.cell(row=stray, column=1, value="99.99")
    ws.cell(row=stray, column=5, value=5)
    ws.cell(row=stray, column=8, value=str(uuid.uuid4()))
    buffer = io.BytesIO()
    wb.save(buffer)

    service = XlsxBidImportService(pg_session)
    preview, _, _ = await service.check(package.id, "return.xlsx", buffer.getvalue())
    assert preview.priced == 10 and preview.blocking is False
    assert preview.missing_ordinals == []
    assert [u.ordinal for u in preview.unmatched] == ["99.99"]
    assert Decimal(preview.total_amount) == Decimal(sum((10 + n) * 10 for n in range(1, 11)))

    bid = await service.import_bid(package.id, "return.xlsx", buffer.getvalue(), company_name="Acme Paving")
    assert len(bid.line_items) == 10
    assert {item["position_id"] for item in bid.line_items} == {str(p.id) for p in priced}
    assert bid.metadata_["source"] == "excel" and bid.metadata_["unmatched_rows"] == [stray]
    assert bid.status == "submitted"

    with pytest.raises(HTTPException) as empty:
        await service.import_bid(package.id, "blank.xlsx", data, company_name="Nobody")
    assert empty.value.status_code == 422, "a workbook nobody priced is refused"


async def test_reminders_go_to_the_firms_that_have_not_answered_once_per_stage(pg_session) -> None:
    project = await _project(pg_session)
    boq, pos = await _bill(pg_session, project, _ten_lines())
    deadline = datetime.now(UTC) + timedelta(days=2)
    package = await _package(
        pg_session,
        project,
        boq,
        metadata={
            "recipients": [
                {"id": "r1", "company_name": "Quiet GmbH", "email": "quiet@x.test", "status": "sent"},
                {"id": "r2", "company_name": "Done AG", "email": "done@x.test", "status": "sent"},
                {"id": "r3", "company_name": "Draft Ltd", "email": "draft@x.test", "status": "pending"},
            ]
        },
    )
    package.status = "issued"
    package.deadline = deadline.date().isoformat()
    pg_session.add(
        TenderBidInvitation(
            package_id=package.id,
            recipient_id="r2",
            company_name="Done AG",
            email="done@x.test",
            token_hash=uuid.uuid4().hex + uuid.uuid4().hex,
            expires_at=deadline,
            submitted_at=datetime.now(UTC),
        )
    )
    await pg_session.flush()
    reminders = ReminderService(pg_session)

    plan = await reminders.plan(package.id)
    assert plan["stage_days"] == 3
    assert [r["id"] for r in plan["recipients"]] == ["r1"]
    assert plan["findings"] == []

    sent = await reminders.send(package.id, actor_id=str(uuid.uuid4()))
    assert sent["sent"] == 1 and sent["failed"] == 0
    assert sent["results"][0]["email"] == "quiet@x.test"

    again = await reminders.send(package.id)
    assert again["sent"] == 0 and again["stages_sent"] == [3]


async def test_a_package_without_a_deadline_cannot_be_reminded(pg_session) -> None:
    project = await _project(pg_session)
    boq, _ = await _bill(pg_session, project, _ten_lines())
    package = await _package(pg_session, project, boq, metadata={"recipients": []})
    package.status = "issued"
    await pg_session.flush()

    with pytest.raises(HTTPException) as exc:
        await ReminderService(pg_session).send(package.id)
    assert exc.value.status_code == 422
    assert {f["rule_id"] for f in exc.value.detail["findings"]} >= {"tendering.reminder.package_has_deadline"}
