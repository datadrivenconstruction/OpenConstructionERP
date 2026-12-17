"""A client offer with markups included in unit rates shows sale rates only and adds up to the bill's net.

A subcontractor's lump sum sits in its own section; overhead, profit and contingency are bill-wide
and a warranty reserve applies to one section only. The client must see every line, the lump sum
included, at its sale price, no markup line and no rounding line, and the lines must add up to the
net the estimator sees in the bill. Each section carries the markups that apply to it, not an
average over the whole bill.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from decimal import Decimal

import pytest
import pytest_asyncio
from sqlalchemy import select

import app.core.audit_log  # noqa: F401 - registers ActivityLog with Base
from app.modules.boq.models import BOQ, BOQMarkup, Position
from app.modules.boq.service import BOQService
from app.modules.offers.schemas import OfferCreate, OfferUpdate
from app.modules.offers.service import OfferService
from app.modules.projects.models import Project
from app.modules.users.models import User
from tests._pg import transactional_session

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def session() -> AsyncIterator:
    async with transactional_session() as s:
        yield s


async def _bill(session):
    tag = uuid.uuid4().hex[:8]
    owner = User(email=f"offer-{tag}@example.test", hashed_password="x", full_name="Offer Owner")
    session.add(owner)
    await session.flush()
    project = Project(name=f"Yard {tag}", owner_id=owner.id, currency="USD", country_code="US", locale="en")
    session.add(project)
    await session.flush()
    boq = BOQ(project_id=project.id, name=f"Bid schedule {tag}")
    session.add(boq)
    await session.flush()

    def section(ordinal: str, name: str, order: int) -> Position:
        return Position(
            boq_id=boq.id, ordinal=ordinal, description=name, unit="", quantity="0", unit_rate="0", total="0",
            sort_order=order,
        )  # fmt: skip

    demolition, paving = section("01", "Demolition", 1), section("02", "Paving", 10)
    session.add_all([demolition, paving])
    await session.flush()
    rows = [
        (demolition, "01.001", "Demolition, subcontract quotation", "LS", "1", "22000.00", 2),
        (paving, "02.001", "Pavers on sand bed", "sf", "577", "18.37", 11),
        (paving, "02.002", "Crushed stone base", "cy", "35", "145.10", 12),
    ]
    for parent, ordinal, description, unit, qty, rate, order in rows:
        session.add(
            Position(
                boq_id=boq.id, parent_id=parent.id, ordinal=ordinal, description=description, unit=unit,
                quantity=qty, unit_rate=rate, total=str(Decimal(qty) * Decimal(rate)), sort_order=order,
            )
        )  # fmt: skip
    markups = [
        ("Overhead", "overhead", "10", "direct_cost", None, 1),
        ("Profit", "profit", "8", "cumulative", None, 2),
        ("Contingency", "contingency", "5", "direct_cost", None, 3),
        ("Sales tax", "tax", "7", "cumulative", None, 4),
        ("Warranty reserve", "other", "3", "direct_cost", paving.id, 99),
    ]
    for name, category, pct, apply_to, scope, order in markups:
        session.add(
            BOQMarkup(
                boq_id=boq.id, name=name, category=category, markup_type="percentage", percentage=pct,
                apply_to=apply_to, is_active=True, sort_order=order, scope_position_id=scope,
            )
        )  # fmt: skip
    await session.flush()
    return owner, project, boq


async def test_every_line_carries_its_own_markups_and_the_lines_add_up_to_the_net(session) -> None:
    owner, project, boq = await _bill(session)
    service = OfferService(session)
    offer = await service.create(OfferCreate(project_id=project.id, boq_id=boq.id), str(owner.id))
    assert offer.markup_presentation == "spread"

    items = [ln for ln in offer.lines if ln["kind"] == "item"]
    assert [ln["role"] for ln in items] == ["lump_sum", "base", "base"]
    assert not any(ln.get("rounding") for ln in items)
    demolition, pavers, stone = items
    # The subcontractor's 22,000 carries overhead, profit and contingency: k = 1 + 0.10 + 0.088 + 0.05.
    # As the largest line with quantity 1 it also takes the cents the rounded paving rates lose
    # (at most half a cent per unit of quantity), so rate and total stay equal.
    assert abs(Decimal(demolition["total"]) - Decimal("27236.00")) <= Decimal("0.005") * (577 + 35)
    assert demolition["unit_rate"] == ""
    # Paving also carries its own 3 % warranty reserve: k = 1.268, rates printed to the cent.
    assert (pavers["unit_rate"], pavers["total"]) == ("23.29", "13438.33")
    assert (stone["unit_rate"], stone["total"]) == ("183.99", "6439.65")

    structured = await BOQService(session).get_boq_structured(boq.id)
    bill_net = Decimal(str(structured.direct_cost)) + sum(
        (Decimal(str(m.amount)) for m in structured.markups if m.category != "tax"), Decimal("0")
    )
    printed = sum((Decimal(ln["total"]) for ln in items), Decimal("0"))
    assert printed == Decimal(offer.totals["net"]) == bill_net.quantize(Decimal("0.01"))
    assert offer.totals["rounding_gap"] == "0.00"


async def test_markup_lines_come_back_when_the_estimator_turns_spreading_off(session) -> None:
    owner, project, boq = await _bill(session)
    service = OfferService(session)
    offer = await service.create(OfferCreate(project_id=project.id, boq_id=boq.id), str(owner.id))
    spread_net = offer.totals["net"]

    offer = await service.update(offer.id, OfferUpdate(markup_presentation="lines"))

    items = [ln for ln in offer.lines if ln["kind"] == "item"]
    assert items[0]["total"] == "22000.00"
    assert [ln["description"] for ln in items if ln["role"] == "markup"] == [
        "Overhead",
        "Profit",
        "Contingency",
        "Warranty reserve",
    ]
    assert offer.totals["net"] == spread_net


async def test_a_line_priced_with_a_quantity_factor_prints_the_priced_quantity_and_adds_up(session) -> None:
    owner, project, boq = await _bill(session)
    section = (
        await session.execute(select(Position).where(Position.boq_id == boq.id, Position.ordinal == "02"))
    ).scalar_one()
    session.add(
        Position(
            boq_id=boq.id, parent_id=section.id, ordinal="02.003", description="Edge restraint", unit="lf",
            net_quantity="100", quantity_factor="1.05", quantity="105", unit_rate="4.10", total="430.50",
            sort_order=13,
        )
    )  # fmt: skip
    await session.flush()
    offer = await OfferService(session).create(OfferCreate(project_id=project.id, boq_id=boq.id), str(owner.id))

    items = [ln for ln in offer.lines if ln["kind"] == "item"]
    edge = next(ln for ln in items if ln["ordinal"] == "02.003")
    assert Decimal(edge["quantity"]) == Decimal("105")
    printed = sum((Decimal(ln["total"]) for ln in items), Decimal("0"))
    assert printed == Decimal(offer.totals["net"])
    assert offer.totals["rounding_gap"] == "0.00"
