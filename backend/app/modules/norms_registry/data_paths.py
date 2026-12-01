# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Data paths of the norms_registry module (see app.core.data_paths)."""

from app.core.data_paths import DataPaths, Entity

DATA_PATHS = DataPaths(
    why="data_paths.why.norms_registry",
    entities=(
        Entity("NormDocument", label="data_paths.entity.norm_document", route="/norms-registry", scope="global"),
        Entity("NormClause", label="data_paths.entity.norm_clause", route="/norms-registry", scope="global"),
        Entity("ProjectNormSelection", label="data_paths.entity.norm_selection", route="/norms-registry"),
        Entity("NormClauseLink", label="data_paths.entity.norm_clause_link", route="/norms-registry"),
    ),
    reason="Clause links are polymorphic (target_kind, target_id); no foreign key reaches another module's records",
)
