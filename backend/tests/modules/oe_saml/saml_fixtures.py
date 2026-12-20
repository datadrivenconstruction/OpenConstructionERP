"""Test IdP: throwaway certificates and signed SAML responses built at test time.

Fixtures are generated, not stored, so they never expire and never hold a real key.
"""

from __future__ import annotations

import base64
from datetime import UTC, datetime, timedelta
from functools import lru_cache

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

SAMLP = "urn:oasis:names:tc:SAML:2.0:protocol"
SAML = "urn:oasis:names:tc:SAML:2.0:assertion"
EXC_C14N = "http://www.w3.org/2001/10/xml-exc-c14n#"

IDP_ENTITY = "https://idp.test.example/saml"
SP_ENTITY = "https://erp.test.example/api/v1/saml/corp/metadata/"
ACS = "https://erp.test.example/api/v1/saml/corp/acs/"
PLACEHOLDER = '<ds:Signature xmlns:ds="http://www.w3.org/2000/09/xmldsig#" Id="placeholder"></ds:Signature>'


@lru_cache(maxsize=4)
def keypair(label: str = "idp") -> tuple[str, str]:
    """(private key PEM, certificate PEM) for a self-signed test certificate."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, f"test-{label}")])
    now = datetime.now(UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=365))
        .sign(key, hashes.SHA256())
    )
    key_pem = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    ).decode()
    return key_pem, cert.public_bytes(serialization.Encoding.PEM).decode()


def _iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def sign(xml: str, label: str = "idp", algorithm: str = "rsa-sha256", digest: str = "sha256") -> str:
    """Sign the element carrying the placeholder signature (enveloped, exclusive c14n)."""
    from lxml import etree
    from signxml import XMLSigner

    key, cert = keypair(label)
    root = etree.fromstring(xml.encode())
    sha1 = (algorithm, digest) == ("rsa-sha1", "sha1")
    if not sha1 and "sha1" in (algorithm + digest):
        raise ValueError("only the full rsa-sha1/sha1 pair is supported")
    # signxml 5.5 refuses to sign with SHA-1 at all, so a SHA-256 signature is re-signed by hand.
    signed = XMLSigner(
        signature_algorithm="rsa-sha256" if sha1 else algorithm,
        digest_algorithm="sha256" if sha1 else digest,
        c14n_algorithm=EXC_C14N,
    ).sign(root, key=key, cert=cert)
    if sha1:
        _resign_sha1(signed, key)
    return etree.tostring(signed).decode()


def _resign_sha1(root, key_pem: str) -> None:
    """Turn a signxml enveloped signature into a valid RSA-SHA1 / SHA-1 one, in place."""
    import copy
    import hashlib

    from cryptography.hazmat.primitives.asymmetric import padding
    from lxml import etree

    ds = "http://www.w3.org/2000/09/xmldsig#"
    sig = root.find(f"{{{ds}}}Signature")
    info = sig.find(f"{{{ds}}}SignedInfo")
    info.find(f"{{{ds}}}SignatureMethod").set("Algorithm", f"{ds}rsa-sha1")
    ref = info.find(f"{{{ds}}}Reference")
    ref.find(f"{{{ds}}}DigestMethod").set("Algorithm", f"{ds}sha1")
    bare = copy.deepcopy(root)
    bare.remove(bare.find(f"{{{ds}}}Signature"))
    body = etree.tostring(bare, method="c14n", exclusive=True)
    # Same bytes signxml digested, or the SHA-1 digest below would be wrong rather than merely SHA-1.
    assert ref.findtext(f"{{{ds}}}DigestValue") == base64.b64encode(hashlib.sha256(body).digest()).decode()
    digest = hashlib.sha1(body).digest()  # noqa: S324
    ref.find(f"{{{ds}}}DigestValue").text = base64.b64encode(digest).decode()
    key = serialization.load_pem_private_key(key_pem.encode(), password=None)
    value = key.sign(etree.tostring(info, method="c14n", exclusive=True), padding.PKCS1v15(), hashes.SHA1())  # noqa: S303
    sig.find(f"{{{ds}}}SignatureValue").text = base64.b64encode(value).decode()


def assertion_xml(
    *,
    now: datetime,
    assertion_id: str = "_a1",
    issuer: str = IDP_ENTITY,
    audience: str = SP_ENTITY,
    recipient: str = ACS,
    in_response_to: str | None = "_req1",
    not_before: datetime | None = None,
    not_on_or_after: datetime | None = None,
    name_id: str = "anna@corp.example",
    groups: tuple[str, ...] = ("Estimators",),
    email: str | None = "anna@corp.example",
    placeholder: bool = True,
    extra_attributes: dict[str, str] | None = None,
) -> str:
    nb = not_before or now - timedelta(minutes=1)
    nooa = not_on_or_after or now + timedelta(minutes=5)
    irt = f' InResponseTo="{in_response_to}"' if in_response_to else ""
    attrs = "".join(f"<saml:AttributeValue>{g}</saml:AttributeValue>" for g in groups)
    email_attr = (
        f'<saml:Attribute Name="email"><saml:AttributeValue>{email}</saml:AttributeValue></saml:Attribute>'
        if email
        else ""
    )
    email_attr += "".join(
        f'<saml:Attribute Name="{k}"><saml:AttributeValue>{v}</saml:AttributeValue></saml:Attribute>'
        for k, v in (extra_attributes or {}).items()
    )
    return (
        f'<saml:Assertion xmlns:saml="{SAML}" ID="{assertion_id}" Version="2.0" IssueInstant="{_iso(now)}">'
        f"<saml:Issuer>{issuer}</saml:Issuer>"
        f"{PLACEHOLDER if placeholder else ''}"
        f'<saml:Subject><saml:NameID Format="urn:oasis:names:tc:SAML:1.1:nameid-format:emailAddress">{name_id}'
        "</saml:NameID>"
        '<saml:SubjectConfirmation Method="urn:oasis:names:tc:SAML:2.0:cm:bearer">'
        f'<saml:SubjectConfirmationData Recipient="{recipient}" NotOnOrAfter="{_iso(nooa)}"{irt}/>'
        "</saml:SubjectConfirmation></saml:Subject>"
        f'<saml:Conditions NotBefore="{_iso(nb)}" NotOnOrAfter="{_iso(nooa)}">'
        f"<saml:AudienceRestriction><saml:Audience>{audience}</saml:Audience></saml:AudienceRestriction>"
        "</saml:Conditions>"
        f'<saml:AuthnStatement AuthnInstant="{_iso(now)}" SessionIndex="_sess1"/>'
        "<saml:AttributeStatement>"
        f"{email_attr}"
        '<saml:Attribute Name="displayName"><saml:AttributeValue>Anna Example</saml:AttributeValue></saml:Attribute>'
        f'<saml:Attribute Name="groups">{attrs}</saml:Attribute>'
        "</saml:AttributeStatement>"
        "</saml:Assertion>"
    )


def response_xml(
    assertion: str,
    *,
    now: datetime,
    destination: str = ACS,
    in_response_to: str | None = "_req1",
    status: str = "urn:oasis:names:tc:SAML:2.0:status:Success",
    placeholder: bool = False,
    issuer: str = IDP_ENTITY,
) -> str:
    irt = f' InResponseTo="{in_response_to}"' if in_response_to else ""
    return (
        f'<samlp:Response xmlns:samlp="{SAMLP}" xmlns:saml="{SAML}" ID="_r1" Version="2.0" '
        f'IssueInstant="{_iso(now)}" Destination="{destination}"{irt}>'
        f"<saml:Issuer>{issuer}</saml:Issuer>"
        f"{PLACEHOLDER if placeholder else ''}"
        f'<samlp:Status><samlp:StatusCode Value="{status}"/></samlp:Status>'
        f"{assertion}"
        "</samlp:Response>"
    )


def b64(xml: str) -> str:
    return base64.b64encode(xml.encode()).decode()


def signed_response(now: datetime, *, label: str = "idp", **assertion_kw) -> str:
    """A Success response whose assertion is signed by the test IdP; base64 encoded."""
    resp_kw = {k: assertion_kw.pop(k) for k in ("destination", "status") if k in assertion_kw}
    irt = assertion_kw.get("in_response_to", "_req1")
    if "issuer" in assertion_kw:
        resp_kw["issuer"] = assertion_kw["issuer"]
    return b64(
        response_xml(sign(assertion_xml(now=now, **assertion_kw), label), now=now, in_response_to=irt, **resp_kw)
    )


def idp_metadata(label: str = "idp", entity: str = IDP_ENTITY) -> str:
    _, cert = keypair(label)
    body = "".join(cert.strip().splitlines()[1:-1])
    md = "urn:oasis:names:tc:SAML:2.0:metadata"
    return (
        f'<md:EntityDescriptor xmlns:md="{md}" xmlns:ds="http://www.w3.org/2000/09/xmldsig#" entityID="{entity}">'
        f'<md:IDPSSODescriptor protocolSupportEnumeration="{SAMLP}">'
        '<md:KeyDescriptor use="signing"><ds:KeyInfo><ds:X509Data>'
        f"<ds:X509Certificate>{body}</ds:X509Certificate></ds:X509Data></ds:KeyInfo></md:KeyDescriptor>"
        '<md:SingleLogoutService Binding="urn:oasis:names:tc:SAML:2.0:bindings:HTTP-Redirect" '
        'Location="https://idp.test.example/slo"/>'
        '<md:SingleSignOnService Binding="urn:oasis:names:tc:SAML:2.0:bindings:HTTP-Redirect" '
        'Location="https://idp.test.example/sso"/>'
        "</md:IDPSSODescriptor></md:EntityDescriptor>"
    )
