# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Rule-based auto-linking of schedule activities to BIM elements (4D).

``POST /api/v2/schedules/{id}/autolink/preview`` reports, per activity, how
many elements a name-based rule would link (no writes).
``POST /api/v2/schedules/{id}/autolink`` applies it: each matched activity
gets its ``bim_element_ids`` (what the 4D viewer paints from) and an
``EacScheduleLink`` carrying the equivalent EAC predicate. Activities that
already pin elements are left alone, so a second run changes nothing.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field

from fastapi import APIRouter, Body, Depends
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from app.dependencies import CurrentUserId, RequirePermission, SessionDep
from app.modules.schedule.element_identity import category_text
from app.modules.schedule.models import Activity, EacScheduleLink
from app.modules.schedule.router_4d import _verify_model_in_project, _verify_schedule_access
from app.modules.schedule.service_4d import EacScheduleLinkService

autolink_router = APIRouter(prefix="/schedules", tags=["4D Schedules"])

# (kind, activity-name pattern, element-type pattern). Stems, not whole words,
# so "Walls", "Wände" and "стены" all hit.
_KINDS: list[tuple[str, re.Pattern[str], re.Pattern[str]]] = [
    (k, re.compile(a, re.I), re.compile(e, re.I))
    for k, a, e in (
        ("wall", r"wall|masonry|partition|wand|wände|mauer|стен|перегород", r"wall|curtain"),
        ("slab", r"slab|floor|deck|roof|decke|boden|dach|перекрыт|плит|кровл", r"slab|floor|roof|deck"),
        ("column", r"column|pillar|stütze|колонн", r"column"),
        ("beam", r"beam|girder|joist|träger|балк|ригел", r"beam|girder|joist|framing"),
        ("foundation", r"foundation|footing|pile|fundament|фундамент|свай", r"footing|foundation|pile"),
        ("ceiling", r"ceiling|потол", r"ceiling"),
        ("opening", r"door|window|glazing|tür|fenster|двер|окн|остеклен", r"door|window"),
        ("stair", r"stair|treppe|лестниц", r"stair|ramp"),
        (
            "mep",
            r"pipe|duct|hvac|plumbing|electrical|cabling|mep|rohr|kabel|труб|воздуховод|кабел",
            r"pipe|duct|cable|conduit|tray|flowsegment|sprinkler|terminal",
        ),
    )
]
_LEVEL_WORD = re.compile(
    r"(?:level|lvl|\bl|storey|story|этаж|ebene|\bog)\s*-?\s*(\d+)"
    r"|(\d+)\s*-?\s*\.?\s*(?:й|я|го|st|nd|rd|th)?\s*(?:этаж|floor|level|storey|ebene|og\b)",
    re.I,
)
_DIGITS = re.compile(r"-?\d+")
# Level words that carry no digit: design storeys are named "EG", "1.OG", "UG" (ground floor 0, basement -1).
_GROUND = re.compile(r"\b(?:eg|erdgeschoss|ground(?:\s+floor)?|rdc|партер)\b", re.I)
_BASEMENT = re.compile(r"\b(?:ug|kg|keller|untergeschoss|basement|подвал\w*)\b", re.I)


class AutolinkRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model_version_id: uuid.UUID
    activity_ids: list[uuid.UUID] | None = None


class AutolinkActivity(BaseModel):
    activity_id: uuid.UUID
    activity_name: str
    status: str  # matched | already_linked | no_rule | no_elements
    kinds: list[str] = Field(default_factory=list)
    levels: list[str] = Field(default_factory=list)
    matched_count: int = 0


class AutolinkTotals(BaseModel):
    activities: int
    will_link: int
    already_linked: int
    no_rule: int
    no_elements: int
    elements: int


class AutolinkResponse(BaseModel):
    schedule_id: uuid.UUID
    model_version_id: uuid.UUID
    applied: bool
    activities: list[AutolinkActivity]
    totals: AutolinkTotals


@dataclass(frozen=True)
class _El:
    id: str
    element_type: str
    storey: str | None
    ifc_class: str = ""
    stable_id: str = ""


@dataclass
class _Match:
    status: str
    kinds: list[str] = field(default_factory=list)
    levels: list[str] = field(default_factory=list)
    element_ids: list[str] = field(default_factory=list)
    element_types: list[str] = field(default_factory=list)


