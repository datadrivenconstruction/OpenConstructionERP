# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Clause search: PostgreSQL full text plus clause-number lookup.

* Full text: the query is turned into one constant ``tsquery`` that ORs an
  accent-folded ``simple`` query with a stemmed query per language present,
  so the GIN index on ``search_vector`` serves it whatever the clause language.
* Clause numbers: ``5.2.3`` finds that clause and ranks its children next;
  ``EN 1992-1-1 4.4`` narrows the number to documents whose code matches;
  with ``pg_trgm`` installed a near miss (``5.23``) is found by similarity.
* Highlights are computed on the final page only, with the clause's own
  configuration, and mark matches with ``\\u0002`` ... ``\\u0003`` so the
  client can render them without trusting HTML from imported text.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass

from sqlalchemy import Float, String, and_, cast, func, literal_column, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.text_search import fold_text
from app.modules.norms_registry.models import LANGUAGE_CONFIGS, NormClause, NormDocument, _config_case
from app.modules.norms_registry.numbering import is_clause_number, normalize_number

MARK_START = "\u0002"
MARK_STOP = "\u0003"
_HEADLINE_OPTIONS = f"StartSel={MARK_START}, StopSel={MARK_STOP}, MaxWords=30, MinWords=12, MaxFragments=2"

_TRGM: bool | None = None


async def trgm_available(session: AsyncSession) -> bool:
    """True when pg_trgm is installed; cached for the process."""
    global _TRGM
    if _TRGM is None:
        try:
            row = await session.execute(text("SELECT 1 FROM pg_extension WHERE extname = 'pg_trgm'"))
            _TRGM = row.first() is not None
        except Exception:
            _TRGM = False
    return _TRGM


def reset_trgm_probe() -> None:
    """Forget the cached pg_trgm probe (tests, or after an operator installs it)."""
    global _TRGM
    _TRGM = None


def _regconfig(name: str):  # type: ignore[no-untyped-def]
    # Names come from LANGUAGE_CONFIGS only, never from the caller.
    return literal_column(f"'{name}'::regconfig")


def build_tsquery(query: str, languages: Iterable[str]):  # type: ignore[no-untyped-def]
    """``simple(folded) || <stemmed per language>``; a constant, so GIN applies."""
    tsq = func.websearch_to_tsquery(_regconfig("simple"), fold_text(query))
    for config in sorted({LANGUAGE_CONFIGS[lang] for lang in languages if lang in LANGUAGE_CONFIGS}):
        tsq = tsq.op("||")(func.websearch_to_tsquery(_regconfig(config), query))
    return tsq


@dataclass
class Filters:
    """What the caller narrows the search to."""

    visible: object
    countries: list[str] | None = None
    discipline: str | None = None
    current_only: bool = False
    document_ids: set[uuid.UUID] | None = None


@dataclass
class Hit:
    """One ranked clause id with how it matched."""

    clause_id: uuid.UUID
    rank: float
    match: str


def _apply(stmt, filters: Filters):  # type: ignore[no-untyped-def]
    stmt = stmt.where(filters.visible)
    if filters.countries:
        stmt = stmt.where(NormDocument.country.in_(filters.countries))
    if filters.current_only:
        stmt = stmt.where(NormDocument.status == "current")
    if filters.document_ids is not None:
        stmt = stmt.where(NormDocument.id.in_(filters.document_ids or {uuid.UUID(int=0)}))
    if filters.discipline:
        stmt = stmt.where(
            or_(
                NormClause.discipline == filters.discipline,
                cast(NormDocument.disciplines, String).like(f'%"{filters.discipline}"%'),
            )
        )
    return stmt


def _split_code_and_number(query: str) -> tuple[str | None, str | None]:
    """``"EN 1992-1-1 4.4"`` -> ``("EN 1992-1-1", "4.4")``; ``"5.2"`` -> ``(None, "5.2")``."""
    value = query.strip()
    if is_clause_number(value):
        return None, normalize_number(value)
    head, _, tail = value.rpartition(" ")
    if head and is_clause_number(tail):
        return head.strip(), normalize_number(tail)
    return None, None


