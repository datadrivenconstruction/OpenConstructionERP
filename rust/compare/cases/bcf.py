"""BCF: topics with their comments, the OpenCDE projects and the comments of one topic."""

from datetime import UTC, datetime, timedelta
from typing import Any

from kit import Case, World

TABLES = ["oe_bcf_viewpoint", "oe_bcf_comment", "oe_bcf_topic"]
API = "/api/v1/bcf/"
ID = "7c2e0000-0000-4000-8012-{:012d}"
UNKNOWN = ID.format(999)
FULL, BARE, SEEN, FOREIGN = (ID.format(i) for i in range(1, 5))
GUID = "7c2e0000-0000-4000-8013-{:012d}"
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)


async def seed(world: World) -> None:
    async def add(table: str, ident: str, at: int, **values: Any) -> None:
        moment = START + timedelta(minutes=at, microseconds=at * 7)
        await world.add(table, id=ident, created_at=moment, updated_at=START, **values)

    async def topic(ident: str, at: int, project: str = "shared", **values: Any) -> None:
        row = {
            "guid": GUID.format(at),
            "project_id": world.projects[project],
            "title": f"topic {at}",
            "topic_status": "Open",
            "labels": "[]",
            "reference_links": "[]",
            "metadata": "{}",
        }
        await add("oe_bcf_topic", ident, at, **{**row, **values})

    await topic(
        FULL,
        1,
        bim_model_id=UNKNOWN,
        description="Δ clash at the riser\nsecond line",
        topic_type="Clash",
        priority="Major",
        stage="Design",
        topic_index=7,
        assigned_to="ann@example.test",
        due_date=START + timedelta(days=3),
        labels='["mep", "level 2"]',
        reference_links='["https://example.test/a"]',
        creation_author="ann",
        creation_date=START,
        modified_author="ben",
        modified_date=START + timedelta(hours=1, microseconds=5),
        metadata='{"federation_context": {"federation": "f1", "models": [{"id": "m1", "version": 2}]}}',
    )
    await topic(BARE, 2, metadata='{"federation_context": "none"}')
    await topic(SEEN, 3)
    await topic(FOREIGN, 4, project="foreign")

    comments = [
        (1, FULL, START + timedelta(hours=2), '{"reply_to_comment_guid": "{7C2E0000-0000-4000-8014-000000000002}"}'),
        (2, FULL, START + timedelta(hours=1), "{}"),
        (3, FULL, None, '{"reply_to_comment_guid": ""}'),
        (4, FOREIGN, START, "{}"),
    ]
    for n, parent, date, metadata in comments:
        await add(
            "oe_bcf_comment",
            ID.format(100 + n),
            n,
            guid=f"7c2e0000-0000-4000-8014-{n:012d}",
            topic_id=parent,
            comment_text=f"comment {n} über",
            author="ann" if n % 2 else None,
            date=date,
            viewpoint_guid=GUID.format(50) if n == 1 else None,
            metadata=metadata,
        )
    await add(
        "oe_bcf_viewpoint",
        ID.format(200),
        1,
        guid=GUID.format(60),
        topic_id=SEEN,
        vp_index=0,
        camera_type="",
        camera="{}",
        components="{}",
        lines="[]",
        clipping_planes="[]",
        element_stable_ids="[]",
        metadata="{}",
    )


def topics(project: str) -> str:
    return f"{API}projects/{{{project}}}/topics/"


def cde(project: str, tail: str = "") -> str:
    return f"{API}3.0/projects/{{{project}}}{tail}"


def said(project: str, guid: str) -> str:
    return cde(project, f"/topics/{guid}/comments")


CASES = [
    Case("topics with a viewpoint, left to python", topics("shared"), by="python"),
    Case("topics page without the viewpoint", topics("shared") + "?offset=1"),
    Case("topics first of the rest", topics("shared") + "?offset=2&limit=1"),
    Case("topics past the end", topics("shared") + "?offset=9"),
    Case("topics empty", topics("mine")),
    Case("topics viewer", topics("mine"), who="viewer"),
    Case("topics stranger", topics("shared"), who="stranger", expect=404),
    Case("topics field worker", topics("shared"), who="field_worker", expect=403),
    Case("topics bad limit", topics("shared") + "?limit=0", expect=422, by="python"),
    Case("topic full", topics("shared") + FULL),
    Case("topic bare", topics("shared") + BARE),
    Case("topic with a viewpoint", topics("shared") + SEEN, by="python"),
    Case("topic of another project", topics("shared") + FOREIGN, expect=404, by="python"),
    Case("topic by guid", topics("shared") + GUID.format(1), by="python"),
    Case("cde user", API + "3.0/current-user"),
    Case("cde user manager", API + "3.0/current-user", who="manager"),
    Case("cde projects owner", API + "3.0/projects"),
    Case("cde projects admin", API + "3.0/projects", who="admin"),
    Case("cde projects none", API + "3.0/projects", who="stranger"),
    Case("cde project", cde("mine")),
    Case("cde project admin", cde("shared"), who="admin"),
    Case("cde project of another", cde("shared"), expect=403),
    Case("cde project unknown", f"{API}3.0/projects/{UNKNOWN}", expect=404),
    Case("cde extensions", cde("mine", "/extensions")),
    Case("cde extensions of another", cde("shared", "/extensions"), expect=403),
    Case("cde comments", said("shared", GUID.format(1)), who="admin"),
    Case("cde comments none", said("shared", GUID.format(2)), who="admin"),
    Case("cde comments unknown topic", said("shared", GUID.format(99)), who="admin", expect=404),
    Case("cde comments of another", said("shared", GUID.format(1)), expect=403),
]
EMPTY = [Case("no topics", API + "projects/{shared}/topics/", check=lambda body: body == [])]
LARGE = [API + "projects/{mine}/topics/"]
