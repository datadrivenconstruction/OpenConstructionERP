"""The request workspace against a database: read the bill with its requests, save every draft or none."""

from __future__ import annotations

import time
import uuid
from decimal import Decimal
from typing import AsyncIterator

import pytest
import pytest_asyncio
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import func, select

from app.modules.boq.models import BOQ, Position
from app.modules.projects.models import Project
from app.modules.rfq_bidding.models import RFQ
from app.modules.rfq_bidding.resource_usage import load_usage
from app.modules.rfq_bidding.schemas import RFQCreate, RFQLineUpdate
from app.modules.rfq_bidding.service import RFQService
from app.modules.rfq_bidding.workspace_schemas import WorkspaceSave
from app.modules.rfq_bidding.workspace_service import RequestWorkspaceService
from app.modules.rfq_bidding.workspace_validators import register_workspace_validation_rules
from app.modules.tendering.models import TenderPackage
from app.modules.tendering.package_contents import line_components, read_scope
from app.modules.tendering.service import TenderingService
from app.modules.users.models import User
from tests._pg import transactional_session


@pytest_asyncio.fixture
async def session() -> AsyncIterator:
    register_workspace_validation_rules()
    async with transactional_session() as s:
        yield s


def _res(name: str, kind: str, unit: str, norm: str, rate: str) -> dict:
    return {"name": name, "type": kind, "unit": unit, "quantity": norm, "unit_rate": rate}


async def _bill(session, *, currency: str = "EUR") -> tuple[BOQ, dict[str, Position]]:
    """The bill of the worked example in test_request_workspace_math: 2,000.00 over three lines."""
    owner = User(email=f"b{uuid.uuid4().hex[:8]}@firm.test", hashed_password="x", role="editor")
    session.add(owner)
    await session.flush()
    project = Project(id=uuid.uuid4(), name="North", owner_id=owner.id, currency=currency)
    session.add(project)
    await session.flush()
    boq = BOQ(project_id=project.id, name="Bill")
    session.add(boq)
    await session.flush()

    def row(ordinal, unit, qty, rate, total, order, parent=None, resources=None):
        return Position(
            boq_id=boq.id,
            parent_id=parent,
            ordinal=ordinal,
            description=f"Line {ordinal}",
            unit=unit,
            quantity=qty,
            unit_rate=rate,
            total=total,
            sort_order=order,
            metadata_={"resources": resources or []},
        )

    section = row("1", "section", "0", "0", "0", 0)
    session.add(section)
    await session.flush()
    rows = {
        "1": section,
        "1.1": row(
            "1.1",
            "m3",
            "10",
            "100",
            "1000",
            1,
            section.id,
            [_res("Concrete", "material", "m3", "1", "60"), _res("Crew", "labor", "h", "2", "20")],
        ),
        "1.2": row("1.2", "m2", "4", "100", "400", 2, section.id, [_res("Roofer", "subcontractor", "m2", "1", "100")]),
        "1.3": row("1.3", "m2", "50", "12", "600", 3, section.id),
    }
    session.add_all([rows["1.1"], rows["1.2"], rows["1.3"]])
    await session.flush()
    return boq, rows


async def _keys(session, boq: BOQ) -> dict[str, str]:
    return {o.name: o.key for o in await RFQService(session).list_boq_resources(boq.id)}


def _draft(client_id: str, kind: str, *lines: dict, **extra) -> dict:
    return {"client_id": client_id, "kind": kind, "title": f"Draft {client_id}", "lines": list(lines), **extra}


def _line(position: Position, quantity: str, key: str | None = None, **extra) -> dict:
    return {"resource_key": key, "portions": [{"position_id": str(position.id), "quantity": quantity}], **extra}


async def _count(session, model) -> int:
    return (await session.execute(select(func.count()).select_from(model))).scalar_one()


