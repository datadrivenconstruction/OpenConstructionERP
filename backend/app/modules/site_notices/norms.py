# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Optional link to a norms registry for the clause a remark cites.

When a ``norms_registry`` module is installed, a remark can cite a clause from
it: :func:`search` finds clauses and :func:`cite` returns the printed reference
of one. The registry is imported softly; without it :func:`available` is False,
:func:`search` returns nothing and a remark keeps its free-text reference.

The adapter accepts either a service API (``search_clauses`` / ``search`` and
``cite_clause`` / ``cite`` in ``norms_registry.service``) or, failing that, the
registry's ``NormClause`` / ``NormDocument`` models read directly.
"""

from __future__ import annotations

import importlib
import inspect
import logging
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)

__all__ = ["Citation", "available", "cite", "search"]

_PACKAGE = "app.modules.norms_registry"


@dataclass(frozen=True)
class Citation:
    """A clause as a remark prints it."""

    clause_id: str
    reference: str
    title: str = ""
    document_code: str = ""

    def as_dict(self) -> dict[str, str]:
        return {
            "clause_id": self.clause_id,
            "reference": self.reference,
            "title": self.title,
            "document_code": self.document_code,
        }


def _module(name: str) -> Any | None:
    try:
        return importlib.import_module(f"{_PACKAGE}.{name}")
    except Exception:  # noqa: BLE001 - absent or broken registry means no registry
        return None


def available() -> bool:
    """Whether a norms registry is installed in this process."""
    return _module("models") is not None or _module("service") is not None


def _fn(mod: Any, *names: str) -> Any | None:
    for name in names:
        fn = getattr(mod, name, None) if mod is not None else None
        if callable(fn):
            return fn
    return None


async def _call(fn: Any, *args: Any, **kwargs: Any) -> Any:
    accepted = inspect.signature(fn).parameters
    if not any(p.kind is inspect.Parameter.VAR_KEYWORD for p in accepted.values()):
        kwargs = {k: v for k, v in kwargs.items() if k in accepted}
    result = fn(*args, **kwargs)
    return await result if inspect.isawaitable(result) else result


def _as_citation(row: Any) -> Citation | None:
    get = row.get if isinstance(row, dict) else lambda k, d=None: getattr(row, k, d)
    clause_id = get("clause_id") or get("id")
    if not clause_id:
        return None
    code = str(get("document_code") or get("code") or "")
    number = str(get("number") or get("clause_number") or "")
    reference = str(get("reference") or get("citation") or " ".join(x for x in (code, number) if x)).strip()
    return Citation(str(clause_id), reference or str(get("title") or ""), str(get("title") or ""), code)


async def _search_models(session: Any, query: str, country: str | None, limit: int) -> list[Citation]:
    models = _module("models")
    clause_cls = getattr(models, "NormClause", None)
    doc_cls = getattr(models, "NormDocument", None)
    if clause_cls is None or doc_cls is None:
        return []
    from sqlalchemy import or_, select

    like = f"%{query.strip()}%"
    stmt = (
        select(clause_cls, doc_cls.code)
        .join(doc_cls, doc_cls.id == clause_cls.document_id)
        .where(or_(clause_cls.number.ilike(like), clause_cls.title.ilike(like), doc_cls.code.ilike(like)))
        .limit(limit)
    )
    if country:
        stmt = stmt.where(doc_cls.country == country.upper())
    rows = (await session.execute(stmt)).all()
    return [Citation(str(c.id), f"{code} {c.number}".strip(), c.title or "", code or "") for c, code in rows]


async def search(session: Any, query: str, *, country: str | None = None, limit: int = 20) -> list[Citation]:
    """Clauses matching *query*; empty without a registry. Never raises."""
    if not query or not query.strip():
        return []
    try:
        fn = _fn(_module("service"), "search_clauses", "search")
        if fn is not None:
            rows = await _call(fn, session, query, country=country, limit=limit, q=query)
            items = getattr(rows, "items", rows) or []
            return [c for c in (_as_citation(r) for r in items) if c is not None][:limit]
        return await _search_models(session, query, country, limit)
    except Exception:  # noqa: BLE001 - a registry failure degrades to free text
        logger.warning("site_notices: norms registry search failed", exc_info=True)
        return []


async def cite(session: Any, clause_id: str) -> Citation | None:
    """The printed reference of one clause, or ``None`` (no registry, unknown id)."""
    if not clause_id:
        return None
    try:
        fn = _fn(_module("service"), "cite_clause", "cite")
        if fn is not None:
            return _as_citation(await _call(fn, session, clause_id))
        models = _module("models")
        clause_cls = getattr(models, "NormClause", None)
        doc_cls = getattr(models, "NormDocument", None)
        if clause_cls is None or doc_cls is None:
            return None
        import uuid

        clause = await session.get(clause_cls, uuid.UUID(str(clause_id)))
        if clause is None:
            return None
        doc = await session.get(doc_cls, clause.document_id)
        code = getattr(doc, "code", "") or ""
        reference = f"{code} {clause.number}".strip()
        api_cite = _fn(_module("api"), "cite")
        if api_cite is not None:
            # The registry prints a citation in its country's convention (edition, "clause"/"п.").
            reference = str(await _call(api_cite, session, clause.id) or reference)
        return Citation(str(clause.id), reference, clause.title or "", code)
    except Exception:  # noqa: BLE001 - a registry failure degrades to free text
        logger.warning("site_notices: norms registry cite failed", exc_info=True)
        return None
