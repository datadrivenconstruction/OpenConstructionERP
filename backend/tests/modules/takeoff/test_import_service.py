"""Import commit / undo against the real database: flagging, mapping, digest guard, access."""

from __future__ import annotations

import uuid

import pytest
from fastapi import HTTPException
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.database import Base
from app.database import engine as app_engine
from app.modules.boq.models import BOQ, Position
from app.modules.documents.models import Document
from app.modules.projects.models import Project
from app.modules.takeoff import io_router
from app.modules.takeoff import table_import as ti
from app.modules.takeoff.io_import_service import TakeoffImportService
from app.modules.takeoff.models import TakeoffDocument, TakeoffMeasurement
from app.modules.users.models import User

PROJECT = uuid.uuid4()
OTHER = uuid.uuid4()
USER = uuid.uuid4()

CSV = (
    b"Subject,Type,Page,Length (m),Area (m2),Count,Level\n"
    b"Walls,Polyline,1,12.5,,,L1\n"
    b"Slab,Polygon,1,,45.25,,L1\n"
    b"Doors,Count,2,,,8,L2\n"
    b"Opening,Polygon,2,,-2,,L2\n"
    b"Total,,,12.5,43.25,8,\n"
)


@pytest.fixture
async def session():
    engine = create_async_engine(app_engine.url)
    tables = [
        User.__table__,
        Project.__table__,
        TakeoffDocument.__table__,
        TakeoffMeasurement.__table__,
        BOQ.__table__,
        Position.__table__,
        Document.__table__,
    ]
    async with engine.begin() as conn:
        await conn.run_sync(lambda c: Base.metadata.create_all(c, tables=tables, checkfirst=True))
    async with AsyncSession(engine, expire_on_commit=False) as s:
        s.add(User(id=USER, email=f"{USER.hex}@import.test", hashed_password="x"))
        await s.flush()
        for pid in (PROJECT, OTHER):
            s.add(Project(id=pid, name=f"imp-{pid.hex[:6]}", owner_id=USER))
        await s.flush()
        boq = BOQ(project_id=PROJECT, name="Main")
        s.add(boq)
        await s.flush()
        s.add(Position(boq_id=boq.id, ordinal="01.01", description="Concrete slab on grade", unit="m2", quantity="0"))
        s.add(Position(boq_id=boq.id, ordinal="01.02", description="Interior doors", unit="pcs", quantity="0"))
        await s.commit()
        try:
            yield s
        finally:
            await s.rollback()
            await s.execute(delete(TakeoffMeasurement).where(TakeoffMeasurement.project_id.in_([PROJECT, OTHER])))
            await s.execute(delete(Project).where(Project.id.in_([PROJECT, OTHER])))
            await s.execute(delete(User).where(User.id == USER))
            await s.commit()
    await engine.dispose()


async def _preview(svc, mapping=None):
    return await svc.preview(
        project_id=PROJECT, filename="r.csv", data=CSV, mapping_raw=mapping or {"negative_as_deduction": True}
    )


async def _commit(svc, prev, conditions=None, **kw):
    return await svc.commit(
        project_id=PROJECT,
        user_id=str(USER),
        filename="r.csv",
        data=CSV,
        mapping_raw=prev["mapping"],
        conditions_raw=conditions or {},
        document_id=None,
        digest=prev["digest"],
        allow_duplicate=kw.get("allow_duplicate", False),
    )


@pytest.mark.asyncio
async def test_preview_suggests_mapping_and_boq_matches(session) -> None:
    prev = await _preview(TakeoffImportService(session))
    assert prev["mapping_suggested"] is True
    assert prev["stats"]["importable"] == 4
    assert prev["stats"]["skipped"] == 1  # the Total row
    names = {c["name"]: c for c in prev["conditions"]}
    assert [x["ordinal"] for x in names["Slab"]["boq_suggestions"]] == ["01.01"]
    assert [x["ordinal"] for x in names["Doors"]["boq_suggestions"]] == ["01.02"]
    assert names["Walls"]["boq_suggestions"] == []
    # nothing was written by a preview
    n = (
        await session.execute(
            select(func.count()).select_from(TakeoffMeasurement).where(TakeoffMeasurement.project_id == PROJECT)
        )
    ).scalar_one()
    assert n == 0


