# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Document tables permission definitions."""

from app.core.permissions import Role, permission_registry


def register_document_tables_permissions() -> None:
    """Register the module's permissions.

    Reading extracted tables and downloading a workbook is open to viewers.
    Extracting, exporting, storing a new schedule version, pushing rows and
    saving a mapping is editor work; deleting a saved mapping is a manager's
    call because other people's uploads use it.
    """
    permission_registry.register_module_permissions(
        "document_tables",
        {
            "document_tables.read": Role.VIEWER,
            "document_tables.create": Role.EDITOR,
            "document_tables.update": Role.EDITOR,
            "document_tables.delete": Role.MANAGER,
        },
    )
