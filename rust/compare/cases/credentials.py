"""Credentials: the register, what expires, what a project demands and who falls short."""

from datetime import UTC, datetime, timedelta

from generated.credentials import CASES as GENERATED
from generated.credentials import ROWS
from kit import (
    UNKNOWN,
    Case,
    World,
    as_sent,
    put,
)

ROOT = "/api/v1/credentials/"
CREDENTIAL, REQUIREMENT = "oe_credentials_credential", "oe_credentials_requirement"
TABLES = [CREDENTIAL, REQUIREMENT]
#: The states come as the database groups them, in no promised order.
UNORDERED = {"GET " + ROOT + "summary/"}
MADE = "7c5e0000-0000-4000-8009-0000000000{:02d}"
TODAY = datetime.now(UTC).date()
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)

#: Holder, kind, type, discipline, days left, stored status, checked.
HELD = (
    ("Anna Weiß", "person", "certification", None, 400, "active", True),
    ("anna weiss ", "person", "training", "Welding", 10, "active", False),
    ("Anna Weiß", "person", "professional_license", "Welding", -3, "active", True),
    ("Borg & Sons", "company", "professional_indemnity", None, -40, "expired", False),
    ("Borg & Sons", "company", "certification", None, 0, "active", True),
    ("Čeněk Ölund", "person", "certification", "crane", None, "active", False),
    ("Čeněk Ölund", "person", "training", None, 30, "suspended", True),
    ("Dmitri Иванов", "person", "certification", None, 31, "revoked", False),
    ("Eve", "person", "work_permit", None, 5, "active", True),
    ("Eve", "person", "occupational_health", None, -5, "active", True),
    ("Fay", "person", "registration", None, 29, "expiring_soon", False),
)
#: Type, who it applies to, holder kind, blocking, days of grace.
DEMANDED = (
    ("certification", "all", "person", True, 0),
    ("training", "welding", "person", True, 30),
    ("professional_license", "all", "person", False, 5),
    ("professional_indemnity", "all", "company", True, 60),
    ("wsib_clearance", "all", "company", True, 0),
    ("accreditation", "nobody", "person", True, 0),
)
CREDENTIALS = [MADE.format(at) for at in range(len(HELD))]


async def seed(world: World) -> None:
    await put(world, ROWS)
    for at, (name, kind, held, discipline, days, status, checked) in enumerate(HELD):
        await world.add(
            CREDENTIAL,
            id=CREDENTIALS[at],
            project_id=world.projects["shared"],
            holder_name=name,
            holder_kind=kind,
            credential_type=held,
            discipline=discipline,
            identifier=None if at % 2 else f"Nr. {at}",
            valid_until=None if days is None else TODAY + timedelta(days=days),
            issued_at=TODAY - timedelta(days=100 + at),
            notify_days_before=30,
            status=status,
            notes="ü" if at % 2 else "",
            verified_at=TODAY - timedelta(days=1) if checked else None,
            created_at=START + timedelta(minutes=at),
        )
    for at, place in enumerate(("foreign", "own", "archived", "company")):
        await world.add(
            CREDENTIAL,
            id=MADE.format(40 + at),
            project_id=world.projects[place],
            holder_name=f"Other {at}",
            credential_type="certification",
            valid_until=TODAY + timedelta(days=at),
            created_at=START,
        )
    for at, (held, applies, kind, blocking, grace) in enumerate(DEMANDED):
        world.objects[f"demand{at}"] = await world.add(
            REQUIREMENT,
            project_id=world.projects["shared"],
            credential_type=held,
            applies_to=applies,
            holder_kind=kind,
            is_blocking=blocking,
            grace_days=grace,
            is_active=True,
            created_at=START + timedelta(minutes=at),
        )


def size(count: int):
    return lambda body: len(body) == count


def of(path: str, extra: str = "") -> str:
    return f"{ROOT}{path}?project_id={{shared}}{extra}"