@pytest.mark.asyncio
async def test_commit_flags_rows_and_undo_removes_exactly_the_batch(session) -> None:
    svc = TakeoffImportService(session)
    # a pre-existing drawn measurement must survive an undo
    keep = TakeoffMeasurement(
        project_id=PROJECT,
        type="distance",
        group_name="Drawn",
        points=[{"x": 0, "y": 0}, {"x": 10, "y": 0}],
        measurement_value=1.0,
        measurement_unit="m",
    )
    session.add(keep)
    await session.flush()

    prev = await _preview(svc)
    pos = (await session.execute(select(Position.id).where(Position.ordinal == "01.01"))).scalar_one()
    res = await _commit(
        svc,
        prev,
        {
            "Slab": {"group": "Slabs", "color": "#112233", "boq_position_id": str(pos)},
            "Walls": {"color": "not-a-colour"},
        },
    )
    assert res["created"] == 4 and res["linked"] == 1
    assert res["totals"]["area"] == "43.25"  # deduction netted

    rows = (
        (
            await session.execute(
                select(TakeoffMeasurement).where(
                    TakeoffMeasurement.source == "table_import", TakeoffMeasurement.project_id == PROJECT
                )
            )
        )
        .scalars()
        .all()
    )
    assert len(rows) == 4
    by = {r.annotation or r.group_name: r for r in rows}
    slab = next(r for r in rows if r.group_name == "Slabs")
    assert slab.type == "area" and float(slab.measurement_value) == 45.25 and slab.measurement_unit == "m2"
    assert slab.points == [] and slab.group_color == "#112233" and slab.linked_boq_position_id == str(pos)
    assert slab.metadata_["measured_outside"] is True and slab.metadata_["floor"] == "L1"
    assert slab.metadata_["import"]["batch_id"] == res["batch_id"] and slab.metadata_["import"]["row"] == 3
    walls = next(r for r in rows if r.group_name == "Walls")
    assert walls.group_color is None and walls.type == "distance"
    doors = next(r for r in rows if r.group_name == "Doors")
    assert doors.type == "count" and doors.count_value == 8 and doors.page == 2
    opening = next(r for r in rows if r.group_name == "Opening")
    assert opening.is_deduction is True and float(opening.measurement_value) == 2.0
    assert by  # silence unused

    batches = await svc.batches(PROJECT)
    assert [b["rows"] for b in batches] == [4]

    undone = await svc.undo(PROJECT, res["batch_id"])
    assert undone["removed"] == 4 and undone["was_linked"] == 1
    left = (
        (await session.execute(select(TakeoffMeasurement.id).where(TakeoffMeasurement.project_id == PROJECT)))
        .scalars()
        .all()
    )
    assert left == [keep.id]
    with pytest.raises(HTTPException) as err:
        await svc.undo(PROJECT, res["batch_id"])
    assert err.value.status_code == 404


@pytest.mark.asyncio
async def test_digest_guard_duplicate_guard_and_foreign_position(session) -> None:
    svc = TakeoffImportService(session)
    prev = await _preview(svc)
    with pytest.raises(HTTPException) as err:  # mapping changed since the preview
        await svc.commit(
            project_id=PROJECT,
            user_id=str(USER),
            filename="r.csv",
            data=CSV,
            mapping_raw={**prev["mapping"], "skip_totals": False},
            conditions_raw={},
            document_id=None,
            digest=prev["digest"],
            allow_duplicate=False,
        )
    assert err.value.status_code == 409 and err.value.detail == "import_changed"
    with pytest.raises(HTTPException) as err:  # same bytes, different file than previewed
        await svc.commit(
            project_id=PROJECT,
            user_id=str(USER),
            filename="r.csv",
            data=CSV + b"Extra,Polygon,1,,1,,\n",
            mapping_raw=prev["mapping"],
            conditions_raw={},
            document_id=None,
            digest=prev["digest"],
            allow_duplicate=False,
        )
    assert err.value.detail == "import_changed"

    await _commit(svc, prev)
    prev2 = await _preview(svc)
    assert prev2["duplicate_of"] is not None
    with pytest.raises(HTTPException) as err:
        await _commit(svc, prev2)
    assert err.value.detail == "import_duplicate"
    assert (await _commit(svc, prev2, allow_duplicate=True))["created"] == 4

    # a position from another project cannot be linked
    other_boq = BOQ(project_id=OTHER, name="Other")
    session.add(other_boq)
    await session.flush()
    foreign = Position(boq_id=other_boq.id, ordinal="9", description="x", unit="m2", quantity="0")
    session.add(foreign)
    await session.flush()
    prev3 = await svc.preview(
        project_id=PROJECT,
        filename="r2.csv",
        data=CSV.replace(b"Walls", b"Walls2"),
        mapping_raw={"negative_as_deduction": True},
    )
    with pytest.raises(HTTPException) as err:
        await svc.commit(
            project_id=PROJECT,
            user_id=str(USER),
            filename="r2.csv",
            data=CSV.replace(b"Walls", b"Walls2"),
            mapping_raw=prev3["mapping"],
            conditions_raw={"Slab": {"boq_position_id": str(foreign.id)}},
            document_id=None,
            digest=prev3["digest"],
            allow_duplicate=False,
        )
    assert err.value.status_code == 404


@pytest.mark.asyncio
async def test_nothing_to_import_and_unknown_document(session) -> None:
    svc = TakeoffImportService(session)
    with pytest.raises(HTTPException) as err:
        await svc.preview(project_id=PROJECT, filename="x.csv", data=b"", mapping_raw=None)
    assert err.value.detail == "import_file:empty_file"
    prev = await _preview(svc)
    with pytest.raises(HTTPException) as err:
        await svc.commit(
            project_id=PROJECT,
            user_id=str(USER),
            filename="r.csv",
            data=CSV,
            mapping_raw=prev["mapping"],
            conditions_raw={},
            document_id=str(uuid.uuid4()),
            digest=prev["digest"],
            allow_duplicate=False,
        )
    assert err.value.status_code in (404, 422)


@pytest.mark.asyncio
async def test_endpoints_check_project_access(session, monkeypatch) -> None:
    seen = []

    async def deny(project_id, user_id, _s):
        seen.append(str(project_id))
        raise HTTPException(status_code=404, detail="Project not found")

    monkeypatch.setattr(io_router, "verify_project_access", deny)

    class _F:
        filename = "r.csv"

        async def read(self, _n=-1):
            return CSV

    for call in (
        io_router.import_preview(user_id=str(USER), session=session, project_id=str(OTHER), mapping="", file=_F()),
        io_router.import_batches(project_id=str(OTHER), user_id=str(USER), session=session),
        io_router.import_undo(batch_id=str(uuid.uuid4()), project_id=str(OTHER), user_id=str(USER), session=session),
    ):
        with pytest.raises(HTTPException) as err:
            await call
        assert err.value.status_code == 404
    assert seen == [str(OTHER)] * 3
    assert ti.MAX_FILE_BYTES > 0
