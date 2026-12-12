"""Federation names are unique per project (trimmed, case-insensitive): 409 on create and rename."""

import os
import uuid

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.database import Base

from app.modules.bim_hub.models import BIMFederation, BIMFederationModel, BIMModel
from app.modules.bim_hub.schemas import FederationCreate, FederationUpdate
from app.modules.bim_hub.service import BIMHubService


@pytest_asyncio.fixture
async def session():
    # PostgreSQL is the only supported database; everything is rolled back afterwards.
    engine = create_async_engine(os.environ["DATABASE_URL"])
    conn = await engine.connect()
    trans = await conn.begin()
    await conn.run_sync(
        lambda c: Base.metadata.create_all(
            c, tables=[BIMModel.__table__, BIMFederation.__table__, BIMFederationModel.__table__], checkfirst=True
        )
    )
    async with AsyncSession(bind=conn, expire_on_commit=False, join_transaction_mode="create_savepoint") as s:
        yield s
    await trans.rollback()
    await conn.close()
    await engine.dispose()


async def test_create_duplicate_name_409(session: AsyncSession) -> None:
    svc = BIMHubService(session)
    pid = uuid.uuid4()
    await svc.create_federation(FederationCreate(project_id=pid, name="Tower"))
    with pytest.raises(HTTPException) as exc:
        await svc.create_federation(FederationCreate(project_id=pid, name="  tower "))
    assert exc.value.status_code == 409
    # Same name in another project is fine.
    await svc.create_federation(FederationCreate(project_id=uuid.uuid4(), name="Tower"))


async def test_rename_to_existing_409_but_own_name_ok(session: AsyncSession) -> None:
    svc = BIMHubService(session)
    pid = uuid.uuid4()
    a = await svc.create_federation(FederationCreate(project_id=pid, name="A"))
    await svc.create_federation(FederationCreate(project_id=pid, name="B"))
    with pytest.raises(HTTPException) as exc:
        await svc.update_federation(a.id, FederationUpdate(name="b"))
    assert exc.value.status_code == 409
    await svc.update_federation(a.id, FederationUpdate(name="a"))
