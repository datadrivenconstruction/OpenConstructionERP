"""OpenCDE: the signed-in user, and the BCF projects, topics, comments and viewpoints."""

import json
from datetime import UTC, datetime, timedelta

from kit import Case, World

TABLES = ["oe_collaboration_comment", "oe_collaboration_viewpoint"]
ROOT = "/api/v1/opencde-api/"
ME = ROOT + "foundation/1.1/current-user/"
PROJECT = ROOT + "bcf/3.0/projects/{}"
TOPICS = PROJECT + "/topics/"
TOPIC = TOPICS + "{}"
REMARKS = TOPIC + "/comments/"
VIEWS = TOPIC + "/viewpoints/"
PROJECTS = ROOT + "bcf/3.0/projects/"
START = datetime(2026, 4, 2, 8, 0, 0, 230000, tzinfo=UTC)
ID = "bcf00000-0000-4000-8000-{:012d}"
UNKNOWN = ID.format(999)


async def seed(world: World) -> None:
    ann, ben = world.people["ann"], world.people["ben"]

    async def comment(number: int, project: str, **more) -> None:  # noqa: ANN003
        values = {
            "entity_type": "bcf_topic",
            "entity_id": world.projects[project],
            "author_id": ann,
            "text": f"Stütze «{number}»\n",
            "comment_type": "comment",
            "parent_comment_id": None,
            "is_deleted": False,
            "metadata": json.dumps({}),
            "created_at": START + timedelta(hours=number),
            **more,
        }
        await world.add("oe_collaboration_comment", id=ID.format(number), **values)

    # The project cases read the topic of each project by this name.
    for number, project in enumerate(("shared", "own", "company", "foreign", "archived"), 1):
        world.objects[f"topic_guid_{project}"] = ID.format(number)
        await comment(number, project)
    full = {
        "bcf_topic_type": "Issue",
        "bcf_topic_status": "Closed",
        "bcf_priority": "High",
        "bcf_assigned_to": "ben@example.com",
        "bcf_labels": ["Ö", "b"],
        "bcf_description": "Zeile",
        "bcf_modified_author": ben,
    }
    await comment(11, "shared", metadata=json.dumps(full), author_id=ben)
    await comment(12, "shared", is_deleted=True)
    reply = {"parent_comment_id": ID.format(1)}
    await comment(22, "shared", metadata=json.dumps({"bcf_viewpoint_guid": "v-1"}), **reply)
    await comment(21, "shared", author_id=ben, **reply)
    await comment(23, "shared", is_deleted=True, **reply)
    await views(world)


VIEW = "bcf10000-0000-4000-8000-{:012d}"
ORTHO = {
    "camera_view_point": {"x": 1, "y": -2.5, "z": 0.1},
    "camera_direction": {"x": 0.0, "y": 0.0, "z": -1.0},
    "view_to_world_scale": 25,
    "unknown": "left out",
}


async def views(world: World) -> None:
    """Three viewpoints of the first topic and one of the topic of a foreign project."""
    rows = (
        (2, 1, {"perspective_camera": {}, "orthogonal_camera": None}),
        (1, 1, {"orthogonal_camera": ORTHO}),
        (3, 1, {}),
        (4, 4, {"orthogonal_camera": ORTHO}),
    )
    for number, topic, data in rows:
        await world.add(
            "oe_collaboration_viewpoint", id=VIEW.format(number), entity_type="bcf_topic", entity_id=ID.format(topic),
            viewpoint_type="camera", data=json.dumps(data), created_by=world.people["ann"], metadata="{}",
            created_at=START + timedelta(minutes=number),
        )  # fmt: skip


def shown(body: list) -> bool:
    return [item["guid"] for item in body] == [VIEW.format(n) for n in (1, 2, 3)]


def ids(*numbers: int):  # noqa: ANN201
    return lambda body: [item["guid"] for item in body] == [ID.format(n) for n in numbers]


