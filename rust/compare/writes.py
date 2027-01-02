"""Compares what a write leaves in the database: every changed row of every table.

Triggers note each change while Python answers. The changes are undone, Rust gets the same request
on the same data, and both lists have to be equal. Events are compared through a webhook that wants
all of them: its log holds name, payload, source and what else a subscriber sees.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import re
import time
from collections import Counter
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import asyncpg

OUTBOX = "oe_core_event_outbox"
DELIVERY = "oe_integrations_delivery"
WEBHOOK = "oe_integrations_webhook"
#: How an event travels and is noted here, not what the request did.
TOOLS = {OUTBOX, WEBHOOK}
#: Differs from one request to the next.
MEASURED = {DELIVERY: {"duration_ms"}}
#: Lists of an event that Python fills in no order.
SETS = ("affected_user_ids",)
#: Counted from a moment in the past, so a second apart. Shown as counted, which NULL is not.
COUNTED = {"oe_crm_opportunity_stage_history": {"duration_in_previous_seconds"}}
#: Columns beside the key of a new row that a server fills with a random id of its own.
MADE = {
    "oe_bcf_comment": ("guid",),
    "oe_bcf_topic": ("guid",),
    "oe_bcf_viewpoint": ("guid",),
    "oe_boq_position": ("link_group_id",),
    "oe_boq_rate_card": ("family_id",),
    "oe_equipment_rate_catalogue": ("family_id",),
    "oe_photos_site_walk": ("route_key",),
}
#: The same inside a JSON column: the list whose entries get an `id` when they are added, by table and column.
#: None: the column is that list.
MADE_INSIDE: dict[str, dict[str, str | None]] = {
    "oe_design_permit": {"conditions": None},
    "oe_tendering_package": {"metadata": "addenda"},
}
UUID = re.compile(r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}|[0-9a-f]{32}")
#: Columns that a job of Python writes on its own. A change of these alone is not the request's.
BY_JOBS = {"oe_finance_invoice_mailbox": {"last_polled_at", "last_error", "updated_at"}}
#: How long nothing may happen before a request counts as finished: with events on their way, after a
#: success of Python, and when all is done with the answer. What comes later shows as a difference.
EVENTS, QUIET, SOON = 0.7, 0.4, 0.15
TIME = re.compile(r"(\d{4}-\d\d-\d\d)([T ])(\d\d:\d\d:\d\d)(\.\d+)?")
EVENT_ID = re.compile(r'("event_id": ?)"[0-9a-f-]{36}"')

SCHEMA = """
DROP SCHEMA IF EXISTS oe_compare CASCADE;
CREATE SCHEMA oe_compare;
CREATE TABLE oe_compare.change (n bigserial PRIMARY KEY, tab text, op text, old text, new text);
CREATE FUNCTION oe_compare.note() RETURNS trigger LANGUAGE plpgsql SET timezone TO 'UTC' AS $$
DECLARE
    before text;
    after text;
BEGIN
    IF TG_OP <> 'INSERT' THEN before := OLD::text; END IF;
    IF TG_OP <> 'DELETE' THEN after := NEW::text; END IF;
    INSERT INTO oe_compare.change (tab, op, old, new) VALUES (TG_TABLE_NAME, TG_OP, before, after);
    RETURN NULL;
