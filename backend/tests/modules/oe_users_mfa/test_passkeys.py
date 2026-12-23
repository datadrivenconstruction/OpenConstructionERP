# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Passkeys (WebAuthn) as a second factor, driven by a software authenticator over HTTP."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import sys
import time
import uuid
from datetime import UTC, datetime
from typing import Any

import cbor2
import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from sqlalchemy import select

from app.core.crypto import encrypt_secret
from app.modules.users import mfa
from app.modules.users.models import User, UserWebAuthnCredential
from app.modules.users.service import hash_password
from tests.modules.oe_users_mfa.test_mfa import (  # noqa: F401
    BASE,
    PASSWORD,
    _add_user,
    _auth,
    _code,
    _enrol,
    _login,
    env,
)

ORIGIN = "http://test"


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


class SoftAuthenticator:
    """A P-256 authenticator with ``none`` attestation, enough to exercise both ceremonies."""

    def __init__(self, *, synced: bool = False) -> None:
        self.synced = synced  # synced passkeys always report a zero counter
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.cred_id = os.urandom(16)
        self.count = 0

    def _cose(self) -> bytes:
        n = self.key.public_key().public_numbers()
        return cbor2.dumps({1: 2, 3: -7, -1: 1, -2: n.x.to_bytes(32, "big"), -3: n.y.to_bytes(32, "big")})

    def create(self, options: dict[str, Any], origin: str = ORIGIN) -> dict[str, Any]:
        cdj = json.dumps({"type": "webauthn.create", "challenge": options["challenge"], "origin": origin}).encode()
        auth = (
            hashlib.sha256(options["rp"]["id"].encode()).digest()
            + bytes([0x45])
            + (0).to_bytes(4, "big")
            + bytes(16)
            + len(self.cred_id).to_bytes(2, "big")
            + self.cred_id
            + self._cose()
        )
        att = cbor2.dumps({"fmt": "none", "attStmt": {}, "authData": auth})
        cid = _b64(self.cred_id)
        return {
            "id": cid,
            "rawId": cid,
            "type": "public-key",
            "response": {"clientDataJSON": _b64(cdj), "attestationObject": _b64(att), "transports": ["internal"]},
        }

    def get(self, options: dict[str, Any], origin: str = ORIGIN) -> dict[str, Any]:
        self.count += 0 if self.synced else 1
        cdj = json.dumps({"type": "webauthn.get", "challenge": options["challenge"], "origin": origin}).encode()
        auth = hashlib.sha256(options["rpId"].encode()).digest() + bytes([0x05]) + self.count.to_bytes(4, "big")
        sig = self.key.sign(auth + hashlib.sha256(cdj).digest(), ec.ECDSA(hashes.SHA256()))
        cid = _b64(self.cred_id)
        return {
            "id": cid,
            "rawId": cid,
            "type": "public-key",
            "response": {"clientDataJSON": _b64(cdj), "authenticatorData": _b64(auth), "signature": _b64(sig)},
        }


async def _register(env: dict, email: str, key: SoftAuthenticator) -> tuple[str, list[str]]:
    c = env["client"]
    c.headers["Origin"] = ORIGIN
    tok = (await _login(env, email)).json()["access_token"]
    opts = (await c.post(f"{BASE}/me/mfa/passkeys/options/", json={"password": PASSWORD}, headers=_auth(tok))).json()
    r = await c.post(
        f"{BASE}/me/mfa/passkeys/",
        json={"state": opts["state"], "credential": key.create(opts["options"]), "name": "Laptop"},
        headers=_auth(tok),
    )
    assert r.status_code == 200, r.text
    return tok, r.json()["recovery_codes"]


