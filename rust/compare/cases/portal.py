"""Portal, as the staff administer it: accounts, access rules and the log of opened documents."""

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import NAMESPACE_URL, uuid5

from kit import Case, World

TABLES = ["oe_portal_document_access_log", "oe_portal_access_rule", "oe_portal_user"]
ADMIN = "/api/v1/portal/admin"
USERS = f"{ADMIN}/users"
RULES = f"{ADMIN}/access-rules"
LOG = f"{ADMIN}/document-access-log"
START = datetime(2026, 3, 4, 5, 6, 7, tzinfo=UTC)
GERMAN = {"Accept-Language": "de"}
UNKNOWN = "00000000-0000-4000-8000-000000000000"
GRANT = "INSERT oe_portal_access_rule"
REGRANT = "UPDATE oe_portal_access_rule"
REVOKE = "DELETE oe_portal_access_rule"
CHANGE = "UPDATE oe_portal_user"


def fixed(name: str) -> str:
    return str(uuid5(NAMESPACE_URL, f"portal {name}"))


CLIENT, SUPPLIER = fixed("client"), fixed("supplier")
RULE, FOREIGN_RULE = fixed("rule"), fixed("foreign rule")


async def seed(world: World) -> None:
    for at, (row, role, status) in enumerate(((CLIENT, "client", "active"), (SUPPLIER, "supplier", "invited"))):
        await world.add(
            "oe_portal_user",
            id=row,
            email=f"{role}@portal.example.com",
            full_name=("Jürgen Öz", "")[at],
            portal_role=role,
            language="de",
            timezone="Europe/Berlin",
            status=status,
            invited_at=START,
            failed_login_count=at,
            notification_email_opt_in=True,
            created_at=START + timedelta(minutes=at),
        )
    for at, (row, project) in enumerate(((RULE, "shared"), (FOREIGN_RULE, "foreign"))):
        await world.add(
            "oe_portal_access_rule",
            id=row,
            portal_user_id=CLIENT,
            resource_type="project",
            resource_id=world.projects[project],
            permission="view",
            granted_at=START + timedelta(minutes=at),
            created_at=START,
        )
    for at, kind in enumerate(("document", "invoice")):
        await world.add(
            "oe_portal_document_access_log",
            portal_user_id=CLIENT,
            document_type=kind,
            document_id=fixed(kind),
            action="view",
            occurred_at=START,
            ip_address="192.0.2.1",
            created_at=START + timedelta(minutes=at),
        )


def ask(name: str, path: str, expect: int = 200, **how: Any) -> Case:
    how.setdefault("who", "admin")
    return Case(name, path, expect=expect, **how)


def write(method: str, name: str, path: str, expect: int, body: object = None, **how: Any) -> Case:
    how.setdefault("who", "admin")
    how.setdefault("leaves", {})
    return Case(f"{method} {name}", path, method=method, expect=expect, body=body, **how)


def grant(**over: object) -> dict[str, object]:
    return {"portal_user_id": SUPPLIER, "resource_type": "project", "resource_id": "{shared}", **over}


def total(count: int) -> Any:
    return lambda body: body["total"] == count


ONE = f"{USERS}/{CLIENT}"
BODY = {
    f"PATCH {USERS}/{{portal_user_id}}": {"full_name": "Anna"},
    f"POST {RULES}": grant(),
}

