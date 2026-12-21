"""Installing, upgrading and removing a built module writes server code; each leaves an audit row."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from app.modules.module_builder import router


@pytest.fixture
def audited(monkeypatch):
    rows: list[dict[str, Any]] = []

    async def _capture(**kw):
        rows.append(kw)

    monkeypatch.setattr("app.core.audit.audit_log_detached", _capture)
    monkeypatch.setattr(router.review_token, "verify", lambda *args, **kw: None)
    return rows


def _request():
    return SimpleNamespace(app=None, client=SimpleNamespace(host="10.0.0.9"))


@pytest.mark.asyncio
async def test_install_is_audited(monkeypatch, audited):
    spec = SimpleNamespace(key="site_walks")

    monkeypatch.setattr(router, "_read", lambda r: r)
    result = SimpleNamespace(version="1.0.0")

    async def _install_result(_spec, _app):
        return result

    monkeypatch.setattr(router.service, "install", _install_result)
    await router.install(SimpleNamespace(spec=spec, review_token="t"), _request(), "user-1")
    assert [(r["action"], r["entity_type"], r["user_id"]) for r in audited] == [("install", "built_module", "user-1")]
    assert audited[0]["details"] == {"key": "site_walks", "version": "1.0.0"}


@pytest.mark.asyncio
async def test_refused_install_is_not_audited(monkeypatch, audited):
    from fastapi import HTTPException

    async def _refuse(_spec, _app):
        raise router.service.InstallRefused("taken")

    monkeypatch.setattr(router.service, "install", _refuse)
    with pytest.raises(HTTPException):
        await router.install(SimpleNamespace(spec=SimpleNamespace(key="k"), review_token="t"), _request(), "u")
    assert audited == []


@pytest.mark.asyncio
async def test_uninstall_records_whether_data_was_dropped(monkeypatch, audited):
    async def _uninstall(key, _app, *, drop_data):
        return {"key": key, "dropped_table": drop_data}

    monkeypatch.setattr(router.service, "uninstall", _uninstall)
    monkeypatch.setattr(router, "UninstallResponse", lambda **kw: kw)
    await router.uninstall("site_walks", _request(), "user-2", drop_data=True)
    assert audited[0]["action"] == "uninstall"
    assert audited[0]["user_id"] == "user-2"
    assert audited[0]["details"] == {"key": "site_walks", "drop_data": True}
