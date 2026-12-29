# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The cost item rule is skipped only for a statement proven unable to read a cost item.

Each form a cost item can be reached through keeps the rule, and so does every form
the proof does not understand. Where it is skipped, the SQL is the one the rule
would have produced, letter for letter.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Iterator
from types import SimpleNamespace
from typing import Any

import pytest
import pytest_asyncio
from sqlalchemy import (
    Column,
    ForeignKey,
    Integer,
    MetaData,
    String,
    Table,
    Uuid,
    column,
    exists,
    func,
    inspect,
    literal_column,
    select,
    table,
    text,
    union_all,
)
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import (
    Query,
    aliased,
    column_property,
    configure_mappers,
    joinedload,
    registry,
    relationship,
    selectinload,
    with_loader_criteria,
)
from sqlalchemy.types import TypeDecorator

from app.core import cost_scope, statement_reach
from app.modules.costs.models import CostCatalog, CostItem
from app.modules.users.models import APIKey, User, UserMfa, UserSession
from tests._pg import _import_all_models, transactional_session

_UID = uuid.uuid4()
_ITEMS = CostItem.__table__
_CATALOGS = CostCatalog.__table__
_reg = registry(metadata=MetaData())


class CatalogWithItems:
    """The catalogue table, mapped once more with relationships to its cost items."""


class SameTable:
    """A second entity on the cost item table itself."""


class Animal:
    """The base of a joined and of a single table hierarchy."""


class Dog(Animal):
    pass


class Cat(Animal):
    pass


class Folder:
    """An entity one relationship away from the one that has cost items."""


class Linked:
    """An entity whose relationship goes through the cost item table."""


class Ordered:
    """An entity whose relationship is sorted by a query on cost items."""


class Computed:
    """An entity whose attribute is a query of its own."""


class Wrapped:
    """An entity with a type that wraps the column in SQL."""


class _Upper(TypeDecorator[str]):
    impl = String
    cache_ok = True

    def column_expression(self, column: Any) -> Any:
        return func.upper(column)


def _items(owner_id: Any, **kwargs: Any) -> Any:
    return relationship(
        CostItem,
        primaryjoin=owner_id == _ITEMS.c.catalog_id,
        foreign_keys=_ITEMS.c.catalog_id,
        viewonly=True,
        uselist=True,
        **kwargs,
    )


_reg.map_imperatively(
    CatalogWithItems,
    _CATALOGS,
    properties={"items": _items(_CATALOGS.c.id), "eager_items": _items(_CATALOGS.c.id, lazy="joined")},
)
_reg.map_imperatively(SameTable, _ITEMS)
_animal = Table("t_animal", _reg.metadata, Column("id", Integer, primary_key=True), Column("kind", String))
_dog = Table("t_dog", _reg.metadata, Column("id", ForeignKey("t_animal.id"), primary_key=True))
_reg.map_imperatively(Animal, _animal, polymorphic_on=_animal.c.kind, polymorphic_identity="animal")
_reg.map_imperatively(Dog, _dog, inherits=Animal, polymorphic_identity="dog")
_reg.map_imperatively(Cat, inherits=Animal, polymorphic_identity="cat")
_folder = Table("t_folder", _reg.metadata, Column("id", Uuid, primary_key=True))
_reg.map_imperatively(
    Folder,
    _folder,
    properties={
        "catalogs": relationship(
            CatalogWithItems,
            primaryjoin=_folder.c.id == _CATALOGS.c.id,
            foreign_keys=_CATALOGS.c.id,
            viewonly=True,
        )
    },
)
_plain = Table("t_plain", _reg.metadata, Column("id", Uuid, primary_key=True), Column("up", Uuid))


class Plain:
    """The harmless target of the next two."""


