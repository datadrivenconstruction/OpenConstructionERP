"""Offers of a project, and whether a number is taken."""

import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from kit import Case, World

TABLES = ["oe_offers_offer", "oe_signing_session", "oe_offers_text_block", "oe_offers_settings"]
ROOT = "/api/v1/offers/"
LIST = ROOT + "?project_id={shared}"
CHECK = ROOT + "number-check"
VALUE = ROOT + "projects/{project_id}/contract-value"
OF_MINE = VALUE.replace("project_id", "mine")
BOQ = "7c1c0d0e-0000-4000-8000-000000000001"
GROUP = "7c1c0d0e-0000-4000-8000-000000000002"


BILL, FOREIGN_BILL = (f"7c1c0d0e-0000-4000-8000-0000000002{at:02}" for at in (1, 2))
POSITION, ALTERNATE, FOREIGN_POSITION = (f"7c1c0d0e-0000-4000-8000-0000000002{at:02}" for at in (11, 12, 13))


async def positions(world: World) -> None:
    """Bill positions to give a role, and the company schedules a project may pick."""
    for bill, project in ((BILL, "mine"), (FOREIGN_BILL, "foreign")):
        await world.fill("oe_boq_boq", id=bill, project_id=world.projects[project], name="Angebot", metadata="{}")
    kept = json.dumps({"z": 1, "offer_role": "alternative", "offer_alternative_of": "01.010"})
    for row, bill, meta in ((POSITION, BILL, "{}"), (ALTERNATE, BILL, kept), (FOREIGN_POSITION, FOREIGN_BILL, "{}")):
        await world.fill(
            "oe_boq_position", id=row, boq_id=bill, ordinal=row[-2:], description="Beton", unit="m3", metadata=meta
        )
    templates = json.dumps([{"name": "Drei Raten Ü", "currency": "", "rows": []}])
    row = {"key": "default", "schedule_templates": templates, "default_schedule": "Drei Raten Ü"}
    await world.fill("oe_offers_settings", number_pattern="A-{seq:3}", markup_presentation="spread", **row)


async def seed(world: World) -> None:
    start = datetime(2025, 1, 1, tzinfo=UTC)
    for i in range(60):
        await world.add(
            "oe_offers_offer",
            project_id=world.projects["shared"],
            boq_id=BOQ if i % 4 == 0 else None,
            group_id=GROUP if i < 2 else f"7c1c0d0e-0000-4000-8000-0000000001{i:02}",
            number=f"A-{max(i, 1):03}",
            revision="B" if i == 0 else "A",
            status="sent" if i % 2 else "draft",
            currency="EUR",
            customer='{"name": "Bäckerei Ö"}' if i % 3 else "{}",
            totals='{"gross": "1190.00"}' if i % 5 else "{}",
            issue_date=date(2026, 1, 1 + i % 28),
            valid_until=date(2026, 3, 1) if i % 2 else None,
            created_at=start + timedelta(minutes=i),
        )
    await contracts(world, start)
    await positions(world)


async def contracts(world: World, start: datetime) -> None:
    """An accepted offer in every project, and change orders in the one no other module counts."""
    net = {"currency": "EUR", "net": "1000.10", "at": "2026-02-01T10:00:00+00:00"}
    for i, project in enumerate(("shared", "own", "company", "foreign", "archived", "mine")):
        await world.add(
            "oe_offers_offer",
            project_id=world.projects[project],
            group_id=f"7c1c0d0e-0000-4000-8000-0000000002{i:02}",
            number=f"C-{i:03}",
            status="accepted",
            currency="CHF",
            issue_date=date(2026, 1, 1),
            decided_at=start + timedelta(days=i),
            created_at=start - timedelta(minutes=i),
            metadata=json.dumps({"baseline": net} if project == "mine" else {}),
        )

    async def order(code: str, status: str, cost: str, currency: str = "EUR", **values: Any) -> str:
        plain = {"title": f"Nachtrag {code}", "description": "", "reason_category": "client_request"}
        money = {"cost_impact": Decimal(cost), "currency": currency, "schedule_impact_days": 0}
        row = {"project_id": world.projects["mine"], "code": code, "status": status, **plain, **money, **values}
        return await world.add("oe_changeorders_order", **row)

    await world.db.execute("DELETE FROM oe_changeorders_order WHERE project_id = $1", world.projects["mine"])
    signed = await order("N-1", "approved", "250.5")
    await order("N-2", "executed", "100", "", approved_amount=Decimal("80.25"))
    await order("N-3", "submitted", "40")
    await order("N-4", "approved", "7", "USD")
    await order("N-5", "rejected", "9")
    session = {"document_ref": f"changeorder:{signed}", "document_content_hash": "x", "status": "fully_signed"}
    await world.add("oe_signing_session", project_id=world.projects["mine"], **session)


