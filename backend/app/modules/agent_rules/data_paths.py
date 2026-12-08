# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Data paths of the agent_rules module (see app.core.data_paths)."""

from app.core.data_paths import DataPaths, Entity

DATA_PATHS = DataPaths(
    why="data_paths.why.agent_rules",
    entities=(
        Entity("AgentRule", label="data_paths.entity.agent_rule"),
        Entity("AgentRuleRun", label="data_paths.entity.agent_rule_run"),
    ),
    reason="Joins only projects and users; reads code of boq, rfi, finance, submittals and changeorders and proposes through erp_chat actions",
)
