"""Notices to contractors, their remarks and figures, and the records they are drafted from."""

from datetime import UTC, date, datetime, timedelta
from typing import Any

from kit import Case, World

TABLES = [
    "oe_site_notices_remark",
    "oe_site_notices_notice",
    # Of a module that is not compared, for the candidates.
    "oe_site_supervision_entry",
    "oe_site_supervision_visit",
]
ROOT = "/api/v1/site-notices/"
NOBODY = "00000000-0000-4000-8000-000000000000"
QUERY = {ROOT + "candidates": "&source_type=ncr"}
LARGE = [ROOT, ROOT + "stats"]


def at(day: int, minute: int = 0) -> datetime:
    return datetime(2026, 4, day, 7, minute, 0, 25 if day % 2 else 0, tzinfo=UTC)


async def seed(world: World) -> None:
    shared, mine, foreign = (world.projects[name] for name in ("shared", "mine", "foreign"))
    ann = world.people["ann"]

    async def notice(project: str, day: int, status: str, minute: int = 0, **values: Any) -> str:
        made = at(day) + timedelta(minutes=minute)
        fields = {"kind": "defect_notice", "subject": f"Mangel {day}", "recipient_name": "Bau GmbH", **values}
        return await world.add(
            "oe_site_notices_notice", project_id=project, status=status, created_at=made, updated_at=made, **fields
        )

    async def remark(project: str, of: str, ordinal: int, **values: Any) -> str:
        fields = {"description": f"Riss {ordinal}", "created_at": at(1), "updated_at": at(1), **values}
        return await world.add("oe_site_notices_remark", notice_id=of, project_id=project, ordinal=ordinal, **fields)

    # Rows of other registers, in a project whose lists those modules do not compare.
    plain = {"description": "?", "ncr_type": "workmanship", "severity": "major"}
    ncr = [
        await world.add(
            "oe_ncr_ncr",
            project_id=mine,
            ncr_number=f"NCR-{day}",
            created_at=at(day),
            updated_at=at(day),
            **{**plain, **values},
        )
        for day, values in enumerate(
            [
                {"title": "Closed", "status": "closed"},
                {"title": "Same", "description": "Same", "status": "identified", "metadata": '{"norm_ref": "EN 206"}'},
                {"title": " Lange " + "ü" * 300, "status": "identified", "due_date": date(2026, 5, 1)},
            ],
            start=1,
        )
    ]
    await world.add(
        "oe_inspections_inspection",
        project_id=mine,
        inspection_number="QI-1",
        inspection_type="general",
        title="Decke",
        status="completed",
        location="Achse 4",
        checklist_data='[{"question": "Trocken?", "response": "No", "notes": "nass", "norm_ref": "DIN 18195"}, '
        '{"question": "Eben?", "response": "yes"}, {"question": "Sauber?", "response": " FAIL ", "reference": "R 2"}]',
        created_at=at(3),
        updated_at=at(3),
    )
    for day, status, values in (
        (4, "open", {"description": "Klemmt", "due_date": datetime(2026, 5, 9, tzinfo=UTC), "area": "Süd"}),
        (5, "closed", {"description": ""}),
        (6, "open", {"description": "", "area": "", "asset_label": "Tür 7"}),
    ):
        await world.add(
            "oe_punchlist_item",
            project_id=mine,
            title=f"Tür {day}",
            priority="low",
            status=status,
            created_at=at(day),
            updated_at=at(day),
            **values,
        )

    visit = await world.add(
        "oe_site_supervision_visit",
        project_id=mine,
        visitor="",
        discipline="general",
        status="done",
        summary="",
        created_at=at(1),
        updated_at=at(1),
    )
    for day, status, category, observation, fields in (
        (
            1,
            "open",
            "defect",
            "Fuge offen",
            '{"location": "", "element": "W 3", "norm_ref": "EN 1", "required_action": "x "}',
        ),
        (2, "open", "defect", " ", "{}"),
        (3, "open", "conformance", "Gut", "{}"),
        (4, "closed", "defect", "Alt", "{}"),
    ):
        await world.add(
            "oe_site_supervision_entry",
            visit_id=visit,
            project_id=mine,
            ordinal=f"0{day}" if day < 3 else "",
            observation=observation,
            category=category,
            status=status,
            structured_fields=fields,
            created_at=at(day),
            updated_at=at(day),
        )

    draft = await notice(shared, 1, "draft", recipient_name="  ", kind="nonconformance_notice", preset="DE")
    world.objects["remark_first"] = await remark(shared, draft, 1)
    world.objects["remark_second"] = await remark(
        shared, draft, 2, norm_ref="DIN 1045", required_action="Verpressen", due_date=date(2026, 5, 5)
    )
    late = await notice(
        shared,
        2,
        "issued",
        notice_number="DN-001",
        recipient_name=" Bau GmbH ",
        recipient_email="a@example.com",
        recipient_user_ids=f'["{ann}"]',
        response_due_date=date(2026, 4, 20),
        issued_at=at(3),
        issued_by=ann,
        document_id=NOBODY,
        file_sha256="ab" * 32,
        created_by=ann,
    )
    await remark(shared, late, 2, status="verified", verified_at=at(9), verified_by=ann, due_date=date(2026, 4, 10))
    await remark(
        shared,
        late,
        1,
        source_type="inspection",
        source_id="insp-1:3",
        source_label="QI-1",
        due_date=date(2026, 4, 11),
        evidence='[{"document_id": "x", "size": 12}]',
        rejection_count=1,
    )
    await notice(shared, 3, "closed", issued_at=at(3), closed_at=at(9, 17), notice_number="DN-002")
    await notice(
        shared,
        4,
        "closed",
        issued_at=at(4),
        closed_at=at(4) + timedelta(hours=30),
        recipient_name="",
        escalation_level=2,
    )
    await notice(shared, 5, "withdrawn", kind="stop_work_order", recipient_name="Ärger & Co")
    hidden = await notice(foreign, 6, "issued")
    await remark(foreign, hidden, 1, due_date=date(2026, 4, 1))
    await notice(world.projects["company"], 9, "issued")
    citing = await notice(mine, 7, "issued", notice_number="DN-003", recipient_name="Aa")
    await remark(mine, citing, 1, source_type="ncr", source_id=ncr[2], due_date=date(2099, 1, 1))
    for number in range(min(world.scale // 10, 400)):
        many = await notice(mine, 8, "issued", number, recipient_name=f"Firma {number % 7}")
        await remark(mine, many, 1, due_date=date(2099, 1, 1))
    world.objects |= {"notice_draft": draft, "notice_late": late, "notice_hidden": hidden, "notice_ncr": ncr[0]}


P = "?project_id={shared}"
M = "?project_id={mine}"
EMPTY = [
    Case("no notices", ROOT + P, check=lambda body: body == {"items": [], "total": 0}),
    Case("no figures", ROOT + "stats" + P, check=lambda body: body["avg_days_to_close"] is None),
]
CASES = [
    Case("forms", ROOT + "presets", check=lambda body: body["presets"][0]["code"] == "ISO"),
    Case("a form of two steps", ROOT + "presets/kz", check=lambda body: body["code"] == "KZ"),
    Case("a form of no market", ROOT + "presets/xx", check=lambda body: body["code"] == "ISO"),
    Case("notices", ROOT + P, check=lambda body: body["total"] == 5 and body["items"][3]["is_overdue"]),
    Case("notices everywhere", ROOT, check=lambda body: body["total"] > 5),
    Case("notices everywhere, administrator", ROOT, who="admin"),
    # Projects without a company belong to the default one, which is the clerk's; "company" has another.
    Case(
        "notices everywhere, member of the default company",
        ROOT,
        who="clerk",
        check=lambda body: (
            {row["subject"] for row in body["items"]} >= {f"Mangel {day}" for day in range(1, 8)}
            and all(row["subject"] != "Mangel 9" for row in body["items"])
        ),
    ),
    Case("notices everywhere, stranger", ROOT, who="stranger", check=lambda body: body["total"] == 0),
    Case("notices of a foreign project", ROOT + P, who="stranger", expect=404),
    Case("closed notices", ROOT + P + "&status=closed", check=lambda body: body["total"] == 2),
    Case("late notices", ROOT + P + "&status=overdue", check=lambda body: body["total"] == 1),
    Case("notices of a kind", ROOT + P + "&kind=stop_work_order", check=lambda body: body["total"] == 1),
    Case("notices, empty filters", ROOT + P + "&kind=&status=", check=lambda body: body["total"] == 5),
    Case(
        "notices of a record",
        ROOT + P + "&source_type=inspection&source_id=insp-1",
        check=lambda body: body["total"] == 1,
    ),
    Case("notices of half a record", ROOT + P + "&source_type=inspection", check=lambda body: body["total"] == 5),
    Case("a status that is too long", ROOT + P + "&status=" + "x" * 21, expect=422, by="python"),
    Case(
        "figures",
        ROOT + "stats" + P,
        check=lambda body: body["overdue"] == 1 and body["by_contractor"][0]["contractor"] == "Bau GmbH",
    ),
    Case("figures everywhere", ROOT + "stats"),
    Case("figures everywhere, administrator", ROOT + "stats", who="admin"),
    Case("figures of a foreign project", ROOT + "stats" + P, who="stranger", expect=404),
    Case(
        "open non-conformances",
        ROOT + "candidates" + M + "&source_type=ncr",
        check=lambda body: body["total"] == 2 and body["items"][0]["in_notices"] == ["DN-003"],
    ),
    Case(
        "a closed one by its id",
        ROOT + "candidates" + M + "&source_type=ncr&ids=%20{notice_ncr},",
        check=lambda body: body["total"] == 1,
    ),
    Case("none named", ROOT + "candidates" + M + "&source_type=ncr&ids=,", check=lambda body: body["total"] == 0),
    Case(
        "failed answers",
        ROOT + "candidates" + M + "&source_type=inspection",
        check=lambda body: body["total"] == 2 and body["items"][1]["norm_ref"] == "R 2",
    ),
    Case("punch items", ROOT + "candidates" + M + "&source_type=punch_item", check=lambda body: body["total"] == 2),
    Case("the second punch item", ROOT + "candidates" + M + "&source_type=punch_item&offset=1&limit=1"),
    Case("by hand", ROOT + "candidates" + M + "&source_type=manual", check=lambda body: body["total"] == 0),
    Case(
        "supervision",
        ROOT + "candidates" + M + "&source_type=supervision_entry",
        check=lambda body: body["total"] == 2 and body["items"][1]["location"] == "W 3",
    ),
    Case("no source", ROOT + "candidates" + M, expect=422, by="python"),
    Case("one notice", ROOT + "{notice_late}", check=lambda body: [r["ordinal"] for r in body["remarks"]] == [1, 2]),
    Case("one notice, stranger", ROOT + "{notice_late}", who="stranger", expect=404),
    Case("no notice", ROOT + NOBODY, expect=404, by="python"),
    Case("what a draft lacks", ROOT + "{notice_draft}/problems", check=lambda body: len(body["problems"]) == 2),
    Case("nothing is lacking once sent", ROOT + "{notice_late}/problems", check=lambda body: body["problems"] == []),
    Case("what a draft lacks, stranger", ROOT + "{notice_draft}/problems", who="stranger", expect=404),
]

# ── Writes ──

NOTICE = ROOT + "{notice_id}"
REMARK = NOTICE + "/remarks/{remark_id}"
DRAFT, SENT = ROOT + "{notice_draft}", ROOT + "{notice_late}"
FIRST, SECOND = DRAFT + "/remarks/{remark_first}", DRAFT + "/remarks/{remark_second}"
BASE = {
    "PATCH " + NOTICE: DRAFT,
    "DELETE " + NOTICE: DRAFT,
    "PATCH " + REMARK: SECOND,
    "DELETE " + REMARK: SECOND,
}
BODY = {
    "POST " + ROOT: {"project_id": "{shared}", "kind": "defect_notice", "subject": "Neu"},
    "PATCH " + NOTICE: {"subject": "Neu"},
    "PATCH " + REMARK: {"description": "Neu"},
}


def write(method: str, name: str, path: str, expect: int, rows: dict[str, int], body: Any = None, **how: Any) -> Case:
    """A write that leaves `rows`, and nothing when it is refused."""
    how.setdefault("who", "manager")
    how.setdefault("leaves", rows if expect < 300 else {})
    return Case(name, path, method=method, expect=expect, body=body, **how)


SET = {"UPDATE oe_site_notices_notice": 1}
CHANGED = {"UPDATE oe_site_notices_remark": 1}
# The draft is seeded without its day, so the first change of a remark writes it.
BOTH = {**CHANGED, **SET}
FULL = {
    "kind": "stop_work_order",
    "preset": "kz",
    "language": " ru ",
    "subject": " Стоп ",
    "recipient_name": "Bau",
    "recipient_email": "b@example.com",
    "recipient_contact_id": NOBODY,
    "recipient_user_ids": [NOBODY],
    "sender_name": "Aufsicht",
    "require_photo_evidence": True,
}

WRITES = [
    write("PATCH", "draft: every field", DRAFT, 200, SET, FULL),
    write("PATCH", "draft: a form of no market", DRAFT, 200, SET, {"preset": "xx"}),
    write("PATCH", "draft: no form", DRAFT, 200, SET, {"preset": ""}),
    write("PATCH", "draft: what it holds already", DRAFT, 200, {}, {"subject": "Mangel 1", "preset": "de"}),
    write("PATCH", "draft: nulls", DRAFT, 200, {}, {"subject": None, "recipient_email": None}),
    write("PATCH", "draft: an unknown kind", DRAFT, 422, {}, {"kind": "odd"}, by="python"),
    write("PATCH", "sent: no change", SENT, 409, {}, {"subject": "x"}),
    write("PATCH", "draft: stranger", DRAFT, 404, {}, {"subject": "x"}, who="stranger"),
    write("PATCH", "no notice to change", ROOT + NOBODY, 404, {}, {"subject": "x"}),
    write(
        "DELETE",
        "draft: removed",
        DRAFT,
        204,
        {"DELETE oe_site_notices_notice": 1, "DELETE oe_site_notices_remark": 2},
    ),
    write("DELETE", "sent: stays", SENT, 409, {}),
    write("DELETE", "draft: removed by a stranger", DRAFT, 404, {}, who="stranger"),
    write("DELETE", "draft: removed by an editor", DRAFT, 403, {}, who="ann"),
    write("PATCH", "remark: text", FIRST, 200, BOTH, {"description": " Neu ", "location": "Süd"}),
    write("PATCH", "remark: a later day", SECOND, 200, BOTH, {"due_date": "2026-06-01", "required_action": ""}),
    write("PATCH", "remark: a norm by hand", SECOND, 200, BOTH, {"norm_ref": "EN 206"}),
    write("PATCH", "remark: a null norm", SECOND, 200, SET, {"norm_ref": None, "due_date": None}),
    write(
        "PATCH",
        "remark: an unknown clause",
        SECOND,
        200,
        SET,
        {"norm_clause_id": NOBODY},
        by="python",
    ),
    write("PATCH", "remark: unknown", DRAFT + "/remarks/" + NOBODY, 404, {}, {"location": "x"}),
    write("PATCH", "remark: of a sent notice", SENT + "/remarks/{remark_first}", 409, {}, {"location": "x"}),
    write(
        "DELETE",
        "remark: the first goes",
        FIRST,
        200,
        {"DELETE oe_site_notices_remark": 1, **BOTH},
    ),
    write("DELETE", "remark: the last goes", SECOND, 200, {"DELETE oe_site_notices_remark": 1}),
    write("DELETE", "remark: unknown to delete", DRAFT + "/remarks/" + NOBODY, 404, {}),
    write("DELETE", "remark: by a stranger", SECOND, 404, {}, who="stranger"),
]
CASES += WRITES

LEAST = {"project_id": "{shared}", "kind": "defect_notice", "subject": "Riss"}
EVERY = FULL | {
    "project_id": "{shared}",
    "remarks": [
        {"description": " Riss ", "location": "Süd", "norm_ref": "EN 206", "required_action": "Heilen"},
        {"source_type": "manual", "description": "Fuge", "due_date": "2026-03-01"},
        {"description": "Kante"},
    ],
}


def created(name: str, body: dict[str, Any], expect: int = 201, **how: Any) -> Case:
    # leaves=None: subscribers.
    how.setdefault("leaves", None if expect < 300 else {})
    return write("POST", "new notice" + name, ROOT, expect, {}, body, **how)


CASES += [
    created("", EVERY),
    created(": a remark that says nothing", LEAST | {"remarks": [{"description": "Riss"}, {"location": "Süd"}]}, 422),
    created(": least, the form of the country", LEAST),
    created(": a form and no sender", LEAST | {"preset": " de ", "sender_name": " "}),
    created(": at once", LEAST, together=2),
    created(": from a register", LEAST | {"remarks": [{"source_type": "ncr"}]}, 422, by="python"),
    created(": an unknown kind", LEAST | {"kind": "odd"}, 422, by="python"),
    created(": no subject", LEAST | {"subject": "  "}, 422, by="python"),
    created(": outside", LEAST, 404, who="stranger"),
    created(": an unknown project", LEAST | {"project_id": NOBODY}, 404),
    created(": no sign-in", LEAST, 401, who=None),
]
