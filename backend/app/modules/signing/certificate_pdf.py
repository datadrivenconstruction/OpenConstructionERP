# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Signature certificate as a PDF appendix, drawn with the shared document renderer."""

from __future__ import annotations

from typing import Any

from app.core.doc_templates.pdf import TableSpec, render_document_pdf


def render_certificate_pdf(cert: dict[str, Any]) -> bytes:
    """One page listing every signer and the SHA-256 of the signed document."""
    rows = [
        [
            f"{s['typed_name'] or s['signatory_name']} ({s['signatory_role']})",
            s["signed_at"] or "",
            s["signer_ip"] or "",
            "valid" if s["valid"] else ("stale" if s["status"] == "signed" else s["status"]),
        ]
        for s in cert["signatures"]
    ]
    state = "Locked: fully signed" if cert["locked"] else f"Status: {cert['status']}"
    return render_document_pdf(
        blocks={
            "title": "Signature certificate",
            "intro": f"Document {cert['document_ref']}. {state}.",
            "body": (
                f"{cert['hash_algorithm']}: {cert['document_content_hash']}\n\n{cert['hash_covers']}"
            ),
        },
        values={},
        meta=[("Document", cert["document_ref"]), (cert["hash_algorithm"], cert["document_content_hash"])],
        table=TableSpec(header=["Signer", "Signed at (UTC)", "IP address", "Validity"], rows=rows),
        title_fallback="Signature certificate",
    )