async def test_two_drafts_are_created_together_and_the_bill_reads_sixty_percent(session) -> None:
    boq, rows = await _bill(session)
    keys = await _keys(session, boq)
    out = await RequestWorkspaceService(session).save(
        boq.id,
        WorkspaceSave(
            drafts=[
                _draft("a", "tender_package", _line(rows["1.3"], "50"), deadline="2027-02-01"),
                _draft("b", "rfq", _line(rows["1.1"], "10", keys["Concrete"]), contact_ids=[]),
            ]
        ),
        None,
    )
    assert [(c.client_id, c.kind) for c in out.created] == [("a", "tender_package"), ("b", "rfq")]
    assert (out.coverage.value_requested, out.coverage.percent) == (Decimal("1200.00"), Decimal("60.0"))

    rfq = await RFQService(session).get_rfq(out.created[1].id)
    (line,) = rfq.lines
    assert (rfq.status, rfq.currency_code) == ("draft", "EUR")
    assert (line.description, line.unit, line.quantity) == ("Concrete", "m3", Decimal("10.0000"))
    package = await session.get(TenderPackage, out.created[0].id)
    assert [e["position_id"] for e in package.metadata_["line_item_template"]] == [str(rows["1.3"].id)]
    assert read_scope(package.metadata_) is None

    page = await RequestWorkspaceService(session).read(boq.id)
    assert page.coverage == out.coverage
    nodes = {n.ordinal: n for n in page.nodes}
    concrete, crew = nodes["1.1"].components
    assert (concrete.requested, crew.requested) == (Decimal("10"), None)
    assert [page.requests[i].kind for i in concrete.requested_by] == ["rfq"]
    assert nodes["1.3"].requested == Decimal("50")
    assert {r["rule_id"]: r["passed"] for r in page.validation["results"]} == {
        "rfq.quantity_requested_once": True,
        "rfq.bill_fully_requested": False,
    }


async def test_a_package_over_a_line_and_one_resource_of_another_leaves_the_rest_out(session) -> None:
    boq, rows = await _bill(session)
    keys = await _keys(session, boq)
    out = await RequestWorkspaceService(session).save(
        boq.id,
        WorkspaceSave(
            drafts=[_draft("a", "tender_package", _line(rows["1.2"], "4"), _line(rows["1.1"], "20", keys["Crew"]))]
        ),
        None,
    )
    package = await session.get(TenderPackage, out.created[0].id)
    scope = read_scope(package.metadata_)
    assert [c.name for c in line_components(rows["1.1"], scope) if c.included] == ["Crew"]
    assert [c.name for c in line_components(rows["1.2"], scope) if c.included] == ["Roofer"]
    # 40 of every 100 of line 1.1, and all of 1.2.
    page = await RequestWorkspaceService(session).read(boq.id)
    assert page.coverage.value_requested == Decimal("800.00")


async def test_a_quantity_requested_twice_is_refused_until_accepted_and_then_recorded(session) -> None:
    boq, rows = await _bill(session)
    keys = await _keys(session, boq)
    service = RequestWorkspaceService(session)
    drafts = [
        _draft("a", "rfq", _line(rows["1.1"], "10", keys["Concrete"])),
        _draft("b", "rfq", _line(rows["1.1"], "10")),
    ]
    with pytest.raises(HTTPException) as exc:
        await service.save(boq.id, WorkspaceSave(drafts=drafts), None)
    assert (exc.value.status_code, exc.value.detail["code"], exc.value.detail["total"]) == (409, "requested_twice", 1)
    (item,) = exc.value.detail["items"]
    assert (item["name"], item["bill_quantity"], item["requested_quantity"]) == ("Concrete", "10", "20")
    assert await _count(session, RFQ) == 0

    buyer = str((await session.get(Project, boq.project_id)).owner_id)
    out = await service.save(boq.id, WorkspaceSave(drafts=drafts, accept_excess=True), buyer)
    rfq = await RFQService(session).get_rfq(out.created[0].id)
    assert (rfq.metadata_["accepted_excess"]["by"], rfq.metadata_["accepted_excess"]["quantities"]) == (buyer, 1)
    page = await service.read(boq.id)
    failed = [r for r in page.validation["results"] if r["rule_id"] == "rfq.quantity_requested_once"]
    assert [r["passed"] for r in failed] == [False]
    # Another line can still be requested without being asked about this one again.
    await service.save(boq.id, WorkspaceSave(drafts=[_draft("c", "rfq", _line(rows["1.3"], "50"))]), None)


async def test_a_failure_in_the_last_draft_leaves_nothing_behind(session, monkeypatch) -> None:
    boq, rows = await _bill(session)

    async def broken(*_args, **_kwargs):
        raise RuntimeError("no room")

    monkeypatch.setattr(TenderingService, "create_package_from_boq", broken)
    drafts = [
        _draft("a", "rfq", _line(rows["1.2"], "4")),
        _draft("b", "tender_package", _line(rows["1.3"], "50")),
    ]
    with pytest.raises(RuntimeError):
        await RequestWorkspaceService(session).save(boq.id, WorkspaceSave(drafts=drafts), None)
    assert (await _count(session, RFQ), await _count(session, TenderPackage)) == (0, 0)


