# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Second factor for password sign-in: enrol, verify, recovery, lockout, policy and SSO."""

from __future__ import annotations

import time
import uuid
from typing import Any

import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import async_sessionmaker

import app.config as app_config
import app.dependencies as deps
from app.core.rate_limiter import login_limiter
from app.modules.users import mfa
from app.modules.users.models import User, UserMfa
from app.modules.users.router import router as users_router
from app.modules.users.service import UserService, hash_password
from tests._pg import isolated_engine

ORIGINAL_GET_SETTINGS = app_config.get_settings
PASSWORD = "Passw0rd!x1"
BASE = "/api/v1/users"


@pytest_asyncio.fixture
async def env(monkeypatch: pytest.MonkeyPatch, tmp_path):
    async with isolated_engine() as engine:
        factory = async_sessionmaker(engine, expire_on_commit=False)
        monkeypatch.setattr(deps, "async_session_factory", factory)
        settings = ORIGINAL_GET_SETTINGS().model_copy(update={"sso_enforced_domains": "", "mfa_required_roles": ""})
        monkeypatch.setattr(app_config, "get_settings", lambda: settings)
        monkeypatch.setattr(mfa, "_policy_path", lambda data_dir=None: tmp_path / mfa.POLICY_FILENAME)
        monkeypatch.setattr(login_limiter, "is_allowed", lambda _ip: (True, 99))
        app = FastAPI()
        app.include_router(users_router, prefix=BASE)
        app.dependency_overrides[ORIGINAL_GET_SETTINGS] = lambda: settings
        client = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
        try:
            yield {"client": client, "factory": factory, "settings": settings}
        finally:
            await client.aclose()


async def _add_user(env: dict, email: str, role: str = "editor") -> uuid.UUID:
    async with env["factory"]() as s:
        u = User(email=email, hashed_password=hash_password(PASSWORD), full_name="Person", role=role)
        s.add(u)
        await s.commit()
        return u.id


async def _login(env: dict, email: str) -> Any:
    return await env["client"].post(f"{BASE}/auth/login/", json={"email": email, "password": PASSWORD})


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _code(secret: str, offset_steps: int = 0) -> str:
    return mfa.hotp(mfa._key(secret), mfa.totp_step() + offset_steps)


async def _enrol(env: dict, email: str) -> tuple[str, list[str]]:
    """Sign in with the password, turn TOTP on from the profile, return (secret, recovery codes)."""
    tokens = (await _login(env, email)).json()
    c = env["client"]
    setup = (
        await c.post(f"{BASE}/me/mfa/totp/setup/", json={"password": PASSWORD}, headers=_auth(tokens["access_token"]))
    ).json()
    # Enable with the previous step's code so the current one is still unused for the sign-in that follows.
    r = await c.post(
        f"{BASE}/me/mfa/totp/enable/",
        json={"code": _code(setup["secret"], -1)},
        headers=_auth(tokens["access_token"]),
    )
    assert r.status_code == 200, r.text
    return setup["secret"], r.json()["recovery_codes"]


# ── RFC 6238 Appendix B (SHA-1) ────────────────────────────────────────────


