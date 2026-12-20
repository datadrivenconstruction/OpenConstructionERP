"""​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠Schedule interop over HTTP: progress sheet round-trip, scheduling profiles, imported source.

Runs the real app against the test PostgreSQL cluster with two tenants: A owns
a project and a schedule, B is a viewer of nothing. 2026-05-04 is a Monday.
"""

from __future__ import annotations

import io
import itertools
import json
import uuid

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from openpyxl import load_workbook

from app.modules.schedule.progress_sheet import COLUMNS

_WBS = itertools.count(1)
COL = {key: i + 1 for i, (key, _w, _e) in enumerate(COLUMNS)}
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

XER = (
    "ERMHDR\t19.12\n"
    "%T\tTASK\n"
    "%F\ttask_id\ttask_code\ttask_name\ttarget_start_date\ttarget_end_date\ttarget_drtn_hr_cnt\ttask_type\tphys_complete_pct\n"
    "%R\t501\tA1000\tExcavation\t2026-05-04 08:00\t2026-05-08 17:00\t40\tTT_Task\t0\n"
    "%R\t502\tA1010\tFoundations\t2026-05-11 08:00\t2026-05-15 17:00\t40\tTT_Task\t0\n"
    "%T\tTASKPRED\n"
    "%F\ttask_pred_id\ttask_id\tpred_task_id\tpred_type\tlag_hr_cnt\n"
    "%R\t1\t502\t501\tPR_FS\t0\n"
    "%E\n"
)

MSPDI = """<?xml version="1.0" encoding="UTF-8"?>
<Project xmlns="http://schemas.microsoft.com/project">
  <Tasks>
    <Task><UID>0</UID><Name>Root</Name></Task>
    <Task><UID>10</UID><Name>Walls</Name><Start>2026-05-04T08:00:00</Start><Finish>2026-05-08T17:00:00</Finish>
      <Duration>PT40H0M0S</Duration></Task>
    <Task><UID>20</UID><Name>Roof</Name><Start>2026-05-11T08:00:00</Start><Finish>2026-05-15T17:00:00</Finish>
      <Duration>PT40H0M0S</Duration>
      <PredecessorLink><PredecessorUID>10</PredecessorUID><Type>1</Type></PredecessorLink></Task>
  </Tasks>
</Project>
"""


@pytest_asyncio.fixture(scope="module")
async def app_instance():
    from app.config import get_settings

    get_settings.cache_clear()
    from app.main import create_app

    app = create_app()
    async with app.router.lifespan_context(app):
        from app.database import Base, engine
        from app.modules.schedule import models as _schedule_models  # noqa: F401

        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        yield app


@pytest_asyncio.fixture(scope="module")
async def client(app_instance):
    async with AsyncClient(transport=ASGITransport(app=app_instance), base_url="http://test") as ac:
        yield ac


async def _user(client: AsyncClient, tenant: str, *, admin: bool) -> dict[str, str]:
    from sqlalchemy import update

    from app.database import async_session_factory
    from app.modules.users.models import User

    email = f"{tenant}-{uuid.uuid4().hex[:8]}@schedule-interop.io"
    password = f"Interop{uuid.uuid4().hex[:6]}9"
    reg = await client.post(
        "/api/v1/users/auth/register", json={"email": email, "password": password, "full_name": tenant}
    )
    assert reg.status_code in (200, 201), reg.text
    async with async_session_factory() as s:
        values = {"is_active": True, **({"role": "admin"} if admin else {})}
        await s.execute(update(User).where(User.email == email.lower()).values(**values))
        await s.commit()
    login = await client.post("/api/v1/users/auth/login", json={"email": email, "password": password})
    assert login.status_code == 200, login.text
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


@pytest_asyncio.fixture(scope="module")
async def tenants(client):
    a = await _user(client, "a", admin=True)
    b = await _user(client, "b", admin=False)
    proj = await client.post(
        "/api/v1/projects/", json={"name": f"Interop {uuid.uuid4().hex[:6]}", "currency": "EUR"}, headers=a
    )
    assert proj.status_code == 201, proj.text
    return {"a": a, "b": b, "project_id": proj.json()["id"]}


async def _schedule(client: AsyncClient, tenants: dict, name: str) -> str:
    res = await client.post(
        "/api/v1/schedule/schedules/",
        json={"project_id": tenants["project_id"], "name": name, "start_date": "2026-05-04"},
        headers=tenants["a"],
    )
    assert res.status_code == 201, res.text
    return res.json()["id"]


async def _activity(client: AsyncClient, tenants: dict, schedule_id: str, name: str, start: str, end: str) -> str:
    res = await client.post(
        f"/api/v1/schedule/schedules/{schedule_id}/activities/",
        json={
            "name": name,
            "wbs_code": f"01.{next(_WBS):02d}",
            "start_date": start,
            "end_date": end,
            "activity_type": "task",
        },
        headers=tenants["a"],
    )
    assert res.status_code == 201, res.text
    return res.json()["id"]


async def _export(client: AsyncClient, tenants: dict, schedule_id: str) -> bytes:
    res = await client.get(f"/api/v1/schedule/schedules/{schedule_id}/progress-sheet?locale=de", headers=tenants["a"])
    assert res.status_code == 200, res.text
    assert res.headers["content-type"].startswith(XLSX)
    return res.content


