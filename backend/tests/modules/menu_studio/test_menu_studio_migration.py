# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The Menu Studio migration sits on the last release head, upgrades a database and downgrades cleanly."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

VERSIONS = Path(__file__).resolve().parents[3] / "alembic" / "versions"
TABLES = ("oe_menu_studio_version", "oe_menu_studio_template")


def _load():
    spec = importlib.util.spec_from_file_location("_vms01", VERSIONS / "vms01_menu_studio.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_the_migration_is_the_only_head_and_chains_to_an_existing_revision() -> None:
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    cfg = Config()
    cfg.set_main_option("script_location", str(VERSIONS.parent))
    script = ScriptDirectory.from_config(cfg)
    heads = script.get_heads()
    assert len(heads) == 1
    assert "vms01_menu_studio" in {rev.revision for rev in script.walk_revisions(base="base", head=heads[0])}
    assert script.get_revision(_load().down_revision) is not None


async def test_upgrade_is_idempotent_and_downgrade_removes_both_tables() -> None:
    from app.config import get_settings

    get_settings.cache_clear()
    from app.database import Base, engine

    mod = _load()

    def run(sync_conn: sa.Connection) -> None:
        Base.metadata.create_all(sync_conn)
        for name in TABLES:
            sync_conn.execute(sa.text(f"DROP TABLE IF EXISTS {name} CASCADE"))
        with Operations.context(MigrationContext.configure(sync_conn)):
            mod.upgrade()
            names = set(sa.inspect(sync_conn).get_table_names())
            assert set(TABLES) <= names
            cols = {c["name"] for c in sa.inspect(sync_conn).get_columns(TABLES[0])}
            assert {"tenant_id", "version", "payload", "note", "restored_from", "created_by"} <= cols
            uniques = {u["name"] for u in sa.inspect(sync_conn).get_unique_constraints(TABLES[0])}
            assert "uq_menu_studio_version_tenant_version" in uniques
            mod.upgrade()  # a second run, or the boot heal having built the tables first, changes nothing
            mod.downgrade()
            assert not set(TABLES) & set(sa.inspect(sync_conn).get_table_names())
            mod.upgrade()

    async with engine.connect() as conn:
        trans = await conn.begin()
        try:
            await conn.run_sync(run)
        finally:
            await trans.rollback()