@pytest.mark.parametrize(
    ("at", "expected"),
    [
        (59, "94287082"),
        (1111111109, "07081804"),
        (1111111111, "14050471"),
        (1234567890, "89005924"),
        (2000000000, "69279037"),
        (20000000000, "65353130"),
    ],
)
def test_rfc6238_vectors(at: int, expected: str) -> None:
    assert mfa.hotp(b"12345678901234567890", at // 30, digits=8) == expected


def test_totp_refuses_replay_and_far_drift() -> None:
    secret = mfa.new_secret()
    now = time.time()
    step = mfa.totp_match(secret, mfa.hotp(mfa._key(secret), mfa.totp_step(now)), at=now)
    assert step == mfa.totp_step(now)
    assert mfa.totp_match(secret, mfa.hotp(mfa._key(secret), step), at=now, after_step=step) is None
    assert mfa.totp_match(secret, mfa.hotp(mfa._key(secret), step + 3), at=now) is None


# ── Flows ──────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_without_mfa_the_login_response_is_unchanged(env) -> None:
    await _add_user(env, "plain@corp.example")
    body = (await _login(env, "plain@corp.example")).json()
    assert set(body) == {"access_token", "refresh_token", "token_type", "expires_in"}


@pytest.mark.asyncio
async def test_enrol_then_password_alone_no_longer_signs_in(env) -> None:
    await _add_user(env, "a@corp.example")
    secret, codes = await _enrol(env, "a@corp.example")
    assert len(codes) == mfa.RECOVERY_CODE_COUNT

    r = await _login(env, "a@corp.example")
    assert r.status_code == 200
    body = r.json()
    assert "access_token" not in body
    assert body["mfa_required"] is True and body["step"] == "verify"

    # The challenge token is not an access token.
    assert (await env["client"].get(f"{BASE}/me/", headers=_auth(body["mfa_token"]))).status_code == 401

    code = _code(secret)
    ok = await env["client"].post(f"{BASE}/auth/mfa/verify/", json={"mfa_token": body["mfa_token"], "code": code})
    assert ok.status_code == 200, ok.text
    assert (await env["client"].get(f"{BASE}/me/", headers=_auth(ok.json()["access_token"]))).status_code == 200

    # The same code cannot be replayed with a fresh challenge.
    again = (await _login(env, "a@corp.example")).json()
    replay = await env["client"].post(f"{BASE}/auth/mfa/verify/", json={"mfa_token": again["mfa_token"], "code": code})
    assert replay.status_code == 401


@pytest.mark.asyncio
async def test_recovery_code_works_once(env) -> None:
    await _add_user(env, "r@corp.example")
    _secret, codes = await _enrol(env, "r@corp.example")
    c = env["client"]
    ch = (await _login(env, "r@corp.example")).json()
    assert "recovery" in ch["methods"]
    first = await c.post(f"{BASE}/auth/mfa/verify/", json={"mfa_token": ch["mfa_token"], "code": codes[0].upper()})
    assert first.status_code == 200, first.text
    ch2 = (await _login(env, "r@corp.example")).json()
    second = await c.post(f"{BASE}/auth/mfa/verify/", json={"mfa_token": ch2["mfa_token"], "code": codes[0]})
    assert second.status_code == 401
    status = (await c.get(f"{BASE}/me/mfa/", headers=_auth(first.json()["access_token"]))).json()
    assert status["recovery_codes_left"] == mfa.RECOVERY_CODE_COUNT - 1


@pytest.mark.asyncio
async def test_lockout_after_repeated_wrong_codes(env) -> None:
    await _add_user(env, "l@corp.example")
    secret, _codes = await _enrol(env, "l@corp.example")
    c = env["client"]
    ch = (await _login(env, "l@corp.example")).json()
    for _ in range(mfa.MAX_FAILED_ATTEMPTS):
        bad = await c.post(f"{BASE}/auth/mfa/verify/", json={"mfa_token": ch["mfa_token"], "code": "000000"})
        assert bad.status_code in (401, 429)
    # Locked: even the right code is refused, and so is a new password sign-in.
    right = await c.post(f"{BASE}/auth/mfa/verify/", json={"mfa_token": ch["mfa_token"], "code": _code(secret)})
    assert right.status_code == 429
    assert (await _login(env, "l@corp.example")).status_code == 429


@pytest.mark.asyncio
async def test_required_role_enrols_at_sign_in_and_others_do_not(env) -> None:
    await _add_user(env, "boss@corp.example", role="admin")
    await _add_user(env, "ed@corp.example", role="editor")
    mfa.save_required_roles(["admin"])
    c = env["client"]

    assert "access_token" in (await _login(env, "ed@corp.example")).json()

    ch = (await _login(env, "boss@corp.example")).json()
    assert ch["step"] == "enrol"
    # An enrol challenge cannot be used as a verify challenge.
    wrong = await c.post(f"{BASE}/auth/mfa/verify/", json={"mfa_token": ch["mfa_token"], "code": "123456"})
    assert wrong.status_code == 401
    setup = (await c.post(f"{BASE}/auth/mfa/enrol/start/", json={"mfa_token": ch["mfa_token"]})).json()
    done = await c.post(
        f"{BASE}/auth/mfa/enrol/complete/", json={"mfa_token": ch["mfa_token"], "code": _code(setup["secret"])}
    )
    assert done.status_code == 200, done.text
    assert done.json()["access_token"] and len(done.json()["recovery_codes"]) == mfa.RECOVERY_CODE_COUNT
    assert (await _login(env, "boss@corp.example")).json()["step"] == "verify"


@pytest.mark.asyncio
async def test_policy_is_admin_only(env) -> None:
    await _add_user(env, "ed2@corp.example", role="editor")
    tok = (await _login(env, "ed2@corp.example")).json()["access_token"]
    r = await env["client"].put(f"{BASE}/auth/mfa-policy/", json={"required_roles": []}, headers=_auth(tok))
    assert r.status_code == 403


@pytest.mark.asyncio
async def test_sso_enforced_domain_still_answers_sso_required_before_mfa(env) -> None:
    await _add_user(env, "s@sso.example")
    await _enrol(env, "s@sso.example")
    env["settings"].sso_enforced_domains = "sso.example"
    r = await _login(env, "s@sso.example")
    assert r.status_code == 403 and r.json()["detail"]["code"] == "auth.sso_required"


@pytest.mark.asyncio
async def test_sso_sign_in_is_not_challenged(env) -> None:
    """The identity provider owns the second factor for SSO; a local TOTP must not block it."""
    uid = await _add_user(env, "o@corp.example", role="admin")
    mfa.save_required_roles(["admin"])
    async with env["factory"]() as s:
        u = await s.get(User, uid)
        u.oidc_sub, u.oidc_issuer = "sub-1", "https://idp.example"
        s.add(UserMfa(user_id=uid, totp_enabled=True, totp_secret="x", recovery_code_hashes=[]))
        await s.commit()
    async with env["factory"]() as s:
        tokens = await UserService(s, env["settings"]).oidc_login(
            oidc_sub="sub-1", oidc_issuer="https://idp.example", email="o@corp.example", full_name="O"
        )
        await s.commit()
    assert tokens.access_token


@pytest.mark.asyncio
async def test_password_change_voids_a_pending_challenge(env) -> None:
    uid = await _add_user(env, "p@corp.example")
    secret, _codes = await _enrol(env, "p@corp.example")
    ch = (await _login(env, "p@corp.example")).json()
    async with env["factory"]() as s:
        u = await s.get(User, uid)
        u.hashed_password = hash_password("An0ther!pass")
        await s.commit()
    r = await env["client"].post(f"{BASE}/auth/mfa/verify/", json={"mfa_token": ch["mfa_token"], "code": _code(secret)})
    assert r.status_code == 401
