# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Every table the product-spec models point a foreign key at belongs to a module the manifest depends on."""

from __future__ import annotations

import importlib

from app.database import Base
from app.modules.product_specs import models
from app.modules.product_specs.manifest import manifest


def _owner_module(table_name: str) -> str:
    for package in ("projects", "boq", "supplier_catalogs", "allowances", "submittals"):
        importlib.import_module(f"app.modules.{package}.models")
    for mapper in Base.registry.mappers:
        if mapper.local_table is not None and mapper.local_table.name == table_name:
            package = mapper.class_.__module__.split(".")[2]
            return importlib.import_module(f"app.modules.{package}.manifest").manifest.name
    raise AssertionError(f"no model owns {table_name}")


def test_foreign_key_targets_are_declared_dependencies() -> None:
    own = {t for t in Base.metadata.tables if t.startswith("oe_product_specs_")}
    targets = {
        fk.target_fullname.split(".")[0]
        for cls in (
            models.ProductSpec,
            models.ProductSpecCandidate,
            models.ProductSpecEvidence,
            models.ProductSpecPositionLink,
            models.ProductSpecEvent,
        )
        for fk in cls.__table__.foreign_keys
    } - own
    owners = {_owner_module(t) for t in targets}
    assert "oe_submittals" in owners
    assert owners <= set(manifest.depends), owners - set(manifest.depends)
