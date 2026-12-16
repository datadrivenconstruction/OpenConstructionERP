"""Revision analysis on real PDFs: linework verdicts steer carry-over, the ledger prices added and removed rows.

Red on the code before this lane: a measurement whose wall was deleted was copied
onto the new revision as an ordinary review proposal, and the compare priced only
modified rows.
"""

from __future__ import annotations

import io
import uuid

import pytest
import pytest_asyncio
from reportlab.pdfgen import canvas

from app.database import async_session_factory


@pytest_asyncio.fixture(scope="module", autouse=True)
async def _schema():
    import app.modules.boq.models  # noqa: F401
    import app.modules.catalog.models  # noqa: F401
    import app.modules.documents.models  # noqa: F401
    import app.modules.projects.models  # noqa: F401
    import app.modules.takeoff.models  # noqa: F401
    import app.modules.users.models  # noqa: F401
    from app.database import Base, engine

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield


def make_pdf(path, lines):
    """Lines are given in viewer page space (y down) on a 600x800 sheet."""
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(600, 800))
    c.setLineWidth(1)
    c.rect(20, 20, 560, 760)  # sheet frame
    for x0, y0, x1, y1 in lines:
        c.line(x0, 800 - y0, x1, 800 - y1)
    c.showPage()
    c.save()
    path.write_bytes(buf.getvalue())
    return str(path)


SCALES = {"byPage": {"1": {"pixelsPerUnit": 10.0, "unitLabel": "m"}}}
PAGE_MAP = {1: 1}
KEEP = (100, 100, 500, 100)
GONE = (100, 200, 500, 200)
SLID_OLD, SLID_NEW = (100, 300, 500, 300), (100, 340, 500, 340)
EXTRA_ADDED = (100, 450, 500, 450)

A_LINES = [KEEP, GONE, SLID_OLD, (100, 600, 500, 600)]
B_LINES = [KEEP, SLID_NEW, (100, 600, 500, 600), EXTRA_ADDED]


async def _seed(session, tmp_path):
    from app.modules.boq.models import BOQ, Position
    from app.modules.projects.models import Project
    from app.modules.takeoff.models import TakeoffDocument
    from app.modules.users.models import User

    user = User(email=f"rev-{uuid.uuid4().hex[:10]}@test.io", hashed_password="x", full_name="R", role="manager")
    session.add(user)
    await session.flush()
    project = Project(name="Rev", region="", currency="EUR", owner_id=user.id)
    session.add(project)
    await session.flush()
    a_pdf = make_pdf(tmp_path / "a.pdf", A_LINES)
    b_pdf = make_pdf(tmp_path / "b.pdf", B_LINES)
    t_a = TakeoffDocument(
        filename="Plan rev A.pdf", pages=1, project_id=project.id, owner_id=user.id, file_path=a_pdf, page_scales=SCALES
    )
    t_b = TakeoffDocument(
        filename="Plan rev B.pdf", pages=1, project_id=project.id, owner_id=user.id, file_path=b_pdf, page_scales=SCALES
    )
    boq = BOQ(project_id=project.id, name="Bill", status="draft")
    session.add_all([t_a, t_b, boq])
    await session.flush()
    wall = Position(boq_id=boq.id, ordinal="01.001", description="Wall", unit="m", quantity="10", unit_rate="50")
    session.add(wall)
    await session.flush()
    return {"user": str(user.id), "project": project.id, "a": str(t_a.id), "b": str(t_b.id), "wall": wall}


async def _measure(service, seed, doc, name, line, value, *, group="Walls"):
    from app.modules.takeoff.schemas import TakeoffMeasurementCreate

    return await service.create_measurement(
        TakeoffMeasurementCreate(
            project_id=seed["project"],
            document_id=seed[doc],
            page=1,
            type="distance",
            group_name=group,
            annotation=name,
            points=[{"x": line[0], "y": line[1]}, {"x": line[2], "y": line[3]}],
            scale_pixels_per_unit=10.0,
            measurement_value=value,
            measurement_unit="m",
            linked_boq_position_id=str(seed["wall"].id),
        )
    )