async def _passkey_login(env: dict, email: str, key: SoftAuthenticator, origin: str = ORIGIN) -> Any:
    c = env["client"]
    ch = (await _login(env, email)).json()
    assert ch["mfa_required"] and "webauthn" in ch["methods"], ch
    opts = (await c.post(f"{BASE}/auth/mfa/webauthn/options/", json={"mfa_token": ch["mfa_token"]})).json()
    return await c.post(
        f"{BASE}/auth/mfa/webauthn/verify/",
        json={"mfa_token": ch["mfa_token"], "state": opts["state"], "credential": key.get(opts["options"], origin)},
    )


@pytest.mark.asyncio
async def test_register_then_sign_in_with_the_passkey(env) -> None:  # noqa: F811
    await _add_user(env, "pk@corp.example")
    key = SoftAuthenticator()
    _tok, codes = await _register(env, "pk@corp.example", key)
    assert len(codes) == 10  # first factor on the account

    r = await _passkey_login(env, "pk@corp.example", key)
    assert r.status_code == 200, r.text
    me = await env["client"].get(f"{BASE}/me/mfa/", headers=_auth(r.json()["access_token"]))
    assert me.json()["passkeys"] == 1 and me.json()["totp_enabled"] is False


@pytest.mark.asyncio
async def test_wrong_origin_and_cloned_counter_are_refused(env) -> None:  # noqa: F811
    await _add_user(env, "pk2@corp.example")
    key = SoftAuthenticator()
    await _register(env, "pk2@corp.example", key)

    assert (await _passkey_login(env, "pk2@corp.example", key, origin="https://evil.example")).status_code == 401
    assert (await _passkey_login(env, "pk2@corp.example", key)).status_code == 200
    key.count = 0  # a cloned authenticator replays an old counter
    assert (await _passkey_login(env, "pk2@corp.example", key)).status_code == 401


@pytest.mark.asyncio
async def test_another_keys_assertion_is_refused(env) -> None:  # noqa: F811
    await _add_user(env, "pk3@corp.example")
    key = SoftAuthenticator()
    await _register(env, "pk3@corp.example", key)
    stranger = SoftAuthenticator()
    stranger.cred_id = key.cred_id  # right id, wrong private key
    assert (await _passkey_login(env, "pk3@corp.example", stranger)).status_code == 401


async def _step_up(env: dict, tok: str, key: SoftAuthenticator) -> dict[str, Any]:
    """Password plus an assertion from an existing passkey."""
    opts = (await env["client"].post(f"{BASE}/me/mfa/step-up/options/", headers=_auth(tok))).json()
    return {"password": PASSWORD, "passkey": {"state": opts["state"], "credential": key.get(opts["options"])}}


async def _passkey_ids(env: dict, tok: str) -> list[str]:
    r = await env["client"].get(f"{BASE}/me/mfa/passkeys/", headers=_auth(tok))
    return [p["id"] for p in r.json()["items"]]


async def _add_passkey(env: dict, tok: str, proof: dict[str, Any], key: SoftAuthenticator) -> Any:
    c = env["client"]
    c.headers["Origin"] = ORIGIN
    opts = await c.post(f"{BASE}/me/mfa/passkeys/options/", json=proof, headers=_auth(tok))
    if opts.status_code != 200:
        return opts
    body = {"state": opts.json()["state"], "credential": key.create(opts.json()["options"]), "name": "Key"}
    return await c.post(f"{BASE}/me/mfa/passkeys/", json=body, headers=_auth(tok))


def _refused(r: Any) -> None:
    # 403: the web client treats a 401 here as an ended session.
    assert r.status_code == 403, r.text
    assert r.json()["detail"]["code"] == "auth.step_up_failed"


@pytest.mark.asyncio
async def test_removing_the_last_passkey_turns_mfa_off(env) -> None:  # noqa: F811
    await _add_user(env, "pk4@corp.example")
    key = SoftAuthenticator()
    tok, _codes = await _register(env, "pk4@corp.example", key)
    [pk_id] = await _passkey_ids(env, tok)
    url = f"{BASE}/me/mfa/passkeys/{pk_id}/delete/"
    c = env["client"]
    _refused(await c.post(url, json={**await _step_up(env, tok, key), "password": "nope"}, headers=_auth(tok)))
    ok = await c.post(url, json=await _step_up(env, tok, key), headers=_auth(tok))
    assert ok.status_code == 204, ok.text
    assert "access_token" in (await _login(env, "pk4@corp.example")).json()