async def _number_hits(session: AsyncSession, query: str, filters: Filters, k: int) -> list[Hit]:
    code, number = _split_code_and_number(query)
    if number is None:
        return []
    base = select(NormClause.id, NormClause.number, NormClause.depth).join(
        NormDocument, NormDocument.id == NormClause.document_id
    )
    if code:
        # lower() leaves non-ASCII alone on a C-locale cluster, so the raw spelling is tried too
        base = base.where(
            or_(NormDocument.code.like(f"%{code}%"), func.lower(NormDocument.code).like(f"%{code.lower()}%"))
        )
    conditions = [NormClause.number == number, NormClause.number.like(f"{number}.%")]
    use_trgm = await trgm_available(session)
    if use_trgm:
        conditions.append(func.similarity(NormClause.number, number) > 0.5)
    stmt = _apply(base.where(or_(*conditions)), filters).limit(k * 3)
    hits: list[Hit] = []
    for clause_id, clause_number, depth in (await session.execute(stmt)).all():
        if clause_number == number:
            hits.append(Hit(clause_id, 100.0, "number"))
        elif clause_number.startswith(f"{number}."):
            hits.append(Hit(clause_id, 60.0 - depth, "number_child"))
        else:
            hits.append(Hit(clause_id, 30.0, "number_similar"))
    return hits


async def _text_hits(session: AsyncSession, query: str, languages: list[str], filters: Filters, k: int) -> list[Hit]:
    tsq = build_tsquery(query, languages)
    rank = cast(func.ts_rank_cd(NormClause.search_vector, tsq, 1), Float)
    stmt = (
        select(NormClause.id, rank.label("rank"))
        .join(NormDocument, NormDocument.id == NormClause.document_id)
        .where(NormClause.search_vector.op("@@")(tsq))
    )
    stmt = _apply(stmt, filters).order_by(rank.desc(), NormClause.sort_key).limit(k)
    return [Hit(cid, float(r) * 10.0, "text") for cid, r in (await session.execute(stmt)).all()]


async def search_clause_ids(
    session: AsyncSession, query: str, *, languages: list[str], filters: Filters, k: int
) -> list[Hit]:
    """Merge number and text hits; a clause keeps its best rank."""
    best: dict[uuid.UUID, Hit] = {}
    for hit in [
        *await _number_hits(session, query, filters, k),
        *await _text_hits(session, query, languages, filters, k),
    ]:
        if hit.clause_id not in best or hit.rank > best[hit.clause_id].rank:
            best[hit.clause_id] = hit
    return sorted(best.values(), key=lambda h: -h.rank)[:k]


async def headlines(
    session: AsyncSession, clause_ids: list[uuid.UUID], query: str, languages: list[str]
) -> dict[uuid.UUID, str]:
    """Marked excerpts for the final page only."""
    if not clause_ids:
        return {}
    config = literal_column(_config_case(f"{NormClause.__tablename__}.language"))
    source = func.concat_ws(" — ", NormClause.title, func.coalesce(NormClause.body, NormClause.summary))
    folded = build_tsquery(query, languages)
    stmt = select(
        NormClause.id,
        func.ts_headline(config, source, folded, _HEADLINE_OPTIONS),
        func.ts_headline(
            _regconfig("simple"), func.translate(func.lower(source), *_fold_args()), folded, _HEADLINE_OPTIONS
        ),
    ).where(and_(NormClause.id.in_(clause_ids)))
    out: dict[uuid.UUID, str] = {}
    for clause_id, stemmed, folded_text in (await session.execute(stmt)).all():
        out[clause_id] = (
            stemmed if MARK_START in (stemmed or "") or MARK_START not in (folded_text or "") else folded_text
        )
    return out


def _fold_args() -> tuple[str, str]:
    from app.core.text_search import FOLD_FROM, FOLD_TO

    return FOLD_FROM, FOLD_TO


__all__ = [
    "MARK_START",
    "MARK_STOP",
    "Filters",
    "Hit",
    "build_tsquery",
    "headlines",
    "reset_trgm_probe",
    "search_clause_ids",
    "trgm_available",
]
