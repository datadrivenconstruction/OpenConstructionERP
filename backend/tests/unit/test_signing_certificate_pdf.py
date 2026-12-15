"""The signature certificate PDF names every signer and carries the document hash."""

from __future__ import annotations

import io

from pypdf import PdfReader

from app.modules.signing.certificate_pdf import render_certificate_pdf

HASH = "ab" * 32


def _cert() -> dict:
    sig = {
        "signatory_name": "Northlake Estates",
        "signatory_role": "employer",
        "typed_name": "Erika Employer",
        "method": "native",
        "status": "signed",
        "signed_at": "2026-12-13T10:00:00+00:00",
        "content_hash": HASH,
        "valid": True,
        "signer_ip": "203.0.113.7",
    }
    stale = {**sig, "signatory_role": "contractor", "typed_name": "Carl Contractor", "valid": False, "signer_ip": None}
    return {
        "document_ref": "contract:1",
        "document_content_hash": HASH,
        "hash_algorithm": "SHA-256",
        "hash_covers": "The canonical serialisation of the record.",
        "status": "fully_signed",
        "locked": True,
        "signatures": [sig, stale],
    }


def test_certificate_pdf_lists_signers_hash_and_validity() -> None:
    pdf = render_certificate_pdf(_cert())
    assert pdf.startswith(b"%PDF")
    text = " ".join(p.extract_text() for p in PdfReader(io.BytesIO(pdf)).pages).replace("\n", "")
    for needle in ("Erika Employer", "Carl Contractor", "203.0.113.7", "SHA-256", "stale", "valid"):
        assert needle in text
    assert HASH[:32] in text
