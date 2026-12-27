"""​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠Unit tests for :class:`ChangeOrderService` + schemas.

Covers the bug fixes bundled in v1.9.7 Phase 1:

* BUG-351 — reject writes ``rejected_by`` / ``rejected_at``, not ``approved_*``
* BUG-352 — items frozen outside ``draft``
* BUG-353 — four-eyes: submitter cannot approve or reject their own CO
* BUG-354 — unique ``(project_id, code)`` + retry-on-integrity-error
* BUG-385 — ``cost_impact`` accepted on create; PATCH of ``status`` rejected
* BUG-120 / 376 — approved cost_impact propagates to ``project.budget_estimate``
* ENH-095 — approving an already-approved CO is a no-op

Repositories and the project model are stubbed so the suite runs without a DB.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.modules.changeorders.schemas import (
    ChangeOrderCreate,
    ChangeOrderItemCreate,
    ChangeOrderUpdate,
)
from app.modules.changeorders.service import ChangeOrderService

# ── Schema tests (BUG-385) ──────────────────────────────────────────────────


def test_change_order_create_accepts_cost_impact() -> None:
    """BUG-385: ``cost_impact`` on POST must not be silently dropped."""
    payload = ChangeOrderCreate(
        project_id=uuid.uuid4(),
        title="Scope change",
        description="Add 2 extra floors",
        cost_impact="1250.50",
    )
    assert payload.cost_impact == "1250.50"


def test_change_order_create_without_cost_impact_defaults_none() -> None:
    payload = ChangeOrderCreate(project_id=uuid.uuid4(), title="Scope change")
    assert payload.cost_impact is None


def test_change_order_update_rejects_status_field() -> None:
    """BUG-385: PATCH with ``status`` must raise instead of being ignored."""
    with pytest.raises(ValidationError) as exc_info:
        ChangeOrderUpdate(status="approved")
    # Error message must steer the caller to the action endpoints.
    msg = str(exc_info.value)
    assert "submit" in msg.lower()
    assert "approve" in msg.lower()
    assert "reject" in msg.lower()


def test_change_order_update_accepts_cost_impact() -> None:
    payload = ChangeOrderUpdate(cost_impact="9999.00")
    assert payload.cost_impact == "9999.00"


def test_change_order_update_bare_payload_does_not_error() -> None:
    """A PATCH that does not touch status must not trip the status validator."""
    payload = ChangeOrderUpdate(title="Renamed CO")
    assert payload.title == "Renamed CO"
    assert payload.status is None


# ── Stubs ───────────────────────────────────────────────────────────────────


class _StubSavepoint:
    """``session.begin_nested()``: counts the savepoints an exception unwinds."""

    def __init__(self, session: _StubSession) -> None:
        self._session = session

    async def __aenter__(self) -> _StubSavepoint:
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> bool:
        if exc_type is not None:
            self._session.savepoints_rolled_back += 1
        return False


class _StubSession:
    """Minimal ``AsyncSession`` replacement for service unit tests."""

    def __init__(self) -> None:
        self.projects: dict[uuid.UUID, SimpleNamespace] = {}
        self.flushed = False
        self.rollbacks = 0
        self.savepoints_rolled_back = 0

    def begin_nested(self) -> _StubSavepoint:
        return _StubSavepoint(self)

    def add(self, _obj: Any) -> None:
        """Accept the audit row of a new order."""

    async def refresh(self, obj: Any) -> None:
        pass

    async def flush(self) -> None:
        self.flushed = True

    async def rollback(self) -> None:
        self.rollbacks += 1

    async def execute(self, stmt: Any) -> Any:
        """Answer the statement shapes :meth:`approve_order` issues.

        ``select(Project).where(...)`` is served from the in-memory dict. The
        BOQ target lookup now reads *every* unlocked bill on the project
        instead of the first one, so it asks for ``.scalars().all()`` where the
        old query asked for ``scalar_one_or_none`` - the stub answers it with
        an empty set, which is the "no unlocked bill" case these tests want.
        The change-order item fetch has never been answerable here (there is no
        real DB behind this stub); it raises so ``_apply_to_boq`` takes its
        documented fallback to whatever the stub order exposes as ``items``.
        """
        sql = str(stmt)
        if "oe_changeorders_item" in sql:
            raise RuntimeError("stub session cannot serve the change-order item query")

        try:
            project_id = stmt.whereclause.right.value  # type: ignore[attr-defined]
        except AttributeError:
            project_id = None
        project = self.projects.get(project_id) if project_id else None
        if "oe_projects_project" not in sql:
            project = None

        class _Result:
            def __init__(self, value: Any) -> None:
                self._value = value

            def scalar_one_or_none(self) -> Any:
                return self._value

            def scalars(self) -> _Result:
                return self

            def all(self) -> list[Any]:
                return [] if self._value is None else [self._value]

        return _Result(project)


class _StubRepo:
    """In-memory ``ChangeOrderRepository`` drop-in."""

    def __init__(self) -> None:
        self.orders: dict[uuid.UUID, SimpleNamespace] = {}
        self.items: dict[uuid.UUID, SimpleNamespace] = {}
        self.integrity_strikes = 0
        self._counter = 0

    async def list_items_for_order(self, order_id: uuid.UUID) -> list[SimpleNamespace]:
        return []

    async def get_by_id(self, order_id: uuid.UUID) -> SimpleNamespace | None:
        return self.orders.get(order_id)

    async def count_for_project(self, project_id: uuid.UUID) -> int:
        return sum(1 for o in self.orders.values() if o.project_id == project_id)

    async def create(self, order: SimpleNamespace) -> SimpleNamespace:
        # Simulate a unique-constraint violation for the first N attempts.
        if self.integrity_strikes > 0:
            self.integrity_strikes -= 1
            from sqlalchemy.exc import IntegrityError

            raise IntegrityError("INSERT", {}, Exception("uq_changeorders_project_code"))

        if getattr(order, "id", None) is None:
            order.id = uuid.uuid4()
        now = datetime.now(UTC)
        order.created_at = now
        order.updated_at = now
        self.orders[order.id] = order
        return order

    async def update_fields(self, order_id: uuid.UUID, **fields: Any) -> None:
        obj = self.orders.get(order_id)
        if obj is None:
            return
        for k, v in fields.items():
            setattr(obj, k, v)


def _make_service() -> tuple[ChangeOrderService, _StubSession, _StubRepo]:
    session = _StubSession()
    repo = _StubRepo()
    service = ChangeOrderService.__new__(ChangeOrderService)
    service.session = session  # type: ignore[attr-defined]
    service.repo = repo  # type: ignore[attr-defined]
    return service, session, repo


def _make_order(
    *,
    project_id: uuid.UUID,
    status: str = "draft",
    submitted_by: str | None = None,
    cost_impact: str = "0",
) -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid.uuid4(),
        project_id=project_id,
        code="CO-001",
        title="t",
        description="",
        reason_category="client_request",
        status=status,
        submitted_by=submitted_by,
        approved_by=None,
        rejected_by=None,
        submitted_at=None,
        approved_at=None,
        rejected_at=None,
        cost_impact=cost_impact,
        schedule_impact_days=0,
        currency="EUR",
        metadata_={},
    )


# ── BUG-354: unique code generation retries ─────────────────────────────────


@pytest.mark.asyncio
async def test_create_order_retries_on_integrity_error() -> None:
    """First two inserts collide; third must succeed with bumped ordinal."""
    service, session, repo = _make_service()
    repo.integrity_strikes = 2  # first two attempts raise IntegrityError

    data = ChangeOrderCreate(project_id=uuid.uuid4(), title="Contingency")
    order = await service.create_order(data)

    assert order.code == "CO-003"  # count=0, attempts 0,1,2 → ordinal 3
    # Each collision unwinds its own savepoint; the caller's transaction, and
    # any row lock it holds, is never rolled back from in here.
    assert session.savepoints_rolled_back == 2
    assert session.rollbacks == 0


# ── task #217: no silent EUR default on create ──────────────────────────────


@pytest.mark.asyncio
async def test_create_order_without_currency_does_not_become_eur() -> None:
    """A change order created without an explicit currency on a project
    that has no currency must NOT silently become 'EUR' (task #217 /
    the architecture guide ban on model-/schema-level hardcoded currency)."""
    service, session, repo = _make_service()
    pid = uuid.uuid4()
    # Project exists but carries no currency (honest-unknown project).
    session.projects[pid] = SimpleNamespace(id=pid, currency="")

    data = ChangeOrderCreate(project_id=pid, title="Scope change")
    # Schema must not inject a literal EUR either.
    assert data.currency == ""

    order = await service.create_order(data)
    assert order.currency != "EUR"
    assert order.currency == ""


@pytest.mark.asyncio
async def test_create_order_inherits_project_currency() -> None:
    """When the caller omits currency, the CO inherits the project's
    currency — a BRL project's change order is priced in BRL, not EUR."""
    service, session, repo = _make_service()
    pid = uuid.uuid4()
    session.projects[pid] = SimpleNamespace(id=pid, currency="BRL")

    data = ChangeOrderCreate(project_id=pid, title="Vila Madalena extra")
    order = await service.create_order(data)
    assert order.currency == "BRL"


