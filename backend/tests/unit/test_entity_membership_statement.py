# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The entity membership test sits in every project list, so its aliases are built once and shared."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select
from sqlalchemy.dialects import postgresql

from app.modules.legal_entities import access
from app.modules.projects.models import Project


def _sql(statement: object) -> str:
    return str(statement.compile(dialect=postgresql.dialect()))  # type: ignore[attr-defined]


def test_the_aliases_are_not_built_again(monkeypatch: pytest.MonkeyPatch) -> None:
    first = _sql(select(access.entity_membership_exists(Project.id, uuid.uuid4())))

    def built_again(*_args: object, **_kwargs: object) -> object:
        raise AssertionError("the table is copied for every request again")

    monkeypatch.setattr(access, "aliased", built_again)
    assert _sql(select(access.entity_membership_exists(Project.id, uuid.uuid4()))) == first


def test_each_caller_binds_their_own_id() -> None:
    callers = [uuid.uuid4(), uuid.uuid4()]
    bound = [
        set(access.entity_membership_exists(Project.id, u).compile(dialect=postgresql.dialect()).params.values())
        for u in callers
    ]
    assert callers[0] in bound[0]
    assert callers[1] not in bound[0]
    assert callers[1] in bound[1]
    assert callers[0] not in bound[1]


def test_two_tests_in_one_statement_stay_tied_to_their_own_project() -> None:
    user = uuid.uuid4()
    sql = _sql(
        select(Project.id).where(
            access.entity_membership_exists(Project.id, user),
            access.entity_membership_exists(Project.parent_project_id, user),
        )
    )
    assert ".id = oe_projects_project.id" in sql
    assert ".id = oe_projects_project.parent_project_id" in sql
    assert sql.count("EXISTS") == 2
