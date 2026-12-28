# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Requirement specification API.

Every route lives under ``/projects/{project_id}/...`` and awaits ``verify_project_access``; a row of
another project answers 404. Releasing needs ``requirement_spec.manage``, everything else that writes
needs ``requirement_spec.edit``.
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Response, UploadFile

from app.core.content_disposition import attachment_disposition
from app.core.i18n import get_locale
from app.core.paper_size import resolve_paper_size
from app.core.regional_format import project_country
from app.dependencies import CurrentUserId, RequirePermission, SessionDep, verify_project_access
from app.modules.projects.models import Project
from app.modules.requirement_spec import rules
from app.modules.requirement_spec.boq_links import search_items
from app.modules.requirement_spec.boq_source import read_boq
from app.modules.requirement_spec.errors import RequirementSpecError
from app.modules.requirement_spec.feed import KINDS, BadCursor, change_feed
from app.modules.requirement_spec.impact import MAX_REQUIREMENTS, change_impact
from app.modules.requirement_spec.messages import translate
from app.modules.requirement_spec.schemas import (
    ArticleCreate,
    ArticlePatch,
    BoqItemLink,
    BoqSource,
    ElementQuery,
    ImpactQuery,
    ProfileActive,
    ProfileCreate,
    ReleaseCheck,
    ReleaseCreate,
    ResolutionAction,
    SourceCheck,
    SourceIngest,
    TargetCreate,
    VerificationCreate,
)
from app.modules.requirement_spec.service import (
    RequirementSpecService,
    finding_dict,
    profile_dict,
    release_dict,
    source_dict,
    verification_dict,
)
from app.modules.requirement_spec.sheet import render_sheet
from app.modules.requirement_spec.xlsx_source import MAX_BYTES, read_xlsx
from app.modules.users.models import User

router = APIRouter(tags=["requirement_spec"])

READ = Depends(RequirePermission("requirement_spec.read"))
EDIT = Depends(RequirePermission("requirement_spec.edit"))
MANAGE = Depends(RequirePermission("requirement_spec.manage"))


async def _run[T](awaitable: Any) -> T:
    """Turn a :class:`RequirementSpecError` into the documented HTTP error."""
    try:
        return await awaitable
    except RequirementSpecError as exc:
        message = translate(f"requirement_spec.errors.{exc.code}", locale=get_locale() or "en")
        raise HTTPException(status_code=exc.status_code, detail=exc.as_detail(message)) from exc


def _uid(user_id: str) -> uuid.UUID:
    return uuid.UUID(str(user_id))


def _target_dict(t: Any) -> dict[str, Any]:
    return {
        "id": str(t.id),
        "article_id": str(t.article_id),
        "requirement_id": str(t.requirement_id),
        "selector_kind": t.selector_kind,
        "selector_ref": t.selector_ref,
        "link_source": t.link_source,
        "confidence": float(t.confidence) if t.confidence is not None else None,
        "confirmed": t.confirmed_by is not None,
    }


async def _svc(project_id: uuid.UUID, user_id: str, session: Any) -> RequirementSpecService:
    await verify_project_access(project_id, user_id, session)
    return RequirementSpecService(session)


# ── source profiles and sources ────────────────────────────────────────────


@router.get("/projects/{project_id}/profiles", dependencies=[READ])
async def list_profiles(project_id: uuid.UUID, session: SessionDep, user_id: CurrentUserId) -> dict[str, Any]:
    svc = await _svc(project_id, user_id, session)
    return {"items": [profile_dict(p) for p in await svc.profiles(project_id)]}


@router.post("/projects/{project_id}/profiles", dependencies=[EDIT], status_code=201)
async def create_profile(
    project_id: uuid.UUID, body: ProfileCreate, session: SessionDep, user_id: CurrentUserId
) -> dict[str, Any]:
    svc = await _svc(project_id, user_id, session)
    return profile_dict(await _run(svc.create_profile(project_id, _uid(user_id), **body.model_dump())))


@router.patch("/projects/{project_id}/profiles/{profile_id}", dependencies=[EDIT])
async def set_profile_active(
    project_id: uuid.UUID, profile_id: uuid.UUID, body: ProfileActive, session: SessionDep, user_id: CurrentUserId
) -> dict[str, Any]:
    svc = await _svc(project_id, user_id, session)
    return profile_dict(await _run(svc.set_profile_active(project_id, profile_id, body.is_active, _uid(user_id))))


@router.get("/projects/{project_id}/sources", dependencies=[READ])
async def list_sources(project_id: uuid.UUID, session: SessionDep, user_id: CurrentUserId) -> dict[str, Any]:
    svc = await _svc(project_id, user_id, session)
    items = [source_dict(s) for s in await svc.sources(project_id)]
    return {"items": items, "findings": [finding_dict(f) for f in rules.source_findings(items)]}


