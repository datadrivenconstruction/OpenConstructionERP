# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""A change order approved outside the platform is recorded, not approved here.

It keeps the original approval date for every period report, names the outside
party instead of a user, says who recorded it and when, and has the effects of
an approval once. New change orders keep the normal route.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

import app.modules.notifications._wave5_cross_module_subscribers as w5
from app.core.audit_log import ActivityLog, log_activity
from app.core.events import Event, event_bus
from app.core.permissions import permission_registry
from app.dependencies import get_current_user_payload
from app.modules.accounting_sync.models import AccountingConnection
from app.modules.boq.models import BOQ, Position
from app.modules.changeorders.models import ChangeOrder, ChangeOrderItem
from app.modules.changeorders.permissions import register_changeorder_permissions
from app.modules.changeorders.router import _order_response, router
from app.modules.changeorders.schemas import ChangeOrderCreate, ChangeOrderUpdate, ExternalApprovalRequest
from app.modules.changeorders.service import ChangeOrderService
from app.modules.changeorders.validators import register_changeorders_validation_rules
from app.modules.contracts.models import Contract, ContractLine, ProgressClaim, SovAdjustment
from app.modules.contracts.service import ContractsService
from app.modules.documents.models import Document
from app.modules.finance.models import ProjectBudget
from app.modules.projects.models import Project
from app.modules.users.models import User
from tests._pg import isolated_engine
from tests.modules._control_pg import build_app, http

pytestmark = pytest.mark.asyncio

BASE = Decimal("100000")
ORIGINAL = date(2026, 3, 10)


@pytest_asyncio.fixture
async def world(monkeypatch: pytest.MonkeyPatch):
    register_changeorders_validation_rules()
    register_changeorder_permissions()
    published: list[tuple[str, dict]] = []
    monkeypatch.setattr(event_bus, "publish_detached", lambda name, data, **_: published.append((name, data)))
    async with isolated_engine() as engine:
        factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
        monkeypatch.setattr(w5, "async_session_factory", factory)
        async with factory() as session:
            user = User(
                email=f"ext-{uuid.uuid4().hex[:8]}@example.com",
                hashed_password="x",
                role="manager",
                full_name="Rec Order",
            )
            session.add(user)
            await session.flush()
            project = Project(
                name="Town hall", owner_id=user.id, currency="USD", country_code="US", budget_estimate="100000"
            )
            session.add(project)
            await session.flush()
            contract = Contract(
                code=f"CT-{uuid.uuid4().hex[:8]}",
                title="Main works",
                project_id=project.id,
                contract_type="lump_sum",
                status="active",
                currency="USD",
                total_value=BASE,
                original_contract_value=BASE,
                retention_percent=Decimal("10"),
            )
            bill = BOQ(project_id=project.id, name="Main bill")
            evidence = Document(project_id=project.id, name="amendment-1-signed.pdf")
            session.add_all([contract, bill, evidence])
            await session.flush()
            session.add(
                ContractLine(
                    contract_id=contract.id,
                    code="A",
                    description="Structure",
                    quantity=Decimal("1"),
                    unit_rate=BASE,
                    total_value=BASE,
                    original_value=BASE,
                )
            )
            await session.commit()
            yield SimpleNamespace(
                factory=factory,
                user=user,
                project=project,
                contract=contract,
                evidence=evidence,
                published=published,
            )


async def _draft(
    world, *, amount: str = "12500.50", linked: bool = True, author: uuid.UUID | None = None, code: str = "CO-001"
) -> uuid.UUID:
    async with world.factory() as session:
        order = ChangeOrder(
            project_id=world.project.id,
            code=code,
            title="Extra piling",
            status="draft",
            cost_impact=Decimal(amount),
            currency="USD",
            metadata_={"contract_id": str(world.contract.id)} if linked else {},
        )
        session.add(order)
        await session.flush()
        if Decimal(amount):
            session.add(
                ChangeOrderItem(
                    change_order_id=order.id,
                    description="Bored pile",
                    change_type="added",
                    new_quantity=Decimal("1"),
                    new_rate=Decimal(amount),
                    cost_delta=Decimal(amount),
                    unit="nr",
                )
            )
        if author:
            await log_activity(
                session, actor_id=author, entity_type="change_order", entity_id=order.id, action="created"
            )
        await session.commit()
        return order.id


async def _colleague(world) -> uuid.UUID:
    async with world.factory() as session:
        user = User(
            email=f"ext-{uuid.uuid4().hex[:8]}@example.com", hashed_password="x", role="manager", full_name="Col"
        )
        session.add(user)
        await session.commit()
        return user.id


def _request(world, **changes) -> ExternalApprovalRequest:
    values = {
        "approved_on": ORIGINAL,
        "party": "Town council",
        "reference": "Amendment 1",
        "evidence_document_ids": [world.evidence.id],
    }
    return ExternalApprovalRequest(**{**values, **changes})