@pytest.mark.asyncio
async def test_first_factor_needs_the_password(env) -> None:  # noqa: F811
    await _add_user(env, "first@corp.example")
    tok = (await _login(env, "first@corp.example")).json()["access_token"]
    for path in ("passkeys/options/", "totp/setup/"):
        _refused(await env["client"].post(f"{BASE}/me/mfa/{path}", json={"password": "nope"}, headers=_auth(tok)))


@pytest.mark.asyncio
async def test_totp_account_adds_a_passkey_only_with_a_code(env) -> None:  # noqa: F811
    await _add_user(env, "st1@corp.example")
    tok = (await _login(env, "st1@corp.example")).json()["access_token"]
    secret, codes = await _enrol(env, "st1@corp.example")
    _refused(await _add_passkey(env, tok, {"password": PASSWORD}, SoftAuthenticator()))
    _refused(await _add_passkey(env, tok, {"password": PASSWORD, "code": "000000"}, SoftAuthenticator()))
    assert await _passkey_ids(env, tok) == []

    ok = await _add_passkey(env, tok, {"password": PASSWORD, "code": _code(secret)}, SoftAuthenticator())
    assert ok.status_code == 200, ok.text
    assert ok.json()["recovery_codes"] == []
    ch = (await _login(env, "st1@corp.example")).json()
    r = await env["client"].post(f"{BASE}/auth/mfa/verify/", json={"mfa_token": ch["mfa_token"], "code": codes[0]})
    assert r.status_code == 200, "recovery codes survive a second factor"


@pytest.mark.asyncio
async def test_passkey_account_adds_totp_only_with_the_passkey(env) -> None:  # noqa: F811
    await _add_user(env, "st2@corp.example")
    key = SoftAuthenticator()
    tok, codes = await _register(env, "st2@corp.example", key)
    c = env["client"]
    _refused(await c.post(f"{BASE}/me/mfa/totp/setup/", json={"password": PASSWORD}, headers=_auth(tok)))

    proof = await _step_up(env, tok, key)
    setup = await c.post(f"{BASE}/me/mfa/totp/setup/", json=proof, headers=_auth(tok))
    assert setup.status_code == 200, setup.text
    code = _code(setup.json()["secret"], -1)
    on = await c.post(f"{BASE}/me/mfa/totp/enable/", json={"code": code}, headers=_auth(tok))
    assert on.status_code == 200 and on.json()["recovery_codes"] == []

    # The authenticator comes off with a recovery code from before it was added; the passkey stays.
    url = f"{BASE}/me/mfa/totp/disable/"
    _refused(await c.post(url, json={"password": PASSWORD}, headers=_auth(tok)))
    off = await c.post(url, json={"password": PASSWORD, "code": codes[0]}, headers=_auth(tok))
    assert off.status_code == 204, off.text
    assert (await _login(env, "st2@corp.example")).json()["methods"] == ["webauthn", "recovery"]


@pytest.mark.asyncio
async def test_removing_a_passkey_needs_a_factor_and_a_recovery_code_covers_a_lost_key(env) -> None:  # noqa: F811
    await _add_user(env, "st3@corp.example")
    _tok, codes = await _register(env, "st3@corp.example", SoftAuthenticator())
    c = env["client"]
    ch = (await _login(env, "st3@corp.example")).json()
    r = await c.post(f"{BASE}/auth/mfa/verify/", json={"mfa_token": ch["mfa_token"], "code": codes[0]})
    tok = r.json()["access_token"]
    [pk_id] = await _passkey_ids(env, tok)
    url = f"{BASE}/me/mfa/passkeys/{pk_id}/delete/"
    _refused(await c.post(url, json={"password": PASSWORD}, headers=_auth(tok)))
    assert await _passkey_ids(env, tok) == [pk_id]
    # A used recovery code is no proof; an unused one is.
    _refused(await c.post(url, json={"password": PASSWORD, "code": codes[0]}, headers=_auth(tok)))
    ok = await c.post(url, json={"password": PASSWORD, "code": codes[1]}, headers=_auth(tok))
    assert ok.status_code == 204, ok.text
    again = await _add_passkey(env, tok, {"password": PASSWORD}, SoftAuthenticator())
    assert again.status_code == 200 and len(again.json()["recovery_codes"]) == 10


