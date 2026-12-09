#!/usr/bin/env python3
"""Drive the MCP server the way an agent does: discover, measure, cite, propose, retry, get corrected.

The agent only ever calls tool names it learned from ``tools/list`` or ``find_tools``; a name it has
not discovered is refused by the driver itself, so the run proves the discovery path works.

Against a running server:

    python scripts/mcp_agent_e2e.py --base-url http://localhost:8000 --token oe_... [--project <uuid>]

The token needs the MCP scopes, the ``coordinator`` or ``estimator`` role, and a project with one takeoff
sheet. Nothing is committed: every write is a proposal a person reviews in the app. The same
:func:`run_scenario` runs in-process from ``backend/tests/modules/mcp/test_agent_e2e.py``.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Awaitable, Callable
from typing import Any

Post = Callable[[str, dict[str, Any]], Awaitable[dict[str, Any]]]
RECT = [
    {"x": 0, "y": 0},
    {"x": 1000, "y": 0},
    {"x": 1000, "y": 500},
    {"x": 0, "y": 500},
]


class AgentSession:
    """A minimal MCP client with a transcript and the "only call what you discovered" rule."""

    def __init__(self, post: Post, stages: str = "setup") -> None:
        self.post = post
        self.stages = stages
        self.known: set[str] = set()
        self.transcript: list[dict[str, Any]] = []
        self._id = 0

    async def rpc(
        self, method: str, params: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        self._id += 1
        body = {
            "jsonrpc": "2.0",
            "id": self._id,
            "method": method,
            "params": params or {},
        }
        answer = await self.post(self.stages, body)
        self.transcript.append({"method": method, "params": params, "answer": answer})
        if "error" in answer:
            raise RuntimeError(f"{method}: {answer['error']}")
        return answer["result"]

    async def start(self) -> list[str]:
        init = await self.rpc(
            "initialize",
            {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "e2e-agent"},
            },
        )
        assert init["serverInfo"]["name"]
        listed = (await self.rpc("tools/list"))["tools"]
        self.known = {t["name"] for t in listed}
        return sorted(self.known)

    async def find(self, query: str, stage: str | None = None) -> list[str]:
        res = await self.call(
            "find_tools", {"query": query, **({"stage": stage} if stage else {})}
        )
        names = [m["name"] for m in res["structuredContent"]["matches"]]
        self.known.update(names)
        return names

    async def call(
        self, name: str, arguments: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """Call a discovered tool directly when listed, otherwise through ``call_tool``."""
        if name not in self.known:
            raise AssertionError(f"agent tried to call {name!r} without discovering it")
        listed_directly = name in self._listed()
        if listed_directly:
            return await self.rpc(
                "tools/call", {"name": name, "arguments": arguments or {}}
            )
        return await self.rpc(
            "tools/call",
            {
                "name": "call_tool",
                "arguments": {"name": name, "arguments": arguments or {}},
            },
        )

    def _listed(self) -> set[str]:
        for entry in reversed(self.transcript):
            if entry["method"] == "tools/list":
                return {t["name"] for t in entry["answer"]["result"]["tools"]}
        return set()


async def run_scenario(post: Post, project_id: str | None = None) -> dict[str, Any]:
    """Run the agent scenario; returns the facts the caller asserts on. Raises on any broken expectation."""
    agent = AgentSession(post)
    listed = await agent.start()
    assert {"find_tools", "call_tool"} <= set(listed), (
        "meta tools must always be listed"
    )
    assert "propose_measurement" not in listed, (
        "measure-stage tools are not in the default list"
    )

    facts: dict[str, Any] = {"listed": listed}
    if project_id is None:
        projects = (await agent.call("list_projects"))["structuredContent"]["projects"]
        project_id = projects[0]["id"]

    sheet_tools = await agent.find("list the drawing sheets")
    assert "list_takeoff_sheets" in sheet_tools
    sheets = (await agent.call("list_takeoff_sheets", {"project_id": project_id}))[
        "structuredContent"
    ]["sheets"]
    sheet = sheets[0]
    page = (
        await agent.call(
            "get_takeoff_sheet",
            {"project_id": project_id, "document_id": sheet["id"], "page": 1},
        )
    )["structuredContent"]
    quote_hits = (
        await agent.call(
            "search_sheet_text", {"project_id": project_id, "query": "Floor area"}
        )
    )["structuredContent"]["hits"]
    facts["scale"] = page["scale"]
    evidence = (
        [
            {
                "kind": "sheet_text",
                "id": sheet["id"],
                "page": quote_hits[0]["page"],
                "quote": quote_hits[0]["quote"],
            }
        ]
        if quote_hits
        else [{"kind": "sheet_region", "id": sheet["id"], "page": 1}]
    )

    assert "propose_measurement" in await agent.find(
        "propose a measurement on a sheet", stage="measure"
    )
    args = {
        "project_id": project_id,
        "document_id": sheet["id"],
        "page": 1,
        "type": "area",
        "points": RECT,
        "group_name": "Floor",
        "confidence": 0.8,
        "rationale": "Floor slab outline read from the plan",
        "evidence": evidence,
        "idempotency_key": "e2e-floor-slab",
    }
    first = await agent.call("propose_measurement", args)
    assert first["isError"] is False, first
    action_id = first["structuredContent"]["action_id"]
    assert first["structuredContent"]["status"] == "proposed"
    again = await agent.call("propose_measurement", args)
    assert (
        again["structuredContent"]["action_id"] == action_id
        and again["structuredContent"]["replayed"] is True
    )
    changed = await agent.call("propose_measurement", {**args, "annotation": "other"})
    assert changed["structuredContent"]["error"] == "idempotency_conflict"
    facts["measurement_proposal"] = action_id

    bad = await agent.call(
        "propose_measurement",
        {
            **args,
            "idempotency_key": "e2e-bad",
            "evidence": [
                {"kind": "measurement", "id": "00000000-0000-0000-0000-000000000000"}
            ],
        },
    )
    assert bad["structuredContent"]["error"] == "evidence_not_found"
    facts["refused_unknown_evidence"] = True

    assert "list_my_proposals" in await agent.find(
        "list my proposals and what became of them"
    )
    mine = (await agent.call("list_my_proposals", {"project_id": project_id}))[
        "structuredContent"
    ]
    assert any(
        p["action_id"] == action_id and p["status"] == "proposed"
        for p in mine["proposals"]
    )
    facts["waiting"] = mine["counts"]["proposed"]
    facts["tools_called"] = sorted(
        {
            e["params"]["arguments"]["name"]
            if e["params"]["name"] == "call_tool"
            else e["params"]["name"]
            for e in agent.transcript
            if e["method"] == "tools/call"
        }
    )
    return facts


async def _main(base_url: str, token: str, project: str | None) -> int:
    import httpx

    async with httpx.AsyncClient(timeout=60) as client:

        async def post(stages: str, body: dict[str, Any]) -> dict[str, Any]:
            resp = await client.post(
                f"{base_url.rstrip('/')}/api/v1/mcp/?stages={stages}",
                json=body,
                headers={
                    "Authorization": f"Bearer {token}",
                    "Accept": "application/json",
                    "MCP-Protocol-Version": "2025-06-18",
                },
            )
            return resp.json()

        facts = await run_scenario(post, project)
    print(json.dumps(facts, indent=2, default=str))
    return 0


if __name__ == "__main__":
    import asyncio

    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--token", required=True)
    parser.add_argument("--project")
    ns = parser.parse_args()
    sys.exit(asyncio.run(_main(ns.base_url, ns.token, ns.project)))
