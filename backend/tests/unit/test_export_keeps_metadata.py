"""Metadata survives a project bundle and a backup round trip."""

from __future__ import annotations

import io
import json
import uuid
import zipfile

import pytest
import pytest_asyncio
from sqlalchemy import inspect, select

from app.modules.backup.service import (
    deserialize_row,
    get_backup_registry,
    restore_backup_data,
    serialize_row,
)
from app.modules.boq.models import BOQ, Position
from app.modules.projects.bundle_export import export_bundle
from app.modules.projects.bundle_import import import_bundle
from app.modules.projects.file_manager_schemas import ExportOptions
from app.modules.projects.models import Project
from app.modules.quality_concept.models import CommissioningStageDef
from app.modules.users.models import User
from tests._pg import transactional_session

PROJECT_META = {"client_ref": "A-17", "tags": ["x", "y"]}
CHILD_META = {
    "note": "kept",
    "nested": {"n": 1},
    "boq_image": {"width": 4, "thumb_path": "/etc/passwd"},
}
CHILD_META_IMPORTED = {"note": "kept", "nested": {"n": 1}, "boq_image": {"width": 4}}
DAMAGED = "MetaData()"


@pytest_asyncio.fixture
async def session():
    async with transactional_session(disable_fks=True) as s:
        yield s


async def _seed(session, project_meta):
    user = User(id=uuid.uuid4(), email=f"{uuid.uuid4().hex}@example.com", hashed_password="x", full_name="U")
    session.add(user)
    project = Project(id=uuid.uuid4(), name="Tower", owner_id=user.id, currency="EUR", metadata_=project_meta)
    boq = BOQ(id=uuid.uuid4(), project_id=project.id, name="Main")
    position = Position(
        id=uuid.uuid4(),
        boq_id=boq.id,
        ordinal="01",
        description="Concrete",
        unit="m3",
        quantity="1",
        unit_rate="2",
        total="2",
        metadata_=CHILD_META,
    )
    session.add_all([project, boq, position])
    await session.flush()
    return user, project, boq, position


async def _bundle(session, project) -> bytes:
    return await export_bundle(session, str(project.id), project.name, "EUR", None, ExportOptions())


def _damage(raw: bytes) -> bytes:
    """Rewrite every metadata value the way the faulty export wrote it."""
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(raw)) as src, zipfile.ZipFile(out, "w") as dst:
        for name in src.namelist():
            body = src.read(name)
            if name.endswith(".json") and name != "manifest.json":
                rows = json.loads(body)
                if isinstance(rows, list):
                    for row in rows:
                        if "metadata" in row:
                            row["metadata"] = DAMAGED
                    body = json.dumps(rows).encode()
            dst.writestr(name, body)
    return out.getvalue()


async def _imported(session, project_id):
    session.expire_all()
    pid = uuid.UUID(project_id)
    project_meta = (await session.execute(select(Project.metadata_).where(Project.id == pid))).scalar_one()
    stmt = select(Position.metadata_).join(BOQ, BOQ.id == Position.boq_id).where(BOQ.project_id == pid)
    return project_meta, (await session.execute(stmt)).scalar_one()


@pytest.mark.asyncio
async def test_bundle_round_trip_keeps_metadata(session):
    _, project, _, _ = await _seed(session, {**PROJECT_META, "demo_id": "seed"})

    result = await import_bundle(session, await _bundle(session, project), mode="new_project")

    assert await _imported(session, result.project_id) == (PROJECT_META, CHILD_META_IMPORTED)
    assert not [w for w in result.warnings if "metadata" in w]


@pytest.mark.asyncio
async def test_damaged_bundle_imports_without_metadata_and_says_so(session):
    _, project, _, _ = await _seed(session, PROJECT_META)
    raw = _damage(await _bundle(session, project))

    result = await import_bundle(session, raw, mode="new_project")

    assert await _imported(session, result.project_id) == ({}, {})
    warned = sorted(w.split(":")[0] for w in result.warnings if "metadata was not stored" in w)
    assert warned == ["boqs", "positions", "projects"]


async def _backup_then_restore(session, *, damaged: bool):
    user, project, boq, position = await _seed(session, PROJECT_META)
    keys = {cls: key for key, _label, cls in get_backup_registry().table_defs}
    data = {keys[type(r)]: [json.loads(json.dumps(serialize_row(r), default=str))] for r in (project, boq, position)}
    if damaged:
        for rows in data.values():
            rows[0]["metadata"] = DAMAGED
    project_id, owner = str(project.id), str(user.id)
    for row in (position, boq, project):
        await session.delete(row)
        await session.flush()
    session.expunge_all()

    imported, _skipped, warnings = await restore_backup_data(
        session, user_id=owner, manifest={}, data=data, mode="merge"
    )

    assert imported["positions"] == 1
    return await _imported(session, project_id), warnings


@pytest.mark.asyncio
async def test_backup_round_trip_keeps_metadata(session):
    stored, warnings = await _backup_then_restore(session, damaged=False)

    assert stored == (PROJECT_META, CHILD_META_IMPORTED)
    assert not [w for w in warnings if "metadata" in w]


@pytest.mark.asyncio
async def test_damaged_backup_restores_without_metadata_and_says_so(session):
    stored, warnings = await _backup_then_restore(session, damaged=True)

    assert stored == ({}, {})
    assert len([w for w in warnings if "metadata was not stored" in w]) == 3


@pytest.mark.asyncio
async def test_a_backup_that_lost_the_stage_order_still_restores_the_stages(session):
    user, project, _, _ = await _seed(session, PROJECT_META)
    keys = {cls: key for key, _label, cls in get_backup_registry().table_defs}
    stages = [
        CommissioningStageDef(id=uuid.uuid4(), project_id=project.id, code=code, order=0)
        for code in ("PRE", "FUN", "ACC")
    ]
    records = [{**json.loads(json.dumps(serialize_row(s), default=str)), "sort_order": None} for s in stages]
    key = keys[CommissioningStageDef]

    imported, skipped, warnings = await restore_backup_data(
        session, user_id=str(user.id), manifest={}, data={key: records}, mode="merge"
    )

    assert (imported[key], skipped.get(key, 0)) == (3, 0)
    stmt = select(CommissioningStageDef.code).order_by(CommissioningStageDef.order)
    assert list((await session.execute(stmt)).scalars()) == ["PRE", "FUN", "ACC"]
    assert [w for w in warnings if "sort_order" in w]


def _renamed_columns():
    return [
        (cls, attr, col)
        for _key, _label, cls in get_backup_registry().table_defs
        for attr, col in inspect(cls).columns.items()
        if attr != col.key
    ]


def test_every_renamed_column_is_exported_and_read_back():
    renamed = _renamed_columns()
    assert {col.key for _cls, _attr, col in renamed} >= {"metadata", "sort_order", "pass"}
    for cls, attr, col in renamed:
        value = {"k": "v"} if col.key in {"metadata", "settings", "details"} else 3
        data = serialize_row(cls(**{attr: value}))
        assert data[col.key] == value, f"{cls.__name__}.{attr}"
        assert getattr(deserialize_row(cls, data), attr) == value, f"{cls.__name__}.{attr}"


def test_null_from_an_old_archive_leaves_a_required_column_to_its_default():
    for cls, attr, col in _renamed_columns():
        if col.nullable:
            continue
        assert attr not in inspect(deserialize_row(cls, {col.key: None})).dict, f"{cls.__name__}.{attr}"