def _storey_number(storey: str) -> str | None:
    nums = _DIGITS.findall(storey)
    if nums:
        return str(int(nums[-1]))
    if _BASEMENT.search(storey):
        return "-1"
    return "0" if _GROUND.search(storey) else None


def _levels_in_name(name: str, storeys: list[str]) -> list[str] | None:
    """Storeys the activity name points at; ``None`` when it names no level."""
    low = name.casefold()
    hit = [s for s in storeys if len(s) > 1 and s.casefold() in low]
    nums = {str(int(a or b)) for a, b in _LEVEL_WORD.findall(name)}
    if _BASEMENT.search(name):
        nums.add("-1")
    if _GROUND.search(name):
        nums.add("0")
    if nums:
        hit += [s for s in storeys if s not in hit and _storey_number(s) in nums]
    if hit:
        return hit
    return [] if nums else None


class _Index:
    """Elements grouped once by (type, storey) so each activity costs O(groups), not O(elements)."""

    def __init__(self, elements: list[_El]) -> None:
        self.storeys = sorted({e.storey for e in elements if e.storey})
        # (element_type, ifc_class, storey): the rules read the category text, the EAC predicate the type.
        self.groups: dict[tuple[str, str, str | None], list[str]] = {}
        for e in elements:
            self.groups.setdefault((e.element_type, e.ifc_class, e.storey), []).append(e.id)


def match_activity(name: str, already_linked: bool, elements: list[_El] | _Index) -> _Match:
    if already_linked:
        return _Match("already_linked")
    kinds = [(k, e) for k, a, e in _KINDS if a.search(name)]
    if not kinds:
        return _Match("no_rule")
    index = elements if isinstance(elements, _Index) else _Index(elements)
    levels = _levels_in_name(name, index.storeys)
    level_set = None if levels is None else set(levels)
    ids: list[str] = []
    types: set[str] = set()
    for (etype, ifc, storey), group in index.groups.items():
        text = category_text(etype, ifc)
        if any(p.search(text) for _, p in kinds) and (level_set is None or storey in level_set):
            ids.extend(group)
            types.add(etype)
    kind_names = [k for k, _ in kinds]
    if not ids:
        return _Match("no_elements", kind_names, levels or [])
    return _Match("matched", kind_names, levels or [], ids, sorted(types))


def build_predicate(kinds: list[str], element_types: list[str], levels: list[str]) -> dict:
    """EAC rule body equivalent to the match (category, optionally narrowed by level)."""
    selector: dict = {"kind": "category", "values": element_types}
    if levels:
        selector = {"kind": "and", "children": [selector, {"kind": "level", "values": levels}]}
    return {
        "schema_version": "2.0",
        "name": f"autolink:{'+'.join(kinds)}",
        "output_mode": "boolean",
        "selector": selector,
    }


async def _load_elements(session: SessionDep, model_id: uuid.UUID) -> list[_El]:
    from app.modules.bim_hub.models import BIMElement

    rows = (
        await session.execute(
            select(
                BIMElement.id,
                BIMElement.element_type,
                BIMElement.storey,
                BIMElement.stable_id,
                BIMElement.properties["ifc_class"].as_string().label("ifc_class"),
            ).where(BIMElement.model_id == model_id)
        )
    ).all()
    return [
        _El(str(r.id), r.element_type or "", r.storey, ifc_class=r.ifc_class or "", stable_id=r.stable_id or "")
        for r in rows
    ]


#: Header words of an explicit element-GUID column in a schedule sheet (normalised labels).
GUID_HEADERS = frozenset(
    {
        "ifc guid",
        "ifc globalid",
        "globalid",
        "global id",
        "guid",
        "bim guid",
        "bim guids",
        "element guid",
        "element guids",
    }
)
_GUID_SPLIT = re.compile(r"[;,\s|]+")


def split_guids(text: str) -> list[str]:
    """Element GUIDs listed in one sheet cell, de-duplicated in order."""
    return list(dict.fromkeys(t for t in _GUID_SPLIT.split(text.strip()) if t))


def explicit_guids(metadata: object) -> list[str]:
    guids = metadata.get("bim_guids") if isinstance(metadata, dict) else None
    return [str(g) for g in guids] if isinstance(guids, list) else []


