# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""SAML routes, mounted by the module loader at ``/api/v1/saml``.

Public (the IdP and the browser call these):
    GET  /status/              - extra installed? which IdPs offer a sign-in button
    GET  /{slug}/metadata/     - SP metadata to paste into the IdP
    GET  /{slug}/login/        - SP-initiated login: 302 to the IdP
    POST /{slug}/acs/          - assertion consumer: 303 to /auth/saml/callback?code=...
    POST /exchange/            - one-time code -> local token pair
    GET|POST /{slug}/slo/      - IdP-initiated single logout (signed requests only)
Authenticated:
    POST /logout/              - end this session, get the IdP logout URL if any
Admin (role admin):
    GET/POST /admin/idps/, PATCH/DELETE /admin/idps/{id}/, POST /admin/idps/{id}/refresh/
"""

from __future__ import annotations

import base64
import logging
import uuid
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Form, Query, Request, Response, status
from fastapi.responses import RedirectResponse

from app.core.audit import audit_log
from app.core.rate_limiter import client_identifier, client_ip, login_limiter
from app.dependencies import CurrentUserId, CurrentUserPayload, RequireRole, SessionDep, SettingsDep
from app.modules.saml import protocol as p
from app.modules.saml import schemas as sch
from app.modules.saml.service import SamlService, saml_error

logger = logging.getLogger(__name__)

router = APIRouter(tags=["SAML"])
_ADMIN = [Depends(RequireRole("admin"))]


def _svc(session: SessionDep, settings: SettingsDep) -> SamlService:
    return SamlService(session, settings)


Svc = Depends(_svc)


def _callback(settings, **params: str) -> RedirectResponse:
    url = f"{settings.resolved_frontend_url}/auth/saml/callback?{urlencode(params)}"
    return RedirectResponse(url, status_code=status.HTTP_303_SEE_OTHER, headers={"Cache-Control": "no-store"})


def _throttle(request: Request) -> None:
    ok, _ = login_limiter.is_allowed(f"saml:{client_identifier(request)}")
    if not ok:
        raise saml_error(429, "rate_limited", "Too many sign-in attempts.")


# ── Public ───────────────────────────────────────────────────────────────


@router.get("/status/", response_model=sch.SamlStatus)
async def saml_status(svc: SamlService = Svc) -> sch.SamlStatus:
    """Whether SAML is available and which IdPs the login page should offer."""
    return await svc.public_status()


@router.get("/{slug}/metadata/", response_class=Response)
async def sp_metadata(slug: str, svc: SamlService = Svc) -> Response:
    """SP metadata for one IdP connection."""
    idp = await svc.repo.idp_by_slug(slug)
    if idp is None:
        raise saml_error(404, "idp_not_found", "Unknown IdP.")
    xml = p.build_sp_metadata(svc.sp_config(idp), name_id_format=idp.name_id_format or p.NAMEID_UNSPECIFIED)
    return Response(xml, media_type="application/samlmetadata+xml")


@router.get("/{slug}/login/")
async def sp_login(
    slug: str, request: Request, svc: SamlService = Svc, next: str | None = Query(default=None, max_length=500)
) -> RedirectResponse:
    """Start SP-initiated sign-in at the IdP."""
    _throttle(request)
    idp = await svc.enabled_idp(slug)
    url = await svc.start_login(idp, next)
    return RedirectResponse(url, status_code=status.HTTP_302_FOUND, headers={"Cache-Control": "no-store"})


@router.post("/{slug}/acs/")
async def acs(
    slug: str,
    request: Request,
    session: SessionDep,
    settings: SettingsDep,
    svc: SamlService = Svc,
    saml_response: str = Form(alias="SAMLResponse", max_length=2 * p.MAX_MESSAGE_BYTES),
    relay_state: str | None = Form(default=None, alias="RelayState", max_length=500),
) -> RedirectResponse:
    """Assertion consumer: validate, provision, hand the browser a one-time code."""
    _throttle(request)
    ip = client_ip(request)
    try:
        idp = await svc.enabled_idp(slug)
        code = await svc.consume_response(idp, saml_response, relay_state, ip=ip)
    except p.SamlError as exc:
        await session.rollback()
        await audit_log(
            session,
            action="saml.login.refused",
            entity_type="saml_idp",
            entity_id=slug[:64],
            ip_address=ip,
            details={"code": exc.code},
        )
        await session.commit()
        logger.info("saml: refused response from %s: %s", slug, exc.code)
        return _callback(settings, error=exc.code)
    except Exception as exc:  # noqa: BLE001 - an HTTP error from a lookup still ends on the callback page
        detail = getattr(exc, "detail", None)
        if isinstance(detail, dict) and detail.get("code"):
            return _callback(settings, error=str(detail["code"]))
        raise
    await session.commit()
    return _callback(settings, code=code)


@router.post("/exchange/", response_model=sch.ExchangeResponse)
async def exchange(body: sch.ExchangeRequest, request: Request, svc: SamlService = Svc) -> sch.ExchangeResponse:
    """Trade the one-time code from the callback URL for local tokens."""
    _throttle(request)
    tokens, relay = await svc.exchange(body.code)
    return sch.ExchangeResponse(**tokens.model_dump(), redirect_to=relay)


async def _handle_logout_request(svc: SamlService, slug: str, xml: bytes, relay_state: str | None) -> Response:
    idp = await svc.enabled_idp(slug)
    try:
        request_id, name_id, session_index = p.parse_logout_request(xml, svc.idp_config(idp))
    except p.SamlError as exc:
        raise saml_error(400, exc.code, str(exc)) from exc
    await svc.idp_logout(idp, name_id, session_index)
    if idp.slo_url:
        from datetime import UTC, datetime

        url = p.build_logout_response(
            svc.sp_config(idp), idp.slo_url, in_response_to=request_id, now=datetime.now(UTC), relay_state=relay_state
        )
        return RedirectResponse(url, status_code=status.HTTP_302_FOUND)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/{slug}/slo/", response_model=None)
async def slo_redirect(slug: str, request: Request, settings: SettingsDep, svc: SamlService = Svc) -> Response:
    """Redirect binding: an IdP LogoutRequest (signature required) or the answer to ours."""
    params = request.query_params
    if "SAMLResponse" in params:
        return RedirectResponse(f"{settings.resolved_frontend_url}/login", status_code=status.HTTP_302_FOUND)
    if "SAMLRequest" not in params:
        raise saml_error(400, "malformed", "No SAML message.")
    idp = await svc.enabled_idp(slug)
    try:
        p.verify_redirect_signature(request.url.query, svc.idp_config(idp))
        xml = p.inflate_b64(params["SAMLRequest"])
    except p.SamlError as exc:
        raise saml_error(400, exc.code, str(exc)) from exc
    return await _handle_logout_request(svc, slug, xml, params.get("RelayState"))


@router.post("/{slug}/slo/", response_model=None)
async def slo_post(
    slug: str,
    settings: SettingsDep,
    svc: SamlService = Svc,
    saml_request: str | None = Form(default=None, alias="SAMLRequest", max_length=2 * p.MAX_MESSAGE_BYTES),
    saml_response: str | None = Form(default=None, alias="SAMLResponse", max_length=2 * p.MAX_MESSAGE_BYTES),
    relay_state: str | None = Form(default=None, alias="RelayState", max_length=500),
) -> Response:
    """POST binding: a signed IdP LogoutRequest, or the answer to ours."""
    if saml_response is not None or saml_request is None:
        return RedirectResponse(f"{settings.resolved_frontend_url}/login", status_code=status.HTTP_303_SEE_OTHER)
    idp = await svc.enabled_idp(slug)
    try:
        xml = p.verify_post_logout(base64.b64decode(saml_request), svc.idp_config(idp))
    except (p.SamlError, ValueError) as exc:
        raise saml_error(400, getattr(exc, "code", "malformed"), str(exc)) from exc
    return await _handle_logout_request(svc, slug, xml, relay_state)


@router.post("/logout/", response_model=sch.LogoutResponse)
async def logout(user_id: CurrentUserId, payload: CurrentUserPayload, svc: SamlService = Svc) -> sch.LogoutResponse:
    """End the caller's session; returns the IdP single-logout URL when the session came from SAML."""
    return sch.LogoutResponse(redirect_url=await svc.sp_logout(user_id, payload.get("sid")))


