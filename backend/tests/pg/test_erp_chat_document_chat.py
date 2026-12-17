"""PG: the document chat, from a chat bound to a document to an undone action.

Covers the session bound to a document version (find, list, export), the five actions that
act on a document (BOQ markup, change order, BIM quantity, DWG block count, takeoff shapes)
from proposal to record and back, one undo for a whole turn, the audit row naming the model
and the prompt, and the read-only refusal (T16).

Gated by ``OE_TEST_DB=pg`` (see conftest).
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import func, select

from app.core.audit_log import ActivityLog
from app.modules.bim_hub.models import BIMElement, BIMModel, BOQElementLink
from app.modules.boq.models import BOQ, BOQMarkup, Position
from app.modules.changeorders.models import ChangeOrder
from app.modules.dwg_takeoff.models import DwgDrawing
from app.modules.erp_chat.actions.base import ActionConflictError, ActionPermissionError, ActionValidationError
from app.modules.erp_chat.actions.service import ChatActionService, propose_tool_result
from app.modules.erp_chat.models import ChatAction
from app.modules.erp_chat.service import ERPChatService
from app.modules.projects.models import Project
from app.modules.takeoff.models import TakeoffDocument, TakeoffMeasurement
from app.modules.teams.models import Team, TeamMembership
from app.modules.users.models import User


@pytest.fixture(autouse=True)
def _permissions() -> None:
    from app.modules.bim_hub.permissions import register_bim_hub_permissions
    from app.modules.boq.permissions import register_boq_permissions
    from app.modules.changeorders.permissions import register_changeorder_permissions
    from app.modules.dwg_takeoff.permissions import register_dwg_takeoff_permissions
    from app.modules.takeoff.permissions import register_takeoff_permissions

    register_boq_permissions()
    register_changeorder_permissions()
    register_bim_hub_permissions()
    register_dwg_takeoff_permissions()
    register_takeoff_permissions()


@pytest.fixture(autouse=True)
def _quiet_events(monkeypatch: pytest.MonkeyPatch, no_detached_subscribers: None) -> None:
    import app.modules.bim_hub.service as bim_service
    import app.modules.boq.service as boq_service
    import app.modules.changeorders.service as co_service

    async def _record(*args: Any, **kwargs: Any) -> None:
        return None

    for module in (boq_service, co_service, bim_service):
        monkeypatch.setattr(module, "_safe_publish", _record)


async def _user(session, name: str, role: str) -> User:
    user = User(
        email=f"{name.lower().replace(' ', '.')}-{uuid.uuid4().hex[:6]}@site.test",
        hashed_password="x",
        full_name=name,
        role=role,
        is_active=True,
    )
    session.add(user)
    await session.flush()
    return user


async def _member(session, project: Project, user: User) -> None:
    team = (await session.execute(select(Team).where(Team.project_id == project.id))).scalars().first()
    if team is None:
        team = Team(project_id=project.id, name="Site team")
        session.add(team)
        await session.flush()
    session.add(TeamMembership(team_id=team.id, user_id=user.id, role="member"))
    await session.flush()


async def _line(
    session,
    bill: BOQ,
    ordinal: str,
    description: str,
    *,
    parent: Position | None = None,
    order: int = 0,
    unit="",
    quantity="0",
) -> Position:
    line = Position(
        boq_id=bill.id,
        parent_id=parent.id if parent else None,
        ordinal=ordinal,
        description=description,
        unit=unit,
        quantity=quantity,
        unit_rate="0",
        total="0",
        sort_order=order,
    )
    session.add(line)
    await session.flush()
    return line


@pytest.fixture
async def site(pg_session) -> dict[str, Any]:
    director = await _user(pg_session, "Dana Director", "manager")
    editor = await _user(pg_session, "Anna Schmidt", "editor")
    viewer = await _user(pg_session, "Victor Viewer", "viewer")
    stranger = await _user(pg_session, "Sam Stranger", "manager")
    project = Project(name="Landscape Yard", owner_id=director.id, currency="USD")
    pg_session.add(project)
    await pg_session.flush()
    await _member(pg_session, project, editor)
    await _member(pg_session, project, viewer)
    bill = BOQ(project_id=project.id, name="Landscape")
    pg_session.add(bill)
    await pg_session.flush()
    demolition = await _line(pg_session, bill, "01", "Demolition", order=1)
    paving = await _line(pg_session, bill, "02", "Paving", order=2)
    return {
        "director": director,
        "editor": editor,
        "viewer": viewer,
        "stranger": stranger,
        "project": project,
        "bill": bill,
        "demolition": demolition,
        "paving": paving,
    }


async def _propose(
    session, site: dict[str, Any], tool: str, args: dict[str, Any], who: str = "editor", **kw: Any
) -> ChatAction:
    return await ChatActionService(session).propose(
        tool_name=tool, args=args, user_id=site[who].id, project_id=site["project"].id, batch_id="turn-1", **kw
    )


async def _count(session, model, *where) -> int:
    return int((await session.execute(select(func.count()).select_from(model).where(*where))).scalar_one())


# ── The chat bound to a document ────────────────────────────────────────────


@pytest.mark.asyncio
async def test_a_chat_about_a_document_version_is_found_again_and_listed_by_document(pg_session, site) -> None:
    from app.modules.erp_chat.context_providers import ResolvedDocument

    service = ERPChatService(pg_session)
    uid = str(site["editor"].id)
    doc = ResolvedDocument(kind="pdf", id="doc-1", title="Plan", project_id=site["project"].id, version="2")
    first = await service.get_or_create_session(uid, None, site["project"].id, doc)
    assert (first.document_kind, first.document_id, first.document_version) == ("pdf", "doc-1", "2")

    again = await service.get_or_create_session(uid, None, site["project"].id, doc)
    assert again.id == first.id  # history follows the document, not the tab

    other_version = ResolvedDocument(kind="pdf", id="doc-1", title="Plan", project_id=site["project"].id, version="3")
    assert (await service.get_or_create_session(uid, None, site["project"].id, other_version)).id != first.id
    plain = await service.get_or_create_session(uid, None, site["project"].id)
    assert plain.document_id is None

    rows, total = await service.list_sessions(uid, document_kind="pdf", document_id="doc-1")
    assert total == 2 and {r.document_version for r in rows} == {"2", "3"}
    # Another person's chat about the same document is not listed.
    rows, _ = await service.list_sessions(str(site["director"].id), document_kind="pdf", document_id="doc-1")
    assert rows == []


# ── boq.add_markup ──────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_a_markup_on_one_section_is_scoped_applied_and_undone(pg_session, site) -> None:
    service = ChatActionService(pg_session)
    action = await _propose(
        pg_session,
        site,
        "propose_boq_markup",
        {"name": "Demolition contingency", "percentage": 10, "category": "contingency", "section": "Demolition"},
        provenance={"provider": "anthropic", "model": "claude-x", "prompt_message_id": str(uuid.uuid4())},
    )
    assert (
        await _count(pg_session, BOQMarkup, BOQMarkup.boq_id == site["bill"].id) == 0
    )  # C1: a proposal writes nothing
    director = await service.viewer(site["director"].id)
    await service.apply(action.id, director)
    markup = (await pg_session.execute(select(BOQMarkup).where(BOQMarkup.boq_id == site["bill"].id))).scalars().one()
    assert markup.scope_position_id == site["demolition"].id and Decimal(markup.percentage) == Decimal("10")

    # The audit row names who, which model, and the message that asked.
    log = (
        (
            await pg_session.execute(
                select(ActivityLog).where(ActivityLog.module == "erp_chat", ActivityLog.entity_id == str(markup.id))
            )
        )
        .scalars()
        .one()
    )
    assert log.metadata_["model"] == "claude-x" and log.metadata_["provider"] == "anthropic"
    assert log.metadata_["prompt_message_id"] == str(action.prompt_message_id)

    await service.revert(action.id, director)
    assert await _count(pg_session, BOQMarkup, BOQMarkup.boq_id == site["bill"].id) == 0


@pytest.mark.asyncio
async def test_a_markup_edited_by_hand_is_not_undone(pg_session, site) -> None:
    service = ChatActionService(pg_session)
    action = await _propose(pg_session, site, "propose_boq_markup", {"name": "Overhead", "percentage": 8})
    director = await service.viewer(site["director"].id)
    await service.apply(action.id, director)
    markup = (await pg_session.execute(select(BOQMarkup).where(BOQMarkup.boq_id == site["bill"].id))).scalars().one()
    markup.percentage = "9"
    await pg_session.flush()
    with pytest.raises(ActionConflictError):
        await service.revert(action.id, director)


# ── T16: a read-only user asks the chat to edit the BOQ ─────────────────────


@pytest.mark.asyncio
async def test_a_read_only_user_is_refused_and_nothing_is_written(pg_session, site) -> None:
    # A change order needs changeorders.create (editor); the platform lets a viewer edit a BOQ in a
    # project they belong to, so the BOQ markup follows the API rule and is covered by the stranger test.
    service = ChatActionService(pg_session)
    action = await _propose(
        pg_session,
        site,
        "propose_draft_change_order",
        {
            "title": "Extra lights",
            "reason_category": "client_request",
            "lines": [{"description": "Bollard light", "quantity": 2, "unit": "pcs", "unit_rate": 240}],
        },
        who="viewer",
    )
    viewer = await service.viewer(site["viewer"].id)
    [dto] = await service.to_dtos([action], viewer)
    assert not dto.can_apply and dto.blocked_reason_key == "erp_chat.action.blocked.permission"
    with pytest.raises(ActionPermissionError):
        await service.apply(action.id, viewer)
    assert await _count(pg_session, ChangeOrder, ChangeOrder.project_id == site["project"].id) == 0
    assert (await service.get_visible(action.id, viewer)).status == "proposed"


@pytest.mark.asyncio
async def test_a_stranger_cannot_propose_into_the_project(pg_session, site) -> None:
    result = await propose_tool_result(
        pg_session,
        tool_name="propose_boq_markup",
        args={"name": "Overhead", "percentage": 8},
        user_id=site["stranger"].id,
        project_id=site["project"].id,
    )
    assert result["renderer"] == "error"


# ── changeorder.draft ───────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_a_change_order_is_drafted_with_priced_lines_and_deleted_on_undo(pg_session, site) -> None:
    service = ChatActionService(pg_session)
    action = await _propose(
        pg_session,
        site,
        "propose_draft_change_order",
        {
            "title": "Two extra light fixtures",
            "reason_category": "client_request",
            "lines": [{"description": "Bollard light", "quantity": 2, "unit": "pcs", "unit_rate": 240}],
        },
    )
    assert await _count(pg_session, ChangeOrder, ChangeOrder.project_id == site["project"].id) == 0
    fields = {f.key: f for f in (await service.to_dtos([action], await service.viewer(site["editor"].id)))[0].fields}
    assert fields["cost_impact"].value == 480 and fields["cost_impact"].currency == "USD"

    director = await service.viewer(site["director"].id)
    applied = await service.apply(action.id, director)
    order = (
        (await pg_session.execute(select(ChangeOrder).where(ChangeOrder.project_id == site["project"].id)))
        .scalars()
        .one()
    )
    assert order.status == "draft" and Decimal(order.cost_impact) == Decimal("480")
    assert order.code and str(order.id) == applied.applied_entity_id

    await service.revert(action.id, director)
    assert await _count(pg_session, ChangeOrder, ChangeOrder.project_id == site["project"].id) == 0


# ── bim.sum_to_boq ──────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_slab_volume_on_level_two_is_summed_linked_and_undone(pg_session, site) -> None:
    model = BIMModel(project_id=site["project"].id, name="Structure", status="ready")
    pg_session.add(model)
    await pg_session.flush()
    for stable, etype, storey, volume in (
        ("a", "IfcSlab", "Level 2", 12.5),
        ("b", "IfcSlab", "Level 2", 7.5),
        ("c", "IfcSlab", "Level 1", 40),
        ("d", "IfcWall", "Level 2", 9),
    ):
        pg_session.add(
            BIMElement(
                model_id=model.id, stable_id=stable, element_type=etype, storey=storey, quantities={"volume": volume}
            )
        )
    await pg_session.flush()

    service = ChatActionService(pg_session)
    action = await _propose(
        pg_session,
        site,
        "propose_bim_sum_quantity",
        {"model_id": str(model.id), "element_type": "slab", "storey": "Level 2", "quantity_kind": "volume"},
    )
    assert action.payload["quantity"] == "20" and len(action.payload["element_ids"]) == 2
    before = await _count(pg_session, Position, Position.boq_id == site["bill"].id)

    director = await service.viewer(site["director"].id)
    await service.apply(action.id, director)
    assert await _count(pg_session, Position, Position.boq_id == site["bill"].id) == before + 1
    assert (
        await _count(pg_session, BOQElementLink, BOQElementLink.boq_position_id == uuid.UUID(action.applied_entity_id))
        == 2
    )

    await service.revert(action.id, director)
    assert await _count(pg_session, Position, Position.boq_id == site["bill"].id) == before
    assert await _count(pg_session, BOQElementLink) == 0


@pytest.mark.asyncio
async def test_no_matching_element_is_refused_with_a_reason(pg_session, site) -> None:
    model = BIMModel(project_id=site["project"].id, name="Structure", status="ready")
    pg_session.add(model)
    await pg_session.flush()
    with pytest.raises(ActionValidationError) as exc:
        await _propose(
            pg_session, site, "propose_bim_sum_quantity", {"model_id": str(model.id), "quantity_kind": "volume"}
        )
    assert exc.value.code == "no_elements"


# ── dwg.count_blocks ────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_light_fixtures_are_counted_by_block_into_positions_and_undone(pg_session, site, monkeypatch) -> None:
    from app.modules.dwg_takeoff.service import DwgTakeoffService

    drawing = DwgDrawing(
        project_id=site["project"].id, name="Site lighting", filename="light.dxf", file_path="x", created_by="t"
    )
    pg_session.add(drawing)
    await pg_session.flush()
    entities = [{"type": "INSERT", "block_name": "LIGHT-A", "layer": "E-LITE"}] * 3 + [
        {"type": "INSERT", "block_name": "LIGHT-B", "layer": "E-LITE"},
        {"type": "INSERT", "block_name": "TREE", "layer": "L-PLNT"},
    ]

    async def _entities(self, drawing_id, *, visible_layers=None):
        return entities

    monkeypatch.setattr(DwgTakeoffService, "get_entities", _entities)
    service = ChatActionService(pg_session)
    action = await _propose(
        pg_session, site, "propose_dwg_count_blocks", {"drawing_id": str(drawing.id), "block_name": "light"}
    )
    assert [(i["block_name"], i["count"]) for i in action.payload["lines"]] == [("LIGHT-A", 3), ("LIGHT-B", 1)]
    before = await _count(pg_session, Position, Position.boq_id == site["bill"].id)

    director = await service.viewer(site["director"].id)
    await service.apply(action.id, director)
    created = (
        (
            await pg_session.execute(
                select(Position).where(Position.boq_id == site["bill"].id, Position.source == "ai_match")
            )
        )
        .scalars()
        .all()
    )
    assert sorted((p.unit, Decimal(p.quantity)) for p in created) == [("pcs", Decimal("1")), ("pcs", Decimal("3"))]

    await service.revert(action.id, director)
    assert await _count(pg_session, Position, Position.boq_id == site["bill"].id) == before


# ── takeoff.propose_shapes ──────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_shapes_are_a_preview_until_accepted_then_measurements_and_undone(pg_session, site, monkeypatch) -> None:
    from app.modules.takeoff.service import TakeoffService

    doc = TakeoffDocument(
        project_id=site["project"].id,
        owner_id=site["director"].id,
        filename="yard.pdf",
        pages=3,
        page_scales={"defaultScale": {"pixelsPerUnit": 10.0, "unitLabel": "m"}, "byPage": {}},
    )
    pg_session.add(doc)
    await pg_session.flush()

    square = [{"x": 0, "y": 0}, {"x": 100, "y": 0}, {"x": 100, "y": 100}, {"x": 0, "y": 100}]
    calls: list[bool] = []

    async def _recognize(self, doc_id, page, scale, *, user_id="", persist=True):
        calls.append(persist)
        return {
            "candidates": [
                {"type": "area", "points": square, "value": 100.0, "confidence": 0.85, "reason": "rectangle"},
                {"type": "area", "points": square[:3], "value": 50.0, "confidence": 0.4, "reason": "polygon"},
            ],
            "page": page,
            "source": "vector_recognize",
            "notes": None,
        }

    monkeypatch.setattr(TakeoffService, "recognize_candidates", _recognize)
    service = ChatActionService(pg_session)
    action = await _propose(
        pg_session, site, "propose_takeoff_shapes", {"document_id": str(doc.id), "page": 2, "label": "Driveway"}
    )
    assert calls == [False]  # detection never stores proposal rows
    assert await _count(pg_session, TakeoffMeasurement, TakeoffMeasurement.document_id == str(doc.id)) == 0
    [dto] = await service.to_dtos([action], await service.viewer(site["editor"].id))
    assert dto.preview_kind == "shapes" and len(dto.shapes) == 2
    assert any(n.key.endswith("shapes_low_confidence") for n in dto.notes)

    # The person switches the weak shape off, then accepts.
    await service.patch(action.id, await service.viewer(site["editor"].id), {"excluded": ["s1"]})
    director = await service.viewer(site["director"].id)
    await service.apply(action.id, director)
    rows = (
        (await pg_session.execute(select(TakeoffMeasurement).where(TakeoffMeasurement.document_id == str(doc.id))))
        .scalars()
        .all()
    )
    assert len(rows) == 1 and rows[0].review_status == "confirmed" and rows[0].group_name == "Driveway"

    await service.revert(action.id, director)
    assert await _count(pg_session, TakeoffMeasurement, TakeoffMeasurement.document_id == str(doc.id)) == 0


# ── One undo per action, for a whole turn ───────────────────────────────────


@pytest.mark.asyncio
async def test_batch_revert_undoes_each_action_and_reports_the_one_it_cannot(pg_session, site) -> None:
    service = ChatActionService(pg_session)
    a = await _propose(pg_session, site, "propose_boq_markup", {"name": "Overhead", "percentage": 8})
    b = await _propose(
        pg_session, site, "propose_boq_markup", {"name": "Profit", "percentage": 5, "category": "profit"}
    )
    director = await service.viewer(site["director"].id)
    await service.apply_batch([a.id, b.id], director)
    assert await _count(pg_session, BOQMarkup, BOQMarkup.boq_id == site["bill"].id) == 2

    profit = (await pg_session.execute(select(BOQMarkup).where(BOQMarkup.name == "Profit"))).scalars().one()
    profit.percentage = "6"  # edited by hand: its undo must be refused, the other must go through
    await pg_session.flush()

    reverted, errors = await service.batch_revert(director, batch_id="turn-1")
    assert [r.id for r in reverted] == [a.id]
    assert [e["id"] for e in errors] == [b.id] and errors[0]["code"] == "changed_since_apply"
    assert await _count(pg_session, BOQMarkup, BOQMarkup.boq_id == site["bill"].id) == 1
    # Each undone action has its own audit row.
    rows = (
        (await pg_session.execute(select(ActivityLog.action).where(ActivityLog.module == "erp_chat"))).scalars().all()
    )
    assert rows.count("reverted") == 1


# ── Citations (C2) ──────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_a_question_with_no_source_says_so_instead_of_answering(pg_session, site) -> None:
    from app.modules.erp_chat.document_tools import handle_ask_documents

    result = await handle_ask_documents(
        pg_session,
        {"project_id": str(site["project"].id), "question": "What depth does the spec give for the base rock?"},
        str(site["editor"].id),
    )
    assert result["renderer"] == "document_answer"
    assert result["data"]["status"] == "not_found" and result["data"]["citations"] == []
    assert "do not know" in result["summary"]


@pytest.mark.asyncio
async def test_a_stranger_gets_no_document_answer(pg_session, site) -> None:
    from app.modules.erp_chat.document_tools import handle_ask_documents

    result = await handle_ask_documents(
        pg_session, {"project_id": str(site["project"].id), "question": "anything"}, str(site["stranger"].id)
    )
    assert result["renderer"] == "error"


# ── takeoff.draw_* (chat draws on PDF and DWG) ──────────────────────────────


def _room(x0: float, y0: float, x1: float, y1: float) -> dict[str, Any]:
    return {
        "items": [
            ("l", (x0, y0), (x1, y0)),
            ("l", (x1, y0), (x1, y1)),
            ("l", (x1, y1), (x0, y1)),
            ("l", (x0, y1), (x0, y0)),
        ]
    }


@pytest.fixture
def eighth_inch_pdf(monkeypatch: pytest.MonkeyPatch) -> float:
    """A vector page with one 24 ft x 24.04 ft room at 1/8" = 1'-0"; the PDF file is faked."""
    from pathlib import Path

    from app.modules.erp_chat import regions
    from app.modules.takeoff.scale_math import ppu_from_ratio

    ppm = ppu_from_ratio(96)
    drawings = [_room(100, 100, 100 + 3 * 72, 100 + 3.005 * 72)]
    monkeypatch.setattr(regions, "_pdf_path", lambda doc: Path("site.pdf"))
    monkeypatch.setattr(regions, "_read_pdf_page", lambda path, page, region, want_image: (drawings, [], None))
    return ppm


@pytest.mark.asyncio
async def test_a_drawn_area_is_in_sq_ft_linked_to_boq_on_apply_and_undone(pg_session, site, eighth_inch_pdf) -> None:
    site["project"].metadata_ = {"unit_system": "imperial"}
    doc = TakeoffDocument(
        project_id=site["project"].id,
        owner_id=site["director"].id,
        filename="yard.pdf",
        pages=2,
        page_scales={"byPage": {"1": {"pixelsPerUnit": eighth_inch_pdf, "unitLabel": "m"}}},
    )
    pg_session.add(doc)
    await pg_session.flush()
    service = ChatActionService(pg_session)
    action = await _propose(
        pg_session,
        site,
        "propose_draw_area",
        {
            "document_id": str(doc.id),
            "page": 1,
            "feature_ids": ["L1"],
            "label": "Patio",
            "boq_position_id": str(site["paving"].id),
            "confidence": 0.95,
        },
    )
    [dto] = await service.to_dtos([action], await service.viewer(site["editor"].id))
    total = next(f for f in dto.fields if f.key == "shape_total")
    assert total.unit == "sq ft" and float(total.value) == pytest.approx(577, abs=0.5)
    assert dto.shapes[0]["space"] == "pdf_pt" and dto.shapes[0]["document_id"] == str(doc.id)
    assert action.confidence == pytest.approx(0.85)  # the detector's rectangle score caps the model's 0.95

    director = await service.viewer(site["director"].id)
    await service.apply(action.id, director)
    [row] = (
        (await pg_session.execute(select(TakeoffMeasurement).where(TakeoffMeasurement.document_id == str(doc.id))))
        .scalars()
        .all()
    )
    assert float(row.measurement_value) == pytest.approx(577 * 0.09290304, rel=1e-3)  # stored metric
    assert str(row.linked_boq_position_id) == str(site["paving"].id) and row.group_name == "Patio"

    await service.revert(action.id, director)
    assert await _count(pg_session, TakeoffMeasurement, TakeoffMeasurement.document_id == str(doc.id)) == 0


@pytest.mark.asyncio
async def test_a_bad_feature_id_or_a_foreign_position_is_refused(pg_session, site, eighth_inch_pdf) -> None:
    doc = TakeoffDocument(project_id=site["project"].id, owner_id=site["director"].id, filename="y.pdf", pages=1)
    other = Project(name="Other", owner_id=site["stranger"].id, currency="USD")
    pg_session.add_all([doc, other])
    await pg_session.flush()
    other_bill = BOQ(project_id=other.id, name="Other bill")
    pg_session.add(other_bill)
    await pg_session.flush()
    foreign = await _line(pg_session, other_bill, "01", "Foreign")
    with pytest.raises(ActionValidationError) as bad:
        await _propose(pg_session, site, "propose_draw_area", {"document_id": str(doc.id), "feature_ids": ["L9"]})
    assert bad.value.code == "unknown_feature"
    with pytest.raises(ActionValidationError) as off:
        await _propose(
            pg_session,
            site,
            "propose_draw_area",
            {"document_id": str(doc.id), "points": [{"x": 700, "y": 700}, {"x": 800, "y": 700}, {"x": 800, "y": 800}]},
        )
    assert off.value.code == "points_off_drawing"
    from app.modules.erp_chat.actions.base import ActionNotFoundError

    with pytest.raises(ActionNotFoundError):
        await _propose(
            pg_session,
            site,
            "propose_draw_area",
            {"document_id": str(doc.id), "feature_ids": ["L1"], "boq_position_id": str(foreign.id)},
        )
    result = await propose_tool_result(
        pg_session,
        tool_name="propose_draw_area",
        args={"document_id": str(doc.id), "feature_ids": ["L1"]},
        user_id=site["stranger"].id,
        project_id=site["project"].id,
    )
    assert result["renderer"] == "error"


@pytest.mark.asyncio
async def test_dwg_area_from_an_entity_uses_scale_times_unit_factor(pg_session, site, monkeypatch) -> None:
    from app.modules.dwg_takeoff.models import DwgAnnotation
    from app.modules.erp_chat import regions

    site["project"].metadata_ = {"unit_system": "imperial"}
    drawing = DwgDrawing(project_id=site["project"].id, name="Slab", filename="s.dxf", file_path="x", created_by="t")
    pg_session.add(drawing)
    await pg_session.flush()
    square = [{"x": 0, "y": 0}, {"x": 120, "y": 0}, {"x": 120, "y": 120}, {"x": 0, "y": 120}]
    entities = [{"id": "e1", "type": "LWPOLYLINE", "layer": "A-SLAB", "closed": True, "vertices": square}]

    async def _load(session, drawing):
        return entities, 0.0254  # inches at 1:1

    monkeypatch.setattr(regions, "load_dwg", _load)
    service = ChatActionService(pg_session)
    action = await _propose(
        pg_session, site, "propose_draw_area", {"document_id": str(drawing.id), "entity_ids": ["e1"], "label": "Slab"}
    )
    [dto] = await service.to_dtos([action], await service.viewer(site["editor"].id))
    total = next(f for f in dto.fields if f.key == "shape_total")
    assert total.unit == "sq ft" and float(total.value) == pytest.approx(100.0)
    assert dto.shapes[0]["space"] == "dwg_world"

    director = await service.viewer(site["director"].id)
    await service.apply(action.id, director)
    [ann] = (
        (await pg_session.execute(select(DwgAnnotation).where(DwgAnnotation.drawing_id == drawing.id))).scalars().all()
    )
    assert float(ann.measurement_value) == pytest.approx(14400.0)  # raw units, the viewer applies the scale
    await service.revert(action.id, director)
    assert await _count(pg_session, DwgAnnotation, DwgAnnotation.drawing_id == drawing.id) == 0
