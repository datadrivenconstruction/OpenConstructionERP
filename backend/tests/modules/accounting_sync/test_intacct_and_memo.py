# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Intacct adapter against mocked HTTP, and commitments / change orders as memo documents.

Two country setups run through the same code: a US ledger pushed live (Intacct) and a German one
exported as a DATEV EXTF batch, where a commitment is not a posting.
"""

from __future__ import annotations

import json
import time
from datetime import date
from decimal import Decimal

import httpx
import pytest

from app.config import get_settings
from app.modules.accounting_sync.exports import datev
from app.modules.accounting_sync.postings import (
    CHANGE_ORDER,
    COMMITMENT,
    Mapping,
    SyncContact,
    SyncDocument,
    SyncLine,
    journal_for,
    personal_accounts,
)
from app.modules.accounting_sync.providers import API_PROVIDERS
from app.modules.accounting_sync.providers.base import OAuthTokens, ProviderContext, ProviderError
from app.modules.accounting_sync.providers.intacct import IntacctAdapter

MAPPING = Mapping(accounts={"material_cost": ("5000", "Materials")}, tax_keys={})


@pytest.fixture(autouse=True)
def _hosts(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "intacct_api_host", "https://api.intacct.test")
    monkeypatch.setattr(settings, "intacct_sandbox_api_host", "https://sandbox.intacct.test")


def _doc(kind: str = COMMITMENT, currency: str = "USD") -> SyncDocument:
    return SyncDocument(
        record_type=kind,
        record_id="rec-1",
        number="PO-7" if kind == COMMITMENT else "CO-2",
        doc_date=date(2026, 6, 1),
        contact=SyncContact("v1", "Steelworks LLC", "supplier"),
        currency=currency,
        lines=[SyncLine("Steel", Decimal("1000.00"), "material_cost", "ZERO", Decimal("0"))],
        source="purchase_order" if kind == COMMITMENT else "change_order",
        project_code="P-1",
        reference="PO-7" if kind == CHANGE_ORDER else "",
    )


class FakeIntacct:
    """In-memory store: created documents are found again by reference number."""

    def __init__(self, lose_first_response: bool = False) -> None:
        self.docs: dict[str, dict] = {}
        self.requests: list[httpx.Request] = []
        self.lose = lose_first_response

    def __call__(self, req: httpx.Request) -> httpx.Response:
        self.requests.append(req)
        path = req.url.path
        if path.endswith("/oauth2/token"):
            return httpx.Response(200, json={"access_token": "AT", "expires_in": 3600})
        body = json.loads(req.content) if req.content else {}
        if path.endswith("/services/core/query"):
            flt = body["filters"][0]["$eq"]
            ref = flt.get("referenceNumber")
            rows = [{"key": k, "total": "1000.00"} for k, d in self.docs.items() if d["referenceNumber"] == ref]
            return httpx.Response(200, json={"ia::result": rows})
        if req.method == "POST":
            key = f"K{len(self.docs) + 1}"
            self.docs[key] = body
            if self.lose:
                self.lose = False
                raise httpx.ReadTimeout("response lost", request=req)
            return httpx.Response(200, json={"ia::result": {"key": key, "totalTxnAmount": "1000.00"}})
        key = path.rsplit("/", 1)[1]
        self.docs[key] = body
        return httpx.Response(200, json={"ia::result": {"key": key, "totalTxnAmount": "1000.00"}})


def _adapter(fake: FakeIntacct) -> IntacctAdapter:
    ctx = ProviderContext(client_id="cid", client_secret="sec", tokens=OAuthTokens(), tenant_id="T1", mapping=MAPPING)
    ctx.tracking["P-1"] = "PRJ-1"
    return IntacctAdapter(ctx, transport=httpx.MockTransport(fake))


def test_intacct_is_registered_and_needs_no_consent_step() -> None:
    cls = API_PROVIDERS["intacct"]
    assert cls.supports_memo is True and cls.needs_consent is False
    assert API_PROVIDERS["xero"].supports_memo is False and API_PROVIDERS["qbo"].needs_consent is True


@pytest.mark.asyncio
async def test_commitment_posts_as_purchasing_document_with_reference_and_project() -> None:
    fake = FakeIntacct()
    result = await _adapter(fake).push_document(_doc(), "VEND-1", None, None)
    assert result.external_id == "K1" and result.remote_total == Decimal("1000.00")
    sent = fake.docs["K1"]
    assert sent["referenceNumber"] == "rec-1" and sent["documentType"] == "Purchase Order"
    assert sent["vendor"] == {"key": "VEND-1"} and sent["lines"][0]["glAccount"] == {"id": "5000"}
    assert sent["lines"][0]["dimensions"] == {"project": {"key": "PRJ-1"}}
    post = [r for r in fake.requests if r.method == "POST" and "purchasing" in r.url.path][0]
    assert post.headers["Idempotency-Key"].startswith("commitment-rec-1-")


@pytest.mark.asyncio
async def test_change_order_uses_its_own_document_type_overridable_per_connection() -> None:
    fake = FakeIntacct()
    adapter = _adapter(fake)
    adapter.configure({"intacct_document_types": {"change_order": "PO Amendment"}})
    await adapter.push_document(_doc(CHANGE_ORDER), "VEND-1", None, None)
    assert fake.docs["K1"]["documentType"] == "PO Amendment"
    assert "Change to PO-7" in fake.docs["K1"]["description"]


@pytest.mark.asyncio
async def test_retry_after_a_lost_response_does_not_create_a_second_document() -> None:
    fake = FakeIntacct(lose_first_response=True)
    with pytest.raises(ProviderError) as exc:
        await _adapter(fake).push_document(_doc(), "VEND-1", None, None)
    assert exc.value.retryable is True and len(fake.docs) == 1
    result = await _adapter(fake).push_document(_doc(), "VEND-1", None, None)
    assert len(fake.docs) == 1 and result.external_id == "K1"
    assert fake.requests[-1].method == "PATCH"


@pytest.mark.asyncio
async def test_unconfigured_host_refuses_without_calling_out(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "intacct_sandbox_api_host", "")
    fake = FakeIntacct()
    with pytest.raises(ProviderError) as exc:
        await _adapter(fake).push_document(_doc(), "VEND-1", None, None)
    assert exc.value.retryable is False and fake.requests == []


@pytest.mark.asyncio
async def test_token_is_fetched_with_client_credentials_and_reused() -> None:
    fake = FakeIntacct()
    adapter = _adapter(fake)
    await adapter.push_document(_doc(), "V", None, None)
    adapter.ctx.tokens.expires_at = time.time() + 3600
    await adapter.push_document(_doc(), "V", "K1", None)
    assert sum(r.url.path.endswith("/oauth2/token") for r in fake.requests) == 1


def test_memo_documents_never_enter_the_journal_or_the_datev_batch() -> None:
    """German ledger: only the real invoice becomes a Buchungsstapel row."""
    mapping = Mapping(accounts={"material_cost": ("3400", "Wareneingang"), "ap_control": ("1600", "Verb.")})
    bill = SyncDocument(
        record_type="ap_bill",
        record_id="b1",
        number="RE-1",
        doc_date=date(2026, 6, 2),
        contact=SyncContact("v1", "Stahlbau GmbH", "supplier"),
        currency="EUR",
        lines=[SyncLine("Stahl", Decimal("100.00"), "material_cost", "ZERO", Decimal("0"))],
    )
    memo = _doc(COMMITMENT, "EUR")
    assert memo.is_memo and not bill.is_memo
    assert {ln.record_id for ln in journal_for([bill, memo], mapping)} == {"b1"}
    docs = [bill, memo]
    accounts = personal_accounts([d.contact for d in docs], (10000, 69999), (70000, 99999))
    raw = datev.buchungsstapel(
        docs,
        mapping,
        accounts,
        settings={"consultant_number": "1001", "client_number": "7"},
        period=(date(2026, 6, 1), date(2026, 6, 30)),
        skr="03",
    ).decode("cp1252")
    assert "RE-1" in raw and "PO-7" not in raw
