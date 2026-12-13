"""Design: re-tighten the sheet-set completeness columns the boot heal added nullable.

An upgrade from a release without sheet sets had the heal add the three columns
bare (nullable, no default), which keeps ``/api/health`` degraded. Guards on
nullability, backfills NULLs with the values ``cde_n2_design_sheet_sets`` gave
them and restores NOT NULL and DEFAULT. Idempotent; the boot path does the same
through the registered repair.

Revision ID: vdsn04_design_completeness_not_null
Revises: vdsn03_design_intents
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "vdsn04_design_completeness_not_null"
down_revision: str | Sequence[str] | None = "vdsn03_design_intents"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_DELIVERABLE = "oe_design_deliverable"
_SETUP = "oe_design_setup"


def _state(table: str) -> dict[str, tuple[bool, object]]:
    inspector = sa.inspect(op.get_bind())
    if table not in inspector.get_table_names():
        return {}
    return {c["name"]: (bool(c["nullable"]), c.get("default")) for c in inspector.get_columns(table)}


def _alter(live: dict[str, tuple[bool, object]], column: str, literal: str) -> dict[str, object] | None:
    if column not in live:
        return None
    nullable, default = live[column]
    if not nullable and default is not None:
        return None
    kwargs: dict[str, object] = {}
    if nullable:
        kwargs["nullable"] = False
    if default is None:
        kwargs["server_default"] = sa.text(literal)
    return kwargs


# boot-repair: registry=design_completeness_not_null
# data-rewrite-ack: table=oe_design_deliverable growth=bounded rows=one row per design deliverable of a project, not a per-event log
# data-rewrite-ack: table=oe_design_setup growth=bounded rows=one row per project design setup
def upgrade() -> None:
    live = _state(_DELIVERABLE)
    kwargs = _alter(live, "completeness_state", "'no_plan'")
    if kwargs is not None:
        if kwargs.get("nullable") is False:
            op.get_bind().execute(
                sa.text(f"UPDATE {_DELIVERABLE} SET completeness_state = 'no_plan' WHERE completeness_state IS NULL")
            )  # noqa: S608
        op.alter_column(_DELIVERABLE, "completeness_state", **kwargs)
    kwargs = _alter(live, "completeness", "'{}'")
    if kwargs is not None:
        if kwargs.get("nullable") is False:
            op.get_bind().execute(
                sa.text(f"UPDATE {_DELIVERABLE} SET completeness = '{{}}' WHERE completeness IS NULL")
            )  # noqa: S608
        op.alter_column(_DELIVERABLE, "completeness", **kwargs)
    kwargs = _alter(_state(_SETUP), "completeness_gate", "'warn'")
    if kwargs is not None:
        if kwargs.get("nullable") is False:
            op.get_bind().execute(
                sa.text(f"UPDATE {_SETUP} SET completeness_gate = 'warn' WHERE completeness_gate IS NULL")
            )  # noqa: S608
        op.alter_column(_SETUP, "completeness_gate", **kwargs)


def downgrade() -> None:
    """Data backfill; the columns stay as the models declare them."""