def _fill(data: bytes, by_key: dict[str, dict[str, object]]) -> bytes:
    wb = load_workbook(io.BytesIO(data))
    ws = wb.worksheets[0]
    header_row = next(int(json.loads(v)) for k, v in wb["_oe_meta"].iter_rows(values_only=True) if k == "header_row")
    for r in range(header_row + 1, ws.max_row + 1):
        key = ws.cell(row=r, column=COL["row_key"]).value
        for field, value in by_key.get(str(key), {}).items():
            ws.cell(row=r, column=COL[field]).value = value
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _files(data: bytes) -> dict:
    return {"file": ("progress.xlsx", data, XLSX)}


@pytest.mark.asyncio
async def test_progress_sheet_round_trip_applies_confirmed_rows(client, tenants) -> None:
    sid = await _schedule(client, tenants, "Sheet round trip")
    a1 = await _activity(client, tenants, sid, "Excavation", "2026-05-04", "2026-05-08")
    a2 = await _activity(client, tenants, sid, "Foundations", "2026-05-11", "2026-05-15")
    data = await _export(client, tenants, sid)
    wb = load_workbook(io.BytesIO(data))
    assert wb.worksheets[0].protection.sheet is True

    filled = _fill(data, {a1: {"percent_complete": 60, "actual_start": "2026-05-04", "notes": "on track"}})
    preview = await client.post(
        f"/api/v1/schedule/schedules/{sid}/progress-sheet/preview",
        files=_files(filled),
        data={"status_date": "2026-05-06"},
        headers=tenants["a"],
    )
    assert preview.status_code == 200, preview.text
    body = preview.json()
    rows = {r["activity_id"]: r for r in body["rows"]}
    assert rows[a1]["applicable"] is True
    assert rows[a1]["changes"]["percent_complete"] == {"old": 0.0, "new": 60.0}
    assert rows[a2]["applicable"] is False
    assert body["changed_count"] == 1

    applied = await client.post(
        f"/api/v1/schedule/schedules/{sid}/progress-sheet/apply",
        files=_files(filled),
        data={
            "expected_sha256": body["sha256"],
            "status_date": "2026-05-06",
            "row_numbers": json.dumps([rows[a1]["row_number"]]),
        },
        headers=tenants["a"],
    )
    assert applied.status_code == 200, applied.text
    result = applied.json()
    assert result["applied_count"] == 1
    assert result["data_date_advanced"] is True

    gantt = (await client.get(f"/api/v1/schedule/schedules/{sid}/gantt/", headers=tenants["a"])).json()
    progress = {a["id"]: float(a["progress_pct"]) for a in gantt["activities"]}
    assert progress[a1] == 60.0
    updates = (
        await client.get(
            f"/api/v1/schedule/progress-updates/?project_id={tenants['project_id']}&activity_id={a1}",
            headers=tenants["a"],
        )
    ).json()
    assert updates[0]["actual_start"] == "2026-05-04"
    assert updates[0]["status"] == "approved"
    meta = updates[0].get("metadata") or updates[0].get("metadata_") or {}
    assert meta["source"] == "progress_sheet"
    schedule = (await client.get(f"/api/v1/schedule/schedules/{sid}", headers=tenants["a"])).json()
    assert schedule["data_date"] == "2026-05-06"

    # The same sheet again: its stamp no longer matches, so the row is flagged stale.
    again = await client.post(
        f"/api/v1/schedule/schedules/{sid}/progress-sheet/preview", files=_files(filled), headers=tenants["a"]
    )
    stale = {r["activity_id"]: r for r in again.json()["rows"]}[a1]
    assert stale["stale"] is True
    assert any(i["rule_id"].endswith("unchanged_since_export") for i in stale["issues"])


@pytest.mark.asyncio
async def test_progress_sheet_rejects_bad_rows_other_schedules_and_changed_files(client, tenants) -> None:
    sid = await _schedule(client, tenants, "Sheet errors")
    a1 = await _activity(client, tenants, sid, "Masonry", "2026-05-04", "2026-05-08")
    other = await _schedule(client, tenants, "Sheet other")
    data = await _export(client, tenants, sid)
    bad = _fill(data, {a1: {"percent_complete": 150, "actual_start": "2026-05-07", "actual_finish": "2026-05-05"}})
    preview = await client.post(
        f"/api/v1/schedule/schedules/{sid}/progress-sheet/preview",
        files=_files(bad),
        data={"status_date": "2026-05-10"},
        headers=tenants["a"],
    )
    row = preview.json()["rows"][0]
    assert row["has_errors"] is True and row["applicable"] is False
    codes = {i["code"] for i in row["issues"]}
    assert {"percent_out_of_range", "finish_before_start"} <= codes

    skipped = await client.post(
        f"/api/v1/schedule/schedules/{sid}/progress-sheet/apply",
        files=_files(bad),
        data={
            "expected_sha256": preview.json()["sha256"],
            "status_date": "2026-05-10",
            "row_numbers": json.dumps([row["row_number"]]),
        },
        headers=tenants["a"],
    )
    assert skipped.json()["applied_count"] == 0
    assert skipped.json()["skipped"][0]["code"] == "has_errors"

    wrong = await client.post(
        f"/api/v1/schedule/schedules/{other}/progress-sheet/preview", files=_files(bad), headers=tenants["a"]
    )
    assert wrong.status_code == 409
    assert wrong.json()["detail"]["code"] == "sheet_for_another_schedule"

    mismatch = await client.post(
        f"/api/v1/schedule/schedules/{sid}/progress-sheet/apply",
        files=_files(bad),
        data={"expected_sha256": "0" * 64, "status_date": "2026-05-10", "row_numbers": "[]"},
        headers=tenants["a"],
    )
    assert mismatch.status_code == 409
    assert mismatch.json()["detail"]["code"] == "preview_mismatch"


