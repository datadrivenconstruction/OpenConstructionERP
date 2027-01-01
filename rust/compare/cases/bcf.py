"""BCF: topics with their comments, the OpenCDE user and projects."""

from datetime import UTC, datetime, timedelta
from typing import Any

from kit import Case, World

TABLES = ["oe_bcf_viewpoint", "oe_bcf_comment", "oe_bcf_topic"]
API = "/api/v1/bcf/"
ID = "7c2e0000-0000-4000-8012-{:012d}"
UNKNOWN = ID.format(999)
FULL, BARE, SEEN, FOREIGN, OWN, COMPANY, ARCHIVED, PICTURED = (ID.format(i) for i in range(1, 9))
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
    await topic(SEEN, 3, project="mine")
    await topic(PICTURED, 8, project="mine")
    await topic(FOREIGN, 4, project="foreign")
    for ident, at, name in ((OWN, 5, "own"), (COMPANY, 6, "company"), (ARCHIVED, 7, "archived")):
        await topic(ident, at, project=name)
    # The generated cases of the topic route read `{topic_id_<project>}`.
    plain = {"shared": BARE, "foreign": FOREIGN, "own": OWN, "company": COMPANY, "archived": ARCHIVED}
    world.objects.update({f"topic_id_{name}": ident for name, ident in plain.items()})

    comments = [
        (1, FULL, START + timedelta(hours=2), '{"reply_to_comment_guid": "{7C2E0000-0000-4000-8014-000000000002}"}'),
        (2, FULL, START + timedelta(hours=1), "{}"),
        (3, FULL, None, '{"reply_to_comment_guid": ""}'),
        (4, FOREIGN, START, "{}"),
        (5, BARE, START, "{}"),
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
    await world.spread("oe_bcf_comment", "comment_id", ID.format(105), topic_id="topic_id")
    await add(
        "oe_bcf_viewpoint",
        ID.format(201),
        2,
        guid=GUID.format(61),
        topic_id=PICTURED,
        vp_index=0,
        camera_type="",
        camera="{}",
        components="{}",
        lines="[]",
        clipping_planes="[]",
        element_stable_ids="[]",
        snapshot_key="bcf/snapshot.png",
        metadata="{}",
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


WRITTEN = {"UPDATE oe_bcf_topic": 1}
EVERY = {
    "title": "Neu gefasst",
    "description": "Δ second look",
    "topic_type": "Issue",
    "topic_status": "Closed",
    "priority": "Minor",
    "stage": "Build",
    "assigned_to": "ben@example.test",
    "labels": ["mep", "Ölleitung"],
    "reference_links": ["https://example.test/b"],
    "due_date": "2026-09-01T08:30:00+02:00",
}
CLEARED = dict.fromkeys(("description", "topic_type", "priority", "stage", "assigned_to", "due_date"))


def raised(name: str, body: dict, expect: int = 201, project: str = "shared", **how) -> Case:
    how.setdefault("leaves", {"INSERT oe_bcf_topic": 1} if expect == 201 else {})
    return Case(f"raise {name}", topics(project), method="POST", body=body, expect=expect, **how)


def changed(name: str, ident: str, body: dict, expect: int = 200, project: str = "shared", **how) -> Case:
    how.setdefault("leaves", WRITTEN if expect == 200 else {})
    return Case(f"change {name}", topics(project) + ident, method="PUT", body=body, expect=expect, **how)


def removed(name: str, ident: str, expect: int = 204, project: str = "shared", **how) -> Case:
    how.setdefault("leaves", {})
    return Case(f"remove {name}", topics(project) + ident, method="DELETE", expect=expect, **how)


WRITES = [
    raised("a bare topic", {"title": "Clash at axis 4"}),
    raised("every field", {**EVERY, "bim_model_id": UNKNOWN, "federation_context": {}}),
    raised("an empty status", {"title": "t", "topic_status": ""}),
    raised("a due date without a zone", {"title": "t", "due_date": "2026-09-01T08:30:00.25"}),
    raised("with federated references", {"title": "t", "federation_context": {"federation": "f1"}}, by="python",
           leaves={"INSERT oe_bcf_topic": 1}),
    raised("without a title", {"description": "d"}, 422, by="python"),
    raised("a title too long", {"title": "x" * 501}, 422, by="python"),
    raised("labels as null", {"title": "t", "labels": None}, 422, by="python"),
    raised("as viewer", {"title": "t"}, 403, who="viewer"),
    raised("from outside", {"title": "t"}, 404, who="stranger"),
    changed("every field", FULL, EVERY),
    changed("cleared fields", FULL, CLEARED),
    changed("nothing", FULL, {}),
    changed("one title", BARE, {"title": "Renamed"}),
    changed("by guid", GUID.format(1), {"priority": "Low"}),
    changed("a title cleared", FULL, {"title": None}, 422, by="python"),
    changed("an empty status", FULL, {"topic_status": ""}, 422, by="python"),
    changed("a topic with a viewpoint", SEEN, {"title": "x"}, project="mine", by="python", leaves=WRITTEN),
    changed("a topic of another project", FOREIGN, {"title": "x"}, 404, by="python"),
    changed("unknown", UNKNOWN, {"title": "x"}, 404, by="python"),
    changed("as viewer", FULL, {"title": "x"}, 403, who="viewer"),
    changed("from outside", FULL, {"title": "x"}, 404, who="stranger"),
    removed("a topic with comments", FULL, who="manager",
            leaves={"DELETE oe_bcf_topic": 1, "DELETE oe_bcf_comment": 3}),
    removed("a topic with a viewpoint", SEEN, project="mine", who="admin",
            leaves={"DELETE oe_bcf_topic": 1, "DELETE oe_bcf_viewpoint": 1}),
    removed("a topic with a snapshot", PICTURED, project="mine", who="admin", by="python",
            leaves={"DELETE oe_bcf_topic": 1, "DELETE oe_bcf_viewpoint": 1}),
    removed("a topic of another project", FOREIGN, 404, who="manager", by="python"),
    removed("as viewer", FULL, 403, who="viewer"),
    removed("from outside", FULL, 404, who="stranger"),
]

CASES = [
    Case("topics with a viewpoint, left to python", topics("mine"), by="python"),
    Case("topics of a team", topics("shared")),
    Case("topics first of the rest", topics("shared") + "?offset=1&limit=1"),
    Case("topics past the end", topics("shared") + "?offset=9"),
    Case("topics empty", topics("own"), who="lead"),
    Case("topics viewer", topics("shared"), who="viewer"),
    Case("topics stranger", topics("shared"), who="stranger", expect=404),
    Case("topics field worker", topics("shared"), who="field_worker", expect=403),
    Case("topics bad limit", topics("shared") + "?limit=0", expect=422, by="python"),
    Case("topic full", topics("shared") + FULL),
    Case("topic bare", topics("shared") + BARE),
    Case("topic with a viewpoint", topics("mine") + SEEN, by="python"),
    Case("topic of another project", topics("shared") + FOREIGN, expect=404, by="python"),
    Case("topic by guid", topics("shared") + GUID.format(1), by="python"),
    Case("cde user", API + "3.0/current-user"),
    Case("cde user manager", API + "3.0/current-user", who="manager"),
    Case("cde projects owner", API + "3.0/projects"),
    Case("cde projects admin", API + "3.0/projects", who="admin"),
    Case("cde projects none", API + "3.0/projects", who="stranger"),
    *WRITES,
]
EMPTY = [Case("no topics", API + "projects/{shared}/topics/", check=lambda body: body == [])]
LARGE = [API + "projects/{shared}/topics/"]

# ── Comments ──

SAID = "projects/{project_id}/topics/{topic_id}/comments/"
ONE_SAID = SAID + "{comment_id}"
AT = API + "projects/{shared}/topics/" + FULL + "/comments/"
FIRST, SECOND = ID.format(101), ID.format(102)
THEIRS = ID.format(104)
BASE = {
    "POST " + API + SAID: AT,
    "PUT " + API + ONE_SAID: AT + FIRST,
    "DELETE " + API + ONE_SAID: AT + SECOND,
}
BODY = {
    "POST " + API + SAID: {"comment": "seen"},
    "PUT " + API + ONE_SAID: {"comment": "seen again"},
}
ADDED = {"INSERT oe_bcf_comment": 1, "UPDATE oe_bcf_topic": 1}


def say(name: str, body: Any, expect: int = 201, path: str = AT, **how: Any) -> Case:
    how.setdefault("leaves", ADDED if expect == 201 else {})
    return Case(name, path, method="POST", body=body, expect=expect, **how)


def reword(name: str, body: Any, expect: int = 200, path: str = AT + FIRST, **how: Any) -> Case:
    how.setdefault("leaves", {"UPDATE oe_bcf_comment": 1} if expect == 200 else {})
    return Case(name, path, method="PUT", body=body, expect=expect, **how)


def unsay(name: str, expect: int = 204, path: str = AT + SECOND, who: str = "manager", **how: Any) -> Case:
    how.setdefault("leaves", {"DELETE oe_bcf_comment": 1} if expect == 204 else {})
    return Case(name, path, method="DELETE", expect=expect, who=who, **how)


SEEN_AT = topics("mine") + SEEN + "/comments/"
BY_GUID = topics("shared") + GUID.format(1) + "/comments/"

CASES += [
    say("a comment", {"comment": "  Ü \n zweite Zeile "}),
    say("a comment on a viewpoint", {"comment": "a", "viewpoint_guid": GUID.format(60)}, path=SEEN_AT),
    say("a comment with an empty viewpoint", {"comment": "a", "viewpoint_guid": ""}),
    say("a comment by the guid of the topic", {"comment": "a", "viewpoint_guid": None}, path=BY_GUID),
    say("a comment on an unknown viewpoint", {"comment": "a", "viewpoint_guid": UNKNOWN}, 404, by="python"),
    say("an empty comment", {"comment": ""}, 422, by="python"),
    say("no comment", {}, 422, by="python"),
    say("a comment on an unknown topic", {"comment": "a"}, 404, topics("shared") + UNKNOWN + "/comments/", by="python"),
    say("a comment by a viewer", {"comment": "a"}, 403, who="viewer"),
    say("a comment from outside", {"comment": "a"}, 404, who="stranger"),
    reword("a comment rewritten", {"comment": "neu"}),
    reword("a comment rewritten as it is", {"comment": "comment 1 über"}),
    reword("a comment of another topic", {"comment": "neu"}, 404, AT + THEIRS, by="python"),
    reword("a comment rewritten by a viewer", {"comment": "neu"}, 403, who="viewer"),
    reword("a comment rewritten from outside", {"comment": "neu"}, 404, who="stranger"),
    unsay("a comment removed"),
    unsay("a comment of another topic removed", 404, AT + THEIRS),
    unsay("an unknown comment removed", 404, AT + UNKNOWN),
    unsay("a comment removed by a viewer", 403, who="viewer"),
    unsay("a comment removed from outside", 404, who="stranger"),
]
