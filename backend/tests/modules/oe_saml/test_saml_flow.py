"""SAML sign-in end to end against PostgreSQL: admin config, SP and IdP-initiated login,
replay, one-time code, JIT provisioning and role mapping, single logout."""

from __future__ import annotations

import base64
import re
import uuid
from datetime import UTC, datetime
from urllib.parse import parse_qs, quote, urlencode, urlparse

import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

import app.config as app_config
import app.dependencies as deps
from app.modules.saml import protocol as p
from app.modules.saml.models import SamlIdentity
from app.modules.saml.router import router as saml_router
from app.modules.users.models import User, UserSession
from app.modules.users.service import create_access_token, hash_password
from tests._pg import isolated_engine

pytest.importorskip("signxml")
from tests.modules.oe_saml import saml_fixtures as f  # noqa: E402

pytestmark = pytest.mark.asyncio
ORIGINAL_GET_SETTINGS = app_config.get_settings
BASE = "https://erp.test.example"


@pytest_asyncio.fixture
async def env(monkeypatch):
    async with isolated_engine() as engine:
        factory = async_sessionmaker(engine, expire_on_commit=False)
        monkeypatch.setattr(deps, "async_session_factory", factory)
        settings = ORIGINAL_GET_SETTINGS().model_copy(update={"frontend_url": BASE, "saml_clock_skew_seconds": 120})
        monkeypatch.setattr(app_config, "get_settings", lambda: settings)
        app = FastAPI()
        app.include_router(saml_router, prefix="/api/v1/saml")
        app.dependency_overrides[ORIGINAL_GET_SETTINGS] = lambda: settings
        async with factory() as s:
            admin = User(
                email="root@corp.example", hashed_password=hash_password("Passw0rd!x1"), full_name="Root", role="admin"
            )
            s.add(admin)
            await s.commit()
        token = create_access_token(admin, settings)
        client = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
        try:
            yield {
                "client": client,
                "factory": factory,
                "settings": settings,
                "auth": {"Authorization": f"Bearer {token}"},
            }
        finally:
            await client.aclose()


async def _create_idp(env, **kw):
    body = {
        "slug": "corp",
        "display_name": "Corporate IdP",
        "metadata_xml": f.idp_metadata(),
        "group_role_map": {"Estimators": "editor", "Leads": "manager"},
        "enabled": True,
        "email_domains": ["corp.example"],
        **kw,
    }
    r = await env["client"].post("/api/v1/saml/admin/idps/", json=body, headers=env["auth"])
    assert r.status_code == 201, r.text
    return r.json()


async def _acs(env, resp_b64: str, relay: str | None = None):
    data = {"SAMLResponse": resp_b64}
    if relay:
        data["RelayState"] = relay
    r = await env["client"].post("/api/v1/saml/corp/acs/", data=data)
    assert r.status_code == 303, r.text
    q = parse_qs(urlparse(r.headers["location"]).query)
    assert r.headers["location"].startswith(f"{BASE}/auth/saml/callback?")
    return q


async def _sp_login(env, next_path="/projects"):
    r = await env["client"].get(f"/api/v1/saml/corp/login/?next={quote(next_path)}")
    assert r.status_code == 302
    q = parse_qs(urlparse(r.headers["location"]).query)
    xml = p.inflate_b64(q["SAMLRequest"][0]).decode()
    return re.search(r'ID="([^"]+)"', xml).group(1)


async def test_admin_config_metadata_and_status(env):
    idp = await _create_idp(env)
    assert idp["entity_id"] == f.IDP_ENTITY
    assert idp["sso_url"] == "https://idp.test.example/sso"
    assert idp["acs_url"] == f.ACS and idp["sp_entity"] == f.SP_ENTITY
    assert len(idp["certificates"]) == 1 and "BEGIN CERTIFICATE" not in str(idp)
    status = (await env["client"].get("/api/v1/saml/status/")).json()
    assert status["available"] is True and status["idps"][0]["slug"] == "corp"
    md = await env["client"].get("/api/v1/saml/corp/metadata/")
    assert md.status_code == 200 and f.ACS in md.text