@router.post("/projects/{project_id}/sources/ingest", dependencies=[EDIT])
async def ingest_source(
    project_id: uuid.UUID, body: SourceIngest, session: SessionDep, user_id: CurrentUserId
) -> dict[str, Any]:
    svc = await _svc(project_id, user_id, session)
    return await _run(svc.ingest_source(project_id, _uid(user_id), **body.model_dump()))


@router.post("/projects/{project_id}/sources/parse-xlsx", dependencies=[EDIT])
async def parse_xlsx_source(
    project_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId,
    file: UploadFile = File(...),
    profile_code: str = Form(default=""),
    sheet: str | None = Form(default=None),
) -> dict[str, Any]:
    """Read one sheet of an .xlsx into rows for the preview; nothing is stored until the ingest."""
    svc = await _svc(project_id, user_id, session)
    content = await file.read(MAX_BYTES + 1)
    known: list[str] = []
    if profile_code:
        profile = await svc.repo.profile_by_code(project_id, profile_code)
        if profile is not None:
            known = [str(c) for c in ((profile.mapping or {}).get("columns") or {}).values()]

    async def _parse() -> Any:
        return read_xlsx(content, known_columns=known, sheet=sheet or None)

    parsed = await _run(_parse())
    return {
        "sheet": parsed.sheet,
        "sheets": parsed.sheets,
        "header_row": parsed.header_row,
        "columns": parsed.columns,
        "rows": parsed.rows,
        "row_numbers": parsed.row_numbers,
        "truncated": parsed.truncated,
        "source_hash": parsed.source_hash,
    }


@router.post(
    "/projects/{project_id}/sources/parse-boq",
    dependencies=[EDIT, Depends(RequirePermission("boq.read"))],
)
async def parse_boq_source(
    project_id: uuid.UUID, body: BoqSource, session: SessionDep, user_id: CurrentUserId
) -> dict[str, Any]:
    """Read a bill of quantities into rows for the preview; only technical text, never rates or totals."""
    await _svc(project_id, user_id, session)
    return await _run(read_boq(session, project_id, body.boq_id))


@router.post("/projects/{project_id}/sources/check", dependencies=[EDIT])
async def check_source(
    project_id: uuid.UUID, body: SourceCheck, session: SessionDep, user_id: CurrentUserId
) -> dict[str, Any]:
    svc = await _svc(project_id, user_id, session)
    return source_dict(await _run(svc.check_source(project_id, body.profile_code, body.source_ref, body.source_hash)))


@router.post("/projects/{project_id}/sources/{source_id}/review", dependencies=[EDIT])
async def review_source(
    project_id: uuid.UUID, source_id: uuid.UUID, session: SessionDep, user_id: CurrentUserId
) -> dict[str, Any]:
    svc = await _svc(project_id, user_id, session)
    return source_dict(await _run(svc.review_source(project_id, source_id, _uid(user_id))))


# ── articles and targets ───────────────────────────────────────────────────


@router.get("/projects/{project_id}/articles", dependencies=[READ])
async def list_articles(project_id: uuid.UUID, session: SessionDep, user_id: CurrentUserId) -> dict[str, Any]:
    svc = await _svc(project_id, user_id, session)
    items = [
        {
            "id": str(a.id),
            "code": a.code,
            "title": a.title,
            "article_kind": a.article_kind,
            "status": a.status,
            "released_version": a.released_version,
        }
        for a in await svc.articles(project_id)
    ]
    return {"items": items, "total": len(items)}


@router.post("/projects/{project_id}/articles", dependencies=[EDIT], status_code=201)
async def create_article(
    project_id: uuid.UUID, body: ArticleCreate, session: SessionDep, user_id: CurrentUserId
) -> dict[str, Any]:
    svc = await _svc(project_id, user_id, session)
    article = await _run(svc.create_article(project_id, _uid(user_id), **body.model_dump()))
    return await _run(svc.article_view(project_id, article.id))


@router.get("/projects/{project_id}/articles/{article_id}", dependencies=[READ])
async def get_article(
    project_id: uuid.UUID, article_id: uuid.UUID, session: SessionDep, user_id: CurrentUserId
) -> dict[str, Any]:
    svc = await _svc(project_id, user_id, session)
    return await _run(svc.article_view(project_id, article_id))


@router.patch("/projects/{project_id}/articles/{article_id}", dependencies=[EDIT])
async def patch_article(
    project_id: uuid.UUID, article_id: uuid.UUID, body: ArticlePatch, session: SessionDep, user_id: CurrentUserId
) -> dict[str, Any]:
    svc = await _svc(project_id, user_id, session)
    await _run(svc.patch_article(project_id, article_id, body.model_dump(exclude_unset=True), _uid(user_id)))
    return await _run(svc.article_view(project_id, article_id))


