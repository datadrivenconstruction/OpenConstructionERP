# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The path a trade package takes from the bill to the award.

Worked example: a landscape bill with a "Hardscape" heading over three lines
(pavers in sq ft, edging in lf, base in cy). The heading carries a quantity of
1 the way an imported or rolled-up bill gives it one. Three bidders price it;
the third leaves the edging unpriced, the others price it at 85 and 90 per lf.

* the heading is never a line to price (levelling, comparison, bidder rows);
* the unpriced edging is levelled at the median of the other two bids (87.50)
  and the cell says so;
* units read as people write them (sq ft, cu yd);
* a bid arriving on a draft package moves it to collecting, levelling moves it
  to evaluating, so the award is never refused for a status nobody set;
* a bidder who returns a second workbook replaces their bid instead of
  appearing twice;
* a bidder link is built on the address the staff member is using.
"""

from __future__ import annotations

import io
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest
from openpyxl import load_workbook

from app.modules.tendering.bid_portal import bid_link_url, bidder_lines, public_origin
from app.modules.tendering.schemas import BidCreate, BidLineItem, PackageCreate
from app.modules.tendering.service import TenderingService, is_heading_row
from app.modules.tendering.workbooks import BidderLine, render_bidder_xlsx
from app.modules.tendering.xlsx_import import XlsxBidImportService, previous_bid_of

PROJECT_ID = uuid.uuid4()


def _pos(pid: str, ordinal: str, text: str, unit: str, qty: str, rate: str, parent: str | None = None) -> Any:
    return SimpleNamespace(
        id=pid,
        parent_id=parent,
        ordinal=ordinal,
        description=text,
        unit=unit,
        quantity=Decimal(qty),
        unit_rate=Decimal(rate),
        total=Decimal(qty) * Decimal(rate),
        metadata_={},
    )


BILL = [
    _pos("s1", "01", "Hardscape", "section", "1", "0"),
    _pos("p1", "01.01", "Concrete pavers", "ft2", "1200", "12", "s1"),
    _pos("p2", "01.02", "Steel edging", "lf", "300", "30", "s1"),
    _pos("p3", "01.03", "Aggregate base", "cy", "40", "60", "s1"),
]


class _Repo:
    def __init__(self) -> None:
        self.packages: dict[uuid.UUID, Any] = {}
        self.bids: dict[uuid.UUID, Any] = {}

    async def create_package(self, package: Any) -> Any:
        package.id = uuid.uuid4()
        package.created_at = package.updated_at = datetime.now(UTC)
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

    async def list_bids_for_package(self, package_id: uuid.UUID) -> list[Any]:
        return [b for b in self.bids.values() if b.package_id == package_id]


async def _project(_model: Any, _pid: Any) -> Any:
    return SimpleNamespace(id=PROJECT_ID, name="Garden", currency="USD")


class _Session:
    get = staticmethod(_project)

    async def flush(self) -> None:
        return None

    async def refresh(self, _obj: Any) -> None:
        return None


def _service(monkeypatch: pytest.MonkeyPatch) -> TenderingService:
    class _BOQ:
        def __init__(self, session: Any) -> None:
            self.session = session

        async def get_boq_with_positions(self, boq_id: uuid.UUID) -> Any:
            return SimpleNamespace(id=boq_id, name="Bill", project_id=PROJECT_ID, positions=list(BILL))

    monkeypatch.setattr("app.modules.boq.service.BOQService", _BOQ)
    svc = TenderingService.__new__(TenderingService)
    svc.session = _Session()
    svc.repo = _Repo()
    return svc


def _bid(company: str, rates: dict[str, str]) -> BidCreate:
    qty = {p.id: p.quantity for p in BILL}
    items = [
        BidLineItem(
            position_id=pid,
            description=pid,
            unit="",
            quantity=float(qty[pid]),
            unit_rate=Decimal(rate),
            total=float(qty[pid] * Decimal(rate)),
        )
        for pid, rate in rates.items()
    ]
    total = sum((qty[pid] * Decimal(rate) for pid, rate in rates.items()), Decimal("0"))
    return BidCreate(
        company_name=company, currency="USD", status="submitted", total_amount=str(total), line_items=items
    )


async def _draft(svc: TenderingService) -> Any:
    package = await svc.create_package(PackageCreate(project_id=PROJECT_ID, boq_id=uuid.uuid4(), name="Hardscape"))
    package.status = "draft"  # the column default, which the in-memory rows do not apply
    return package


async def _priced_package(svc: TenderingService) -> Any:
    package = await _draft(svc)
    await svc.create_bid(package.id, _bid("Alpha Landscapes", {"p1": "11", "p2": "85", "p3": "58"}))
    await svc.create_bid(package.id, _bid("Beta Grounds", {"p1": "12", "p2": "90", "p3": "62"}))
    await svc.create_bid(package.id, _bid("Gamma Yards", {"p1": "10", "p3": "55"}))
    return package


def test_a_row_whose_unit_says_section_is_a_heading_whatever_its_figures() -> None:
    assert is_heading_row(BILL[0])
    assert not is_heading_row(BILL[1])
    assert is_heading_row(_pos("s9", "02", "Softscape", "", "0", "0"))


@pytest.mark.asyncio
async def test_levelling_fills_an_unpriced_line_with_the_median_of_the_other_bids(monkeypatch) -> None:
    svc = _service(monkeypatch)
    package = await _priced_package(svc)

    matrix = await svc.get_leveling_matrix(package.id)

    assert [r.position_id for r in matrix.rows] == ["p1", "p2", "p3"], "the heading is no line"
    assert matrix.imputation_rule == "median_of_other_bids_else_reference_rate"
    edging = next(r for r in matrix.rows if r.position_id == "p2")
    gamma = next(c for c in edging.cells if c.company_name == "Gamma Yards")
    assert gamma.status == "imputed"
    assert gamma.unit_rate == Decimal("87.50")
    assert gamma.imputed_rule == "median_of_bids"
    assert gamma.imputed_from == 2
    assert gamma.leveled_total == 87.5 * 300
    assert {r.position_id: r.unit_label for r in matrix.rows} == {"p1": "sq ft", "p2": "lf", "p3": "cu yd"}


@pytest.mark.asyncio
async def test_a_line_nobody_else_priced_falls_back_to_the_reference_rate(monkeypatch) -> None:
    svc = _service(monkeypatch)
    package = await svc.create_package(PackageCreate(project_id=PROJECT_ID, boq_id=uuid.uuid4(), name="Hardscape"))
    await svc.create_bid(package.id, _bid("Alpha Landscapes", {"p1": "11", "p3": "58"}))

    matrix = await svc.get_leveling_matrix(package.id)

    cell = next(r for r in matrix.rows if r.position_id == "p2").cells[0]
    assert (cell.status, cell.imputed_rule, cell.unit_rate) == ("imputed", "reference_rate", Decimal("30.00"))


@pytest.mark.asyncio
async def test_the_comparison_lists_lines_only_with_readable_units(monkeypatch) -> None:
    svc = _service(monkeypatch)
    package = await _priced_package(svc)

    comparison = await svc.compare_bids(package.id)

    assert [r.position_id for r in comparison.rows] == ["p1", "p2", "p3"]
    assert comparison.rows[0].unit_label == "sq ft"
    assert {t["total_lines"] for t in comparison.bid_totals} == {3}


def test_the_bidder_rows_keep_the_heading_as_a_group_and_price_only_lines() -> None:
    lines, priceable = bidder_lines(list(BILL), {})
    assert set(priceable) == {"p1", "p2", "p3"}
    assert [(row["id"], row["kind"]) for row in lines][0] == ("s1", "section")
    assert lines[0]["unit"] == "" and lines[1]["unit_label"] == "sq ft"


@pytest.mark.asyncio
async def test_work_on_a_draft_package_moves_its_status_forward(monkeypatch) -> None:
    svc = _service(monkeypatch)
    package = await _priced_package(svc)
    assert svc.repo.packages[package.id].status == "collecting", "a bid means bids are being collected"

    first = next(iter(svc.repo.bids.values()))
    assert first.submitted_at, "a submitted bid carries when it arrived"

    await svc.level_bids(package.id)
    assert svc.repo.packages[package.id].status == "evaluating"
    assert svc.repo.packages[package.id].metadata_["status_advanced"]["to"] == "evaluating"


@pytest.mark.asyncio
async def test_status_never_moves_back(monkeypatch) -> None:
    svc = _service(monkeypatch)
    package = await svc.create_package(PackageCreate(project_id=PROJECT_ID, boq_id=uuid.uuid4(), name="Hardscape"))
    svc.repo.packages[package.id].status = "evaluating"
    await svc.advance_status(package.id, "collecting")
    assert svc.repo.packages[package.id].status == "evaluating"
    svc.repo.packages[package.id].status = "awarded"
    await svc.advance_status(package.id, "evaluating")
    assert svc.repo.packages[package.id].status == "awarded"


def _workbook(company: str, prices: dict[str, int]) -> bytes:
    rows = [BidderLine(True, "01", "Hardscape", "", Decimal("0"), "s1")] + [
        BidderLine(False, p.ordinal, p.description, p.unit, p.quantity, p.id) for p in BILL[1:]
    ]
    wb = load_workbook(
        io.BytesIO(
            render_bidder_xlsx(rows, project_name="G", package_name="H", currency="USD", deadline="", locale="en")
        )
    )
    ws = wb.active
    by_id = {str(ws.cell(row=r, column=8).value): r for r in range(1, ws.max_row + 1)}
    for pid, price in prices.items():
        ws.cell(row=by_id[pid], column=5, value=price)
    for r in range(1, 12):
        if ws.cell(row=r, column=1).value == "Bidder":
            ws.cell(row=r, column=2, value=company)
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def test_the_bidder_workbook_has_framed_cells_for_name_and_date() -> None:
    rows = [BidderLine(False, "01.01", "Pavers", "ft2", Decimal("1"), "p1")]
    ws = load_workbook(
        io.BytesIO(
            render_bidder_xlsx(rows, project_name="G", package_name="H", currency="USD", deadline="", locale="en")
        )
    ).active
    labels = {ws.cell(row=r, column=1).value: r for r in range(1, 12)}
    for label in ("Bidder", "Date"):
        cell = ws.cell(row=labels[label], column=2)
        assert cell.protection.locked is False and cell.border.left.style == "medium"


@pytest.mark.asyncio
async def test_a_second_workbook_from_the_same_bidder_replaces_their_bid(monkeypatch) -> None:
    svc = _service(monkeypatch)
    package = await svc.create_package(PackageCreate(project_id=PROJECT_ID, boq_id=uuid.uuid4(), name="Hardscape"))

    async def _name_and_currency(_pkg: Any) -> tuple[str, str]:
        return "Garden", "USD"

    async def _priceable(_pkg: Any) -> dict[str, Any]:
        return bidder_lines(list(BILL), {})[1]

    svc._project_name_and_currency = _name_and_currency  # type: ignore[method-assign]
    importer = XlsxBidImportService.__new__(XlsxBidImportService)
    importer.session = svc.session
    importer.tendering = svc
    importer._x84 = SimpleNamespace(_priceable=_priceable)

    first = await importer.import_bid(
        package.id, "a.xlsx", _workbook("Alpha Landscapes", {"p1": 11}), company_name="Alpha Landscapes"
    )
    preview, _, _ = await importer.check(package.id, "b.xlsx", _workbook("alpha  landscapes", {"p1": 10, "p2": 85}))
    assert preview.replaces_bid_id == str(first.id)
    assert preview.replaces_submitted_at == first.submitted_at

    second = await importer.import_bid(
        package.id, "b.xlsx", _workbook("Alpha Landscapes", {"p1": 10, "p2": 85}), company_name="ALPHA LANDSCAPES"
    )

    assert second.id == first.id
    assert len(svc.repo.bids) == 1, "the comparison never sees the bidder twice"
    assert {i["position_id"] for i in second.line_items} == {"p1", "p2"}
    assert second.metadata_["replaced_versions"][0]["file_name"] == "a.xlsx"
    assert second.submitted_at


def test_the_latest_bid_of_a_bidder_is_the_one_replaced() -> None:
    old = SimpleNamespace(company_name="Alpha", status="submitted", submitted_at="2026-12-01T10:00:00Z", created_at="")
    new = SimpleNamespace(company_name="alpha ", status="submitted", submitted_at="2026-12-02T10:00:00Z", created_at="")
    other = SimpleNamespace(company_name="Beta", status="submitted", submitted_at="2026-12-03T10:00:00Z", created_at="")
    assert previous_bid_of([old, new, other], "ALPHA") is new
    assert previous_bid_of([other], "Alpha") is None


def test_a_bidder_link_uses_the_address_the_staff_member_is_on(monkeypatch) -> None:
    from app.config import get_settings

    settings = get_settings()
    monkeypatch.setattr(settings, "public_base_url", "")
    monkeypatch.setattr(settings, "frontend_url", "https://guessed.example.invalid")
    origin = public_origin({"X-Forwarded-Host": "erp.example.com", "X-Forwarded-Proto": "https", "Host": "app:8000"})
    assert origin == "https://erp.example.com"
    assert bid_link_url("tok", origin) == "https://erp.example.com/tendering/bid/tok"
    assert public_origin({"Host": "10.0.0.5:8080"}, "http://x") == "http://10.0.0.5:8080"
    assert public_origin({"Host": "evil.com/@x"}) == ""

    monkeypatch.setattr(settings, "public_base_url", "https://tenders.example.com")
    assert bid_link_url("tok", origin) == "https://tenders.example.com/tendering/bid/tok"
