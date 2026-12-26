# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""SAML 2.0 service provider protocol: pure functions, no database.

The XML signature check is delegated to ``signxml`` (pure Python over ``lxml`` and
``cryptography``), installed with the optional extra ``openconstructionerp[saml]``.
Nothing here imports it at module load, so the platform starts without the extra and
:func:`saml_available` reports why SAML is off.

Security rules enforced by :func:`validate_response`:

* parser hardening: size cap, any DTD or entity declaration refused, no network;
* the document holds exactly one ``Assertion`` and no ``EncryptedAssertion``;
* the signature is checked only against certificates pinned in the IdP config (the
  ``KeyInfo`` carried by the message is ignored); SHA-1 signatures and digests are refused;
* every value is read from the element the verifier returned as signed, never from the
  raw document, which defeats signature wrapping;
* Issuer, Audience, Recipient, Destination, Status, NotBefore / NotOnOrAfter (with a
  clock skew) and InResponseTo are all checked. Replay protection is the caller's job
  because it needs the database: :class:`SamlAssertion` carries the id and the expiry.
"""

from __future__ import annotations

import base64
import secrets
import zlib
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import quote, urlencode
from xml.sax.saxutils import escape, quoteattr

SAMLP = "urn:oasis:names:tc:SAML:2.0:protocol"
SAML = "urn:oasis:names:tc:SAML:2.0:assertion"
DS = "http://www.w3.org/2000/09/xmldsig#"
MD = "urn:oasis:names:tc:SAML:2.0:metadata"
BINDING_REDIRECT = "urn:oasis:names:tc:SAML:2.0:bindings:HTTP-Redirect"
BINDING_POST = "urn:oasis:names:tc:SAML:2.0:bindings:HTTP-POST"
STATUS_SUCCESS = "urn:oasis:names:tc:SAML:2.0:status:Success"
BEARER = "urn:oasis:names:tc:SAML:2.0:cm:bearer"
NAMEID_UNSPECIFIED = "urn:oasis:names:tc:SAML:1.1:nameid-format:unspecified"
NAMEID_EMAIL = "urn:oasis:names:tc:SAML:1.1:nameid-format:emailAddress"
MAX_MESSAGE_BYTES = 512 * 1024

RSA_SHA256 = "http://www.w3.org/2001/04/xmldsig-more#rsa-sha256"


class SamlError(Exception):
    """A refused SAML message. ``code`` is stable and becomes an i18n key ``saml.errors.<code>``."""

    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.code = code


def saml_available() -> tuple[bool, str | None]:
    """Whether the optional ``saml`` extra is installed; the reason when it is not."""
    try:
        import lxml.etree  # noqa: F401
        import signxml  # noqa: F401
    except ImportError as exc:
        from app.core.self_upgrade import DESKTOP_NO_EXTRA, repair_hint

        return False, repair_hint(
            f"SAML needs the optional extra: pip install 'openconstructionerp[saml]' ({exc.name} missing)",
            DESKTOP_NO_EXTRA,
        )
    return True, None


def _require() -> None:
    ok, reason = saml_available()
    if not ok:
        raise SamlError("extra_missing", reason or "")


@dataclass(frozen=True)
class SpConfig:
    """This service provider as one IdP sees it."""

    entity_id: str
    acs_url: str
    slo_url: str


@dataclass(frozen=True)
class IdpConfig:
    """What the validator needs to trust one IdP."""

    entity_id: str
    certificates: tuple[str, ...]
    allow_idp_initiated: bool = False
    require_signed_assertion: bool = False


@dataclass(frozen=True)
class IdpMetadata:
    """The parts of IdP metadata the platform uses."""

    entity_id: str
    sso_url: str
    slo_url: str | None
    certificates: tuple[str, ...]


@dataclass
class SamlAssertion:
    """A validated assertion. ``attributes`` maps attribute Name (and FriendlyName) to values."""

    assertion_id: str
    issuer: str
    name_id: str
    name_id_format: str | None
    session_index: str | None
    in_response_to: str | None
    not_on_or_after: datetime
    attributes: dict[str, list[str]] = field(default_factory=dict)


# ── XML helpers ─────────────────────────────────────────────────────────────


def _parse(data: bytes) -> Any:
    """Parse untrusted XML: size cap, no DTD, no entities, no network."""
    _require()
    from lxml import etree

    if len(data) > MAX_MESSAGE_BYTES:
        raise SamlError("too_large", "SAML message exceeds the size limit.")
    head = data.lower()
    if b"<!doctype" in head or b"<!entity" in head:
        raise SamlError("dtd_forbidden", "SAML messages must not carry a DTD.")
    parser = etree.XMLParser(
        resolve_entities=False, no_network=True, load_dtd=False, dtd_validation=False, huge_tree=False
    )
    try:
        root = etree.fromstring(data, parser=parser)
    except etree.XMLSyntaxError as exc:
        raise SamlError("malformed", "SAML message is not well-formed XML.") from exc
    if root.getroottree().docinfo.doctype:
        raise SamlError("dtd_forbidden", "SAML messages must not carry a DTD.")
    return root


def _text(el: Any) -> str:
    """Element text with comments ignored, so ``a<!---->b`` cannot split a NameID."""
    if el is None:
        return ""
    from lxml import etree

    return "".join(t for t in el.xpath("text()") if not isinstance(t, etree._Comment)).strip()


def _q(ns: str, tag: str) -> str:
    return f"{{{ns}}}{tag}"


def parse_instant(value: str | None) -> datetime | None:
    """xs:dateTime as an aware UTC datetime (``Z`` and fractions accepted)."""
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError as exc:
        raise SamlError("malformed", f"Bad timestamp {value[:40]!r}.") from exc
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def _instant(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def new_id() -> str:
    """An NCName-safe message id."""
    return "_" + secrets.token_hex(20)


def normalise_pem(cert: str) -> str:
    """Accept PEM or bare base64 DER (as found in metadata) and return PEM; reject junk."""
    from cryptography import x509

    body = "".join(line.strip() for line in cert.strip().splitlines() if line.strip() and "CERTIFICATE" not in line)
    pem = "-----BEGIN CERTIFICATE-----\n"
    pem += "\n".join(body[i : i + 64] for i in range(0, len(body), 64))
    pem += "\n-----END CERTIFICATE-----\n"
    try:
        x509.load_pem_x509_certificate(pem.encode("ascii"))
    except (ValueError, UnicodeEncodeError) as exc:
        raise SamlError("bad_certificate", "Not a valid X.509 certificate.") from exc
    return pem


def certificate_not_after(cert: str) -> datetime:
    """Expiry of a PEM certificate."""
    from cryptography import x509

    return x509.load_pem_x509_certificate(cert.encode("ascii")).not_valid_after_utc


# ── Metadata ────────────────────────────────────────────────────────────────


def parse_idp_metadata(xml: bytes, *, entity_id: str | None = None) -> IdpMetadata:
    """Read entity id, SSO / SLO endpoints and signing certificates from IdP metadata."""
    root = _parse(xml)
    if root.tag == _q(MD, "EntitiesDescriptor"):
        candidates = root.findall(_q(MD, "EntityDescriptor"))
        if entity_id:
            candidates = [c for c in candidates if c.get("entityID") == entity_id]
        if len(candidates) != 1:
            raise SamlError("metadata_ambiguous", "Metadata lists several entities; name the one to use.")
        root = candidates[0]
    if root.tag != _q(MD, "EntityDescriptor"):
        raise SamlError("metadata_invalid", "Not SAML 2.0 metadata.")
    idp = root.find(_q(MD, "IDPSSODescriptor"))
    if idp is None:
        raise SamlError("metadata_invalid", "Metadata has no IdP role.")
    sso = next(
        (s.get("Location") for s in idp.findall(_q(MD, "SingleSignOnService")) if s.get("Binding") == BINDING_REDIRECT),
        None,
    )
    if not sso:
        raise SamlError("metadata_invalid", "IdP metadata has no HTTP-Redirect single sign-on endpoint.")
    slo = next(
        (s.get("Location") for s in idp.findall(_q(MD, "SingleLogoutService")) if s.get("Binding") == BINDING_REDIRECT),
        None,
    )
    certs: list[str] = []
    for kd in idp.findall(_q(MD, "KeyDescriptor")):
        if kd.get("use") not in (None, "signing"):
            continue
        for c in kd.iter(_q(DS, "X509Certificate")):
            pem = normalise_pem(_text(c))
            if pem not in certs:
                certs.append(pem)
    if not certs:
        raise SamlError("metadata_invalid", "IdP metadata has no signing certificate.")
    return IdpMetadata(entity_id=root.get("entityID") or "", sso_url=sso, slo_url=slo, certificates=tuple(certs))


def build_sp_metadata(sp: SpConfig, *, name_id_format: str = NAMEID_UNSPECIFIED) -> str:
    """SP metadata: entity id, POST ACS, Redirect SLO. Signed requests are not offered."""
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<md:EntityDescriptor xmlns:md="{MD}" entityID={quoteattr(sp.entity_id)}>'
        f'<md:SPSSODescriptor AuthnRequestsSigned="false" WantAssertionsSigned="true" '
        f'protocolSupportEnumeration="{SAMLP}">'
        f'<md:SingleLogoutService Binding="{BINDING_REDIRECT}" Location={quoteattr(sp.slo_url)}/>'
        f"<md:NameIDFormat>{escape(name_id_format)}</md:NameIDFormat>"
        f'<md:AssertionConsumerService Binding="{BINDING_POST}" Location={quoteattr(sp.acs_url)} index="0" '
        'isDefault="true"/>'
        "</md:SPSSODescriptor></md:EntityDescriptor>"
    )


# ── Redirect binding ────────────────────────────────────────────────────────


def _deflate_b64(xml: str) -> str:
    comp = zlib.compressobj(9, zlib.DEFLATED, -15)
    return base64.b64encode(comp.compress(xml.encode("utf-8")) + comp.flush()).decode("ascii")


def inflate_b64(value: str) -> bytes:
    """Decode a Redirect-binding message (base64 + raw deflate), bounded in size."""
    try:
        raw = base64.b64decode(value, validate=False)
        d = zlib.decompressobj(-15)
        out = d.decompress(raw, MAX_MESSAGE_BYTES + 1)
    except (ValueError, zlib.error) as exc:
        raise SamlError("malformed", "Undecodable redirect message.") from exc
    if len(out) > MAX_MESSAGE_BYTES:
        raise SamlError("too_large", "SAML message exceeds the size limit.")
    return out


def _redirect(url: str, param: str, xml: str, relay_state: str | None) -> str:
    query = {param: _deflate_b64(xml)}
    if relay_state:
        query["RelayState"] = relay_state
    return url + ("&" if "?" in url else "?") + urlencode(query, quote_via=quote)


def build_authn_request(
    sp: SpConfig,
    sso_url: str,
    *,
    request_id: str,
    relay_state: str | None,
    now: datetime,
    name_id_format: str = NAMEID_UNSPECIFIED,
) -> str:
    """Redirect URL that starts SP-initiated login."""
    xml = (
        f'<samlp:AuthnRequest xmlns:samlp="{SAMLP}" xmlns:saml="{SAML}" ID="{request_id}" Version="2.0" '
        f'IssueInstant="{_instant(now)}" Destination={quoteattr(sso_url)} ProtocolBinding="{BINDING_POST}" '
        f"AssertionConsumerServiceURL={quoteattr(sp.acs_url)}>"
        f"<saml:Issuer>{escape(sp.entity_id)}</saml:Issuer>"
        f'<samlp:NameIDPolicy Format={quoteattr(name_id_format)} AllowCreate="true"/>'
        "</samlp:AuthnRequest>"
    )
    return _redirect(sso_url, "SAMLRequest", xml, relay_state)


def build_logout_request(
    sp: SpConfig,
    slo_url: str,
    *,
    name_id: str,
    session_index: str | None,
    now: datetime,
    relay_state: str | None = None,
) -> str:
    """Redirect URL for SP-initiated single logout (unsigned; best effort)."""
    si = f"<samlp:SessionIndex>{escape(session_index)}</samlp:SessionIndex>" if session_index else ""
    xml = (
        f'<samlp:LogoutRequest xmlns:samlp="{SAMLP}" xmlns:saml="{SAML}" ID="{new_id()}" Version="2.0" '
        f'IssueInstant="{_instant(now)}" Destination={quoteattr(slo_url)}>'
        f"<saml:Issuer>{escape(sp.entity_id)}</saml:Issuer><saml:NameID>{escape(name_id)}</saml:NameID>{si}"
        "</samlp:LogoutRequest>"
    )
    return _redirect(slo_url, "SAMLRequest", xml, relay_state)


def build_logout_response(
    sp: SpConfig, slo_url: str, *, in_response_to: str, now: datetime, relay_state: str | None = None
) -> str:
    """Redirect URL answering an IdP-initiated LogoutRequest."""
    xml = (
        f'<samlp:LogoutResponse xmlns:samlp="{SAMLP}" xmlns:saml="{SAML}" ID="{new_id()}" Version="2.0" '
        f'IssueInstant="{_instant(now)}" Destination={quoteattr(slo_url)} InResponseTo={quoteattr(in_response_to)}>'
        f"<saml:Issuer>{escape(sp.entity_id)}</saml:Issuer>"
        f'<samlp:Status><samlp:StatusCode Value="{STATUS_SUCCESS}"/></samlp:Status>'
        "</samlp:LogoutResponse>"
    )
    return _redirect(slo_url, "SAMLResponse", xml, relay_state)


_REDIRECT_PARAMS = frozenset({"SAMLRequest", "SAMLResponse", "RelayState", "SigAlg", "Signature"})


def verify_redirect_signature(raw_query: str, idp: IdpConfig) -> tuple[str, str | None]:
    """Check a Redirect-binding signature over the raw query string (SAML bindings 3.4.4.1).

    Returns the decoded message and relay state the signature covers. Use these, never a second
    parse of the query: two parsers may pick different values of a repeated parameter.
    """
    from urllib.parse import unquote_plus

    from cryptography import x509
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding

    parts: dict[str, str] = {}
    for pair in raw_query.split("&"):
        k, _, v = pair.partition("=")
        name = unquote_plus(k)
        if name in _REDIRECT_PARAMS and (name != k or name in parts):
            raise SamlError("malformed", "A SAML parameter is repeated or its name is encoded.")
        parts[name] = v
    if "SAMLRequest" in parts and "SAMLResponse" in parts:
        raise SamlError("malformed", "The query carries two SAML messages.")
    sig_alg = unquote_plus(parts.get("SigAlg", ""))
    algs = {RSA_SHA256: hashes.SHA256()}
    if "Signature" not in parts or sig_alg not in algs:
        raise SamlError("unsigned", "Logout message is not signed with an accepted algorithm.")
    msg_key = "SAMLRequest" if "SAMLRequest" in parts else "SAMLResponse"
    signed = f"{msg_key}={parts.get(msg_key, '')}"
    if "RelayState" in parts:
        signed += f"&RelayState={parts['RelayState']}"
    signed += f"&SigAlg={parts['SigAlg']}"
    try:
        signature = base64.b64decode(unquote_plus(parts["Signature"]))
    except ValueError as exc:
        raise SamlError("bad_signature", "Undecodable signature.") from exc
    for pem in idp.certificates:
        key = x509.load_pem_x509_certificate(pem.encode("ascii")).public_key()
        try:
            key.verify(signature, signed.encode("ascii"), padding.PKCS1v15(), algs[sig_alg])  # type: ignore[union-attr,call-arg]
            relay_state = unquote_plus(parts["RelayState"]) if "RelayState" in parts else None
            return unquote_plus(parts.get(msg_key, "")), relay_state
        except (InvalidSignature, TypeError, AttributeError):
            continue
    raise SamlError("bad_signature", "Signature does not match any configured IdP certificate.")


# ── Response validation ─────────────────────────────────────────────────────


def _verify_signed(data: bytes, location: str, idp: IdpConfig) -> Any:
    """Verify one enveloped signature at ``location`` against pinned certs; return the signed element."""
    from signxml import SignatureConfiguration, XMLVerifier

    # signxml's defaults already exclude every SHA-1 signature method and digest.
    config = SignatureConfiguration(location=location, expect_references=1, ignore_ambiguous_key_info=True)
    last: Exception | None = None
    for cert in idp.certificates:
        try:
            result = XMLVerifier().verify(data, x509_cert=cert, expect_config=config)
        except Exception as exc:  # noqa: BLE001 - any verifier failure means "not trusted"
            last = exc
            continue
        signed = result.signed_xml  # type: ignore[union-attr]
        if signed is None:
            raise SamlError("bad_signature", "Signature does not cover an element.")
        return signed
    raise SamlError("bad_signature", "Signature does not match any configured IdP certificate.") from last


def _has_child_signature(el: Any) -> bool:
    return el.find(_q(DS, "Signature")) is not None


def validate_response(
    saml_response_b64: str,
    *,
    sp: SpConfig,
    idp: IdpConfig,
    now: datetime,
    skew_seconds: int,
    pending_request_ids: frozenset[str] = frozenset(),
) -> SamlAssertion:
    """Validate a POST-binding ``SAMLResponse`` and return the trusted assertion.

    ``pending_request_ids`` are the AuthnRequest ids this SP issued that are still
    open for this IdP; an assertion naming another id is refused, one naming none is
    IdP-initiated and needs ``idp.allow_idp_initiated``.
    """
    _require()
    try:
        data = base64.b64decode(saml_response_b64 or "", validate=False)
    except ValueError as exc:
        raise SamlError("malformed", "SAMLResponse is not base64.") from exc
    root = _parse(data)
    if root.tag != _q(SAMLP, "Response"):
        raise SamlError("malformed", "Not a SAML Response.")
    if root.find(f".//{_q(SAML, 'EncryptedAssertion')}") is not None:
        raise SamlError("encrypted_unsupported", "Encrypted assertions are not supported; send them signed.")
    assertions = root.findall(f".//{_q(SAML, 'Assertion')}")
    direct = root.findall(_q(SAML, "Assertion"))
    if len(assertions) != 1 or len(direct) != 1:
        raise SamlError("assertion_count", "The response must carry exactly one assertion.")

    # Status may be read unsigned: it can only turn a login down.
    status = root.find(f"{_q(SAMLP, 'Status')}/{_q(SAMLP, 'StatusCode')}")
    if status is None or status.get("Value") != STATUS_SUCCESS:
        raise SamlError("status_not_success", "The IdP did not report success.")

    if _has_child_signature(root):
        signed_response = _verify_signed(data, "./", idp)
        if signed_response.tag != _q(SAMLP, "Response"):
            raise SamlError("bad_signature", "Signature does not cover the response.")
        signed_assertions = signed_response.findall(_q(SAML, "Assertion"))
        if len(signed_assertions) != 1:
            raise SamlError("assertion_count", "The response must carry exactly one assertion.")
        assertion = signed_assertions[0]
        if idp.require_signed_assertion:
            from lxml import etree

            assertion = _verify_signed(etree.tostring(signed_response), f"./{_q(SAML, 'Assertion')}/", idp)
        response_el = signed_response
    elif _has_child_signature(direct[0]):
        assertion = _verify_signed(data, f"./{_q(SAML, 'Assertion')}/", idp)
        response_el = root  # unsigned envelope: only used for checks that can refuse
    else:
        raise SamlError("unsigned", "Neither the response nor the assertion is signed.")
    if assertion.tag != _q(SAML, "Assertion"):
        raise SamlError("bad_signature", "Signature does not cover the assertion.")

    skew = timedelta(seconds=max(0, int(skew_seconds)))

    # Envelope checks (refuse-only).
    destination = response_el.get("Destination")
    if destination and destination != sp.acs_url:
        raise SamlError("wrong_destination", "Response Destination is not this service.")
    resp_issuer = response_el.find(_q(SAML, "Issuer"))
    if resp_issuer is not None and _text(resp_issuer) != idp.entity_id:
        raise SamlError("wrong_issuer", "Response Issuer is not the configured IdP.")

    # Assertion checks (trusted, signed).
    if _text(assertion.find(_q(SAML, "Issuer"))) != idp.entity_id:
        raise SamlError("wrong_issuer", "Assertion Issuer is not the configured IdP.")
    assertion_id = assertion.get("ID") or ""
    if not assertion_id:
        raise SamlError("malformed", "Assertion has no ID.")
    issued = parse_instant(assertion.get("IssueInstant"))
    if issued is None or issued - skew > now:
        raise SamlError("not_yet_valid", "Assertion is issued in the future.")

    subject = assertion.find(_q(SAML, "Subject"))
    name_id_el = subject.find(_q(SAML, "NameID")) if subject is not None else None
    name_id = _text(name_id_el)
    if not name_id:
        raise SamlError("missing_subject", "Assertion has no NameID.")

    in_response_to: str | None = None
    recipient_ok = False
    sc_expiry: datetime | None = None
    for sc in subject.findall(_q(SAML, "SubjectConfirmation")):  # type: ignore[union-attr]
        if sc.get("Method") != BEARER:
            continue
        scd = sc.find(_q(SAML, "SubjectConfirmationData"))
        if scd is None:
            continue
        if scd.get("Recipient") != sp.acs_url:
            raise SamlError("wrong_recipient", "SubjectConfirmation Recipient is not this service.")
        nooa = parse_instant(scd.get("NotOnOrAfter"))
        if nooa is None:
            raise SamlError("malformed", "SubjectConfirmationData lacks NotOnOrAfter.")
        if now >= nooa + skew:
            raise SamlError("expired", "Subject confirmation has expired.")
        nb = parse_instant(scd.get("NotBefore"))
        if nb is not None and now + skew < nb:
            raise SamlError("not_yet_valid", "Subject confirmation is not yet valid.")
        in_response_to = scd.get("InResponseTo") or None
        sc_expiry = nooa
        recipient_ok = True
        break
    if not recipient_ok or sc_expiry is None:
        raise SamlError("wrong_recipient", "No bearer subject confirmation for this service.")

    resp_irt = response_el.get("InResponseTo") or None
    if resp_irt and in_response_to and resp_irt != in_response_to:
        raise SamlError("in_response_to_mismatch", "Response and assertion answer different requests.")
    in_response_to = in_response_to or resp_irt
    if in_response_to:
        if in_response_to not in pending_request_ids:
            raise SamlError("in_response_to_mismatch", "The response answers a request this service did not send.")
    elif not idp.allow_idp_initiated:
        raise SamlError("unsolicited", "IdP-initiated sign-in is disabled for this IdP.")

    conditions = assertion.find(_q(SAML, "Conditions"))
    if conditions is None:
        raise SamlError("wrong_audience", "Assertion has no Conditions / AudienceRestriction.")
    nb = parse_instant(conditions.get("NotBefore"))
    if nb is not None and now + skew < nb:
        raise SamlError("not_yet_valid", "Assertion is not yet valid.")
    nooa = parse_instant(conditions.get("NotOnOrAfter"))
    if nooa is not None and now >= nooa + skew:
        raise SamlError("expired", "Assertion has expired.")
    restrictions = conditions.findall(_q(SAML, "AudienceRestriction"))
    if not restrictions:
        raise SamlError("wrong_audience", "Assertion is not restricted to an audience.")
    for ar in restrictions:  # every restriction must admit us (core 2.5.1.4)
        if sp.entity_id not in {_text(a) for a in ar.findall(_q(SAML, "Audience"))}:
            raise SamlError("wrong_audience", "Assertion is meant for another service.")

    authn = assertion.find(_q(SAML, "AuthnStatement"))
    session_index = authn.get("SessionIndex") if authn is not None else None
    if authn is not None:
        sess_end = parse_instant(authn.get("SessionNotOnOrAfter"))
        if sess_end is not None and now >= sess_end + skew:
            raise SamlError("expired", "The IdP session has ended.")

    attributes: dict[str, list[str]] = {}
    for attr in assertion.iter(_q(SAML, "Attribute")):
        values = [_text(v) for v in attr.findall(_q(SAML, "AttributeValue"))]
        values = [v for v in values if v]
        for key in {attr.get("Name"), attr.get("FriendlyName")} - {None, ""}:
            attributes.setdefault(str(key), []).extend(values)

    expiry = min(x for x in (sc_expiry, nooa) if x is not None)
    return SamlAssertion(
        assertion_id=assertion_id,
        issuer=idp.entity_id,
        name_id=name_id,
        name_id_format=name_id_el.get("Format") if name_id_el is not None else None,
        session_index=session_index,
        in_response_to=in_response_to,
        not_on_or_after=expiry,
        attributes=attributes,
    )


def parse_logout_request(xml: bytes, idp: IdpConfig) -> tuple[str, str, str | None]:
    """``(request id, NameID, SessionIndex)`` of an IdP LogoutRequest whose signature was already checked."""
    root = _parse(xml)
    if root.tag != _q(SAMLP, "LogoutRequest"):
        raise SamlError("malformed", "Not a LogoutRequest.")
    if _text(root.find(_q(SAML, "Issuer"))) != idp.entity_id:
        raise SamlError("wrong_issuer", "LogoutRequest Issuer is not the configured IdP.")
    name_id = _text(root.find(_q(SAML, "NameID")))
    if not name_id or not root.get("ID"):
        raise SamlError("malformed", "LogoutRequest lacks ID or NameID.")
    si = root.find(_q(SAMLP, "SessionIndex"))
    return root.get("ID"), name_id, (_text(si) or None) if si is not None else None


def verify_post_logout(data: bytes, idp: IdpConfig) -> bytes:
    """Verify a POST-binding LogoutRequest signature and return the signed bytes."""
    from lxml import etree

    _parse(data)
    return etree.tostring(_verify_signed(data, "./", idp))


def mapped_attribute(assertion: SamlAssertion, names: str) -> list[str]:
    """Values of the first configured attribute name present; ``names`` is comma separated."""
    for name in (n.strip() for n in (names or "").split(",")):
        if name and assertion.attributes.get(name):
            return assertion.attributes[name]
    return []
