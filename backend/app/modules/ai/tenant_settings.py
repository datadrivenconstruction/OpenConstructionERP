# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Instance-wide AI defaults with a per-user override (R16).

A user who saved their own key keeps using it. A user with none falls back to the instance
default an admin configured here, so a firm can pay for one Azure OpenAI deployment and every
estimator gets AI without handling a key. No vendor key ships with the product: an empty
tenant row and an empty user row mean "not configured", reported as such.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.crypto import decrypt_secret, encrypt_secret
from app.modules.ai.ai_client import (
    AZURE_DEFAULT_API_VERSION,
    DEFAULT_MODELS,
    SELF_HOSTED_PROVIDERS,
    azure_settings,
    call_ai,
    normalise_azure_endpoint,
    resolve_provider_key_model,
)
from app.modules.ai.models import AITenantSettings
from app.modules.ai.repository import AISettingsRepository

SCOPE = "default"
# Self-hosted runtimes need a per-user endpoint, so they are not offered as an instance default.
TENANT_PROVIDERS = tuple(p for p in DEFAULT_MODELS if p not in SELF_HOSTED_PROVIDERS)


class AINotConfiguredError(ValueError):
    """Neither the user nor the instance has a usable provider and key."""


@dataclass
class ResolvedAI:
    provider: str
    api_key: str
    model: str | None
    base_url: str | None
    api_version: str | None
    source: str  # "user" | "tenant"
    cost_cap_usd: float | None = None

    def call_kwargs(self) -> dict[str, Any]:
        out: dict[str, Any] = {"provider": self.provider, "api_key": self.api_key, "model": self.model}
        if self.provider == "azure_openai":
            out["base_url"] = self.base_url
            out["azure_api_version"] = self.api_version
        return out


async def get_tenant_row(session: AsyncSession) -> AITenantSettings | None:
    res = await session.execute(select(AITenantSettings).where(AITenantSettings.scope == SCOPE))
    return res.scalar_one_or_none()


def tenant_view(row: AITenantSettings | None) -> dict[str, Any]:
    """The row as the UI sees it: the key is reduced to a flag."""
    if row is None:
        return {
            "provider": "",
            "model": "",
            "azure_endpoint": "",
            "azure_api_version": AZURE_DEFAULT_API_VERSION,
            "cost_cap_usd": None,
            "api_key_set": False,
            "configured": False,
            "providers": list(TENANT_PROVIDERS),
        }
    return {
        "provider": row.provider,
        "model": row.model,
        "azure_endpoint": row.azure_endpoint,
        "azure_api_version": row.azure_api_version or AZURE_DEFAULT_API_VERSION,
        "cost_cap_usd": row.cost_cap_usd,
        "api_key_set": bool(row.api_key),
        "configured": bool(row.provider and row.api_key),
        "providers": list(TENANT_PROVIDERS),
    }


def validate_tenant_input(provider: str, model: str, azure_endpoint: str) -> str | None:
    """Return an error code, or ``None`` when the combination is saveable."""
    if provider and provider not in TENANT_PROVIDERS:
        return "provider_unknown"
    if provider == "azure_openai":
        if not model.strip():
            return "azure_deployment_missing"
        try:
            normalise_azure_endpoint(azure_endpoint)
        except ValueError:
            return "azure_endpoint_invalid"
    return None


async def save_tenant_settings(
    session: AsyncSession,
    *,
    user_id: str,
    provider: str,
    model: str,
    api_key: str | None,
    azure_endpoint: str,
    azure_api_version: str,
    cost_cap_usd: float | None,
) -> AITenantSettings:
    """Create or update the single instance row. ``api_key=None`` keeps the stored key."""
    row = await get_tenant_row(session)
    if row is None:
        row = AITenantSettings(scope=SCOPE)
        session.add(row)
    row.provider = provider
    row.model = model.strip()
    row.azure_endpoint = normalise_azure_endpoint(azure_endpoint) if provider == "azure_openai" else ""
    row.azure_api_version = azure_api_version.strip() if provider == "azure_openai" else ""
    row.cost_cap_usd = cost_cap_usd
    row.updated_by = user_id
    if api_key is not None:
        row.api_key = encrypt_secret(api_key) if api_key else None
    await session.flush()
    return row


def _tenant_resolved(row: AITenantSettings | None) -> ResolvedAI | None:
    if row is None or not row.provider or not row.api_key:
        return None
    key = decrypt_secret(row.api_key) or ""
    if not key:
        return None
    model = row.model or DEFAULT_MODELS.get(row.provider) or None
    return ResolvedAI(
        provider=row.provider,
        api_key=key,
        model=model,
        base_url=row.azure_endpoint or None,
        api_version=row.azure_api_version or None,
        source="tenant",
        cost_cap_usd=row.cost_cap_usd,
    )


async def resolve_for_user(session: AsyncSession, user_id: str) -> ResolvedAI:
    """The user's own provider when they have one, else the instance default."""
    tenant = await get_tenant_row(session)
    cap = tenant.cost_cap_usd if tenant is not None else None
    settings = await AISettingsRepository(session).get_by_user_id(uuid.UUID(user_id))
    try:
        provider, key, model = resolve_provider_key_model(settings)
    except ValueError:
        resolved = _tenant_resolved(tenant)
        if resolved is None:
            raise AINotConfiguredError("ai_not_configured") from None
        return resolved
    if provider == "azure_openai":
        az = azure_settings(getattr(settings, "metadata_", None))
        return ResolvedAI(provider, key, model, az.get("endpoint"), az.get("api_version"), "user", cap)
    return ResolvedAI(provider, key, model, None, None, "user", cap)


async def test_connection(resolved: ResolvedAI) -> dict[str, Any]:
    """One minimal call. Returns ``{ok, latency_ms, error}``; never raises and never echoes the key."""
    start = time.monotonic()
    try:
        await call_ai(
            system="Reply with the word ok.",
            prompt="ping",
            max_tokens=16,
            recover=False,
            **resolved.call_kwargs(),
        )
    except Exception as exc:  # noqa: BLE001 - the user needs the reason, whatever the transport raised
        return {"ok": False, "latency_ms": int((time.monotonic() - start) * 1000), "error": _reason(exc)}
    return {"ok": True, "latency_ms": int((time.monotonic() - start) * 1000), "error": None}


def _reason(exc: Exception) -> str:
    """A short machine code for the UI; the raw provider text is not forwarded."""
    status = getattr(getattr(exc, "response", None), "status_code", None)
    if status in (401, 403):
        return "key_invalid"
    if status == 429:
        return "quota_exceeded"
    if status == 404:
        return "model_or_deployment_not_found"
    if isinstance(exc, ValueError):
        low = str(exc).lower()
        if "api key" in low or "unauthor" in low:
            return "key_invalid"
        if "quota" in low or "rate" in low:
            return "quota_exceeded"
        if "endpoint" in low or "deployment" in low:
            return "endpoint_invalid"
    return "provider_unreachable"
