# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The two rules added to every ORM read are reused, and still say the same thing.

Every ORM ``SELECT`` gets the cost item rule and the tender mirror rule. They
are built once and passed as lambdas, so these tests compare the SQL and the
bound values with the same rules written out as plain expressions, and run
different readers through one statement cache: a reader must never get the
statement of another one with the wrong id in it.
"""

from __future__ import annotations

import re
import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import func, select, union_all
from sqlalchemy.dialects.postgresql import asyncpg
from sqlalchemy.orm import aliased, with_loader_criteria

from app.core import cost_scope
from app.modules.bid_management import legacy_mirror
from app.modules.bid_management import models as bm
from app.modules.costs.models import CostCatalog, CostItem
from app.modules.projects.models import Project
from app.modules.users.models import User  # noqa: F401 - the rule reads it

_DIALECT = asyncpg.dialect()
_ALICE, _BOB = uuid.uuid4(), uuid.uuid4()


def _run(listener: Any, statement: Any, **options: Any) -> Any:
    state = SimpleNamespace(is_select=True, statement=statement, execution_options=options)
    listener(state)
    return state.statement


def _sent(statement: Any, cache: dict[Any, Any]) -> tuple[str, bool]:
    """What a connection sharing *cache* would send, values in place, and whether the cache answered.

    Values in place, because the lambda form binds the reader once where the
    plain expression binds the same id twice.
    """
    compiled, extracted, hit = statement._compile_w_cache(_DIALECT, compiled_cache=cache, column_keys=[])
    params = compiled.construct_params(extracted_parameters=extracted)
    names = compiled.positiontup or []
    sql = re.sub(r"\$(\d+)", lambda m: repr(params[names[int(m.group(1)) - 1]]), compiled.string)
    return sql, hit.name == "CACHE_HIT"


def _cost_shapes() -> dict[str, Any]:
    alias = aliased(CostItem)
    return {
        "entity": select(CostItem),
        "column": select(CostItem.code).where(CostItem.unit == "m2"),
        "alias": select(alias).where(alias.unit == "m2"),
        "self join": select(CostItem.id).join(alias, alias.code == CostItem.code),
        "outer join": select(CostCatalog.id).outerjoin(CostItem, CostItem.catalog_id == CostCatalog.id),
        "subquery": select(func.count()).select_from(select(CostItem.id).subquery()),
        "in": select(CostCatalog.id).where(CostCatalog.id.in_(select(CostItem.catalog_id))),
        "union": union_all(select(CostItem.id), select(alias.id)),
        "other table": select(Project),
    }


@pytest.mark.parametrize("shape", list(_cost_shapes()))
@pytest.mark.parametrize("reader", [None, _ALICE])
def test_cost_rule_sends_the_same_statement_as_the_plain_expression(shape: str, reader: uuid.UUID | None) -> None:
    plain = with_loader_criteria(
        CostItem, cost_scope.visible_cost_items(reader), include_aliases=True, propagate_to_loaders=True
    )
    with cost_scope.caller_scope(reader):
        actual = _run(cost_scope._scope_cost_items, _cost_shapes()[shape])
    assert _sent(actual, {})[0] == _sent(_cost_shapes()[shape].options(plain), {})[0]


def test_readers_sharing_a_statement_cache_keep_their_own_id() -> None:
    cache: dict[Any, Any] = {}
    seen = []
    for reader in (_ALICE, _BOB, None, _ALICE, uuid.uuid4()):
        with cost_scope.caller_scope(reader):
            sql, hit = _sent(_run(cost_scope._scope_cost_items, select(CostItem)), cache)
        assert set(re.findall(r"UUID\('([^']+)'\)", sql)) == ({str(reader)} if reader else set())
        assert ("oe_users_user" in sql) is (reader is not None)
        seen.append(hit)
    assert seen == [False, True, False, True, True]


def test_system_work_is_not_scoped() -> None:
    statement = select(CostItem)
    with cost_scope.system_scope():
        assert _run(cost_scope._scope_cost_items, statement) is statement


def _plain_mirror_rules() -> list[Any]:
    pkg_t = bm.BidPackage.__table__.alias("oe_mirror_pkg")
    inv_t = bm.BidInvitation.__table__.alias("oe_mirror_inv")
    packages = select(pkg_t.c.id).where(pkg_t.c.legacy_source.is_not(None)).correlate(None)
    invitations = select(inv_t.c.id).where(inv_t.c.package_id.in_(packages)).correlate(None)
    children = (
        bm.BidPackageLineItem,
        bm.BidInvitation,
        bm.Bidder,
        bm.BidQA,
        bm.BidComparison,
        bm.BidAward,
        bm.BidRejection,
    )
    return [
        with_loader_criteria(bm.BidPackage, bm.BidPackage.legacy_source.is_(None)),
        *(with_loader_criteria(cls, cls.package_id.not_in(packages)) for cls in children),
        with_loader_criteria(bm.BidSubmission, bm.BidSubmission.invitation_id.not_in(invitations)),
    ]


def _mirror_shapes() -> list[Any]:
    classes = (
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
    joined = select(bm.BidInvitation.id).join(bm.BidPackage, bm.BidPackage.id == bm.BidInvitation.package_id)
    counted = select(func.count()).select_from(select(bm.BidInvitation.id).subquery())
    return [*(select(cls) for cls in classes), joined, counted, select(Project)]


def test_mirror_rule_sends_the_same_statement_as_the_plain_expressions() -> None:
    cache: dict[Any, Any] = {}
    for _ in range(2):  # the second round is answered by the shared cache
        for statement in _mirror_shapes():
            actual = _run(legacy_mirror._do_orm_execute, statement)
            expected = statement.options(*_plain_mirror_rules())
            assert _sent(actual, cache)[0] == _sent(expected, {})[0]


def test_a_statement_that_carries_the_rules_is_not_given_them_twice() -> None:
    with cost_scope.caller_scope(_ALICE):
        once = _run(cost_scope._scope_cost_items, _run(legacy_mirror._do_orm_execute, select(Project)))
        assert len(once._with_options) == 10
        assert _run(cost_scope._scope_cost_items, _run(legacy_mirror._do_orm_execute, once)) is once
    # Another reader is another rule, so both apply.
    with cost_scope.caller_scope(_BOB):
        assert len(_run(cost_scope._scope_cost_items, once)._with_options) == 11


def test_a_query_that_asks_for_mirrors_is_left_alone() -> None:
    statement = select(bm.BidPackage)
    assert _run(legacy_mirror._do_orm_execute, statement, **{legacy_mirror.INCLUDE_MIRRORS: True}) is statement
