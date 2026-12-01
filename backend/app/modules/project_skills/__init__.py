# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Project skills: the rules of a project, read by people and by every AI surface."""


async def on_startup() -> None:
    """Register permissions, rules, the skills source, providers, agent tools and the document controller."""
    from app.core.project_skills import register_skills_source
    from app.modules.project_skills.document_controller import register_document_controller
    from app.modules.project_skills.permissions import register_project_skills_permissions
    from app.modules.project_skills.providers import register_builtin_providers
    from app.modules.project_skills.service import SkillsSourceImpl
    from app.modules.project_skills.tools import register_skill_tools
    from app.modules.project_skills.validators import register_project_skills_rules

    register_project_skills_permissions()
    register_project_skills_rules()
    register_skills_source(SkillsSourceImpl())
    register_builtin_providers()
    register_skill_tools()
    register_document_controller()
    try:
        from app.modules.project_skills import kpis  # noqa: F401 - registers the KPI
    except ImportError:  # BI dashboards not installed
        pass