async def test_admin_group_needs_switch_and_default_role_not_admin(env):
    r = await env["client"].post(
        "/api/v1/saml/admin/idps/",
        json={"slug": "corp", "display_name": "X", "metadata_xml": f.idp_metadata(), "group_role_map": {"IT": "admin"}},
        headers=env["auth"],
    )
    assert r.status_code == 422 and r.json()["detail"]["code"] == "no_admin_escalation"
    r = await env["client"].post(
        "/api/v1/saml/admin/idps/",
        json={"slug": "corp", "display_name": "X", "metadata_xml": f.idp_metadata(), "default_role": "admin"},
        headers=env["auth"],
    )
    assert r.status_code == 422


async def test_admin_routes_need_admin(env):
    assert (await env["client"].get("/api/v1/saml/admin/status/")).status_code in (401, 403)


async def test_sp_initiated_login_provisions_with_mapped_role(env):
    await _create_idp(env)
    req_id = await _sp_login(env)
    now = datetime.now(UTC)
    q = await _acs(env, f.signed_response(now, in_response_to=req_id))
    assert "code" in q, q
    r = await env["client"].post("/api/v1/saml/exchange/", json={"code": q["code"][0]})
    assert r.status_code == 200, r.text
    assert r.json()["redirect_to"] == "/projects" and r.json()["access_token"]
    # The code opens once.
    assert (await env["client"].post("/api/v1/saml/exchange/", json={"code": q["code"][0]})).status_code == 401
    async with env["factory"]() as s:
        user = (await s.execute(select(User).where(User.email == "anna@corp.example"))).scalar_one()
        assert user.role == "editor" and user.provisioned_by == "saml" and user.full_name == "Anna Example"
        assert (await s.execute(select(SamlIdentity))).scalar_one().user_id == user.id


async def test_request_id_is_single_use(env):
    await _create_idp(env)
    req_id = await _sp_login(env)
    now = datetime.now(UTC)
    assert "code" in await _acs(env, f.signed_response(now, in_response_to=req_id))
    q = await _acs(env, f.signed_response(now, in_response_to=req_id, assertion_id="_a2"))
    assert q["error"] == ["in_response_to_mismatch"]


async def test_idp_initiated_replay_is_refused(env):
    await _create_idp(env, allow_idp_initiated=True)
    resp = f.signed_response(datetime.now(UTC), in_response_to=None)
    assert "code" in await _acs(env, resp)
    assert (await _acs(env, resp))["error"] == ["replay"]


async def test_idp_initiated_refused_when_disabled(env):
    await _create_idp(env)
    q = await _acs(env, f.signed_response(datetime.now(UTC), in_response_to=None))
    assert q["error"] == ["unsolicited"]


async def test_relay_state_cannot_redirect_off_site(env):
    await _create_idp(env, allow_idp_initiated=True)
    q = await _acs(env, f.signed_response(datetime.now(UTC), in_response_to=None), relay="https://evil.example/")
    r = await env["client"].post("/api/v1/saml/exchange/", json={"code": q["code"][0]})
    assert r.json()["redirect_to"] is None


async def test_existing_user_linked_scim_role_kept_and_deactivated_refused(env):
    await _create_idp(env, allow_idp_initiated=True, link_verified_email_only=False)
    async with env["factory"]() as s:
        s.add(
            User(email="anna@corp.example", hashed_password="x", full_name="Anna", role="viewer", provisioned_by="scim")
        )
        s.add(User(email="gone@corp.example", hashed_password="x", full_name="Gone", role="viewer", is_active=False))
        await s.commit()
    assert "code" in await _acs(env, f.signed_response(datetime.now(UTC), in_response_to=None, groups=("Leads",)))
    async with env["factory"]() as s:
        anna = (await s.execute(select(User).where(User.email == "anna@corp.example"))).scalar_one()
        assert anna.role == "viewer"  # SCIM owns this role
    q = await _acs(
        env,
        f.signed_response(
            datetime.now(UTC),
            in_response_to=None,
            assertion_id="_g",
            name_id="gone@corp.example",
            email="gone@corp.example",
        ),
    )
    assert q["error"] == ["account_disabled"]


