# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""merge heads: MCP server drafts, invoice category documents, menu studio.

Revision ID: v3399_merge_batch_heads
Revises: v3333_mcp_server_drafts, vinv01_invoice_category_docs, vms01_menu_studio
Create Date: 2026-12-15
"""

from __future__ import annotations

from typing import Sequence, Union

revision: str = "v3399_merge_batch_heads"
down_revision: Union[str, Sequence[str], None] = (
    "v3333_mcp_server_drafts",
    "vinv01_invoice_category_docs",
    "vms01_menu_studio",
)
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
