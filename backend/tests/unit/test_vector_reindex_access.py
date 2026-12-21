# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The shared /vector/reindex/ route: own project only, all projects for admins only."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi import HTTPException

from app.core import vector_routes


class _Model:
    project_id = None


def _reindex_endpoint() -> Any:
    router = vector_routes.create_vector_routes(
        collection="test",
        adapter=object(),  # type: ignore[arg-type]
        read_permission=None,
        write_permission=None,
        model=_Model,
        project_id_attr="project_id",
    )
    return next(r.endpoint for r in router.routes if r.path == "/vector/reindex/")


@pytest.fixture
def walked(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    calls: list[Any] = []

    async def _walk(*args: Any, **kwargs: Any) -> dict[str, Any]:
        calls.append(kwargs)
        return {"indexed": 0}

    monkeypatch.setattr(vector_routes, "reindex_statement_in_pages", _walk)
    monkeypatch.setattr(vector_routes, "select", lambda m: _Stmt())
    return calls


class _Stmt:
    def where(self, *_a: Any) -> _Stmt:
        return self


def _access(monkeypatch: pytest.MonkeyPatch, *, admin: bool, own: set[uuid.UUID]) -> None:
    async def _verify(project_id: uuid.UUID, _user: str, _session: Any) -> None:
        if not admin and project_id not in own:
            raise HTTPException(status_code=404, detail="Project not found")

    async def _scope(_session: Any, _user: str) -> set[uuid.UUID] | None:
        return None if admin else own

    monkeypatch.setattr(vector_routes, "verify_project_access", _verify)
    monkeypatch.setattr(vector_routes, "accessible_project_ids", _scope)


@pytest.mark.asyncio
async def test_foreign_project_is_refused(monkeypatch, walked):
    _access(monkeypatch, admin=False, own=set())
    with pytest.raises(HTTPException) as exc:
        await _reindex_endpoint()(session=None, _user_id="u", project_id=uuid.uuid4(), purge_first=True)
    assert exc.value.status_code == 404
    assert walked == []


@pytest.mark.asyncio
async def test_own_project_is_reindexed(monkeypatch, walked):
    mine = uuid.uuid4()
    _access(monkeypatch, admin=False, own={mine})
    await _reindex_endpoint()(session=None, _user_id="u", project_id=mine, purge_first=False)
    assert len(walked) == 1


@pytest.mark.asyncio
async def test_all_projects_needs_an_admin(monkeypatch, walked):
    _access(monkeypatch, admin=False, own={uuid.uuid4()})
    with pytest.raises(HTTPException) as exc:
        await _reindex_endpoint()(session=None, _user_id="u", project_id=None, purge_first=True)
    assert exc.value.status_code == 403
    assert walked == []

    _access(monkeypatch, admin=True, own=set())
    await _reindex_endpoint()(session=None, _user_id="admin", project_id=None, purge_first=False)
    assert len(walked) == 1
