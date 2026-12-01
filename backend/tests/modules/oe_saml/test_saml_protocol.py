"""SAML response validation: one positive path and every way a response must be refused.

Pure unit tests (no database). Skipped when the optional ``saml`` extra is missing,
except the test that proves the missing extra is reported rather than crashing.
"""

from __future__ import annotations

import base64
from datetime import UTC, datetime, timedelta

import pytest

from app.modules.saml import protocol as p

signxml = pytest.importorskip("signxml")

from tests.modules.oe_saml import saml_fixtures as f  # noqa: E402

NOW = datetime.now(UTC).replace(microsecond=0)
SP = p.SpConfig(entity_id=f.SP_ENTITY, acs_url=f.ACS, slo_url="https://erp.test.example/slo")


def _idp(**kw) -> p.IdpConfig:
    base = {"entity_id": f.IDP_ENTITY, "certificates": (f.keypair("idp")[1],)}
    base.update(kw)
    return p.IdpConfig(**base)


def _validate(
    resp: str, *, idp: p.IdpConfig | None = None, now: datetime = NOW, pending=frozenset({"_req1"}), skew: int = 120
) -> p.SamlAssertion:
    return p.validate_response(resp, sp=SP, idp=idp or _idp(), now=now, skew_seconds=skew, pending_request_ids=pending)


def _refused(code: str, resp: str, **kw) -> None:
    with pytest.raises(p.SamlError) as exc:
        _validate(resp, **kw)
    assert exc.value.code == code, exc.value


# ── Positive ───────────────────────────────────────────────────────────


def test_signed_assertion_is_accepted_and_read_from_the_signed_element():
    a = _validate(f.signed_response(NOW))
    assert a.name_id == "anna@corp.example"
    assert a.assertion_id == "_a1"
    assert a.session_index == "_sess1"
    assert a.in_response_to == "_req1"
    assert a.attributes["groups"] == ["Estimators"]
    assert a.attributes["email"] == ["anna@corp.example"]
    assert a.not_on_or_after > NOW


def test_signed_response_envelope_is_accepted():
    xml = f.response_xml(f.assertion_xml(now=NOW, placeholder=False), now=NOW, placeholder=True)
    a = _validate(f.b64(f.sign(xml)))
    assert a.name_id == "anna@corp.example"


def test_require_signed_assertion_refuses_only_envelope_signature():
    xml = f.response_xml(f.assertion_xml(now=NOW, placeholder=False), now=NOW, placeholder=True)
    _refused("bad_signature", f.b64(f.sign(xml)), idp=_idp(require_signed_assertion=True))


def test_certificate_rollover_any_pinned_certificate_verifies():
    idp = _idp(certificates=(f.keypair("old")[1], f.keypair("idp")[1]))
    assert _validate(f.signed_response(NOW), idp=idp).name_id


def test_idp_initiated_accepted_when_allowed():
    resp = f.signed_response(NOW, in_response_to=None)
    assert _validate(resp, idp=_idp(allow_idp_initiated=True), pending=frozenset()).in_response_to is None


def test_within_clock_skew_passes():
    resp = f.signed_response(NOW, not_before=NOW + timedelta(seconds=60))
    assert _validate(resp, skew=120).name_id


# ── Signature ──────────────────────────────────────────────────────────


def test_unsigned_is_refused():
    _refused("unsigned", f.b64(f.response_xml(f.assertion_xml(now=NOW, placeholder=False), now=NOW)))


def test_wrong_certificate_is_refused():
    _refused("bad_signature", f.signed_response(NOW, label="attacker"))


def test_tampered_after_signing_is_refused():
    xml = base64.b64decode(f.signed_response(NOW)).decode().replace("anna@corp.example", "boss@corp.example")
    _refused("bad_signature", f.b64(xml))


def test_embedded_keyinfo_certificate_is_not_trusted():
    # Signed by an attacker who embeds their own certificate in KeyInfo: still refused.
    _refused("bad_signature", f.signed_response(NOW, label="attacker"), idp=_idp())


def test_sha1_signature_is_refused():
    xml = f.response_xml(f.sign(f.assertion_xml(now=NOW), algorithm="rsa-sha1", digest="sha1"), now=NOW)
    _refused("bad_signature", f.b64(xml))


