# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The document controller agent: checks CDE uploads and packages against the project rules.

It runs when a container is promoted or a revision lands on a published
container, when a package's completeness changes, and on demand from the
agent catalogue. Every finding becomes an ``AgentDraft`` a person accepts or
rejects:

* ``doc_rename``      - the container code breaks the naming rule; carries the
                        suggested code. Accepting renames the container through
                        :meth:`CDEService.update_container`, so the numbering
                        scheme check still applies.
* ``doc_suitability`` - the status code does not belong to the container's CDE
                        state; accepting sets the suggested code the same way.
* ``missing_sheets``  - the required sheet set is not complete; accepting records
                        that the team has seen it (nothing to rename).

The findings come from deterministic checks (the rule providers); confidence
reflects how mechanical the fix is. A model, when one is configured, only adds
a short narrative under the project's per-run token cap. The project kill
switch and the agent's enabled flag are checked first; a skipped run writes
nothing at all.
"""

from __future__ import annotations

import json
import logging
import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.ai_agents.base import LLMBridge
from app.modules.ai_agents.catalogue import (
    CATALOGUE,
    DEFAULT_MAX_TOKENS_PER_RUN,
    CatalogueSpec,
    InputField,
    register_catalogue_spec,
)
from app.modules.ai_agents.catalogue_service import CatalogueError, CatalogueService
from app.modules.ai_agents.models import AgentDraft, AgentRun, AgentStep
from app.modules.project_skills import logic
from app.modules.project_skills.service import ProjectSkillService
from app.modules.project_skills.tools import TOOL_CHECK_NAME, TOOL_COMPLETENESS, TOOL_LIST_RULES, run_skill_tool

logger = logging.getLogger(__name__)

AGENT_NAME = "document_controller"
KIND_RENAME = "doc_rename"
KIND_SUITABILITY = "doc_suitability"
KIND_MISSING = "missing_sheets"

SPEC = CatalogueSpec(
    name=AGENT_NAME,
    draft_kind="document_control",
    display_name="Document controller",
    tagline="Checks new revisions and packages against the project rules: names, status codes, sheet sets",
    icon="file-check",
    entry_surface="cde",
    inputs=[InputField("container_id", "record", record="container"), InputField("package_id", "text")],
    tools=[TOOL_CHECK_NAME, TOOL_COMPLETENESS, TOOL_LIST_RULES],
    default_config={"review_after_days": 3, "check_name": True, "check_status": True, "check_sheets": True},
)


def _now() -> str:
    return datetime.now(UTC).isoformat()


async def _pending_keys(session: AsyncSession, project_id: uuid.UUID) -> set[tuple[str, str, str]]:
    """(kind, container, revision-or-signature) of every pending controller draft, for de-duplication."""
    stmt = select(AgentDraft).where(
        AgentDraft.project_id == project_id, AgentDraft.agent_name == AGENT_NAME, AgentDraft.status == "pending"
    )
    out: set[tuple[str, str, str]] = set()
    for d in (await session.execute(stmt)).scalars().all():
        p = d.payload or {}
        out.add((d.draft_kind, str(p.get("container_id") or ""), str(p.get("dedupe") or "")))
    return out


async def _findings(
    session: AsyncSession, project_id: uuid.UUID, container: Any, config: dict[str, Any], package_id: str | None
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Run the checks; return (findings, tool steps for the audit timeline)."""
    findings: list[dict[str, Any]] = []
    steps: list[dict[str, Any]] = []
    if container is not None and config.get("check_name", True):
        parts = {
            k: getattr(container, k, None)
            for k in ("originator_code", "functional_breakdown", "spatial_breakdown", "form_code", "discipline_code")
        }
        result = await run_skill_tool(
            session, project_id, TOOL_CHECK_NAME, {"name": container.container_code, "parts": parts}
        )
        steps.append({"tool": TOOL_CHECK_NAME, "args": {"name": container.container_code}, "result": result})
        if result.get("status") == "checked" and not result.get("ok"):
            suggestion = result.get("suggestion")
            findings.append(
                {
                    "kind": KIND_RENAME,
                    "title": f"Rename {container.container_code}" + (f" to {suggestion}" if suggestion else ""),
                    "confidence": 0.85 if suggestion else 0.5,
                    "payload": {
                        "container_code": container.container_code,
                        "suggestion": suggestion,
                        "violations": result.get("violations", [])[:20],
                    },
                    "sources": result.get("sources", []),
                    "dedupe": f"code:{container.container_code}",
                }
            )
    if container is not None and config.get("check_status", True) and container.suitability_code:
        skill = await ProjectSkillService(session).skill_of_kind(project_id, "status_codes")
        if skill is not None:
            result = logic.check_status(skill["rule"], container.cde_state, container.suitability_code)
            steps.append({"tool": "status_codes", "args": {"state": container.cde_state}, "result": result})
            if result.get("configured") and not result.get("ok"):
                suggestion = result.get("suggestion")
                findings.append(
                    {
                        "kind": KIND_SUITABILITY,
                        "title": f"Status {container.suitability_code} does not fit state {container.cde_state}",
                        "confidence": 0.9 if suggestion else 0.6,
                        "payload": {
                            "state": container.cde_state,
                            "code": container.suitability_code,
                            "allowed": result.get("allowed", []),
                            "suggestion": suggestion,
                        },
                        "sources": [
                            {
                                "kind": "project_skill",
                                "id": skill["id"],
                                "key": skill["key"],
                                "version": skill["version"],
                            }
                        ],
                        "dedupe": f"status:{container.cde_state}:{container.suitability_code}",
                    }
                )
    if config.get("check_sheets", True):
        args: dict[str, Any] = {"package_id": package_id} if package_id else {}
        if container is not None:
            args["container_ids"] = [str(container.id)]
        result = await run_skill_tool(session, project_id, TOOL_COMPLETENESS, args)
        steps.append({"tool": TOOL_COMPLETENESS, "args": args, "result": result})
        if result.get("status") == "checked" and not result.get("complete"):
            missing = list(result.get("missing") or [])
            findings.append(
                {
                    "kind": KIND_MISSING,
                    "title": f"{len(missing)} required sheet(s) missing",
                    "confidence": 0.8,
                    "payload": {"missing": missing[:200], "expected": result.get("expected"), "package_id": package_id},
                    "sources": result.get("sources", []),
                    "dedupe": "sheets:" + ",".join(sorted(missing))[:300],
                }
            )
    return findings, steps


