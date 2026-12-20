"""Switching a module on or off is an administrative change and must leave an audit row."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

import app.core.module_router as mr


class _Loader:
    _manifests = {"oe_demo": object()}

    async def enable_module(self, name, _app):
        return {"name": name, "enabled": True}

    async def disable_module(self, name, _app):
        return {"name": name, "enabled": False}


@pytest.fixture
def captured(monkeypatch):
    rows: list[tuple[str, str]] = []

    async def _audit(_payload, _request, module_name, action):
        rows.append((module_name, action))

    async def _no_sync(*_a, **_k):
        return None

    monkeypatch.setattr(mr, "module_loader", _Loader())
    monkeypatch.setattr(mr, "_sync_package_state", _no_sync)
    monkeypatch.setattr(mr, "_audit_module_switch", _audit)
    monkeypatch.setattr("app.core.module_package.read_marker", lambda _p: None)
    return rows


def _request():
    return SimpleNamespace(app=None, client=SimpleNamespace(host="10.0.0.1"))


@pytest.mark.asyncio
async def test_enable_and_disable_write_audit_rows(captured):
    payload = {"sub": "00000000-0000-0000-0000-000000000001", "role": "admin"}
    await mr.enable_module("oe_demo", _request(), payload)
    await mr.disable_module("oe_demo", _request(), payload)
    assert captured == [("oe_demo", "enable"), ("oe_demo", "disable")]


@pytest.mark.asyncio
async def test_unknown_module_writes_no_audit_row(captured):
    from fastapi import HTTPException

    with pytest.raises(HTTPException):
        await mr.disable_module("oe_missing", _request(), {"sub": "x"})
    assert captured == []


@pytest.mark.asyncio
async def test_audit_helper_survives_a_database_failure(monkeypatch):
    def _broken_factory():
        raise RuntimeError("db down")

    monkeypatch.setattr("app.database.async_session_factory", _broken_factory)
    from app.core.audit import audit_log_detached

    await audit_log_detached(action="enable", entity_type="module", entity_id="oe_demo")
