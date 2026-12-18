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
from app.modules.dwg_takeoff.models import DwgAnnotation, DwgDrawing, DwgDrawingVersion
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
        DwgDrawing.__table__,
        DwgDrawingVersion.__table__,
        DwgAnnotation.__table__,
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
        project_id=PROJECT,
        filename="r.csv",
        data=CSV,
        mapping_raw=mapping or {"negative_as_deduction": True},
        user_id=str(USER),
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


BIG_ROWS = 20_500  # above the former 20k cap


def _big_csv(n: int = BIG_ROWS) -> bytes:
    lines = ["Subject,Type,Page,Area (m2)"]
    lines += [f"Slab {i % 7},Polygon,{1 + i % 4},{i % 500}.5" for i in range(n)]
    return chr(10).join([*lines, ""]).encode()


@pytest.mark.asyncio
async def test_large_import_parses_once_commits_in_chunks_and_undoes_as_one(session, monkeypatch) -> None:
    from app.modules.takeoff import import_cache, io_import_service

    import_cache.clear()
    calls = {"read": 0, "parse": 0}
    real_read, real_parse = ti.read_tables, ti.parse_rows

    def counting_read(*a, **k):
        calls["read"] += 1
        return real_read(*a, **k)

    def counting_parse(*a, **k):
        calls["parse"] += 1
        return real_parse(*a, **k)

    monkeypatch.setattr(ti, "read_tables", counting_read)
    monkeypatch.setattr(ti, "parse_rows", counting_parse)
    monkeypatch.setattr(io_import_service, "INSERT_CHUNK", 1000)
    data = _big_csv()
    svc = TakeoffImportService(session)
    keep = TakeoffMeasurement(
        project_id=PROJECT, type="distance", group_name="Drawn", points=[], measurement_value=1.0, measurement_unit="m"
    )
    session.add(keep)
    await session.flush()

    prev = await svc.preview(project_id=PROJECT, filename="big.csv", data=data, mapping_raw=None, user_id=str(USER))
    assert prev["stats"]["importable"] == BIG_ROWS
    assert prev["over_limit"] is False
    assert (calls["read"], calls["parse"]) == (1, 1)

    job = str(uuid.uuid4())
    res = await svc.commit(
        project_id=PROJECT,
        user_id=str(USER),
        filename="big.csv",
        data=data,
        mapping_raw=prev["mapping"],
        conditions_raw={},
        document_id=None,
        digest=prev["digest"],
        allow_duplicate=False,
        job_id=job,
    )
    # the commit reused the preview's read and parse
    assert (calls["read"], calls["parse"]) == (1, 1)
    assert res["created"] == BIG_ROWS
    assert import_cache.get_progress(str(USER), job) == {"done": BIG_ROWS, "total": BIG_ROWS, "state": "done"}
    assert import_cache.get_progress("someone-else", job) is None

    total = (
        await session.execute(
            select(func.count()).select_from(TakeoffMeasurement).where(TakeoffMeasurement.source == "table_import")
        )
    ).scalar_one()
    assert total == BIG_ROWS
    batches = await svc.batches(PROJECT)
    assert [(b["batch_id"], b["rows"]) for b in batches] == [(res["batch_id"], BIG_ROWS)]
    assert batches[0]["file_name"] == "big.csv"

    undone = await svc.undo(PROJECT, res["batch_id"])
    assert undone["removed"] == BIG_ROWS
    left = (
        (await session.execute(select(TakeoffMeasurement.id).where(TakeoffMeasurement.project_id == PROJECT)))
        .scalars()
        .all()
    )
    assert left == [keep.id]  # only the drawn measurement survives


@pytest.mark.asyncio
async def test_cache_is_per_user_and_a_changed_mapping_reparses_only_the_rows(session, monkeypatch) -> None:
    from app.modules.takeoff import import_cache

    import_cache.clear()
    calls = {"read": 0, "parse": 0}
    real_read, real_parse = ti.read_tables, ti.parse_rows
    monkeypatch.setattr(
        ti, "read_tables", lambda *a, **k: (calls.__setitem__("read", calls["read"] + 1), real_read(*a, **k))[1]
    )
    monkeypatch.setattr(
        ti, "parse_rows", lambda *a, **k: (calls.__setitem__("parse", calls["parse"] + 1), real_parse(*a, **k))[1]
    )
    svc = TakeoffImportService(session)
    data = _big_csv(300)
    kw = {"project_id": PROJECT, "filename": "b.csv", "data": data}
    first = await svc.preview(**kw, mapping_raw=None, user_id="u1")
    await svc.preview(**kw, mapping_raw=first["mapping"], user_id="u1")  # same mapping: pure cache hit
    assert (calls["read"], calls["parse"]) == (1, 1)
    tweaked = dict(first["mapping"], default_page=3)
    await svc.preview(**kw, mapping_raw=tweaked, user_id="u1")  # new mapping: parse again, no re-read
    assert (calls["read"], calls["parse"]) == (1, 2)
    await svc.preview(**kw, mapping_raw=first["mapping"], user_id="u2")  # another user never sees u1's cache
    assert calls["read"] == 2