EMPTY = [Case("no topics", TOPICS.format("{shared}"), check=lambda body: body == [])]
CASES = [
    Case("oneself", ME, check=lambda body: body["email"].startswith("ann-")),
    Case("oneself as another", ME, who="viewer", check=lambda body: body["email"].startswith("viewer-")),
    Case("one project", PROJECT.format("{shared}")),
    Case("a foreign project", PROJECT.format("{foreign}"), who="stranger", expect=404),
    Case("topics newest first", TOPICS.format("{shared}"), check=ids(11, 1)),
    Case("topics of a project without any", TOPICS.format("{mine}"), check=ids()),
    Case("topics of a foreign project", TOPICS.format("{foreign}"), who="stranger", expect=404),
    Case("one topic", TOPIC.format("{shared}", ID.format(1))),
    Case("a topic with every field", TOPIC.format("{shared}", ID.format(11))),
    Case("a reply read as a topic", TOPIC.format("{shared}", ID.format(21))),
    Case("a deleted topic", TOPIC.format("{shared}", ID.format(12)), expect=404, by="python"),
    Case("a topic of another project", TOPIC.format("{shared}", ID.format(2)), expect=404, by="python"),
    Case("unknown topic", TOPIC.format("{shared}", UNKNOWN), expect=404, by="python"),
    Case("topic id that is none", TOPIC.format("{shared}", "nothing"), expect=0, by="python"),
    Case("comments oldest first", REMARKS.format("{shared}", ID.format(1)), check=ids(21, 22)),
    Case("no comments", REMARKS.format("{shared}", ID.format(11)), check=ids()),
    Case("comments of a deleted topic", REMARKS.format("{shared}", ID.format(12)), check=ids()),
    Case("comments of an unknown topic", REMARKS.format("{shared}", UNKNOWN), expect=404, by="python"),
    Case("projects", PROJECTS),
    Case("projects of an admin", PROJECTS, who="admin"),
    Case("projects of a stranger", PROJECTS, who="stranger"),
    Case("projects without a token", PROJECTS, who=None, expect=401),
    Case("viewpoints in order", VIEWS.format("{shared}", ID.format(1)), check=shown),
    Case("no viewpoints", VIEWS.format("{shared}", ID.format(11)), check=lambda body: body == []),
    Case("viewpoints of a foreign project", VIEWS.format("{foreign}", ID.format(4)), who="stranger", expect=404),
    Case("viewpoints, topic of another project", VIEWS.format("{shared}", ID.format(4)), expect=404, by="python"),
    Case("viewpoints of an unknown topic", VIEWS.format("{shared}", UNKNOWN), expect=404, by="python"),
]


ADDED = {"INSERT oe_collaboration_comment": 1}
EDITED = {"UPDATE oe_collaboration_comment": 1}
SHARED_TOPICS = TOPICS.format("{shared}")


def write(name: str, method: str, path: str, body: dict, expect: int, **how: object) -> Case:
    good = ADDED if method == "POST" else EDITED
    how.setdefault("leaves", good if expect < 300 else {})
    return Case(name, path, method=method, body=body, expect=expect, **how)


WRITES = [
    write("a topic with a title only", "POST", SHARED_TOPICS, {"title": " Riss "}, 201),
    write(
        "a topic with every field",
        "POST",
        SHARED_TOPICS,
        {
            "title": "t",
            "description": "d",
            "topic_type": "Issue",
            "topic_status": "",
            "priority": "Low",
            "assigned_to": "ü@example.com",
            "labels": ["a", "a"],
        },
        201,
    ),
    write("a topic without a title", "POST", SHARED_TOPICS, {}, 422, by="python"),
    write("a topic by a viewer", "POST", SHARED_TOPICS, {"title": "t"}, 403, who="viewer"),
    write("a topic in somebody else's project", "POST", SHARED_TOPICS, {"title": "t"}, 404, who="stranger"),
    write(
        "an edited topic",
        "PUT",
        TOPIC.format("{shared}", ID.format(11)),
        {"title": "neu", "labels": [], "description": "d", "priority": None},
        200,
    ),
    write("an edit with no field", "PUT", TOPIC.format("{shared}", ID.format(1)), {}, 200),
    write("the same edit twice", "PUT", TOPIC.format("{shared}", ID.format(11)), {"title": "neu"}, 200, again=200),
    write("an edit of a deleted topic", "PUT", TOPIC.format("{shared}", ID.format(12)), {}, 404),
    write("an edit of an unknown topic", "PUT", TOPIC.format("{shared}", UNKNOWN), {}, 404),
    write("an edit by a viewer", "PUT", TOPIC.format("{shared}", ID.format(1)), {}, 403, who="viewer"),
    write("a comment", "POST", REMARKS.format("{shared}", ID.format(1)), {"comment": "ok"}, 201),
    write(
        "a comment on a viewpoint",
        "POST",
        REMARKS.format("{shared}", ID.format(1)),
        {"comment": "ok", "viewpoint_guid": "v-9"},
        201,
    ),
    write("a comment on a deleted topic", "POST", REMARKS.format("{shared}", ID.format(12)), {"comment": "ok"}, 201),
    write(
        "a comment on a topic of another project",
        "POST",
        REMARKS.format("{shared}", ID.format(2)),
        {"comment": "ok"},
        404,
    ),
    write("an empty comment", "POST", REMARKS.format("{shared}", ID.format(1)), {"comment": ""}, 422, by="python"),
    write(
        "a comment by a viewer", "POST", REMARKS.format("{shared}", ID.format(1)), {"comment": "x"}, 403, who="viewer"
    ),
]
CASES += WRITES

SEEN = VIEWS.format("{shared}", ID.format(1))
SHOT = {"INSERT oe_collaboration_viewpoint": 1}
CASES += [
    write("a viewpoint", "POST", SEEN, {"orthogonal_camera": ORTHO}, 201, leaves=SHOT),
    write("a viewpoint without a camera", "POST", SEEN, {"perspective_camera": None}, 201, leaves=SHOT),
    write("a viewpoint of an unknown topic", "POST", VIEWS.format("{shared}", UNKNOWN), {}, 404),
    write("a viewpoint by a viewer", "POST", SEEN, {}, 403, who="viewer"),
]
