"""OpenID Connect helpers: discovery, JWKS, ID token verification, role mapping.

Provider neutral: endpoints come from ``<issuer>/.well-known/openid-configuration``,
so Keycloak, Microsoft Entra ID and any other compliant provider work alike.
"""

from __future__ import annotations

import json
import time
from collections.abc import Iterable
from typing import Any

import httpx
import jwt
from fastapi import HTTPException, status
from jwt import PyJWTError

VALID_ROLES = ("admin", "manager", "editor", "viewer")
# ID tokens are verified with the provider's public keys only: no ``none``, no
# HMAC, so a token can never ask to be checked against a shared secret.
ID_TOKEN_ALGORITHMS = frozenset(
    {"RS256", "RS384", "RS512", "PS256", "PS384", "PS512", "ES256", "ES384", "ES512", "EdDSA"}
)
_CACHE_TTL_S = 3600.0
_discovery_cache: dict[str, tuple[float, dict[str, Any]]] = {}
_jwks_cache: dict[str, tuple[float, dict[str, Any]]] = {}


def oidc_error(status_code: int, code: str, message: str) -> HTTPException:
    """Build an HTTPException carrying a frontend i18n key."""
    return HTTPException(
        status_code=status_code,
        detail={"code": code, "message_key": f"auth.oidc_errors.{code}", "message": message},
    )


def clear_caches() -> None:
    """Drop cached discovery documents and key sets (tests, key rotation)."""
    _discovery_cache.clear()
    _jwks_cache.clear()


async def _get_json(url: str) -> dict[str, Any]:
    async with httpx.AsyncClient(timeout=10) as client:
        resp = await client.get(url)
    if resp.status_code != 200:
        raise oidc_error(status.HTTP_502_BAD_GATEWAY, "provider_unreachable", "Could not reach OIDC provider.")
    return resp.json()


async def get_discovery(issuer_url: str) -> dict[str, Any]:
    """Return the provider's discovery document, cached for an hour."""
    issuer = issuer_url.rstrip("/")
    cached = _discovery_cache.get(issuer)
    if cached and time.monotonic() - cached[0] < _CACHE_TTL_S:
        return cached[1]
    try:
        doc = await _get_json(f"{issuer}/.well-known/openid-configuration")
    except httpx.HTTPError as exc:
        raise oidc_error(status.HTTP_502_BAD_GATEWAY, "provider_unreachable", "Could not reach OIDC provider.") from exc
    for key in ("issuer", "authorization_endpoint", "token_endpoint", "jwks_uri"):
        if not doc.get(key):
            raise oidc_error(status.HTTP_502_BAD_GATEWAY, "provider_invalid", f"Discovery document lacks {key}.")
    if doc["issuer"].rstrip("/") != issuer:
        raise oidc_error(status.HTTP_502_BAD_GATEWAY, "provider_invalid", "Discovery issuer does not match.")
    _discovery_cache[issuer] = (time.monotonic(), doc)
    return doc


async def get_jwks(jwks_uri: str, *, refresh: bool = False) -> dict[str, Any]:
    """Return the provider's JSON Web Key Set, cached unless *refresh*."""
    cached = _jwks_cache.get(jwks_uri)
    if not refresh and cached and time.monotonic() - cached[0] < _CACHE_TTL_S:
        return cached[1]
    try:
        jwks = await _get_json(jwks_uri)
    except httpx.HTTPError as exc:
        raise oidc_error(status.HTTP_502_BAD_GATEWAY, "provider_unreachable", "Could not fetch provider keys.") from exc
    _jwks_cache[jwks_uri] = (time.monotonic(), jwks)
    return jwks