@pytest.mark.asyncio
async def test_other_tenant_cannot_use_any_interop_endpoint(client, tenants) -> None:
    sid = await _schedule(client, tenants, "Private")
    await _activity(client, tenants, sid, "Secret", "2026-05-04", "2026-05-08")
    b = tenants["b"]
    for method, url in (
        ("get", f"/api/v1/schedule/schedules/{sid}/progress-sheet"),
        ("get", f"/api/v1/schedule/schedules/{sid}/scheduling-profile"),
        ("post", f"/api/v1/schedule/schedules/{sid}/recalculate/preview"),
        ("get", f"/api/v1/schedule/schedules/{sid}/import-source"),
        ("get", f"/api/v1/schedule/scheduling-profiles/?project_id={tenants['project_id']}"),
    ):
        res = await (client.get(url, headers=b) if method == "get" else client.post(url, json={}, headers=b))
        assert res.status_code in (403, 404), (url, res.status_code, res.text)


@pytest.mark.asyncio
async def test_scheduling_profile_recalculation_names_the_setting(client, tenants) -> None:
    a = tenants["a"]
    sid = await _schedule(client, tenants, "Profiles")
    pred = await _activity(client, tenants, sid, "Pour", "2026-05-04", "2026-05-08")
    succ = await _activity(client, tenants, sid, "Strip formwork", "2026-05-11", "2026-05-12")
    rel = await client.post(
        f"/api/v1/schedule/schedules/{sid}/relationships/",
        json={"predecessor_id": pred, "successor_id": succ, "relationship_type": "FS", "lag_days": 6},
        headers=a,
    )
    assert rel.status_code == 201, rel.text

    created = await client.post(
        "/api/v1/schedule/scheduling-profiles/",
        json={
            "project_id": tenants["project_id"],
            "name": f"Working-day lags {uuid.uuid4().hex[:4]}",
            "lag_calendar": "project",
            "critical_rule": "longest_path",
            "is_default": True,
        },
        headers=a,
    )
    assert created.status_code == 201, created.text
    profile = created.json()
    dup = await client.post(
        "/api/v1/schedule/scheduling-profiles/",
        json={"project_id": tenants["project_id"], "name": profile["name"]},
        headers=a,
    )
    assert dup.status_code == 409

    effective = (await client.get(f"/api/v1/schedule/schedules/{sid}/scheduling-profile", headers=a)).json()
    assert effective["source"] == "project_default"
    assert effective["settings"]["lag_calendar"] == "project"

    preview = await client.post(f"/api/v1/schedule/schedules/{sid}/recalculate/preview", json={}, headers=a)
    assert preview.status_code == 200, preview.text
    body = preview.json()
    rows = {r["activity_id"]: r for r in body["activities"]}
    # Mon 11 May + six working days = Tue 19 May (calendar days would give Mon 18 May).
    assert rows[succ]["new_start"] == "2026-05-19"
    assert "lag_calendar" in rows[succ]["changed_by"]
    assert body["setting_effects"]["lag_calendar"] >= 1
    assert body["applied"] is False

    applied = await client.post(f"/api/v1/schedule/schedules/{sid}/recalculate/apply", json={}, headers=a)
    assert applied.status_code == 200 and applied.json()["applied"] is True
    gantt = (await client.get(f"/api/v1/schedule/schedules/{sid}/gantt/", headers=a)).json()
    assert {x["id"]: x["start_date"] for x in gantt["activities"]}[succ] == "2026-05-19"

    assigned = await client.put(
        f"/api/v1/schedule/schedules/{sid}/scheduling-profile", json={"profile_id": profile["id"]}, headers=a
    )
    assert assigned.json()["source"] == "schedule"
    deleted = await client.delete(f"/api/v1/schedule/scheduling-profiles/{profile['id']}", headers=a)
    assert deleted.status_code == 204
    fallback = (await client.get(f"/api/v1/schedule/schedules/{sid}/scheduling-profile", headers=a)).json()
    assert fallback["source"] == "builtin"


