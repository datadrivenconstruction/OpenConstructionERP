"""rust/port.py refuses what it does not understand."""

import importlib.util
import sys
import uuid
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Any, Literal

import pytest
from fastapi import APIRouter, Header, Query
from pydantic import BaseModel, computed_field, field_serializer
from sqlalchemy import JSON, Column, DateTime, Float, ForeignKey, Integer, MetaData, Numeric, String, Table, insert

from app.database import GUID

FILE = Path(__file__).resolve().parents[3] / "rust" / "port.py"
SPEC = importlib.util.spec_from_file_location("rust_port", FILE)
port = importlib.util.module_from_spec(SPEC)
sys.modules["rust_port"] = port
SPEC.loader.exec_module(port)

KIT_SPEC = importlib.util.spec_from_file_location("rust_kit", FILE.parent / "compare" / "kit.py")
kit = importlib.util.module_from_spec(KIT_SPEC)
sys.modules["rust_kit"] = kit
KIT_SPEC.loader.exec_module(kit)


class Colour(StrEnum):
    RED = "red"
    BLUE = "blue"


def read(endpoint: Any) -> Any:
    router = APIRouter()
    router.get("/")(endpoint)
    return port.Read("sample", "/api/v1/sample/", router.routes[0])


async def understood(
    limit: int = Query(50, ge=1, le=200),
    search: str | None = Query(None, max_length=20),
    colour: Colour | None = None,
    kind: Literal["a", "b"] = "a",
    state: str | None = Query(None, pattern=r"^(open|closed)$"),
    since: date | None = None,
    owner: uuid.UUID | None = None,
    mine: bool = False,
    needed: str = Query(min_length=1),
) -> None: ...


def test_the_query_of_a_route_becomes_readers():
    found = {one.name: one.reader for one in port.query(read(understood))}
    assert found == {
        "limit": 'ask::whole(ctx, "limit", 1, 200)?.unwrap_or(50)',
        "search": 'ask::text(ctx, "search", 0, 20)?',
        "colour": 'ask::one_of(ctx, "colour", &["red", "blue"])?',
        "kind": 'ask::one_of(ctx, "kind", &["a", "b"])?.unwrap_or("a")',
        "state": 'ask::one_of(ctx, "state", &["open", "closed"])?',
        "since": 'ask::day(ctx, "since")?',
        "owner": 'ask::id(ctx, "owner")?',
        "mine": 'ask::flag(ctx, "mine")?.unwrap_or(false)',
        "needed": 'ask::required(ask::text(ctx, "needed", 1, usize::MAX)?)?',
    }


async def many(tag: Annotated[list[str] | None, Query()] = None) -> None: ...
async def fraction(share: float = 0.5) -> None: ...
async def pattern(code: str = Query("x", pattern=r"^[a-z]+$")) -> None: ...
async def loose_choice(code: str = Query("a", pattern=r"^a|b$")) -> None: ...
async def header(x_kind: str = Header("a")) -> None: ...
async def moment(since: datetime | None = None) -> None: ...


@pytest.mark.parametrize("endpoint", [many, fraction, pattern, loose_choice, header, moment])
def test_other_queries_are_refused(endpoint):
    with pytest.raises(port.Refused):
        port.query(read(endpoint))


class Plain(BaseModel):
    model_config = {"from_attributes": True}
    name: str


class Computed(Plain):
    @computed_field
    @property
    def label(self) -> str:
        return self.name.upper()


class Serialized(Plain):
    @field_serializer("name")
    def shout(self, value: str) -> str:
        return value.upper()


class Stripped(BaseModel):
    model_config = {"str_strip_whitespace": True}
    name: str


def test_schemas_that_only_copy_are_accepted():
    port.plain_schema(Plain)


@pytest.mark.parametrize("schema", [Computed, Serialized, Stripped])
def test_schemas_that_do_more_are_refused(schema):
    with pytest.raises(port.Refused, match=schema.__name__):
        port.plain_schema(schema)