def _linked(sources: list[dict[str, Any]], container: Any) -> list[dict[str, Any]]:
    """Give each source a title and an in-app deep link for the drafts inbox."""
    out = []
    for s in sources:
        s = dict(s)
        if s.get("kind") == "project_skill" and s.get("id"):
            s.setdefault("title", f"{s.get('key')} v{s.get('version', 1)}")
            s.setdefault("deep_link", f"/project-skills?skill={s['id']}")
        elif s.get("kind") == "cde_container" and s.get("id"):
            s.setdefault("title", getattr(container, "container_code", None) or "CDE")
            s.setdefault("deep_link", f"/cde?container={s['id']}")
        out.append(s)
    return out


async def review_container(
    session: AsyncSession,
    *,
    project_id: uuid.UUID,
    container_id: uuid.UUID | None = None,
    revision_id: str | None = None,
    package_id: str | None = None,
    user_id: uuid.UUID | None = None,
    trigger: str = "manual",
    llm: LLMBridge | None = None,
    use_ai: bool = True,
    enforce_guards: bool = True,
) -> tuple[AgentRun | None, list[AgentDraft]]:
    """Check one container (and/or the package) and store a draft per finding.

    Returns ``(None, [])`` when the run is skipped: kill switch on, agent not
    enabled on the project, no project rules, or nothing new to report.
    """
    catalogue = CatalogueService(session)
    if enforce_guards:
        guard = await catalogue.guard(project_id)
        if guard is not None and guard.halted:
            return None, []
    setting = (await catalogue.settings(project_id)).get(AGENT_NAME)
    if enforce_guards and (setting is None or not setting.enabled):
        return None, []
    spec = CATALOGUE.get(AGENT_NAME, SPEC)
    config = {**spec.default_config, **((setting.config or {}) if setting else {})}
    max_tokens = setting.max_tokens_per_run if setting else DEFAULT_MAX_TOKENS_PER_RUN

    from app.modules.cde.models import DocumentContainer
    from app.modules.projects.models import Project

    container = await session.get(DocumentContainer, container_id) if container_id else None
    if container is not None and container.project_id != project_id:
        container = None
    if container is None and not package_id and container_id:
        return None, []
    if user_id is None:
        project = await session.get(Project, project_id)
        if project is None:
            return None, []
        user_id = project.owner_id

    findings, tool_steps = await _findings(session, project_id, container, config, package_id)
    seen = await _pending_keys(session, project_id)
    cid = str(container.id) if container is not None else ""
    fresh = []
    for f in findings:
        if (f["kind"], cid, f["dedupe"]) not in seen:
            fresh.append(f)
    if not fresh:
        return None, []

    run = AgentRun(
        agent_name=AGENT_NAME,
        project_id=project_id,
        user_id=user_id,
        status="running",
        user_input=json.dumps(
            {"container_id": cid or None, "revision_id": revision_id, "package_id": package_id}, default=str
        ),
        iterations=0,
        total_tokens=0,
        started_at=_now(),
        trigger_source=trigger[:40],
    )
    session.add(run)
    await session.flush()
    for i, step in enumerate(tool_steps, start=1):
        session.add(AgentStep(run_id=run.id, step_idx=i, role="observation", content=step, token_count=0))

    tokens = 0
    narrative = None
    if use_ai:
        brief = {"container": cid, "findings": [{k: f[k] for k in ("kind", "title", "payload")} for f in fresh]}
        narrative, tokens, _failure = await catalogue._narrative(  # noqa: SLF001 - shared narrative runner
            spec, brief, max_tokens, llm, user_id, project_id=project_id
        )

    drafts: list[AgentDraft] = []
    for f in fresh:
        payload = {**f["payload"], "container_id": cid or None, "revision_id": revision_id, "dedupe": f["dedupe"]}
        if narrative:
            payload["narrative"] = narrative
        draft = AgentDraft(
            project_id=project_id,
            run_id=run.id,
            agent_name=AGENT_NAME,
            draft_kind=f["kind"],
            title=f["title"][:500],
            payload=payload,
            confidence=float(f["confidence"]),
            sources=_linked([*f["sources"], *([{"kind": "cde_container", "id": cid}] if cid else [])], container),
            status="pending",
            created_by=user_id,
        )
        session.add(draft)
        drafts.append(draft)
    run.status = "completed"
    run.iterations = len(tool_steps)
    run.total_tokens = tokens
    run.final_output = f"{len(drafts)} finding(s)"
    run.trust = {
        "confidence": max(d.confidence for d in drafts),
        "sources": [s for d in drafts for s in d.sources][:20],
        "rationale": spec.tagline,
    }
    run.finished_at = _now()
    await session.flush()
    return run, drafts


