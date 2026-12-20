"""​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠OIDC single sign-on: discovery, ID token verification, role mapping, login rules.

Discovery and JWKS are served from memory with a locally generated RSA key, so
the tests exercise real signature checks without a network or an identity provider.
"""

from __future__ import annotations

import json
import time
import uuid

import jwt
import pytest
import pytest_asyncio
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import HTTPException

from app.modules.users import oidc

ISSUER = "https://login.microsoftonline.com/tenant-id/v2.0"
CLIENT_ID = "client-123"
DISCOVERY = {
    "issuer": ISSUER,
    "authorization_endpoint": "https://login.microsoftonline.com/tenant-id/oauth2/v2.0/authorize",
    "token_endpoint": "https://login.microsoftonline.com/tenant-id/oauth2/v2.0/token",
    "jwks_uri": "https://login.microsoftonline.com/tenant-id/discovery/v2.0/keys",
}


def _key_pair(kid: str):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    public_jwk = jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key(), as_dict=True)
    public_jwk.update({"kid": kid, "use": "sig", "alg": "RS256"})
    return pem, public_jwk


PEM, PUBLIC_JWK = _key_pair("k1")


def _token(pem: bytes = PEM, kid: str = "k1", **overrides) -> str:
    claims = {
        "iss": ISSUER,
        "aud": CLIENT_ID,
        "sub": "entra-sub-1",
        "exp": int(time.time()) + 300,
        "iat": int(time.time()),
        "nonce": "n-1",
        "email": "anna@example.com",
        "groups": ["11111111-2222-3333-4444-555555555555"],
        "roles": ["Estimator"],
    }
    claims.update(overrides)
    return jwt.encode(claims, pem, algorithm="RS256", headers={"kid": kid})


@pytest.fixture
def provider(monkeypatch):
    """Serve discovery and JWKS from memory; return the mutable key list."""
    oidc.clear_caches()
    keys = [PUBLIC_JWK]

    async def fake_get_json(url: str):
        if url == f"{ISSUER}/.well-known/openid-configuration":
            return DISCOVERY
        if url == DISCOVERY["jwks_uri"]:
            return {"keys": list(keys)}
        raise AssertionError(url)

    monkeypatch.setattr(oidc, "_get_json", fake_get_json)
    yield keys
    oidc.clear_caches()


async def _verify(token: str, nonce: str = "n-1"):
    disc = await oidc.get_discovery(ISSUER)
    return await oidc.verify_id_token(token, discovery=disc, client_id=CLIENT_ID, nonce=nonce)


@pytest.mark.asyncio
async def test_discovery_supplies_provider_endpoints(provider):
    disc = await oidc.get_discovery(ISSUER + "/")
    assert disc["authorization_endpoint"].endswith("/oauth2/v2.0/authorize")


@pytest.mark.asyncio
async def test_valid_id_token_is_accepted(provider):
    claims = await _verify(_token())
    assert claims["sub"] == "entra-sub-1"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "overrides",
    [
        {"iss": "https://evil.example.com"},
        {"aud": "another-client"},
        {"exp": int(time.time()) - 600},
        {"nonce": "replayed"},
    ],
)
async def test_bad_claims_are_rejected(provider, overrides):
    with pytest.raises(HTTPException) as exc:
        await _verify(_token(**overrides))
    assert exc.value.status_code == 401


@pytest.mark.asyncio
async def test_foreign_signature_is_rejected(provider):
    foreign_pem, _ = _key_pair("k1")
    with pytest.raises(HTTPException):
        await _verify(_token(pem=foreign_pem))


@pytest.mark.asyncio
@pytest.mark.parametrize(("key", "alg"), [(PUBLIC_JWK["n"], "HS256"), (None, "none")])
async def test_a_token_cannot_choose_a_shared_secret_or_no_signature(provider, key, alg):
    claims = {"iss": ISSUER, "aud": CLIENT_ID, "sub": "x", "exp": int(time.time()) + 300, "nonce": "n-1"}
    with pytest.raises(HTTPException) as exc:
        await _verify(jwt.encode(claims, key, algorithm=alg, headers={"kid": "k1"}))
    assert exc.value.status_code == 401


