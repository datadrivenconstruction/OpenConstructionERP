# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Document naming masks of a project: storage, resolution per folder, the upload check and compliance.

:func:`get_naming_rules` is the one read of "which mask applies here": the
project's mask, or the nearest folder up the tree that has its own. Every entry
point that stores a file name (upload, revision, sheet split, resumable
completion, rename, filing into a folder) reaches :func:`evaluate` through
``core.cde_naming``; container codes reach :func:`container_checker` through the
existing container-code hook. Warn mode lets a name through and records a
``FileNamingViolation`` (rule set ``naming_mask``); block mode refuses it with 422.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.events import publish_after_commit
from app.modules.cde.models import CdeNamingRule, CdeSettings, DocumentContainer
from app.modules.cde.naming import (
    NAMING_MODES,
    NamingScheme,
    check_name,
    preset,
    preset_for_country,
    preset_scheme,
    scheme_errors,
)

logger = logging.getLogger(__name__)

PROJECT_SCOPE = "project"
RULE_SET = "naming_mask"
CHECKER_NAME = "cde.naming_mask"
#: How deep a folder chain is followed looking for an override; folder trees are shallow.
_MAX_FOLDER_DEPTH = 32


@dataclass
class NamingRules:
    """The mask in force at one place of a project."""

    mode: str
    scheme: NamingScheme | None
    preset_id: str | None
    #: ``project`` or ``folder``: where the mask came from.
    source: str
    #: The folder whose override applies (``None`` for the project's own mask).
    folder_id: uuid.UUID | None
    #: The folder whose mode applies when it differs from where the mask came from.
    mode_source: str = PROJECT_SCOPE

    @property
    def active(self) -> bool:
        return self.mode != "off" and self.scheme is not None

    def covers(self, file_kind: str) -> bool:
        return self.active and self.scheme is not None and file_kind in self.scheme.applies_to

    def as_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "active": self.active,
            "preset_id": self.preset_id,
            "source": self.source,
            "mode_source": self.mode_source,
            "folder_id": str(self.folder_id) if self.folder_id else None,
            "scheme": self.scheme.model_dump(mode="json") if self.scheme else None,
            "mask": self.scheme.mask_text() if self.scheme else None,
        }


def _scheme_of(row: CdeNamingRule | None) -> NamingScheme | None:
    if row is None or not row.scheme:
        return None
    try:
        return NamingScheme.model_validate(row.scheme)
    except Exception:
        # A stored mask that no longer parses must not take uploads down with it.
        logger.warning("cde naming: stored mask of %s:%s does not parse", row.project_id, row.scope_key)
        return None


async def _rows(session: AsyncSession, project_id: uuid.UUID) -> dict[str, CdeNamingRule]:
    stmt = select(CdeNamingRule).where(CdeNamingRule.project_id == project_id)
    return {r.scope_key: r for r in (await session.execute(stmt)).scalars().all()}


async def _folder_chain(session: AsyncSession, project_id: uuid.UUID, folder_id: uuid.UUID) -> list[uuid.UUID]:
    """The folder and its ancestors, nearest first; a folder of another project yields nothing."""
    from app.modules.documents.models import DocumentFolder

    rows = (
        await session.execute(
            select(DocumentFolder.id, DocumentFolder.parent_id).where(DocumentFolder.project_id == project_id)
        )
    ).all()
    parent = {fid: pid for fid, pid in rows}
    chain: list[uuid.UUID] = []
    current: uuid.UUID | None = folder_id
    while current is not None and current in parent and current not in chain and len(chain) < _MAX_FOLDER_DEPTH:
        chain.append(current)
        current = parent[current]
    return chain


