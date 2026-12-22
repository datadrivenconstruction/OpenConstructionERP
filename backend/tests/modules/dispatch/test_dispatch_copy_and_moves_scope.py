"""Dispatch: copying a day and listing booked moves leave out columns of projects the caller cannot open."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio

from app.modules.dispatch.permissions import register_dispatch_permissions
from app.modules.dispatch.router import router
from app.modules.dispatch.validators import register_dispatch_validation_rules
from app.modules.resources.models import Resource
from tests._pg import transactional_session
from tests.modules._lane_http import PACKS, http, make_app, make_project, make_user

pytestmark = pytest.mark.asyncio

B = "/v1/dispatch"


@pytest_asyncio.fixture
async def db() -> AsyncIterator:
    register_dispatch_permissions()
    register_dispatch_validation_rules()
    async with transactional_session() as s:
        yield s


async def test_copy_day_and_move_list_hide_a_foreign_project_column(db):
    owner = await make_user(db, "manager")
    stranger = await make_user(db, "manager")
    project = await make_project(db, owner, PACKS[0])
    w = Resource(code=f"W-{uuid.uuid4().hex[:6]}", name="Anna Mason", resource_type="person")
    db.add(w)
    await db.flush()
    today = datetime.now(UTC).date()
    day, later = today.isoformat(), (today + timedelta(days=3)).isoformat()
    async with http(make_app(router, B, db, owner.id, role="manager")) as mine:
        col = (
            await mine.post(f"{B}/locations", json={"name": "Site", "kind": "project", "project_id": str(project.id)})
        ).json()
        placed = await mine.post(
            f"{B}/placements",
            json={"day": day, "location_id": col["id"], "cards": [{"card_kind": "worker", "card_ref": str(w.id)}]},
        )
        assert placed.status_code == 201, placed.text
        booked = await mine.post(
            f"{B}/moves",
            json={"card_kind": "worker", "card_ref": str(w.id), "to_location_id": col["id"], "effective_date": later},
        )
        assert booked.status_code == 201, booked.text
        assert (await mine.get(f"{B}/moves")).json()["total"] == 1
        assert (await mine.post(f"{B}/copy-day", json={"from_day": day, "to_day": later})).json()["copied"] == 1
    async with http(make_app(router, B, db, stranger.id, role="manager")) as c:
        # A replace-copy by someone outside the project neither copies nor wipes its column.
        copied = await c.post(f"{B}/copy-day", json={"from_day": day, "to_day": later, "replace": True})
        assert copied.status_code == 200 and copied.json()["copied"] == 0
        moves = (await c.get(f"{B}/moves")).json()
        assert moves["items"] == [] and moves["total"] == 0
    async with http(make_app(router, B, db, owner.id, role="manager")) as mine:
        board = (await mine.get(f"{B}/board", params={"day": later})).json()
        assert len(board["placements"]) == 1