@router.post("/projects/{project_id}/articles/{article_id}/targets", dependencies=[EDIT], status_code=201)
async def link_target(
    project_id: uuid.UUID, article_id: uuid.UUID, body: TargetCreate, session: SessionDep, user_id: CurrentUserId
) -> dict[str, Any]:
    svc = await _svc(project_id, user_id, session)
    return _target_dict(await _run(svc.link_target(project_id, article_id, _uid(user_id), **body.model_dump())))


@router.post("/projects/{project_id}/targets/{target_id}/confirm", dependencies=[EDIT])
async def confirm_target(
    project_id: uuid.UUID, target_id: uuid.UUID, session: SessionDep, user_id: CurrentUserId
) -> dict[str, Any]:
    svc = await _svc(project_id, user_id, session)
    return _target_dict(await _run(svc.confirm_target(project_id, target_id, _uid(user_id))))


@router.delete("/projects/{project_id}/targets/{target_id}", dependencies=[EDIT], status_code=204)
async def remove_target(
    project_id: uuid.UUID, target_id: uuid.UUID, session: SessionDep, user_id: CurrentUserId
) -> None:
    svc = await _svc(project_id, user_id, session)
    await _run(svc.remove_target(project_id, target_id, _uid(user_id)))


# ── BOQ items of the article's requirements ────────────────────────────────


@router.get(
    "/projects/{project_id}/boq-items",
    dependencies=[READ, Depends(RequirePermission("boq.read"))],
)
async def search_boq_items(
    project_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId,
    q: str = Query(default="", max_length=200),
) -> dict[str, Any]:
    """BOQ items to link a requirement to: code, wording, unit and bill, never rates or quantities."""
    await _svc(project_id, user_id, session)
    return await search_items(session, project_id, q)


@router.post(
    "/projects/{project_id}/articles/{article_id}/boq-links",
    dependencies=[EDIT, Depends(RequirePermission("boq.read"))],
    status_code=201,
)
async def link_boq_item(
    project_id: uuid.UUID, article_id: uuid.UUID, body: BoqItemLink, session: SessionDep, user_id: CurrentUserId
) -> dict[str, Any]:
    svc = await _svc(project_id, user_id, session)
    await _run(svc.link_boq_item(project_id, article_id, body.requirement_id, body.position_id, _uid(user_id)))
    return await _run(svc.article_view(project_id, article_id))


@router.delete(
    "/projects/{project_id}/articles/{article_id}/boq-links/{requirement_id}/{position_id}",
    dependencies=[EDIT],
    status_code=204,
)
async def unlink_boq_item(
    project_id: uuid.UUID,
    article_id: uuid.UUID,
    requirement_id: uuid.UUID,
    position_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId,
) -> None:
    svc = await _svc(project_id, user_id, session)
    await _run(svc.unlink_boq_item(project_id, article_id, requirement_id, position_id, _uid(user_id)))


@router.get("/projects/{project_id}/articles/{article_id}/findings", dependencies=[READ])
async def article_findings(
    project_id: uuid.UUID, article_id: uuid.UUID, session: SessionDep, user_id: CurrentUserId
) -> dict[str, Any]:
    svc = await _svc(project_id, user_id, session)
    view = await _run(svc.article_view(project_id, article_id))
    return {"findings": view["findings"], "source_findings": view["source_findings"]}


@router.post("/projects/{project_id}/resolve", dependencies=[READ])
async def resolve_element(
    project_id: uuid.UUID, body: ElementQuery, session: SessionDep, user_id: CurrentUserId
) -> dict[str, Any]:
    """The article specifications that apply to one element, by element key or by IFC class and GUID."""
    svc = await _svc(project_id, user_id, session)
    return await _run(svc.resolve_element(project_id, body.model_dump(exclude_none=True)))


@router.post("/projects/{project_id}/impact", dependencies=[READ])
async def requirement_impact(
    project_id: uuid.UUID, body: ImpactQuery, session: SessionDep, user_id: CurrentUserId
) -> dict[str, Any]:
    """Articles, release state, verifications and BOQ items touched by changing the given requirements."""
    await _svc(project_id, user_id, session)
    return await change_impact(session, project_id, body.requirement_ids[:MAX_REQUIREMENTS])