async def _record(world, order_id: uuid.UUID, *, by: uuid.UUID | None = None, **changes) -> ChangeOrder:
    async with world.factory() as session:
        order = await ChangeOrderService(session).record_external_approval(
            order_id, _request(world, **changes), str(by or world.user.id)
        )
        await session.commit()
        return order


async def _refused(world, order_id: uuid.UUID, **changes) -> HTTPException:
    with pytest.raises(HTTPException) as refused:
        await _record(world, order_id, **changes)
    async with world.factory() as session:
        assert (await session.get(ChangeOrder, order_id)).status == "draft"
    return refused.value


def _rules(exc: HTTPException) -> set[str]:
    return {e["rule_id"] for e in exc.detail["errors"]}


async def _claim(world, status: str, start: date, end: date, number: str) -> uuid.UUID:
    async with world.factory() as session:
        claim = ProgressClaim(
            contract_id=world.contract.id,
            claim_number=number,
            currency="USD",
            status=status,
            period_start=start.isoformat(),
            period_end=end.isoformat(),
            period_from=start,
            period_to=end,
        )
        session.add(claim)
        await session.commit()
        return claim.id


async def test_the_record_shows_the_outside_party_and_who_entered_it(world) -> None:
    order_id = await _draft(world)
    await _record(world, order_id, effective_on=date(2026, 3, 15))

    async with world.factory() as session:
        order = await session.get(ChangeOrder, order_id)
        assert order.status == "approved"
        assert order.approved_at == "2026-03-10"
        assert order.approved_by is None and order.submitted_by is None
        shown = (await _order_response(session, order)).external_approval
        assert shown is not None
        assert (shown.approved_on, shown.effective_on) == (ORIGINAL, date(2026, 3, 15))
        assert (shown.party, shown.reference) == ("Town council", "Amendment 1")
        assert shown.documents == [{"id": str(world.evidence.id), "name": "amendment-1-signed.pdf"}]
        assert shown.recorded_by_name == "Rec Order"
        assert shown.recorded_at.date() == datetime.now(UTC).date()
        log = (await session.execute(select(ActivityLog).where(ActivityLog.entity_id == str(order_id)))).scalar_one()
        assert log.to_status == "approved"
        assert "2026-03-10" in log.reason and datetime.now(UTC).date().isoformat() in log.reason
        assert log.metadata_["external_approval"]["approved_on"] == "2026-03-10"
        assert log.metadata_["external_approval"]["recorded_by"] == str(world.user.id)


async def test_the_effects_land_once_and_a_second_recording_is_refused(world) -> None:
    order_id = await _draft(world)
    await _record(world, order_id)
    with pytest.raises(HTTPException) as again:
        await _record(world, order_id)
    assert _rules(again.value) == {"changeorders.status_transition"}

    [event] = [data for name, data in world.published if name == "changeorder.approved"]
    assert event["approved_on"] == "2026-03-10"
    assert event["approved_by"] is None and event["approved_outside"] is True
    for _ in range(2):
        await w5._on_changeorder_approved_contract(Event(name="changeorder.approved", data=event))

    amount = Decimal("12500.50")
    async with world.factory() as session:
        assert (await session.get(Contract, world.contract.id)).total_value == BASE + amount
        assert Decimal(str((await session.get(Project, world.project.id)).budget_estimate)) == BASE + amount
        [budget] = (await session.execute(select(ProjectBudget))).scalars().all()
        assert budget.revised_budget == amount
        sections = (await session.execute(select(Position).where(Position.unit == "section"))).scalars().all()
        assert len(sections) == 1
        stamped = (await session.get(ChangeOrder, order_id)).metadata_
        assert stamped["external_approval"]["approved_on"] == "2026-03-10"
        assert stamped["writeback"]["boq_section_id"] == str(sections[0].id)
        assert stamped["writeback"]["budget_row_id"] == str(budget.id)
        [adjustment] = (await session.execute(select(SovAdjustment))).scalars().all()
        assert adjustment.delta_value == amount
        assert adjustment.approved_on == ORIGINAL


async def test_a_time_only_change_needs_no_money(world) -> None:
    order_id = await _draft(world, amount="0")
    order = await _record(world, order_id)
    assert order.status == "approved"


