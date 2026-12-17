# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""A streamed takeoff upload has no bytes in memory, yet its document still gets a content digest.

The upload route stages the PDF on disk and passes ``content=None``; hashing ``content`` then
raised ``TypeError`` and every PDF upload answered 500.
"""

from __future__ import annotations

import hashlib

from app.modules.takeoff.service import _file_sha256


def test_a_streamed_upload_is_hashed_from_the_staged_file(tmp_path) -> None:
    data = b"%PDF-1.4\n" + b"x" * (3 * 1024 * 1024 + 17)
    path = tmp_path / "a.pdf"
    path.write_bytes(data)
    assert _file_sha256(path, None) == hashlib.sha256(data).hexdigest()


def test_bytes_in_memory_are_hashed_without_reading_the_file(tmp_path) -> None:
    assert _file_sha256(tmp_path / "missing.pdf", b"abc") == hashlib.sha256(b"abc").hexdigest()