@pytest.mark.asyncio
async def test_a_start_without_a_factor_cannot_finish_after_one_exists(env) -> None:  # noqa: F811
    await _add_user(env, "st4@corp.example", role="admin")
    c = env["client"]
    c.headers["Origin"] = ORIGIN
    tok = (await _login(env, "st4@corp.example")).json()["access_token"]
    mfa.save_required_roles(["admin"])
    enrol = {"mfa_token": (await _login(env, "st4@corp.example")).json()["mfa_token"]}
    early = (await c.post(f"{BASE}/me/mfa/passkeys/options/", json={"password": PASSWORD}, headers=_auth(tok))).json()
    setup = (await c.post(f"{BASE}/me/mfa/totp/setup/", json={"password": PASSWORD}, headers=_auth(tok))).json()

    assert (await _add_passkey(env, tok, {"password": PASSWORD}, SoftAuthenticator())).status_code == 200

    body = {"state": early["state"], "credential": SoftAuthenticator().create(early["options"])}
    _refused(await c.post(f"{BASE}/me/mfa/passkeys/", json=body, headers=_auth(tok)))
    code = {"code": _code(setup["secret"])}
    assert (await c.post(f"{BASE}/me/mfa/totp/enable/", json=code, headers=_auth(tok))).status_code == 409
    assert (await c.post(f"{BASE}/auth/mfa/enrol/start/", json=enrol)).status_code == 401
    assert (await c.post(f"{BASE}/auth/mfa/enrol/complete/", json={**enrol, **code})).status_code == 401


@pytest.mark.asyncio
async def test_a_sign_in_challenge_is_accepted_once(env) -> None:  # noqa: F811
    await _add_user(env, "once@corp.example")
    key = SoftAuthenticator(synced=True)
    await _register(env, "once@corp.example", key)
    c = env["client"]

    async def request() -> dict[str, Any]:
        token = (await _login(env, "once@corp.example")).json()["mfa_token"]
        opts = (await c.post(f"{BASE}/auth/mfa/webauthn/options/", json={"mfa_token": token})).json()
        return {"mfa_token": token, "state": opts["state"], "credential": key.get(opts["options"])}

    url = f"{BASE}/auth/mfa/webauthn/verify/"
    body = await request()
    first = await c.post(url, json=body)
    assert first.status_code == 200, first.text
    replay = await c.post(url, json=body)
    assert replay.status_code == 400 and replay.json()["detail"]["code"] == "auth.passkey_state_invalid"

    # Separate database sessions, as separate workers have.
    body = await request()
    results = await asyncio.gather(*(c.post(url, json=body) for _ in range(5)))
    assert sorted(r.status_code for r in results) == [200, 400, 400, 400, 400]


@pytest.mark.asyncio
async def test_a_failed_answer_uses_up_the_challenge(env) -> None:  # noqa: F811
    await _add_user(env, "fail@corp.example")
    key = SoftAuthenticator(synced=True)
    await _register(env, "fail@corp.example", key)
    c = env["client"]
    token = (await _login(env, "fail@corp.example")).json()["mfa_token"]
    opts = (await c.post(f"{BASE}/auth/mfa/webauthn/options/", json={"mfa_token": token})).json()
    url = f"{BASE}/auth/mfa/webauthn/verify/"
    body = {"mfa_token": token, "state": opts["state"]}
    bad = await c.post(url, json={**body, "credential": key.get(opts["options"], "https://evil.example")})
    assert bad.status_code == 401
    assert (await c.post(url, json={**body, "credential": key.get(opts["options"])})).status_code == 400