async def no_offer(world: World) -> None:
    await world.db.execute("DELETE FROM oe_offers_offer WHERE number = 'C-005'")


def value(body: dict[str, Any]) -> bool:
    figures = [body[name] for name in ("baseline", "approved_changes", "contract_value", "pending_changes")]
    signed = [line["client_signed"] for line in body["change_orders"]]
    return figures == ["1000.10", "330.75", "1330.85", "40.00"] and signed == [True, False, False, False]


EMPTY = [
    Case("no offers", LIST, check=lambda body: body["total"] == 0),
    Case("a number on an empty register", CHECK + "?number=A-001", check=lambda body: body["taken"] is False),
]
CASES = [
    Case("offers", LIST, check=lambda body: body["total"] == 61 and len(body["items"]) == 50),
    Case("offers of one bill", LIST + "&boq_id=" + BOQ + "&limit=4&offset=2", check=lambda body: body["total"] == 15),
    Case("offers, foreign", ROOT + "?project_id={foreign}", who="stranger", expect=404),
    Case("a number that is taken", CHECK + "?number=A-002", check=lambda body: body["taken"] is True),
    Case(
        "a number of one's own group", CHECK + "?number=A-001&group_id=" + GROUP, check=lambda body: not body["taken"]
    ),
    Case("a free number", CHECK + "?number=Z%C3%BC", check=lambda body: body["taken"] is False),
    Case("the contract value", OF_MINE, check=value),
    Case(
        "a contract without a baseline", VALUE.replace("project_id", "shared"), check=lambda b: b["currency"] == "CHF"
    ),
    Case("no accepted offer", OF_MINE, expect=0, by="python", before=no_offer),
]
LARGE = [LIST + "&limit=500"]

TEXT = "oe_offers_text_block"
TEXTS = ROOT + "texts"
ONE_TEXT = TEXTS + "/{}"
COMPANY, OF_SHARED, OF_FAR, SECOND = (f"7c1c0d0e-0000-4000-8000-{n:012d}" for n in range(10, 14))
NO_TEXT = "7c1c0d0e-0000-4000-8000-000000000099"
BODY = {"POST " + TEXTS: {"kind": "intro"}, ONE_TEXT.format("{block_id}"): {"kind": "intro", "body": "x"}}
BASE = {
    "PATCH " + ONE_TEXT.format("{block_id}"): ONE_TEXT.format(COMPANY),
    "DELETE " + ONE_TEXT.format("{block_id}"): ONE_TEXT.format(COMPANY),
}

rows_first = seed


async def seed(world: World) -> None:  # noqa: F811
    await rows_first(world)
    for row, scope, project, default in (
        (COMPANY, "company", None, True),
        (OF_SHARED, "project", "shared", True),
        (OF_FAR, "project", "foreign", True),
        (SECOND, "company", None, False),
    ):
        await world.add(
            TEXT,
            id=row,
            scope=scope,
            project_id=world.projects[project] if project else None,
            kind="intro",
            name="Kopf «Ü»",
            language="de",
            body="Guten Tag",
            is_default=default,
            position="intro",
        )


# Written with escapes, because a name in braces stands for an id in a case.
PLACEHOLDER = '{"kind": "intro", "body": "\\u007bnothing\\u007d"}'
OF_YEAR = '{"number_pattern": "OF-\\u007bYYYY\\u007d-\\u007bseq\\u007d"}'


def make(name: str, body: dict | str, expect: int = 201, **how: Any) -> Case:
    how.setdefault("leaves", {f"INSERT {TEXT}": 1} if expect == 201 else {})
    return Case(name, TEXTS, method="POST", body=body, expect=expect, **how)


