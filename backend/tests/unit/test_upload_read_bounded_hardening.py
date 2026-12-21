"""Upload endpoints must bound the body read to their own cap, not slurp it all."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from fastapi import HTTPException

from app.modules.property_dev import portal_router

APP = Path(__file__).resolve().parents[2] / "app" / "modules"


class _Upload:
    filename = "k.pdf"

    def __init__(self) -> None:
        self.sizes: list[int] = []

    async def read(self, size: int = -1) -> bytes:
        self.sizes.append(size)
        n = 25 * 1024 * 1024 if size < 0 else size
        return b"%PDF" + b"0" * n


@pytest.mark.asyncio
async def test_portal_kyc_upload_reads_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _ctx(*_a, **_k):
        return object()

    monkeypatch.setattr(portal_router, "_resolve_portal_context", _ctx)
    up = _Upload()
    with pytest.raises(HTTPException) as exc:
        await portal_router.upload_kyc_document("t", None, None, None, "passport", up)  # type: ignore[arg-type]
    assert exc.value.status_code == 413
    assert up.sizes and all(0 < s <= 20 * 1024 * 1024 + 1 for s in up.sizes)


@pytest.mark.parametrize(
    "rel",
    [
        "dashboards/router.py",
        "equipment/rate_router.py",
        "match_elements/router.py",
        "punchlist/router.py",
        "rebar_schedule/router.py",
        "requirements/router.py",
    ],
)
def test_capped_upload_reads_are_bounded(rel: str) -> None:
    src = (APP / rel).read_text(encoding="utf-8")
    assert not re.search(r"=\s*await (file|upload|image)\.read\(\)", src)