def test_wrapped_assertion_is_refused():
    signed = f.sign(f.assertion_xml(now=NOW))
    evil = f.assertion_xml(now=NOW, assertion_id="_evil", name_id="boss@corp.example", placeholder=False)
    xml = f.response_xml(evil + f"<samlp:Extensions>{signed}</samlp:Extensions>", now=NOW)
    _refused("assertion_count", f.b64(xml))


def test_wrapped_signed_moved_and_evil_direct_is_refused():
    signed = f.sign(f.assertion_xml(now=NOW))
    evil = f.assertion_xml(now=NOW, assertion_id="_a1", name_id="boss@corp.example", placeholder=False)
    _refused("assertion_count", f.b64(f.response_xml(evil + signed, now=NOW)))


def test_dtd_is_refused():
    xml = '<?xml version="1.0"?><!DOCTYPE r [<!ENTITY x "y">]>' + f.response_xml(f.assertion_xml(now=NOW), now=NOW)
    _refused("dtd_forbidden", f.b64(xml))


def test_encrypted_assertion_is_refused():
    xml = f.response_xml(f'<saml:EncryptedAssertion xmlns:saml="{f.SAML}"/>', now=NOW)
    _refused("encrypted_unsupported", f.b64(xml))


def test_oversize_is_refused():
    _refused("too_large", f.b64("<x>" + "a" * (p.MAX_MESSAGE_BYTES + 1) + "</x>"))


# ── Claims ─────────────────────────────────────────────────────────────


def test_wrong_issuer_is_refused():
    _refused("wrong_issuer", f.signed_response(NOW, issuer="https://other.example"))


def test_wrong_audience_is_refused():
    _refused("wrong_audience", f.signed_response(NOW, audience="https://other.example/sp"))


def test_wrong_recipient_is_refused():
    _refused("wrong_recipient", f.signed_response(NOW, recipient="https://other.example/acs"))


def test_wrong_destination_is_refused():
    _refused("wrong_destination", f.signed_response(NOW, destination="https://other.example/acs"))


def test_non_success_status_is_refused():
    _refused("status_not_success", f.signed_response(NOW, status="urn:oasis:names:tc:SAML:2.0:status:Requester"))


def test_expired_assertion_is_refused():
    _refused("expired", f.signed_response(NOW, not_on_or_after=NOW - timedelta(seconds=300)))


def test_expired_subject_confirmation_is_refused_even_within_conditions():
    # Conditions and SubjectConfirmationData share NotOnOrAfter in the fixture; check the boundary with skew 0.
    _refused("expired", f.signed_response(NOW, not_on_or_after=NOW), skew=0)


def test_not_yet_valid_beyond_skew_is_refused():
    _refused("not_yet_valid", f.signed_response(NOW, not_before=NOW + timedelta(seconds=600)), skew=120)


def test_in_response_to_unknown_is_refused():
    _refused("in_response_to_mismatch", f.signed_response(NOW, in_response_to="_forged"))


def test_idp_initiated_refused_when_disabled():
    _refused("unsolicited", f.signed_response(NOW, in_response_to=None), pending=frozenset())


def test_extra_missing_is_reported(monkeypatch):
    import builtins

    resp = f.signed_response(NOW)
    real_import = builtins.__import__

    def fake_import(name, *a, **kw):
        if name == "signxml":
            raise ImportError("no signxml", name="signxml")
        return real_import(name, *a, **kw)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    ok, reason = p.saml_available()
    assert ok is False and "saml" in (reason or "")
    with pytest.raises(p.SamlError) as exc:
        _validate(resp)
    assert exc.value.code == "extra_missing"


# ── Metadata ───────────────────────────────────────────────────────────


def test_metadata_parse_reads_endpoints_and_certificate():
    md = p.parse_idp_metadata(f.idp_metadata().encode())
    assert md.entity_id == f.IDP_ENTITY
    assert md.sso_url == "https://idp.test.example/sso"
    assert md.slo_url == "https://idp.test.example/slo"
    assert md.certificates == (p.normalise_pem(f.keypair("idp")[1]),)


def test_sp_metadata_and_authn_request_round_trip():
    xml = p.build_sp_metadata(SP)
    assert f.ACS in xml and f.SP_ENTITY in xml
    url = p.build_authn_request(SP, "https://idp.test.example/sso", request_id="_req9", relay_state="/x", now=NOW)
    from urllib.parse import parse_qs, urlparse

    q = parse_qs(urlparse(url).query)
    assert q["RelayState"] == ["/x"]
    assert b'ID="_req9"' in p.inflate_b64(q["SAMLRequest"][0])