@pytest.mark.asyncio
async def test_xer_import_keeps_the_source_until_accepted(client, tenants) -> None:
    a = tenants["a"]
    sid = await _schedule(client, tenants, "Imported")
    res = await client.post(
        f"/api/v1/schedule/schedule/import/xer/?schedule_id={sid}",
        files={"file": ("programme.xer", XER.encode("utf-8"), "text/plain")},
        headers=a,
    )
    assert res.status_code == 201, res.text
    assert res.json()["activities_imported"] == 2
    assert res.json()["source_document_id"]

    comparison = (await client.get(f"/api/v1/schedule/schedules/{sid}/import-source", headers=a)).json()
    assert comparison["source"]["format"] == "xer"
    assert comparison["source"]["status"] == "pending_review"
    assert comparison["deviating_count"] == 0
    by_code = {r["activity_code"]: r for r in comparison["activities"]}
    assert by_code["A1010"]["source_id"] == "502"
    assert by_code["A1010"]["source_finish"] == "2026-05-15"

    moved = await client.patch(
        f"/api/v1/schedule/activities/{by_code['A1010']['activity_id']}",
        json={"start_date": "2026-05-12", "end_date": "2026-05-18"},
        headers=a,
    )
    assert moved.status_code == 200, moved.text
    comparison = (await client.get(f"/api/v1/schedule/schedules/{sid}/import-source", headers=a)).json()
    assert comparison["deviating_count"] == 1
    assert {r["activity_code"]: r for r in comparison["activities"]}["A1010"]["finish_deviation_days"] == 3

    restored = await client.post(f"/api/v1/schedule/schedules/{sid}/import-source/restore", headers=a)
    assert restored.json()["moved"] == 1
    accepted = await client.post(f"/api/v1/schedule/schedules/{sid}/import-source/accept", headers=a)
    assert accepted.json()["status"] == "accepted"
    again = await client.post(f"/api/v1/schedule/schedules/{sid}/import-source/restore", headers=a)
    assert again.status_code == 409

    document = await client.get(f"/api/v1/documents/{comparison['source']['document_id']}", headers=a)
    assert document.status_code == 200, document.text


@pytest.mark.asyncio
async def test_mspdi_reexport_keeps_the_source_uids(client, tenants) -> None:
    a = tenants["a"]
    sid = await _schedule(client, tenants, "Round trip ids")
    res = await client.post(
        f"/api/v1/schedule/schedule/import/msp-xml/?schedule_id={sid}",
        files={"file": ("programme.xml", MSPDI.encode("utf-8"), "application/xml")},
        headers=a,
    )
    assert res.status_code == 201, res.text
    exported = await client.get(f"/api/v1/schedule/schedule/export/msp-xml/?schedule_id={sid}", headers=a)
    assert exported.status_code == 200
    xml = exported.text
    assert "<UID>10</UID>" in xml and "<UID>20</UID>" in xml
    assert "<PredecessorUID>10</PredecessorUID>" in xml


MSPDI_BAD = b"""<Project xmlns="http://schemas.microsoft.com/project"><Tasks>
  <Task><UID>1</UID><Name>Undated</Name><OutlineLevel>1</OutlineLevel></Task>
  <Task><UID>2</UID><Name>Dated</Name><OutlineLevel>1</OutlineLevel>
    <Start>2026-05-04T08:00:00</Start><Finish>2026-05-08T17:00:00</Finish>
    <PredecessorLink><PredecessorUID>77</PredecessorUID></PredecessorLink></Task>
</Tasks></Project>"""


def _xml(data: bytes) -> dict:
    return {"file": ("programme.xml", data, "application/xml")}


@pytest.mark.asyncio
async def test_mspdi_preview_reports_errors_and_import_refuses_them(client, tenants) -> None:
    a = tenants["a"]
    sid = await _schedule(client, tenants, "Checked import")
    preview = await client.post(
        f"/api/v1/schedule/schedule/import/msp-xml/preview/?schedule_id={sid}", files=_xml(MSPDI_BAD), headers=a
    )
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["task_count"] == 2 and body["can_apply"] is False
    assert body["error_count"] == 1 and body["warning_count"] == 1
    codes = {(i["rule_id"], i["code"], i["ref"]) for i in body["issues"]}
    assert ("schedule_mspdi_import.task_dates", "missing_dates", "1") in codes
    assert ("schedule_mspdi_import.links_resolve", "dangling_link", "2") in codes

    refused = await client.post(
        f"/api/v1/schedule/schedule/import/msp-xml/?schedule_id={sid}", files=_xml(MSPDI_BAD), headers=a
    )
    assert refused.status_code == 422
    gantt = await client.get(f"/api/v1/schedule/schedules/{sid}/activities/", headers=a)
    assert gantt.status_code == 200, gantt.text
    assert gantt.json()["total"] == 0

    other = await client.post(
        f"/api/v1/schedule/schedule/import/msp-xml/preview/?schedule_id={sid}",
        files=_xml(MSPDI_BAD),
        headers=tenants["b"],
    )
    assert other.status_code in (403, 404)


