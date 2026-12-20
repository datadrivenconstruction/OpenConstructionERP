# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""SAML service provider: IdP admin, login, JIT provisioning, single logout.

Provisioning follows the OIDC and SCIM rules already in the platform:

* a group maps to a role through the IdP's ``group_role_map`` with the semantics of
  ``OIDC_GROUP_ROLE_MAP`` (``resolve_role``: the most privileged match wins);
  a group may map to admin only when the IdP has ``allow_admin_role``;
* an account SCIM provisioned keeps the role SCIM gave it (SCIM owns that role);
* a deactivated account is never reactivated by a login;
* the last active admin is never demoted by a login;
* every role change and every new account is audited.
"""

from __future__ import annotations

import hashlib
import json
import logging
import secrets
import uuid
from datetime import UTC, datetime, timedelta

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.core.audit import audit_log
from app.core.events import publish_after_commit
from app.core.validation.engine import Severity, validation_engine
from app.modules.saml import protocol as p
from app.modules.saml import schemas as sch
from app.modules.saml.models import SamlIdentity, SamlIdentityProvider, SamlLogin, SamlRequest
from app.modules.saml.repository import SamlRepository
from app.modules.saml.validators import RULE_SET, register_saml_rules
from app.modules.users.models import User
from app.modules.users.oidc import ENTRA_VERIFIED_CLAIM, VALID_ROLES, claim_flag, is_entra, resolve_role
from app.modules.users.schemas import TokenResponse

logger = logging.getLogger(__name__)

LOGIN_CODE_TTL = timedelta(seconds=60)
DEFAULT_ATTRIBUTES = {
    "email": "email,mail,emailAddress,http://schemas.xmlsoap.org/ws/2005/05/identity/claims/emailaddress,"
    "urn:oid:0.9.2342.19200300.100.1.3",
    "name": "displayName,name,cn,http://schemas.xmlsoap.org/ws/2005/05/identity/claims/name,"
    "urn:oid:2.16.840.1.113730.3.1.241",
    "first_name": "givenName,firstName,http://schemas.xmlsoap.org/ws/2005/05/identity/claims/givenname,"
    "urn:oid:2.5.4.42",
    "last_name": "sn,surname,lastName,http://schemas.xmlsoap.org/ws/2005/05/identity/claims/surname,urn:oid:2.5.4.4",
    "groups": "groups,memberOf,role,roles",
}
# attribute_map key naming the attributes that state the e-mail is verified. Present means the IdP
# links existing accounts only by verified e-mail; absent (IdPs created before the setting) means off.
VERIFIED_KEY = "email_verified"
ENTRA_VERIFIED_ATTRIBUTES = (
    f"http://schemas.microsoft.com/identity/claims/{ENTRA_VERIFIED_CLAIM},{ENTRA_VERIFIED_CLAIM}"
)


def verified_attributes(entity_id: str | None) -> str:
    """Attributes that state the e-mail is verified: ``xms_edov`` for Entra ID, ``email_verified`` otherwise."""
    return ENTRA_VERIFIED_ATTRIBUTES if is_entra(entity_id) else "email_verified,emailVerified"


def link_verified_email_only(idp: SamlIdentityProvider) -> bool:
    """Whether this IdP links an existing account only when the e-mail is stated verified."""
    return bool((idp.attribute_map or {}).get(VERIFIED_KEY))


_EDITABLE = (
    "display_name",
    "enabled",
    "entity_id",
    "sso_url",
    "slo_url",
    "metadata_url",
    "metadata_xml",
    "sp_entity_id",
    "name_id_format",
    "attribute_map",
    "group_role_map",
    "default_role",
    "allow_admin_role",
    "auto_create_users",
    "link_by_email",
    "allow_idp_initiated",
    "require_signed_assertion",
    "email_domains",
)


def saml_error(status_code: int, code: str, message: str) -> HTTPException:
    """HTTPException carrying an i18n key ``saml.errors.<code>``."""
    return HTTPException(
        status_code=status_code, detail={"code": code, "message_key": f"saml.errors.{code}", "message": message}
    )


def safe_relay_state(value: str | None) -> str | None:
    """Only a same-site path survives the round trip; anything else is dropped (no open redirect)."""
    if not value or len(value) > 500:
        return None
    if not value.startswith("/") or value.startswith("//") or "\\" in value or "://" in value:
        return None
    return value


def _hash(code: str) -> str:
    return hashlib.sha256(code.encode("utf-8")).hexdigest()


class SamlService:
    """All SAML use cases; one instance per request."""

    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self.session = session
        self.settings = settings
        self.repo = SamlRepository(session)
        register_saml_rules()

    # ── URLs ─────────────────────────────────────────────────────────

    def _base(self) -> str:
        return f"{self.settings.resolved_frontend_url}/api/v1/saml/"

    def sp_config(self, idp: SamlIdentityProvider) -> p.SpConfig:
        base = f"{self._base()}{idp.slug}/"
        return p.SpConfig(
            entity_id=idp.sp_entity_id or f"{base}metadata/", acs_url=f"{base}acs/", slo_url=f"{base}slo/"
        )

    @staticmethod
    def idp_config(idp: SamlIdentityProvider) -> p.IdpConfig:
        return p.IdpConfig(
            entity_id=idp.entity_id,
            certificates=tuple(idp.certificates or ()),
            allow_idp_initiated=idp.allow_idp_initiated,
            require_signed_assertion=idp.require_signed_assertion,
        )

    # ── Admin ────────────────────────────────────────────────────────

    def describe(self, idp: SamlIdentityProvider) -> sch.IdpOut:
        """Admin view: certificates summarised, SP URLs to paste into the IdP."""
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes

        certs = []
        warnings: list[str] = []
        for pem in idp.certificates or []:
            try:
                c = x509.load_pem_x509_certificate(pem.encode("ascii"))
            except ValueError:
                warnings.append("bad_certificate")
                continue
            certs.append(
                sch.CertificateInfo(
                    subject=c.subject.rfc4514_string()[:255],
                    not_after=c.not_valid_after_utc,
                    fingerprint_sha256=c.fingerprint(hashes.SHA256()).hex(":"),
                )
            )
            if c.not_valid_after_utc < datetime.now(UTC) + timedelta(days=30):
                warnings.append("certificate_expiring")
        sp = self.sp_config(idp)
        columns = {
            name: getattr(idp, name)
            for name in sch.IdpOut.model_fields
            if name != "certificates" and hasattr(idp, name)
        }
        columns["link_verified_email_only"] = link_verified_email_only(idp)
        return sch.IdpOut(
            **{
                **columns,
                "certificates": certs,
                "sp_metadata_url": f"{self._base()}{idp.slug}/metadata/",
                "acs_url": sp.acs_url,
                "sp_entity": sp.entity_id,
                "warnings": warnings,
            }
        )

    async def _validate_idp(self, idp: SamlIdentityProvider) -> None:
        # link_by_email is still None before the first flush; the column defaults it to on.
        if idp.enabled and idp.link_by_email is not False and not idp.email_domains:
            raise saml_error(422, "link_needs_domains", "Linking by email needs at least one allowed email domain.")
        not_after = []
        for pem in idp.certificates or []:
            try:
                not_after.append(p.certificate_not_after(pem).isoformat())
            except ValueError:
                continue
        snapshot = {
            "slug": idp.slug,
            "enabled": idp.enabled,
            "certificate_count": len(idp.certificates or []),
            "sso_url": idp.sso_url,
            "slo_url": idp.slo_url,
            "metadata_url": idp.metadata_url,
            "default_role": idp.default_role,
            "group_role_map": idp.group_role_map or {},
            "allow_admin_role": idp.allow_admin_role,
            "certificate_not_after": not_after,
        }
        report = await validation_engine.validate(data=snapshot, rule_sets=[RULE_SET], target_type="saml_idp")
        for r in report.results:
            if r.passed:
                continue
            if r.severity == Severity.ERROR:
                raise saml_error(422, r.rule_id.split(".", 1)[1], r.message)
            logger.info("saml validation warning %s: %s", r.rule_id, r.message)

    def _apply_metadata(self, idp: SamlIdentityProvider, xml: bytes, *, overwrite: bool) -> None:
        md = p.parse_idp_metadata(xml, entity_id=idp.entity_id or None)
        idp.entity_id = md.entity_id
        idp.sso_url = md.sso_url
        if md.slo_url and (overwrite or not idp.slo_url):
            idp.slo_url = md.slo_url
        idp.certificates = list(md.certificates)
        idp.metadata_refreshed_at = datetime.now(UTC)

    async def _apply(self, idp: SamlIdentityProvider, data: sch.IdpBase) -> None:
        fields = data.model_dump(exclude_unset=True)
        verified_attrs = (idp.attribute_map or {}).get(VERIFIED_KEY)
        for name in _EDITABLE:
            if name in fields and name != "metadata_xml":
                setattr(idp, name, fields[name])
        if "email_domains" in fields:
            idp.email_domains = sorted({d.strip().lstrip("@").lower() for d in fields["email_domains"] or [] if d})
        if fields.get("certificates") is not None:
            try:
                idp.certificates = [p.normalise_pem(c) for c in fields["certificates"] if c.strip()]
            except p.SamlError as exc:
                raise saml_error(422, exc.code, str(exc)) from exc
        try:
            if fields.get("metadata_xml"):
                idp.metadata_xml = fields["metadata_xml"]
                self._apply_metadata(idp, fields["metadata_xml"].encode("utf-8"), overwrite=True)
            elif fields.get("metadata_url") and not idp.certificates:
                await self._fetch_metadata(idp)
        except p.SamlError as exc:
            raise saml_error(422, exc.code, str(exc)) from exc
        amap = {k: v for k, v in (idp.attribute_map or {}).items() if k != VERIFIED_KEY}
        if fields.get("link_verified_email_only") is not None:
            want = fields["link_verified_email_only"]
            verified_attrs = (verified_attrs or verified_attributes(idp.entity_id)) if want else None
        elif "attribute_map" in fields and (fields["attribute_map"] or {}).get(VERIFIED_KEY):
            verified_attrs = fields["attribute_map"][VERIFIED_KEY]
        if verified_attrs:
            amap[VERIFIED_KEY] = verified_attrs
        idp.attribute_map = amap

    async def create_idp(self, data: sch.IdpCreate, actor_id: str | None) -> SamlIdentityProvider:
        self._require_extra()
        if await self.repo.idp_by_slug(data.slug) is not None:
            raise saml_error(409, "slug_taken", "Another IdP already uses this slug.")
        idp = SamlIdentityProvider(
            slug=data.slug,
            display_name=data.display_name,
            enabled=False,
            entity_id="",
            sso_url="",
            certificates=[],
            attribute_map={},
            group_role_map={},
            email_domains=[],
            default_role="viewer",
        )
        if data.link_verified_email_only is None:
            data = data.model_copy(update={"link_verified_email_only": True})
        await self._apply(idp, data)
        await self._validate_idp(idp)
        self.session.add(idp)
        await self.session.flush()
        await audit_log(
            self.session,
            action="saml.idp.create",
            entity_type="saml_idp",
            entity_id=str(idp.id),
            user_id=actor_id,
            details={"slug": idp.slug},
        )
        return idp

    async def update_idp(self, idp_id: uuid.UUID, data: sch.IdpUpdate, actor_id: str | None) -> SamlIdentityProvider:
        self._require_extra()
        idp = await self._get(idp_id)
        await self._apply(idp, data)
        await self._validate_idp(idp)
        await self.session.flush()
        await audit_log(
            self.session,
            action="saml.idp.update",
            entity_type="saml_idp",
            entity_id=str(idp.id),
            user_id=actor_id,
            details={"fields": sorted(data.model_dump(exclude_unset=True))},
        )
        return idp

    async def delete_idp(self, idp_id: uuid.UUID, actor_id: str | None) -> None:
        idp = await self._get(idp_id)
        await audit_log(
            self.session,
            action="saml.idp.delete",
            entity_type="saml_idp",
            entity_id=str(idp.id),
            user_id=actor_id,
            details={"slug": idp.slug},
        )
        await self.session.delete(idp)
        await self.session.flush()

    async def refresh_metadata(self, idp_id: uuid.UUID, actor_id: str | None) -> SamlIdentityProvider:
        self._require_extra()
        idp = await self._get(idp_id)
        if not idp.metadata_url:
            raise saml_error(400, "no_metadata_url", "This IdP has no metadata URL.")
        try:
            await self._fetch_metadata(idp)
        except p.SamlError as exc:
            raise saml_error(422, exc.code, str(exc)) from exc
        await self._validate_idp(idp)
        await self.session.flush()
        await audit_log(
            self.session,
            action="saml.idp.refresh",
            entity_type="saml_idp",
            entity_id=str(idp.id),
            user_id=actor_id,
            details={"certificates": len(idp.certificates)},
        )
        return idp

    async def _fetch_metadata(self, idp: SamlIdentityProvider) -> None:
        import httpx

        from app.core.url_safety import UnsafeUrlError, resolve_and_validate_external_url

        url = idp.metadata_url or ""
        if not url.lower().startswith(("https://", "http://")):
            raise p.SamlError("metadata_invalid", "Metadata URL must be http(s).")
        try:
            await resolve_and_validate_external_url(url)
        except UnsafeUrlError as exc:
            raise p.SamlError("metadata_invalid", "Metadata URL points at a refused address.") from exc
        try:
            async with httpx.AsyncClient(timeout=10, follow_redirects=False) as client:
                resp = await client.get(url)
        except httpx.HTTPError as exc:
            raise p.SamlError("metadata_unreachable", "Could not fetch IdP metadata.") from exc
        if resp.status_code != 200 or len(resp.content) > p.MAX_MESSAGE_BYTES:
            raise p.SamlError("metadata_unreachable", f"Metadata fetch answered {resp.status_code}.")
        self._apply_metadata(idp, resp.content, overwrite=True)
        idp.metadata_xml = resp.text

    async def _get(self, idp_id: uuid.UUID) -> SamlIdentityProvider:
        idp = await self.repo.idp_by_id(idp_id)
        if idp is None:
            raise saml_error(404, "idp_not_found", "IdP not found.")
        return idp

    @staticmethod
    def _require_extra() -> None:
        ok, reason = p.saml_available()
        if not ok:
            raise saml_error(503, "extra_missing", reason or "SAML extra missing.")

    async def enabled_idp(self, slug: str) -> SamlIdentityProvider:
        """An IdP that may be used to sign in right now."""
        self._require_extra()
        idp = await self.repo.idp_by_slug(slug)
        if idp is None or not idp.enabled:
            raise saml_error(404, "idp_not_found", "Unknown or disabled IdP.")
        return idp

    # ── Login ────────────────────────────────────────────────────────

    async def start_login(self, idp: SamlIdentityProvider, relay_state: str | None) -> str:
        """Record the request id and return the IdP redirect URL (SP-initiated)."""
        now = datetime.now(UTC)
        request_id = p.new_id()
        relay = safe_relay_state(relay_state)
        self.session.add(
            SamlRequest(
                request_id=request_id,
                idp_id=idp.id,
                relay_state=relay,
                expires_at=now + timedelta(seconds=self.settings.saml_request_ttl_seconds),
            )
        )
        await self.session.flush()
        return p.build_authn_request(
            self.sp_config(idp),
            idp.sso_url,
            request_id=request_id,
            relay_state=relay,
            now=now,
            name_id_format=idp.name_id_format or p.NAMEID_UNSPECIFIED,
        )

    async def consume_response(
        self, idp: SamlIdentityProvider, saml_response: str, relay_state: str | None, *, ip: str | None = None
    ) -> str:
        """Validate the ACS POST, provision the user and return a one-time login code."""
        now = datetime.now(UTC)
        await self.repo.prune(now, now - timedelta(days=self.settings.jwt_refresh_expire_days))
        assertion = p.validate_response(
            saml_response,
            sp=self.sp_config(idp),
            idp=self.idp_config(idp),
            now=now,
            skew_seconds=self.settings.saml_clock_skew_seconds,
            pending_request_ids=await self.repo.open_request_ids(idp.id, now),
        )
        replay_until = max(assertion.not_on_or_after, now) + timedelta(seconds=self.settings.saml_clock_skew_seconds)
        if not await self.repo.remember_assertion(idp.id, assertion.assertion_id, replay_until):
            raise p.SamlError("replay", "This assertion was already used.")
        relay = safe_relay_state(relay_state)
        if assertion.in_response_to:
            req = await self.repo.pop_request(assertion.in_response_to)
            relay = req.relay_state if req is not None and req.relay_state else relay
        user = await self.provision(idp, assertion, ip=ip)
        code = secrets.token_urlsafe(32)
        self.session.add(
            SamlLogin(
                code_hash=_hash(code),
                idp_id=idp.id,
                user_id=user.id,
                name_id=assertion.name_id,
                session_index=assertion.session_index,
                relay_state=relay,
                expires_at=now + LOGIN_CODE_TTL,
            )
        )
        await self.session.flush()
        return code

    async def exchange(self, code: str) -> tuple[TokenResponse, str | None]:
        """Trade a one-time login code for a token pair; returns the relay path too."""
        from app.core.jwt_keys import decode_jwt
        from app.modules.users.service import UserService

        now = datetime.now(UTC)
        login = await self.repo.login_by_code_hash(_hash(code))
        if login is None or login.used_at is not None or login.expires_at < now:
            raise saml_error(401, "code_invalid", "The sign-in link expired. Start again.")
        user = await self.session.get(User, login.user_id)
        if user is None or not user.is_active:
            raise saml_error(403, "account_disabled", "Account is deactivated.")
        tokens = await UserService(self.session, self.settings)._issue_token_pair(user)  # noqa: SLF001
        login.used_at = now
        login.sid = decode_jwt(tokens.access_token, self.settings).get("sid")
        await self.session.flush()
        return tokens, login.relay_state

    # ── Provisioning ─────────────────────────────────────────────────

    def _attrs(self, idp: SamlIdentityProvider) -> dict[str, str]:
        return {**DEFAULT_ATTRIBUTES, **{k: v for k, v in (idp.attribute_map or {}).items() if v}}

    def role_from_groups(self, idp: SamlIdentityProvider, groups: list[str]) -> str | None:
        """OIDC mapping semantics; admin only when the IdP allows it."""
        mapping = {
            g: r
            for g, r in (idp.group_role_map or {}).items()
            if r in VALID_ROLES and (r != "admin" or idp.allow_admin_role)
        }
        return resolve_role(groups, json.dumps(mapping))

    async def provision(self, idp: SamlIdentityProvider, assertion: p.SamlAssertion, *, ip: str | None = None) -> User:
        """Find, link or create the user an assertion names, and sync the role."""
        from app.modules.users.service import hash_password

        amap = self._attrs(idp)
        email = next(iter(p.mapped_attribute(assertion, amap["email"])), "")
        if not email and "@" in assertion.name_id:
            email = assertion.name_id
        email = email.strip().lower()
        if "@" not in email or len(email) > 255:
            raise p.SamlError("missing_email", "The IdP sent no email address.")
        domain = email.rpartition("@")[2]
        if idp.email_domains and domain not in idp.email_domains:
            raise p.SamlError("domain_not_allowed", "This IdP may not sign in addresses of that domain.")
        name = next(iter(p.mapped_attribute(assertion, amap["name"])), "")
        if not name:
            first = next(iter(p.mapped_attribute(assertion, amap["first_name"])), "")
            last = next(iter(p.mapped_attribute(assertion, amap["last_name"])), "")
            name = f"{first} {last}".strip() or email.split("@")[0]
        groups = p.mapped_attribute(assertion, amap["groups"])
        mapped_role = self.role_from_groups(idp, groups)

        now = datetime.now(UTC)
        identity = await self.repo.identity(idp.id, assertion.name_id)
        user = await self.session.get(User, identity.user_id) if identity else None
        created = False
        if user is None:
            user = await self.repo.user_by_email(email)
            # Linking by email without a domain allow-list would let any IdP claim any local account.
            if user is not None and not (idp.link_by_email and idp.email_domains):
                raise p.SamlError("account_not_linked", "An account with this email exists and linking is off.")
            if user is not None and link_verified_email_only(idp):
                flags = [claim_flag(v) for v in p.mapped_attribute(assertion, amap[VERIFIED_KEY])]
                if True not in flags or False in flags:
                    raise p.SamlError(
                        "email_not_verified", "The IdP does not state this e-mail is verified, so it is not linked."
                    )
            if user is None:
                if not idp.auto_create_users:
                    raise p.SamlError("account_not_found", "No matching account and auto-creation is off.")
                default = (
                    idp.default_role if idp.default_role in VALID_ROLES and idp.default_role != "admin" else "viewer"
                )
                user = User(
                    email=email,
                    hashed_password=hash_password(secrets.token_urlsafe(32)),
                    full_name=name[:255],
                    role=mapped_role or default,
                    is_active=True,
                    provisioned_by="saml",
                )
                self.session.add(user)
                await self.session.flush()
                created = True
            if identity is None:
                self.session.add(SamlIdentity(idp_id=idp.id, name_id=assertion.name_id, user_id=user.id))
            else:
                identity.user_id = user.id
        if not user.is_active:
            raise p.SamlError("account_disabled", "Account is deactivated.")
        if identity is not None:
            identity.last_login_at = now
        if not created:
            await self._sync_role(user, mapped_role)
        await self.session.flush()

        if created:
            await audit_log(
                self.session,
                action="saml.user.create",
                entity_type="user",
                entity_id=str(user.id),
                ip_address=ip,
                details={"source": "saml", "idp": idp.slug, "role": user.role},
            )
            publish_after_commit(
                self.session,
                "saml.user.provisioned",
                {"user_id": str(user.id), "idp": idp.slug, "role": user.role},
                source_module="oe_saml",
            )
        await audit_log(
            self.session,
            action="saml.login",
            entity_type="user",
            entity_id=str(user.id),
            user_id=str(user.id),
            ip_address=ip,
            details={"source": "saml", "idp": idp.slug},
        )
        publish_after_commit(
            self.session, "saml.login.succeeded", {"user_id": str(user.id), "idp": idp.slug}, source_module="oe_saml"
        )
        return user

    async def _sync_role(self, user: User, mapped_role: str | None) -> None:
        if not mapped_role or mapped_role == user.role:
            return
        if (user.provisioned_by or "") == "scim":
            return  # SCIM owns this account's role
        if user.role == "admin" and await self.repo.count_active_admins() <= 1:
            logger.warning("saml: kept the last active admin %s as admin despite group mapping", user.id)
            return
        await audit_log(
            self.session,
            action="saml.user.role",
            entity_type="user",
            entity_id=str(user.id),
            details={"source": "saml", "old": user.role, "new": mapped_role},
        )
        user.role = mapped_role

    # ── Logout ───────────────────────────────────────────────────────

    async def idp_logout(self, idp: SamlIdentityProvider, name_id: str, session_index: str | None) -> int:
        """End the sessions an IdP LogoutRequest names; returns how many were revoked."""
        now = datetime.now(UTC)
        sids = await self.repo.sids_for(idp.id, name_id, session_index)
        count = await self.repo.revoke_sids(sids, now)
        await audit_log(
            self.session,
            action="saml.logout.idp",
            entity_type="saml_idp",
            entity_id=str(idp.id),
            details={"sessions": count},
        )
        return count

    async def sp_logout(self, user_id: str, sid: str | None) -> str | None:
        """End the caller's session; return the IdP logout URL when the session came from SAML."""
        if not sid:
            return None
        now = datetime.now(UTC)
        await self.repo.revoke_sids([sid], now)
        login = await self.repo.login_by_sid(sid)
        if login is None or str(login.user_id) != str(user_id):
            return None
        idp = await self.repo.idp_by_id(login.idp_id)
        if idp is None or not idp.slo_url or not p.saml_available()[0]:
            return None
        return p.build_logout_request(
            self.sp_config(idp), idp.slo_url, name_id=login.name_id, session_index=login.session_index, now=now
        )

    async def public_status(self) -> sch.SamlStatus:
        ok, reason = p.saml_available()
        idps = await self.repo.list_idps(enabled_only=True) if ok else []
        return sch.SamlStatus(
            available=ok,
            reason=reason,
            idps=[
                sch.PublicIdp(slug=i.slug, display_name=i.display_name, email_domains=i.email_domains or [])
                for i in idps
            ],
        )