@pytest.mark.asyncio
async def test_create_order_explicit_currency_is_preserved() -> None:
    """An explicit currency on the request overrides the project default."""
    service, session, repo = _make_service()
    pid = uuid.uuid4()
    session.projects[pid] = SimpleNamespace(id=pid, currency="BRL")

    data = ChangeOrderCreate(project_id=pid, title="USD-priced", currency="USD")
    order = await service.create_order(data)
    assert order.currency == "USD"


@pytest.mark.asyncio
async def test_create_order_gives_up_after_max_retries() -> None:
    service, _, repo = _make_service()
    repo.integrity_strikes = 99  # always collide

    data = ChangeOrderCreate(project_id=uuid.uuid4(), title="Doomed")
    with pytest.raises(HTTPException) as exc_info:
        await service.create_order(data)
    assert exc_info.value.status_code == 503
    assert "unique" in exc_info.value.detail.lower()


# ── BUG-351: reject writes rejected_by / rejected_at ─────────────────────────


@pytest.mark.asyncio
async def test_reject_order_populates_rejected_fields() -> None:
    service, _, repo = _make_service()
    pid = uuid.uuid4()
    submitter = str(uuid.uuid4())
    rejector = str(uuid.uuid4())

    order = _make_order(project_id=pid, status="submitted", submitted_by=submitter)
    repo.orders[order.id] = order

    result = await service.reject_order(order.id, user_id=rejector)

    assert result.status == "rejected"
    assert result.rejected_by == rejector
    assert result.rejected_at is not None
    # approved_by must stay untouched — this was the whole point of BUG-351.
    assert result.approved_by is None


