"""Taking all of a user's data out, or loading a backup in, leaves an audit row."""

from __future__ import annotations

import io
import zipfile
from typing import Any

import pytest

from app.modules.backup import router as br
from app.modules.backup.schemas import ExportRequest


@pytest.fixture
def audited(monkeypatch):
    rows: list[dict[str, Any]] = []

    async def _capture(**kw):
        rows.append(kw)

    monkeypatch.setattr(br, "audit_log_detached", _capture)
    return rows


@pytest.mark.asyncio
async def test_export_is_audited(monkeypatch, audited, tmp_path):
    manifest = {
        "created_at": "2026-12-20T10:00:00",
        "format_version": "1",
        "checksum": "abc",
        "total_records": 7,
        "file_count": 0,
        "modules": ["projects"],
    }

    async def _build(**_kw):
        return None, manifest, 10

    target = tmp_path / "b.zip"
    target.write_bytes(b"PK")
    monkeypatch.setattr(br, "build_backup", _build)
    monkeypatch.setattr(br, "spool_to_disk", lambda _s: str(target))
    await br.export_backup("u-1", ExportRequest())
    assert audited[0]["action"] == "export"
    assert audited[0]["user_id"] == "u-1"
    assert audited[0]["details"]["total_records"] == 7


class _Upload:
    def __init__(self, raw: bytes) -> None:
        self.raw = raw

    async def read(self, _n: int) -> bytes:
        return self.raw


@pytest.mark.asyncio
async def test_restore_is_audited(monkeypatch, audited):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("manifest.json", "{}")

    monkeypatch.setattr(br, "parse_backup_zip", lambda _raw: ({"checksum": "c1"}, {}))

    async def _restore(_session, **_kw):
        return {"projects": 2}, {"projects": 0}, []

    async def _files(_raw, **_kw):
        return 0, []

    class _Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_a):
            return False

        async def commit(self):
            return None

    monkeypatch.setattr(br, "restore_backup_data", _restore)
    monkeypatch.setattr(br, "restore_backup_files", _files)
    monkeypatch.setattr("app.database.async_session_factory", lambda: _Session())
    resp = await br.restore_backup("u-2", _Upload(buf.getvalue()), "merge")
    assert resp.status == "success"
    assert audited[0]["action"] == "restore"
    assert audited[0]["details"]["imported"] == 2
    assert audited[0]["details"]["mode"] == "merge"
