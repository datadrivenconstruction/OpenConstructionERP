"""Forms: library, categories and submissions."""

from datetime import UTC, datetime, timedelta
from typing import Any

from kit import (
    Case,
    World,
    as_sent,
)

TABLES = ["oe_forms_submission", "oe_forms_template"]
ROOT = "/api/v1/forms/"
TEMPLATES = ROOT + "templates"
SUBMISSIONS = ROOT + "submissions?project_id={shared}"
CATEGORIES = ROOT + "categories"
START = datetime(2026, 1, 1, tzinfo=UTC)
FIELDS = '[{"key": "h", "type": "section", "label": "Kopf"}, {"key": "a", "type": "text"}, {"key": "b"}]'


async def seed(world: World) -> None:
    async def template(i: int, project: str | None, category: str, status: str, name: str) -> str:
        return await world.add(
            "oe_forms_template",
            project_id=world.projects[project] if project else None,
            name=name,
            description="Gerüst prüfen" if i == 1 else None,
            category=category,
            status=status,
            fields_data=FIELDS if i else "[]",
            tags='["tägl."]' if i else "[]",
            is_seed=i == 0,
            created_at=START + timedelta(minutes=i),
        )

    world.objects["library"] = await template(0, None, "safety", "published", "Alpha")
    world.objects["local"] = await template(1, "shared", "quality", "draft", "Beta")
    await template(2, None, "safety", "draft", "Gamma")
    world.objects["far"] = await template(3, "foreign", "custom", "published", "Delta")
    world.objects["shelved"] = await template(9, "mine", "custom", "archived", "Omega")
    for i, status in enumerate(["draft", "completed", "draft"]):
        submission = await world.add(
            "oe_forms_submission",
            project_id=world.projects["shared"],
            template_id=world.objects["library"] if i < 2 else world.objects["local"],
            submission_number=f"FS-{i:03}",
            template_name="Alpha" if i < 2 else "Beta",
            template_category="safety" if i < 2 else "quality",
            template_version=1,
            template_snapshot=FIELDS,
            answers_data='{"a": "Ja", "n": 3}' if i else "{}",
            status=status,
            completed_at="2026-01-02T10:00:00+00:00" if status == "completed" else None,
            title="Kontrolle" if i else None,
            created_at=START + timedelta(minutes=i),
        )
        world.objects[f"sub{i}"] = submission


#: Nothing here can be asked before there are rows to name.
EMPTY: list[Case] = []

CASES = [
    Case("the library", TEMPLATES, check=lambda body: [t["name"] for t in body] == ["Alpha", "Gamma"]),
    Case("with a project", TEMPLATES + "?project_id={shared}", check=lambda body: len(body) == 3),
    Case("one category", TEMPLATES + "?category=safety&status=draft", check=lambda body: len(body) == 1),
    Case(
        "a search",
        TEMPLATES + "?project_id={shared}&q=%20GER%C3%9CST%20",
        check=lambda body: [t["field_count"] for t in body] == [2],
    ),
    Case("a blank search", TEMPLATES + "?q=%20", check=lambda body: len(body) == 2),
    Case("a page", TEMPLATES + "?limit=1&offset=1", check=lambda body: len(body) == 1),
    Case("too large a page", TEMPLATES + "?limit=201", expect=422, by="python"),
    Case("a foreign project", TEMPLATES + "?project_id={foreign}", expect=404),
    Case("counts of the library", CATEGORIES, check=lambda body: body[0]["template_count"] == 2),
    Case("counts with a project", CATEGORIES + "?project_id={shared}", check=lambda body: len(body) == 6),
    Case("counts of a foreign project", CATEGORIES + "?project_id={foreign}", expect=404),
    Case("a template of a project", TEMPLATES + "/{local}", check=lambda body: len(body["fields"]) == 3),
    Case("a template of the library", TEMPLATES + "/{library}", who="stranger", check=lambda body: body["is_seed"]),
    Case("a template of a foreign project", TEMPLATES + "/{far}", expect=404),
    Case("an unknown template", TEMPLATES + "/{nothing}", expect=404, by="python"),
    Case("submissions, newest first", SUBMISSIONS, check=lambda body: body[0]["submission_number"] == "FS-002"),
    Case("completed ones", SUBMISSIONS + "&status=completed", check=lambda body: len(body) == 1),
    Case(
        "of a category and a template",
        SUBMISSIONS + "&category=safety&template_id={library}",
        check=lambda body: len(body) == 2,
    ),
    Case("a page of submissions", SUBMISSIONS + "&limit=1&offset=1", check=lambda body: len(body) == 1),
    Case("no submissions", ROOT + "submissions?project_id={own}", who="lead", check=lambda body: body == []),
    Case("one submission", ROOT + "submissions/{sub1}", check=lambda body: body["answers"]["a"] == "Ja"),
    Case("an unknown submission", ROOT + "submissions/{nothing}", expect=404, by="python"),
]