@pytest.mark.asyncio
async def test_a_published_key_of_another_type_is_not_used(provider):
    provider[:] = [{"kty": "oct", "kid": "k1", "k": "c2VjcmV0"}]
    with pytest.raises(HTTPException):
        await _verify(_token())


@pytest.mark.asyncio
async def test_rotated_key_is_fetched_once(provider):
    await _verify(_token())  # warms the JWKS cache with k1 only
    pem2, jwk2 = _key_pair("k2")
    provider.append(jwk2)
    claims = await _verify(_token(pem=pem2, kid="k2"))
    assert claims["sub"] == "entra-sub-1"


def test_groups_read_from_id_token_with_userinfo_fallback():
    claims = {"groups": ["g-id"], "roles": ["Estimator"]}
    assert oidc.extract_groups("groups,roles", claims, {"groups": ["ignored"]}) == ["g-id", "Estimator"]
    assert oidc.extract_groups("groups", {}, {"groups": ["kc-group"]}) == ["kc-group"]
    assert oidc.extract_groups("realm_access.roles", {"realm_access": {"roles": ["r"]}}, {}) == ["r"]


def test_role_map_accepts_group_ids_and_app_roles_highest_wins():
    mapping = json.dumps({"11111111-2222-3333-4444-555555555555": "editor", "Admins": "admin", "x": "god"})
    assert oidc.resolve_role(["11111111-2222-3333-4444-555555555555"], mapping) == "editor"
    assert oidc.resolve_role(["11111111-2222-3333-4444-555555555555", "Admins"], mapping) == "admin"
    assert oidc.resolve_role(["x"], mapping) is None
    assert oidc.resolve_role(["a"], "") is None


def test_default_role_setting_is_least_privileged():
    from app.config import Settings

    assert Settings.model_fields["oidc_default_role"].default == "viewer"


# ── service rules (PostgreSQL) ──────────────────────────────────────────────


@pytest_asyncio.fixture
async def session():
    from tests._pg import transactional_session

    async with transactional_session() as s:
        yield s


def _service(session):
    from app.config import get_settings
    from app.modules.users.service import UserService

    return UserService(session, get_settings())


def _login_kwargs(**kw):
    base = {
        "oidc_sub": f"sub-{uuid.uuid4().hex[:8]}",
        "oidc_issuer": ISSUER,
        "email": f"sso-{uuid.uuid4().hex[:8]}@example.com",
        "full_name": "Anna Site",
    }
    base.update(kw)
    return base


@pytest.mark.asyncio
async def test_linked_user_with_unchanged_role_signs_in_again(session):
    svc = _service(session)
    kw = _login_kwargs(role_from_groups="editor")
    await svc.oidc_login(**kw)
    tokens = await svc.oidc_login(**kw)
    assert tokens.access_token


@pytest.mark.asyncio
async def test_linked_user_without_mapping_signs_in_again(session):
    svc = _service(session)
    kw = _login_kwargs()
    await svc.oidc_login(**kw)
    assert (await svc.oidc_login(**kw)).access_token


@pytest.mark.asyncio
async def test_unknown_user_without_auto_create_gets_403_with_key(session):
    with pytest.raises(HTTPException) as exc:
        await _service(session).oidc_login(**_login_kwargs(auto_create=False))
    assert exc.value.status_code == 403
    assert exc.value.detail["message_key"] == "auth.oidc_errors.account_not_found"


@pytest.mark.asyncio
async def test_new_user_without_mapping_gets_default_role(session):
    from sqlalchemy import select

    from app.modules.users.models import User

    kw = _login_kwargs()
    await _service(session).oidc_login(**kw)
    user = (await session.execute(select(User).where(User.oidc_sub == kw["oidc_sub"]))).scalar_one()
    assert user.role == "viewer"


