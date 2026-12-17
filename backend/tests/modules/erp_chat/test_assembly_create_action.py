"""``assembly.create``: prices only from real data with provenance, rate by the assemblies module.

Database-free: the three finders are replaced by fakes, so the pricing order, the regional
factor, the "no source -> no price" rule and the rate computation run without PostgreSQL.
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest

from app.modules.assemblies.service import _compute_typed_total
from app.modules.erp_chat.actions import assembly_create as mod
from app.modules.erp_chat.actions import labels, registry
from app.modules.erp_chat.actions.base import ActionConflictError, ActionContext

CATALOG = {
    "pavers": {
        "id": str(uuid.uuid4()),
        "name": "Concrete paver 6x6",
        "price": Decimal("4.10"),
        "unit": "SF",
        "currency": "USD",
        "region": None,
        "source": "user",
        "date": "2026-11-02",
    }
}
COSTS = {
    "base": {
        "id": str(uuid.uuid4()),
        "code": "31-23-BASE",
        "name": "Class II aggregate base",
        "price": Decimal("40.00"),
        "unit": "CY",
        "currency": "USD",
        "region": "US",
        "source": "cwicr",
        "date": "2026-07-01",
    }
}
FACTOR = {
    "region": "US-CA-SF",
    "factor": "1.25",
    "category": "all",
    "source": "regional index 2026",
    "date": "2026-10-01",
}


def _key(name: str) -> str:
    return name.lower().split()[0]


@pytest.fixture
def fakes(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    state: dict[str, Any] = {"factor": FACTOR}

    async def find_catalog(_s: Any, name: str, unit: str, _rid: Any) -> Any:
        return CATALOG.get(_key(name))

    async def find_cost_item(_s: Any, name: str, unit: str, region: Any) -> Any:
        return COSTS.get(_key(name))

    async def find_region_factor(_s: Any, region: Any) -> Any:
        return state["factor"] if region else None

    monkeypatch.setattr(mod, "find_catalog", find_catalog)
    monkeypatch.setattr(mod, "find_cost_item", find_cost_item)
    monkeypatch.setattr(mod, "find_region_factor", find_region_factor)
    return state


def _ctx() -> ActionContext:
    return ActionContext(session=SimpleNamespace(), user_id=uuid.uuid4(), role="editor")


ARGS: dict[str, Any] = {
    "name": "Paver driveway",
    "unit": "SF",
    "category": "Hardscape",
    "region": "US-CA-SF",
    "components": [
        {"name": "Pavers 6x6", "resource_type": "material", "unit": "SF", "quantity": 1, "waste_pct": 5},
        {
            "name": "Base Class II 8 in",
            "resource_type": "material",
            "unit": "CY",
            "quantity": 0.0247,
            "derivation": "0.667 ft x 1 SF / 27 = 0.0247 CY",
            "waste_pct": 10,
        },
        {"name": "Polymeric sand", "resource_type": "material", "unit": "LB", "quantity": 0.5},
    ],
}


def test_registered_with_labels() -> None:
    spec = registry.get_spec("assembly.create")
    assert spec is not None and spec.tool_name == "propose_create_assembly"
    keys = labels.all_keys()
    assert "erp_chat.action.type.assembly.create" in keys
    assert "assembly_unpriced" in labels.ERRORS


async def test_catalog_first_then_cost_db_with_stated_region_factor(fakes: dict[str, Any]) -> None:
    draft = await mod.AssemblyCreateSpec().build(_ctx(), dict(ARGS))
    pavers, base, sand = draft.payload["components"]
    assert pavers["source"]["kind"] == "catalog" and pavers["catalog_resource_id"] == CATALOG["pavers"]["id"]
    assert pavers["region_factor"] is None
    assert base["source"]["kind"] == "cost_db" and base["source"]["date"] == "2026-07-01"
    assert Decimal(base["unit_price"]) == Decimal("50.0000")
    assert base["region_factor"]["source"] == "regional index 2026"
    assert draft.preview()["kind"] == "assembly"


async def test_no_source_means_no_price(fakes: dict[str, Any]) -> None:
    draft = await mod.AssemblyCreateSpec().build(_ctx(), dict(ARGS))
    sand = draft.payload["components"][2]
    assert sand["unit_price"] is None and sand["source"] is None and sand["new_resource"] is True
    assert draft.payload["rate"] is None
    assert any(n.key.endswith("assembly_needs_prices") for n in draft.notes)
    with pytest.raises(ActionConflictError):
        await mod.AssemblyCreateSpec().check_apply_gates(
            SimpleNamespace(require_permissions=lambda _p: None), draft.payload
        )


async def test_model_price_is_ignored_only_user_price_counts(fakes: dict[str, Any]) -> None:
    args = {**ARGS, "components": [dict(ARGS["components"][2], unit_price=9.99)]}
    draft = await mod.AssemblyCreateSpec().build(_ctx(), args)
    assert draft.payload["components"][0]["unit_price"] is None
    args = {**ARGS, "components": [dict(ARGS["components"][2], user_unit_price="0.80")]}
    draft = await mod.AssemblyCreateSpec().build(_ctx(), args)
    assert draft.payload["components"][0]["source"]["kind"] == "user"


async def test_rate_equals_assemblies_module_computation(fakes: dict[str, Any]) -> None:
    args = {**ARGS, "components": ARGS["components"][:2]}
    draft = await mod.AssemblyCreateSpec().build(_ctx(), args)
    expected = Decimal(
        _compute_typed_total(
            resource_type="material", factor=1.0, quantity=1.0, unit_cost=Decimal("4.10"), metadata={"waste_pct": "5"}
        )
    ) + Decimal(
        _compute_typed_total(
            resource_type="material",
            factor=1.0,
            quantity=0.0247,
            unit_cost=Decimal("50.0000"),
            metadata={"waste_pct": "10"},
        )
    )
    assert Decimal(draft.payload["rate"]) == expected


async def test_without_region_factor_price_is_unchanged_and_noted(fakes: dict[str, Any]) -> None:
    fakes["factor"] = None
    draft = await mod.AssemblyCreateSpec().build(_ctx(), dict(ARGS))
    base = draft.payload["components"][1]
    assert Decimal(base["unit_price"]) == Decimal("40.00") and base["region_factor"] is None
    assert any(n.key.endswith("assembly_no_region_factor") for n in draft.notes)


def test_factor_not_applied_to_a_price_from_the_same_region() -> None:
    row = mod.price_component(
        {"name": "x", "unit": "CY", "quantity": "1"},
        catalog=None,
        cost_item={**COSTS["base"], "region": "US-CA-SF"},
        region_factor=FACTOR,
    )
    assert Decimal(row["unit_price"]) == Decimal("40.00") and row["region_factor"] is None
