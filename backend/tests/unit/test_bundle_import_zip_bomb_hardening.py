"""A bundle that declares an oversized member is refused before anything is read."""

from __future__ import annotations

import io
import zipfile

import pytest

from app.modules.projects import bundle_import


def _zip(payload_len: int) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("tables/documents.json", "0" * payload_len)
    return buf.getvalue()


def test_small_bundle_is_accepted() -> None:
    bundle_import._read_zip(_zip(1000))


def test_oversized_table_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(bundle_import, "_MAX_BUNDLE_TABLE_BYTES", 500)
    with pytest.raises(bundle_import.BundleError):
        bundle_import._read_zip(_zip(1000))


def test_oversized_total_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(bundle_import, "_MAX_BUNDLE_UNPACKED_BYTES", 500)
    with pytest.raises(bundle_import.BundleError):
        bundle_import._read_zip(_zip(1000))
