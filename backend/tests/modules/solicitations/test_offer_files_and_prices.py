# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Files of a solicitation and of one bidder's offer, and the offer's itemized prices."""

from __future__ import annotations

import io
import uuid
from decimal import Decimal
from types import SimpleNamespace

import pytest
import pytest_asyncio
from openpyxl import Workbook

from app.core.storage import LocalStorageBackend
from app.modules.projects.models import Project
from app.modules.solicitations import service as service_module
from app.modules.solicitations.permissions import register_solicitations_permissions
from app.modules.solicitations.schemas import DocumentCreate, OfferCreate, OfferLineCreate, SolicitationCreate
from app.modules.users.models import User
from tests._pg import transactional_session
from tests.modules.solicitations.test_roles import _as

PDF = b"%PDF-1.7\n1 0 obj\n<<>>\nendobj\n"


@pytest.fixture(autouse=True)
def store(monkeypatch, tmp_path):
    backend = LocalStorageBackend(tmp_path)
    monkeypatch.setattr(service_module, "get_storage_backend", lambda: backend)
    return tmp_path


@pytest_asyncio.fixture
async def ctx():
    register_solicitations_permissions()
    async with transactional_session() as session:
        svc = service_module.SolicitationsService(session)
        sol = await svc.create_solicitation(SolicitationCreate(title="Bridge", currency="USD"), "u")
        yield SimpleNamespace(session=session, svc=svc, sol=sol)


@pytest_asyncio.fixture
async def offers(ctx):
    first = await ctx.svc.add_offer(ctx.sol.id, OfferCreate(proponent_name="First Co", currency="USD", amount="130"))
    second = await ctx.svc.add_offer(ctx.sol.id, OfferCreate(proponent_name="Second Co"))
    return first, second


def _sheet(*rows) -> bytes:
    book = Workbook()
    for row in rows:
        book.active.append(row)
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


HEADER = ("Item", "Description", "Unit", "Quantity", "Unit rate", "Total")
PRICED = _sheet(
    HEADER,
    ("1", "Earthworks", None, None, None, None),
    ("1.1", "Trench", "m3", 10, 12.5, 125),
    ("1.2", "Backfill", "m3", 4, None, None),
    ("1.3", "Shoring", "m2", 3, "not published", None),
    ("1.4", "Survey", "ls", 1, 0, 0),
    ("1.5", "Discount", "ls", 1, -5, -5),
    (None, "Total", None, None, None, 120),
)


def _files(stored) -> list:
    return [path for path in stored.rglob("*") if path.is_file()]


async def _upload(client, sol, content=PDF, name="tab.pdf", **form):
    return await client.post(
        f"/s/{sol}/files/",
        files={"file": (name, content)},
        data={"kind": "bid_tab", **{k: str(v) for k, v in form.items()}},
    )


async def test_a_file_belongs_to_the_solicitation_or_to_one_offer(ctx, offers, store) -> None:
    first, _ = offers
    async with _as(ctx, "manager") as client:
        whole = await _upload(client, ctx.sol.id, title="Bid tab", published_on="2026-05-04")
        single = await _upload(client, ctx.sol.id, name="Angebot Müller.pdf", offer_id=first.id)
        assert (whole.status_code, single.status_code) == (201, 201), single.text
        assert whole.json()["offer_id"] is None
        assert (whole.json()["published_on"], whole.json()["file_size"]) == ("2026-05-04", len(PDF))
        listed = await client.get(f"/s/{ctx.sol.id}/documents/", params={"offer_id": str(first.id)})
        assert [d["file_name"] for d in listed.json()["items"]] == ["Angebot Müller.pdf"]
        got = await client.get(f"/s/documents/{single.json()['id']}/file/")
        assert got.content == PDF
        assert got.headers["content-disposition"].startswith("attachment")
        assert got.headers["x-content-type-options"] == "nosniff"
        gone = await client.delete(f"/s/documents/{single.json()['id']}/")
        assert gone.status_code == 204
        await ctx.session.commit()
    assert len(_files(store)) == 1


