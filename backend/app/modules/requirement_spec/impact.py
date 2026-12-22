# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
"""What a change to a requirement touches: articles, their releases, verifications and BOQ items (#603).

Read-only. The BOQ side gives item code, wording and unit only, never rates or totals, like the BOQ source.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.boq.models import BOQ, Position
from app.modules.requirement_spec import resolver
from app.modules.requirement_spec.models import Article, Release, Target, Verification
from app.modules.requirement_spec.repository import RequirementSpecRepository
from app.modules.requirements.models import RequirementPositionLink

MAX_REQUIREMENTS = 200


def _release_state(article: Article, current: Release | None, spec_hash: str) -> str:
    if current is None:
        return "none"
    return "current" if current.snapshot_hash == spec_hash else "stale"


async def change_impact(
    session: AsyncSession, project_id: uuid.UUID, requirement_ids: list[uuid.UUID]
) -> dict[str, Any]:
    """Per requirement: the articles that apply it, whether each release is still the live spec, open verifications
    and linked BOQ items. A requirement of another project is reported as unknown, never as empty."""
    repo = RequirementSpecRepository(session)
    ids = list(dict.fromkeys(requirement_ids))[:MAX_REQUIREMENTS]
    found = await repo.requirements(project_id, ids)
    targets = (
        (
            await session.execute(
                select(Target).where(Target.project_id == project_id, Target.requirement_id.in_(list(found)))
            )
        )
        .scalars()
        .all()
        if found
        else []
    )
    article_ids = {t.article_id for t in targets}
    articles = {
        a.id: a
        for a in (
            (
                await session.execute(
                    select(Article).where(Article.project_id == project_id, Article.id.in_(article_ids))
                )
            )
            .scalars()
            .all()
            if article_ids
            else []
        )
    }
    spec_state: dict[uuid.UUID, str] = {}
    for aid, art in articles.items():
        ts = [
            {
                "id": t.id,
                "requirement_id": t.requirement_id,
                "selector_kind": t.selector_kind,
                "selector_ref": t.selector_ref,
                "link_source": t.link_source,
                "confidence": None,
                "confirmed": t.confirmed_by is not None,
            }
            for t in await repo.targets(aid)
        ]
        reqs = await repo.requirements(project_id, [t["requirement_id"] for t in ts])
        by_id = {
            rid: {
                k: getattr(r, k, "")
                for k in (
                    "id",
                    "entity",
                    "attribute",
                    "constraint_type",
                    "constraint_value",
                    "unit",
                    "category",
                    "priority",
                    "verification_method",
                    "source_ref",
                )
            }
            for rid, r in reqs.items()
        }
        lines = resolver.spec_lines(by_id, ts)
        current = next((r for r in await repo.releases(aid) if r.status == "current"), None)
        spec_state[aid] = _release_state(art, current, resolver.spec_hash(art.attributes or {}, lines))
    verifs = (
        (
            await session.execute(
                select(Verification).where(
                    Verification.project_id == project_id, Verification.requirement_id.in_(list(found))
                )
            )
        )
        .scalars()
        .all()
        if found
        else []
    )
    links = (
        (
            await session.execute(
                select(RequirementPositionLink.requirement_id, Position.ordinal, Position.description, Position.unit)
                .join(Position, Position.id == RequirementPositionLink.position_id)
                .join(BOQ, BOQ.id == Position.boq_id)
                .where(BOQ.project_id == project_id, RequirementPositionLink.requirement_id.in_(list(found)))
            )
        ).all()
        if found
        else []
    )
    items = []
    for rid in ids:
        if rid not in found:
            items.append({"requirement_id": str(rid), "known": False})
            continue
        arts = sorted({t.article_id for t in targets if t.requirement_id == rid}, key=lambda a: articles[a].code)
        items.append(
            {
                "requirement_id": str(rid),
                "known": True,
                "articles": [
                    {
                        "id": str(a),
                        "code": articles[a].code,
                        "title": articles[a].title,
                        "released_version": articles[a].released_version,
                        "release_state": spec_state[a],
                    }
                    for a in arts
                ],
                "verifications": [
                    {"article_id": str(v.article_id), "outcome": v.outcome, "method": v.method}
                    for v in verifs
                    if v.requirement_id == rid
                ],
                "boq_items": [{"ordinal": o, "description": d, "unit": u} for r, o, d, u in links if r == rid],
            }
        )
    return {
        "items": items,
        "articles_to_rerelease": sorted(
            {a["code"] for i in items for a in i.get("articles", []) if a["release_state"] != "none"}
        ),
    }