FORM, FILLED = "oe_forms_template", "oe_forms_submission"
NOTHING = "f0000000-0000-4000-8000-000000000999"
ONE, COPY = TEMPLATES + "/{}", TEMPLATES + "/{}/duplicate"
SENT = ROOT + "submissions/{}"
BODY = {SENT.format("{submission_id}"): {"title": "x"}}
BASE = {
    "POST " + COPY.format("{template_id}"): COPY.format("{local}"),
    "DELETE " + ONE.format("{template_id}"): ONE.format("{local}"),
    "PATCH " + SENT.format("{submission_id}"): SENT.format("{sub0}"),
    "DELETE " + SENT.format("{submission_id}"): SENT.format("{sub0}"),
}


def copy(name: str, template: str, expect: int = 201, **how: Any) -> Case:
    how.setdefault("leaves", {f"INSERT {FORM}": 1} if expect == 201 else {})
    return Case(name, COPY.format(template), method="POST", expect=expect, **how)


def drop(name: str, path: str, table: str, expect: int = 204, who: str = "manager", **how: Any) -> Case:
    how.setdefault("leaves", {f"DELETE {table}": 1} if expect == 204 else {})
    return Case(name, path, method="DELETE", expect=expect, who=who, **how)


def save(name: str, filled: str, body: dict, expect: int = 200, **how: Any) -> Case:
    how.setdefault("leaves", {f"UPDATE {FILLED}": 1} if expect == 200 else {})
    return Case(name, SENT.format(filled), method="PATCH", body=body, expect=expect, **how)


CASES += [
    copy("copy a template", "{local}"),
    copy("copy one of the library", "{library}"),
    copy("copy a foreign template", "{far}", 404),
    copy("an outsider copies", "{local}", 404, who="stranger"),
    copy("copy an unknown template", NOTHING, 404),
    copy("copied twice", "{local}", again=201, leaves={f"INSERT {FORM}": 2}),
    drop("delete a used template", ONE.format("{local}"), FORM, leaves={f"DELETE {FORM}": 1, f"UPDATE {FILLED}": 1}),
    drop("delete a foreign template", ONE.format("{far}"), FORM, 404),
    drop("an outsider deletes a template", ONE.format("{local}"), FORM, 404, who="stranger"),
    drop("delete an unknown template", ONE.format(NOTHING), FORM, 404),
    drop("a template deleted twice", ONE.format("{far}"), FORM, who="admin", again=404),
    save("save every field", "{sub0}", {"title": " T ", "location": "Ü", "answers": {"n": 4}, "metadata": {"a": 1}}),
    save("answers are merged", "{sub2}", {"answers": {"n": 9, "new": [1.5, None]}}),
    save("clear title and place", "{sub2}", {"title": None, "location": None}),
    save("null answers change nothing", "{sub2}", {"answers": None, "metadata": None}, leaves={}),
    save("save nothing", "{sub2}", {}, leaves={}),
    save("save the same", "{sub2}", {"title": "Kontrolle"}),
    save("save a completed one", "{sub1}", {"title": "x"}, 400),
    save("an outsider saves", "{sub0}", {"title": "x"}, 404, who="stranger"),
    save("save an unknown one", NOTHING, {"title": "x"}, 404),
    save("a title too long", "{sub0}", {"title": "x" * 301}, 422, by="python"),
    save("saved twice", "{sub0}", {"title": "x"}, again=200, leaves={f"UPDATE {FILLED}": 2}),
    drop("delete a submission", SENT.format("{sub0}"), FILLED),
    drop("an outsider deletes a submission", SENT.format("{sub0}"), FILLED, 404, who="stranger"),
    drop("delete an unknown submission", SENT.format(NOTHING), FILLED, 404),
    drop("a submission deleted twice", SENT.format("{sub2}"), FILLED, again=404),
]

# Writes: a new filled-in form.

SUBMISSIONS = "/api/v1/forms/submissions"
NEW = {"project_id": "{shared}", "template_id": "{library}"}
BODY |= {"POST /api/v1/forms/submissions": NEW}
STARTED = {"INSERT oe_forms_submission": 1}


def fill_in(name: str, body: dict[str, Any], expect: int = 201, leaves: dict | None = None, **how: Any) -> Case:
    leaves = STARTED if leaves is None else leaves
    return Case(name, SUBMISSIONS, method="POST", body=body, expect=expect, leaves=leaves, **how)


CASES += [
    fill_in("a form from the library", NEW, check=lambda b: b["status"] == "draft"),
    fill_in(
        "a form of the project with everything",
        {
            "project_id": "{shared}",
            "template_id": "{local}",
            "title": " Abnahme Ü ",
            "location": "Haus 2",
            "answers": {"b": 1, "a": [True, None, "ü"]},
            "metadata": {"z": "1"},
        },
    ),
    fill_in("a form of an archived template", {"project_id": "{mine}", "template_id": "{shelved}"}, 409, {}),
    fill_in("a form of another project's template", {**NEW, "template_id": "{far}"}, 404, {}),
    fill_in("a form of no template", {**NEW, "template_id": "00000000-0000-4000-8000-000000000000"}, 404, {}),
    fill_in("a form in a project of others", NEW, 404, {}, who="stranger"),
    fill_in("a form without a template", {"project_id": "{shared}"}, 422, {}, by="python"),
    fill_in("a form started twice", NEW, again=201, leaves={"INSERT oe_forms_submission": 2}),
]


# A create answers its objects as they were written, not in the order jsonb keeps.
CASES += [
    as_sent(CASES, "a form from the library", "answers", "metadata"),
]
