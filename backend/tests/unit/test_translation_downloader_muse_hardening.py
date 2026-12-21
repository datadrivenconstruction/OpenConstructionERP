"""MUSE language codes become a URL and a file name, so they must be plain codes."""

from __future__ import annotations

import pytest

from app.core.translation import downloader
from app.core.translation.downloader import download_muse_pair


@pytest.mark.asyncio
@pytest.mark.parametrize("src,tgt", [("../../x", "en"), ("en", "..\\y"), ("e/n", "de"), ("en", "de/../../z")])
async def test_muse_rejects_non_language_codes(tmp_path, monkeypatch, src: str, tgt: str) -> None:
    def _no_network(*_a, **_k):
        raise RuntimeError("network reached")

    monkeypatch.setattr(downloader.httpx, "AsyncClient", _no_network)
    with pytest.raises(ValueError):
        await download_muse_pair(src, tgt, root=str(tmp_path))
