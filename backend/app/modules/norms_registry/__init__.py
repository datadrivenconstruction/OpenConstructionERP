# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Building codes and norms registry: documents, clauses, citations, applicability.

Not to be confused with ``norm_expansion`` / ``norm_pricing`` (estimating
norms). Other modules integrate through :mod:`app.modules.norms_registry.api`
(``cite``, ``search_norms``, ``link_clause``, ``clause_links``).
"""

from app.modules.norms_registry.manifest import manifest


async def on_startup() -> None:
    """Register permissions and event subscribers."""
    from app.modules.norms_registry.events import register_norms_registry_subscribers
    from app.modules.norms_registry.permissions import register_norms_registry_permissions

    register_norms_registry_permissions()
    register_norms_registry_subscribers()


__all__ = ["manifest", "on_startup"]