@pytest.mark.asyncio
async def test_mspdi_export_import_round_trip_keeps_tasks_links_dates_and_baseline(client, tenants) -> None:
    from app.modules.schedule.mspdi_import import parse_mspdi
    from tests.unit.test_mspdi_import import SAMPLE

    a = tenants["a"]
    first = await _schedule(client, tenants, "Round trip one")
    res = await client.post(
        f"/api/v1/schedule/schedule/import/msp-xml/?schedule_id={first}", files=_xml(SAMPLE), headers=a
    )
    assert res.status_code == 201, res.text
    imported = res.json()
    assert imported["activities_imported"] == 4 and imported["relationships_imported"] == 3
    assert imported["calendars_imported"] == 1
    assert imported["baseline_id"]

    export_one = await client.get(f"/api/v1/schedule/schedule/export/msp-xml/?schedule_id={first}", headers=a)
    assert export_one.status_code == 200
    second = await _schedule(client, tenants, "Round trip two")
    res2 = await client.post(
        f"/api/v1/schedule/schedule/import/msp-xml/?schedule_id={second}", files=_xml(export_one.content), headers=a
    )
    assert res2.status_code == 201, res2.text
    export_two = await client.get(f"/api/v1/schedule/schedule/export/msp-xml/?schedule_id={second}", headers=a)

    source, one, two = parse_mspdi(SAMPLE), parse_mspdi(export_one.content), parse_mspdi(export_two.content)

    def tasks(doc):
        return [
            (
                t.uid,
                t.name,
                t.wbs,
                t.parent_uid,
                t.start,
                t.finish,
                t.duration_days,
                t.activity_type,
                t.percent_complete,
            )
            for t in doc.tasks
        ]

    def links(doc):
        return sorted((lk.predecessor_uid, lk.successor_uid, lk.relationship_type, lk.lag_days) for lk in doc.links)

    assert tasks(one) == tasks(source) == tasks(two)
    assert links(one) == links(source) == links(two)
    walls_bl = [(t.baseline_start, t.baseline_finish) for d in (source, one, two) for t in d.tasks if t.uid == "2"]
    assert walls_bl == [("2026-05-04", "2026-05-07")] * 3
    assert [c.work_days for c in two.calendars] == [[0, 1, 2, 3, 4]]
    assert "2026-05-14" in two.calendars[0].holidays


@pytest.mark.asyncio
async def test_revision_impact_names_the_boq_positions_and_variations_of_a_slipped_activity(client, tenants) -> None:
    from app.database import async_session_factory
    from app.modules.boq.models import BOQ, Position
    from app.modules.variations.models import VariationBOQTrace, VariationRequest

    a = tenants["a"]
    project_id = uuid.UUID(tenants["project_id"])
    sid = await _schedule(client, tenants, "Revision impact")
    excavation = await _activity(client, tenants, sid, "Excavation", "2026-05-04", "2026-05-08")
    foundations = await _activity(client, tenants, sid, "Foundations", "2026-05-11", "2026-05-15")

    async with async_session_factory() as s:
        boq = BOQ(project_id=project_id, name=f"BOQ {uuid.uuid4().hex[:6]}")
        s.add(boq)
        await s.flush()
        pos = Position(
            boq_id=boq.id, ordinal="02.001", description="Strip foundation", unit="m3",
            quantity="12", unit_rate="1000", total="12000",
        )  # fmt: skip
        s.add(pos)
        await s.flush()
        request = VariationRequest(project_id=project_id, code=f"VR-{uuid.uuid4().hex[:4]}", title="Deeper footing")
        s.add(request)
        await s.flush()
        s.add(
            VariationBOQTrace(
                variation_request_id=request.id, boq_id=boq.id, position_id=uuid.uuid4(),
                source_position_id=pos.id, origin="boq_position", change_kind="modified",
            )
        )  # fmt: skip
        await s.commit()
        pos_id, request_code = str(pos.id), request.code

    linked = await client.post(
        f"/api/v1/schedule/activities/{foundations}/link-position/", json={"boq_position_id": pos_id}, headers=a
    )
    assert linked.status_code in (200, 201), linked.text
    captured = await client.post(
        f"/api/v1/schedule/schedules/{sid}/baselines/capture", json={"approve": True}, headers=a
    )
    assert captured.status_code == 201, captured.text

    moved = await client.patch(f"/api/v1/schedule/activities/{foundations}", json={"end_date": "2026-05-20"}, headers=a)
    assert moved.status_code == 200, moved.text

    res = await client.get(f"/api/v1/schedule/schedules/{sid}/revision-impact", headers=a)
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["base_label"] == "B0" and body["target_label"] == "current"
    rows = {r["activity_id"]: r for r in body["activities"]}
    assert excavation not in rows
    row = rows[foundations]
    assert row["finish_before"] == "2026-05-15" and row["finish_after"] == "2026-05-20"
    assert row["finish_movement_days"] == 5
    assert [p["ordinal"] for p in row["positions"]] == ["02.001"]
    assert row["positions"][0]["variations"][0]["code"] == request_code
    assert body["summary"]["positions_linked"] == 1 and body["summary"]["variations_linked"] == 1

    foreign = await client.get(f"/api/v1/schedule/schedules/{sid}/revision-impact", headers=tenants["b"])
    assert foreign.status_code in (403, 404)


XER_WBS = (
    "ERMHDR\t19.12\n"
    "%T\tPROJWBS\n"
    "%F\twbs_id\tproj_node_flag\tparent_wbs_id\twbs_short_name\twbs_name\tseq_num\n"
    "%R\t100\tY\t\tTWR\tTower\t0\n"
    "%R\t101\tN\t100\tSTR\tStructure\t1\n"
    "%R\t102\tN\t101\tFND\tFoundations\t1\n"
    "%T\tTASK\n"
    "%F\ttask_id\ttask_code\twbs_id\ttask_name\ttarget_start_date\ttarget_end_date\ttarget_drtn_hr_cnt\ttask_type\n"
    "%R\t501\tA1000\t102\tExcavation\t2026-05-04 08:00\t2026-05-08 17:00\t40\tTT_Task\n"
    "%T\tTASKPRED\n"
    "%F\ttask_pred_id\ttask_id\tpred_task_id\tpred_type\tlag_hr_cnt\n"
    "%E\n"
)


