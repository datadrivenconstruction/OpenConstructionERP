# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The shared rules for files that arrive through a link or a portal session."""

from __future__ import annotations

from dataclasses import replace

import pytest

from app.core.outsider_uploads import PARTNER_UPLOADS, UploadRefusedError, check_file, check_room, locked

PDF = b"%PDF-1.7\n1"


@pytest.mark.parametrize(
    ("name", "content", "status_code"),
    [
        ("a.exe", b"MZ" + b"\x00" * 60, 415),
        ("a.html", b"<html></html>", 415),
        ("a", PDF, 415),
        ("a.pdf", b"MZ" + b"\x00" * 60, 415),
        ("a.pdf", b"", 422),
        ("a.pdf", PDF * 10, 413),
    ],
)
def test_a_file_that_breaks_a_rule_is_refused_with_a_reason(name: str, content: bytes, status_code: int) -> None:
    policy = replace(PARTNER_UPLOADS, max_bytes=80)
    with pytest.raises(UploadRefusedError) as refused:
        check_file(policy, name, content)
    answer = refused.value.http()
    assert answer.status_code == status_code
    assert answer.detail["message"]
    assert "api_errors" not in answer.detail["message"]


def test_a_pdf_passes() -> None:
    assert check_file(PARTNER_UPLOADS, "Offer.PDF", PDF) == "application/pdf"


def test_a_full_list_takes_a_replacement_only() -> None:
    policy = replace(PARTNER_UPLOADS, max_files=2)
    check_room(policy, 1)
    check_room(policy, 2, replacing=1)
    with pytest.raises(UploadRefusedError):
        check_room(policy, 2)


def test_the_reason_is_told_in_the_language_of_the_request() -> None:
    from app.core.i18n import get_locale, set_locale

    before = get_locale()
    english = locked().http().detail["message"]
    try:
        set_locale("de")
        assert locked().http().detail["message"] != english
    finally:
        set_locale(before)
