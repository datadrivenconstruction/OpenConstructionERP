"""Rows for every table the demo seed leaves empty, made from the SQLAlchemy models.

    python rust/compare/auto_data.py --report data.json

Runs once on a database that Python has created and seeded with its demo. It adds the people and
projects of the comparison and fills the empty tables. Nothing is random: the same database gives
the same rows. A row the database refuses is counted with the reason and left out.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import enum
import importlib
import json
import os
import re
import sys
import types
import typing
import uuid
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1] / "backend")]

from kit import PEOPLE, PROJECTS  # noqa: E402

ROWS = 8
#: Generated ids start like this, so that a fault can be told from one on demo data alone.
GENERATED = "a07a"
OWNER = "demo@openconstructionerp.com"
TEXTS = ["Tür Süd", "Смета «Б»", "基础工程", "façade 'B' \"2\"", "أعمال الخرسانة", "plain", "100% _x_", "Łódź"]
AMOUNTS = ["1.5", "0", "1234567.89", "-0.01", "0.000001", "99999999", "12.50", "3"]
NUMBERS = [7, 0, 1, 32000, -3, 2, 100, 5]


def stable(*parts: object) -> str:
    """The same id for the same words, marked as generated."""
    text = str(uuid.uuid5(uuid.NAMESPACE_URL, "/".join(map(str, parts))))
    return GENERATED + text[len(GENERATED) :]


def fixed_world(world: Any) -> Any:
    """The people and projects of the comparison with the same ids in every run."""
    world.people = {name: stable("person", name) for name in PEOPLE}
    world.projects = {name: stable("project", name) for name in PROJECTS}
    return world


def database() -> str:
    url = os.environ["DATABASE_URL"].replace("+asyncpg", "")
    if "compare" not in url.rsplit("/", 1)[-1]:
        raise SystemExit("this writes to the database, so its name must contain 'compare'")
    return url


def models() -> Any:
    """The metadata with every table of the application."""
    from app.database import Base

    app = HERE.parents[1] / "backend" / "app"
    for file in sorted([*app.glob("modules/*/*models*.py"), *app.glob("core/**/*models*.py")]):
        name = ".".join(file.relative_to(app.parent).with_suffix("").parts)
        try:
            importlib.import_module(name)
        except Exception as exc:  # noqa: BLE001 - one module must not hide the others
            print(f"not imported: {name}: {exc}", file=sys.stderr)
    return Base.metadata


def few_of(hint: Any, metadata: list[Any]) -> list[str]:
    """The texts a field allows: a Literal, an enumeration or a pattern that spells them out."""
    if typing.get_origin(hint) is typing.Annotated:
        hint, *more = typing.get_args(hint)
        metadata = [*metadata, *more]
    if typing.get_origin(hint) in (typing.Union, types.UnionType):
        return [value for one in typing.get_args(hint) for value in few_of(one, metadata)]
    if typing.get_origin(hint) is typing.Literal:
        return [one for one in typing.get_args(hint) if isinstance(one, str)]
    if isinstance(hint, type) and issubclass(hint, enum.Enum):
        return [one.value for one in hint if isinstance(one.value, str)]
    for rule in metadata:
        pattern = getattr(rule, "pattern", None)
        if isinstance(pattern, str) and (found := re.fullmatch(r"\^\(?(?:\?:)?([\w.-]+(?:\|[\w.-]+)*)\)?\$", pattern)):
            return found[1].split("|")
    return []


@dataclass
class Rule:
    """What the models of a module say about a field of one name."""

    allowed: list[str] = field(default_factory=list)
    least: float | None = None
    most: float | None = None
    pattern: str = ""
    listed: bool = False
    number: bool = False


def rules(module: str) -> dict[str, Rule]:
    """Per field name, what the Pydantic models of a module accept: a row outside of it cannot be read."""
    from pydantic import BaseModel

    for part in ("schemas", "router"):
        with contextlib.suppress(Exception):
            importlib.import_module(f"app.modules.{module}.{part}")
    loaded = [one for name, one in sorted(sys.modules.items()) if name.startswith(f"app.modules.{module}.")]
    found: dict[str, Rule] = {}
    for one in (value for part in loaded for value in list(vars(part).values())):
        if not (isinstance(one, type) and issubclass(one, BaseModel) and one.__module__.startswith("app.")):
            continue
        for name, info in one.model_fields.items():
            rule = found.setdefault(name, Rule())
            metadata = list(info.metadata)
            rule.allowed = list(dict.fromkeys([*rule.allowed, *few_of(info.annotation, metadata)]))
            hints = typing.get_args(info.annotation) or (info.annotation,)
            origins = {typing.get_origin(info.annotation), *(typing.get_origin(h) or h for h in hints)}
            rule.listed |= list in origins
            rule.number |= bool({int, float, Decimal} & origins)
            for limit in metadata:
                for key in ("ge", "gt"):
                    if isinstance(low := getattr(limit, key, None), int | float | Decimal):
                        rule.least = max(float(low) + (key == "gt"), rule.least or float(low))
                for key in ("le", "lt"):
                    if isinstance(high := getattr(limit, key, None), int | float | Decimal):
                        rule.most = min(float(high) - (key == "lt"), float(high) if rule.most is None else rule.most)
                if isinstance(pattern := getattr(limit, "pattern", None), str):
                    rule.pattern = pattern
    return found


def bounded(amount: Decimal, rule: Rule) -> Decimal:
    if rule.least is not None and amount < Decimal(str(rule.least)):
        return Decimal(str(rule.least))
    if rule.most is not None and amount > Decimal(str(rule.most)):
        return Decimal(str(rule.most))
    return amount


def nouns(name: str) -> list[str]:
    """What the table behind `supplier_quote_id` may be called, the longest first."""
    words = name.removesuffix("_id").split("_")
    found = []
    for start in range(len(words)):
        noun = "_".join(words[start:])
        plural = f"{noun[:-1]}ies" if noun.endswith("y") else f"{noun}es" if noun.endswith(("s", "x", "ch")) else ""
        found += [noun, f"{noun}s", *([plural] if plural else [])]
    return found


PEOPLE_WORDS = re.compile(r"(^|_)(user_id|owner_id|author_id|assignee_id)$|_by$|^assigned_to$")


class Filler:
    def __init__(self, metadata: Any) -> None:
        self.tables = dict(metadata.tables)
        self.sorted = metadata.sorted_tables
        #: Per table, the ids on file with their project.
        self.ids: dict[str, list[tuple[Any, str | None]]] = {}
        self.rules: dict[str, dict[str, Rule]] = {}

    def module(self, table: Any) -> str:
        for mapper in __import__("app.database", fromlist=["Base"]).Base.registry.mappers:
            if mapper.local_table is table:
                parts = mapper.class_.__module__.split(".")
                return parts[2] if len(parts) > 2 and parts[1] == "modules" else ""
        return ""

    def refers(self, table: Any, column: Any) -> Any:
        """The table a column points at, by its foreign key or else by its name."""
        for key in column.foreign_keys:
            return self.tables.get(key.target_fullname.rsplit(".", 1)[0])
        name = column.name
        if PEOPLE_WORDS.search(name):
            return self.tables.get("oe_users_user")
        if not name.endswith("_id"):
            return None
        prefix = table.name.split("_")[1] if "_" in table.name else ""
        for noun in nouns(name):
            near = [t for t in self.tables if t.startswith(f"oe_{prefix}") and t.endswith(f"_{noun}")]
            far = [t for t in self.tables if t.endswith(f"_{noun}")]
            if found := sorted(near or far, key=len):
                return self.tables[found[0]]
        return None

    def pick(self, held: Any, project: str, at: int) -> Any:
        rows = self.ids.get(held.name, [])
        near = [row for row in rows if row[1] == project] or rows
        return near[at % len(near)][0] if near else None

    def value(self, table: Any, column: Any, project: str, at: int, rules_: dict[str, Rule]) -> Any:
        from sqlalchemy import types as sql

        from app.database import GUID

        kind, name = column.type, column.name
        rule = rules_.get(name, Rule())
        if name in ("created_at", "updated_at"):
            # Two rows share each moment, so that a sort by it alone has ties.
            return datetime(2026, 3, 1, 12, tzinfo=UTC) + timedelta(days=at // 2)
        if name == "project_id":
            return project
        if column.nullable and at % 4 == 1:
            return None
        if name == "id" or (column.primary_key and not column.foreign_keys):
            if isinstance(kind, sql.Integer):
                return 900_000 + at
            return stable(table.name, at)
        if (held := self.refers(table, column)) is not None:
            picked = self.pick(held, project, at)
            if picked is not None or column.foreign_keys or column.nullable:
                return picked
        if isinstance(kind, GUID):
            return None if column.nullable else stable(name, project)
        default = column.default.arg if column.default is not None and column.default.is_scalar else None
        inner = getattr(kind, "impl", None)
        if isinstance(kind, sql.Enum):
            return kind.enums[at % len(kind.enums)]
        if isinstance(kind, sql.Boolean):
            return at % 2 == 0
        if isinstance(kind, sql.JSON):
            if name.startswith("meta"):
                return {} if at % 2 == 0 else {"note": TEXTS[at % len(TEXTS)]}
            # An empty object is not a polygon or a profile: leave such a column empty where it may be.
            if column.nullable:
                return None
            made = column.default.arg(None) if column.default is not None and column.default.is_callable else default
            server = str(getattr(column.server_default, "arg", ""))
            return [] if rule.listed or isinstance(made, list) or "[" in server else {}
        if isinstance(kind, sql.Integer):
            return int(bounded(Decimal(NUMBERS[at % len(NUMBERS)]), rule))
        if isinstance(kind, sql.Float):
            return float(bounded(Decimal(AMOUNTS[at % len(AMOUNTS)]), rule))
        if isinstance(kind, sql.Numeric):
            whole = (kind.precision or 18) - (kind.scale or 0)
            amount = bounded(Decimal(AMOUNTS[at % len(AMOUNTS)]), rule)
            return amount if abs(amount) < Decimal(10) ** whole else Decimal("1.5")
        if isinstance(kind, sql.DateTime) or isinstance(inner, sql.DateTime):
            return datetime(2026, 1 + at % 12, 1 + at, 9, 30, tzinfo=UTC)
        if isinstance(kind, sql.Date):
            return date(2026, 1 + at % 12, 1 + at)
        if isinstance(kind, sql.LargeBinary):
            return b""
        length = getattr(kind, "length", None) or getattr(inner, "length", None)
        day = date(2026, 1 + at % 12, 1 + at).isoformat()
        if name.endswith(("_date", "_at", "_on")) or name in ("date", "valid_from", "valid_to", "period_start"):
            return day[: length or None]
        if rule.allowed:
            return rule.allowed[at % len(rule.allowed)]
        if "timezone" in name or name == "tz":
            return ["Europe/Berlin", "America/New_York", "Asia/Tokyo", "UTC"][at % 4]
        if rule.pattern:
            for candidate in (f"a{at}", "other", "a", f"A{at}", "AB", str(at), "2026-01", "#336699"):
                if re.search(rule.pattern, candidate):
                    return candidate[: length or None]
        if rule.number:
            return str(bounded(Decimal(AMOUNTS[at % len(AMOUNTS)]), rule))[: length or None]
        if name == "currency" or name.endswith("currency"):
            return ["EUR", "USD", "CHF", "JPY"][at % 4]
        if "country" in name:
            return ["DE", "US", "GB", "CN"][at % 4][: length or None]
        if re.search(r"(amount|price|rate|total|cost|value|quantity|percent|budget|factor|score|probability)", name):
            return AMOUNTS[at % len(AMOUNTS)][: length or None]
        if isinstance(default, str) and default and at % 2 == 0:
            return default
        if re.search(r"(status|type|kind|category|severity|priority|level|mode|state)", name):
            server = str(getattr(column.server_default, "arg", "")).strip("'")
            usual = default if isinstance(default, str) and default else server if server.isidentifier() else ""
            return (usual or ("draft" if "status" in name else "other"))[: length or None]
        unique = column.unique or re.search(r"(code|number|key|slug|sid|token|hash)", name)
        text = f"{TEXTS[at % len(TEXTS)]} {at}"
        if unique:
            text = f"{at}-{stable(table.name, name, at)[4:12]}"
        return text[: length or None]

    async def known(self, conn: Any, table: Any) -> None:
        from sqlalchemy import text

        if "id" not in table.columns:
            return
        project = "project_id" if "project_id" in table.columns else "NULL"
        try:
            async with conn.begin_nested():
                rows = await conn.execute(
                    text(f'SELECT id, {project} FROM "{table.name}" ORDER BY id::text LIMIT 200')  # noqa: S608
                )
                self.ids[table.name] = [(row[0], row[1] and str(row[1])) for row in rows]
        except Exception:  # noqa: BLE001 - a table of a module that was not installed
            self.ids[table.name] = []

    async def fill(self, conn: Any, table: Any, projects: list[str]) -> tuple[int, str]:
        module = self.module(table)
        if module not in self.rules:
            self.rules[module] = rules(module) if module else {}
        made, why = 0, ""
        for at in range(ROWS):
            project = projects[at % len(projects)]
            row = {c.name: self.value(table, c, project, at, self.rules[module]) for c in table.columns}
            # A column that may be left to the database is left to it, not sent as NULL.
            row = {n: v for n, v in row.items() if v is not None or table.columns[n].server_default is None}
            try:
                async with conn.begin_nested():
                    await conn.execute(table.insert().values(**row))
                made += 1
            except Exception as exc:  # noqa: BLE001 - counted, with the reason
                why = str(getattr(exc, "orig", exc)).split("\n")[0][:160]
        if made:
            await self.known(conn, table)
        return made, why


async def prepare(report: Path | None) -> None:
    import asyncpg
    from compare import seed_people, seed_projects
    from kit import World
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine

    url = database()
    metadata = models()
    db = await asyncpg.connect(url)
    world = fixed_world(World(db, 0))
    if not await db.fetchval("SELECT 1 FROM oe_users_user WHERE id = $1", world.people["ann"]):
        await seed_people(world, [])
        await seed_projects(world)
    owner = await db.fetchval("SELECT id FROM oe_users_user WHERE email = $1", OWNER)
    if owner is None:
        raise SystemExit("the demo is not seeded: there is no demo account")
    demo = [
        row["id"]
        for row in await db.fetch("SELECT id FROM oe_projects_project WHERE owner_id = $1 ORDER BY name", owner)
    ]
    await db.close()
    projects = [*demo[:3], world.projects["shared"], world.projects["own"]]

    engine = create_async_engine(url.replace("postgresql://", "postgresql+asyncpg://"))
    filler = Filler(metadata)
    existing: dict[str, int] = {}
    refused: dict[str, str] = {}
    filled: Counter[str] = Counter()
    async with engine.begin() as conn:
        there = {
            row[0] for row in await conn.execute(text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'"))
        }
        for table in filler.sorted:
            if table.name in there:
                existing[table.name] = (await conn.execute(text(f'SELECT count(*) FROM "{table.name}"'))).scalar()  # noqa: S608
                if existing[table.name]:
                    await filler.known(conn, table)
        empty = [table for table in filler.sorted if existing.get(table.name) == 0]
        # More than once, because tables may refer to each other.
        for _ in range(3):
            for table in [table for table in empty if not filled[table.name]]:
                made, why = await filler.fill(conn, table, projects)
                filled[table.name] += made
                refused[table.name] = why
    await engine.dispose()
    summary = {
        "tables": len(existing),
        "filled_by_demo": sum(1 for count in existing.values() if count),
        "demo_rows": sum(existing.values()),
        "empty_after_demo": len(empty),
        "filled_by_generator": sum(1 for count in filled.values() if count),
        "generated_rows": sum(filled.values()),
        "still_empty": {name: why for name, why in sorted(refused.items()) if not filled[name]},
    }
    print(json.dumps({k: v for k, v in summary.items() if k != "still_empty"}))
    print(f"still empty: {len(summary['still_empty'])}")
    if report:
        report.write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--report", type=Path, help="write what was filled as JSON to this file")
    asyncio.run(prepare(parser.parse_args().report))