@pytest.mark.asyncio
async def test_step_up_and_registration_challenges_are_accepted_once(env) -> None:  # noqa: F811
    await _add_user(env, "su@corp.example")
    key = SoftAuthenticator(synced=True)
    tok, _codes = await _register(env, "su@corp.example", key)
    c = env["client"]
    proof = await _step_up(env, tok, key)
    opts = (await c.post(f"{BASE}/me/mfa/passkeys/options/", json=proof, headers=_auth(tok))).json()
    replay = await c.post(f"{BASE}/me/mfa/passkeys/options/", json=proof, headers=_auth(tok))
    assert replay.status_code == 400

    for expected in (200, 400):
        body = {"state": opts["state"], "credential": SoftAuthenticator().create(opts["options"])}
        r = await c.post(f"{BASE}/me/mfa/passkeys/", json=body, headers=_auth(tok))
        assert r.status_code == expected, r.text
    assert len(await _passkey_ids(env, tok)) == 2


@pytest.mark.asyncio
async def test_a_sign_in_assertion_does_not_confirm_a_factor_change(env) -> None:  # noqa: F811
    uid = await _add_user(env, "purpose@corp.example")
    key = SoftAuthenticator()
    tok, _codes = await _register(env, "purpose@corp.example", key)
    c = env["client"]
    token = (await _login(env, "purpose@corp.example")).json()["mfa_token"]
    opts = (await c.post(f"{BASE}/auth/mfa/webauthn/options/", json={"mfa_token": token})).json()
    proof = {"password": PASSWORD, "passkey": {"state": opts["state"], "credential": key.get(opts["options"])}}
    assert (await _add_passkey(env, tok, proof, SoftAuthenticator())).status_code == 400

    # A password change voids challenges handed out before it.
    proof = {**await _step_up(env, tok, key), "password": "An0ther!pass"}
    async with env["factory"]() as s:
        (await s.get(User, uid)).hashed_password = hash_password("An0ther!pass")
        await s.commit()
    assert (await _add_passkey(env, tok, proof, SoftAuthenticator())).status_code == 400


@pytest.mark.asyncio
async def test_recovery_codes_are_renewed_with_the_passkey(env) -> None:  # noqa: F811
    await _add_user(env, "renew@corp.example")
    key = SoftAuthenticator()
    tok, codes = await _register(env, "renew@corp.example", key)
    c = env["client"]
    url = f"{BASE}/me/mfa/recovery-codes/"
    _refused(await c.post(url, json={"password": PASSWORD}, headers=_auth(tok)))
    _refused(await c.post(url, json={"password": PASSWORD, "code": codes[0]}, headers=_auth(tok)))
    r = await c.post(url, json=await _step_up(env, tok, key), headers=_auth(tok))
    assert r.status_code == 200 and not set(r.json()["recovery_codes"]) & set(codes)


@pytest.mark.asyncio
async def test_expired_challenges_are_purged(env) -> None:  # noqa: F811
    from app.modules.users.models import UserWebAuthnChallenge

    await _add_user(env, "purge@corp.example")
    async with env["factory"]() as s:
        s.add(UserWebAuthnChallenge(token_id="old", expires_at=datetime(2020, 1, 1, tzinfo=UTC)))
        await s.commit()
    await _register(env, "purge@corp.example", SoftAuthenticator())
    async with env["factory"]() as s:
        left = (await s.execute(select(UserWebAuthnChallenge.token_id))).scalars().all()
    assert len(left) == 1 and "old" not in left


