"""Uploads in parts: how far a session has come."""

import json
from datetime import UTC, datetime, timedelta

from kit import Case, World

TABLES = ["oe_resumable_uploads_session"]
SESSION = "/api/v1/resumable-uploads/sessions/{}/"
ID = "7c2e0000-0000-4000-8031-0000000000{:02}"
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)
#: Number, project, state, parts that came, further columns.
SESSIONS = (
    (1, "shared", "complete", [2, 0, 1], {"sha256": "ab" * 32, "document_id": ID.format(90), "created_by": "ann"}),
    (2, "shared", "aborted", [3, 1], {"filename": 'Süd "neu".ifc'}),
    (3, "shared", "expired", [], {}),
    (4, "shared", "in_progress", [0], {}),
    (5, "shared", "assembling", [0, 1, 2, 3], {}),
    (6, "foreign", "complete", [0], {}),
    (7, "mine", "complete", [0], {}),
)


async def seed(world: World) -> None:
    for number, project, state, parts, more in SESSIONS:
        values = {
            "filename": "model.ifc",
            "category": "bim",
            "total_size": 2_000_000_000,
            "chunk_size": 8_388_608,
            "total_chunks": 4,
            "created_by": "",
            "created_at": START + timedelta(microseconds=1200 if number == 2 else 0),
            "expires_at": START + timedelta(days=1, microseconds=number % 2),
            **more,
        }
        await world.add(
            "oe_resumable_uploads_session",
            id=ID.format(number),
            project_id=world.projects[project],
            status=state,
            received_chunks=json.dumps(parts),
            **values,
        )


def one(name: str, number: int, **how: object) -> Case:
    return Case(name, SESSION.format(ID.format(number)), **how)


EMPTY = [one("no session yet", 1, expect=404, by="python")]
CASES = [
    one(
        "a finished upload",
        1,
        check=lambda body: body["received_chunks"] == [0, 1, 2] and body["missing_chunks"] == [3],
    ),
    one("an upload given up", 2, check=lambda body: body["missing_chunks"] == [0, 2]),
    one("an upload that ran out", 3, check=lambda body: body["missing_chunks"] == [0, 1, 2, 3]),
    one("an upload under way", 4, by="python"),
    one("an upload being put together", 5, by="python"),
    one("an upload of somebody else on the team", 1, who="viewer"),
    one("an upload to a foreign project", 6, who="stranger", expect=404),
    one("an upload to a project of one person", 7, who="stranger", expect=404),
    one("no such upload", 99, expect=404, by="python"),
    Case("an upload without an id", SESSION.format("x"), expect=400, by="python"),
]
