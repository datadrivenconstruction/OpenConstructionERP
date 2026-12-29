"""PG: a bill with damaged column definitions opens, and an unknown bill is a 404.

Gated by ``OE_TEST_DB=pg`` (see conftest).
"""

from __future__ import annotations

import uuid

import pytest
from fastapi import HTTPException

from app.modules.boq.router import list_custom_columns, list_markups
from app.modules.boq.service import BOQService
from tests.pg.tender_award_fixtures import _bill, _project

ADMIN = {"role": "admin"}


@pytest.mark.parametrize(
    ("stored", "expected"),
    [
        ({"supplier": 1}, []),
        ("broken", []),
        (None, []),
        ([{"name": "supplier"}, "broken", None], [{"name": "supplier"}]),
    ],
)
async def test_damaged_custom_columns_read_as_the_ones_that_are_left(pg_session, stored, expected) -> None:
    project = await _project(pg_session)
    boq, _rows = await _bill(pg_session, project, [])
    boq.metadata_ = {"custom_columns": stored}
    await pg_session.flush()
    answer = await list_custom_columns(boq.id, str(project.owner_id), ADMIN, pg_session, BOQService(pg_session))
    assert answer == expected


async def test_markups_of_an_unknown_bill_are_a_404(pg_session) -> None:
    project = await _project(pg_session)
    boq, _rows = await _bill(pg_session, project, [])
    service = BOQService(pg_session)
    known = await list_markups(boq.id, str(project.owner_id), ADMIN, pg_session, service)
    assert known.markups == []
    with pytest.raises(HTTPException) as exc:
        await list_markups(uuid.uuid4(), str(project.owner_id), ADMIN, pg_session, service)
    assert exc.value.status_code == 404


async def test_the_detail_answer_names_the_author_and_the_main_estimate(pg_session) -> None:
    project = await _project(pg_session)
    main, _rows = await _bill(pg_session, project, [])
    variant, _rows = await _bill(pg_session, project, [])
    variant.created_by, variant.branch_of_id = project.owner_id, main.id
    await pg_session.flush()
    answer = await BOQService(pg_session).get_boq_with_positions(variant.id)
    assert (answer.created_by, answer.branch_of_id) == (project.owner_id, main.id)