@router.get("/projects/{project_id}/changes", dependencies=[READ])
async def requirement_changes(
    project_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId,
    cursor: str | None = Query(default=None, max_length=100),
    limit: int = Query(default=100, ge=1, le=500),
    kind: list[str] | None = Query(default=None),
) -> dict[str, Any]:
    """Released specifications and verifications since ``cursor``, oldest first; poll with ``next_cursor``."""
    await _svc(project_id, user_id, session)
    kinds = tuple(k for k in (kind or KINDS) if k in KINDS)
    try:
        return await change_feed(session, project_id, cursor, limit, kinds)
    except BadCursor as exc:
        raise HTTPException(status_code=422, detail={"code": "bad_cursor"}) from exc


@router.get("/projects/{project_id}/resolution", dependencies=[READ])
async def resolution_queue(project_id: uuid.UUID, session: SessionDep, user_id: CurrentUserId) -> dict[str, Any]:
    """Requirements whose elements are ambiguous, only suggested, missing, or set aside as not applicable."""
    svc = await _svc(project_id, user_id, session)
    return await svc.resolution_queue(project_id)


@router.post("/projects/{project_id}/requirements/{requirement_id}/resolution", dependencies=[EDIT])
async def resolve_requirement(
    project_id: uuid.UUID,
    requirement_id: uuid.UUID,
    body: ResolutionAction,
    session: SessionDep,
    user_id: CurrentUserId,
) -> dict[str, Any]:
    svc = await _svc(project_id, user_id, session)
    return await _run(svc.resolve_requirement(project_id, requirement_id, _uid(user_id), **body.model_dump()))


# ── releases and verification ──────────────────────────────────────────────


@router.post("/projects/{project_id}/articles/{article_id}/release", dependencies=[MANAGE], status_code=201)
async def release_article(
    project_id: uuid.UUID, article_id: uuid.UUID, body: ReleaseCreate, session: SessionDep, user_id: CurrentUserId
) -> dict[str, Any]:
    svc = await _svc(project_id, user_id, session)
    return release_dict(await _run(svc.release_article(project_id, article_id, _uid(user_id), body.note)))


@router.get("/projects/{project_id}/releases/{release_id}", dependencies=[READ])
async def get_release(
    project_id: uuid.UUID, release_id: uuid.UUID, session: SessionDep, user_id: CurrentUserId
) -> dict[str, Any]:
    svc = await _svc(project_id, user_id, session)
    return await _run(svc.release_view(project_id, release_id))


@router.get("/projects/{project_id}/releases/{release_id}/sheet.pdf", response_class=Response, dependencies=[READ])
async def release_sheet_pdf(
    project_id: uuid.UUID, release_id: uuid.UUID, session: SessionDep, user_id: CurrentUserId
) -> Response:
    """The specification sheet of one release for a workshop or subcontractor: frozen lines, no prices."""
    svc = await _svc(project_id, user_id, session)
    data = await _run(svc.release_sheet(project_id, release_id))
    project = await session.get(Project, project_id)
    reader = await session.get(User, _uid(user_id))
    locale = get_locale() or "en"
    pdf = render_sheet(
        data,
        project_name=project.name if project is not None else "",
        country=project_country(project),
        page_size=resolve_paper_size(
            getattr(reader, "paper_size", None), getattr(project, "country_code", None) if project else None
        ),
        locale=locale,
    )
    name = f"specification-{data['article_code']}-v{data['version_no']}.pdf"
    return Response(
        content=pdf,
        media_type="application/pdf",
        headers={"Content-Disposition": attachment_disposition(name), "Content-Language": locale},
    )


@router.get("/projects/{project_id}/articles/{article_id}/verifications", dependencies=[READ])
async def list_verifications(
    project_id: uuid.UUID, article_id: uuid.UUID, session: SessionDep, user_id: CurrentUserId
) -> dict[str, Any]:
    svc = await _svc(project_id, user_id, session)
    return {"items": [verification_dict(v) for v in await _run(svc.verifications(project_id, article_id))]}


@router.post("/projects/{project_id}/articles/{article_id}/verifications", dependencies=[EDIT], status_code=201)
async def record_verification(
    project_id: uuid.UUID, article_id: uuid.UUID, body: VerificationCreate, session: SessionDep, user_id: CurrentUserId
) -> dict[str, Any]:
    svc = await _svc(project_id, user_id, session)
    return verification_dict(
        await _run(svc.record_verification(project_id, article_id, _uid(user_id), **body.model_dump()))
    )


@router.post("/projects/{project_id}/articles/{article_id}/check", dependencies=[EDIT])
async def check_release(
    project_id: uuid.UUID, article_id: uuid.UUID, body: ReleaseCheck, session: SessionDep, user_id: CurrentUserId
) -> dict[str, Any]:
    """Evaluate the current release against measured values and record the results as verifications."""
    svc = await _svc(project_id, user_id, session)
    return await _run(svc.check_release(project_id, article_id, _uid(user_id), body.actuals))