# ── BUG-353: four-eyes principle ────────────────────────────────────────────


@pytest.mark.asyncio
async def test_submitter_cannot_approve_their_own_order() -> None:
    service, _, repo = _make_service()
    pid = uuid.uuid4()
    submitter = str(uuid.uuid4())

    order = _make_order(project_id=pid, status="submitted", submitted_by=submitter)
    repo.orders[order.id] = order

    with pytest.raises(HTTPException) as exc_info:
        await service.approve_order(order.id, user_id=submitter)
    assert exc_info.value.status_code == 403
    assert "four-eyes" in exc_info.value.detail.lower()


@pytest.mark.asyncio
async def test_submitter_cannot_reject_their_own_order() -> None:
    service, _, repo = _make_service()
    pid = uuid.uuid4()
    submitter = str(uuid.uuid4())

    order = _make_order(project_id=pid, status="submitted", submitted_by=submitter)
    repo.orders[order.id] = order

    with pytest.raises(HTTPException) as exc_info:
        await service.reject_order(order.id, user_id=submitter)
    assert exc_info.value.status_code == 403


# ── BUG-352: items frozen outside draft ─────────────────────────────────────


@pytest.mark.asyncio
async def test_add_item_blocked_when_submitted() -> None:
    service, _, repo = _make_service()
    order = _make_order(project_id=uuid.uuid4(), status="submitted")
    repo.orders[order.id] = order

    data = ChangeOrderItemCreate(description="extra rebar", unit="kg")
    with pytest.raises(HTTPException) as exc_info:
        await service.add_item(order.id, data)
    assert exc_info.value.status_code == 400
    assert "draft" in exc_info.value.detail.lower()


