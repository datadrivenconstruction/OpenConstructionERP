# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Change orders, invoices and RFIs over MCP: data, filters, role, module switch, other people's projects."""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest

from app.modules.changeorders.models import ChangeOrder
from app.modules.finance.models import Invoice
from app.modules.rfi.models import RFI
from tests.modules.mcp.conftest import (
    auth,
    build_app,
    enable_mcp,
    http_client,
    issue_token,
    make_project,
    make_user,
    rpc,
)

URL = "/v1/mcp/?stages=all"
TOOLS = ("list_change_orders", "get_invoices_summary", "list_rfis")


async def _owner(session, *, role: str = "editor"):
    user = await make_user(session, role=role)
    await enable_mcp(session, user.id)
    token, _ = await issue_token(session, user.id)
    return user, token


async def _call(client, token, name, **arguments):
    resp = await client.post(URL, json=rpc("tools/call", {"name": name, "arguments": arguments}), headers=auth(token))
    assert resp.status_code == 200, resp.text
    return resp.json()["result"]


async def _seed(session, project_id, raised_by):
    session.add_all(
        [
            ChangeOrder(
                project_id=project_id,
                code="CO-1",
                title="Extra slab",
                status="approved",
                cost_impact=Decimal("1000.50"),
                currency="EUR",
                schedule_impact_days=3,
            ),
            ChangeOrder(
                project_id=project_id,
                code="CO-2",
                title="Door swap",
                status="draft",
                cost_impact=Decimal("200"),
                currency="EUR",
            ),
            ChangeOrder(
                project_id=project_id,
                code="CO-3",
                title="Import",
                status="approved",
                cost_impact=Decimal("50"),
                currency="USD",
            ),
            Invoice(
                project_id=project_id,
                invoice_direction="payable",
                invoice_number="P-1",
                invoice_date="2026-11-01",
                currency_code="EUR",
                status="approved",
                amount_subtotal=Decimal("100"),
                tax_amount=Decimal("19"),
                amount_total=Decimal("119"),
            ),
            Invoice(
                project_id=project_id,
                invoice_direction="payable",
                invoice_number="P-2",
                invoice_date="2026-12-01",
                currency_code="EUR",
                status="approved",
                amount_subtotal=Decimal("10"),
                tax_amount=Decimal("1.90"),
                amount_total=Decimal("11.90"),
            ),
            Invoice(
                project_id=project_id,
                invoice_direction="receivable",
                invoice_number="R-1",
                invoice_date="2026-10-01",
                currency_code="USD",
                status="draft",
                amount_subtotal=Decimal("500"),
                tax_amount=Decimal("0"),
                amount_total=Decimal("500"),
            ),
            RFI(
                project_id=project_id,
                rfi_number="RFI-001",
                subject="Rebar spacing",
                question="Which spacing?",
                raised_by=raised_by,
                status="open",
            ),
            RFI(
                project_id=project_id,
                rfi_number="RFI-002",
                subject="Window sill",
                question="Stone or metal?",
                raised_by=raised_by,
                status="closed",
                official_response="Stone.",
            ),
        ]
    )
    await session.flush()


async def test_change_orders_page_and_totals_per_currency(session) -> None:
    user, token = await _owner(session)
    project = await make_project(session, user.id)
    await _seed(session, project.id, user.id)
    async with http_client(build_app(session)) as client:
        data = (await _call(client, token, "list_change_orders", project_id=str(project.id)))["structuredContent"]
        assert data["total"] == 3 and [i["code"] for i in data["items"]] == ["CO-1", "CO-2", "CO-3"]
        assert data["items"][0]["cost_impact"] == "1000.50" and data["items"][0]["schedule_impact_days"] == 3
        approved = {(r["currency"], r["cost_impact"]) for r in data["by_status"] if r["status"] == "approved"}
        assert approved == {("EUR", "1000.50"), ("USD", "50.00")}
        only = await _call(client, token, "list_change_orders", project_id=str(project.id), status="draft")
        assert [i["code"] for i in only["structuredContent"]["items"]] == ["CO-2"]