async def test_a_payment_application_places_the_change_by_its_original_date(world) -> None:
    march = await _claim(world, "draft", date(2026, 3, 1), date(2026, 3, 31), "PC-3")
    april = await _claim(world, "draft", date(2026, 4, 1), date(2026, 4, 30), "PC-4")
    order_id = await _draft(world)
    await _record(world, order_id)
    [event] = [data for name, data in world.published if name == "changeorder.approved"]
    await w5._on_changeorder_approved_contract(Event(name="changeorder.approved", data=event))

    async with world.factory() as session:
        service = ContractsService(session)
        in_march = (await service.build_form_application("aia-application", march))["change_order_summary"]
        in_april = (await service.build_form_application("aia-application", april))["change_order_summary"]
    assert Decimal(in_march["this_period"]["additions"]) == Decimal("12500.50")
    assert Decimal(in_april["this_period"]["additions"]) == 0
    assert Decimal(in_april["previous"]["additions"]) == Decimal("12500.50")


async def test_a_future_or_missing_date_is_refused(world) -> None:
    order_id = await _draft(world)
    tomorrow = datetime.now(UTC).date() + timedelta(days=1)
    assert _rules(await _refused(world, order_id, approved_on=tomorrow)) == {"changeorders.external_dates"}
    assert _rules(await _refused(world, order_id, approved_on=None)) == {"changeorders.external_dates"}


async def test_the_party_and_the_evidence_or_a_reason_are_required(world) -> None:
    order_id = await _draft(world)
    refused = await _refused(world, order_id, party=" ", evidence_document_ids=[], no_evidence_reason="  ")
    assert _rules(refused) == {"changeorders.external_party", "changeorders.external_evidence"}
    order_id = await _draft(world, author=await _colleague(world), code="CO-002")
    order = await _record(world, order_id, evidence_document_ids=[], no_evidence_reason="Archive lost in a flood")
    assert order.metadata_["external_approval"]["no_evidence_reason"] == "Archive lost in a flood"


async def test_evidence_from_another_project_is_refused(world) -> None:
    async with world.factory() as session:
        other = Project(name="Other", owner_id=world.user.id, currency="USD")
        session.add(other)
        await session.flush()
        foreign = Document(project_id=other.id, name="foreign.pdf")
        session.add(foreign)
        await session.commit()
    order_id = await _draft(world)
    refused = await _refused(world, order_id, evidence_document_ids=[world.evidence.id, foreign.id])
    assert _rules(refused) == {"changeorders.external_evidence"}
    assert "foreign.pdf" not in str(refused.detail)


REASON = {"evidence_document_ids": [], "no_evidence_reason": "Archive lost in a flood"}


async def _nothing_posted(world) -> None:
    assert world.published == []
    async with world.factory() as session:
        assert (await session.get(Contract, world.contract.id)).total_value == BASE
        assert Decimal(str((await session.get(Project, world.project.id)).budget_estimate)) == BASE
        for model in (ProjectBudget, SovAdjustment, Position):
            assert (await session.execute(select(model))).scalars().all() == []


async def test_the_author_alone_needs_a_document(world) -> None:
    # Through create_order, so the author is the one the platform itself logs.
    async with world.factory() as session:
        order = await ChangeOrderService(session).create_order(
            ChangeOrderCreate(project_id=world.project.id, title="Own", cost_impact="500", currency="USD"),
            str(world.user.id),
        )
        await session.commit()
        order_id = order.id
    refused = await _refused(world, order_id, **REASON)
    assert refused.status_code == 422
    assert _rules(refused) == {"changeorders.external_evidence"}
    [error] = refused.detail["errors"]
    assert error["suggestion"] == "Attach the document or ask a colleague to record it."
    await _nothing_posted(world)
    assert (await _record(world, order_id)).status == "approved"


async def test_a_colleague_may_record_with_a_reason(world) -> None:
    order_id = await _draft(world, author=world.user.id)
    order = await _record(world, order_id, by=await _colleague(world), **REASON)
    assert order.status == "approved"


async def test_an_order_without_a_known_author_needs_a_document(world) -> None:
    order_id = await _draft(world)
    assert _rules(await _refused(world, order_id, **REASON)) == {"changeorders.external_evidence"}
    await _nothing_posted(world)


@pytest.mark.parametrize("submitter_kept", [True, False])
async def test_a_returned_draft_keeps_the_check_for_its_submitter(world, submitter_kept: bool) -> None:
    order_id = await _draft(world, author=await _colleague(world))
    async with world.factory() as session:
        await ChangeOrderService(session).submit_order(order_id, str(world.user.id))
        order = await session.get(ChangeOrder, order_id)
        order.status = "draft"
        if not submitter_kept:
            order.submitted_by = None
        await session.commit()
    world.published.clear()
    assert _rules(await _refused(world, order_id, **REASON)) == {"changeorders.external_evidence"}
    await _nothing_posted(world)
    assert (await _record(world, order_id, by=await _colleague(world), **REASON)).status == "approved"


