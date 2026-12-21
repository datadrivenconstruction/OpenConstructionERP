"""The root-level static fallback must not serve files outside the frontend dist."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import cli_static


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<!doctype html><title>app</title>", encoding="utf-8")
    (dist / "robots.txt").write_text("User-agent: *\n", encoding="utf-8")
    (tmp_path / "secret.json").write_text('{"secret": 1}', encoding="utf-8")
    monkeypatch.setattr(cli_static, "get_frontend_dir", lambda: dist)
    app = FastAPI()
    cli_static.mount_frontend(app)
    return TestClient(app)


def test_root_file_is_served(client: TestClient) -> None:
    assert client.get("/robots.txt").status_code == 200


@pytest.mark.parametrize("path", ["/..%2fsecret.json", "/%2e%2e/secret.json", "/..%5csecret.json"])
def test_traversal_does_not_leave_dist(client: TestClient, path: str) -> None:
    r = client.get(path)
    assert "secret" not in r.text