async def offer_autolink(session: SessionDep, schedule_id: uuid.UUID, user_id: str) -> dict | None:
    """Preview of the rule-based autolink against the project's newest model, for an import response.

    ``None`` when the project has no model to link to. Nothing is written.
    """
    from app.modules.bim_hub.models import BIMModel

    schedule = await _verify_schedule_access(session, schedule_id, user_id)
    model_id = (
        await session.execute(
            select(BIMModel.id)
            .where(BIMModel.project_id == schedule.project_id, BIMModel.status == "active")
            .order_by(BIMModel.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if model_id is None:
        return None
    result = await _run(session, schedule_id, user_id, AutolinkRequest(model_version_id=model_id), apply=False)
    return {"model_version_id": str(model_id), **result.totals.model_dump()}


async def _run(
    session: SessionDep,
    schedule_id: uuid.UUID,
    user_id: str,
    body: AutolinkRequest,
    apply: bool,
) -> AutolinkResponse:
    schedule = await _verify_schedule_access(session, schedule_id, user_id)
    await _verify_model_in_project(session, schedule, body.model_version_id)

    stmt = select(Activity).where(Activity.schedule_id == schedule_id).order_by(Activity.sort_order, Activity.name)
    activities = list((await session.execute(stmt)).scalars().all())
    if body.activity_ids is not None:
        wanted = set(body.activity_ids)
        activities = [a for a in activities if a.id in wanted]
    loaded = await _load_elements(session, body.model_version_id)
    by_guid = {e.stable_id: e.id for e in loaded if e.stable_id}
    elements = _Index(loaded)
    linked_tasks = set(
        (
            await session.execute(
                select(EacScheduleLink.task_id).where(EacScheduleLink.task_id.in_([a.id for a in activities]))
            )
        )
        .scalars()
        .all()
    )

    service = EacScheduleLinkService(session)
    user_uuid = uuid.UUID(user_id) if user_id else None
    out: list[AutolinkActivity] = []
    distinct: set[str] = set()
    for act in activities:
        pinned = bool(list(act.bim_element_ids or [])) or act.id in linked_tasks
        guids = explicit_guids(act.metadata_)
        if guids and not pinned:
            hit = [by_guid[g] for g in guids if g in by_guid]
            m = _Match("matched", ["guid"], [], hit) if hit else _Match("no_elements", ["guid"])
        else:
            m = match_activity(act.name or "", pinned, elements)
        if apply and m.status == "matched":
            act.bim_element_ids = m.element_ids
            if m.kinds == ["guid"]:
                distinct.update(m.element_ids)
                out.append(
                    AutolinkActivity(
                        activity_id=act.id,
                        activity_name=act.name or "",
                        status=m.status,
                        kinds=m.kinds,
                        matched_count=len(m.element_ids),
                    )
                )
                continue
            await service.create(
                task_id=act.id,
                rule_id=None,
                predicate_json=build_predicate(m.kinds, m.element_types, m.levels),
                mode="partial_match",
                updated_by_user_id=user_uuid,
                model_version_id=body.model_version_id,
            )
        distinct.update(m.element_ids)
        out.append(
            AutolinkActivity(
                activity_id=act.id,
                activity_name=act.name or "",
                status=m.status,
                kinds=m.kinds,
                levels=m.levels,
                matched_count=len(m.element_ids),
            )
        )
    if apply:
        await session.commit()

    def count(status: str) -> int:
        return sum(1 for a in out if a.status == status)

    return AutolinkResponse(
        schedule_id=schedule_id,
        model_version_id=body.model_version_id,
        applied=apply,
        activities=out,
        totals=AutolinkTotals(
            activities=len(out),
            will_link=count("matched"),
            already_linked=count("already_linked"),
            no_rule=count("no_rule"),
            no_elements=count("no_elements"),
            elements=len(distinct),
        ),
    )


@autolink_router.post(
    "/{schedule_id}/autolink/preview",
    response_model=AutolinkResponse,
    dependencies=[Depends(RequirePermission("schedule.read"))],
)
async def autolink_preview(
    schedule_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId,
    body: AutolinkRequest = Body(...),
) -> AutolinkResponse:
    return await _run(session, schedule_id, user_id, body, apply=False)


@autolink_router.post(
    "/{schedule_id}/autolink",
    response_model=AutolinkResponse,
    dependencies=[Depends(RequirePermission("schedule.update"))],
)
async def autolink_apply(
    schedule_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId,
    body: AutolinkRequest = Body(...),
) -> AutolinkResponse:
    return await _run(session, schedule_id, user_id, body, apply=True)