@pytest.mark.parametrize(
    ("kind", "hint", "expected"),
    [
        (GUID(), uuid.UUID, "Id"),
        (String(20), str, "String"),
        (Integer(), int, "i32"),
        (DateTime(timezone=True), datetime, "String"),
        (Numeric(18, 4), Decimal, "Money"),
        (Float(), float, "Fraction"),
        (JSON(), dict[str, Any], "Stored<Record>"),
        (JSON(), list[str], "Stored<Vec<String>>"),
        (String(20), Decimal, None),
        (Numeric(18, 4), float, None),
        (GUID(), str, None),
        (DateTime(), datetime, None),
        (JSON(), list[int], None),
    ],
)
def test_columns_are_paired_with_types_or_refused(kind, hint, expected):
    column = Column("value", kind)
    if expected is None:
        with pytest.raises(port.Refused, match=r"x\.value"):
            port.column_type(column, hint, "x.value")
    else:
        assert port.column_type(column, hint, "x.value")[1] == expected


TABLE = Table("rust_port_sample", MetaData(), Column("id", Integer, primary_key=True))


async def store(session: Any) -> None:
    await session.execute(insert(TABLE))


async def writes_further_down(session: Any = None) -> list[str]:
    await store(session)
    return []


async def commits(session: Any = None) -> None:
    await session.commit()


async def reads_in_a_loop(session: Any = None) -> list[str]:
    return [await session.scalar(name) for name in ("a", "b")]


def test_a_write_is_found_where_it_happens():
    assert "writes" in port.reach(commits).python


def test_a_write_is_followed_into_the_application(monkeypatch):
    monkeypatch.setattr(store, "__module__", "app.modules.sample.service")
    assert port.reach(writes_further_down).python == {"writes": "modules.sample.service.store"}


def test_a_query_in_a_loop_is_a_warning_sign():
    router = APIRouter()
    router.add_api_route("/", reads_in_a_loop, response_model=list[str])
    route = port.Read("sample", "/", router.routes[0])
    found = port.signs(route, port.reach(reads_in_a_loop))
    assert any(sign.startswith("a query in a loop") for sign in found)
    assert "no page limit" in found


def test_a_seeded_row_names_the_column_its_key_points_at():
    metadata = MetaData()
    Table("reasons", metadata, Column("id", GUID(), primary_key=True), Column("code", String(20), unique=True))
    deals = Table(
        "deals", metadata, Column("reason", ForeignKey("reasons.code")), Column("by", ForeignKey("reasons.id"))
    )
    code = port.sample(metadata.tables["reasons"].columns["code"], "shared", 3)
    assert port.sample(deals.columns["reason"], "own", 3) == code
    assert port.sample(deals.columns["by"], "own", 3) == port.row_id("reasons", "shared", 3)


def test_a_route_without_a_reader_keeps_its_cases() -> None:
    cases = kit.standard_cases("/x") + kit.role_cases("/x", None)
    assert kit.for_readers(cases, None) is cases


def test_a_reader_only_turns_answers_to_other_people_into_refusals() -> None:
    cases = kit.standard_cases("/x") + [kit.Case(who, "/x", who=who) for who in kit.ROLES]
    reader = kit.Reader(("ann",), refused=404)
    narrowed = kit.for_readers(cases, reader)

    assert [case.name for case in narrowed] == [case.name for case in cases]
    for before, after in zip(cases, narrowed, strict=True):
        if after is before:
            continue
        assert before.who is not None
        assert before.who not in ("ann", "admin")
        assert (before.by, before.expect in (0, 200)) == ("rust", True)
        assert (after.by, after.expect) == ("python", 404)
    for case in narrowed:
        if case.who is not None and not reader.allows(case.who):
            assert case.by == "python" or case.expect not in (0, 200), case.name
    assert not kit.Reader(("ann",), admin=False).allows("admin")


def test_an_administrator_stands_in_where_the_usual_person_may_not_read() -> None:
    cases = kit.standard_cases("/x")
    asked = kit.for_readers(cases, kit.ADMINS, stand_in=True)
    for before, after in zip(cases, asked, strict=True):
        if before.who == "ann" and before.by == "rust" and before.expect in (0, 200):
            assert (after.who, after.expect) == ("admin", before.expect)
    roles = {case.who: case for case in kit.for_readers(kit.role_cases("/x", None), kit.ADMINS)}
    assert {who for who, case in roles.items() if case.expect != 403} == {"admin", "superuser"}
    assert {case.by for case in roles.values()} == {"rust"}
