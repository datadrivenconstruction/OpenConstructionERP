# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Product specs module.

A product spec lets a BOQ position be priced before the product is chosen: it
holds the required parameters and a benchmark rate, collects equivalent
catalogue candidates with per-parameter compliance, and records the human
approval. BIM elements stay neutral; they reach a spec through their BOQ links.
"""


async def on_startup() -> None:
    """Register permissions and the product_specs validation rules."""
    from app.modules.product_specs.permissions import register_product_specs_permissions
    from app.modules.product_specs.validators import register_product_specs_rules

    register_product_specs_permissions()
    register_product_specs_rules()
