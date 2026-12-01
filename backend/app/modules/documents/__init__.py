# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Document Management module.

Manages project documents (drawings, contracts, specifications, photos)
with file upload/download, categorization, and tagging.
"""


async def on_startup() -> None:
    """Module startup hook - register permissions."""
    from app.modules.documents.permissions import register_document_permissions

    register_document_permissions()

    import app.modules.documents.file_links  # noqa: F401  (registers the "document" signed-link resolver)