async def verify_id_token(
    id_token: str,
    *,
    discovery: dict[str, Any],
    client_id: str,
    nonce: str,
) -> dict[str, Any]:
    """Verify signature (JWKS), iss, aud, exp and nonce; return the claims."""
    invalid = oidc_error(status.HTTP_401_UNAUTHORIZED, "invalid_id_token", "ID token verification failed.")
    try:
        header = jwt.get_unverified_header(id_token)
    except PyJWTError as exc:
        raise invalid from exc
    alg = header.get("alg", "")
    if alg not in ID_TOKEN_ALGORITHMS:
        raise invalid
    jwks = await get_jwks(discovery["jwks_uri"])
    kid = header.get("kid")
    if kid and not any(k.get("kid") == kid for k in jwks.get("keys", [])):
        jwks = await get_jwks(discovery["jwks_uri"], refresh=True)  # provider rotated keys
    keys = [
        k
        for k in jwks.get("keys", [])
        if isinstance(k, dict) and (not kid or k.get("kid") == kid) and k.get("alg", alg) == alg
    ]
    if not keys:
        raise invalid
    claims: dict[str, Any] | None = None
    last_error: PyJWTError | None = None
    for jwk in keys:
        try:
            # Binding the key to the allow-listed alg rejects a key of another type.
            claims = jwt.decode(
                id_token,
                jwt.PyJWK(jwk, algorithm=alg),
                algorithms=[alg],
                audience=client_id,
                issuer=discovery["issuer"],
            )
            break
        except (jwt.InvalidSignatureError, jwt.InvalidKeyError, jwt.PyJWKError) as exc:
            last_error = exc
        except PyJWTError as exc:
            raise invalid from exc
    if claims is None:
        raise invalid from last_error
    if not nonce or claims.get("nonce") != nonce:
        raise invalid
    return claims


def claim_flag(value: Any) -> bool | None:
    """Read a boolean claim; some providers send ``"true"``/``"false"`` strings. None when absent or unclear."""
    if isinstance(value, bool):
        return value
    if isinstance(value, str) and value.strip().lower() in ("true", "false"):
        return value.strip().lower() == "true"
    return None


# Microsoft Entra ID (public and sovereign clouds) never sends ``email_verified``; it can send the
# optional claim ``xms_edov`` (e-mail domain owner verified) instead.
ENTRA_HOSTS = (
    "login.microsoftonline.com",
    "login.microsoftonline.us",
    "login.partner.microsoftonline.cn",
    "sts.windows.net",
)
ENTRA_VERIFIED_CLAIM = "xms_edov"


def is_entra(issuer_or_entity_id: str | None) -> bool:
    """True when an OIDC issuer URL or SAML entity id belongs to Microsoft Entra ID."""
    value = (issuer_or_entity_id or "").lower()
    return any(f"://{host}/" in value or value.startswith(f"{host}/") for host in ENTRA_HOSTS)


def verified_claim_name(issuer: str | None) -> str:
    """The claim that states the e-mail is verified at this provider."""
    return ENTRA_VERIFIED_CLAIM if is_entra(issuer) else "email_verified"


def email_verified_by_provider(issuer: str | None, claims: dict[str, Any], userinfo: dict[str, Any]) -> bool | None:
    """Provider verdict on the e-mail address: ``xms_edov`` for Entra, ``email_verified`` otherwise."""
    name = verified_claim_name(issuer)
    return claim_flag(claims.get(name, (userinfo or {}).get(name)))


def _claim(source: dict[str, Any], path: str) -> Any:
    value: Any = source
    for part in path.split("."):
        if not isinstance(value, dict):
            return None
        value = value.get(part)
    return value


def extract_groups(claim_names: str, id_claims: dict[str, Any], userinfo: dict[str, Any]) -> list[str]:
    """Collect group / role values from the configured claims.

    *claim_names* is comma separated; dotted paths reach nested claims
    (Keycloak ``realm_access.roles``). The ID token is read first, userinfo
    only for claims the ID token does not carry.
    """
    found: list[str] = []
    for name in (n.strip() for n in claim_names.split(",")):
        if not name:
            continue
        value = _claim(id_claims, name)
        if value is None:
            value = _claim(userinfo, name)
        if isinstance(value, str):
            value = [value]
        if isinstance(value, list):
            found.extend(str(v) for v in value)
    return found


def most_privileged(roles: Iterable[str]) -> str | None:
    """The most privileged valid role among *roles*, or None; shared by OIDC and SCIM."""
    matched = set(roles)
    for role in VALID_ROLES:
        if role in matched:
            return role
    return None


def resolve_role(groups: list[str], group_role_map: str) -> str | None:
    """Map groups to a local role; the most privileged match wins."""
    if not group_role_map:
        return None
    try:
        mapping = json.loads(group_role_map)
    except (json.JSONDecodeError, TypeError):
        return None
    if not isinstance(mapping, dict):
        return None
    return most_privileged(mapping[g] for g in groups if mapping.get(g) in VALID_ROLES)