async def test_a_wrong_file_is_refused_and_not_stored(ctx, offers, store, monkeypatch) -> None:
    async with _as(ctx, "editor") as client:
        for content, name, code in (
            (b"MZ\x90\x00binary", "offer.pdf", 415),
            (b"plain text", "offer.pdf", 415),
            (PDF, "offer.exe", 415),
            (b"", "offer.pdf", 422),
        ):
            assert (await _upload(client, ctx.sol.id, content, name)).status_code == code, name
        monkeypatch.setattr(service_module, "read_limit", lambda _key: 10)
        assert (await _upload(client, ctx.sol.id)).status_code == 413
        monkeypatch.undo()
        assert not (await client.get(f"/s/{ctx.sol.id}/documents/")).json()["items"]
    assert not _files(store)


async def test_a_viewer_does_not_upload_and_an_editor_does_not_delete(ctx, offers) -> None:
    line = (await ctx.svc.add_lines(offers[0].id, [OfferLineCreate(description="Trench")]))[0]
    document = await ctx.svc.add_document(ctx.sol.id, DocumentCreate(kind="other"))
    async with _as(ctx, "viewer") as client:
        assert (await _upload(client, ctx.sol.id)).status_code == 403
        assert (await client.patch(f"/s/offer-lines/{line.id}/", json={"unit": "m"})).status_code == 403
    async with _as(ctx, "editor") as client:
        assert (await client.delete(f"/s/offer-lines/{line.id}/")).status_code == 403
        assert (await client.delete(f"/s/documents/{document.id}/")).status_code == 403


async def test_the_records_of_another_project_answer_404(ctx) -> None:
    owner = User(email=f"o-{uuid.uuid4().hex[:6]}@example.com", hashed_password="x", role="manager")
    ctx.session.add(owner)
    await ctx.session.flush()
    project = Project(name="Closed", owner_id=owner.id, currency="USD")
    ctx.session.add(project)
    await ctx.session.flush()
    sol = await ctx.svc.create_solicitation(SolicitationCreate(title="Secret", currency="USD"), str(owner.id))
    sol.project_id = project.id
    offer = await ctx.svc.add_offer(sol.id, OfferCreate(proponent_name="Hidden Co"))
    line = (await ctx.svc.add_lines(offer.id, [OfferLineCreate(description="Trench", unit_price="9")]))[0]
    document = await ctx.svc.upload_document(sol.id, DocumentCreate(kind="offer"), "a.pdf", PDF, str(owner.id))
    async with _as(ctx, "manager") as client:
        answers = [
            await _upload(client, sol.id),
            await client.get(f"/s/documents/{document.id}/file/"),
            await client.delete(f"/s/documents/{document.id}/"),
            await client.patch(f"/s/offer-lines/{line.id}/", json={"unit_price": "1"}),
            await client.delete(f"/s/offer-lines/{line.id}/"),
            await client.post(f"/s/offers/{offer.id}/lines/import/", files={"file": ("p.xlsx", PRICED)}),
            # An offer of the hidden solicitation is not reachable through an open one either.
            await _upload(client, ctx.sol.id, offer_id=offer.id),
        ]
    assert [a.status_code for a in answers] == [404] * 7


async def test_a_line_keeps_its_source_and_loses_the_check_when_a_figure_changes(ctx, offers) -> None:
    first, second = offers
    own = await ctx.svc.add_document(ctx.sol.id, DocumentCreate(kind="itemized_schedule", offer_id=first.id))
    other = await ctx.svc.add_document(ctx.sol.id, DocumentCreate(kind="itemized_schedule", offer_id=second.id))
    async with _as(ctx, "manager") as client:
        added = await client.post(
            f"/s/offers/{first.id}/lines/",
            json=[
                {
                    "description": "Trench",
                    "unit": "m3",
                    "quantity": "10",
                    "unit_price": "12.5",
                    "source_record_id": str(own.id),
                    "source_page": 4,
                    "verification": "verified",
                }
            ],
        )
        line = added.json()[0]
        assert (line["amount"], line["currency"], line["source_page"]) == (None, "USD", 4)
        url = f"/s/offer-lines/{line['id']}/"
        assert (await client.patch(url, json={"description": "Trench 1"})).json()["verification"] == "verified"
        emptied = (await client.patch(url, json={"unit_price": None})).json()
        assert (emptied["unit_price"], emptied["verification"]) == (None, "unverified")
        checked = (await client.patch(url, json={"unit_price": "13", "verification": "verified"})).json()
        assert (Decimal(checked["unit_price"]), checked["verification"]) == (Decimal("13"), "verified")
        assert (await client.patch(url, json={"source_record_id": str(other.id)})).status_code == 404
        kept = await client.delete(f"/s/documents/{own.id}/")
        assert (kept.status_code, kept.json()["detail"]["code"]) == (409, "solicitations.document_is_source")
        assert (await client.delete(url)).status_code == 204
        assert (await client.delete(f"/s/documents/{own.id}/")).status_code == 204


