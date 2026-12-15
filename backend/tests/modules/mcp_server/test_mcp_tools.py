# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
"""MCP tools over a fake gateway: permissions, paging, shaping, draft-only writes.

The gateway is the only door a tool has to data. Replacing it with a recorder
shows what each tool asks the REST layer for, and proves the draft tools never
POST to any module.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from app.core.permissions import Role, permission_registry
from app.modules.mcp_server import tools as tools_mod
from app.modules.mcp_server.gateway import McpToolError, Principal
from app.modules.mcp_server.permissions import register_mcp_server_permissions
from app.modules.mcp_server.tools import TOOLS_BY_NAME, decode_cursor, encode_cursor, run_tool

PROJECT = str(uuid.uuid4())
BOQ = str(uuid.uuid4())


@pytest.fixture(autouse=True)
def _permissions() -> None:
    register_mcp_server_permissions()
    permission_registry.register_module_permissions(
        "mcp_test_support",
        {
            "projects.read": Role.VIEWER,
            "boq.read": Role.VIEWER,
            "boq.create": Role.EDITOR,
            "costs.read": Role.VIEWER,
            "finance.read": Role.VIEWER,
            "rfi.read": Role.VIEWER,
            "rfi.create": Role.EDITOR,
        },
    )


class FakeGateway:
    """Answers GETs from a path -> body map and records every call."""

    def __init__(self, routes: dict[str, Any], *, role: str = "editor", scopes: list[str] | None = None) -> None:
        self.routes = routes
        self.principal = Principal(user_id=str(uuid.uuid4()), role=role, bearer="t", scopes=scopes)
        self.calls: list[tuple[str, str, dict[str, Any]]] = []

    async def get(self, path: str, **params: Any) -> Any:
        self.calls.append(("GET", path, params))
        if path not in self.routes:
            raise McpToolError("mcp_server.not_found")
        body = self.routes[path]
        return body(params) if callable(body) else body

    async def post(self, path: str, body: Any) -> Any:
        self.calls.append(("POST", path, body))
        raise AssertionError("a tool must never POST to a module")


def _positions(n: int) -> list[dict[str, Any]]:
    return [
        {
            "id": str(uuid.uuid4()),
            "ordinal": f"01.{i:03d}",
            "description": "Concrete wall C30/37" if i % 2 else "Formwork wall",
            "unit": "m3" if i % 2 else "m2",
            "quantity": "10",
            "unit_rate": "0" if i % 5 == 0 else "120.50",
            "total": "1205.00",
            "metadata": {"noise": "x" * 100},
        }
        for i in range(n)
    ]


def _boq_routes(n: int = 60) -> dict[str, Any]:
    return {
        f"/api/v1/boq/boqs/{BOQ}": {
            "id": BOQ,
            "project_id": PROJECT,
            "name": "Base estimate",
            "positions": _positions(n),
            "grand_total": "72300.00",
            "is_locked": False,
        },
        f"/api/v1/projects/{PROJECT}": {"id": PROJECT, "name": "Tower A", "currency": "EUR"},
    }


async def test_positions_page_through_with_cursor_and_carry_the_currency() -> None:
    gw = FakeGateway(_boq_routes(60))
    spec = TOOLS_BY_NAME["get_boq_positions"]
    first = await run_tool(spec, gw, {"boq_id": BOQ, "limit": 25})
    assert len(first["items"]) == 25
    assert first["total"] == 60
    assert first["boq"]["currency"] == "EUR"
    assert "metadata" not in first["items"][0]
    second = await run_tool(spec, gw, {"boq_id": BOQ, "limit": 25, "cursor": first["next_cursor"]})
    third = await run_tool(spec, gw, {"boq_id": BOQ, "limit": 25, "cursor": second["next_cursor"]})
    assert len(third["items"]) == 10
    assert third["next_cursor"] is None
    seen = {i["ordinal"] for page in (first, second, third) for i in page["items"]}
    assert len(seen) == 60


async def test_positions_filter_by_unit_text_and_missing_rate() -> None:
    gw = FakeGateway(_boq_routes(20))
    spec = TOOLS_BY_NAME["get_boq_positions"]
    m3 = await run_tool(spec, gw, {"boq_id": BOQ, "unit": "M3", "limit": 100})
    assert m3["total"] == 10 and all(i["unit"] == "m3" for i in m3["items"])
    formwork = await run_tool(spec, gw, {"boq_id": BOQ, "query": "formwork", "limit": 100})
    assert formwork["total"] == 10
    unpriced = await run_tool(spec, gw, {"boq_id": BOQ, "unpriced_only": True, "limit": 100})
    assert {i["ordinal"] for i in unpriced["items"]} == {"01.000", "01.005", "01.010", "01.015"}


async def test_a_bad_cursor_is_an_input_error() -> None:
    gw = FakeGateway(_boq_routes(5))
    with pytest.raises(McpToolError) as err:
        await run_tool(TOOLS_BY_NAME["get_boq_positions"], gw, {"boq_id": BOQ, "cursor": "%%%"})
    assert err.value.key == "mcp_server.invalid_input"


def test_cursor_round_trip() -> None:
    assert decode_cursor(encode_cursor({"o": 50})) == {"o": 50}
    assert decode_cursor(None) == {}


async def test_cost_search_passes_the_server_cursor_through() -> None:
    def costs(params: dict[str, Any]) -> dict[str, Any]:
        assert params["region"] == "DE_BERLIN"
        if params.get("cursor") is None:
            return {"items": [{"code": "C1", "unit": "m3", "rate": "98.10", "currency": "EUR"}], "next_cursor": "k2"}
        assert params["cursor"] == "k2"
        return {"items": [{"code": "C2", "unit": "m3", "rate": "101.00", "currency": "EUR"}], "next_cursor": None}

    gw = FakeGateway({"/api/v1/costs/": costs}, role="viewer")
    spec = TOOLS_BY_NAME["search_cost_database"]
    first = await run_tool(spec, gw, {"query": "concrete wall", "region": "DE_BERLIN", "limit": 1})
    assert first["items"][0] == {"code": "C1", "unit": "m3", "rate": "98.10", "currency": "EUR"}
    second = await run_tool(spec, gw, {"query": "concrete wall", "region": "DE_BERLIN", "cursor": first["next_cursor"]})
    assert second["items"][0]["code"] == "C2"
    assert second["next_cursor"] is None


async def test_invoice_totals_never_add_currencies_together() -> None:
    rows = [
        {
            "invoice_direction": "payable",
            "status": "approved",
            "currency_code": "EUR",
            "amount_subtotal": "100.10",
            "tax_amount": "19.02",
            "amount_total": "119.12",
            "invoice_date": "2026-11-01",
        },
        {
            "invoice_direction": "payable",
            "status": "approved",
            "currency_code": "EUR",
            "amount_subtotal": "0.20",
            "tax_amount": "0.04",
            "amount_total": "0.24",
            "invoice_date": "2026-11-02",
        },
        {
            "invoice_direction": "payable",
            "status": "approved",
            "currency_code": "USD",
            "amount_subtotal": "50",
            "tax_amount": "0",
            "amount_total": "50",
            "invoice_date": "2026-11-03",
        },
    ]
    gw = FakeGateway({"/api/v1/finance/": {"items": rows, "total": 3}}, role="viewer")
    out = await run_tool(TOOLS_BY_NAME["get_invoices_summary"], gw, {"project_id": PROJECT})
    by_currency = {t["currency"]: t for t in out["totals"]}
    assert by_currency["EUR"]["gross"] == "119.36"
    assert by_currency["EUR"]["count"] == 2
    assert by_currency["USD"]["gross"] == "50"
    assert out["recent"][0]["invoice_date"] == "2026-11-03"


async def test_a_viewer_cannot_leave_a_draft() -> None:
    gw = FakeGateway(_boq_routes(1), role="viewer")
    args = {
        "boq_id": BOQ,
        "ordinal": "09.001",
        "description": "Screed",
        "unit": "m2",
        "quantity": 12,
        "confidence": 0.8,
    }
    with pytest.raises(McpToolError) as err:
        await run_tool(TOOLS_BY_NAME["suggest_boq_position"], gw, args)
    assert err.value.key == "mcp_server.permission_denied"
    assert gw.calls == []


async def test_an_api_key_scope_narrows_even_an_admin() -> None:
    gw = FakeGateway(_boq_routes(1), role="admin", scopes=["mcp_server.use", "boq.read"])
    with pytest.raises(McpToolError) as err:
        await run_tool(TOOLS_BY_NAME["list_projects"], gw, {})
    assert err.value.params["detail"] == "projects.read"
    page = await run_tool(TOOLS_BY_NAME["get_boq_positions"], gw, {"boq_id": BOQ})
    assert page["total"] == 1


async def test_suggesting_a_position_stores_a_draft_and_touches_no_bill(monkeypatch) -> None:
    stored: dict[str, Any] = {}

    async def fake_create(**kwargs: Any) -> dict[str, Any]:
        stored.update(kwargs)
        return {"id": "d1", "kind": kwargs["kind"], "status": "pending"}

    from app.modules.mcp_server.service import DraftService

    monkeypatch.setattr(DraftService, "create_with_new_session", staticmethod(fake_create))
    gw = FakeGateway(_boq_routes(3))
    args = {
        "boq_id": BOQ,
        "ordinal": "09.001",
        "description": "Cement screed 50 mm",
        "unit": "m2",
        "quantity": 120.5,
        "unit_rate": 18.4,
        "confidence": 0.72,
        "rationale": "CWICR code 0911 for DE_BERLIN",
    }
    out = await run_tool(TOOLS_BY_NAME["suggest_boq_position"], gw, args)
    assert out["status"] == "pending"
    assert stored["kind"] == "boq_position"
    assert stored["project_id"] == PROJECT
    assert stored["payload"]["quantity"] == "120.5"
    assert stored["confidence"] == 0.72
    assert all(method == "GET" for method, _, _ in gw.calls)


async def test_a_locked_bill_takes_no_suggestions(monkeypatch) -> None:
    routes = _boq_routes(1)
    routes[f"/api/v1/boq/boqs/{BOQ}"]["is_locked"] = True
    gw = FakeGateway(routes)
    args = {"boq_id": BOQ, "ordinal": "1", "description": "x", "unit": "m", "quantity": 1, "confidence": 0.5}
    with pytest.raises(McpToolError) as err:
        await run_tool(TOOLS_BY_NAME["suggest_boq_position"], gw, args)
    assert err.value.key == "mcp_server.boq_locked"


async def test_a_project_the_user_cannot_open_ends_a_draft_before_storing(monkeypatch) -> None:
    from app.modules.mcp_server.service import DraftService

    async def never(**kwargs: Any) -> dict[str, Any]:
        raise AssertionError("must not store")

    monkeypatch.setattr(DraftService, "create_with_new_session", staticmethod(never))
    gw = FakeGateway({})
    with pytest.raises(McpToolError) as err:
        await run_tool(
            TOOLS_BY_NAME["draft_rfi"], gw, {"project_id": PROJECT, "subject": "s", "question": "q", "confidence": 0.4}
        )
    assert err.value.key == "mcp_server.not_found"


async def test_summary_marks_unreadable_sections_instead_of_failing() -> None:
    gw = FakeGateway(
        {
            f"/api/v1/projects/{PROJECT}": {"id": PROJECT, "name": "Tower A", "currency": "EUR"},
            "/api/v1/boq/boqs/": [{"id": BOQ, "name": "Base", "grand_total": "10.00", "positions": []}],
        },
        role="viewer",
    )
    out = await run_tool(TOOLS_BY_NAME["get_project_summary"], gw, {"project_id": PROJECT})
    assert out["project"]["currency"] == "EUR"
    assert out["boqs"]["items"][0]["grand_total"] == "10.00"
    assert out["schedules"] == {"unavailable": "not_found"}


async def test_long_text_is_cut() -> None:
    routes = _boq_routes(1)
    routes[f"/api/v1/boq/boqs/{BOQ}"]["positions"][0]["description"] = "a" * 5000
    out = await run_tool(TOOLS_BY_NAME["get_boq_positions"], FakeGateway(routes), {"boq_id": BOQ})
    assert len(out["items"][0]["description"]) == tools_mod.TEXT_LIMIT