async def test_a_row_of_another_bill_or_a_heading_is_refused(session) -> None:
    boq, rows = await _bill(session)
    _, foreign = await _bill(session)
    for position in (foreign["1.3"], rows["1"]):
        with pytest.raises(HTTPException) as exc:
            await RequestWorkspaceService(session).save(
                boq.id, WorkspaceSave(drafts=[_draft("a", "rfq", _line(position, "1"))]), None
            )
        assert (exc.value.status_code, exc.value.detail) == (422, {"code": "bill_changed", "drafts": {"a": 1}})


async def test_a_project_without_a_currency_is_told_so(session) -> None:
    boq, rows = await _bill(session, currency="")
    with pytest.raises(HTTPException) as exc:
        await RequestWorkspaceService(session).save(
            boq.id, WorkspaceSave(drafts=[_draft("a", "rfq", _line(rows["1.3"], "50"))]), None
        )
    assert exc.value.detail == {"code": "currency_missing"}


async def test_an_rfq_from_the_resource_summary_and_an_edited_quantity_both_count(session) -> None:
    boq, rows = await _bill(session)
    keys = await _keys(session, boq)
    service = RFQService(session)
    rfq = await service.create_rfq(
        RFQCreate(project_id=boq.project_id, title="Steel", boq_id=boq.id, boq_resource_keys=[keys["Concrete"]])
    )
    page = await RequestWorkspaceService(session).read(boq.id)
    assert page.coverage.value_requested == Decimal("600.00")

    await service.update_line(rfq.id, rfq.lines[0].id, RFQLineUpdate(quantity="5"))
    page = await RequestWorkspaceService(session).read(boq.id)
    assert page.coverage.value_requested == Decimal("300.00")

    await service.update_rfq(rfq.id, _status("cancelled"))
    page = await RequestWorkspaceService(session).read(boq.id)
    assert page.coverage.value_requested == Decimal("0.00")
    assert rows


def _status(value: str):
    from app.modules.rfq_bidding.schemas import RFQUpdate

    return RFQUpdate(status=value)


async def test_a_whole_line_marks_its_resources_in_the_resource_summary(session) -> None:
    boq, rows = await _bill(session)
    keys = await _keys(session, boq)
    out = await RequestWorkspaceService(session).save(
        boq.id, WorkspaceSave(drafts=[_draft("a", "rfq", _line(rows["1.1"], "10"))]), None
    )
    usage = await load_usage(session, boq.id)
    assert set(usage) == {keys["Concrete"], keys["Crew"]}
    assert usage[keys["Crew"]][0]["id"] == str(out.created[0].id)


@pytest.mark.parametrize(
    "lines",
    [
        [],
        [{"resource_key": None, "portions": [{"position_id": str(uuid.uuid4()), "quantity": "-1"}]}],
        [{"resource_key": None, "portions": [{"position_id": str(uuid.uuid4())}, {"position_id": str(uuid.uuid4())}]}],
    ],
)
def test_a_malformed_draft_is_refused(lines: list) -> None:
    with pytest.raises(ValidationError):
        WorkspaceSave(drafts=[{"client_id": "a", "kind": "rfq", "title": "T", "lines": lines}])


async def test_a_bill_of_five_thousand_lines_is_read_and_packaged(session) -> None:
    boq, _ = await _bill(session)
    many = [
        Position(
            boq_id=boq.id,
            ordinal=f"2.{i}",
            description=f"Line {i}",
            unit="m2",
            quantity="3",
            unit_rate="10",
            total="30",
            sort_order=10 + i,
            metadata_={"resources": [_res("Board", "material", "m2", "1", "6"), _res("Fixer", "labor", "h", "1", "4")]},
        )
        for i in range(5000)
    ]
    session.add_all(many)
    await session.flush()
    key = (await _keys(session, boq))["Board"]
    session.expunge_all()

    service = RequestWorkspaceService(session)
    started = time.perf_counter()
    page = await service.read(boq.id)
    read_seconds = time.perf_counter() - started
    assert page.coverage.lines_total == 5003

    portions = [{"position_id": str(p.id), "quantity": "3"} for p in many]
    started = time.perf_counter()
    out = await service.save(
        boq.id, WorkspaceSave(drafts=[_draft("a", "rfq", {"resource_key": key, "portions": portions})]), None
    )
    print(f"\n5,000 lines: read {read_seconds:.1f}s, save {time.perf_counter() - started:.1f}s")
    rfq = await RFQService(session).get_rfq(out.created[0].id)
    assert [line.quantity for line in rfq.lines] == [Decimal("15000.0000")]
    # 60 of every 100 of 150,000.00, out of 152,000.00.
    assert out.coverage.value_requested == Decimal("90000.00")
