# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""SAML request and response schemas."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Role = Literal["admin", "manager", "editor", "viewer"]


class PublicIdp(BaseModel):
    """What the login page shows for one IdP."""

    slug: str
    display_name: str
    email_domains: list[str] = Field(default_factory=list)


class SamlStatus(BaseModel):
    """Whether SAML can run, and which IdPs offer a sign-in button."""

    available: bool
    reason: str | None = None
    idps: list[PublicIdp] = Field(default_factory=list)


class IdpBase(BaseModel):
    """Fields an admin edits."""

    display_name: str | None = Field(default=None, max_length=255)
    enabled: bool | None = None
    entity_id: str | None = Field(default=None, max_length=500)
    sso_url: str | None = Field(default=None, max_length=1000)
    slo_url: str | None = Field(default=None, max_length=1000)
    certificates: list[str] | None = None
    metadata_url: str | None = Field(default=None, max_length=1000)
    metadata_xml: str | None = Field(default=None, max_length=512 * 1024)
    sp_entity_id: str | None = Field(default=None, max_length=500)
    name_id_format: str | None = Field(default=None, max_length=255)
    attribute_map: dict[str, str] | None = None
    group_role_map: dict[str, Role] | None = None
    default_role: Role | None = None
    allow_admin_role: bool | None = None
    auto_create_users: bool | None = None
    link_by_email: bool | None = None
    # Link an existing account only when the IdP states the e-mail is verified (Entra ID: xms_edov).
    link_verified_email_only: bool | None = None
    allow_idp_initiated: bool | None = None
    require_signed_assertion: bool | None = None
    email_domains: list[str] | None = None


class IdpCreate(IdpBase):
    """New IdP: a slug and a name; endpoints may come from metadata."""

    slug: str = Field(min_length=2, max_length=63)
    display_name: str = Field(min_length=1, max_length=255)


class IdpUpdate(IdpBase):
    """Partial update."""


class CertificateInfo(BaseModel):
    """A pinned certificate, summarised for the admin."""

    subject: str
    not_after: datetime
    fingerprint_sha256: str


class IdpOut(BaseModel):
    """IdP as the admin UI sees it (certificates summarised, not echoed in full)."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    slug: str
    display_name: str
    enabled: bool
    entity_id: str
    sso_url: str
    slo_url: str | None
    metadata_url: str | None
    metadata_refreshed_at: datetime | None
    sp_entity_id: str | None
    name_id_format: str | None
    attribute_map: dict[str, str]
    group_role_map: dict[str, str]
    default_role: str
    allow_admin_role: bool
    auto_create_users: bool
    link_by_email: bool
    link_verified_email_only: bool = False
    allow_idp_initiated: bool
    require_signed_assertion: bool
    email_domains: list[str]
    certificates: list[CertificateInfo] = Field(default_factory=list)
    sp_metadata_url: str = ""
    acs_url: str = ""
    sp_entity: str = ""
    warnings: list[str] = Field(default_factory=list)


class AdminStatus(BaseModel):
    """Admin overview: extra installed, clock skew, IdPs."""

    available: bool
    reason: str | None
    clock_skew_seconds: int
    idps: list[IdpOut]
    # The OpenID Connect provider comes from the environment (OIDC_*); shown so the admin sees
    # whether it links existing accounts only by verified e-mail.
    oidc_enabled: bool = False
    oidc_link_verified_email_only: bool = False


class ExchangeRequest(BaseModel):
    """The one-time code the ACS put in the callback URL."""

    code: str = Field(min_length=16, max_length=128)


class LogoutResponse(BaseModel):
    """Where to send the browser to finish single logout at the IdP, if anywhere."""

    redirect_url: str | None = None


class ExchangeResponse(BaseModel):
    """Local tokens for a finished SAML sign-in and the page to land on."""

    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int
    redirect_to: str | None = None