async def test_role_follows_groups_but_last_admin_is_kept(env):
    await _create_idp(env, allow_idp_initiated=True, link_verified_email_only=False)
    async with env["factory"]() as s:
        s.add(User(email="anna@corp.example", hashed_password="x", full_name="Anna", role="viewer"))
        await s.commit()
    assert "code" in await _acs(env, f.signed_response(datetime.now(UTC), in_response_to=None, groups=("Leads",)))
    async with env["factory"]() as s:
        assert (await s.execute(select(User.role).where(User.email == "anna@corp.example"))).scalar_one() == "manager"
    # root@ is the only admin; a mapping that would demote them is ignored.
    q = await _acs(
        env,
        f.signed_response(
            datetime.now(UTC),
            in_response_to=None,
            assertion_id="_r",
            name_id="root@corp.example",
            email="root@corp.example",
            groups=("Estimators",),
        ),
    )
    assert "code" in q
    async with env["factory"]() as s:
        assert (await s.execute(select(User.role).where(User.email == "root@corp.example"))).scalar_one() == "admin"


async def test_email_domain_restriction(env):
    await _create_idp(env, allow_idp_initiated=True, email_domains=["other.example"])
    assert (await _acs(env, f.signed_response(datetime.now(UTC), in_response_to=None)))["error"] == [
        "domain_not_allowed"
    ]


async def test_idp_initiated_single_logout_revokes_session(env):
    await _create_idp(env, allow_idp_initiated=True)
    q = await _acs(env, f.signed_response(datetime.now(UTC), in_response_to=None))
    await env["client"].post("/api/v1/saml/exchange/", json={"code": q["code"][0]})
    xml = (
        f'<samlp:LogoutRequest xmlns:samlp="{f.SAMLP}" xmlns:saml="{f.SAML}" ID="_lo1" Version="2.0" '
        f'IssueInstant="2026-01-01T00:00:00Z"><saml:Issuer>{f.IDP_ENTITY}</saml:Issuer>'
        "<saml:NameID>anna@corp.example</saml:NameID></samlp:LogoutRequest>"
    )
    msg = p._deflate_b64(xml)  # noqa: SLF001 - the test IdP encodes like the SP does
    signed = urlencode({"SAMLRequest": msg, "SigAlg": p.RSA_SHA256}, quote_via=quote)

    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding

    key = serialization.load_pem_private_key(f.keypair("idp")[0].encode(), password=None)
    sig = base64.b64encode(key.sign(signed.encode(), padding.PKCS1v15(), hashes.SHA256())).decode()
    # Unsigned is refused, signed ends the session.
    assert (await env["client"].get(f"/api/v1/saml/corp/slo/?SAMLRequest={quote(msg)}")).status_code == 400
    r = await env["client"].get(f"/api/v1/saml/corp/slo/?{signed}&Signature={quote(sig)}")
    assert r.status_code == 302 and r.headers["location"].startswith("https://idp.test.example/slo")
    async with env["factory"]() as s:
        sessions = (await s.execute(select(UserSession))).scalars().all()
        assert sessions and all(x.revoked_at is not None for x in sessions)


async def test_extra_missing_reports_off(env, monkeypatch):
    monkeypatch.setattr(p, "saml_available", lambda: (False, "SAML needs the optional extra"))
    body = (await env["client"].get("/api/v1/saml/status/")).json()
    assert body == {"available": False, "reason": "SAML needs the optional extra", "idps": []}
    r = await env["client"].get("/api/v1/saml/corp/login/")
    assert r.status_code == 503 and r.json()["detail"]["code"] == "extra_missing"


async def test_link_by_email_needs_domains(env):
    r = await env["client"].post(
        "/api/v1/saml/admin/idps/",
        json={"slug": "corp", "display_name": "Corp", "metadata_xml": f.idp_metadata(), "enabled": True},
        headers=env["auth"],
    )
    assert r.status_code == 422, r.text
    # A row saved before the rule (no domains) still never links an existing account by email.
    idp = await _create_idp(env, allow_idp_initiated=True, link_verified_email_only=False)
    async with env["factory"]() as s:
        from app.modules.saml.models import SamlIdentityProvider

        row = await s.get(SamlIdentityProvider, uuid.UUID(idp["id"]))
        row.email_domains = []
        s.add(User(email="anna@corp.example", hashed_password="x", full_name="Anna", role="viewer"))
        await s.commit()
    q = await _acs(env, f.signed_response(datetime.now(UTC), in_response_to=None))
    assert q["error"] == ["account_not_linked"]