def _without_the_library(monkeypatch: pytest.MonkeyPatch) -> None:
    """As in an install that lacks ``webauthn``: a fresh import of our module, the library not importable."""
    import app.modules.users as users_pkg

    monkeypatch.delitem(sys.modules, "app.modules.users.webauthn", raising=False)
    monkeypatch.delattr(users_pkg, "webauthn", raising=False)
    monkeypatch.setitem(sys.modules, "webauthn", None)


@pytest.mark.asyncio
async def test_sign_in_without_a_passkey_does_not_need_the_library(env, monkeypatch) -> None:  # noqa: F811
    await _add_user(env, "nolib@corp.example")
    _without_the_library(monkeypatch)
    r = await _login(env, "nolib@corp.example")
    assert r.status_code == 200 and "access_token" in r.json(), r.text

    secret, _codes = await _enrol(env, "nolib@corp.example")
    ch = (await _login(env, "nolib@corp.example")).json()
    assert ch["methods"] == ["totp", "recovery"]
    r = await env["client"].post(f"{BASE}/auth/mfa/verify/", json={"mfa_token": ch["mfa_token"], "code": _code(secret)})
    assert r.status_code == 200, r.text


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["bare", "expired", "other_password"])
async def test_an_authenticator_setup_must_be_recent_and_password_started(env, kind) -> None:  # noqa: F811
    uid = await _add_user(env, "pend@corp.example")
    tok = (await _login(env, "pend@corp.example")).json()["access_token"]
    secret = mfa.new_secret()
    async with env["factory"]() as s:
        tag = mfa.password_tag(await s.get(User, uid))
        stored = {
            "bare": secret,
            "expired": f"{int(time.time()) - 1}:{tag}:{secret}",
            "other_password": f"{int(time.time()) + 600}:{'0' * 16}:{secret}",
        }[kind]
        (await mfa.get_or_create_mfa(s, uid)).totp_pending_secret = encrypt_secret(stored)
        await s.commit()
    r = await env["client"].post(f"{BASE}/me/mfa/totp/enable/", json={"code": _code(secret)}, headers=_auth(tok))
    assert r.status_code == 409, r.text
    assert r.json()["detail"]["code"] == "auth.mfa_setup_not_started"


@pytest.mark.asyncio
async def test_password_guesses_are_limited_per_account_without_blocking_sign_in(env) -> None:  # noqa: F811
    await _add_user(env, "guess@corp.example")
    tok = (await _login(env, "guess@corp.example")).json()["access_token"]
    url = f"{BASE}/me/mfa/totp/setup/"
    for _ in range(10):
        _refused(await env["client"].post(url, json={"password": "nope"}, headers=_auth(tok)))
    r = await env["client"].post(url, json={"password": PASSWORD}, headers=_auth(tok))
    assert r.status_code == 429 and int(r.headers["Retry-After"]) > 0
    assert "access_token" in (await _login(env, "guess@corp.example")).json()


@pytest.mark.asyncio
async def test_admin_reset_waits_for_a_registration_in_progress(env) -> None:  # noqa: F811
    await _add_user(env, "boss@corp.example", role="admin")
    uid = await _add_user(env, "reset@corp.example")
    admin = _auth((await _login(env, "boss@corp.example")).json()["access_token"])
    c = env["client"]
    async with env["factory"]() as s:
        await mfa.lock_mfa(s, uid)
        await s.commit()
        await mfa.lock_mfa(s, uid)
        s.add(UserWebAuthnCredential(user_id=uid, credential_id="late", public_key="x", name="Late"))
        await s.flush()
        reset = asyncio.create_task(c.post(f"{BASE}/{uid}/mfa/reset/", headers=admin))
        await asyncio.wait({reset}, timeout=1.5)
        assert not reset.done()
        await s.commit()
    assert (await reset).status_code == 204
    async with env["factory"]() as s:
        left = await s.execute(select(UserWebAuthnCredential).where(UserWebAuthnCredential.user_id == uid))
        assert left.scalars().all() == []
    assert (await c.post(f"{BASE}/{uuid.uuid4()}/mfa/reset/", headers=admin)).status_code == 404