_reg.map_imperatively(Plain, _plain)
_linked = Table("t_linked", _reg.metadata, Column("id", Uuid, primary_key=True))
_reg.map_imperatively(
    Linked,
    _linked,
    properties={
        "plain": relationship(
            Plain,
            secondary=_ITEMS,
            primaryjoin=_linked.c.id == _ITEMS.c.catalog_id,
            secondaryjoin=_plain.c.id == _ITEMS.c.id,
            foreign_keys=[_ITEMS.c.catalog_id, _ITEMS.c.id],
            viewonly=True,
        )
    },
)
_ordered = Table("t_ordered", _reg.metadata, Column("id", Uuid, primary_key=True))
_reg.map_imperatively(
    Ordered,
    _ordered,
    properties={
        "plain": relationship(
            Plain,
            primaryjoin=_ordered.c.id == _plain.c.up,
            foreign_keys=_plain.c.up,
            order_by=select(func.count(_ITEMS.c.id)).scalar_subquery(),
            viewonly=True,
        )
    },
)
_computed = Table("t_computed", _reg.metadata, Column("id", Integer, primary_key=True))
_item_count = select(func.count(_ITEMS.c.id)).scalar_subquery()
_reg.map_imperatively(Computed, _computed, properties={"n": column_property(_item_count)})
_wrapped = Table("t_wrapped", _reg.metadata, Column("id", Integer, primary_key=True), Column("name", _Upper))
_reg.map_imperatively(Wrapped, _wrapped)


@pytest.fixture(scope="module", autouse=True)
def _all_mappers_ready() -> None:
    _import_all_models()
    configure_mappers()


@pytest.fixture(autouse=True)
def _as_a_caller() -> Iterator[None]:
    with cost_scope.caller_scope(_UID):
        yield


def _after_listener(statement: Any, **flags: bool) -> Any:
    state = SimpleNamespace(is_select=True, is_relationship_load=False, is_column_load=False, statement=statement)
    for name, value in flags.items():
        setattr(state, name, value)
    cost_scope._scope_cost_items(state)
    return state.statement


def _unrelated() -> dict[str, Any]:
    return {
        "entity": select(User).where(User.id == _UID),
        "entity without relationships": select(UserSession).where(UserSession.sid == "s"),
        "entity on the other side": select(APIKey).where(APIKey.user_id == _UID),
        "columns": select(User.id, User.email.label("mail")).where(
            User.is_active.is_(True), User.role.in_(["a", "b"]), User.deleted_at.is_(None)
        ),
        "or, not, order, limit": select(User)
        .where((User.role == "a") | ~User.email.ilike("%x%"))
        .order_by(User.email.desc())
        .limit(5)
        .offset(2),
        "count star": select(func.count()).select_from(User).where(User.role == "a"),
        "group": select(User.role, func.count(User.id)).group_by(User.role).having(func.count(User.id) > 1),
        "join of two unrelated": select(User, UserSession.sid)
        .outerjoin(UserSession, (UserSession.user_id == User.id) & (UserSession.sid == "s"))
        .where(User.id == _UID),
    }