async def test_a_document_deleted_later_leaves_the_order_readable(world) -> None:
    order_id = await _draft(world)
    await _record(world, order_id)
    async with world.factory() as session:
        await session.delete(await session.get(Document, world.evidence.id))
        await session.commit()
    async with world.factory() as session:
        shown = (await _order_response(session, await session.get(ChangeOrder, order_id))).external_approval
    assert shown is not None
    assert shown.documents == [{"id": str(world.evidence.id), "name": "amendment-1-signed.pdf"}]


async def test_two_records_at_once_post_the_money_once(world) -> None:
    order_id = await _draft(world)
    results = await asyncio.gather(_record(world, order_id), _record(world, order_id), return_exceptions=True)
    [refused] = [r for r in results if isinstance(r, BaseException)]
    assert isinstance(refused, HTTPException)
    assert _rules(refused) == {"changeorders.status_transition"}
    assert [name for name, _ in world.published].count("changeorder.approved") == 1
    async with world.factory() as session:
        assert Decimal(str((await session.get(Project, world.project.id)).budget_estimate)) == BASE + Decimal(
            "12500.50"
        )
        [budget] = (await session.execute(select(ProjectBudget))).scalars().all()
        assert budget.revised_budget == Decimal("12500.50")


async def test_a_certified_period_warns_before_anything_is_written(world) -> None:
    await _claim(world, "certified", date(2026, 2, 1), date(2026, 2, 28), "PC-2")
    await _claim(world, "certified", date(2026, 3, 1), date(2026, 3, 31), "PC-3")
    order_id = await _draft(world)
    refused = await _refused(world, order_id)
    assert refused.status_code == 409
    assert refused.detail["error"] == "period_already_certified"
    # February ended before the approval, so only March is named.
    assert [p["label"] for p in refused.detail["periods"]] == ["PC-3"]
    assert "PC-3" in refused.detail["message"] and refused.detail["suggestion"]
    assert world.published == []

    order = await _record(world, order_id, confirm_closed_period=True)
    assert order.status == "approved"
    assert [p["label"] for p in order.metadata_["external_approval"]["confirmed_closed_periods"]] == ["PC-3"]


async def test_a_ledger_locked_through_the_date_warns_too(world) -> None:
    async with world.factory() as session:
        session.add(
            AccountingConnection(name="Main ledger", provider="file", lock_date=date(2026, 3, 31), project_ids=[])
        )
        await session.commit()
    refused = await _refused(world, await _draft(world, linked=False))
    assert [(p["kind"], p["label"]) for p in refused.detail["periods"]] == [("ledger", "Main ledger")]


async def test_a_submitted_order_stays_in_the_normal_route(world) -> None:
    order_id = await _draft(world)
    async with world.factory() as session:
        await ChangeOrderService(session).submit_order(order_id, str(world.user.id))
        await session.commit()
    with pytest.raises(HTTPException) as refused:
        await _record(world, order_id)
    assert _rules(refused.value) == {"changeorders.status_transition"}
    async with world.factory() as session:
        with pytest.raises(HTTPException) as own:
            await ChangeOrderService(session).approve_order(order_id, str(world.user.id))
    assert own.value.status_code == 403


async def test_a_client_cannot_write_the_outside_approval_as_metadata(world) -> None:
    forged = {"external_approval": {"approved_on": "2020-01-01", "party": "Nobody"}, "note": "kept"}
    async with world.factory() as session:
        service = ChangeOrderService(session)
        order = await service.create_order(
            ChangeOrderCreate(project_id=world.project.id, title="Forged", metadata=forged)
        )
        assert order.metadata_ == {"note": "kept"}
        order = await service.update_order(order.id, ChangeOrderUpdate(metadata=forged))
        assert "external_approval" not in order.metadata_


async def _post(world, order_id: uuid.UUID, user: User) -> int:
    async with world.factory() as session:
        app = build_app(router, "/co", session, user.id)

        async def payload() -> dict:
            return {"sub": str(user.id), "role": user.role, "permissions": []}

        app.dependency_overrides[get_current_user_payload] = payload
        body = _request(world).model_dump(mode="json")
        async with http(app) as client:
            return (await client.post(f"/co/{order_id}/record-external-approval/", json=body)).status_code


async def test_the_route_needs_the_approve_permission_and_the_project(world) -> None:
    assert not permission_registry.role_has_permission("editor", "changeorders.approve")
    async with world.factory() as session:
        editor = User(email=f"e-{uuid.uuid4().hex[:8]}@example.com", hashed_password="x", role="editor")
        stranger = User(email=f"s-{uuid.uuid4().hex[:8]}@example.com", hashed_password="x", role="manager")
        session.add_all([editor, stranger])
        await session.commit()
    order_id = await _draft(world)
    assert await _post(world, order_id, editor) == 403
    assert await _post(world, order_id, stranger) == 404
    assert await _post(world, order_id, world.user) == 200