CASES = [
    ask("users", USERS, check=total(2)),
    ask("users, as a manager", USERS, who="manager", check=total(2)),
    ask("users, an editor", USERS, 403, who="ann"),
    ask("users, no sign-in", USERS, 401, who=None),
    ask("users of a role", f"{USERS}?portal_role=client", check=total(1)),
    ask("users of a status", f"{USERS}?status=invited", check=total(1)),
    ask("users nobody matches", f"{USERS}?portal_role=investor", check=total(0)),
    ask("users, a page", f"{USERS}?limit=1&offset=1", check=lambda body: len(body["items"]) == 1),
    ask("users, a page too large", f"{USERS}?limit=201", 422, by="python"),
    ask("user", ONE),
    ask("unknown user", f"{USERS}/{UNKNOWN}", 404),
    ask("user, no id", f"{USERS}/nobody", 400, by="python"),
    ask("user, an editor", ONE, 403, who="ann"),
    write("PATCH", "user", ONE, 200, {"full_name": " Anna ", "language": "en", "timezone": "UTC"}, leaves={CHANGE: 1}),
    write("PATCH", "user, status and mail", ONE, 200, {"status": "expired", "notification_email_opt_in": False}, leaves={CHANGE: 1}),
    write("PATCH", "user, nothing", ONE, 200, {}),
    write("PATCH", "user, only nulls", ONE, 200, {"full_name": None, "status": None}),
    write("PATCH", "user, suspended", ONE, 200, {"status": "suspended"}, by="python", leaves=None),
    write("PATCH", "user, no such status", ONE, 422, {"status": "gone"}, by="python"),
    write("PATCH", "unknown user", f"{USERS}/{UNKNOWN}", 404, {"full_name": "Anna"}),
    write("PATCH", "user, an editor", ONE, 403, {"full_name": "Anna"}, who="ann"),
    ask("rules", RULES, check=total(2)),
    ask("rules of a user", f"{RULES}?portal_user_id={SUPPLIER}", check=total(0)),
    ask("rules of a type", f"{RULES}?resource_type=project&limit=1", check=total(2)),
    ask("rules, as a manager", RULES, who="manager", by="python"),
    ask("rules, an editor", RULES, 403, who="ann"),
    write("POST", "grant", RULES, 201, grant(), leaves={GRANT: 1}),
    write("POST", "grant until a day", RULES, 201, grant(permission="sign", expires_at="2030-01-02T03:04:05+02:00"), leaves={GRANT: 1}),
    write("POST", "grant again", RULES, 201, grant(portal_user_id=CLIENT, permission="comment", expires_at="2030-01-02T03:04:05+02:00"), leaves={REGRANT: 1}),
    write("POST", "grant, twice", RULES, 201, grant(), again=201, leaves={GRANT: 1, REGRANT: 1}),
    write("POST", "grant of a resource without a table", RULES, 201, grant(resource_type="folder", resource_id=UNKNOWN), leaves={GRANT: 1}),
    write("POST", "grant of an unknown document", RULES, 201, grant(resource_type="document", resource_id=UNKNOWN), leaves={GRANT: 1}),
    write("POST", "grant of a foreign project", RULES, 404, grant(resource_id="{foreign}"), who="manager"),
    write("POST", "grant of an unknown project", RULES, 404, grant(resource_id=UNKNOWN)),
    write("POST", "grant, no such permission", RULES, 422, grant(permission="own"), by="python"),
    write("POST", "grant, nothing named", RULES, 422, {}, by="python"),
    write("POST", "grant, an editor", RULES, 403, grant(), who="ann"),
    write("DELETE", "rule", f"{RULES}/{RULE}", 204, leaves={REVOKE: 1}),
    write("DELETE", "rule, twice", f"{RULES}/{RULE}", 204, again=204, leaves={REVOKE: 1}),
    write("DELETE", "unknown rule", f"{RULES}/{UNKNOWN}", 204),
    write("DELETE", "rule of a foreign project", f"{RULES}/{FOREIGN_RULE}", 404, who="manager"),
    write("DELETE", "rule, an editor", f"{RULES}/{RULE}", 403, who="ann"),
    ask("document log", LOG, check=lambda body: len(body) == 2),
    ask("document log of a type", f"{LOG}?document_type=invoice&portal_user_id={CLIENT}", check=lambda body: len(body) == 1),
    ask("document log, a page", f"{LOG}?limit=1&offset=1"),
    ask("document log, no id", f"{LOG}?portal_user_id=x", 422, by="python"),
    ask("document log, an editor", LOG, 403, who="ann"),
]  # fmt: skip
EMPTY = [
    ask("no users", USERS, check=total(0)),
    ask("no rules", RULES, check=total(0)),
    ask("no document log", LOG, check=lambda body: body == []),
]
