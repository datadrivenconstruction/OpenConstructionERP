# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""SAML ORM models.

Tables:
    oe_saml_idp       - one configured identity provider (metadata, certificates, mapping)
    oe_saml_identity  - (IdP, NameID) -> user link; the users table stays IdP-neutral
    oe_saml_request   - AuthnRequest ids this SP sent, for InResponseTo checks
    oe_saml_replay    - assertion ids already consumed (unique per IdP) until they expire
    oe_saml_login     - one-time code handed from the ACS to the browser, then the session
                        it opened (for single logout)
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Index, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.database import GUID, Base


class SamlIdentityProvider(Base):
    """A SAML IdP an admin connected, by metadata URL or uploaded XML."""

    __tablename__ = "oe_saml_idp"

    slug: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    display_name: Mapped[str] = mapped_column(String(255), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    entity_id: Mapped[str] = mapped_column(String(500), nullable=False)
    sso_url: Mapped[str] = mapped_column(String(1000), nullable=False)
    slo_url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    certificates: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    metadata_url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    metadata_xml: Mapped[str | None] = mapped_column(Text, nullable=True)
    metadata_refreshed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    sp_entity_id: Mapped[str | None] = mapped_column(String(500), nullable=True)
    name_id_format: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # {"email": "email,mail", "name": "displayName", "groups": "groups,memberOf"}
    attribute_map: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    # {"<group value>": "editor", ...}, same semantics as OIDC_GROUP_ROLE_MAP
    group_role_map: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    default_role: Mapped[str] = mapped_column(String(20), nullable=False, default="viewer")
    allow_admin_role: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    auto_create_users: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    link_by_email: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    allow_idp_initiated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    require_signed_assertion: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    email_domains: Mapped[list] = mapped_column(JSON, nullable=False, default=list)


class SamlIdentity(Base):
    """Which user a NameID of one IdP signs in as."""

    __tablename__ = "oe_saml_identity"
    __table_args__ = (UniqueConstraint("idp_id", "name_id", name="uq_saml_identity_idp_name_id"),)

    idp_id: Mapped[uuid.UUID] = mapped_column(GUID(), ForeignKey("oe_saml_idp.id", ondelete="CASCADE"), nullable=False)
    name_id: Mapped[str] = mapped_column(String(500), nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("oe_users_user.id", ondelete="CASCADE"), nullable=False, index=True
    )
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class SamlRequest(Base):
    """An AuthnRequest in flight; consumed by the response that answers it."""

    __tablename__ = "oe_saml_request"
    __table_args__ = (Index("ix_saml_request_expires_at", "expires_at"),)

    request_id: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    idp_id: Mapped[uuid.UUID] = mapped_column(GUID(), ForeignKey("oe_saml_idp.id", ondelete="CASCADE"), nullable=False)
    relay_state: Mapped[str | None] = mapped_column(String(500), nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class SamlAssertionReplay(Base):
    """An assertion already used; a second response with the same id is a replay."""

    __tablename__ = "oe_saml_replay"
    __table_args__ = (
        UniqueConstraint("idp_id", "assertion_id", name="uq_saml_replay_idp_assertion"),
        Index("ix_saml_replay_expires_at", "expires_at"),
    )

    idp_id: Mapped[uuid.UUID] = mapped_column(GUID(), ForeignKey("oe_saml_idp.id", ondelete="CASCADE"), nullable=False)
    assertion_id: Mapped[str] = mapped_column(String(255), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class SamlLogin(Base):
    """ACS -> browser hand-off code, later the record of the session it opened."""

    __tablename__ = "oe_saml_login"
    __table_args__ = (Index("ix_saml_login_idp_name_id", "idp_id", "name_id"),)

    code_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    idp_id: Mapped[uuid.UUID] = mapped_column(GUID(), ForeignKey("oe_saml_idp.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("oe_users_user.id", ondelete="CASCADE"), nullable=False
    )
    name_id: Mapped[str] = mapped_column(String(500), nullable=False)
    session_index: Mapped[str | None] = mapped_column(String(255), nullable=True)
    relay_state: Mapped[str | None] = mapped_column(String(500), nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    sid: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
