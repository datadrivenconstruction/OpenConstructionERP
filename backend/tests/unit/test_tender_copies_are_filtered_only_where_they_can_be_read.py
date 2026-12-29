# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The filters that hide tender copies stay on every statement that can read one.

A copy that slips through is counted twice and can be edited in the wrong module,
so a statement goes without the filters only when it is proven to read no such table.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import exists, func, inspect, select, text, union_all
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import aliased, configure_mappers, joinedload, selectinload

from app.core import cost_scope, statement_reach
from app.modules.bid_management import legacy_mirror
from app.modules.bid_management import models as bm
from app.modules.costs.models import CostItem
from app.modules.users.models import User, UserSession
from tests._pg import _import_all_models

_HIDDEN = (
    bm.BidPackage,
    bm.BidPackageLineItem,
    bm.BidInvitation,
    bm.Bidder,
    bm.BidQA,
    bm.BidComparison,
    bm.BidAward,
    bm.BidRejection,
    bm.BidSubmission,
)


@pytest.fixture(scope="module", autouse=True)
def _all_mappers_ready() -> None:
    _import_all_models()
    configure_mappers()


def _state(statement: Any, **fields: Any) -> SimpleNamespace:
    base = {"is_select": True, "is_relationship_load": False, "is_column_load": False, "execution_options": {}}
    return SimpleNamespace(**{**base, "statement": statement, **fields})


def _after_listener(statement: Any, **fields: Any) -> Any:
    state = _state(statement, **fields)
    legacy_mirror._do_orm_execute(state)
    return state.statement


def _added(statement: Any, **fields: Any) -> int:
    return len(_after_listener(statement, **fields)._with_options) - len(statement._with_options)


def _all_filters() -> int:
    return len(legacy_mirror._hide_mirrors()[0])


def test_the_tables_are_those_the_filters_are_about() -> None:
    assert legacy_mirror._hide_mirrors()[1] == {cls.__tablename__ for cls in _HIDDEN}
    assert _all_filters() == len(_HIDDEN)


@pytest.mark.parametrize("entity", _HIDDEN, ids=lambda cls: cls.__name__)
def test_every_way_to_a_filtered_table_keeps_all_filters(entity: Any) -> None:
    # Built on an entity without relationships: nothing but the form itself keeps the filters.
    assert not inspect(UserSession).relationships
    assert _added(select(UserSession)) == 0
    other = aliased(entity)
    cte = select(entity.id).cte("picked")
    sub = select(entity.id).subquery()
    forms = {
        "entity": select(entity),
        "column": select(entity.id),
        "count": select(func.count()).select_from(entity),
        "alias": select(other),
        "alias column": select(other.id),
        "second entity": select(UserSession.id, entity.id),
        "only in where": select(UserSession).where(UserSession.id == entity.id),
        "only in order by": select(UserSession).order_by(entity.id),
        "only in having": select(UserSession.sid).group_by(UserSession.sid).having(func.count(entity.id) > 1),
        "join": select(UserSession).join(entity, entity.id == UserSession.id),
        "joined alias": select(UserSession).join(other, other.id == UserSession.id),
        "in subquery": select(UserSession).where(UserSession.id.in_(select(entity.id))),
        "exists": select(UserSession).where(exists().where(entity.id == UserSession.id)),
        "from subquery": select(sub.c.id),
        "cte": select(cte.c.id),
        "union": union_all(select(entity.id), select(entity.id)),
        "from_statement": select(entity).from_statement(text(f"select * from {entity.__tablename__}")),
        "text": text(f"select * from {entity.__tablename__}"),
        "text criterion": select(UserSession).where(text(f"exists (select 1 from {entity.__tablename__})")),
        "core table": select(entity.__table__),
        "core table beside an entity": select(UserSession.id, entity.__table__.c.id),
    }
    assert [name for name, stmt in forms.items() if _added(stmt) != _all_filters()] == []


def test_relationships_to_a_filtered_table_keep_all_filters() -> None:
    package = bm.BidPackage
    forms = {
        "lazy": select(package),
        "joined": select(package).options(joinedload(package.bidders)),
        "selectin": select(package).options(selectinload(package.line_items)),
        "join along it": select(package).join(package.invitations),
        "any()": select(package).where(package.bidders.any()),
    }
    assert [name for name, stmt in forms.items() if _added(stmt) != _all_filters()] == []
    for load in ("is_relationship_load", "is_column_load"):
        assert _added(select(UserSession), **{load: True}) == _all_filters()


def test_an_unrelated_statement_is_left_as_it_was() -> None:
    def rendered(statement: Any) -> tuple[str, dict[str, Any]]:
        compiled = statement.compile(dialect=postgresql.dialect())
        return str(compiled), dict(compiled.params)

    uid = uuid.uuid4()
    forms = {
        "entity": select(User).where(User.id == uid),
        "count star": select(func.count()).select_from(User).where(User.role == "a"),
        "join of two unrelated": select(User, UserSession.sid)
        .outerjoin(UserSession, (UserSession.user_id == User.id) & (UserSession.sid == "s"))
        .where(User.id == uid),
    }
    for name, statement in forms.items():
        assert _after_listener(statement) is statement, name
        filtered = statement.options(*legacy_mirror._hide_mirrors()[0])
        assert rendered(filtered) == rendered(statement), name


def test_a_statement_that_asks_for_the_copies_still_gets_them() -> None:
    statement = select(bm.BidPackage)
    assert _after_listener(statement, execution_options={legacy_mirror.INCLUDE_MIRRORS: True}) is statement


def test_an_error_while_looking_keeps_all_filters(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*_args: Any) -> bool:
        raise RuntimeError("not understood")

    assert _added(select(UserSession)) == 0
    monkeypatch.setattr(statement_reach, "_is_harmless", broken)
    assert _added(select(UserSession)) == _all_filters()


def test_the_two_hooks_do_not_weaken_each_other() -> None:
    """Each asks about its own tables, and either order leaves both filters in place."""
    hooks = (cost_scope._scope_cost_items, legacy_mirror._do_orm_execute)
    with cost_scope.caller_scope(uuid.uuid4()):
        for order in (hooks, hooks[::-1]):
            for statement, cost_rule, copies in (
                (select(CostItem), True, None),
                (select(bm.BidSubmission), None, True),
                (select(CostItem.id, bm.BidSubmission.id), True, True),
                (select(User), False, False),
            ):
                state = _state(statement)
                for hook in order:
                    hook(state)
                about = {option.entity.class_ for option in state.statement._with_options}
                # ``None``: either answer is safe, the other hook's filter already makes it doubtful.
                assert cost_rule is None or (CostItem in about) is cost_rule
                assert copies is None or (bm.BidSubmission in about) is copies
