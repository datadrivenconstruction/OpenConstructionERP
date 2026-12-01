# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Data paths of the project_skills module (see app.core.data_paths)."""

from app.core.data_paths import DataPaths, Entity

DATA_PATHS = DataPaths(
    why="data_paths.why.project_skills",
    entities=(
        Entity("ProjectSkill", label="data_paths.entity.project_skill"),
        Entity("ProjectSkillVersion", label="data_paths.entity.project_skill_version"),
    ),
    reason="Joined to projects only; reads code of ai_agents and cde to check names and apply accepted drafts",
)