@pytest.mark.asyncio
async def test_xer_import_keeps_the_wbs_hierarchy(client, tenants) -> None:
    a = tenants["a"]
    sid = await _schedule(client, tenants, "Imported WBS")
    res = await client.post(
        f"/api/v1/schedule/schedule/import/xer/?schedule_id={sid}",
        files={"file": ("programme.xer", XER_WBS.encode("utf-8"), "text/plain")},
        headers=a,
    )
    assert res.status_code == 201, res.text
    assert res.json()["activities_imported"] == 3
    listed = await client.get(f"/api/v1/schedule/schedules/{sid}/activities/", headers=a)
    assert listed.status_code == 200, listed.text
    rows = listed.json()
    rows = rows.get("items", rows) if isinstance(rows, dict) else rows
    by_name = {r["name"]: r for r in rows}
    assert by_name["Structure"]["parent_id"] is None
    assert by_name["Foundations"]["parent_id"] == by_name["Structure"]["id"]
    assert by_name["Excavation"]["parent_id"] == by_name["Foundations"]["id"]
    assert by_name["Structure"]["start_date"] == "2026-05-04"


@pytest.mark.asyncio
async def test_mspdi_round_trip_keeps_unnamed_tasks_notes_cost_minutes_and_resources(client, tenants) -> None:
    from app.modules.schedule.mspdi_import import parse_mspdi
    from tests.unit.test_mspdi_import import RICH

    a = tenants["a"]
    sid = await _schedule(client, tenants, "Fit-out round trip")
    res = await client.post(f"/api/v1/schedule/schedule/import/msp-xml/?schedule_id={sid}", files=_xml(RICH), headers=a)
    assert res.status_code == 201, res.text
    body = res.json()
    assert body["activities_imported"] == 3 and body["relationships_imported"] == 1
    assert (body["resources_imported"], body["assignments_imported"]) == (2, 2)
    assert any('"Task 1"' in w for w in body["warnings"])

    exported = await client.get(f"/api/v1/schedule/schedule/export/msp-xml/?schedule_id={sid}", headers=a)
    assert exported.status_code == 200
    source, back = parse_mspdi(RICH), parse_mspdi(exported.content)

    def tasks(doc):
        return [
            (t.uid, t.name, t.parent_uid, t.start, t.finish, t.duration_days, t.duration_minutes)
            + (t.notes, t.cost, t.actual_start, t.percent_complete)
            for t in doc.tasks
        ]

    def resources(doc):
        return [(r.uid, r.name, r.type, r.max_units, r.standard_rate) for r in doc.resources]

    def assignments(doc):
        return sorted((x.task_uid, x.resource_uid, x.units, x.work_minutes, x.cost) for x in doc.assignments)

    assert tasks(back) == tasks(source)
    assert resources(back) == resources(source)
    assert assignments(back) == assignments(source)


async def test_xer_import_keeps_resources_notes_and_reports_dates_and_other_projects(client, tenants) -> None:
    from tests.unit.test_xer_plan import TWO_PROJECTS

    # Task B1 has only a start, B2 has no date at all: neither may land on a made-up day.
    xer = TWO_PROJECTS.replace(
        "%F\ttask_id\tproj_id\ttask_code\ttask_name\n%R\t1\t7\tA1\tOther site\n%R\t2\t8\tB1\tPour\n%R\t3\t8\tB2\tCure",
        "%F\ttask_id\tproj_id\ttask_code\ttask_name\ttarget_start_date\ttarget_drtn_hr_cnt\n"
        "%R\t1\t7\tA1\tOther site\t2026-03-02 08:00\t8\n"
        "%R\t2\t8\tB1\tPour\t2026-04-08 08:00\t24\n"
        "%R\t3\t8\tB2\tCure\t\t16",
    )
    a = tenants["a"]
    sid = await _schedule(client, tenants, "Two-project XER")
    res = await client.post(
        f"/api/v1/schedule/schedule/import/xer/?schedule_id={sid}",
        files={"file": ("programme.xer", xer.encode("utf-8"), "text/plain")},
        headers=a,
    )
    assert res.status_code == 201, res.text
    body = res.json()
    assert body["activities_imported"] == 2
    assert (body["resources_imported"], body["assignments_imported"]) == (3, 3)
    text = " ".join(body["warnings"])
    assert "SITE-A" in text and "1 links" in text and "missing from RSRC" in text
    assert "B2" in text and "2026-04-06" in text

    listed = await client.get(f"/api/v1/schedule/schedules/{sid}/activities/", headers=a)
    rows = listed.json()
    rows = rows.get("items", rows) if isinstance(rows, dict) else rows
    by_name = {r["name"]: r for r in rows}
    assert set(by_name) == {"Pour", "Cure"}
    pour, cure = by_name["Pour"], by_name["Cure"]
    assert (pour["start_date"], pour["end_date"]) == ("2026-04-08", "2026-04-10")
    assert (cure["start_date"], cure["end_date"]) == ("2026-04-06", "2026-04-07")
    assert pour["description"] == "Pour & vibrate\nnight shift"
    assert [(r["name"], r["type"], r["allocation_pct"]) for r in pour["resources"]] == [
        ("Concrete gang", "labor", 200.0),
        ("Pump", "equipment", 100.0),
    ]
    assert float(pour["cost_planned"]) == 2750.5
    assert "2026-01-01" not in listed.text