async def test_a_price_sheet_is_previewed_and_imported_once(ctx, offers, store) -> None:
    first, _ = offers
    url = f"/s/offers/{first.id}/lines/import/"
    async with _as(ctx, "editor") as client:
        preview = await client.post(url, files={"file": ("prices.xlsx", PRICED)})
        assert preview.status_code == 200, preview.text
        assert not await ctx.svc.list_lines(first.id)
        assert not _files(store)
        done = await client.post(url, files={"file": ("prices.xlsx", PRICED)}, data={"apply": "true"})
        assert done.status_code == 200, done.text
        again = await client.post(url, files={"file": ("prices.xlsx", PRICED)}, data={"apply": "true"})
        assert (again.status_code, again.json()["detail"]["code"]) == (409, "solicitations.price_sheet_repeated")
        listed = (await client.get(f"/s/offers/{first.id}/lines/")).json()["items"]
    assert [
        (x["item_code"], x["unit_price"] and Decimal(x["unit_price"]), x["amount"] and Decimal(x["amount"]))
        for x in listed
    ] == [
        ("1.1", Decimal("12.5"), Decimal("125")),
        ("1.2", None, None),
        ("1.3", None, None),
        # A price of zero in the sheet is a published zero.
        ("1.4", Decimal(0), Decimal(0)),
        ("1.5", None, None),
    ]
    assert {(n["code"], n["row"]) for n in preview.json()["notes"]} == {
        ("not_a_number", 5),
        ("negative", 7),
        ("summary_row", 8),
    }
    assert {x["verification"] for x in listed} == {"unverified"}
    assert {x["source_record_id"] for x in listed} == {done.json()["document"]["id"]}
    assert [x["line_no"] for x in listed] == [1, 2, 3, 4, 5]


@pytest.mark.parametrize(
    ("name", "content", "code"),
    [
        ("p.xlsx", _sheet(("a", "b"), (1, 2)), 422),
        ("p.xlsx", _sheet(HEADER), 422),
        ("p.csv", b"Pos;Beschreibung;Einheit;Menge;EP;GP\n1;Aushub;m3;1.250,5;12,40;\n", 200),
        ("p.pdf", PDF, 415),
    ],
)
async def test_only_a_priced_spreadsheet_is_imported(ctx, offers, name, content, code) -> None:
    async with _as(ctx, "editor") as client:
        got = await client.post(
            f"/s/offers/{offers[0].id}/lines/import/", files={"file": (name, content)}, data={"apply": "true"}
        )
    assert got.status_code == code, got.text
    if code == 200:
        (line,) = got.json()["lines"]
        assert (Decimal(line["quantity"]), Decimal(line["unit_price"]), line["amount"]) == (
            Decimal("1250.5"),
            Decimal("12.4"),
            None,
        )


async def test_the_rules_compare_the_lines_with_the_offer(ctx, offers) -> None:
    first, second = offers

    async def rules() -> dict[str, str]:
        found = await ctx.svc.findings(ctx.sol.id)
        return {f["rule_id"].split(".")[1]: f["element_ref"] for f in found if "offer_line" in f["rule_id"]}

    lines = await ctx.svc.add_lines(
        first.id,
        [
            OfferLineCreate(item_code="1", quantity="3", unit_price="33.33", amount="100"),
            OfferLineCreate(item_code="2", quantity="2", unit_price="10", amount="20"),
        ],
    )
    # The offer of the second bidder is not published, so its lines have nothing to be compared with.
    await ctx.svc.add_lines(second.id, [OfferLineCreate(item_code="9", amount="5")])
    assert await rules() == {"offer_lines_total": "First Co"}
    lines[1].amount = Decimal(30)
    await ctx.session.flush()
    assert await rules() == {"offer_line_amount": "2"}
    lines[1].amount = None
    await ctx.session.flush()
    assert await rules() == {}