# ── linking an existing account by e-mail ───────────────────────────────────


def test_claim_flag_reads_booleans_and_string_booleans():
    assert oidc.claim_flag(True) is True
    assert oidc.claim_flag("false") is False
    assert oidc.claim_flag(" TRUE ") is True
    assert oidc.claim_flag(None) is None
    assert oidc.claim_flag("yes") is None


class _NoSubMatch:
    def scalar_one_or_none(self):
        return None


class _FakeSession:
    async def execute(self, _stmt):
        return _NoSubMatch()

    async def flush(self):
        return None


def _linking_service(existing):
    from types import SimpleNamespace

    from app.modules.users.service import UserService

    svc = UserService.__new__(UserService)
    svc.session = _FakeSession()

    async def _by_email(_email):
        return existing

    svc.user_repo = SimpleNamespace(get_by_email=_by_email)
    return svc


@pytest.mark.asyncio
async def test_unverified_email_does_not_take_over_an_existing_account():
    from types import SimpleNamespace

    admin = SimpleNamespace(role="admin", is_active=True, oidc_sub=None, oidc_issuer=None)
    svc = _linking_service(admin)
    with pytest.raises(HTTPException) as exc:
        await svc.oidc_login(**_login_kwargs(email_verified=False, role_from_groups="viewer"))
    assert exc.value.status_code == 403
    assert exc.value.detail["message_key"] == "auth.oidc_errors.email_not_verified"
    assert admin.oidc_sub is None
    assert admin.role == "admin"


@pytest.mark.asyncio
@pytest.mark.parametrize("verified", [True, None])
async def test_verified_or_unstated_email_still_links(verified):
    from types import SimpleNamespace

    user = SimpleNamespace(role="editor", is_active=True, oidc_sub=None, oidc_issuer=None)
    svc = _linking_service(user)

    async def _tokens(u, **_kw):
        return u

    svc._issue_token_pair = _tokens
    kw = _login_kwargs(email_verified=verified)
    assert await svc.oidc_login(**kw) is user
    assert user.oidc_sub == kw["oidc_sub"]


# ── OIDC_LINK_VERIFIED_EMAIL_ONLY: Entra xms_edov, email_verified elsewhere ─


def test_provider_verdict_reads_xms_edov_for_entra_and_email_verified_elsewhere():
    assert oidc.is_entra(ISSUER) and oidc.is_entra("https://sts.windows.net/t/")
    assert not oidc.is_entra("https://kc.example/realms/x") and not oidc.is_entra(
        "https://evil.example/login.microsoftonline.com/"
    )
    assert oidc.email_verified_by_provider(ISSUER, {"xms_edov": True, "email_verified": False}, {}) is True
    assert oidc.email_verified_by_provider(ISSUER, {"email_verified": True}, {}) is None
    assert oidc.email_verified_by_provider("https://kc.example/realms/x", {}, {"email_verified": "true"}) is True


def _linked(user):
    svc = _linking_service(user)

    async def _tokens(u, **_kw):
        return u

    svc._issue_token_pair = _tokens
    return svc


@pytest.mark.asyncio
async def test_entra_with_xms_edov_true_links_when_required():
    from types import SimpleNamespace

    user = SimpleNamespace(role="editor", is_active=True, oidc_sub=None, oidc_issuer=None)
    kw = _login_kwargs(require_verified_email=True, provider_email_verified=True)
    assert await _linked(user).oidc_login(**kw) is user
    assert user.oidc_sub == kw["oidc_sub"]


