# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Net quantity x factor = priced quantity, with position > section > bill > 1.

Run:
    cd backend
    python -m pytest tests/modules/boq/test_quantity_factor.py -q
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from types import SimpleNamespace

import pytest
import pytest_asyncio
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.validation.engine import ValidationContext
from app.modules.boq.models import BOQ
from app.modules.boq.quantity_factor import priced_quantity, resolve_factor, section_chain
from app.modules.boq.schemas import BulkPositionUpdate, PositionCreate, PositionUpdate
from app.modules.boq.service import BOQService
from app.modules.boq.validators import QuantityFactorIsSound
from app.modules.projects.models import Project
from app.modules.users.models import User
from tests._pg import transactional_session

# ── Pure resolution ─────────────────────────────────────────────────────────


def test_resolution_order_is_position_section_bill_default() -> None:
    assert resolve_factor("1.05", ["1.2"], "1.1") == (Decimal("1.05"), "position")
    assert resolve_factor(None, [None, "1.2"], "1.1") == (Decimal("1.2"), "section")
    assert resolve_factor(None, [None], "1.1") == (Decimal("1.1"), "boq")
    assert resolve_factor(None, [], None) == (Decimal("1"), "default")


def test_priced_quantity_is_exact_decimal() -> None:
    assert priced_quantity("12.5", Decimal("1.05")) == "13.1250"
    assert priced_quantity("0.1", Decimal("3")) == "0.3000"


def test_section_chain_walks_up_nearest_first() -> None:
    top = SimpleNamespace(id=1, parent_id=None, quantity_factor="1.3")
    sub = SimpleNamespace(id=2, parent_id=1, quantity_factor=None)
    line = SimpleNamespace(id=3, parent_id=2, quantity_factor=None)
    assert section_chain(line, {1: top, 2: sub, 3: line}) == [None, "1.3"]


def test_schema_refuses_factor_out_of_range() -> None:
    for bad in ("0", "-1", "10.01"):
        with pytest.raises(ValidationError):
            PositionUpdate(quantity_factor=Decimal(bad))
    assert PositionUpdate(quantity_factor=Decimal("10")).quantity_factor == Decimal("10")


def test_bulk_updates_may_set_factor_and_note() -> None:
    ids = [uuid.uuid4()]
    payload = BulkPositionUpdate(ids=ids, updates={"quantity_factor": "1.1", "quantity_factor_note": "waste"})
    assert payload.updates == {"quantity_factor": "1.1", "quantity_factor_note": "waste"}


# ── Validation rule ─────────────────────────────────────────────────────────


async def _findings(rows: list[dict]) -> list:
    ctx = ValidationContext(data={"positions": rows}, metadata={"locale": "en"})
    return await QuantityFactorIsSound().validate(ctx)


@pytest.mark.asyncio
async def test_rule_warns_without_reason_and_errors_out_of_range() -> None:
    rows = [
        {"id": "a", "ordinal": "01", "quantity_factor": "1.05"},
        {"id": "b", "ordinal": "02", "quantity_factor": "1.05", "quantity_factor_note": "5 % waste"},
        {"id": "c", "ordinal": "03", "quantity_factor": "0"},
        {"id": "d", "ordinal": "04", "quantity_factor": "11"},
        {"id": "e", "ordinal": "05", "quantity_factor": "1"},
        {"id": "f", "ordinal": "06"},
    ]
    found = {r.element_ref: (r.severity.value, r.details["check"]) for r in await _findings(rows)}
    assert found == {
        "a": ("warning", "no_reason"),
        "c": ("error", "out_of_range"),
        "d": ("error", "out_of_range"),
    }


# ── Service, against the database ───────────────────────────────────────────


@pytest_asyncio.fixture
async def session() -> AsyncSession:
    async with transactional_session() as s:
        yield s


async def _bill(session: AsyncSession, factor: str | None = None) -> tuple[BOQService, uuid.UUID]:
    owner = User(email=f"qf-{uuid.uuid4().hex[:8]}@example.com", hashed_password="x", full_name="E", role="admin")
    session.add(owner)
    await session.flush()
    project = Project(name=f"QF {uuid.uuid4().hex[:6]}", currency="EUR", region="DE", owner_id=owner.id)
    session.add(project)
    await session.flush()
    boq = BOQ(
        project_id=project.id, name="Bill", status="draft", metadata_={"quantity_factor": factor} if factor else {}
    )
    session.add(boq)
    await session.flush()
    return BOQService(session), boq.id


async def _add(svc: BOQService, boq_id: uuid.UUID, ordinal: str, **kw):
    base = {"description": ordinal, "unit": "m3", "quantity": 0.0, "unit_rate": Decimal("100")}
    base.update(kw)
    return await svc.add_position(PositionCreate(boq_id=boq_id, ordinal=ordinal, **base))