async def get_naming_rules(
    session: AsyncSession, project_id: uuid.UUID, folder_id: uuid.UUID | None = None
) -> NamingRules:
    """The naming mask in force for a project, or for one folder of it.

    The nearest folder up the tree with its own mask wins; a folder row without a
    mask only changes the mode. Without any row the project has no mask (mode off).
    Callers (upload checks, validation rules, the AI naming helpers) read this and
    never the table, so overrides resolve one way everywhere.
    """
    rows = await _rows(session, project_id)
    project_row = rows.get(PROJECT_SCOPE)
    mode = (project_row.mode if project_row else None) or "off"
    scheme = _scheme_of(project_row)
    preset_id = project_row.preset_id if project_row else None
    source, mode_source, from_folder = PROJECT_SCOPE, PROJECT_SCOPE, None
    if folder_id is not None and len(rows) > 1:
        mode_found = scheme_found = False
        for fid in await _folder_chain(session, project_id, folder_id):
            row = rows.get(str(fid))
            if row is None:
                continue
            if not scheme_found and row.scheme:
                own = _scheme_of(row)
                if own is not None:
                    scheme, preset_id, source, from_folder = own, row.preset_id, "folder", fid
                    scheme_found = True
            if not mode_found and row.mode:
                mode, mode_source = row.mode, str(fid)
                mode_found = True
            if mode_found and scheme_found:
                break
    return NamingRules(
        mode=mode,
        scheme=scheme,
        preset_id=preset_id,
        source=source,
        folder_id=from_folder,
        mode_source=mode_source,
    )


async def _with_orgs(session: AsyncSession, project_id: uuid.UUID, rules: NamingRules) -> NamingRules:
    """The rules with the project organisations' originator codes (evaluation only, never stored)."""
    from app.modules.cde.organisations import with_org_codes

    return await with_org_codes(session, project_id, rules)


async def effective_rules(
    session: AsyncSession, project_id: uuid.UUID, folder_id: uuid.UUID | None = None
) -> NamingRules:
    """The mask a name is actually checked against here, organisation codes included."""
    return await _with_orgs(session, project_id, await get_naming_rules(session, project_id, folder_id))


# ── the checks behind core.cde_naming ────────────────────────────────────


async def evaluate(
    session: AsyncSession,
    project_id: uuid.UUID,
    filename: str,
    folder_id: uuid.UUID | None,
    file_kind: str,
) -> dict[str, Any] | None:
    """The verdict on one file name, or ``None`` when no mask covers this kind of file here."""
    rules = await _with_orgs(session, project_id, await get_naming_rules(session, project_id, folder_id))
    if not rules.covers(file_kind) or rules.scheme is None:
        return None
    result = check_name(rules.scheme, filename, has_extension=file_kind != "container")
    return {
        **result,
        "mode": rules.mode,
        "source": rules.source,
        "folder_id": str(rules.folder_id) if rules.folder_id else None,
        "preset_id": rules.preset_id,
    }


def _violation_codes(verdict: dict[str, Any]) -> list[str]:
    codes = []
    for v in verdict.get("violations") or []:
        codes.append(f"{v.get('code')}:{v['field']}" if v.get("field") else str(v.get("code")))
    return codes or ["naming_mask_invalid"]


async def record(
    session: AsyncSession,
    project_id: uuid.UUID,
    file_kind: str,
    file_id: str,
    filename: str,
    verdict: dict[str, Any],
) -> None:
    """Warn mode: keep one violation row per flagged file; a name that now fits clears its row."""
    try:
        from app.modules.file_references.models import FileNamingViolation
    except ImportError:  # pragma: no cover - file references pruned
        return
    if file_kind == "container":
        return
    stmt = select(FileNamingViolation).where(
        FileNamingViolation.project_id == project_id,
        FileNamingViolation.file_kind == file_kind,
        FileNamingViolation.file_id == file_id,
    )
    row = (await session.execute(stmt)).scalar_one_or_none()
    if verdict.get("valid"):
        if row is not None and row.rule_set == RULE_SET:
            await session.delete(row)
            await session.flush()
        return
    if verdict.get("mode") != "warn":
        return
    codes = _violation_codes(verdict)
    summary = verdict.get("suggestion") or codes[0]
    if row is None:
        row = FileNamingViolation(
            project_id=project_id,
            rule_set=RULE_SET,
            file_kind=file_kind,
            file_id=file_id,
            filename=filename[:255],
            violation_codes=codes,
            summary=summary,
        )
        session.add(row)
    else:
        if sorted(row.violation_codes or []) != sorted(codes):
            row.acknowledged_at = None
            row.acknowledged_by_id = None
        row.rule_set = RULE_SET
        row.filename = filename[:255]
        row.violation_codes = codes
        row.summary = summary
    await session.flush()
    publish_after_commit(
        session,
        "cde.naming.violation_recorded",
        {
            "project_id": str(project_id),
            "file_kind": file_kind,
            "file_id": file_id,
            "filename": filename,
            "violations": codes,
            "suggestion": verdict.get("suggestion"),
        },
        source_module="oe_cde",
    )