@pytest.mark.asyncio
@pytest.mark.parametrize("edov", [False, None])
async def test_entra_without_xms_edov_true_is_refused_when_required(edov):
    from types import SimpleNamespace

    admin = SimpleNamespace(role="admin", is_active=True, oidc_sub=None, oidc_issuer=None)
    with pytest.raises(HTTPException) as exc:
        await _linked(admin).oidc_login(**_login_kwargs(require_verified_email=True, provider_email_verified=edov))
    assert exc.value.status_code == 403
    assert exc.value.detail["message_key"] == "auth.oidc_errors.email_not_verified"
    assert admin.oidc_sub is None


@pytest.mark.asyncio
@pytest.mark.parametrize("edov", [False, None])
async def test_setting_off_keeps_linking_without_xms_edov(edov):
    from types import SimpleNamespace

    user = SimpleNamespace(role="editor", is_active=True, oidc_sub=None, oidc_issuer=None)
    kw = _login_kwargs(require_verified_email=False, provider_email_verified=edov)
    assert await _linked(user).oidc_login(**kw) is user


def test_setting_is_off_when_unset_and_on_in_the_shipped_env_template():
    from pathlib import Path

    from app.config import Settings

    assert Settings.model_fields["oidc_link_verified_email_only"].default is None
    root = Path(__file__).resolve().parents[3]
    for template in (root / ".env.example", root / "backend" / ".env.example"):
        lines = template.read_text(encoding="utf-8").splitlines()
        assert "OIDC_LINK_VERIFIED_EMAIL_ONLY=true" in lines, template


# ── role sync from SSO groups ───────────────────────────────────────────────


class _SubMatch:
    def __init__(self, user):
        self.user = user

    def scalar_one_or_none(self):
        return self.user


def _synced_service(user, other_admins, monkeypatch):
    from types import SimpleNamespace

    from app.modules.users.service import UserService

    svc = UserService.__new__(UserService)

    class _Session:
        async def execute(self, _stmt):
            return _SubMatch(user)

        async def flush(self):
            return None

    svc.session = _Session()

    async def _count(*, exclude_id=None):
        return other_admins

    svc.user_repo = SimpleNamespace(count_active_admins=_count)

    async def _tokens(u, **_kw):
        return u

    svc._issue_token_pair = _tokens
    logged: list[dict] = []

    async def _log_activity(_session, **kw):
        logged.append(kw)

    monkeypatch.setattr("app.core.audit_log.log_activity", _log_activity)
    return svc, logged


def _sso_user(role):
    from types import SimpleNamespace

    return SimpleNamespace(id=uuid.uuid4(), role=role, is_active=True, email="a@example.com")


@pytest.mark.asyncio
async def test_group_sync_never_demotes_the_last_active_admin(monkeypatch):
    admin = _sso_user("admin")
    svc, logged = _synced_service(admin, other_admins=0, monkeypatch=monkeypatch)
    await svc.oidc_login(**_login_kwargs(role_from_groups="viewer"))
    assert admin.role == "admin"
    assert [(e["action"], e["reason"]) for e in logged] == [("role_sync_refused", "last_active_admin")]
    assert logged[0]["after_state"]["requested_role"] == "viewer"


@pytest.mark.asyncio
async def test_group_sync_demotes_an_admin_when_another_remains_and_audits_it(monkeypatch):
    admin = _sso_user("admin")
    svc, logged = _synced_service(admin, other_admins=1, monkeypatch=monkeypatch)
    await svc.oidc_login(**_login_kwargs(role_from_groups="editor"))
    assert admin.role == "editor"
    assert [(e["action"], e["from_status"], e["to_status"]) for e in logged] == [("role_changed", "admin", "editor")]


@pytest.mark.asyncio
async def test_group_sync_promotion_is_audited(monkeypatch):
    user = _sso_user("viewer")
    svc, logged = _synced_service(user, other_admins=0, monkeypatch=monkeypatch)
    await svc.oidc_login(**_login_kwargs(role_from_groups="manager"))
    assert user.role == "manager"
    assert logged[0]["action"] == "role_changed"
    assert logged[0]["reason"] == "sso_group_sync"
