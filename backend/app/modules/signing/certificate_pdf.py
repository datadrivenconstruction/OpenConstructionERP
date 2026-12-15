# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Signature certificate as a PDF appendix, drawn with the shared document renderer."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from app.core.doc_templates.pdf import TableSpec, render_document_pdf
from app.core.document_locale import resolve_document_locale
from app.modules.signing.messages import translate

DEFAULT_LANGUAGE = "en"
# Every language the message catalogue ships; a request for another one is written in English.
SUPPORTED_LANGUAGES = frozenset(p.stem for p in Path(__file__).parent.joinpath("messages").glob("*.json"))


def certificate_language(locale_param: str | None, accept_language: str | None) -> str:
    """The language the certificate is written in for this request."""
    return resolve_document_locale(locale_param, accept_language, SUPPORTED_LANGUAGES, DEFAULT_LANGUAGE)


def _status_word(code: str, language: str) -> str:
    key = f"certificate.st_{code}"
    word = translate(key, language)
    return code if word == key else word


def render_certificate_pdf(cert: dict[str, Any], language: str = DEFAULT_LANGUAGE) -> bytes:
    """One page listing every signer and the SHA-256 of the signed document."""

    def t(key: str, **params: object) -> str:
        return translate(f"certificate.{key}", language, **params)

    rows = [
        [
            f"{s['typed_name'] or s['signatory_name']} ({s['signatory_role']})",
            s["signed_at"] or "",
            s["signer_ip"] or "",
            t("valid")
            if s["valid"]
            else (t("stale") if s["status"] == "signed" else _status_word(s["status"], language)),
        ]
        for s in cert["signatures"]
    ]
    state = t("state_locked") if cert["locked"] else t("state_status", status=_status_word(cert["status"], language))
    return render_document_pdf(
        blocks={
            "title": t("title"),
            "intro": t("intro", ref=cert["document_ref"], state=state),
            "body": (f"{cert['hash_algorithm']}: {cert['document_content_hash']}\n\n{cert['hash_covers']}"),
        },
        values={},
        meta=[(t("col_document"), cert["document_ref"]), (cert["hash_algorithm"], cert["document_content_hash"])],
        table=TableSpec(
            header=[t("col_signer"), t("col_signed_at"), t("col_ip"), t("col_validity")],
            rows=rows,
        ),
        title_fallback=t("title"),
    )
