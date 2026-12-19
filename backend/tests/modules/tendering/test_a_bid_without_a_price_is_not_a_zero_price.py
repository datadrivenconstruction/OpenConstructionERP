"""A bid with no amount is unpriced, not a zero price, and a decided tender keeps its winner.

* ``compare_bids`` reported a bid total of 0 as 100% under the budget; it is now
  marked ``deviation_known = False``.
* ``get_bid_analysis`` counted such a bid as the minimum and let it drag the mean.
* ``apply_winner`` awarded a bid that carried no price at all.
* ``update_bid`` let a bid status flip after the award: the winner could be
  rejected or another bid accepted, so the bids named a different firm than the award.

Run:
    cd backend
    python -m pytest tests/modules/tendering/test_a_bid_without_a_price_is_not_a_zero_price.py -v
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException

import app.modules.boq.service as boq_service_module
from app.modules.tendering.schemas import BidCreate, BidUpdate, PackageCreate
from app.modules.tendering.service import TenderingService

PROJECT_ID = uuid.uuid4()


class _StubRepo:
    def __init__(self) -> None:
        self.packages: dict[uuid.UUID, Any] = {}
        self.bids: dict[uuid.UUID, Any] = {}

    async def create_package(self, package: Any) -> Any:
        package.id = uuid.uuid4()
        package.created_at = package.updated_at = datetime.now(UTC)
        package.bids = []
        package.boq_id = uuid.uuid4()
        self.packages[package.id] = package
        return package

    async def get_package_by_id(self, package_id: uuid.UUID) -> Any:
        return self.packages.get(package_id)

    async def update_package_fields(self, package_id: uuid.UUID, **fields: Any) -> None:
        for key, value in fields.items():
            setattr(self.packages[package_id], key, value)

    async def create_bid(self, bid: Any) -> Any:
        bid.id = uuid.uuid4()
        bid.created_at = bid.updated_at = datetime.now(UTC)
        self.bids[bid.id] = bid
        return bid

    async def get_bid_by_id(self, bid_id: uuid.UUID) -> Any:
        return self.bids.get(bid_id)

    async def update_bid_fields(self, bid_id: uuid.UUID, **fields: Any) -> None:
        for key, value in fields.items():
            setattr(self.bids[bid_id], key, value)

    async def list_bids_for_package(self, package_id: uuid.UUID) -> list[Any]:
        return [b for b in self.bids.values() if b.package_id == package_id]


def _service() -> TenderingService:
    svc = TenderingService.__new__(TenderingService)
    svc.session = SimpleNamespace()
    svc.repo = _StubRepo()
    return svc


async def _package(svc: TenderingService, package_status: str = "evaluating") -> Any:
    package = await svc.create_package(PackageCreate(project_id=PROJECT_ID, name="Concrete works"))
    package.status = package_status
    return package


def _stub_boq(monkeypatch: pytest.MonkeyPatch) -> None:
    position = SimpleNamespace(
        id=uuid.uuid4(),
        quantity=Decimal("1"),
        unit_rate=Decimal("1000"),
        total=Decimal("1000"),
        description="Slab",
        unit="m3",
        ordinal="01",
        currency="EUR",
    )

    class _BOQ:
        def __init__(self, _session: Any) -> None:
            pass

        async def get_boq_with_positions(self, _boq_id: Any) -> Any:
            return SimpleNamespace(positions=[position])

    monkeypatch.setattr(boq_service_module, "BOQService", _BOQ)


@pytest.mark.asyncio
async def test_a_bid_without_an_amount_has_no_known_deviation(monkeypatch: pytest.MonkeyPatch) -> None:
    _stub_boq(monkeypatch)
    svc = _service()
    package = await _package(svc)
    await svc.create_bid(package.id, BidCreate(company_name="Empty", total_amount="0", currency="EUR"))
    await svc.create_bid(package.id, BidCreate(company_name="Priced", total_amount="1100", currency="EUR"))

    totals = {t["company_name"]: t for t in (await svc.compare_bids(package.id)).bid_totals}

    assert totals["Empty"]["deviation_known"] is False
    assert totals["Empty"]["deviation_pct"] == 0.0
    assert totals["Priced"]["deviation_known"] is True
    assert totals["Priced"]["deviation_pct"] == pytest.approx(10.0)


@pytest.mark.asyncio
async def test_an_unpriced_bid_stays_out_of_the_spread() -> None:
    svc = _service()
    package = await _package(svc)
    for name, amount in (("Empty", "0"), ("A", "1000"), ("B", "1200")):
        await svc.create_bid(package.id, BidCreate(company_name=name, total_amount=amount, currency="EUR"))

    async def _scalars_all(*_a: Any, **_k: Any) -> Any:
        return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: list(svc.repo.bids.values())))

    svc.session = SimpleNamespace(execute=_scalars_all)

    async def _no_sealed(_ids: Any) -> set:
        return set()

    svc._closed_sealed_ids = _no_sealed  # type: ignore[method-assign]

    analysis = await svc.get_bid_analysis(PROJECT_ID)

    assert analysis.spread.min == 1000.0
    assert analysis.spread.mean == 1100.0
    assert analysis.spread.sample_size == 2


@pytest.mark.asyncio
async def test_a_bid_with_no_price_cannot_be_awarded() -> None:
    svc = _service()
    package = await _package(svc)
    bid = await svc.create_bid(package.id, BidCreate(company_name="Empty", total_amount="0", currency="EUR"))

    with pytest.raises(HTTPException) as exc:
        await svc.apply_winner(package.id, bid.id)

    assert exc.value.status_code == 409
    assert svc.repo.packages[package.id].status == "evaluating"


@pytest.mark.asyncio
@pytest.mark.parametrize("package_status", ["awarded", "closed"])
async def test_the_winner_of_a_decided_package_keeps_its_status(package_status: str) -> None:
    svc = _service()
    package = await _package(svc, "collecting")
    winner = await svc.create_bid(
        package.id, BidCreate(company_name="Won", total_amount="900", currency="EUR", status="submitted")
    )
    loser = await svc.create_bid(
        package.id, BidCreate(company_name="Lost", total_amount="950", currency="EUR", status="submitted")
    )
    package.status = package_status
    winner.status = "accepted"
    loser.status = "rejected"

    with pytest.raises(HTTPException) as exc:
        await svc.update_bid(winner.id, BidUpdate(status="rejected"))
    assert exc.value.status_code == 409
    with pytest.raises(HTTPException):
        await svc.update_bid(loser.id, BidUpdate(status="accepted"))

    assert (winner.status, loser.status) == ("accepted", "rejected")


@pytest.mark.asyncio
async def test_a_bid_status_still_changes_before_the_award() -> None:
    svc = _service()
    package = await _package(svc)
    bid = await svc.create_bid(package.id, BidCreate(company_name="A", total_amount="900", currency="EUR"))

    await svc.update_bid(bid.id, BidUpdate(status="rejected"))

    assert svc.repo.bids[bid.id].status == "rejected"
