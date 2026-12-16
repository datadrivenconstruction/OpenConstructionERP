"""``takeoff.set_page_scale``: the written scale is read by the takeoff parser, applied and undone.

Database-free: the project check and the takeoff service are replaced by small fakes, so the
parser cases, the stored page-scale model and the undo run without PostgreSQL. The full lifecycle
against a real database is in ``tests/pg/test_erp_chat_document_chat.py``.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any

import pytest

from app.modules.erp_chat.actions import labels, registry
from app.modules.erp_chat.actions import takeoff_set_page_scale as mod
from app.modules.erp_chat.actions.base import ActionConflictError, ActionContext, ActionValidationError
from app.modules.erp_chat.actions.takeoff_set_page_scale import TakeoffSetPageScaleSpec, parse_scale_text
from app.modules.takeoff.scale_math import ppu_from_ratio


@pytest.mark.parametrize(
    ("text", "ratio", "label"),
    [
        ("scale is 1/8 inch = 1 foot", 96, '1/8" = 1\'-0"'),
        ('1/4" = 1\'-0"', 48, '1/4" = 1\'-0"'),
        ('3/32" = 1\'-0"', 128, '3/32" = 1\'-0"'),
        ("1\" = 20'", 240, "1\" = 20'"),
        ("1 in = 20 ft", 240, "1\" = 20'"),
        ("1\u201d = 20\u2019", 240, "1\" = 20'"),
        ("1/8\u201d = 1\u2019-0\u201d", 96, '1/8" = 1\'-0"'),
        ("1:100", 100, "1:100"),
        ("use 1:50 on this sheet", 50, "1:50"),
    ],
)
def test_written_scales_are_read_by_the_takeoff_parser(text: str, ratio: int, label: str) -> None:
    parsed = parse_scale_text(text)
    assert parsed is not None
    assert parsed["ratio"] == ratio
    assert parsed["label"] == label


@pytest.mark.parametrize("text", ["this wall is 15 ft", "make it bigger", ""])
def test_a_length_or_noise_is_not_a_scale(text: str) -> None:
    assert parse_scale_text(text) is None


def test_the_action_is_registered_with_labels() -> None:
    spec = registry.get_spec("takeoff.set_page_scale")
    assert spec is not None and spec.tool_name == "propose_page_scale"
    keys = labels.all_keys()
    for key in ("erp_chat.action.type.takeoff.set_page_scale", "erp_chat.action.field.scale"):
        assert key in keys
    assert "scale_unclear" in labels.ERRORS


class _Repo:
    def __init__(self, doc: Any) -> None:
        self.doc = doc

    async def get_by_id(self, _id: uuid.UUID) -> Any:
        return self.doc


class _FakeService:
    """The two calls the action makes, recorded: the same service the page-scales route uses."""

    doc: Any = None
    rescaled: list[tuple[int, float]] = []

    def __init__(self, _session: Any) -> None:
        self.repo = _Repo(type(self).doc)

    async def set_document_page_scales(self, doc_id: str, page_scales: dict) -> Any:
        type(self).doc.page_scales = page_scales
        return type(self).doc

    async def rescale_page_measurements(self, doc_id: str, page: int, ppu: float) -> list:
        type(self).rescaled.append((page, ppu))
        return []


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    project_id = uuid.uuid4()
    doc = SimpleNamespace(
        id=uuid.uuid4(),
        project_id=project_id,
        filename="site-plan.pdf",
        pages=3,
        page_scales={"defaultScale": {"pixelsPerUnit": 100, "unitLabel": "m"}, "byPage": {}},
    )

    async def _project(ctx: Any, args: Any) -> Any:
        return SimpleNamespace(id=project_id, name="Yard", currency="USD")

    class _Session:
        async def get(self, _model: Any, _id: Any) -> Any:
            return doc if _id == doc.id else None

    import app.modules.takeoff.service as takeoff_service

    _FakeService.doc = doc
    _FakeService.rescaled = []
    monkeypatch.setattr(mod, "resolve_project", _project)
    monkeypatch.setattr(takeoff_service, "TakeoffService", _FakeService)
    ctx = ActionContext(session=_Session(), user_id=uuid.uuid4(), role="editor")  # type: ignore[arg-type]
    return {"doc": doc, "ctx": ctx}


async def test_apply_sets_the_page_scale_and_undo_restores_it(world: dict[str, Any]) -> None:
    spec = TakeoffSetPageScaleSpec()
    doc = world["doc"]
    draft = await spec.build(world["ctx"], {"document_id": str(doc.id), "scale_text": "1\" = 20'", "page": 2})
    assert draft.payload["ratio"] == 240
    assert [f.key for f in draft.fields] == ["document", "page", "scale"]
    assert draft.fields[-1].value == "1\" = 20' (1:240)"
    assert doc.page_scales["byPage"] == {}  # building is a read

    action = SimpleNamespace(id=uuid.uuid4(), result=None)
    result = await spec.apply(world["ctx"], action, draft)  # type: ignore[arg-type]
    assert doc.page_scales["byPage"]["2"]["pixelsPerUnit"] == pytest.approx(ppu_from_ratio(240))
    assert "1" not in doc.page_scales["byPage"]

    action.result = {"after_state": result.after_state}
    await spec.revert(world["ctx"], action)  # type: ignore[arg-type]
    assert doc.page_scales["byPage"] == {}
    assert _FakeService.rescaled == [(2, 100)]


async def test_all_pages_sets_every_page_and_the_default(world: dict[str, Any]) -> None:
    spec = TakeoffSetPageScaleSpec()
    doc = world["doc"]
    draft = await spec.build(world["ctx"], {"document_id": str(doc.id), "scale_text": "1:100", "all_pages": True})
    assert sorted(draft.payload["page_scales"]["byPage"]) == ["1", "2", "3"]
    assert draft.payload["page_scales"]["defaultScale"]["pixelsPerUnit"] == pytest.approx(ppu_from_ratio(100))
    assert any(n.key.endswith("scale_bare_ratio") for n in draft.notes)


async def test_undo_is_refused_after_someone_recalibrated(world: dict[str, Any]) -> None:
    spec = TakeoffSetPageScaleSpec()
    doc = world["doc"]
    draft = await spec.build(world["ctx"], {"document_id": str(doc.id), "scale_text": "1:50", "page": 1})
    action = SimpleNamespace(id=uuid.uuid4(), result=None)
    result = await spec.apply(world["ctx"], action, draft)  # type: ignore[arg-type]
    action.result = {"after_state": result.after_state}
    doc.page_scales = {"defaultScale": {"pixelsPerUnit": 100, "unitLabel": "m"}, "byPage": {"1": {"pixelsPerUnit": 5}}}
    with pytest.raises(ActionConflictError):
        await spec.revert(world["ctx"], action)  # type: ignore[arg-type]


async def test_a_known_length_is_refused_with_a_hint(world: dict[str, Any]) -> None:
    with pytest.raises(ActionValidationError) as err:
        await TakeoffSetPageScaleSpec().build(
            world["ctx"], {"document_id": str(world["doc"].id), "scale_text": "this wall is 15 ft"}
        )
    assert err.value.code == "scale_unclear"