END $$;
"""


#: What ends a run of plain characters in such a text.
SPECIAL = re.compile(r'["\\,]')


def fields(text: str) -> list[str | None]:
    """The values of a row in the text form of PostgreSQL, where an empty field is a NULL."""
    found: list[str | None] = []
    # In pieces: a row can hold a document of several megabytes.
    value: list[str] | None = None
    quoted, at, end = False, 1, len(text) - 1
    while at < end:
        special = SPECIAL.search(text, at, end)
        stop = special.start() if special else end
        if stop > at:
            value = value or []
            value.append(text[at:stop])
            at = stop
            continue
        char = text[at]
        if char == "," and not quoted:
            found.append(None if value is None else "".join(value))
            value = None
            at += 1
            continue
        value = [] if value is None else value
        if char == '"' and quoted and text[at + 1] == '"':
            value.append('"')
            at += 1
        elif char == '"':
            quoted = not quoted
        elif char == "\\":
            value.append(text[at + 1])
            at += 1
        else:
            value.append(char)
        at += 1
    found.append(None if value is None else "".join(value))
    return found


@dataclass(frozen=True)
class Table:
    columns: list[str]
    #: Columns that can be written, and the key with its types.
    own: list[str]
    key: dict[str, str]


@dataclass(frozen=True)
class Change:
    table: str
    kind: str
    old: str | None
    new: str | None


class Watch:
    """Notes and undoes what a request changes."""

    def __init__(self, db: asyncpg.Connection) -> None:
        self.db = db
        self.tables: dict[str, Table] = {}
        #: Tables that change without a request.
        self.restless: set[str] = set()
        #: Events Python publishes without a request.
        self.background: set[str] = set()
        #: Webhooks of the seeds that are switched off for now.
        self.quiet: list[str] = []

    async def install(self, admin: str) -> None:
        """Put the triggers in place and add the webhook."""
        await self.db.execute(SCHEMA)
        rows = await self.db.fetch(
            "SELECT c.relname, a.attname, a.attgenerated <> '' AS computed, format_type(a.atttypid, a.atttypmod) AS kind,"
            " coalesce(a.attnum = ANY (i.indkey::int2[]), false) AS is_key"
            " FROM pg_class c JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped"
            " LEFT JOIN pg_index i ON i.indrelid = c.oid AND i.indisprimary"
            " WHERE c.relnamespace = 'public'::regnamespace AND c.relkind = 'r' ORDER BY c.relname, a.attnum"
        )
        for row in rows:
            table = self.tables.setdefault(row["relname"], Table([], [], {}))
            table.columns.append(row["attname"])
            if not row["computed"]:
                table.own.append(row["attname"])
            if row["is_key"]:
                table.key[row["attname"]] = row["kind"]
        # What this script does itself is not noted.
        await self.db.execute("SET oe.compare = 'off'")
        await self.db.execute(
            "INSERT INTO oe_integrations_webhook (id, created_at, updated_at, user_id, name, url, events, is_active,"
            " failure_count, metadata) VALUES (gen_random_uuid(), now(), now(), $1, 'compare', 'http://127.0.0.1:9/',"
            " '[\"*\"]', true, 0, '{}')",
            admin,
        )
        for name in self.tables:
            await self.db.execute(
                f'CREATE TRIGGER oe_compare AFTER INSERT OR UPDATE OR DELETE ON public."{name}" FOR EACH ROW'
                " WHEN (current_setting('oe.compare', true) IS DISTINCT FROM 'off')"
                " EXECUTE FUNCTION oe_compare.note()"
            )

    async def only_ours(self, only: bool) -> None:
        """Switch the webhooks of the seeds off, or on again for the modules whose cases are about them.

        Every event would reach them too, and a case counts what reaches the webhook of this script.
        """
        if only:
            rows = await self.db.fetch(
                f"UPDATE {WEBHOOK} SET is_active = false WHERE is_active AND name <> 'compare' RETURNING id::text"
            )
            self.quiet += [row["id"] for row in rows]
        else:
            await self.db.execute(f"UPDATE {WEBHOOK} SET is_active = true WHERE id::text = ANY($1)", self.quiet)
            self.quiet = []

    async def remove(self) -> None:
        await self.db.execute("DROP SCHEMA IF EXISTS oe_compare CASCADE")
        await self.db.execute("DELETE FROM oe_integrations_webhook WHERE name = 'compare'")

    async def settle(self, quiet: float, most: float) -> None:
        """Wait until nothing has changed for a while, and forget what changed until then."""
        give_up = last = time.monotonic()
        give_up += most
        seen = 0
        await self.start()
        while time.monotonic() - last < quiet and time.monotonic() < give_up:
            await asyncio.sleep(0.5)
            now = await self.db.fetchval("SELECT count(*) FROM oe_compare.change")
            if now != seen:
                seen, last = now, time.monotonic()
        await self.db.execute(f"DELETE FROM {DELIVERY}")

    async def look_around(self, seconds: float) -> None:
        """See which tables change on their own."""
        await self.start()
        await asyncio.sleep(seconds)
        rows = await self.db.fetch("SELECT DISTINCT tab FROM oe_compare.change")
        self.restless = {row["tab"] for row in rows} - {DELIVERY} - TOOLS
        rows = await self.db.fetch(f"SELECT DISTINCT event_type FROM {DELIVERY}")
        self.background = {row["event_type"] for row in rows}

    async def start(self) -> None:
        await self.db.execute("TRUNCATE oe_compare.change")
        # The address refuses every event, and Python gives up on such a webhook after a while.
        await self.db.execute(f"UPDATE {WEBHOOK} SET is_active = true, failure_count = 0 WHERE name = 'compare'")

    async def finish(self, quiet: float = QUIET) -> list[Change]:
        """Wait until all has been said, then return the changes and undo them."""
        last, since, give_up = 0, time.monotonic(), time.monotonic() + 20
        while time.monotonic() - since < quiet:
            await asyncio.sleep(0.05)
            row = await self.db.fetchrow(
                f"SELECT (SELECT count(*) FROM oe_compare.change WHERE tab <> ALL($1)) AS seen,"
                f" (SELECT count(*) FROM {OUTBOX}) AS waiting,"
                f" EXISTS (SELECT 1 FROM oe_compare.change WHERE tab = '{OUTBOX}') AS told",
                list(self.restless),
            )
            if row["told"]:
                quiet = max(quiet, EVENTS)
            if row["seen"] != last or (row["waiting"] and time.monotonic() < give_up):
                last, since = row["seen"], time.monotonic()
        rows = await self.db.fetch("SELECT tab, op, old, new FROM oe_compare.change ORDER BY n")
        changes = [Change(*row) for row in rows if row["tab"] not in self.restless]
        await self.undo(changes)
        return [change for change in changes if not self.is_background(change)]

    @contextlib.asynccontextmanager
    async def noting(self) -> AsyncIterator[None]:
        """Note what this script itself changes, so that `taken` finds it."""
        await self.db.execute("SET oe.compare = 'on'")
        try:
            yield
        finally:
            await self.db.execute("SET oe.compare = 'off'")

    async def taken(self) -> list[Change]:
        """What has changed since `start`, left as it is. `undo` takes it back."""
        rows = await self.db.fetch("SELECT tab, op, old, new FROM oe_compare.change ORDER BY n")
        return [Change(*row) for row in rows if row["tab"] not in self.restless]

    def is_background(self, change: Change) -> bool:
        if change.table in BY_JOBS and change.kind == "UPDATE":
            pairs = zip(
                self.tables[change.table].columns, fields(change.old or ""), fields(change.new or ""), strict=True
            )
            return {name for name, old, new in pairs if old != new} <= BY_JOBS[change.table]
        if change.table != DELIVERY:
            return False
        row = fields(change.new or change.old or "")
        return row[self.tables[DELIVERY].columns.index("event_type")] in self.background

    async def undo(self, changes: list[Change]) -> None:
        async with self.db.transaction():
            await self.db.execute("SET LOCAL session_replication_role = replica")
            for change in reversed(changes):
                table = self.tables[change.table]
                if change.new is not None:
                    row = dict(zip(table.columns, fields(change.new), strict=True))
                    where = " AND ".join(
                        f'"{name}" = ${i}::text::{kind}' for i, (name, kind) in enumerate(table.key.items(), 1)
                    )
                    await self.db.execute(
                        f'DELETE FROM "{change.table}" WHERE {where}', *(row[name] for name in table.key)
                    )
                if change.old is not None:
                    names = ", ".join(f'"{name}"' for name in table.own)
                    values = ", ".join(f'(r)."{name}"' for name in table.own)
                    await self.db.execute(
                        f'INSERT INTO "{change.table}" ({names}) OVERRIDING SYSTEM VALUE'
                        f' SELECT {values} FROM (SELECT $1::text::"{change.table}" AS r) x',
                        change.old,
                    )

    def net(self, changes: list[Change]) -> list[Change]:
        """One change per row: from what it was to what it is in the end."""
        rows: dict[tuple[str, ...], Change] = {}
        for change in changes:
            table = self.tables[change.table]
            row = dict(zip(table.columns, fields(change.new or change.old or ""), strict=True))
            key = (change.table, *(str(row[name]) for name in table.key))
            old = rows[key].old if key in rows else change.old
            kind = "INSERT" if old is None else "UPDATE" if change.new is not None else "DELETE"
            rows[key] = Change(change.table, kind, old, change.new)
        return [change for change in rows.values() if change.old != change.new]

    def row(self, change: Change) -> dict[str, str | None]:
        """The row after the change, by column."""
        return dict(zip(self.tables[change.table].columns, fields(change.new or ""), strict=True))

    async def known(self) -> frozenset[str]:
        """The ids the columns in MADE hold before a request, which are therefore not new after it."""
        found = []
        for table, columns in MADE.items():
            for column in columns if table in self.tables else ():
                found += await self.db.fetch(f'SELECT DISTINCT "{column}"::text FROM "{table}"')
        return frozenset(str(row[0]) for row in found)

    def without_new(
        self,
        changes: list[Change],
        since: datetime,
        known: frozenset[str] = frozenset(),
        later: timedelta | None = None,
    ) -> Callable[[str], str]:
        """Takes out of a text what is new in every request: the ids of new rows and the time.

        An id of MADE is named by the order of its first appearance, so that one value in two places
        stays one value, and two stay two. `later`: a time this far from now is new as well.
        """
        fresh: dict[str, str] = {}
        for change in changes:
            if change.kind == "INSERT" and "id" in self.tables[change.table].columns:
                new = dict(zip(self.tables[change.table].columns, fields(change.new or ""), strict=True))
                fresh[str(new["id"])] = f"(new {change.table})"
        count = 0
        for change in changes:
            if change.kind == "INSERT" and change.table in MADE:
                new = dict(zip(self.tables[change.table].columns, fields(change.new or ""), strict=True))
                for column in MADE[change.table]:
                    value = str(new[column])
                    if UUID.fullmatch(value) and value not in known and value not in fresh:
                        count += 1
                        fresh[value] = f"(made {change.table}.{column} {count})"
        # What a row held before its first change here. A delivery just made and then updated was not there before.
        first: dict[tuple[str, str], str] = {}
        for change in changes:
            columns = self.tables[change.table].columns
            key = dict(zip(columns, fields(change.old or change.new or ""), strict=True)).get("id")
            first.setdefault((change.table, str(key)), change.old or "")
        before = " ".join(first.values())
        for change in changes:
            for column, entries in MADE_INSIDE.get(change.table, {}).items() if change.new else ():
                for value in entry_ids(self.row(change)[column], entries):
                    if UUID.fullmatch(value) and value not in before and value not in fresh:
                        count += 1
                        fresh[value] = f"(made {change.table}.{column} {count})"

        def moment(match: re.Match[str]) -> str:
            at = datetime.fromisoformat(f"{match[1]}T{match[3]}{match[4] or ''}").replace(tzinfo=UTC)
            # A time cut to whole seconds may seem earlier than the request. One with a fraction is not: a row
            # that was written just before keeps its own time.
            cut = timedelta(seconds=2) if match[4] is None else timedelta(milliseconds=1)
            now = datetime.now(UTC)
            if since - cut <= at <= now + timedelta(seconds=1):
                return f"(now{match[2]})"
            if later and since + later - min(cut, timedelta(seconds=1)) <= at <= now + later:
                return f"(now + {later}{match[2]})"
            return match[0]

        def plain(value: str) -> str:
            value = EVENT_ID.sub(r"\1(event)", TIME.sub(moment, value))
            for new, name in fresh.items():
                value = value.replace(new, name)
            return value

        return plain

    def not_heard(self, changes: list[Change]) -> list[str]:
        """Events of the outbox the webhook did not hear once each, those of one object in their order."""

        def rows(name: str) -> list[dict[str, str | None]]:
            columns = self.tables[name].columns
            new = [change.new for change in changes if change.table == name and change.kind == "INSERT"]
            return [dict(zip(columns, fields(row or ""), strict=True)) for row in new]

        sent: dict[str, list[str]] = {}
        for row in rows(OUTBOX):
            if row["event_name"] not in self.background:
                sent.setdefault(str(row["object_key"]), []).append(str(row["id"]))
        heard = [json.loads(row["payload"] or "{}").get("event_id") for row in rows(DELIVERY)]
        return [
            f"the events {ids} of {key} were heard as {got}"
            for key, ids in sent.items()
            if (got := [id for id in heard if id in ids]) != ids
        ]

    def told(self, changes: list[Change], without_new: Callable[[str], str]) -> Counter[str]:
        """The changes as text. The outbox is the way, not the result."""

        def plain(value: str | None) -> str:
            return "NULL" if value is None else repr(without_new(value))

        found: Counter[str] = Counter()
        for change in changes:
            if change.table in TOOLS:
                continue
            columns = self.tables[change.table].columns
            old = dict(zip(columns, fields(change.old), strict=True)) if change.old else {}
            new = dict(zip(columns, fields(change.new), strict=True)) if change.new else {}
            new |= {name: "(counted)" for name in COUNTED.get(change.table, ()) if new.get(name)}
            for row in (old, new) if change.table == DELIVERY else ():
                if row.get("payload"):
                    row["payload"] = sets_in_order(row["payload"])
            shown = [
                f"{name}={plain(old[name]) + ' -> ' if old else ''}{plain(new[name]) if new else 'gone'}"
                for name in columns
                if name not in MEASURED.get(change.table, set())
                and (name in self.tables[change.table].key or not old or not new or old[name] != new[name])
            ]
            found[f"{change.kind} {change.table}: {', '.join(shown)}"] += 1
        return found


def sets_in_order(payload: str) -> str:
    """An event with the lists of `SETS` sorted. Any other event stays as it was written."""
    if not any(f'"{name}"' in payload for name in SETS):
        return payload
    event = json.loads(payload)
    data = event.get("data") or {}
    data |= {name: sorted(data[name]) for name in SETS if isinstance(data.get(name), list)}
    return json.dumps(event, ensure_ascii=False)


def entry_ids(text: str | None, entries: str | None) -> list[str]:
    """The ids of the entries of one list in a JSON column."""
    held = json.loads(text) if text else None
    rows = held if entries is None else held.get(entries) if isinstance(held, dict) else None
    return [str(row.get("id")) for row in (rows if isinstance(rows, list) else ()) if isinstance(row, dict)]


def not_delivered(changes: list[Change], succeeded: bool) -> list[str]:
    """What is wrong with the way of the events."""
    kinds = Counter(change.kind for change in changes if change.table == OUTBOX)
    if kinds["INSERT"] != kinds["DELETE"]:
        return [f"{kinds['INSERT']} events were stored, {kinds['DELETE']} delivered"]
    if kinds["INSERT"] and not succeeded:
        return ["a refused request stored an event"]
    return []


def left(changes: list[Change]) -> dict[str, int]:
    """How many changes of each kind there are, for `Case.leaves`."""
    return dict(Counter(f"{change.kind} {change.table}" for change in changes if change.table not in TOOLS))


def as_counted(named: dict[str, int], only_the_end: bool) -> dict[str, int]:
    """What a case names. Where only the end counts, a delivery and its result are one new row."""
    return {what: count for what, count in named.items() if not only_the_end or what != f"UPDATE {DELIVERY}"}


def as_named(found: dict[str, int], named: dict[str, int] | None, accepted_again: bool = False) -> dict[str, int]:
    """What was left, as the case counts it. The rows of both servers are compared with each other in any case.

    A case may leave out the deliveries of its events, and may count a change that is accepted twice once.
    """
    if not named:
        return found
    if accepted_again:
        twice = {what for what, count in found.items() if what[:6] == "UPDATE" and count == 2 * named.get(what, 0)}
        found = {what: named[what] if what in twice else count for what, count in found.items()}
    if any(what.endswith(" oe_integrations_delivery") for what in named):
        return found
    return {what: count for what, count in found.items() if not what.endswith(" oe_integrations_delivery")}
