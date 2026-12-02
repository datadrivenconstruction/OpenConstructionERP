"""Signed file links against PostgreSQL: valid, expired, tampered, one-time, revoked, rotated, S3.

Each test mints a link through ``signed_url`` the way a module does and redeems it
through the public ``/api/v1/file-links/d/<token>`` route.
"""

from __future__ import annotations

import time
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

import app.config as app_config
import app.core.storage as storage
import app.dependencies as deps
from app.core import signed_urls
from app.core.audit import AuditEntry
from app.modules.file_links import service as links
from app.modules.file_links.router import router
from tests._pg import isolated_engine

pytestmark = pytest.mark.asyncio
ORIGINAL_GET_SETTINGS = app_config.get_settings
KEY = "exports/project-1/report.pdf"


class FakeS3(storage.StorageBackend):
    """Only what the download route touches; records the presign request."""

    def __init__(self) -> None:
        self.presigned: list[tuple[str, int, str | None]] = []

    async def exists(self, key: str) -> bool:
        return key == KEY

    def local_path(self, key: str) -> Path | None:
        return None

    def url_for(self, key: str, *, expires_in: int = 3600, content_disposition: str | None = None) -> str | None:
        self.presigned.append((key, expires_in, content_disposition))
        return f"https://bucket.s3.test/{key}?X-Amz-Expires={expires_in}"

    async def put(self, key, content):  # pragma: no cover - unused
        raise NotImplementedError

    async def get(self, key):  # pragma: no cover - unused
        raise NotImplementedError

    async def delete(self, key):  # pragma: no cover - unused
        raise NotImplementedError

    async def size(self, key):  # pragma: no cover - unused
        return 0

    async def delete_prefix(self, prefix):  # pragma: no cover - unused
        return 0

    async def list_prefix(self, prefix, *a, **kw):  # pragma: no cover - unused
        return []


@pytest_asyncio.fixture
async def env(monkeypatch, tmp_path):
    async with isolated_engine() as engine:
        factory = async_sessionmaker(engine, expire_on_commit=False)
        monkeypatch.setattr(deps, "async_session_factory", factory)
        settings = ORIGINAL_GET_SETTINGS().model_copy(
            update={"jwt_secret": "current-secret-" + "x" * 32, "jwt_previous_secrets": ""}
        )
        holder = {"settings": settings}
        monkeypatch.setattr(app_config, "get_settings", lambda: holder["settings"])
        backend = storage.LocalStorageBackend(tmp_path)
        await backend.put(KEY, b"%PDF-1.7 report")
        monkeypatch.setattr(storage, "get_storage_backend", lambda: holder.get("backend", backend))
        app = FastAPI()
        app.include_router(router, prefix="/api/v1/file-links")
        app.dependency_overrides[ORIGINAL_GET_SETTINGS] = lambda: holder["settings"]
        client = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
        try:
            yield {"client": client, "factory": factory, "holder": holder}
        finally:
            await client.aclose()


async def _mint(env, **kw) -> str:
    async with env["factory"]() as s:
        link = await links.signed_url(s, ("storage", KEY), **kw)
        await s.commit()
    return link.url


async def _get(env, url: str):
    return await env["client"].get(url, follow_redirects=False)


async def test_valid_link_streams_with_disposition_and_is_audited(env):
    r = await _get(env, await _mint(env, disposition="inline", audience="export"))
    assert r.status_code == 200
    assert r.content == b"%PDF-1.7 report"
    assert r.headers["content-disposition"].startswith('inline; filename="report.pdf"')
    assert "no-store" in r.headers["cache-control"]
    async with env["factory"]() as s:
        rows = (await s.execute(select(AuditEntry).where(AuditEntry.action == "file_link.download"))).scalars().all()
    assert rows and rows[0].details["audience"] == "export"


async def test_link_is_ip_agnostic(env):
    url = await _mint(env)
    first = await env["client"].get(url, headers={"X-Forwarded-For": "203.0.113.9"})
    second = await env["client"].get(url, headers={"X-Forwarded-For": "198.51.100.4"})
    assert first.status_code == second.status_code == 200


async def test_expired_link_is_gone(env, monkeypatch):
    url = await _mint(env, expires_in=60)
    real = time.time
    monkeypatch.setattr(signed_urls.time, "time", lambda: real() + 120)
    assert (await _get(env, url)).status_code == 410
    async with env["factory"]() as s:
        refused = (await s.execute(select(AuditEntry).where(AuditEntry.action == "file_link.refused"))).scalars().all()
    assert refused and refused[0].details["reason"] == "expired"


