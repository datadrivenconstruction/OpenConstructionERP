# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""One request asks the database once who is calling, and the next request asks again."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Annotated, Any, NamedTuple

import pytest
from fastapi import Depends, FastAPI
from httpx import ASGITransport, AsyncClient
from starlette.requests import Request

import app.dependencies as deps
from app.config import get_settings
from app.modules.users.service import create_access_token


class _Row(NamedTuple):
    user: Any
    sid: str
    revoked_at: datetime | None


class _Store:
    """Stands in for the database: one user, one session row, and a count of the checks."""

    def __init__(self) -> None:
        self.user = SimpleNamespace(
            id=uuid.uuid4(), email="a@example.com", role="editor", is_active=True, password_changed_at=None
        )
        self.revoked_at: datetime | None = None
        self.opened = 0

    def __call__(self) -> _Store:
        self.opened += 1
        return self

    async def __aenter__(self) -> _Store:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        return None

    async def get(self, _model: Any, key: uuid.UUID) -> Any:
        return self.user if key == self.user.id else None

    async def execute(self, stmt: Any) -> Any:
        asked_for_me = self.user.id in stmt.compile().params.values()
        row = _Row(self.user, "s1", self.revoked_at) if asked_for_me else None
        return SimpleNamespace(first=lambda: row)


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch) -> _Store:
    fake = _Store()
    monkeypatch.setattr(deps, "async_session_factory", fake)
    return fake


@pytest.fixture
def client() -> AsyncClient:
    app = FastAPI(dependencies=[Depends(deps.rls_request_context)])

    async def who(payload: deps.CurrentUserPayload) -> dict[str, Any]:
        return {"sub": payload["sub"], "role": payload["role"], "permissions": payload["permissions"]}

    async def optional(payload: deps.OptionalUserPayload) -> dict[str, Any]:
        return {"role": (payload or {}).get("role")}

    async def both(
        strict: deps.CurrentUserPayload,
        loose: Annotated[dict[str, Any] | None, Depends(deps.get_optional_user_payload)],
    ) -> dict[str, Any]:
        return {"strict": strict["role"], "loose": (loose or {}).get("role")}

    # response_model=None: the annotations are local names under postponed evaluation.
    app.add_api_route("/who", who, response_model=None)
    app.add_api_route("/optional", optional, response_model=None)
    app.add_api_route("/both", both, response_model=None)
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


def _bearer(store: _Store, *, role: str | None = None) -> dict[str, str]:
    claimed = SimpleNamespace(id=store.user.id, email=store.user.email, role=role or store.user.role)
    return {"Authorization": f"Bearer {create_access_token(claimed, get_settings(), sid='s1')}"}


async def test_one_request_opens_one_check_and_the_next_opens_its_own(store: _Store, client: AsyncClient) -> None:
    headers = _bearer(store)
    async with client:
        assert (await client.get("/who", headers=headers)).status_code == 200
        assert store.opened == 1
        assert (await client.get("/who", headers=headers)).status_code == 200
        assert store.opened == 2


async def test_the_role_comes_from_the_database_and_not_from_the_token(store: _Store, client: AsyncClient) -> None:
    from app.core.permissions import permission_registry

    store.user.role = "viewer"
    async with client:
        body = (await client.get("/who", headers=_bearer(store, role="admin"))).json()
        both = (await client.get("/both", headers=_bearer(store, role="admin"))).json()
    assert body["role"] == "viewer"
    assert body["permissions"] == permission_registry.get_role_permissions("viewer")
    # The optional payload keeps the raw claims, as it always has.
    assert both == {"strict": "viewer", "loose": "admin"}


@pytest.mark.parametrize(
    ("field", "value", "detail"),
    [
        ("is_active", False, "User not found or inactive"),
        (
            "password_changed_at",
            datetime.now(UTC) + timedelta(hours=1),
            "Token has been invalidated by a password change. Please log in again.",
        ),
        ("revoked_at", datetime.now(UTC), "This session has been signed out. Please log in again."),
    ],
)
async def test_a_change_between_two_requests_is_seen_by_the_second(
    store: _Store, client: AsyncClient, field: str, value: Any, detail: str
) -> None:
    headers = _bearer(store)
    async with client:
        assert (await client.get("/who", headers=headers)).status_code == 200
        setattr(store if field == "revoked_at" else store.user, field, value)
        refused = await client.get("/who", headers=headers)
        anonymous = await client.get("/optional", headers=headers)
    assert refused.status_code == 401
    assert refused.json()["detail"] == detail
    assert anonymous.json() == {"role": None}


async def test_one_callers_answer_never_serves_another(store: _Store, client: AsyncClient) -> None:
    stranger = SimpleNamespace(id=uuid.uuid4(), email="b@example.com", role="admin")
    other = {"Authorization": f"Bearer {create_access_token(stranger, get_settings(), sid='s1')}"}
    async with client:
        assert (await client.get("/who", headers=_bearer(store))).status_code == 200
        refused = await client.get("/who", headers=other)
    assert refused.status_code == 401
    assert refused.json()["detail"] == "User not found or inactive"


def test_an_answer_for_another_token_is_not_reused() -> None:
    known = deps._VerifiedCaller(token="first", role="admin")
    request = Request({"type": "http", "headers": [], deps._VERIFIED_CALLER_KEY: known})
    assert deps._verified_caller(request, "second") is None
    assert deps._verified_caller(request, "first") is known