@pytest.mark.asyncio
async def test_geometry_verdicts_steer_the_carry_over(tmp_path):
    from app.modules.takeoff.carry_over import CARRY_KEY, carry_measurements, preview_carry
    from app.modules.takeoff.service import TakeoffService

    async with async_session_factory() as session:
        seed = await _seed(session, tmp_path)
        service = TakeoffService(session)
        keep = await _measure(service, seed, "a", "kept", KEEP, 40.0)
        gone = await _measure(service, seed, "a", "gone", GONE, 40.0)
        slid = await _measure(service, seed, "a", "slid", SLID_OLD, 40.0)

        plain = await preview_carry(service, seed["project"], seed["a"], seed["b"], align="auto", page_map=PAGE_MAP)
        assert {i["change_status"] for i in plain["items"]} == {None}
        assert {i["measurement_id"]: i["band"] for i in plain["items"]}[
            str(gone.id)
        ] != "remeasure"  # the old blind spot

        geo = await preview_carry(
            service, seed["project"], seed["a"], seed["b"], align="auto", page_map=PAGE_MAP, use_geometry=True
        )
        by_id = {i["measurement_id"]: i for i in geo["items"]}
        assert by_id[str(keep.id)]["change_status"] == "unchanged"
        assert by_id[str(gone.id)]["change_status"] == "removed" and by_id[str(gone.id)]["band"] == "remeasure"
        moved = by_id[str(slid.id)]
        assert moved["change_status"] == "moved" and moved["band"] == "review"
        assert [p["y"] for p in moved["points_after"]] == pytest.approx([340, 340], abs=1.0)

        report = await carry_measurements(
            service,
            seed["project"],
            seed["a"],
            seed["b"],
            user_id=seed["user"],
            align="auto",
            page_map=PAGE_MAP,
            use_geometry=True,
        )
        assert report["carried"] == 2 and report["remeasure_ids"] == [str(gone.id)]
        copies = await service.measurement_repo.list_all_for_document(seed["project"], seed["b"], max_rows=50)
        geo_meta = {c.annotation: c.metadata_[CARRY_KEY]["geometry"]["status"] for c in copies}
        assert geo_meta == {"kept": "unchanged", "slid": "moved"}
        slid_copy = next(c for c in copies if c.annotation == "slid")
        assert [p["y"] for p in slid_copy.points] == pytest.approx([340, 340], abs=1.0)
        await session.rollback()


@pytest.mark.asyncio
async def test_analyze_reports_sheet_and_measurement_changes(tmp_path):
    from app.modules.takeoff.revision_service import analyze_revisions, page_diff
    from app.modules.takeoff.service import TakeoffService

    async with async_session_factory() as session:
        seed = await _seed(session, tmp_path)
        service = TakeoffService(session)
        await _measure(service, seed, "a", "kept", KEEP, 40.0)
        await _measure(service, seed, "a", "gone", GONE, 40.0)
        out = await analyze_revisions(service, seed["project"], seed["a"], seed["b"])
        assert out["vector_available"] and out["pages"][0]["state"] == "changed"
        assert out["summary"]["unchanged"] == 1 and out["summary"]["removed"] == 1
        assert out["pages"][0]["added_pieces"] >= 2 and out["pages"][0]["removed_pieces"] >= 2

        diff = await page_diff(service, seed["project"], seed["a"], seed["b"], 1)
        assert diff["state"] == "changed" and diff["diff"]["added_count"] >= 2
        await session.rollback()


@pytest.mark.asyncio
async def test_ledger_prices_added_and_removed_rows(tmp_path):
    from app.modules.takeoff.revision_service import delta_ledger
    from app.modules.takeoff.service import TakeoffService

    async with async_session_factory() as session:
        seed = await _seed(session, tmp_path)
        service = TakeoffService(session)
        await _measure(service, seed, "a", "same", KEEP, 40.0)
        await _measure(service, seed, "b", "same", (100, 100, 540, 100), 44.0)  # 44 m vs 40 m: modified +4
        await _measure(service, seed, "a", "gone", GONE, 40.0)  # removed -40
        await _measure(service, seed, "b", "new", EXTRA_ADDED, 40.0)  # added +40
        led = await delta_ledger(service, seed["project"], seed["a"], seed["b"])
        walls = next(c for c in led["conditions"] if c["group_name"] == "Walls")
        assert (walls["added"], walls["removed"], walls["modified"]) == (1, 1, 1)
        assert walls["delta_quantity"] == "4.0000"
        pos = led["positions"][0]
        assert pos["delta_quantity"] == "4.0000" and pos["cost_impact"] == "200.00" and pos["cost_currency"] == "EUR"
        assert led["totals"] == [{"currency": "EUR", "cost_impact": "200.00"}]
        await session.rollback()


@pytest.mark.asyncio
async def test_timeline_backfills_hashes_and_flags_duplicates(tmp_path):
    from app.modules.takeoff.revision_service import project_timeline
    from app.modules.takeoff.service import TakeoffService

    async with async_session_factory() as session:
        seed = await _seed(session, tmp_path)
        service = TakeoffService(session)
        import shutil

        from app.modules.takeoff.models import TakeoffDocument

        copy = tmp_path / "b_copy.pdf"
        shutil.copy(tmp_path / "b.pdf", copy)
        dup = TakeoffDocument(
            filename="Plan rev B (2).pdf",
            pages=1,
            project_id=seed["project"],
            owner_id=uuid.UUID(seed["user"]),
            file_path=str(copy),
        )
        session.add(dup)
        await session.flush()
        out = await project_timeline(service, seed["project"])
        assert out["documents"] == 3
        (series,) = out["series"]
        assert series["version_count"] == 2 and series["latest_id"] == seed["b"]
        flagged = [v for v in series["versions"] if v["duplicate_of"]]
        assert len(flagged) == 1 and flagged[0]["id"] == str(dup.id)
        assert all(v["sha256"] for v in series["versions"])
        await session.rollback()
