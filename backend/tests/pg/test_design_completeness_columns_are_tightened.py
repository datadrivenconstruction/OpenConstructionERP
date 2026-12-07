"""An upgrade from a release without sheet sets must not leave /api/health degraded.

The boot heal adds a column NOT NULL only when the model carries a server
default. The three sheet-set columns had Python-only defaults, so the heal added
them nullable, ``not_null_divergences`` reported them, and health stayed
"degraded". The model now declares the defaults and a boot repair tightens
databases that already took the old path.
"""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


_SCHEMA = "oe_test_vdsn04"
_COLUMNS = {
    "oe_design_deliverable": ("completeness_state", "completeness"),
    "oe_design_setup": ("completeness_gate",),
}


def test_the_models_declare_the_server_defaults_the_heal_needs() -> None:
    from app.modules.design_management.models import DesignDeliverable, DesignSetup

    for model, cols in (
        (DesignDeliverable, _COLUMNS["oe_design_deliverable"]),
        (DesignSetup, _COLUMNS["oe_design_setup"]),
    ):
        for name in cols:
            col = model.__table__.c[name]
            assert col.server_default is not None, f"{model.__tablename__}.{name} has no server default"


async def test_the_repair_tightens_what_the_old_heal_left_nullable_and_health_divergence_clears(pg_engine) -> None:
    from app.modules.design_management.repairs import _run

    async with pg_engine.connect() as conn:
        await conn.execute(text(f"DROP SCHEMA IF EXISTS {_SCHEMA} CASCADE"))
        await conn.execute(text(f"CREATE SCHEMA {_SCHEMA}"))
        await conn.execute(text(f"SET search_path TO {_SCHEMA}"))
        await conn.execute(
            text(
                "CREATE TABLE oe_design_deliverable (id INTEGER PRIMARY KEY, "
                "completeness_state VARCHAR(20), completeness JSON)"
            )
        )
        await conn.execute(text("CREATE TABLE oe_design_setup (id INTEGER PRIMARY KEY, completeness_gate VARCHAR(10))"))
        await conn.execute(text("INSERT INTO oe_design_deliverable (id) VALUES (1)"))
        await conn.execute(text("INSERT INTO oe_design_setup (id, completeness_gate) VALUES (1, 'block')"))
        await conn.commit()
        try:
            async with AsyncSession(bind=conn) as session:
                assert await _run(session) == 2
                await session.commit()
            rows = (
                await conn.execute(
                    text(
                        "SELECT table_name, column_name, is_nullable, column_default FROM information_schema.columns "
                        "WHERE table_schema = current_schema() AND column_name LIKE 'completeness%'"
                    )
                )
            ).all()
            assert len(rows) == 3
            assert all(r[2] == "NO" and r[3] is not None for r in rows), rows
            row = (
                await conn.execute(text("SELECT completeness_state, completeness::text FROM oe_design_deliverable"))
            ).one()
            assert row[0] == "no_plan" and row[1] == "{}"
            assert (await conn.execute(text("SELECT completeness_gate FROM oe_design_setup"))).scalar() == "block"
            async with AsyncSession(bind=conn) as session:
                assert await _run(session) == 0
        finally:
            await conn.rollback()
            await conn.execute(text(f"DROP SCHEMA IF EXISTS {_SCHEMA} CASCADE"))
            await conn.commit()
