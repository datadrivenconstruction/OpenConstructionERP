"""Upload limits are administrator settings, and the endpoints obey the stored value."""

from __future__ import annotations

import json
import uuid

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.dependencies import get_current_user_payload
from app.modules.inbound_email.router import router as eml_router

MB = 1024 * 1024
URL = "/api/v1/upload-limits/"
DEFAULTS_MB = {
    "list": 50,
    "estimate": 100,
    "schedule": 200,
    "model": 500,
    "document": 200,
    "map_image": 100,
    "photo": 50,
    "direct": 2048,
}


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("OE_DATA_DIR", str(tmp_path))
    return tmp_path


def _client(role: str, *, settings_router: bool = True) -> AsyncClient:
    app = FastAPI()
    if settings_router:
        from app.core.upload_limits_router import router

        app.include_router(router, prefix="/api/v1")
    app.include_router(eml_router, prefix="/eml")
    app.dependency_overrides[get_current_user_payload] = lambda: {
        "sub": str(uuid.uuid4()),
        "role": role,
        "permissions": [],
    }
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://t")


async def _parse(client: AsyncClient, size: int):
    mail = b"Subject: s\r\n\r\n" + b"x" * size
    return await client.post("/eml/parse", files={"file": ("m.eml", mail, "message/rfc822")})


@pytest.mark.asyncio
async def test_an_admin_changes_a_limit_within_its_range(data_dir) -> None:
    async with _client("manager") as client:
        rows = {r["key"]: r for r in (await client.get(URL)).json()}
        assert {k: r["limit_bytes"] // MB for k, r in rows.items()} == DEFAULTS_MB
        assert (await client.put(f"{URL}photo/", json={"limit_bytes": 2 * MB})).status_code == 403
    async with _client("admin") as client:
        photo, direct = rows["photo"], rows["direct"]
        for bad in (0, photo["min_bytes"] - 1, photo["max_bytes"] + 1, "2097152", 2.5 * MB):
            assert (await client.put(f"{URL}photo/", json={"limit_bytes": bad})).status_code == 422, bad
        # Large files arrive in 64 MB parts.
        assert direct["min_bytes"] == 64 * MB
        assert (await client.put(f"{URL}direct/", json={"limit_bytes": 2 * MB})).status_code == 422
        assert (await client.put(f"{URL}nothing/", json={"limit_bytes": 2 * MB})).status_code == 422
        saved = await client.put(f"{URL}photo/", json={"limit_bytes": 2 * MB})
        assert saved.status_code == 200
        assert {r["key"]: r["limit_bytes"] // MB for r in saved.json()} == {**DEFAULTS_MB, "photo": 2}
        # Back to the default: nothing stays stored.
        await client.put(f"{URL}photo/", json={"limit_bytes": 50 * MB})
        assert json.loads((data_dir / "upload_limits.json").read_text(encoding="utf-8")) == {}


@pytest.mark.asyncio
async def test_an_endpoint_obeys_the_stored_limit_and_names_it(data_dir) -> None:
    (data_dir / "upload_limits.json").write_text(json.dumps({"list": MB}), encoding="utf-8")
    async with _client("admin", settings_router=False) as client:
        over = await _parse(client, MB)
        assert over.status_code == 413, over.text
        assert "1 MB" in over.json()["detail"] and "Lists and messages" in over.json()["detail"]
        assert (await _parse(client, 1000)).status_code == 200
        (data_dir / "upload_limits.json").write_text(json.dumps({"list": 2 * MB}), encoding="utf-8")
        assert (await _parse(client, MB)).status_code == 200


def test_the_server_wide_ceiling_wins(data_dir, monkeypatch) -> None:
    from app.core import upload_limits

    class _Settings:
        max_request_body_bytes = 80 * MB

    monkeypatch.setattr(upload_limits, "get_settings", _Settings)
    assert upload_limits.read_limit("model") == 80 * MB
    assert upload_limits.read_limit("photo") == 50 * MB
    with pytest.raises(ValueError, match="between"):
        upload_limits.write_limit("model", 81 * MB)


def test_a_damaged_setting_falls_back_to_the_default(data_dir) -> None:
    from app.core.upload_limits import read_limit

    for text in ("not json", "[]", '{"photo": "9"}', '{"photo": 1}', '{"photo": true}'):
        (data_dir / "upload_limits.json").write_text(text, encoding="utf-8")
        assert read_limit("photo") == 50 * MB, text