ONE = ROOT + "{}/"
CASES = [
    *GENERATED,
    Case("labels", ROOT + "meta"),
    Case("labels in German", ROOT + "meta", headers={"Accept-Language": "de"}),
    Case("labels in Spanish", ROOT + "meta?locale=es"),
    Case("labels in Russian", ROOT + "meta?locale=ru"),
    Case("labels in a language without them", ROOT + "meta?locale=fr"),
    Case("labels, a role that is none", ROOT + "meta", who="nobody", expect=403),
    Case("register", of(""), check=size(9)),
    Case("register, expired", of("", "&status=expired")),
    Case("register, expiring", of("", "&status=expiring_soon")),
    Case("register, a state that is none", of("", "&status=gone"), check=size(0)),
    Case("register, one type", of("", "&credential_type=certification")),
    Case("register, a personnel type", of("", "&credential_type=work_permit"), check=size(0)),
    Case("register, one holder", of("", "&holder_user_id={ann}"), check=size(0)),
    Case("register, a holder that is no id", of("", "&holder_user_id=me"), expect=422, by="python"),
    Case("register of a foreign project", ROOT + "?project_id={foreign}", who="stranger", expect=404),
    Case("register, a role that is none", of(""), who="nobody", expect=403),
    Case("expiring", of("expiring-soon/")),
    Case("expiring, one", of("expiring-soon/", "&limit=1"), check=size(1)),
    Case("expiring, too many", of("expiring-soon/", "&limit=201"), expect=422, by="python"),
    Case("expiring, none", ROOT + "expiring-soon/?project_id={company}", who="lead"),
    Case("compliance", of("compliance/")),
    Case("compliance of nothing", ROOT + "compliance/?project_id={company}", who="lead"),
    Case("compliance of a foreign project", ROOT + "compliance/?project_id={foreign}", who="stranger", expect=404),
    Case("compliance, a role that is none", of("compliance/"), who="nobody", expect=403),
    Case("summary", of("summary/"), unordered=True),
    Case("summary of nothing", ROOT + "summary/?project_id={company}", who="lead"),
    Case("summary of a foreign project", ROOT + "summary/?project_id={foreign}", who="stranger", expect=404),
    Case("summary, a role that is none", of("summary/"), who="nobody", expect=403),
    *(Case(f"credential {at}", ONE.format(CREDENTIALS[at])) for at in (0, 2, 3, 5, 7)),
    Case("a personnel document", ONE.format(CREDENTIALS[8]), expect=404, by="python"),
    Case("a personnel document, administrator", ONE.format(CREDENTIALS[9]), who="admin", expect=404, by="python"),
    Case("credential of a foreign project", ONE.format(MADE.format(40)), who="stranger", expect=404, by="python"),
    Case("credential, a role that is none", ONE.format(CREDENTIALS[0]), who="nobody", expect=403),
    Case("credential, no token", ONE.format(CREDENTIALS[0]), who=None, expect=401),
    Case("unknown credential", ONE.format(UNKNOWN), expect=404, by="python"),
]
CHECKED = {"UPDATE oe_credentials_credential": 1}


def checked(name: str, record: str, body: dict, expect: int = 200, **how) -> Case:
    how.setdefault("leaves", CHECKED if expect == 200 else {})
    return Case(f"check of {name}", ONE.format(record) + "verify/", method="POST", body=body, expect=expect, **how)


CASES += [
    checked("an unchecked credential", CREDENTIALS[1], {}),
    checked("with a day and a note", CREDENTIALS[1], {"verified_at": "2026-05-06", "note": " Original gesehen "}),
    checked("an empty note", CREDENTIALS[5], {"note": "  "}),
    checked("a retraction", CREDENTIALS[0], {"verified": False, "note": "zurückgezogen"}),
    checked("a retraction of nothing", CREDENTIALS[1], {"verified": False}, leaves={}),
    checked("a day to come", CREDENTIALS[1], {"verified_at": "2999-01-01"}, 400, by="python"),
    checked("a note too long", CREDENTIALS[1], {"note": "x" * 2001}, 422, by="python"),
    checked("verified as null", CREDENTIALS[1], {"verified": None}, 422, by="python"),
    checked("a personnel document", CREDENTIALS[8], {}, 404, by="python"),
    checked("without the right", CREDENTIALS[1], {}, 403, who="viewer"),
    checked("from outside the project", CREDENTIALS[1], {}, 404, who="stranger", by="python"),
    checked("an unknown credential", UNKNOWN, {}, 404, by="python"),
]
BASE = {
    "/api/v1/credentials/{credential_id}/": ONE.format(CREDENTIALS[0]),
}

EMPTY = [Case("no credentials", of(""), check=size(0)), Case("nothing expiring", of("expiring-soon/"), check=size(0))]

DEMANDS = ROOT + "requirements/"
DEMAND = ROOT + "requirements/{demand0}/"
WANTED = {"project_id": "{shared}", "credential_type": "accreditation", "applies_to": " crane ", "metadata": {"a": "ü"}}
MADE_ONE = {f"INSERT {REQUIREMENT}": 1}
CHANGED = {f"UPDATE {REQUIREMENT}": 1}


def write(method: str, name: str, path: str, body: object = None, expect: int = 200, **how) -> Case:
    how = {"who": "ann", "leaves": {}} | how
    return Case(name, path, method=method, body=body, expect=expect, **how)