async def container_checker(
    session: AsyncSession, project_id: uuid.UUID, code: str, parts: dict[str, Any]
) -> list[dict[str, Any]]:
    """The container-code hook: a blocking mask that covers containers refuses a code it rejects."""
    verdict = await evaluate(session, project_id, code, None, "container")
    if verdict is None or verdict["valid"] or verdict["mode"] != "block":
        return []
    out = []
    for v in verdict["violations"]:
        out.append({**v, "source": "naming_mask", "suggestion": verdict.get("suggestion")})
    return out


def register_naming_hooks() -> None:
    """Wire the mask into core's file-name and container-code checks (idempotent)."""
    from app.core.cde_naming import register_container_code_checker, register_document_name_checker

    register_document_name_checker(CHECKER_NAME, evaluate, record)
    register_container_code_checker(CHECKER_NAME, container_checker, defers=True)


# ── settings ─────────────────────────────────────────────────────────────


def _parse_scheme(body: dict[str, Any] | None) -> NamingScheme:
    try:
        scheme = NamingScheme.model_validate(body or {})
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={
                "code": "naming_scheme_invalid",
                "message_key": "cde.naming.errors.scheme_invalid",
                "errors": [str(exc)],
            },
        ) from exc
    errors = scheme_errors(scheme)
    if errors:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={
                "code": "naming_scheme_invalid",
                "message_key": "cde.naming.errors.scheme_invalid",
                "errors": errors,
            },
        )
    return scheme


def _check_mode(mode: str | None, *, allow_none: bool) -> None:
    if mode is None and allow_none:
        return
    if mode not in NAMING_MODES:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={"code": "naming_mode_invalid", "message_key": "cde.naming.errors.mode_invalid"},
        )


async def _project_country(session: AsyncSession, project_id: uuid.UUID) -> str | None:
    try:
        from app.modules.projects.models import Project

        return (
            await session.execute(select(Project.country_code).where(Project.id == project_id))
        ).scalar_one_or_none()
    except Exception:  # pragma: no cover - defensive
        return None


async def project_settings(session: AsyncSession, project_id: uuid.UUID) -> dict[str, Any]:
    """The project's mask as stored, plus the preset a project of its country would start from."""
    rows = await _rows(session, project_id)
    row = rows.get(PROJECT_SCOPE)
    rules = await get_naming_rules(session, project_id)
    return {
        **rules.as_dict(),
        "configured": row is not None,
        "suggested_preset_id": preset_for_country(await _project_country(session, project_id)),
        "folder_overrides": [
            {
                "folder_id": r.scope_key,
                "mode": r.mode,
                "preset_id": r.preset_id,
                "has_scheme": bool(r.scheme),
            }
            for key, r in rows.items()
            if key != PROJECT_SCOPE
        ],
    }


async def _settings_row(session: AsyncSession, project_id: uuid.UUID) -> CdeSettings | None:
    return (await session.execute(select(CdeSettings).where(CdeSettings.project_id == project_id))).scalar_one_or_none()


async def save_project_rules(
    session: AsyncSession,
    project_id: uuid.UUID,
    *,
    mode: str,
    preset_id: str | None,
    scheme: dict[str, Any] | None,
    user_id: str | None,
) -> NamingRules:
    """Set the project's mask and mode; with no scheme given the preset's own mask is copied."""
    _check_mode(mode, allow_none=False)
    if scheme is None:
        if not preset_id or preset(preset_id) is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail={"code": "naming_preset_unknown", "message_key": "cde.naming.errors.preset_unknown"},
            )
        parsed = preset_scheme(preset_id)
    else:
        parsed = _parse_scheme(scheme)
    rows = await _rows(session, project_id)
    row = rows.get(PROJECT_SCOPE)
    if row is None:
        row = CdeNamingRule(project_id=project_id, scope_key=PROJECT_SCOPE)
        session.add(row)
    row.mode = mode
    row.preset_id = preset_id or "custom"
    row.scheme = parsed.model_dump(mode="json")
    row.updated_by = user_id
    # The wizard's free-text convention now mirrors the structured mask.
    settings = await _settings_row(session, project_id)
    if settings is not None:
        settings.naming_convention = parsed.mask_text()[:500]
    await session.flush()
    publish_after_commit(
        session,
        "cde.naming.rules_updated",
        {"project_id": str(project_id), "scope": PROJECT_SCOPE, "mode": mode, "preset_id": row.preset_id},
        source_module="oe_cde",
    )
    return await get_naming_rules(session, project_id)


