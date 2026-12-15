# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
"""Discovery surface: server card, server.json, route mounting, stdio relay args."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi import FastAPI

from app.modules.mcp_server.content import PROMPTS, RESOURCES, SERVER_NAME
from app.modules.mcp_server.endpoint import CARD_PATH, MCP_PATH, mount, server_card
from app.modules.mcp_server.stdio import endpoint_url, parse_args
from app.modules.mcp_server.tools import TOOLS

REPO = Path(__file__).resolve().parents[4]


def test_card_names_the_endpoint_auth_and_every_tool() -> None:
    card = server_card("https://erp.example.com/")
    assert card["name"] == SERVER_NAME
    assert card["endpoint"] == "https://erp.example.com/mcp"
    assert card["transport"]["type"] == "streamable-http"
    assert card["authentication"]["required"] is True
    assert [t["name"] for t in card["tools"]] == [t.name for t in TOOLS]
    assert card["resources"] == [r.uri for r in RESOURCES]
    assert card["prompts"] == [p.name for p in PROMPTS]
    json.dumps(card)


def test_registry_manifest_matches_the_server_name() -> None:
    data = json.loads((REPO / "server.json").read_text(encoding="utf-8"))
    assert data["name"] == SERVER_NAME
    assert data["packages"][0]["identifier"] == "openconstructionerp"
    assert any(r["type"] == "streamable-http" for r in data.get("remotes", [])) or data["packages"]


def test_mount_puts_routes_first_and_is_idempotent() -> None:
    app = FastAPI()

    @app.get("/{full_path:path}")
    async def spa(full_path: str) -> dict:
        return {}

    mount(app)
    mount(app)
    paths = [getattr(r, "path", None) for r in app.router.routes]
    assert paths.count(MCP_PATH) == 1
    assert paths.count(CARD_PATH) == 1
    assert paths.index(MCP_PATH) < paths.index("/{full_path:path}")


def test_stdio_relay_targets_the_mcp_path() -> None:
    assert endpoint_url("https://erp.example.com") == "https://erp.example.com/mcp"
    assert endpoint_url("https://erp.example.com/mcp/") == "https://erp.example.com/mcp"
    args = parse_args(["--url", "http://localhost:8000", "--token", "oe_x"])
    assert args.token == "oe_x"


def test_prompts_render_their_arguments() -> None:
    prompt = {p.name: p for p in PROMPTS}["check_estimate_against_cost_database"]
    text = prompt.render({"boq_id": "B-1"})
    assert "B-1" in text and "{" not in text
