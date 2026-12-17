"""A page-scale change rides the same live channel as measurements."""

import uuid
from types import SimpleNamespace

import pytest

from app.modules.collaboration_locks import live_sync
from app.modules.takeoff import service as takeoff_service


def test_bridge_maps_page_scale_event_to_document_rooms():
    assert live_sync._EVENTS["takeoff.document.page_scales_updated"] == ("page_scales", "updated")
    doc = str(uuid.uuid4())
    frame = live_sync._frame("page_scales", "updated", {"document_id": doc})
    assert frame["entity"] == "page_scales"
    assert frame["document_id"] == doc
    assert ("document", uuid.UUID(doc)) in live_sync._rooms({"document_id": doc})


class _Repo:
    def __init__(self, doc):
        self.doc = doc

    async def get_by_id(self, _id):
        return self.doc

    async def update_fields(self, _id, **fields):
        for k, v in fields.items():
            setattr(self.doc, k, v)


@pytest.mark.asyncio
async def test_saving_page_scales_publishes_once_per_change(monkeypatch):
    doc_id = uuid.uuid4()
    doc = SimpleNamespace(id=doc_id, project_id=uuid.uuid4(), page_scales=None)
    svc = object.__new__(takeoff_service.TakeoffService)
    svc.repo = _Repo(doc)
    published: list[tuple[str, dict]] = []
    monkeypatch.setattr(svc, "_publish_live", lambda name, **data: published.append((name, data)), raising=False)

    async def _no_rescale(*_a, **_k):
        return []

    monkeypatch.setattr(svc, "rescale_page_measurements", _no_rescale, raising=False)
    scales = {"byPage": {}, "default": None}
    await svc.set_document_page_scales(str(doc_id), scales)
    await svc.set_document_page_scales(str(doc_id), scales)
    assert [name for name, _ in published] == ["takeoff.document.page_scales_updated"]
    assert published[0][1]["document_id"] == str(doc_id)