async def _require_folder(session: AsyncSession, project_id: uuid.UUID, folder_id: uuid.UUID) -> None:
    from app.modules.documents.models import DocumentFolder

    found = (
        await session.execute(
            select(DocumentFolder.id).where(DocumentFolder.id == folder_id, DocumentFolder.project_id == project_id)
        )
    ).scalar_one_or_none()
    if found is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Folder not found")


async def save_folder_rules(
    session: AsyncSession,
    project_id: uuid.UUID,
    folder_id: uuid.UUID,
    *,
    mode: str | None,
    preset_id: str | None,
    scheme: dict[str, Any] | None,
    user_id: str | None,
) -> NamingRules:
    """Give a folder its own mask and/or mode; ``None`` keeps what the folder inherits."""
    await _require_folder(session, project_id, folder_id)
    _check_mode(mode, allow_none=True)
    parsed: NamingScheme | None = None
    if scheme is not None:
        parsed = _parse_scheme(scheme)
    elif preset_id:
        if preset(preset_id) is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail={"code": "naming_preset_unknown", "message_key": "cde.naming.errors.preset_unknown"},
            )
        parsed = preset_scheme(preset_id)
    rows = await _rows(session, project_id)
    key = str(folder_id)
    row = rows.get(key)
    if row is None:
        row = CdeNamingRule(project_id=project_id, scope_key=key, folder_id=folder_id)
        session.add(row)
    row.mode = mode
    row.preset_id = preset_id or ("custom" if parsed else "inherit")
    row.scheme = parsed.model_dump(mode="json") if parsed else None
    row.updated_by = user_id
    await session.flush()
    publish_after_commit(
        session,
        "cde.naming.rules_updated",
        {"project_id": str(project_id), "scope": key, "mode": mode, "preset_id": row.preset_id},
        source_module="oe_cde",
    )
    return await get_naming_rules(session, project_id, folder_id)


async def delete_folder_rules(session: AsyncSession, project_id: uuid.UUID, folder_id: uuid.UUID) -> None:
    """Drop a folder's override; the folder inherits again."""
    await session.execute(
        delete(CdeNamingRule).where(CdeNamingRule.project_id == project_id, CdeNamingRule.scope_key == str(folder_id))
    )
    await session.flush()
    publish_after_commit(
        session,
        "cde.naming.rules_updated",
        {"project_id": str(project_id), "scope": str(folder_id), "mode": None, "preset_id": None},
        source_module="oe_cde",
    )


async def folder_rules(session: AsyncSession, project_id: uuid.UUID) -> list[dict[str, Any]]:
    """Every folder of the project with the mask in force there and whether it is its own or inherited."""
    from app.modules.documents.models import DocumentFolder

    folders = (
        (
            await session.execute(
                select(DocumentFolder)
                .where(DocumentFolder.project_id == project_id)
                .order_by(DocumentFolder.sort_order, DocumentFolder.code)
            )
        )
        .scalars()
        .all()
    )
    rows = await _rows(session, project_id)
    out = []
    for folder in folders:
        rules = await get_naming_rules(session, project_id, folder.id)
        own = rows.get(str(folder.id))
        out.append(
            {
                "folder_id": str(folder.id),
                "parent_id": str(folder.parent_id) if folder.parent_id else None,
                "code": folder.code,
                "name": folder.name,
                "name_key": folder.name_key,
                "override": {"mode": own.mode, "preset_id": own.preset_id, "has_scheme": bool(own.scheme)}
                if own
                else None,
                "effective": rules.as_dict(),
            }
        )
    return out