def _reaching_or_unproven() -> dict[str, Any]:
    # Built on an entity without relationships: nothing but the form itself keeps the rule.
    cte = select(CostItem.id).cte("picked")
    sub = select(CostItem.id).subquery()
    other = aliased(CostItem)
    return {
        "entity": select(CostItem),
        "column": select(CostItem.id),
        "count": select(func.count(CostItem.id)),
        "select_from": select(func.count()).select_from(CostItem),
        "second entity": select(UserSession.id, CostItem.id),
        "only in where": select(UserSession).where(UserSession.id == CostItem.catalog_id),
        "only in order by": select(UserSession).order_by(CostItem.code),
        "only in group by": select(UserSession.sid).group_by(UserSession.sid, CostItem.code),
        "only in having": select(UserSession.sid).group_by(UserSession.sid).having(func.count(CostItem.id) > 1),
        "inside a function": select(UserSession.id, func.coalesce(CostItem.code, "")),
        "join": select(UserSession).join(CostItem, CostItem.catalog_id == UserSession.id),
        "join on clause": select(UserSession).join(UserMfa, UserMfa.user_id == CostItem.catalog_id),
        "join_from": select(UserSession.id).join_from(UserSession, CostItem, CostItem.catalog_id == UserSession.id),
        "alias": select(other),
        "alias column": select(other.id),
        "joined alias": select(UserSession).join(other, other.catalog_id == UserSession.id),
        "in subquery": select(UserSession).where(UserSession.id.in_(select(CostItem.catalog_id))),
        "exists": select(UserSession).where(exists().where(CostItem.catalog_id == UserSession.id)),
        "scalar subquery": select(UserSession.id, select(func.count(CostItem.id)).scalar_subquery()),
        "from subquery": select(sub.c.id),
        "joined subquery": select(UserSession).join(sub, sub.c.id == UserSession.id),
        "cte": select(cte.c.id),
        "unused cte": select(UserSession).add_cte(cte),
        "union": union_all(select(CostItem.id), select(CostItem.id)),
        "from_statement": select(CostItem).from_statement(text("select * from oe_costs_item")),
        "from_statement over a select": select(UserSession).from_statement(select(UserSession)),
        "legacy query": Query(CostItem).statement,
        "text": text("select * from oe_costs_item"),
        "text column": select(UserSession.id, text("oe_costs_item.rate")),
        "text criterion": select(UserSession).where(text("exists (select 1 from oe_costs_item)")),
        "literal column": select(UserSession.id, literal_column("oe_costs_item.rate")),
        "core table": select(_ITEMS),
        "core table beside an entity": select(UserSession.id, _ITEMS.c.id),
        "core table by name": select(UserSession.id, table("oe_costs_item", column("id")).c.id),
        "core select of another table": select(UserSession.__table__),
        "copied table": select(UserSession.id, _ITEMS.to_metadata(MetaData()).c.id),
        "another entity on the table": select(SameTable),
        "relationship, lazy": select(CatalogWithItems),
        "relationship, column only": select(CatalogWithItems.id),
        "relationship, joined option": select(CatalogWithItems).options(joinedload(CatalogWithItems.items)),
        "relationship, selectin option": select(CatalogWithItems).options(selectinload(CatalogWithItems.items)),
        "join along a relationship": select(CatalogWithItems).join(CatalogWithItems.items),
        "relationship any()": select(CatalogWithItems).where(CatalogWithItems.items.any()),
        "relationship, two steps away": select(Folder),
        "relationship, secondary table": select(Linked),
        "relationship, order with a query": select(Ordered),
        "polymorphic base": select(Animal),
        "joined inheritance": select(Dog),
        "single table inheritance": select(Cat),
        "computed attribute": select(Computed),
        "type that adds SQL": select(Wrapped),
        # Unrelated, but not a form the proof covers: the rule stays.
        "unrelated alias": select(aliased(UserSession)),
        "unrelated subquery": select(UserSession).where(UserSession.user_id.in_(select(UserMfa.user_id))),
        "for update": select(UserSession).with_for_update(),
    }


def test_an_unrelated_statement_is_left_as_it_was() -> None:
    def rendered(statement: Any) -> tuple[str, dict[str, Any]]:
        compiled = statement.compile(dialect=postgresql.dialect())
        return str(compiled), dict(compiled.params)

    rule = with_loader_criteria(CostItem, cost_scope.visible_cost_items(_UID), include_aliases=True)
    for name, statement in _unrelated().items():
        assert _after_listener(statement) is statement, name
        assert rendered(statement.options(rule)) == rendered(statement), name


def test_every_other_statement_keeps_the_rule() -> None:
    for plain in (UserSession, UserMfa):
        assert not inspect(plain).relationships
        assert cost_scope.is_free_of_cost_items(select(plain))
    lost = [
        name
        for name, statement in _reaching_or_unproven().items()
        if len(_after_listener(statement)._with_options) != len(statement._with_options) + 1
    ]
    assert lost == []


@pytest.mark.parametrize("load", ["is_relationship_load", "is_column_load"])
def test_a_load_started_by_a_loaded_object_keeps_the_rule(load: str) -> None:
    assert _after_listener(select(UserSession), **{load: True})._with_options


