# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Carry 4D links from one model revision to the next, by element identity (design revisions).

A design revision is a new BIM model whose element rows get new ids, but each element keeps its
``element_key`` (:func:`element_identity.identity_key`). ``POST /schedules/{id}/model-carry/preview``
reports the scope diff between two models (added, removed, geometry changed) and, per activity,
how many of its ``bim_element_ids`` follow to the new model; ``POST /schedules/{id}/model-carry``
rewrites them. Ids that belong to neither model are left alone, so a second run changes nothing.
EAC rule links hold category predicates, not element ids, and need no carry.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Body, Depends
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from app.dependencies import CurrentUserId, RequirePermission, SessionDep
from app.modules.schedule.element_identity import identity_key
from app.modules.schedule.models import Activity
from app.modules.schedule.router_4d import _verify_model_in_project, _verify_schedule_access

design_carry_router = APIRouter(prefix="/schedules", tags=["4D Schedules"])

LIST_CAP = 500


class CarryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    from_model_id: uuid.UUID
    to_model_id: uuid.UUID


class CarryScope(BaseModel):
    added: list[str]
    removed: list[str]
    changed: list[str]
    added_count: int
    removed_count: int
    changed_count: int


class CarryActivity(BaseModel):
    activity_id: uuid.UUID
    activity_name: str
    carried: int
    removed_keys: list[str] = Field(default_factory=list)
    removed_count: int = 0


class CarryResponse(BaseModel):
    schedule_id: uuid.UUID
    from_model_id: uuid.UUID
    to_model_id: uuid.UUID
    applied: bool
    scope: CarryScope
    activities: list[CarryActivity]
    carried_total: int
    removed_total: int


class _Side:
    """One model: element id <-> identity key, plus the geometry hash per key."""

    def __init__(self, rows: list) -> None:
        self.key_by_id: dict[str, str] = {}
        self.id_by_key: dict[str, str] = {}
        self.hash_by_key: dict[str, str | None] = {}
        for eid, stable, props, ghash in rows:
            key = identity_key(stable, props)
            if not key:
                continue
            self.key_by_id[str(eid)] = key
            self.id_by_key[key] = str(eid)
            self.hash_by_key[key] = ghash


async def _side(session: SessionDep, model_id: uuid.UUID) -> _Side:
    from app.modules.bim_hub.models import BIMElement

    rows = (
        await session.execute(
            select(BIMElement.id, BIMElement.stable_id, BIMElement.properties, BIMElement.geometry_hash).where(
                BIMElement.model_id == model_id
            )
        )
    ).all()
    return _Side(list(rows))


def plan_carry(
    old: _Side, new: _Side, activities: list[tuple[uuid.UUID, str, list[str]]]
) -> tuple[CarryScope, list[CarryActivity], dict[uuid.UUID, list[str]]]:
    """Pure: scope diff, per-activity report and the new ``bim_element_ids`` of every activity that changes."""
    added = sorted(set(new.id_by_key) - set(old.id_by_key))
    removed = sorted(set(old.id_by_key) - set(new.id_by_key))
    changed = sorted(
        k for k in set(old.id_by_key) & set(new.id_by_key) if old.hash_by_key.get(k) != new.hash_by_key.get(k)
    )
    scope = CarryScope(
        added=added[:LIST_CAP],
        removed=removed[:LIST_CAP],
        changed=changed[:LIST_CAP],
        added_count=len(added),
        removed_count=len(removed),
        changed_count=len(changed),
    )
    report: list[CarryActivity] = []
    rewrites: dict[uuid.UUID, list[str]] = {}
    for aid, name, ids in activities:
        out: list[str] = []
        gone: list[str] = []
        carried = 0
        for eid in ids:
            key = old.key_by_id.get(eid)
            if key is None:
                out.append(eid)  # not an element of the old model: not ours to move
            elif key in new.id_by_key:
                out.append(new.id_by_key[key])
                carried += 1
            else:
                gone.append(key)
        if carried or gone:
            rewrites[aid] = list(dict.fromkeys(out))
            report.append(
                CarryActivity(
                    activity_id=aid,
                    activity_name=name,
                    carried=carried,
                    removed_keys=gone[:LIST_CAP],
                    removed_count=len(gone),
                )
            )
    return scope, report, rewrites


async def _run(
    session: SessionDep, schedule_id: uuid.UUID, user_id: str, body: CarryRequest, apply: bool
) -> CarryResponse:
    schedule = await _verify_schedule_access(session, schedule_id, user_id)
    await _verify_model_in_project(session, schedule, body.from_model_id)
    await _verify_model_in_project(session, schedule, body.to_model_id)
    old = await _side(session, body.from_model_id)
    new = await _side(session, body.to_model_id)
    acts = list(
        (
            await session.execute(
                select(Activity).where(Activity.schedule_id == schedule_id).order_by(Activity.sort_order)
            )
        )
        .scalars()
        .all()
    )
    by_id = {a.id: a for a in acts}
    scope, report, rewrites = plan_carry(
        old,
        new,
        [(a.id, a.name or "", [str(e) for e in (a.bim_element_ids or []) if isinstance(e, str)]) for a in acts],
    )
    if apply:
        for aid, ids in rewrites.items():
            by_id[aid].bim_element_ids = ids
        await session.commit()
    return CarryResponse(
        schedule_id=schedule_id,
        from_model_id=body.from_model_id,
        to_model_id=body.to_model_id,
        applied=apply,
        scope=scope,
        activities=report,
        carried_total=sum(r.carried for r in report),
        removed_total=sum(r.removed_count for r in report),
    )


@design_carry_router.post(
    "/{schedule_id}/model-carry/preview",
    response_model=CarryResponse,
    dependencies=[Depends(RequirePermission("schedule.read"))],
)
async def carry_preview(
    schedule_id: uuid.UUID, session: SessionDep, user_id: CurrentUserId, body: CarryRequest = Body(...)
) -> CarryResponse:
    return await _run(session, schedule_id, user_id, body, apply=False)


@design_carry_router.post(
    "/{schedule_id}/model-carry",
    response_model=CarryResponse,
    dependencies=[Depends(RequirePermission("schedule.update"))],
)
async def carry_apply(
    schedule_id: uuid.UUID, session: SessionDep, user_id: CurrentUserId, body: CarryRequest = Body(...)
) -> CarryResponse:
    return await _run(session, schedule_id, user_id, body, apply=True)
