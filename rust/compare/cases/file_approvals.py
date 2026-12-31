"""The stamp templates of file approvals."""

from datetime import UTC, datetime
from typing import Any

from kit import Case, World

TABLES = ["oe_file_approval_step", "oe_file_approval_workflow", "oe_file_stamp_template"]
LIST = "/api/v1/file-approvals/stamp-templates/"
ID = "f1a90000-0000-4000-8000-0000000000{:02}"
OPEN, DONE, THEIRS = (ID.format(i) for i in range(1, 4))
START = datetime(2026, 4, 2, 3, 4, 5, tzinfo=UTC)


async def seed(world: World) -> None:
    async def template(name: str, project: str | None = None, **values: Any) -> None:
        row = {"name": name, "text": name.upper(), "svg_template": f"<svg>{name}</svg>", "is_active": True}
        owner = world.projects[project] if project else None
        await world.add("oe_file_stamp_template", project_id=owner, **{**row, **values})

    await template("released", color="#00aa00")
    await template("Geprüft")
    await template("old", is_active=False)
    await template("anders", "shared", text="Согласовано")
    await template("foreign", "foreign")
    for flow, project, status in (
        (OPEN, "shared", "pending"),
        (DONE, "shared", "approved"),
        (THEIRS, "foreign", "pending"),
    ):
        await world.add(
            "oe_file_approval_workflow", id=flow, created_at=START, updated_at=START,
            project_id=world.projects[project], file_kind="document", file_id="plan Δ", submitted_at=START,
            submitted_by_id=world.people["ann"], status=status,
        )  # fmt: skip
        for order in (1, 0):
            await world.add(
                "oe_file_approval_step", workflow_id=flow, sort_order=order, approver_id=world.people["lead"],
                decision="pending",
            )  # fmt: skip


def new(name: str, sent: dict[str, Any], expect: int = 201, **how: Any) -> Case:
    return Case(name, LIST, method="POST", body={**STAMP, **sent}, expect=expect, **how)


def back(name: str, flow: str, expect: int = 200, **how: Any) -> Case:
    path = f"/api/v1/file-approvals/{flow}/withdraw/"
    return Case(name, path, method="POST", expect=expect, **how)


STAMP = {"name": "  Freigegeben ", "text": "OK", "svg_template": "<svg/>"}
ADDED, CHANGED = {"INSERT oe_file_stamp_template": 1}, {"UPDATE oe_file_approval_workflow": 1}
BODY = {"POST " + LIST: STAMP}
BASE = {"POST /api/v1/file-approvals/{workflow_id}/withdraw/": f"/api/v1/file-approvals/{OPEN}/withdraw/"}


def names(*wanted: str):  # noqa: ANN201
    return lambda body: sorted(row["name"] for row in body) == sorted(wanted)


EMPTY = [Case("no templates", LIST, check=lambda body: body == [])]
CASES = [
    Case("for every project", LIST, check=names("released", "Geprüft")),
    Case("with those of a project", LIST + "?project_id={shared}", check=lambda body: body[2]["name"] == "anders"),
    Case("of the default company", LIST + "?project_id={foreign}", who="clerk", check=lambda body: len(body) == 3),
    Case("of a foreign project", LIST + "?project_id={foreign}", who="stranger", expect=404, by="python"),
    Case("of a project id that is none", LIST + "?project_id=x", expect=422, by="python"),
]
CASES += [
    new("a stamp for every project", {}, leaves=ADDED),
    new("a stamp of a project", {"project_id": "{shared}", "color": "#AbCdEf", "is_active": False}, leaves=ADDED),
    new("a stamp, project null", {"project_id": None}, leaves=ADDED),
    new("a stamp, bad colour", {"color": "green"}, 422, by="python"),
    new("a stamp, empty name", {"name": " "}, 422, by="python"),
    new("a stamp in someone else's project", {"project_id": "{foreign}"}, 404, who="stranger", leaves={}),
    back("withdraw", OPEN, leaves=CHANGED, again=200),
    back("withdraw at once", OPEN, together=4, statuses=(200,)),
    back("withdraw a decided one", DONE, leaves={}),
    back("withdraw someone else's", THEIRS, 404, who="stranger", leaves={}),
    back("withdraw none", ID.format(99), 404, leaves={}),
    back("withdraw, no sign-in", OPEN, 401, who=None),
]
