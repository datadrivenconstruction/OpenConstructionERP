# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Passkeys (WebAuthn) as a second factor, driven by a software authenticator over HTTP."""

from __future__ import annotations

import base64
import hashlib
import json
import os
from typing import Any

import cbor2
import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec

from tests.modules.oe_users_mfa.test_mfa import BASE, _add_user, _auth, _login, env  # noqa: F401

ORIGIN = "http://test"


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


class SoftAuthenticator:
    """A P-256 authenticator with ``none`` attestation, enough to exercise both ceremonies."""

    def __init__(self) -> None:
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
        self.count += 1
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
    opts = (await c.post(f"{BASE}/me/mfa/passkeys/options/", headers=_auth(tok))).json()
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


@pytest.mark.asyncio
async def test_removing_the_last_passkey_turns_mfa_off(env) -> None:  # noqa: F811
    from tests.modules.oe_users_mfa.test_mfa import PASSWORD

    await _add_user(env, "pk4@corp.example")
    key = SoftAuthenticator()
    await _register(env, "pk4@corp.example", key)
    tok = (await _passkey_login(env, "pk4@corp.example", key)).json()["access_token"]
    c = env["client"]
    pk_id = (await c.get(f"{BASE}/me/mfa/passkeys/", headers=_auth(tok))).json()["items"][0]["id"]
    bad = await c.post(f"{BASE}/me/mfa/passkeys/{pk_id}/delete/", json={"password": "nope"}, headers=_auth(tok))
    assert bad.status_code == 401
    ok = await c.post(f"{BASE}/me/mfa/passkeys/{pk_id}/delete/", json={"password": PASSWORD}, headers=_auth(tok))
    assert ok.status_code == 204
    assert "access_token" in (await _login(env, "pk4@corp.example")).json()
