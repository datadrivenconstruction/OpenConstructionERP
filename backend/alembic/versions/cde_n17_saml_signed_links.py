# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""SAML single sign-on and signed file links

Creates the SAML tables (IdPs, identity links, request state, replay cache, logins) and
the signed file link tables (per-file revocation nonce, one-time link uses).

Revision ID: cde_n17_saml_signed_links
Revises: vqlk01_quantity_link_inherit
Create Date: 2026-12-01
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.database import GUID

revision: str = "cde_n17_saml_signed_links"
down_revision: str | Sequence[str] | None = "vqlk01_quantity_link_inherit"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_USER = "oe_users_user"
_IDP = "oe_saml_idp"


def _base() -> list[sa.Column]:
    return [
        sa.Column("id", GUID(), primary_key=True, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    ]


def _fk(table: str, col: str, target: str) -> sa.Column:
    return sa.Column(
        col,
        GUID(),
        sa.ForeignKey(f"{target}.id", ondelete="CASCADE", name=f"fk_{table}_{col}_{target}"),
        nullable=False,
    )


def _tables() -> dict[str, tuple]:
    t = "oe_saml_identity"
    identity = (
        *_base(),
        _fk(t, "idp_id", _IDP),
        sa.Column("name_id", sa.String(500), nullable=False),
        _fk(t, "user_id", _USER),
        sa.Column("last_login_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("idp_id", "name_id", name="uq_saml_identity_idp_name_id"),
    )
    request = (
        *_base(),
        sa.Column("request_id", sa.String(64), nullable=False),
        _fk("oe_saml_request", "idp_id", _IDP),
        sa.Column("relay_state", sa.String(500), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("request_id", name="uq_oe_saml_request_request_id"),
    )
    replay = (
        *_base(),
        _fk("oe_saml_replay", "idp_id", _IDP),
        sa.Column("assertion_id", sa.String(255), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("idp_id", "assertion_id", name="uq_saml_replay_idp_assertion"),
    )
    t = "oe_saml_login"
    login = (
        *_base(),
        sa.Column("code_hash", sa.String(64), nullable=False),
        _fk(t, "idp_id", _IDP),
        _fk(t, "user_id", _USER),
        sa.Column("name_id", sa.String(500), nullable=False),
        sa.Column("session_index", sa.String(255), nullable=True),
        sa.Column("relay_state", sa.String(500), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("sid", sa.String(64), nullable=True),
        sa.UniqueConstraint("code_hash", name="uq_oe_saml_login_code_hash"),
    )
    nonce = (
        *_base(),
        sa.Column("file_kind", sa.String(50), nullable=False),
        sa.Column("file_id", sa.String(255), nullable=False),
        sa.Column("nonce", sa.String(64), nullable=False),
        sa.Column("rotated_by", sa.String(64), nullable=True),
        sa.UniqueConstraint("file_kind", "file_id", name="uq_file_links_nonce_file"),
    )
    use = (
        *_base(),
        sa.Column("jti", sa.String(64), nullable=False),
        sa.Column("file_kind", sa.String(50), nullable=False),
        sa.Column("file_id", sa.String(255), nullable=False),
        sa.Column("audience", sa.String(32), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("jti", name="uq_oe_file_links_use_jti"),
    )
    return {
        "oe_saml_identity": identity,
        "oe_saml_request": request,
        "oe_saml_replay": replay,
        "oe_saml_login": login,
        "oe_file_links_nonce": nonce,
        "oe_file_links_use": use,
    }


_INDEXES = (
    ("ix_oe_saml_identity_user_id", "oe_saml_identity", ["user_id"]),
    ("ix_saml_request_expires_at", "oe_saml_request", ["expires_at"]),
    ("ix_saml_replay_expires_at", "oe_saml_replay", ["expires_at"]),
    ("ix_saml_login_idp_name_id", "oe_saml_login", ["idp_id", "name_id"]),
    ("ix_oe_saml_login_sid", "oe_saml_login", ["sid"]),
)


def upgrade() -> None:
    tables = set(sa.inspect(op.get_bind()).get_table_names())
    if _IDP not in tables:
        false = sa.false()
        op.create_table(
            _IDP,
            *_base(),
            sa.Column("slug", sa.String(64), nullable=False),
            sa.Column("display_name", sa.String(255), nullable=False),
            sa.Column("enabled", sa.Boolean(), nullable=False, server_default=false),
            sa.Column("entity_id", sa.String(500), nullable=False),
            sa.Column("sso_url", sa.String(1000), nullable=False),
            sa.Column("slo_url", sa.String(1000), nullable=True),
            sa.Column("certificates", sa.JSON(), nullable=False, server_default="[]"),
            sa.Column("metadata_url", sa.String(1000), nullable=True),
            sa.Column("metadata_xml", sa.Text(), nullable=True),
            sa.Column("metadata_refreshed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("sp_entity_id", sa.String(500), nullable=True),
            sa.Column("name_id_format", sa.String(255), nullable=True),
            sa.Column("attribute_map", sa.JSON(), nullable=False, server_default="{}"),
            sa.Column("group_role_map", sa.JSON(), nullable=False, server_default="{}"),
            sa.Column("default_role", sa.String(20), nullable=False, server_default="viewer"),
            sa.Column("allow_admin_role", sa.Boolean(), nullable=False, server_default=false),
            sa.Column("auto_create_users", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("link_by_email", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("allow_idp_initiated", sa.Boolean(), nullable=False, server_default=false),
            sa.Column("require_signed_assertion", sa.Boolean(), nullable=False, server_default=false),
            sa.Column("email_domains", sa.JSON(), nullable=False, server_default="[]"),
            sa.UniqueConstraint("slug", name="uq_oe_saml_idp_slug"),
        )
    for name, cols in _tables().items():
        if name not in tables:
            op.create_table(name, *cols)
    insp = sa.inspect(op.get_bind())
    for ix, table, cols in _INDEXES:
        if ix not in {i["name"] for i in insp.get_indexes(table)}:
            op.create_index(ix, table, cols)


def downgrade() -> None:
    tables = set(sa.inspect(op.get_bind()).get_table_names())
    for name in (*reversed(list(_tables())), _IDP):
        if name in tables:
            op.drop_table(name)
