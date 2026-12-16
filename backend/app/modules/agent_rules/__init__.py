# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""No-code agent rules: trigger -> conditions -> proposed actions.

A rule watches one project data source (BOQ lines, RFIs, budget lines, submittals, change orders),
keeps the records that pass its conditions and turns each into a proposal through the same
action specs the assistant uses. Nothing is written until a person applies the proposal; every
run is recorded, can be dry-run against recent data and rolled back as a whole.
"""


async def on_startup() -> None:
    """Register the module's permissions and subscribe event-triggered rules to the bus."""
    from app.modules.agent_rules import events  # noqa: F401 - subscribes on import
    from app.modules.agent_rules.permissions import register_agent_rules_permissions

    register_agent_rules_permissions()