def refused(method: str, name: str, path: str, body: object, expect: int, **how) -> Case:
    return write(method, name, path, body, expect, **({"by": "python"} | how))


CASES += [
    write("POST", "new requirement", DEMANDS, WANTED, 201, leaves=MADE_ONE),
    write("POST", "new requirement twice", DEMANDS, WANTED, 201, again=409, leaves=MADE_ONE),
    write("POST", "new requirements at once", DEMANDS, WANTED, 201, together=3, statuses=(201, 409), leaves=MADE_ONE),
    refused("POST", "a requirement for a personnel document", DEMANDS, WANTED | {"credential_type": "visa"}, 400),
    refused("POST", "a requirement of no type", DEMANDS, WANTED | {"credential_type": "nothing"}, 422),
    refused("POST", "new requirement as viewer", DEMANDS, WANTED, 403, who="viewer"),
    refused("POST", "new requirement from outside", DEMANDS, WANTED | {"project_id": "{foreign}"}, 404, who="stranger",
            by="rust"),  # fmt: skip
    write("PATCH", "amend a requirement", DEMAND, {"grace_days": 14, "metadata": {"b": 1}}, leaves=CHANGED),
    write("PATCH", "amend nothing", DEMAND, {}, leaves=CHANGED),
    write("PATCH", "move a requirement", DEMAND, {"applies_to": "crane"}, leaves=CHANGED),
    write("PATCH", "amend at once", DEMAND, {"is_active": False}, together=3, leaves=CHANGED),
    refused(
        "PATCH", "onto a scope that is taken", DEMAND, {"credential_type": "training", "applies_to": "welding"}, 409
    ),
    refused("PATCH", "amend as viewer", DEMAND, {"grace_days": 1}, 403, who="viewer"),
    refused("PATCH", "amend from outside", DEMAND, {"grace_days": 1}, 404, who="stranger"),
    refused("PATCH", "amend no requirement", ROOT + f"requirements/{UNKNOWN}/", {"grace_days": 1}, 404),
    write(
        "DELETE",
        "delete a requirement",
        DEMAND,
        expect=204,
        who="manager",
        again=404,
        leaves={f"DELETE {REQUIREMENT}": 1},
    ),
    refused("DELETE", "delete a requirement as editor", DEMAND, None, 403),
    refused("DELETE", "delete a requirement from outside", DEMAND, None, 404, who="stranger"),
    write(
        "DELETE",
        "delete a credential",
        ONE.format(CREDENTIALS[0]),
        expect=204,
        who="manager",
        again=404,
        leaves={f"DELETE {CREDENTIAL}": 1},
    ),
    refused("DELETE", "delete a personnel document", ONE.format(CREDENTIALS[8]), None, 404, who="manager"),
    refused("DELETE", "delete a credential as editor", ONE.format(CREDENTIALS[0]), None, 403),
    refused("DELETE", "delete a credential from outside", ONE.format(MADE.format(40)), None, 404, who="manager"),
    refused("DELETE", "delete no credential", ONE.format(UNKNOWN), None, 404, who="manager"),
]


# A create answers its objects as they were written, not in the order jsonb keeps.
CASES += [
    as_sent(CASES, "new requirement", "metadata"),
]


# -- Registering, changing and bringing up to date --