async def try_name(
    session: AsyncSession,
    project_id: uuid.UUID,
    name: str,
    *,
    folder_id: uuid.UUID | None = None,
    scheme: dict[str, Any] | None = None,
    file_kind: str = "document",
) -> dict[str, Any]:
    """Check a name live: against a draft mask when one is given, else the mask in force."""
    if scheme is not None:
        parsed = _parse_scheme(scheme)
        mode, source = "test", "draft"
    else:
        rules = await _with_orgs(session, project_id, await get_naming_rules(session, project_id, folder_id))
        if rules.scheme is None:
            return {"valid": True, "configured": False, "filename": name, "parts": [], "violations": []}
        parsed, mode, source = rules.scheme, rules.mode, rules.source
    result = check_name(parsed, name, has_extension=file_kind != "container")
    return {**result, "configured": True, "mode": mode, "source": source}


# ── compliance (KPI and validation) ──────────────────────────────────────


async def _named_files(session: AsyncSession, project_id: uuid.UUID, scope: Any = None) -> list[dict[str, Any]]:
    """The project's documents and container codes, each with the folder it sits in.

    ``scope`` (an organisation ``OrgScope``) drops another organisation's WIP; ``None`` keeps all.
    """
    from app.modules.cde.organisations import container_visible, document_visible
    from app.modules.documents.models import Document

    out: list[dict[str, Any]] = []
    doc_stmt = select(Document.id, Document.name, Document.folder_id).where(Document.project_id == project_id)
    box_stmt = select(DocumentContainer.id, DocumentContainer.container_code).where(
        DocumentContainer.project_id == project_id
    )
    if scope is not None:
        if (clause := document_visible(scope)) is not None:
            doc_stmt = doc_stmt.where(clause)
        if (clause := container_visible(scope)) is not None:
            box_stmt = box_stmt.where(clause)
    docs = (await session.execute(doc_stmt)).all()
    out.extend({"kind": "document", "id": str(i), "name": n or "", "folder_id": f} for i, n, f in docs)
    codes = (await session.execute(box_stmt)).all()
    out.extend({"kind": "container", "id": str(i), "name": c or "", "folder_id": None} for i, c in codes)
    return out


async def check_project(session: AsyncSession, project_id: uuid.UUID, scope: Any = None) -> dict[str, Any] | None:
    """Every named file of the project checked against the mask in force where it sits.

    ``None`` when the project has no active mask: compliance is not measured then,
    rather than reported as 100%.
    """
    project_rules = await get_naming_rules(session, project_id)
    rows = await _rows(session, project_id)
    if not project_rules.active and not any(r.mode in ("warn", "block") for r in rows.values()):
        return None
    cache: dict[Any, NamingRules] = {}
    files = []
    for item in await _named_files(session, project_id, scope):
        folder = item["folder_id"]
        if folder not in cache:
            cache[folder] = await _with_orgs(session, project_id, await get_naming_rules(session, project_id, folder))
        rules = cache[folder]
        if not rules.covers(item["kind"]) or rules.scheme is None or not item["name"]:
            continue
        result = check_name(rules.scheme, item["name"], has_extension=item["kind"] != "container")
        files.append(
            {
                "kind": item["kind"],
                "id": item["id"],
                "name": item["name"],
                "valid": result["valid"],
                "mode": rules.mode,
                "violations": result["violations"],
                "suggestion": result["suggestion"],
            }
        )
    valid = sum(1 for f in files if f["valid"])
    return {
        "project_id": str(project_id),
        "mode": project_rules.mode,
        "mask": project_rules.scheme.mask_text() if project_rules.scheme else None,
        "checked": len(files),
        "valid": valid,
        "compliance": round(valid / len(files), 4) if files else 1.0,
        "files": files,
        "originator_mismatches": await _originator_mismatches(session, project_id),
    }


async def _originator_mismatches(session: AsyncSession, project_id: uuid.UUID) -> list[dict[str, Any]]:
    from app.modules.cde.organisations import originator_mismatches

    return await originator_mismatches(session, project_id)


__all__ = [
    "CHECKER_NAME",
    "PROJECT_SCOPE",
    "RULE_SET",
    "NamingRules",
    "check_project",
    "container_checker",
    "delete_folder_rules",
    "evaluate",
    "folder_rules",
    "get_naming_rules",
    "project_settings",
    "record",
    "register_naming_hooks",
    "save_folder_rules",
    "save_project_rules",
    "try_name",
]
