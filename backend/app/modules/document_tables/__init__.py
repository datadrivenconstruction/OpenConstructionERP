# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Document tables module.

Finds the tables in a project document (PDF, XLSX, CSV) or builds one from a
model's element quantities, exports them to a branded workbook stored as a
schedule document, and takes the edited workbook back as a new version of that
schedule after the user has seen and confirmed the row and cell diff. Rows can
be pushed into a BOQ or a requirement set through saved column mappings.
"""


async def on_startup() -> None:
    """Module startup hook - register permissions and the validation rule set."""
    from app.modules.document_tables.permissions import register_document_tables_permissions
    from app.modules.document_tables.validators import register_document_tables_rules

    register_document_tables_permissions()
    register_document_tables_rules()