def change(name: str, row: str, body: dict, expect: int = 200, **how: Any) -> Case:
    how.setdefault("leaves", {f"UPDATE {TEXT}": 1} if expect == 200 else {})
    return Case(name, ONE_TEXT.format(row), method="PATCH", body=body, expect=expect, **how)


def remove(name: str, row: str, expect: int = 204, **how: Any) -> Case:
    how.setdefault("leaves", {f"DELETE {TEXT}": 1} if expect == 204 else {})
    return Case(name, ONE_TEXT.format(row), method="DELETE", expect=expect, **how)


FIELDS = {"kind": "intro", "name": "n", "language": "de", "body": "Ü", "is_default": False, "position": "closing"}
ALL_OF_PROJECT = {"kind": "intro", "language": "de", "scope": "project", "project_id": "{shared}", "is_default": True}

# Python stores a new text empty and fills it in then.
IN_STEPS = {"POST " + TEXTS}

CASES += [
    make("a company text", FIELDS),
    make("defaults only", {"kind": "warranty"}),
    make("a new default", {**FIELDS, "is_default": True}, leaves={f"INSERT {TEXT}": 1, f"UPDATE {TEXT}": 1}),
    make("a new project default", ALL_OF_PROJECT, leaves={f"INSERT {TEXT}": 1, f"UPDATE {TEXT}": 1}),
    make("a text of one's own", {"kind": "custom", "name": "Mein", "is_default": True}),
    make("one's own without a title", {"kind": "custom", "name": " "}, 422, by="python"),
    make("an unknown kind", {"kind": "other"}, 422, by="python"),
    make("an unknown placeholder", PLACEHOLDER, 422, by="python"),
    make("a project text without a project", {"kind": "intro", "scope": "project"}, 422, by="python"),
    make("a text in a foreign project", {**ALL_OF_PROJECT, "project_id": "{foreign}"}, 404),
    change("change every field", SECOND, {**FIELDS, "language": "en"}),
    change(
        "change to the same",
        SECOND,
        {"kind": "intro", "name": "Kopf «Ü»", "language": "de", "body": "Guten Tag", "position": "intro"},
        leaves={},
    ),
    change("make it the default", SECOND, {**FIELDS, "is_default": True}, leaves={f"UPDATE {TEXT}": 2}),
    change("change a foreign text", OF_FAR, FIELDS, 404),
    change("move towards a foreign project", SECOND, {**FIELDS, "project_id": "{foreign}"}, 404),
    change("an outsider changes a text", OF_SHARED, FIELDS, 404, who="stranger"),
    change("change an unknown text", NO_TEXT, FIELDS, 404, by="python"),
    remove("remove a company text", COMPANY),
    remove("remove a project text", OF_SHARED),
    remove("remove a foreign text", OF_FAR, 404),
    remove("an outsider removes a text", OF_SHARED, 404, who="stranger"),
    remove("remove an unknown text", NO_TEXT, 404, by="python"),
    remove("a text removed twice", COMPANY, again=404),
]

# Writes.

ROLE = ROOT + "positions/{position_id}/role"
SCHEDULE = ROOT + "project-schedule"
BODY |= {
    "PATCH /api/v1/offers/positions/{position_id}/role": {"role": "optional"},
    "PUT /api/v1/offers/project-schedule": {"project_id": "{shared}", "name": "Drei Raten Ü"},
}
# Everybody may change a bill, so the general cases ask for one of the project they all work in.
BASE["PATCH /api/v1/offers/positions/{position_id}/role"] = ROLE.replace("position_id", "position_team")


async def arrive(world: World) -> None:
    """A bill in "shared" that no other module sees."""
    bill = await world.fill("oe_boq_boq", project_id=world.projects["shared"], name="Angebot", metadata="{}")
    row = {"boq_id": bill, "ordinal": "1", "description": "Beton", "unit": "m3", "metadata": "{}"}
    world.objects["position_team"] = await world.fill("oe_boq_position", **row)
    world.objects["bill_team"] = bill