# ── Admin ────────────────────────────────────────────────────────────────


@router.get("/admin/status/", response_model=sch.AdminStatus, dependencies=_ADMIN)
async def admin_status(settings: SettingsDep, svc: SamlService = Svc) -> sch.AdminStatus:
    """Extra installed, clock skew and every configured IdP."""
    ok, reason = p.saml_available()
    idps = [svc.describe(i) for i in await svc.repo.list_idps()]
    return sch.AdminStatus(
        available=ok,
        reason=reason,
        clock_skew_seconds=settings.saml_clock_skew_seconds,
        idps=idps,
        oidc_enabled=bool(settings.oidc_enabled and settings.oidc_issuer_url),
        oidc_link_verified_email_only=settings.oidc_link_verified_email_only is True,
    )


@router.post("/admin/idps/", response_model=sch.IdpOut, status_code=201, dependencies=_ADMIN)
async def create_idp(body: sch.IdpCreate, user_id: CurrentUserId, svc: SamlService = Svc) -> sch.IdpOut:
    """Connect a new IdP (metadata URL, uploaded metadata XML, or manual fields)."""
    return svc.describe(await svc.create_idp(body, user_id))


@router.patch("/admin/idps/{idp_id}/", response_model=sch.IdpOut, dependencies=_ADMIN)
async def update_idp(
    idp_id: uuid.UUID, body: sch.IdpUpdate, user_id: CurrentUserId, svc: SamlService = Svc
) -> sch.IdpOut:
    """Change an IdP; enabling runs the configuration rules."""
    return svc.describe(await svc.update_idp(idp_id, body, user_id))


@router.post("/admin/idps/{idp_id}/refresh/", response_model=sch.IdpOut, dependencies=_ADMIN)
async def refresh_idp(idp_id: uuid.UUID, user_id: CurrentUserId, svc: SamlService = Svc) -> sch.IdpOut:
    """Re-read metadata from the IdP's metadata URL (certificate rollover)."""
    return svc.describe(await svc.refresh_metadata(idp_id, user_id))


@router.delete("/admin/idps/{idp_id}/", status_code=204, dependencies=_ADMIN)
async def delete_idp(idp_id: uuid.UUID, user_id: CurrentUserId, svc: SamlService = Svc) -> Response:
    """Remove an IdP and its identity links; accounts stay."""
    await svc.delete_idp(idp_id, user_id)
    return Response(status_code=204)