# ── BUG-120 / 376: approve propagates cost_impact to project budget ─────────


@pytest.mark.asyncio
async def test_approve_propagates_cost_impact_to_project_budget() -> None:
    service, session, repo = _make_service()
    pid = uuid.uuid4()
    submitter = str(uuid.uuid4())
    approver = str(uuid.uuid4())

    project = SimpleNamespace(id=pid, budget_estimate="100000.00")
    session.projects[pid] = project

    order = _make_order(
        project_id=pid,
        status="submitted",
        submitted_by=submitter,
        cost_impact="2500.75",
    )
    repo.orders[order.id] = order

    await service.approve_order(order.id, user_id=approver)

    # 100000.00 + 2500.75 = 102500.75
    assert project.budget_estimate == "102500.75"


@pytest.mark.asyncio
async def test_approve_is_idempotent() -> None:
    """ENH-095: re-approving an already-approved CO is a no-op, not a 400."""
    service, session, repo = _make_service()
    pid = uuid.uuid4()

    project = SimpleNamespace(id=pid, budget_estimate="50000")
    session.projects[pid] = project

    order = _make_order(
        project_id=pid,
        status="approved",
        submitted_by=str(uuid.uuid4()),
        cost_impact="500",
    )
    order.approved_by = str(uuid.uuid4())
    repo.orders[order.id] = order

    result = await service.approve_order(order.id, user_id=str(uuid.uuid4()))
    assert result.status == "approved"
    # No second writeback.
    assert project.budget_estimate == "50000"


# ── v2.6.45: CO → BOQ pushdown ──────────────────────────────────────────────


@pytest.mark.asyncio
async def test_apply_to_boq_skips_when_no_items() -> None:
    """``_apply_to_boq`` is a no-op when the order has no items."""
    service, _, _ = _make_service()
    order = _make_order(project_id=uuid.uuid4(), status="submitted")
    # Stub session.execute will raise (no real DB) — handler must catch and
    # fall through to the items-less branch via getattr() default.
    order.items = None  # type: ignore[attr-defined]

    result = await service._apply_to_boq(order)

    assert result == {"applied": False, "reason": "no_items"}


@pytest.mark.asyncio
async def test_apply_to_boq_returns_no_active_boq_when_session_yields_none() -> None:
    """When no unlocked BOQ exists for the project, ``_apply_to_boq`` skips."""
    service, _, _ = _make_service()
    order = _make_order(project_id=uuid.uuid4(), status="submitted")
    # Provide one item via the fallback path — session.execute first call
    # (ChangeOrderItem fetch) returns an empty stub; second (BOQ fetch)
    # returns None via the existing _StubSession.execute().
    order.items = [
        SimpleNamespace(
            id=uuid.uuid4(),
            description="Extra rebar",
            change_type="added",
            new_quantity="100",
            new_rate="2.5",
            unit="kg",
            sort_order=1,
        )
    ]

    result = await service._apply_to_boq(order)

    assert result.get("applied") is False
    assert result.get("reason") == "no_active_boq"
