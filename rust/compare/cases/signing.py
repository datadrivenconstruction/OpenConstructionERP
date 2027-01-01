"""Signing sessions with their signatures, what is stale and what expires."""

import json
from datetime import UTC, date, datetime, timedelta
from typing import Any

from kit import Case, World

SESSION = "oe_signing_session"
SIGNATURE = "oe_signing_signature"
TABLES = [SIGNATURE, SESSION]
ROOT = "/api/v1/signing"
LIST = ROOT + "/sessions/"
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)
ID = "7c2e0000-0000-4000-800e-0000000000{:02}"
FULL, BARE, FOREIGN = (ID.format(i) for i in range(3))
UNKNOWN = ID.format(99)
SHARED = LIST + "?project_id={shared}"
CERTS = ROOT + "/expiring-certs?project_id={shared}"


async def seed(world: World) -> None:
    today = datetime.now(UTC).date()

    async def session(row_id: str, at: int, project: str = "shared", **values: Any) -> None:
        row = {
            "id": row_id,
            "project_id": world.projects[project],
            "document_ref": f"doc {at}",
            "document_content_hash": "aa11",
            "signatory_map": "[]",
            "metadata": "{}",
            "created_at": START + timedelta(minutes=at, microseconds=1200),
            **values,
        }
        await world.add(SESSION, **row)

    async def signature(at: int, of: str, name: str, project: str = "shared", **values: Any) -> None:
        row = {
            "session_id": of,
            "project_id": world.projects[project],
            "signatory_name": name,
            "signatory_role": "engineer",
            "signed_at": START + timedelta(hours=at),
            "content_hash": "aa11",
            "created_at": START + timedelta(hours=at, microseconds=3400),
            **values,
        }
        await world.add(SIGNATURE, **row)

    slots = [{"role": "a"}, {"role": "b", "required": False}, {"role": "c", "required": 0}, {"required": "yes"}]
    await session(
        FULL,
        3,
        document_ref="Abnahme – Süd.pdf",
        delivered_capability="simple_electronic",
        signatory_map=json.dumps(slots),
        status="partially_signed",
        expires_at=START + timedelta(days=30),
        metadata=json.dumps({"b": 1.5, "a": [None]}),
        created_by=world.people["ben"],
    )
    await session(BARE, 2, provider_capability="qualified_electronic")
    await session(FOREIGN, 1, "foreign")
    days = lambda n: today + timedelta(days=n)  # noqa: E731
    await signature(1, FULL, "Zoë", content_hash="old", cert_valid_until=days(5), cert_subject="CN=Zoë")
    await signature(2, FULL, "anna", content_hash="old", cert_valid_until=days(-3))
    await signature(3, FULL, "Zoë", cert_valid_until=days(400), consent_given=True, signer_ip="10.0.0.1")
    await signature(4, FULL, "Ben", status="declined", content_hash="old", notes="nein", cert_valid_until=days(1))
    await signature(5, FULL, "Carl", cert_valid_until=days(30), typed_name="Carl C", method="drawn")
    await signature(6, FOREIGN, "Far", "foreign", cert_valid_until=date(2020, 1, 1))


def size(wanted: int):  # noqa: ANN201
    return lambda body: len(body) == wanted


def names(*wanted: str):  # noqa: ANN201
    return lambda body: body["stale_signatories"] == list(wanted)


ONE = f"{LIST}{FULL}/"
STALE = f"{LIST}{FULL}/stale"

EMPTY = []