@pytest.mark.asyncio
async def test_lines_price_net_times_effective_factor(session: AsyncSession) -> None:
    svc, boq_id = await _bill(session, factor="1.1")
    section = await _add(svc, boq_id, "01", unit="section", unit_rate=Decimal("0"))
    await svc.update_position(section.id, PositionUpdate(quantity_factor=Decimal("1.2")))

    a = await _add(svc, boq_id, "01.01", parent_id=section.id, net_quantity=Decimal("10"))
    b = await _add(svc, boq_id, "02", net_quantity=Decimal("10"))
    c = await _add(
        svc, boq_id, "01.02", parent_id=section.id, net_quantity=Decimal("10"), quantity_factor=Decimal("1.05")
    )
    d = await _add(svc, boq_id, "03", quantity=7.0)

    assert (Decimal(a.quantity), Decimal(a.total)) == (Decimal("12"), Decimal("1200"))
    assert (Decimal(b.quantity), Decimal(b.total)) == (Decimal("11"), Decimal("1100"))
    assert (Decimal(c.quantity), Decimal(c.total)) == (Decimal("10.5"), Decimal("1050"))
    # Entered directly: no factor touches it, not even the bill default.
    assert (Decimal(d.quantity), d.net_quantity) == (Decimal("7"), None)


@pytest.mark.asyncio
async def test_changing_bill_or_section_default_reprices_factored_lines(session: AsyncSession) -> None:
    svc, boq_id = await _bill(session, factor="1.1")
    section = await _add(svc, boq_id, "01", unit="section", unit_rate=Decimal("0"))
    a = await _add(svc, boq_id, "01.01", parent_id=section.id, net_quantity=Decimal("10"))
    b = await _add(svc, boq_id, "02", net_quantity=Decimal("10"))
    d = await _add(svc, boq_id, "03", quantity=7.0)
    assert Decimal(a.quantity) == Decimal("11")

    assert await svc.set_boq_quantity_factor(boq_id, Decimal("1.25")) == 2
    await svc.update_position(section.id, PositionUpdate(quantity_factor=Decimal("1.5")))
    rows = {p.ordinal: p for p in await svc.position_repo.list_all_for_boq(boq_id)}
    assert Decimal(rows["01.01"].quantity) == Decimal("15")
    assert Decimal(rows["01.01"].total) == Decimal("1500")
    assert Decimal(rows["02"].quantity) == Decimal("12.5")
    assert Decimal(rows["03"].quantity) == Decimal("7")
    assert b.id and d.id


@pytest.mark.asyncio
async def test_factor_edit_keeps_link_and_direct_quantity_leaves_factor_mode(session: AsyncSession) -> None:
    svc, boq_id = await _bill(session)
    line = await _add(svc, boq_id, "01", quantity=12.5, metadata={"bim_qty_source": {"model": "m"}})

    # Setting a factor on a directly entered line takes its quantity as net.
    line = await svc.update_position(
        line.id, PositionUpdate(quantity_factor=Decimal("1.05"), quantity_factor_note="5 % waste")
    )
    assert (Decimal(line.net_quantity), Decimal(line.quantity)) == (Decimal("12.5"), Decimal("13.125"))
    assert "bim_qty_source" in line.metadata_
    assert Decimal(line.total) == Decimal("1312.5")

    # A linked measurement arriving as quantity feeds the net quantity.
    line = await svc.update_position(
        line.id, PositionUpdate(quantity=20.0, metadata={"bim_qty_source": {"model": "m2"}})
    )
    assert (Decimal(line.net_quantity), Decimal(line.quantity)) == (Decimal("20"), Decimal("21"))

    # A typed quantity is entered directly and leaves factor mode.
    line = await svc.update_position(line.id, PositionUpdate(quantity=30.0))
    assert (line.net_quantity, Decimal(line.quantity)) == (None, Decimal("30"))


@pytest.mark.asyncio
async def test_bulk_set_factor_on_selection(session: AsyncSession) -> None:
    svc, boq_id = await _bill(session)
    a = await _add(svc, boq_id, "01", quantity=10.0)
    b = await _add(svc, boq_id, "02", quantity=4.0)
    result = await svc.bulk_update_positions(
        boq_id,
        BulkPositionUpdate(ids=[a.id, b.id], updates={"quantity_factor": "1.25", "quantity_factor_note": "bulking"}),
    )
    assert result.updated == 2
    rows = {p.ordinal: p for p in await svc.position_repo.list_all_for_boq(boq_id)}
    assert Decimal(rows["01"].quantity) == Decimal("12.5")
    assert Decimal(rows["02"].quantity) == Decimal("5")
    assert rows["02"].quantity_factor_note == "bulking"
