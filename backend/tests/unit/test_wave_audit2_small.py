"""Regression coverage: saml describe(), file_references target types, norms_registry SQLite DDL."""

from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine, inspect
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.schema import CreateTable

from app.modules.file_references import schemas as fr
from app.modules.norms_registry.models import NormClause
from app.modules.saml import schemas as sch
from app.modules.saml.models import SamlIdentityProvider
from app.modules.saml.service import SamlService


# ── file_references: the closed type list and its regex never drift ─────────


def test_target_type_pattern_matches_allowed_list_exactly():
    body = fr._TARGET_TYPE_PATTERN
    assert "\n" not in body and "|document|dashboard" in body
    alts = set(re.fullmatch(r"\^\((.*)\)\$", body).group(1).split("|"))
    assert alts == set(fr.ALLOWED_TARGET_TYPES)


def _create(t):
    return fr.FileReferenceCreate(
        project_id=uuid.uuid4(), file_kind=_kind(), file_id="f1", target_type=t, target_id="x"
    )


def _kind():
    return re.findall(r"[a-z_]+", fr._FILE_KIND_PATTERN)[0]


@pytest.mark.parametrize("t", ["document", "dashboard", "rfi", "site_notice"])
def test_create_accepts_every_allowed_type(t):
    assert _create(t).target_type == t


@pytest.mark.parametrize("t", ["", "documents", "xdocument", "Document", "rfi|", "document|dashboard|x"])
def test_create_rejects_unknown_types(t):
    with pytest.raises(ValidationError):
        _create(t)


# ── norms_registry: schema probe on a metadata-only SQLite engine ───────────


def test_clause_table_ddl_on_sqlite_has_plain_text_search_vector():
    ddl = str(CreateTable(NormClause.__table__).compile(dialect=sqlite.dialect()))
    assert "search_vector TEXT" in ddl
    assert "GENERATED" not in ddl.upper() and "TSVECTOR" not in ddl.upper()


def test_clause_table_builds_on_sqlite_engine_and_postgres_ddl_unchanged():
    eng = create_engine("sqlite://")
    NormClause.__table__.create(eng)
    cols = {c["name"] for c in inspect(eng).get_columns(NormClause.__tablename__)}
    assert "search_vector" in cols
    pg = str(CreateTable(NormClause.__table__).compile(dialect=postgresql.dialect()))
    assert "TSVECTOR" in pg and "GENERATED ALWAYS AS" in pg


# ── saml: describe() summarises certificates, never echoes PEM ──────────────


def _pem(days: int, cn: str = "idp.test") -> str:
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])
    now = datetime.now(UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=days))
        .sign(key, hashes.SHA256())
    )
    return cert.public_bytes(serialization.Encoding.PEM).decode("ascii")


def _idp(certs):
    return SamlIdentityProvider(
        id=uuid.uuid4(),
        slug="corp",
        display_name="Corp",
        enabled=True,
        entity_id="https://idp.test/e",
        sso_url="https://idp.test/sso",
        certificates=certs,
        attribute_map={"email": "mail"},
        group_role_map={"g": "editor"},
        default_role="viewer",
        allow_admin_role=False,
        auto_create_users=True,
        link_by_email=True,
        allow_idp_initiated=False,
        require_signed_assertion=True,
        email_domains=["a.io"],
    )


def _svc():
    settings = SimpleNamespace(resolved_frontend_url="https://erp.test")
    return SamlService(session=None, settings=settings)


def test_describe_summarises_certs_and_does_not_leak_pem():
    pem = _pem(365)
    out = _svc().describe(_idp([pem]))
    assert len(out.certificates) == 1
    c = out.certificates[0]
    assert "idp.test" in c.subject and re.fullmatch(r"([0-9a-f]{2}:){31}[0-9a-f]{2}", c.fingerprint_sha256)
    assert out.warnings == []
    assert "BEGIN CERTIFICATE" not in out.model_dump_json()
    assert out.acs_url == "https://erp.test/api/v1/saml/corp/acs/"
    assert out.sp_metadata_url.endswith("/corp/metadata/")
    assert out.attribute_map == {"email": "mail"} and out.email_domains == ["a.io"]
    assert out.require_signed_assertion is True


def test_describe_flags_bad_and_expiring_certificates():
    out = _svc().describe(_idp(["not a pem", _pem(5)]))
    assert out.warnings == ["bad_certificate", "certificate_expiring"]
    assert len(out.certificates) == 1


def test_describe_with_no_certificates_is_empty_not_error():
    out = _svc().describe(_idp([]))
    assert out.certificates == [] and out.warnings == []
    out = _svc().describe(_idp(None))
    assert out.certificates == []


def test_describe_uses_custom_sp_entity_id():
    idp = _idp([])
    idp.sp_entity_id = "urn:custom"
    assert _svc().describe(idp).sp_entity == "urn:custom"