CASES = [
    Case(
        "sessions, newest first",
        SHARED,
        # Other case files open sessions in this project too.
        check=lambda body: (
            [row["id"] for row in body if row["id"] in (FULL, BARE)] == [FULL, BARE]
            and next((row["required_count"], row["signed_count"]) for row in body if row["id"] == FULL) == (2, 4)
        ),
    ),
    Case("sessions in a state", SHARED + "&status=partially_signed", check=size(1)),
    Case("sessions of an empty state", SHARED + "&status=", check=size(0)),
    Case("sessions by capability", SHARED + "&capability=qualified_electronic", check=size(1)),
    Case("sessions, German", SHARED, headers={"Accept-Language": "de"}),
    Case("sessions of a foreign project", LIST + "?project_id={foreign}", who="stranger", expect=404),
    Case("sessions, a role without the permission", SHARED, who="nobody", expect=403),
    Case("a session", ONE, check=lambda body: body["declined_count"] == 1),
    Case("a session with nothing signed", f"{LIST}{BARE}/", check=lambda body: body["signatures"] == []),
    Case("a session, no sign-in", ONE, who=None, expect=401),
    Case("a session, a role without the permission", ONE, who="nobody", expect=403),
    Case("a session of a foreign project", f"{LIST}{FOREIGN}/", who="stranger", expect=404),
    Case("a session, unknown", f"{LIST}{UNKNOWN}/", expect=404, by="python"),
    Case("a session, an id that is none", f"{LIST}nothing/", expect=400, by="python"),
    Case("stale signatures", STALE, check=names("Zoë", "anna")),
    Case("stale against another document", STALE + "?content_hash=old", check=names("Carl", "Zoë")),
    Case("stale against an empty value", STALE + "?content_hash=", check=names("Zoë", "anna")),
    Case("stale, a role without the permission", STALE, who="nobody", expect=403),
    Case("stale in a foreign project", f"{LIST}{FOREIGN}/stale", who="stranger", expect=404),
    Case("certificates that expire", CERTS, check=size(3)),
    Case("certificates expired only", CERTS + "&within_days=0", check=size(1)),
    Case("certificates, far ahead", CERTS + "&within_days=3650", check=size(4)),
    *(
        Case(f"certificates with {query}", f"{CERTS}&{query}", expect=422, by="python")
        for query in ("within_days=-1", "within_days=3651", "within_days=x")
    ),
    Case(
        "certificates of a foreign project",
        ROOT + "/expiring-certs?project_id={foreign}",
        who="stranger",
        expect=404,
    ),
    Case("certificates, a role without the permission", CERTS, who="nobody", expect=403),
]

META = ROOT + "/meta"
CERT, PAPER = f"{LIST}{FULL}/certificate", f"{LIST}{FULL}/manifest"
CASES += [
    Case("the vocabulary", META, check=lambda b: len(b["capabilities"]) == 4 and len(b["statuses"]) == 6),
    *(
        Case(
            f"the vocabulary, {name}",
            META + query,
            headers=headers,
            check=lambda b, w=word: b["statuses"][0]["label"] == w,
        )
        for name, query, headers, word in (
            ("German header", "", {"Accept-Language": "de-AT, en;q=0.5"}, "Entwurf"),
            ("asked in Russian", "?locale=ru", {"Accept-Language": "de"}, "Черновик"),
            ("asked with a region", "?locale=ES_mx", {}, "Borrador"),
            ("a language it has not", "?locale=fr", {"Accept-Language": "de"}, "Draft"),
            ("an empty language", "?locale=", {"Accept-Language": "es"}, "Borrador"),
            ("only the first tag counts", "", {"Accept-Language": "fr, de"}, "Draft"),
        )
    ),
    Case("a certificate", CERT, check=lambda b: len(b["signatures"]) == 5 and b["locked"] is False),
    Case("a certificate with nothing signed", f"{LIST}{BARE}/certificate", check=lambda b: b["signatures"] == []),
    Case("a certificate of a foreign project", f"{LIST}{FOREIGN}/certificate", who="stranger", expect=404),
    Case("a certificate, unknown", f"{LIST}{UNKNOWN}/certificate", expect=404, by="python"),
    Case("a certificate, a role without the permission", CERT, who="nobody", expect=403),
    Case("a manifest", PAPER, check=lambda b: b["provider_artifact"]["available"] is True),
    Case("a manifest with nothing signed", f"{LIST}{BARE}/manifest", check=lambda b: b["signatures"] == []),
    Case("a manifest of a foreign project", f"{LIST}{FOREIGN}/manifest", who="stranger", expect=404),
    Case("a manifest, unknown", f"{LIST}{UNKNOWN}/manifest", expect=404, by="python"),
    Case("a manifest, a role without the permission", PAPER, who="nobody", expect=403),
]

