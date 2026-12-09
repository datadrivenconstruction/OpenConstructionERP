"""The end-to-end agent script, run in-process against the real router and database."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

from sqlalchemy import func, select

from app.modules.erp_chat.models import ChatAction
from app.modules.takeoff.models import TakeoffMeasurement
from tests.modules.mcp.conftest import (
    API_PREFIX,
    auth,
    build_app,
    enable_mcp,
    http_client,
    issue_token,
    make_project,
    make_user,
)
from tests.modules.mcp.test_agent_proposals import _sheet

SCRIPT = Path(__file__).resolve().parents[4] / "scripts" / "mcp_agent_e2e.py"


def _load():
    spec = importlib.util.spec_from_file_location("mcp_agent_e2e", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules["mcp_agent_e2e"] = module
    spec.loader.exec_module(module)
    return module


async def test_scripted_agent_discovers_measures_cites_retries_and_commits_nothing(session) -> None:
    e2e = _load()
    user = await make_user(session)
    await enable_mcp(session, user.id)
    token, _ = await issue_token(session, user.id, agent_role="estimator")
    project = await make_project(session, user.id)
    await _sheet(session, project, user)

    async with http_client(build_app(session, caller_id=user.id)) as client:

        async def post(stages: str, body: dict) -> dict:
            resp = await client.post(f"{API_PREFIX}/?stages={stages}", json=body, headers=auth(token))
            return resp.json()

        facts = await e2e.run_scenario(post, str(project.id))

    assert facts["scale"]["pixels_per_unit"] == 100
    assert facts["waiting"] == 1 and facts["refused_unknown_evidence"] is True
    assert {"find_tools", "propose_measurement", "list_takeoff_sheets"} <= set(facts["tools_called"])
    # Only a proposal exists; the measurement table is untouched until a person approves.
    assert (await session.execute(select(func.count(TakeoffMeasurement.id)))).scalar_one() == 0
    assert (
        await session.execute(select(func.count(ChatAction.id)).where(ChatAction.source == "mcp"))
    ).scalar_one() == 1


async def test_the_driver_refuses_an_undiscovered_tool_name() -> None:
    e2e = _load()

    async def post(stages: str, body: dict) -> dict:
        return {"jsonrpc": "2.0", "id": body["id"], "result": {"tools": []}}

    agent = e2e.AgentSession(post)
    try:
        await agent.call("propose_measurement", {})
    except AssertionError as exc:
        assert "without discovering" in str(exc)
    else:
        raise AssertionError("an undiscovered tool was called")