async def leave(world: World) -> None:
    await world.db.execute("DELETE FROM oe_boq_position WHERE id = $1", world.objects["position_team"])
    await world.db.execute("DELETE FROM oe_boq_boq WHERE id = $1", world.objects["bill_team"])


PLACED = {"UPDATE oe_boq_position": 1}
PICKED = {"UPDATE oe_projects_project": 1}


def role(name: str, body: dict[str, Any], row: str = POSITION, leaves: dict | None = None, **how: Any) -> Case:
    path = ROLE.replace("{position_id}", row)
    how = {"expect": 200, **how}
    return Case(name, path, method="PATCH", body=body, leaves=PLACED if leaves is None else leaves, **how)


def pick(name: str, body: dict[str, Any], leaves: dict | None = None, **how: Any) -> Case:
    how = {"expect": 200, **how}
    return Case(name, SCHEDULE, method="PUT", body=body, leaves=PICKED if leaves is None else leaves, **how)


CASES += [
    role("a position offered as an option", {"role": "optional", "by_others": True}),
    role("a position offered as an alternative", {"role": "alternative", "alternative_of": "01.020 Ü"}),
    role("an alternative of nothing", {"role": "alternative"}),
    role("an alternative back to the base", {"role": "base"}, ALTERNATE),
    role("a role a position already has", {"role": "alternative", "alternative_of": "01.010"}, ALTERNATE, {}),
    role("a role set twice", {"role": "lump_sum"}, leaves=PLACED, again=200),
    role("a role set at once", {"role": "daywork_rate"}, together=2),
    role("a role that is none", {"role": "extra"}, leaves={}, expect=422, by="python"),
    role("a role on a position of others", {"role": "base"}, FOREIGN_POSITION, {}, who="stranger", expect=404),
    role("a role on an unknown position", {"role": "base"}, BOQ, {}, expect=404),
    pick("a schedule of the company", {"project_id": "{mine}", "name": "Drei Raten Ü"}),
    pick("the schedule of the company default", {"project_id": "{mine}"}),
    pick("a schedule nobody has", {"project_id": "{mine}", "name": "x"}, {}, expect=422, by="python"),
    pick("a schedule for a project of others", {"project_id": "{foreign}"}, {}, who="stranger", expect=404),
    pick("a schedule without a project", {}, {}, expect=422, by="python"),
]

# Writes: the company's defaults.

SETTINGS = ROOT + "settings"
BODY |= {"PATCH /api/v1/offers/settings": {"validity_days": 30}}
SAVED = {"UPDATE oe_offers_settings": 1}


def year_turns() -> bool:
    """Whether it is another year in one time zone than in another, when Rust leaves the year to Python."""
    now = datetime.now(UTC)
    return (now - timedelta(hours=12)).year != (now + timedelta(hours=14)).year


def setting(name: str, body: dict[str, Any] | str, leaves: dict | None = None, **how: Any) -> Case:
    how = {"expect": 200, **how}
    return Case(name, SETTINGS, method="PATCH", body=body, leaves=SAVED if leaves is None else leaves, **how)


CASES += [
    setting("the days an offer is good for", {"validity_days": 30, "payment_days": 0}),
    setting("the days taken away again", {"validity_days": None}, leaves={}),
    setting("the numbering of offers", {"number_pattern": "A-{seq:4}"}, check=lambda b: b["next_number"] != ""),
    setting("a pattern of its own year", OF_YEAR, by="python" if year_turns() else "rust"),
    setting("how the markups show", {"markup_presentation": "lines"}),
    setting("no default schedule", {"default_schedule": ""}),
    setting("nothing to change", {}, leaves={}),
    setting("settings changed twice", {"payment_days": 14}, again=200),
    setting("settings changed at once", {"payment_days": 21}, together=2),
    setting("a pattern without a sequence", {"number_pattern": "A-1"}, {}, expect=422, by="python"),
    setting("a schedule nobody has", {"default_schedule": "x"}, {}, expect=422, by="python"),
    setting("too many days", {"payment_days": 366}, {}, expect=422, by="python"),
    setting("settings by a viewer", {"payment_days": 1}, who="viewer"),
    setting("settings by a role that is none", {"payment_days": 1}, {}, who="nobody", expect=403),
]
