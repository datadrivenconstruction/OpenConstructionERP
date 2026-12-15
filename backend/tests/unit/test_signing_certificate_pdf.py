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


def _text(pdf: bytes) -> str:
    return " ".join(p.extract_text() for p in PdfReader(io.BytesIO(pdf)).pages).replace("\n", "")


def test_certificate_is_written_in_the_requested_language() -> None:
    pdf = render_certificate_pdf(_cert(), "de")
    text = _text(pdf)
    for needle in ("Signaturzertifikat", "Unterzeichner", "Gültigkeit", "gültig", "veraltet", "Gesperrt"):
        assert needle in text
    assert "Signature certificate" not in text
    assert "Erika Employer" in text and HASH[:32] in text


def test_every_catalogue_language_has_the_certificate_strings() -> None:
    import json
    from pathlib import Path

    import app.modules.signing.messages as messages
    from app.modules.signing.certificate_pdf import SUPPORTED_LANGUAGES
    from app.modules.signing.messages import translate

    english_keys = set(json.loads((Path(messages.__file__).parent / "en.json").read_text("utf-8"))["certificate"])
    assert translate("certificate.title", "en") == "Signature certificate"
    for lang in sorted(SUPPORTED_LANGUAGES - {"en"}):
        own = json.loads((Path(messages.__file__).parent / f"{lang}.json").read_text("utf-8"))["certificate"]
        assert set(own) == english_keys, lang
        assert translate("certificate.title", lang) != "Signature certificate", lang
        assert translate("certificate.col_signer", lang) != "Signer", lang
        intro = translate("certificate.intro", lang, ref="R1", state="S1")
        assert "R1" in intro and "S1" in intro, lang


def test_language_follows_param_then_header_then_english() -> None:
    from app.modules.signing.certificate_pdf import certificate_language

    assert certificate_language("ru", "de") == "ru"
    assert certificate_language(None, "fr-CA,fr;q=0.9") == "fr"
    assert certificate_language("xx", "yy") == "en"
    assert certificate_language(None, None) == "en"


def test_route_answers_in_the_written_language_and_says_so() -> None:
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import patch

    from app.modules.signing import router

    class FakeService:
        async def get_session(self, _id):
            return SimpleNamespace(project_id="p")

        async def certificate(self, _id):
            return _cert()

    async def _allow(*_a, **_k):
        return None

    def call(locale, accept):
        with patch.object(router, "verify_project_access", _allow):
            return asyncio.run(
                router.get_certificate_pdf(
                    session_id=__import__("uuid").uuid4(),
                    user_id="u",
                    session=None,
                    request=SimpleNamespace(headers={"accept-language": accept} if accept else {}),
                    locale=locale,
                    service=FakeService(),
                )
            )

    de = call(None, "de-DE,de;q=0.9")
    assert de.headers["content-language"] == "de"
    assert "Signaturzertifikat" in _text(de.body)
    fallback = call("xx", None)
    assert fallback.headers["content-language"] == "en"
    assert "Signature certificate" in _text(fallback.body)


def test_mongolian_has_a_catalogue_and_renders_in_it() -> None:
    from app.modules.signing.certificate_pdf import SUPPORTED_LANGUAGES, certificate_language

    assert "mn" in SUPPORTED_LANGUAGES
    assert certificate_language(None, "mn-MN,mn;q=0.9") == "mn"
    assert "Гарын үсгийн гэрчилгээ" in _text(render_certificate_pdf(_cert(), "mn"))