async def test_tampered_link_is_refused(env):
    url = await _mint(env)
    prefix, token = url.rsplit("/", 1)
    version, kid, body, sig = token.split(".")
    other_body = signed_urls._b64(signed_urls._unb64(body).replace(b"report.pdf", b"secret.pdf"))
    for bad in (f"{version}.{kid}.{other_body}.{sig}", f"{version}.{kid}.{body}.{sig[:-2]}AA", token[:-1]):
        assert (await _get(env, f"{prefix}/{bad}")).status_code == 404


async def test_one_time_link_opens_once(env):
    url = await _mint(env, one_time=True)
    assert (await _get(env, url)).status_code == 200
    assert (await _get(env, url)).status_code == 410


async def test_revoke_rotates_nonce_and_kills_earlier_links(env):
    old = await _mint(env)
    async with env["factory"]() as s:
        await links.revoke(s, ("storage", KEY), actor_id=None)
        await s.commit()
    assert (await _get(env, old)).status_code == 410
    assert (await _get(env, await _mint(env))).status_code == 200


async def test_key_rotation_keeps_links_while_previous_secret_listed(env):
    url = await _mint(env)
    old = env["holder"]["settings"]
    env["holder"]["settings"] = old.model_copy(
        update={"jwt_secret": "next-secret-" + "y" * 32, "jwt_previous_secrets": old.jwt_secret}
    )
    assert (await _get(env, url)).status_code == 200
    env["holder"]["settings"] = old.model_copy(update={"jwt_secret": "next-secret-" + "y" * 32})
    assert (await _get(env, url)).status_code == 404


async def test_download_token_is_not_an_upload_token_and_back():
    token, _ = signed_urls.sign_token(signed_urls.FileRef("storage", KEY), nonce="")
    assert storage._verify_local_upload_token(token) is None
    upload = storage._sign_local_upload_token({"key": KEY, "expires_at": int(time.time()) + 60})
    with pytest.raises(signed_urls.InvalidLink):
        signed_urls.verify_token(upload)


async def test_s3_redirects_to_short_presigned_url_with_disposition(env):
    fake = FakeS3()
    env["holder"]["backend"] = fake
    r = await _get(env, await _mint(env, disposition="attachment", audience="guest", expires_in=3600))
    assert r.status_code == 302
    loc = urlparse(r.headers["location"])
    assert loc.netloc == "bucket.s3.test"
    assert parse_qs(loc.query)["X-Amz-Expires"] == [str(links.S3_REDIRECT_TTL_SECONDS)]
    key, ttl, disposition = fake.presigned[0]
    assert key == KEY and ttl == links.S3_REDIRECT_TTL_SECONDS
    assert disposition and disposition.startswith('attachment; filename="report.pdf"')


async def test_unknown_kind_and_oversized_ttl_are_refused(env):
    async with env["factory"]() as s:
        with pytest.raises(ValueError):
            await links.signed_url(s, ("nope", "1"))
        with pytest.raises(ValueError):
            await links.signed_url(s, ("storage", KEY), expires_in=signed_urls.MAX_TTL_SECONDS + 1)


async def test_share_link_grant_is_not_redeemable_here(env):
    r = await _get(env, await _mint(env, audience="share_link"))
    assert r.status_code == 404
    async with env["factory"]() as s:
        refused = (await s.execute(select(AuditEntry).where(AuditEntry.action == "file_link.refused"))).scalars().all()
    assert refused and refused[0].details["reason"] == "wrong_audience"


async def test_revoke_route_checks_access_to_the_file(env):
    from fastapi import HTTPException

    from app.modules.file_links.router import revoke
    from app.modules.file_links.schemas import RevokeRequest

    body = RevokeRequest(file_kind="storage", file_id=KEY)
    async with env["factory"]() as s:
        with pytest.raises(HTTPException) as exc:
            await revoke(body, s, "00000000-0000-0000-0000-000000000001", {"role": "editor"})
        assert exc.value.status_code == 404
        assert (await links.current_nonce(s, signed_urls.FileRef("storage", KEY))) == ""
        await revoke(body, s, "00000000-0000-0000-0000-000000000001", {"role": "admin"})
        assert (await links.current_nonce(s, signed_urls.FileRef("storage", KEY))) != ""
