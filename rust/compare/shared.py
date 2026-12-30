"""Rows that a module seeds into the project "shared" and into a table that another module's cases seed too.

The modules of a part share one database, so such a row turns up in the lists and counts of the other
module. A quick run leaves that module out and would not notice. The rows that are known to do no harm
are recorded in shared_rows.txt.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import asyncpg

HERE = Path(__file__).resolve().parent
RECORD = HERE / "shared_rows.txt"


def recorded() -> dict[tuple[str, str], int]:
    lines = (line.split("#")[0].split() for line in RECORD.read_text(encoding="utf-8").splitlines())
    return {(module, table): int(rows) for module, table, rows in filter(None, lines)}


class Shared:
    """Counts what each seed adds to the project."""

    def __init__(self, db: asyncpg.Connection, project: Any, tables: dict[str, list[str]]) -> None:
        self.db = db
        self.project = str(project)
        #: The case files that name each table.
        self.users: dict[str, set[str]] = {}
        for module, own in tables.items():
            for table in own:
                self.users.setdefault(table, set()).add(module)
        self.known = recorded()
        self.with_project: set[str] = set()
        self.seen: dict[str, int] = {}

    async def start(self) -> None:
        rows = await self.db.fetch(
            "SELECT table_name FROM information_schema.columns"
            " WHERE table_schema = 'public' AND column_name = 'project_id'"
        )
        self.with_project = {row["table_name"] for row in rows}

    async def count(self) -> dict[str, int]:
        """The rows of the project in every table that a case file names."""
        tables = sorted(self.users.keys() & self.with_project)
        parts = (f"SELECT '{t}' AS name, count(*) AS rows FROM \"{t}\" WHERE project_id::text = $1" for t in tables)
        return {row["name"]: row["rows"] for row in await self.db.fetch(" UNION ALL ".join(parts), self.project)}

    async def added(self, module: str) -> list[str]:
        """What the seed of the module, which has just run, added without being recorded."""
        before, self.seen = self.seen, await self.count()
        found = []
        for table, total in self.seen.items():
            others = ", ".join(sorted(self.users[table] - {module}))
            if not others or table.startswith(f"oe_{module}_"):
                continue
            rows = total - before.get(table, 0)
            if rows != self.known.get((module, table), 0):
                found.append(
                    f"{module}: seeds {rows} rows of {table} into the project shared, where the cases of {others}"
                    f" may count them. Use another project, or run both modules together and record"
                    f' "{module} {table} {rows}" in rust/compare/shared_rows.txt'
                )
        return found
