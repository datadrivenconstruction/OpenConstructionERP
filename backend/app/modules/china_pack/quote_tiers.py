# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""GB 50500 reading of the quote-tier cost split.

In a GB 50500 bill the 措施项目 (measure items, i.e. site operating costs) that
are priced as a lump sum carry ``cn_measure_basis == "lump_sum"``. The neutral
quote-tier export counts such a position as a site cost whole.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

RULE_NAME = "cn_lump_sum_measures"


def is_lump_sum_measure(metadata: Mapping[str, Any]) -> bool:
    return str(metadata.get("cn_measure_basis") or "") == "lump_sum"


def register() -> None:
    """Idempotent: registering twice replaces the same rule."""
    from app.modules.boq.quote_tiers import register_site_cost_rule

    register_site_cost_rule(RULE_NAME, is_lump_sum_measure)