def _xer_round_trip_source() -> str:
    from tests.unit.test_xer_plan import CLNDR

    rows = [
        "ERMHDR\t19.12",
        "%T\tPROJECT",
        "%F\tproj_id\tproj_short_name\texport_flag\tplan_start_date",
        "%R\t30\tDEPOT\tY\t2026-05-04 08:00",
        "%T\tCALENDAR",
        "%F\tclndr_id\tdefault_flag\tclndr_name\tday_hr_cnt\tclndr_data",
        f"%R\t5\tY\tDepot week\t8\t{CLNDR}",
        "%T\tPROJWBS",
        "%F\twbs_id\tproj_id\tseq_num\tproj_node_flag\tparent_wbs_id\twbs_short_name\twbs_name",
        "%R\t900\t30\t0\tY\t\tDEPOT\tDepot",
        "%R\t901\t30\t1\tN\t900\tCIV\tCivil",
        "%R\t902\t30\t1\tN\t901\tSLB\tSlab",
        "%T\tRSRC",
        "%F\trsrc_id\trsrc_name\trsrc_short_name\trsrc_type",
        "%R\t60\tFormwork crew\tFWC\tRT_Labor",
        "%R\t61\tCrane\tCRN\tRT_Equip",
        "%T\tTASK",
        "%F\ttask_id\tproj_id\twbs_id\tclndr_id\ttask_code\ttask_name\ttask_type\ttarget_drtn_hr_cnt"
        "\ttarget_start_date\ttarget_end_date\tphys_complete_pct",
        "%R\t700\t30\t902\t5\tC100\tFormwork\tTT_Task\t24\t2026-05-04 08:00\t2026-05-06 17:00\t50",
        "%R\t701\t30\t902\t5\tC110\tPour slab\tTT_Task\t16\t2026-05-11 08:00\t2026-05-12 17:00\t0",
        "%R\t702\t30\t901\t5\tC900\tCivil done\tTT_Mile\t0\t2026-05-12 17:00\t2026-05-12 17:00\t0",
        "%T\tTASKPRED",
        "%F\ttask_pred_id\ttask_id\tpred_task_id\tproj_id\tpred_proj_id\tpred_type\tlag_hr_cnt",
        "%R\t1\t701\t700\t30\t30\tPR_FS\t16",
        "%R\t2\t702\t701\t30\t30\tPR_FF\t0",
        "%T\tTASKRSRC",
        "%F\ttaskrsrc_id\ttask_id\tproj_id\trsrc_id\ttarget_qty_per_hr\ttarget_qty\ttarget_cost",
        "%R\t1\t700\t30\t60\t2\t48\t1920",
        "%R\t2\t701\t30\t61\t0.5\t8\t1200",
        "%T\tTASKMEMO",
        "%F\tmemo_id\ttask_id\tproj_id\ttask_memo",
        "%R\t1\t700\t30\tReuse panels from block B",
        "%E",
    ]
    return "\r\n".join(rows) + "\r\n"


@pytest.mark.asyncio
async def test_xer_export_import_round_trip_keeps_wbs_tasks_links_calendars_and_resources(client, tenants) -> None:
    from app.modules.schedule.router import _parse_xer_tables
    from app.modules.schedule.xer_plan import parse_clndr_data, plan_rows, task_assignments, task_notes

    a = tenants["a"]
    source = _xer_round_trip_source()
    # A project of its own: the export lists every calendar of the project, and the module-wide
    # project already holds calendars other tests imported.
    own = await client.post(
        "/api/v1/projects/", json={"name": f"XER rt {uuid.uuid4().hex[:6]}", "currency": "EUR"}, headers=a
    )
    assert own.status_code == 201, own.text
    sid = await _schedule(client, {**tenants, "project_id": own.json()["id"]}, "XER round trip")
    res = await client.post(
        f"/api/v1/schedule/schedule/import/xer/?schedule_id={sid}",
        files={"file": ("depot.xer", source.encode("utf-8"), "text/plain")},
        headers=a,
    )
    assert res.status_code == 201, res.text
    assert res.json()["warnings"] == []
    exported = await client.get(f"/api/v1/schedule/schedule/export/xer/?schedule_id={sid}", headers=a)
    assert exported.status_code == 200, exported.text

    src, back = _parse_xer_tables(source), _parse_xer_tables(exported.text)

    def shape(tables):
        code_of = {t["task_id"]: t["task_code"] for t in tables["TASK"]}
        rows = plan_rows(tables)
        return (
            [(r["kind"], r["code"], r["row"].get("wbs_name") or r["row"].get("task_name")) for r in rows],
            sorted(
                (t["task_code"], t["target_start_date"][:10], t["target_end_date"][:10])
                + (float(t["target_drtn_hr_cnt"]), float(t.get("phys_complete_pct") or 0), t["task_type"])
                for t in tables["TASK"]
            ),
            sorted(
                (code_of[p["pred_task_id"]], code_of[p["task_id"]], p["pred_type"], float(p["lag_hr_cnt"]))
                for p in tables["TASKPRED"]
            ),
            sorted(
                (code_of[k], x["name"], x["type"], x["units"], x["qty"], x["cost"])
                for k, v in task_assignments(tables).items()
                for x in v
            ),
            {code_of[k]: v for k, v in task_notes(tables).items()},
            [parse_clndr_data(c["clndr_data"]) for c in tables["CALENDAR"]],
        )

    assert shape(back) == shape(src)