async def test_metadata_fetch_refuses_internal_address(env):
    from app.modules.saml.models import SamlIdentityProvider
    from app.modules.saml.service import SamlService

    async with env["factory"]() as s:
        idp = SamlIdentityProvider(slug="x", display_name="x", metadata_url="http://127.0.0.1:9/md")
        with pytest.raises(p.SamlError) as exc:
            await SamlService(s, env["settings"])._fetch_metadata(idp)
    assert exc.value.code == "metadata_invalid"


async def _anna(env):
    async with env["factory"]() as s:
        s.add(User(email="anna@corp.example", hashed_password="x", full_name="Anna", role="viewer"))
        await s.commit()


async def _anna_sub(env):
    async with env["factory"]() as s:
        return (await s.execute(select(SamlIdentity.user_id))).scalars().all()


async def test_new_idp_links_existing_account_only_by_verified_email(env):
    idp = await _create_idp(env, allow_idp_initiated=True)
    assert idp["link_verified_email_only"] is True
    assert idp["attribute_map"]["email_verified"] == "email_verified,emailVerified"
    await _anna(env)
    q = await _acs(env, f.signed_response(datetime.now(UTC), in_response_to=None))
    assert q["error"] == ["email_not_verified"]
    q = await _acs(
        env,
        f.signed_response(
            datetime.now(UTC), in_response_to=None, assertion_id="_f", extra_attributes={"email_verified": "false"}
        ),
    )
    assert q["error"] == ["email_not_verified"]
    assert await _anna_sub(env) == []
    q = await _acs(
        env,
        f.signed_response(
            datetime.now(UTC), in_response_to=None, assertion_id="_t", extra_attributes={"email_verified": "true"}
        ),
    )
    assert "code" in q and len(await _anna_sub(env)) == 1


async def test_entra_idp_reads_xms_edov(env):
    entra = "https://sts.windows.net/00000000-0000-0000-0000-000000000001/"
    idp = await _create_idp(env, allow_idp_initiated=True, metadata_xml=f.idp_metadata(entity=entra))
    assert idp["attribute_map"]["email_verified"].endswith(",xms_edov")
    await _anna(env)
    resp = f.signed_response(
        datetime.now(UTC), in_response_to=None, issuer=entra, extra_attributes={"email_verified": "true"}
    )
    assert (await _acs(env, resp))["error"] == ["email_not_verified"]
    resp = f.signed_response(
        datetime.now(UTC),
        in_response_to=None,
        issuer=entra,
        assertion_id="_x",
        extra_attributes={"http://schemas.microsoft.com/identity/claims/xms_edov": "true"},
    )
    assert "code" in await _acs(env, resp)


async def test_idp_saved_before_the_setting_keeps_linking_and_can_be_switched_on(env):
    idp = await _create_idp(env, allow_idp_initiated=True)
    async with env["factory"]() as s:
        from app.modules.saml.models import SamlIdentityProvider

        row = await s.get(SamlIdentityProvider, uuid.UUID(idp["id"]))
        row.attribute_map = {}  # a row saved before the setting has no such key
        await s.commit()
    status = (await env["client"].get("/api/v1/saml/admin/status/", headers=env["auth"])).json()
    assert status["idps"][0]["link_verified_email_only"] is False
    assert status["oidc_link_verified_email_only"] is False
    r = await env["client"].patch(
        f"/api/v1/saml/admin/idps/{idp['id']}/", json={"display_name": "Corp"}, headers=env["auth"]
    )
    assert r.json()["link_verified_email_only"] is False
    await _anna(env)
    assert "code" in await _acs(env, f.signed_response(datetime.now(UTC), in_response_to=None))
    r = await env["client"].patch(
        f"/api/v1/saml/admin/idps/{idp['id']}/", json={"link_verified_email_only": True}, headers=env["auth"]
    )
    assert r.json()["link_verified_email_only"] is True
