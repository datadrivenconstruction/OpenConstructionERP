# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Issue #592: imposed variables, missing variable names and the sidecar fallback.

Drives the real ``BOQService._compute_link_detail`` with the element
repository monkeypatched to an in-memory store, as the sibling
``test_quantity_link_resolution`` does. The worked example is the issue's
column: concrete ``volume_m3``, rebar ``volume_m3 * ratio_ha``, formwork
``perimeter_m * height``.
"""

from __future__ import annotations

import types
import uuid
from decimal import Decimal

import pytest

import app.modules.bim_hub.repository as repo_mod
import app.modules.bim_hub.rule_properties as rule_properties
from app.modules.boq.schemas import QuantityLinkCreate, QuantityLinkUpdate, normalize_variable_overrides
from app.modules.boq.service import BOQService


def _elem(stable_id: str, quantities: dict | None = None, properties: dict | None = None, **extra):
    return types.SimpleNamespace(stable_id=stable_id, quantities=quantities or {}, properties=properties or {}, **extra)


@pytest.fixture
def service_with_elements(monkeypatch):
    store: dict[str, types.SimpleNamespace] = {}

    async def _fake_list_by_stable_ids(self, model_id, stable_ids):  # noqa: ARG001
        return [store[s] for s in stable_ids if s in store]

    monkeypatch.setattr(repo_mod.BIMElementRepository, "list_by_stable_ids", _fake_list_by_stable_ids)
    return BOQService(session=types.SimpleNamespace()), store


async def _detail(service: BOQService, ids: list[str], formula: str, **kw):
    return await service._compute_link_detail(
        model_id=uuid.uuid4(),
        stable_ids=ids,
        quantity_field="",
        aggregation=kw.pop("aggregation", "sum"),
        projection_mode="formula",
        formula=formula,
        variable_overrides=kw.pop("variable_overrides", None),
    )


def _columns(service_store):
    service, store = service_store
    store["C1"] = _elem("C1", {"volume_m3": "0.45", "perimeter_m": "1.8"})
    store["C2"] = _elem("C2", {"volume_m3": "0.45", "perimeter_m": "1.8"}, {"height": "3"})
    store["C3"] = _elem("C3", {"volume_m3": "0.6", "perimeter_m": "2.0"}, {"height": "3.5"})
    return service


@pytest.mark.asyncio
async def test_missing_variable_is_named_and_never_counted_as_zero(service_with_elements) -> None:
    service = _columns(service_with_elements)
    detail = await _detail(service, ["C1", "C2", "C3"], "perimeter_m * height")
    # C1 has no height: 1.8*3 + 2.0*3.5 = 5.4 + 7.0
    assert detail.quantity == Decimal("12.4")
    assert detail.contributing == ["C2", "C3"]
    assert detail.missing == ["C1"]
    assert detail.missing_variables == ["height"]


@pytest.mark.asyncio
async def test_imposed_value_fills_the_gap_and_wins_on_every_element(service_with_elements) -> None:
    service = _columns(service_with_elements)
    detail = await _detail(service, ["C1", "C2", "C3"], "perimeter_m * height", variable_overrides={"height": "3"})
    # Imposed 3 on all three: (1.8 + 1.8 + 2.0) * 3
    assert detail.quantity == Decimal("16.8")
    assert detail.missing == []
    assert detail.missing_variables == []


@pytest.mark.asyncio
async def test_imposed_ratio_for_rebar(service_with_elements) -> None:
    service = _columns(service_with_elements)
    detail = await _detail(service, ["C1", "C2", "C3"], "volume_m3 * ratio_ha", variable_overrides={"ratio_ha": "120"})
    assert detail.quantity == Decimal("180.0")  # 1.5 m3 * 120 kg/m3


@pytest.mark.asyncio
async def test_sidecar_fills_a_variable_past_the_row_cap(service_with_elements, monkeypatch) -> None:
    """Bug 2: the row lacks ``type_bp_volume``; the sidecar column has it."""
    service, store = service_with_elements
    store["W1"] = _elem("W1", {"volume_m3": "2"}, model_id=uuid.uuid4())
    store["W2"] = _elem("W2", {"volume_m3": "3"}, {"[Type] BP Volume": "9"}, model_id=uuid.uuid4())
    asked: list[list[str]] = []

    async def _fake_fill(session, wants):  # noqa: ARG001
        asked.extend(keys for _el, keys in wants)
        return [{"[Type] BP Volume": "4"} for _ in wants]

    monkeypatch.setattr(rule_properties, "fill_formula_variables", _fake_fill)
    detail = await _detail(service, ["W1", "W2"], "volume_m3 + type_bp_volume")
    # Only W1 lacked the variable; W2's own row value (9) comes first.
    assert asked == [["type_bp_volume"]]
    assert detail.quantity == Decimal("18")  # (2 + 4) + (3 + 9)
    assert detail.missing == []


@pytest.mark.asyncio
async def test_sidecar_failure_reads_as_missing_not_an_error(service_with_elements, monkeypatch) -> None:
    service, store = service_with_elements
    store["W1"] = _elem("W1", {"volume_m3": "2"}, model_id=uuid.uuid4())

    async def _boom(session, wants):  # noqa: ARG001
        raise OSError("sidecar unreadable")

    monkeypatch.setattr(rule_properties, "fill_formula_variables", _boom)
    detail = await _detail(service, ["W1"], "volume_m3 + type_bp_volume")
    assert detail.missing == ["W1"]
    assert detail.missing_variables == ["type_bp_volume"]


def test_columns_for_variables_match_by_normalised_name() -> None:
    names = ["id", "[Type] BP Volume", "Height", "height ", "Comments"]
    assert rule_properties._columns_for_variables(names, ["type_bp_volume", "height"]) == {
        "type_bp_volume": ["[Type] BP Volume"],
        "height": ["Height", "height "],
    }


def test_inherit_create_needs_no_model_or_elements() -> None:
    data = QuantityLinkCreate(element_source="inherit", projection_mode="formula", formula="volume_m3")
    assert data.model_id is None
    assert data.element_stable_ids == []


def test_own_create_still_needs_model_and_elements() -> None:
    with pytest.raises(ValueError, match="model_id"):
        QuantityLinkCreate(projection_mode="formula", formula="volume_m3", element_stable_ids=["a"])
    with pytest.raises(ValueError, match="element_stable_ids"):
        QuantityLinkCreate(model_id=uuid.uuid4(), projection_mode="formula", formula="volume_m3")


def test_overrides_are_exact_decimal_strings_under_identifier_names() -> None:
    assert normalize_variable_overrides({"height": 3, "ratio_ha": "120.50"}) == {"height": "3", "ratio_ha": "120.50"}
    for bad in ({"Height": 3}, {"height": "abc"}, {"height": True}, {"height": "inf"}):
        with pytest.raises(ValueError):
            normalize_variable_overrides(bad)
    assert QuantityLinkUpdate(variable_overrides={"height": "0.1"}).variable_overrides == {"height": "0.1"}
