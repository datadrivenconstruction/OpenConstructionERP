"""What a case file works with: the people of the test world, a case, a named difference."""

from __future__ import annotations

import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import asyncpg

#: Every person a case can act as, with role and account state.
PEOPLE: dict[str, dict[str, Any]] = {
    "ann": {"role": "editor"},
    "ben": {"role": "editor"},
    "viewer": {"role": "viewer"},
    "manager": {"role": "manager"},
    "admin": {"role": "admin"},
    "inactive": {"role": "editor", "is_active": False},
    "moved_on": {"role": "editor", "password_changed_at": timedelta(minutes=5)},
    "shut_out": {"role": "editor"},
}


@dataclass
class World:
    """The seeded database, shared by all case files."""

    db: asyncpg.Connection
    #: How many rows a case file should seed where volume matters.
    scale: int
    people: dict[str, str] = field(default_factory=lambda: {name: str(uuid.uuid4()) for name in PEOPLE})

    async def add(self, table: str, **values: Any) -> str:
        """Insert one row and return its id. Columns with a database default can be left out."""
        now = datetime.now(UTC)
        row = {"id": str(uuid.uuid4()), "created_at": now, "updated_at": now, **values}
        columns = ", ".join(f'"{name}"' for name in row)
        marks = ", ".join(f"${i}" for i in range(1, len(row) + 1))
        await self.db.execute(f"INSERT INTO {table} ({columns}) VALUES ({marks})", *row.values())
        return str(row["id"])


@dataclass(frozen=True)
class Intended:
    """A difference that is meant to be there. The run fails when it is no longer found."""

    name: str
    reason: str


@dataclass(frozen=True)
class Case:
    """One request, sent to Python and to Rust."""

    name: str
    path: str
    who: str | None = "ann"
    expect: int = 200
    #: Which side has to have answered on the Rust address: "rust", or "python" when it forwards.
    by: str = "rust"
    headers: dict[str, str] = field(default_factory=dict)
    method: str = "GET"
    #: Claims to change in the token, or a function from the good token to the one sent.
    claims: dict[str, Any] = field(default_factory=dict)
    token: Callable[[str], str] | None = None
    #: Runs before the two requests, for example to change a row behind Python's back.
    before: Callable[[World], Awaitable[None]] | None = None
    intended: Intended | None = None
    #: Checks the JSON body, so that two servers that are wrong together do not pass.
    check: Callable[[Any], bool] | None = None


def standard_cases(path: str) -> list[Case]:
    """Sign-in, language and transport, the same for every ported route."""
    now = int(time.time())

    def tampered(token: str) -> str:
        head, body, signature = token.split(".")
        return f"{head}.{body}.{'A' if signature[0] != 'A' else 'B'}{signature[1:]}"

    def case(name: str, **how: Any) -> Case:
        return Case(name=name, path=path, **how)

    return [
        case("no token", who=None, expect=401),
        case("other scheme", who=None, expect=401, headers={"Authorization": "Basic YTpi"}),
        case("token that is no token", who=None, expect=401, by="python", headers={"Authorization": "Bearer x"}),
        case("empty bearer", who=None, expect=401, by="python", headers={"Authorization": "Bearer"}),
        case("broken signature", expect=401, token=tampered),
        case("cut token", expect=401, by="python", token=lambda token: token.rsplit(".", 1)[0]),
        case("expired token", expect=401, claims={"iat": now - 7200, "exp": now - 3600}),
        case("expired token, German", expect=401, claims={"exp": now - 3600}, headers={"Accept-Language": "de"}),
        case("token of the future", expect=401, by="python", claims={"iat": now + 3600}),
        case("refresh token", expect=401, claims={"type": "refresh"}),
        case("role claimed in the token", who="viewer", expect=0, claims={"role": "admin", "permissions": ["*"]}),
        case("subject that is no id", expect=0, by="python", claims={"sub": "user-1"}),
        case("token of a module page", expect=403, by="python", claims={"oe_mod": "elsewhere"}),
        case("refresh token, module switched off", who="shut_out", expect=0, by="python", claims={"type": "refresh"}),
        case("unknown user", expect=401, claims={"sub": str(uuid.uuid4())}),
        case("inactive user", who="inactive", expect=401),
        case("password changed since", who="moved_on", expect=401, claims={"iat": now - 3000}),
        case("password changed before", who="moved_on", expect=0),
        case("signed-out session", expect=401, claims={"sid": "signed-out"}),
        case("live session", expect=0, claims={"sid": "live"}),
        case("session not on file", expect=0, claims={"sid": "never-seen"}),
        case("session of someone else", who="ben", expect=0, claims={"sid": "signed-out"}),
        case("previous signing key", expect=0, token=lambda _: "previous"),
        case("unknown signing key", expect=401, by="python", token=lambda _: "unknown"),
        case("token without a type", expect=0, claims={"type": None}),
        case("German", expect=0, headers={"Accept-Language": "de-AT, en;q=0.5"}),
        case("Traditional Chinese", expect=0, headers={"Accept-Language": "zh-TW, ja;q=0.3"}),
        case("own request id", expect=0, headers={"X-Request-ID": "compare_1"}),
        case("bad request id", expect=0, headers={"X-Request-ID": "not valid!"}),
        case("over https", expect=0, headers={"X-Forwarded-Proto": "https"}),
        case("compressed", expect=0, headers={"Accept-Encoding": "gzip, br"}),
        case("module switched off", who="shut_out", expect=0, by="python"),
        case("API key", who=None, expect=401, by="python", headers={"X-API-Key": "oe_no_such_key"}),
        case("cross-origin", expect=0, by="python", headers={"Origin": "null"}),
        case("HEAD", expect=0, by="python", method="HEAD"),
        case("OPTIONS", expect=0, by="python", method="OPTIONS"),
    ]