# Opening, changing and removing a session.

NEW = {"project_id": "{shared}", "document_ref": " Abnahme 7 ", "document_content_hash": "ff00"}
SLOTS = [{"name": " Ann ", "role": "a"}, {"name": "Ben", "role": "b", "required": False, "user_id": None}]
FULL_ONE = f"{LIST}{BARE}/"


def opened(what: str, body: dict[str, Any], expect: int = 201, **how: Any) -> Case:
    how.setdefault("leaves", {f"INSERT {SESSION}": 1, f"UPDATE {SESSION}": 1} if expect == 201 else {})
    return Case(f"a new session, {what}", LIST, method="POST", body=NEW | body, expect=expect, **how)


def altered(what: str, body: dict[str, Any], expect: int = 200, path: str = ONE, **how: Any) -> Case:
    # The state of the session is worked out again after the change and written by itself.
    how.setdefault("leaves", {f"UPDATE {SESSION}": 2} if expect == 200 else {})
    return Case(f"a session changed, {what}", path, method="PATCH", body=body, expect=expect, **how)


def removed(what: str, path: str, expect: int = 204, **how: Any) -> Case:
    how.setdefault("leaves", {f"DELETE {SESSION}": 1} if expect == 204 else {})
    how.setdefault("who", "manager")
    return Case(f"a session removed, {what}", path, method="DELETE", expect=expect, **how)


CASES += [
    opened("plain", {}),
    opened("with everybody", {"signatory_map": SLOTS, "metadata": {"a": 1}, "expires_at": "2099-01-01T10:00:00+02:00"}),
    opened("a draft", {"status": "draft", "provider_capability": "qualified_electronic"}),
    opened("already expired", {"expires_at": "2020-01-01T00:00:00Z"}),
    opened("two of a role", {"signatory_map": [SLOTS[0], SLOTS[0]]}, 422, by="python"),
    opened("a status that is derived", {"status": "fully_signed"}, 422, by="python"),
    opened("no document", {"document_ref": " "}, 422, by="python"),
    opened("by a viewer", {}, 403, who="viewer"),
    opened("by a stranger", {}, 404, who="stranger"),
    opened("sent twice", {}, again=201, leaves={f"INSERT {SESSION}": 2, f"UPDATE {SESSION}": 2}),
    altered("a new content", {"document_content_hash": "bb22"}),
    altered("back to the signed content", {"signatory_map": [{"name": "A", "role": "engineer"}]}),
    altered("metadata merged", {"metadata": {"b": 2, "c": "x"}}),
    altered("the expiry cleared", {"expires_at": None}),
    altered("expired", {"expires_at": "2020-01-01T00:00:00Z"}, path=FULL_ONE),
    altered("the same name", {"document_ref": "doc 2"}, path=FULL_ONE, leaves={f"UPDATE {SESSION}": 1}),
    altered("nothing sent", {}, path=FULL_ONE, leaves={f"UPDATE {SESSION}": 1}),
    altered("a null name", {"document_ref": None}, 500, by="python"),
    altered("unknown", {"document_ref": "x"}, 404, path=f"{LIST}{UNKNOWN}/"),
    altered("of a foreign project", {"document_ref": "x"}, 404, path=f"{LIST}{FOREIGN}/", who="stranger"),
    altered("by a viewer", {"document_ref": "x"}, 403, who="viewer"),
    altered("at once", {"document_ref": "together"}, path=FULL_ONE, together=3, leaves={f"UPDATE {SESSION}": 1}),
    removed("with its signatures", ONE, leaves={f"DELETE {SESSION}": 1, f"DELETE {SIGNATURE}": 5}),
    removed("twice", FULL_ONE, again=404),
    removed("at once", FULL_ONE, 0, together=3, statuses=(204, 404), leaves={f"DELETE {SESSION}": 1}),
    removed("unknown", f"{LIST}{UNKNOWN}/", 404),
    removed("of a foreign project", f"{LIST}{FOREIGN}/", 404, who="stranger"),
    removed("by a viewer", ONE, 403, who="viewer"),
]
