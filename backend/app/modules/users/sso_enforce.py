"""Enforced single sign-on for chosen email domains (setting ``sso_enforced_domains``)."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import HTTPException, status

logger = logging.getLogger(__name__)

SSO_REQUIRED_CODE = "auth.sso_required"


def enforced_domains(settings: Any) -> frozenset[str]:
    """Lowercased domains from the comma separated setting, without a leading ``@``."""
    raw = getattr(settings, "sso_enforced_domains", "") or ""
    return frozenset(d.strip().lstrip("@").lower() for d in raw.split(",") if d.strip())


def is_break_glass(user: Any) -> bool:
    """An admin explicitly flagged as the emergency account that may still use a password."""
    if user is None or getattr(user, "role", None) != "admin":
        return False
    return (getattr(user, "metadata_", None) or {}).get("break_glass") is True


def assert_password_allowed(settings: Any, email: str, user: Any = None) -> None:
    """Raise 403 ``auth.sso_required`` when *email* is on an enforced domain and not break-glass."""
    domains = enforced_domains(settings)
    if not domains:
        return
    domain = (email or "").rpartition("@")[2].strip().lower()
    if domain not in domains or is_break_glass(user):
        return
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail={
            "code": SSO_REQUIRED_CODE,
            "message_key": SSO_REQUIRED_CODE,
            "message": "Your organisation requires single sign-on. Use the SSO button to sign in.",
        },
    )


def warn_if_misconfigured(settings: Any, *, saml_idps: int = 0) -> None:
    """Startup hint: enforcing SSO with neither OIDC nor an enabled SAML IdP would lock these users out."""
    if enforced_domains(settings) and not getattr(settings, "oidc_enabled", False) and saml_idps <= 0:
        logger.warning(
            "SSO_ENFORCED_DOMAINS is set but OIDC is off and no SAML IdP is enabled: users on %s have no way "
            "to sign in except break-glass admins.",
            ", ".join(sorted(enforced_domains(settings))),
        )


async def count_enabled_saml_idps() -> int:
    """Enabled SAML IdPs, or 0 when the table is absent (SAML module not installed)."""
    try:
        from sqlalchemy import text

        from app.database import async_session_factory

        async with async_session_factory() as session:
            res = await session.execute(text("SELECT count(*) FROM oe_saml_idp WHERE enabled"))
            return int(res.scalar_one())
    except Exception:  # noqa: BLE001 - a startup hint must never block startup
        return 0