async def test_invoices_summary_groups_and_never_mixes_currencies(session) -> None:
    user, token = await _owner(session)
    project = await make_project(session, user.id)
    await _seed(session, project.id, user.id)
    async with http_client(build_app(session)) as client:
        data = (await _call(client, token, "get_invoices_summary", project_id=str(project.id)))["structuredContent"]
        assert data["invoice_count"] == 3
        eur = next(t for t in data["totals"] if t["currency"] == "EUR")
        assert (eur["count"], eur["net"], eur["tax"], eur["gross"]) == (2, "110.00", "20.90", "130.90")
        assert [r["invoice_number"] for r in data["recent"]] == ["P-2", "P-1", "R-1"]
        rec = await _call(client, token, "get_invoices_summary", project_id=str(project.id), direction="receivable")
        assert [t["currency"] for t in rec["structuredContent"]["totals"]] == ["USD"]


async def test_rfis_include_closed_and_filter_by_status_and_text(session) -> None:
    user, token = await _owner(session)
    project = await make_project(session, user.id)
    await _seed(session, project.id, user.id)
    pid = str(project.id)
    async with http_client(build_app(session)) as client:
        every = (await _call(client, token, "list_rfis", project_id=pid))["structuredContent"]
        assert [i["number"] for i in every["items"]] == ["RFI-001", "RFI-002"]
        closed = (await _call(client, token, "list_rfis", project_id=pid, status="closed"))["structuredContent"]
        assert [(i["number"], i["answered"]) for i in closed["items"]] == [("RFI-002", True)]
        found = (await _call(client, token, "list_rfis", project_id=pid, query="REBAR"))["structuredContent"]
        assert [i["number"] for i in found["items"]] == ["RFI-001"]


@pytest.mark.parametrize("name", TOOLS)
async def test_another_persons_project_answers_like_a_missing_one(session, name) -> None:
    owner = await make_user(session)
    project = await make_project(session, owner.id)
    await _seed(session, project.id, owner.id)
    _stranger, token = await _owner(session)
    async with http_client(build_app(session)) as client:
        result = await _call(client, token, name, project_id=str(project.id))
        assert result["isError"] is True
        assert result["structuredContent"]["error"] == "project_not_found"
        assert "CO-1" not in str(result) and "P-1" not in str(result) and "RFI-001" not in str(result)


@pytest.mark.parametrize("name", TOOLS)
async def test_a_role_without_the_read_permission_is_denied(session, name) -> None:
    _user, token = await _owner(session, role="nobody")
    async with http_client(build_app(session)) as client:
        listed = await client.post(URL, json=rpc("tools/list"), headers=auth(token))
        assert name not in {t["name"] for t in listed.json()["result"]["tools"]}
        result = await _call(client, token, name, project_id=str(uuid.uuid4()))
        assert result["structuredContent"]["error"] == "permission_denied"


@pytest.mark.parametrize("name", TOOLS)
async def test_a_disabled_module_hides_the_tool(session, name, monkeypatch) -> None:
    from app.modules.erp_chat.actions import registry as actions

    module = {"list_change_orders": "oe_changeorders", "get_invoices_summary": "oe_finance", "list_rfis": "oe_rfi"}
    real = actions.module_available
    monkeypatch.setattr(actions, "module_available", lambda m: m != module[name] and real(m))
    _user, token = await _owner(session)
    async with http_client(build_app(session)) as client:
        listed = await client.post(URL, json=rpc("tools/list"), headers=auth(token))
        assert name not in {t["name"] for t in listed.json()["result"]["tools"]}


async def test_requests_without_a_valid_mcp_token_are_401(session) -> None:
    async with http_client(build_app(session)) as client:
        for headers in ({}, auth("oe_not_a_real_token")):
            resp = await client.post("/v1/mcp/", json=rpc("tools/call", {"name": "list_rfis"}), headers=headers)
            assert resp.status_code == 401
