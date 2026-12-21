"""A user-controlled filename must not be able to break out of the header."""

from __future__ import annotations

import pytest

from app.core.content_disposition import attachment_disposition


@pytest.mark.parametrize("name", ["a\r\nSet-Cookie: x=1.pdf", "a\nb.pdf", "a\x00b.pdf", 'a"b.pdf'])
def test_disposition_has_no_control_chars_or_stray_quotes(name: str) -> None:
    header = attachment_disposition(name)
    assert not any(ord(c) < 32 or ord(c) == 127 for c in header)
    head, _, _ = header.partition("; filename*=")
    assert head.count('"') == 2