def test_an_error_while_looking_keeps_the_rule(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*_args: Any) -> bool:
        raise RuntimeError("not understood")

    assert cost_scope.is_free_of_cost_items(select(UserSession))
    monkeypatch.setattr(statement_reach, "_is_harmless", broken)
    assert _after_listener(select(UserSession))._with_options


@pytest.mark.parametrize("gains", ["relationship", "query", "subclass", "relationship of its target"])
def test_an_entity_that_changes_later_is_looked_at_again(gains: str) -> None:
    late = registry(metadata=MetaData())

    class Late:
        pass

    class Sub(Late):
        pass

    class Target:
        pass

    own = Table("t_late", late.metadata, Column("id", Uuid, primary_key=True))
    other = Table("t_target", late.metadata, Column("id", Uuid, primary_key=True), Column("late", ForeignKey(own.c.id)))
    target = late.map_imperatively(Target, other)
    mapper = late.map_imperatively(Late, own, properties={"targets": relationship(Target)})
    late.configure()
    assert cost_scope.is_free_of_cost_items(select(Late))
    if gains == "relationship":
        mapper.add_property("items", _items(own.c.id))
    elif gains == "relationship of its target":
        target.add_property("items", _items(other.c.id))
    elif gains == "query":
        mapper.add_property("n", column_property(select(func.count(_ITEMS.c.id)).scalar_subquery()))
    else:
        late.map_imperatively(Sub, inherits=Late)
        # Not configured yet: nothing is known about what it adds.
        assert not cost_scope.is_free_of_cost_items(select(Late))
        late.configure()
    assert not cost_scope.is_free_of_cost_items(select(Late))


@pytest_asyncio.fixture
async def session() -> AsyncIterator[AsyncSession]:
    async with transactional_session() as s:
        yield s


async def _user(s: AsyncSession) -> uuid.UUID:
    user = User(
        id=uuid.uuid4(),
        email=f"free-{uuid.uuid4().hex[:8]}@test.io",
        hashed_password="x" * 60,
        full_name="Scope Test",
        role="editor",
        metadata_={},
    )
    s.add(user)
    await s.flush()
    return user.id


async def test_relationship_loads_and_nested_reads_follow_the_rule(session: AsyncSession) -> None:
    with cost_scope.system_scope():
        owner, other = await _user(session), await _user(session)
        catalog = CostCatalog(id=uuid.uuid4(), name="free-probe", currency="EUR", created_by=owner)
        session.add(catalog)
        await session.flush()
        item = CostItem(
            id=uuid.uuid4(),
            code="FREE.1",
            description="wall",
            unit="m2",
            rate="1",
            currency="EUR",
            region=f"R-{uuid.uuid4().hex[:6]}",
            catalog_id=catalog.id,
            is_active=True,
        )
        session.add(item)
        await session.flush()
        catalog_id, item_id = catalog.id, item.id

    entity = select(CatalogWithItems).where(CatalogWithItems.id == catalog_id)
    picked = select(CostItem.id).where(CostItem.id == item_id).cte()
    for reader, seen in ((owner, 1), (other, 0)):
        with cost_scope.caller_scope(reader):
            for option in (joinedload, selectinload):
                session.expunge_all()
                row = (await session.execute(entity.options(option(CatalogWithItems.items)))).unique().scalar_one()
                assert len(row.items) == seen, option.__name__
                assert len(row.eager_items) == seen, "joined by the mapper itself"
            session.expunge_all()
            row = (await session.execute(entity)).unique().scalar_one()
            assert await session.run_sync(lambda _s, r=row: len(r.items)) == seen, "lazy load"
            assert len((await session.execute(select(picked.c.id))).all()) == seen, "cte"
            joined = select(User.id).join(CostItem, CostItem.id == item_id).where(User.id == reader)
            assert len((await session.execute(joined)).all()) == seen, "join"