BRING_UP = ROOT + "refresh-statuses/"
ONE_HELD = "/api/v1/credentials/{credential_id}/"
NEW = {"project_id": "{shared}", "holder_name": " Greta Ü ", "credential_type": "certification"}
BASE["PATCH " + ONE_HELD] = ONE.format(CREDENTIALS[0])
BODY = {"POST " + ROOT: NEW | {"project_id": "{project_id}"}, "PATCH " + ONE_HELD: {"holder_name": "Changed"}}
ADDED = {f"INSERT {CREDENTIAL}": 1}
EDITED = {f"UPDATE {CREDENTIAL}": 1}
FULL = {
    "holder_kind": "company", "holder_user_id": "{ann}", "discipline": "crane", "authority": "TÜV",
    "identifier": "N 1", "jurisdiction": "DE", "issued_at": "2026-01-01", "valid_until": "2099-05-06",
    "notify_days_before": 0, "notification_obligation_days": 5, "notification_trigger": "lapse",
    "status": "suspended", "notes": "ü", "metadata": {"z": 1, "a": 2},
}  # fmt: skip
RUN_OUT = {"valid_until": "2020-01-01"}
CASES += [
    write("POST", "new credential", ROOT, NEW, 201, leaves=ADDED),
    write("POST", "new credential with every field", ROOT, NEW | FULL, 201, leaves=ADDED),
    write("POST", "new credential that has run out", ROOT, NEW | RUN_OUT, 201, leaves=None),
    write("POST", "new credential twice", ROOT, NEW, 201, again=201, leaves={f"INSERT {CREDENTIAL}": 2}),
    refused("POST", "new credential for a personnel document", ROOT, NEW | {"credential_type": "visa"}, 400),
    refused("POST", "new credential of no status", ROOT, NEW | {"status": "expired"}, 422),
    refused(
        "POST", "new credential that ends before it starts", ROOT, NEW | RUN_OUT | {"issued_at": "2021-01-01"}, 422
    ),
    refused("POST", "new credential as viewer", ROOT, NEW, 403, who="viewer"),
    refused("POST", "new credential from outside", ROOT, NEW | {"project_id": "{foreign}"}, 404, who="stranger",
            by="rust"),  # fmt: skip
    write("PATCH", "amend a credential", ONE.format(CREDENTIALS[0]), {"holder_name": "N", "metadata": {"b": 1}},
          leaves=EDITED),  # fmt: skip
    write("PATCH", "amend no field", ONE.format(CREDENTIALS[0]), {}, leaves=EDITED),
    write(
        "PATCH", "a credential that runs out", ONE.format(CREDENTIALS[0]), RUN_OUT | {"issued_at": None}, leaves=None
    ),  # fmt: skip
    refused("PATCH", "a revoked one reinstated", ONE.format(CREDENTIALS[7]), {"status": "active"}, 400),
    refused("PATCH", "an end before the start", ONE.format(CREDENTIALS[0]), RUN_OUT, 400),
    refused("PATCH", "a personnel document amended", ONE.format(CREDENTIALS[8]), {"holder_name": "N"}, 404),
    refused("PATCH", "no such credential", ONE.format(UNKNOWN), {"holder_name": "N"}, 404),
    refused("PATCH", "a foreign credential", ONE.format(MADE.format(40)), {"holder_name": "N"}, 404, who="stranger"),
    write("POST", "statuses brought up to date", BRING_UP + "?project_id={shared}", leaves=None),
    write("POST", "nothing left to bring up", BRING_UP + "?project_id={shared}", again=200, leaves=None),
    refused("POST", "statuses as viewer", BRING_UP + "?project_id={shared}", None, 403, who="viewer"),
    refused("POST", "statuses of a foreign project", BRING_UP + "?project_id={foreign}", None, 404, who="stranger",
            by="rust"),  # fmt: skip
]


# -- The rules over the register --

RULES_OF = ROOT + "validate/?project_id={}"
_registered = seed


async def seed(world: World) -> None:  # noqa: F811
    """Also a small register with two doubles, a notice that is late and one that was sent."""
    await _registered(world)
    rows = (
        ("Ida", "certification", {"identifier": " N-7 ", "authority": "TÜV"}),
        ("Jon", "certification", {"identifier": "n-7", "authority": "tüv ", "valid_until": TODAY}),
        ("Kim", "training", {"identifier": "o'5", "notification_obligation_days": 5}),
        ("Lea", "training", {"identifier": "O'5", "notification_obligation_days": 5, "metadata": SENT}),
        ("Max", "training", {"notification_obligation_days": 20, "notification_trigger": "issue"}),
    )
    for at, (name, held, more) in enumerate(rows):
        row = {"valid_until": TODAY + timedelta(days=500 + at), "issued_at": TODAY - timedelta(days=20)}
        row |= {"valid_until": None} if at == 0 else {}
        await world.add(
            CREDENTIAL,
            project_id=world.projects["mine"],
            holder_name=name,
            credential_type=held,
            created_at=START,
            **row | more,
        )


SENT = '{"notification_sent_at": "2026-05-01"}'


def found(*rules: str):
    return lambda body: sorted({one["rule_id"].split(".")[1] for one in body["findings"]}) == sorted(rules)


SHORT = ("blocking_gap", "expiring_window", "no_expiry_recorded", "unverified_blocking", "unmatched_requirement")
CASES += [
    Case("rules", RULES_OF.format("{shared}"), check=found(*SHORT)),
    Case("rules, doubles and a late notice", RULES_OF.format("{mine}"),
         check=found("duplicate_identifier", "expiring_window", "no_expiry_recorded", "notification_overdue")),
    Case("rules, German", RULES_OF.format("{shared}"), headers={"Accept-Language": "de"}),
    Case("rules, a viewer", RULES_OF.format("{shared}"), who="viewer"),
    Case("rules of a foreign project", RULES_OF.format("{foreign}"), who="stranger", expect=404),
    Case("rules, a role that is none", RULES_OF.format("{shared}"), who="nobody", expect=403),
]  # fmt: skip