# ── Catalogue integration ───────────────────────────────────────────────────


async def catalogue_run(
    service: CatalogueService,
    *,
    project_id: uuid.UUID,
    inputs: dict[str, Any],
    user_id: uuid.UUID,
    llm: LLMBridge | None = None,
    use_ai: bool = True,
    **_: Any,
) -> tuple[AgentRun, AgentDraft | None]:
    """Manual run from the catalogue page (guards already checked there)."""
    raw = str(inputs.get("container_id") or "").strip()
    package_id = str(inputs.get("package_id") or "").strip() or None
    if not raw and not package_id:
        raise CatalogueError("missing_inputs", "container_id")
    try:
        container_id = uuid.UUID(raw) if raw else None
    except ValueError as exc:
        raise CatalogueError("missing_inputs", "container_id") from exc
    run, drafts = await review_container(
        service.session,
        project_id=project_id,
        container_id=container_id,
        package_id=package_id,
        user_id=user_id,
        trigger="catalogue",
        llm=llm,
        use_ai=use_ai,
        enforce_guards=False,
    )
    if run is None:
        run = AgentRun(
            agent_name=AGENT_NAME,
            project_id=project_id,
            user_id=user_id,
            status="completed",
            user_input=json.dumps(inputs, default=str)[:4000],
            final_output="No findings",
            started_at=_now(),
            finished_at=_now(),
            trigger_source="catalogue",
        )
        service.session.add(run)
        await service.session.flush()
    return run, (drafts[0] if drafts else None)


async def _container_for(session: AsyncSession, draft: AgentDraft) -> uuid.UUID:
    try:
        return uuid.UUID(str((draft.payload or {}).get("container_id")))
    except (TypeError, ValueError) as exc:
        raise CatalogueError("apply_failed", "The draft names no container") from exc


async def _apply_update(session: AsyncSession, draft: AgentDraft, field: str, value: Any) -> str:
    from app.modules.cde.schemas import ContainerUpdate
    from app.modules.cde.service import CDEService

    if not value:
        raise CatalogueError("apply_failed", "Nothing to apply: give the corrected value first")
    container_id = await _container_for(session, draft)
    try:
        container = await CDEService(session).update_container(container_id, ContainerUpdate(**{field: value}))
    except HTTPException as exc:
        detail = exc.detail if isinstance(exc.detail, str) else json.dumps(exc.detail, default=str)
        raise CatalogueError("apply_failed", detail[:500]) from exc
    return str(container.id)


async def apply_rename(session: AsyncSession, draft: AgentDraft, user_id: uuid.UUID) -> str | None:
    p = draft.payload or {}
    return await _apply_update(session, draft, "container_code", p.get("container_code_new") or p.get("suggestion"))


async def apply_suitability(session: AsyncSession, draft: AgentDraft, user_id: uuid.UUID) -> str | None:
    p = draft.payload or {}
    return await _apply_update(session, draft, "suitability_code", p.get("code_new") or p.get("suggestion"))


async def apply_missing_sheets(session: AsyncSession, draft: AgentDraft, user_id: uuid.UUID) -> str | None:
    """Nothing to change: accepting records that the team has seen the gap."""
    return None


def register_document_controller() -> None:
    from app.modules.ai_agents.catalogue_service import register_catalogue_runner, register_draft_applier

    register_catalogue_spec(SPEC)
    register_catalogue_runner(AGENT_NAME, catalogue_run)
    register_draft_applier(KIND_RENAME, apply_rename)
    register_draft_applier(KIND_SUITABILITY, apply_suitability)
    register_draft_applier(KIND_MISSING, apply_missing_sheets)