def _xer_lag_source(rule: str, lag_hours: str) -> str:
    from tests.unit.test_xer_plan import CLNDR

    rows = [
        "ERMHDR\t19.12",
        "%T\tPROJECT",
        "%F\tproj_id\tproj_short_name\texport_flag\tplan_start_date\tclndr_id\tsched_calendar_on_relationship_lag",
        f"%R\t40\tLAGS\tY\t2026-05-04 08:00\t6\t{rule}",
        "%T\tCALENDAR",
        "%F\tclndr_id\tdefault_flag\tclndr_name\tday_hr_cnt\tclndr_data",
        f"%R\t5\tN\tEight hour week\t8\t{CLNDR}",
        f"%R\t6\tY\tTen hour week\t10\t{CLNDR}",
        "%T\tTASK",
        "%F\ttask_id\tproj_id\tclndr_id\ttask_code\ttask_name\ttask_type\ttarget_drtn_hr_cnt"
        "\ttarget_start_date\ttarget_end_date",
        "%R\t800\t40\t5\tL100\tPour\tTT_Task\t8\t2026-05-04 08:00\t2026-05-04 17:00",
        "%R\t801\t40\t6\tL110\tStrip\tTT_Task\t10\t2026-05-11 08:00\t2026-05-11 18:00",
        "%T\tTASKPRED",
        "%F\ttask_pred_id\ttask_id\tpred_task_id\tproj_id\tpred_proj_id\tpred_type\tlag_hr_cnt",
        f"%R\t1\t801\t800\t40\t40\tPR_FS\t{lag_hours}",
        "%E",
    ]
    return "\r\n".join(rows) + "\r\n"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("rule", "lag_hours", "lag_days"),
    [
        # Pour is on an 8 h calendar, Strip on 10 h, the project default is the 10 h one.
        ("rcal_Predecessor", "40", 5),
        ("rcal_Successor", "40", 4),
        ("rcal_ProjDefault", "40", 4),
        # 24-hour lag calendar: 72 h is 3 calendar days, kept as elapsed lag.
        ("rcal_24Hour", "72", 3),
    ],
)
async def test_xer_lag_is_read_and_written_on_the_projects_lag_calendar(
    client, tenants, rule, lag_hours, lag_days
) -> None:
    from app.modules.schedule.router import _parse_xer_tables

    a = tenants["a"]
    own = await client.post(
        "/api/v1/projects/", json={"name": f"XER lag {uuid.uuid4().hex[:6]}", "currency": "EUR"}, headers=a
    )
    assert own.status_code == 201, own.text
    sid = await _schedule(client, {**tenants, "project_id": own.json()["id"]}, f"Lag {rule}")
    res = await client.post(
        f"/api/v1/schedule/schedule/import/xer/?schedule_id={sid}",
        files={"file": ("lags.xer", _xer_lag_source(rule, lag_hours).encode("utf-8"), "text/plain")},
        headers=a,
    )
    assert res.status_code == 201, res.text
    rels = await client.get(f"/api/v1/schedule/schedules/{sid}/relationships/", headers=a)
    assert rels.status_code == 200, rels.text
    assert [r["lag_days"] for r in rels.json()] == [lag_days]

    exported = await client.get(f"/api/v1/schedule/schedule/export/xer/?schedule_id={sid}", headers=a)
    assert exported.status_code == 200, exported.text
    back = _parse_xer_tables(exported.text)
    assert back["PROJECT"][0]["sched_calendar_on_relationship_lag"] == rule
    assert [float(p["lag_hr_cnt"]) for p in back["TASKPRED"]] == [float(lag_hours)]


@pytest.mark.asyncio
async def test_mspdi_elapsed_lag_survives_import_and_export(client, tenants) -> None:
    from app.modules.schedule.mspdi_import import parse_mspdi
    from tests.unit.test_mspdi_import import _lag_file

    a = tenants["a"]
    sid = await _schedule(client, tenants, "Elapsed lag")
    # 3 elapsed days = 3 * 1440 min * 10 = 43200 tenths of a minute.
    source = _lag_file(
        "<PredecessorLink><PredecessorUID>1</PredecessorUID><Type>1</Type>"
        "<LinkLag>43200</LinkLag><LagFormat>8</LagFormat></PredecessorLink>"
    )
    res = await client.post(
        f"/api/v1/schedule/schedule/import/msp-xml/?schedule_id={sid}", files=_xml(source), headers=a
    )
    assert res.status_code == 201, res.text
    rels = await client.get(f"/api/v1/schedule/schedules/{sid}/relationships/", headers=a)
    assert [r["lag_days"] for r in rels.json()] == [3]
    exported = await client.get(f"/api/v1/schedule/schedule/export/msp-xml/?schedule_id={sid}", headers=a)
    assert exported.status_code == 200
    doc = parse_mspdi(exported.content)
    assert [(lk.lag_days, lk.lag_elapsed) for lk in doc.links] == [(3, True)]
    assert b"<LinkLag>43200</LinkLag>" in exported.content
