# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Requirement specification service: documents -> requirements -> article specification -> release -> proof.

Every write runs in the caller's transaction with its audit entry and its events. The requirements are
rows of the ``requirements`` module; this service reads and creates them there and never keeps a copy.
A release freezes the confirmed lines of an article; a later edit shows as ``release_stale``, never as a
silent change to the release. A target suggested by the extraction or by AI stays out of the specification
until a person confirms it.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit_log import log_activity
from app.core.events import publish_after_commit
from app.modules.requirement_spec import resolver, rules
from app.modules.requirement_spec.boq_links import item_in_project, linked_items
from app.modules.requirement_spec.errors import RequirementSpecError, conflict, not_found
from app.modules.requirement_spec.models import Article, Release, SourceProfile, SourceState, Target, Verification
from app.modules.requirement_spec.repository import RequirementSpecRepository
from app.modules.requirement_spec.sheet import sheet_data
from app.modules.requirements.evaluator import evaluate
from app.modules.requirements.lifecycle import VERIFICATION_METHODS
from app.modules.requirements.models import Requirement, RequirementSet
from app.modules.requirements.schemas import PositionLinkCreate
from app.modules.requirements.service import RequirementsService
from app.modules.users.models import User

MODULE = "requirement_spec"
DEFAULT_SET_NAME = "Requirement specification"
SOURCE_KINDS = ("document", "model", "import", "manual", "boq")
ELEMENT_SCHEMES = ("element_key", "ifc", "any")
ARTICLE_KINDS = ("material", "component", "assembly", "service")
LINK_SOURCES = ("manual", "extracted", "ai")
OUTCOMES = ("pass", "fail", "waived", "pending")
PRIORITIES = ("must", "should", "could", "wont")
MAX_REJECTED = 500
RESOLUTION_ACTIONS = ("confirm", "not_applicable", "reopen")
RESOLUTION_KEY = "reqspec_resolution"
_QUEUE_ORDER = {"ambiguous": 0, "suggested": 1, "missing": 2, "not_applicable": 3}


def _now() -> datetime:
    return datetime.now(UTC)


def _s(value: Any) -> str | None:
    return None if value is None else str(value)


def _req(r: Requirement) -> dict[str, Any]:
    return {
        "id": r.id,
        "entity": r.entity,
        "attribute": r.attribute,
        "constraint_type": r.constraint_type,
        "constraint_value": r.constraint_value,
        "unit": r.unit,
        "category": r.category,
        "priority": r.priority,
        "verification_method": r.verification_method,
        "source_ref": r.source_ref,
    }


def _target(t: Target) -> dict[str, Any]:
    return {
        "id": t.id,
        "requirement_id": t.requirement_id,
        "selector_kind": t.selector_kind,
        "selector_ref": t.selector_ref,
        "link_source": t.link_source,
        "confidence": float(t.confidence) if t.confidence is not None else None,
        "confirmed": t.confirmed_by is not None,
    }


def _jsonable(req: dict[str, Any] | None) -> dict[str, Any] | None:
    return None if req is None else {**req, "id": str(req["id"])}


def profile_dict(p: SourceProfile) -> dict[str, Any]:
    return {
        "id": str(p.id),
        "code": p.code,
        "name": p.name,
        "source_kind": p.source_kind,
        "element_scheme": p.element_scheme,
        "mapping": p.mapping,
        "is_active": p.is_active,
    }


def source_dict(s: SourceState) -> dict[str, Any]:
    return {
        "id": str(s.id),
        "profile_id": str(s.profile_id),
        "source_ref": s.source_ref,
        "source_hash": s.source_hash,
        "status": s.status,
        "requirement_set_id": _s(s.requirement_set_id),
        "requirement_count": s.requirement_count,
        "extracted_at": s.extracted_at.isoformat() if s.extracted_at else None,
        "reviewed_at": s.reviewed_at.isoformat() if s.reviewed_at else None,
        "note": s.note,
    }


def release_dict(r: Release, *, with_snapshot: bool = False) -> dict[str, Any]:
    body: dict[str, Any] = {
        "id": str(r.id),
        "article_id": str(r.article_id),
        "version_no": r.version_no,
        "status": r.status,
        "snapshot_hash": r.snapshot_hash,
        "line_count": r.line_count,
        "brief_issue_id": _s(r.brief_issue_id),
        "released_at": r.released_at.isoformat(),
        "note": r.note,
    }
    if with_snapshot:
        body["snapshot"] = r.snapshot
    return body


def verification_dict(v: Verification) -> dict[str, Any]:
    return {
        "id": str(v.id),
        "article_id": str(v.article_id),
        "release_id": _s(v.release_id),
        "requirement_id": str(v.requirement_id),
        "method": v.method,
        "outcome": v.outcome,
        "actual_value": v.actual_value,
        "evidence_ref": v.evidence_ref,
        "note": v.note,
        "verified_at": v.verified_at.isoformat(),
    }


def finding_dict(f: rules.Finding) -> dict[str, str]:
    return {"code": f.code, "severity": f.severity, "ref": f.ref}


class RequirementSpecService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repo = RequirementSpecRepository(session)

    # ── infrastructure ─────────────────────────────────────────────────────

    async def _audit(self, actor_id: Any, entity_type: str, entity_id: Any, action: str) -> None:
        await log_activity(
            self.session,
            actor_id=_s(actor_id),
            entity_type=entity_type,
            entity_id=_s(entity_id),
            action=action,
            module=MODULE,
        )

    def _publish(self, name: str, data: dict[str, Any]) -> None:
        publish_after_commit(self.session, f"{MODULE}.{name}", data, source_module=MODULE)

    async def _insert(self, row: Any, taken: str) -> None:
        """Add a row whose unique key another request may take first: the loser answers 409, not a 500."""
        try:
            async with self.session.begin_nested():
                self.session.add(row)
                await self.session.flush()
        except IntegrityError as exc:
            raise conflict(taken) from exc

    async def _article(self, project_id: uuid.UUID, article_id: uuid.UUID) -> Article:
        row = await self.repo.one(Article, project_id, article_id)
        if row is None:
            raise not_found("article_not_found")
        return row

    # ── source profiles ────────────────────────────────────────────────────

    async def create_profile(
        self,
        project_id: uuid.UUID,
        actor_id: Any,
        *,
        code: str,
        name: str = "",
        source_kind: str = "document",
        element_scheme: str = "any",
        mapping: dict[str, Any] | None = None,
    ) -> SourceProfile:
        if source_kind not in SOURCE_KINDS:
            raise RequirementSpecError("source_kind_unknown")
        if element_scheme not in ELEMENT_SCHEMES:
            raise RequirementSpecError("element_scheme_unknown")
        mapping = mapping or {}
        columns = mapping.get("columns") or {}
        if not isinstance(columns, dict) or any(k not in resolver.SOURCE_FIELDS for k in columns):
            raise RequirementSpecError("mapping_invalid")
        row = SourceProfile(
            project_id=project_id,
            code=code.strip(),
            name=name or code,
            source_kind=source_kind,
            element_scheme=element_scheme,
            mapping=mapping,
            is_active=True,
            created_by=actor_id,
        )
        await self._insert(row, "profile_exists")
        await self._audit(actor_id, "requirement_spec_profile", row.id, "create")
        return row

    async def set_profile_active(
        self, project_id: uuid.UUID, profile_id: uuid.UUID, active: bool, actor_id: Any
    ) -> SourceProfile:
        row = await self.repo.one(SourceProfile, project_id, profile_id)
        if row is None:
            raise not_found("profile_not_found")
        row.is_active = active
        await self.session.flush()
        await self._audit(actor_id, "requirement_spec_profile", row.id, "activate" if active else "deactivate")
        return row

    async def profiles(self, project_id: uuid.UUID) -> list[SourceProfile]:
        return await self.repo.listing(SourceProfile, project_id, SourceProfile.code)

    # ── sources ────────────────────────────────────────────────────────────

    async def sources(self, project_id: uuid.UUID) -> list[SourceState]:
        return await self.repo.listing(SourceState, project_id, SourceState.source_ref)

    async def _target_set(self, project_id: uuid.UUID, set_id: uuid.UUID | None, actor_id: Any) -> RequirementSet:
        if set_id is not None:
            row = await self.repo.requirement_set(project_id, set_id)
            if row is None:
                raise not_found("requirement_set_not_found")
            return row
        row = await self.repo.default_set(project_id, DEFAULT_SET_NAME)
        if row is None:
            row = await self.repo.add(
                RequirementSet(
                    project_id=project_id, name=DEFAULT_SET_NAME, source_type="document", created_by=_s(actor_id) or ""
                )
            )
        return row

    async def ingest_source(
        self,
        project_id: uuid.UUID,
        actor_id: Any,
        *,
        profile_code: str,
        source_ref: str,
        source_hash: str,
        rows: list[dict[str, Any]],
        requirement_set_id: uuid.UUID | None = None,
        columns: dict[str, str] | None = None,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        """Read the parsed rows of one source into requirements through its profile.

        The same hash again changes nothing. A new hash adds the requirements that are new, skips those that
        already exist and reports the ones this source created earlier and no longer contains, which a person
        decides about: nothing is deleted behind the register's back. ``columns`` replaces the profile's
        column map for this read (a header mapped in the import dialog). ``dry_run`` counts and lists the
        rejected rows without writing anything: the preview before a person commits.
        """
        profile = await self.repo.profile_by_code(project_id, profile_code)
        if profile is None:
            raise not_found("profile_not_found")
        if not profile.is_active:
            raise conflict("profile_inactive")
        if columns is not None and any(k not in resolver.SOURCE_FIELDS for k in columns):
            raise RequirementSpecError("mapping_invalid")
        state = await self.repo.source(profile.id, source_ref)
        if state is not None and state.source_hash == source_hash and state.status in ("extracted", "reviewed"):
            return {
                "state": source_dict(state),
                "created": 0,
                "duplicates": 0,
                "skipped": 0,
                "rejected": [],
                "orphaned": [],
                "unchanged": True,
                "dry_run": dry_run,
            }
        if dry_run:
            target_set = (
                await self._target_set(project_id, requirement_set_id, actor_id)
                if requirement_set_id is not None
                else await self.repo.default_set(project_id, DEFAULT_SET_NAME)
            )
        else:
            target_set = await self._target_set(project_id, requirement_set_id, actor_id)
            if state is None:
                state = SourceState(project_id=project_id, profile_id=profile.id, source_ref=source_ref)
                await self._insert(state, "source_exists")
        if columns is None:
            columns = (profile.mapping or {}).get("columns") or {}
        defaults = (profile.mapping or {}).get("defaults") or {}
        existing = await self.repo.set_requirements(target_set.id) if target_set is not None else []
        known = {resolver.draft_key(_req(r)) for r in existing}
        state_ref = str(state.id) if state is not None else None
        mine = {
            r.id: resolver.draft_key(_req(r))
            for r in existing
            if state_ref is not None and (r.metadata_ or {}).get("reqspec_source") == state_ref
        }
        seen: set[tuple[str, ...]] = set()
        rejected: list[dict[str, Any]] = []
        created = duplicates = skipped = 0
        for index, row in enumerate(rows, start=1):
            draft = resolver.draft_from_row(columns, defaults, row)
            if draft is None:
                skipped += 1
                if len(rejected) < MAX_REJECTED:
                    rejected.append({"row": index, "problems": resolver.row_problems(columns, defaults, row)})
                continue
            key = resolver.draft_key(draft)
            seen.add(key)
            if key in known:
                duplicates += 1
                continue
            known.add(key)
            created += 1
            if dry_run or target_set is None or state is None:
                continue
            method = draft["verification_method"]
            self.session.add(
                Requirement(
                    requirement_set_id=target_set.id,
                    entity=draft["entity"],
                    attribute=draft["attribute"],
                    constraint_type=draft["constraint_type"],
                    constraint_value=draft["constraint_value"],
                    unit=draft["unit"],
                    category=draft["category"] or "general",
                    priority=draft["priority"] if draft["priority"] in PRIORITIES else "must",
                    source_ref=(draft["source_ref"] or source_ref)[:500],
                    originator=draft["originator"][:255],
                    rationale=draft["rationale"],
                    verification_method=method if method in VERIFICATION_METHODS else "",
                    status="open",
                    created_by=_s(actor_id) or "",
                    metadata_={"reqspec_source": str(state.id)},
                )
            )
        orphaned = sorted(str(rid) for rid, key in mine.items() if key not in seen)
        usable = created + duplicates
        if dry_run or target_set is None or state is None:
            return {
                "state": source_dict(state) if state is not None else None,
                "created": created,
                "duplicates": duplicates,
                "skipped": skipped,
                "rejected": rejected,
                "orphaned": orphaned,
                "unchanged": False,
                "dry_run": True,
            }
        await self.session.flush()
        state.source_hash = source_hash
        state.requirement_set_id = target_set.id
        state.requirement_count = usable
        state.extracted_at = _now()
        state.reviewed_by = None
        state.reviewed_at = None
        state.status = "extracted" if usable else "failed"
        state.note = "" if usable else "no_requirements"
        await self.session.flush()
        await self._audit(actor_id, "requirement_spec_source", state.id, "ingest")
        self._publish(
            "source.ingested", {"project_id": str(project_id), "source_id": str(state.id), "created": created}
        )
        return {
            "state": source_dict(state),
            "created": created,
            "duplicates": duplicates,
            "skipped": skipped,
            "rejected": rejected,
            "orphaned": orphaned,
            "unchanged": False,
            "dry_run": False,
        }

    async def check_source(
        self, project_id: uuid.UUID, profile_code: str, source_ref: str, source_hash: str
    ) -> SourceState:
        """Tell the module the source now has this hash: an extracted source whose content changed becomes stale."""
        profile = await self.repo.profile_by_code(project_id, profile_code)
        state = await self.repo.source(profile.id, source_ref) if profile is not None else None
        if state is None:
            raise not_found("source_not_found")
        if state.status in ("extracted", "reviewed") and state.source_hash != source_hash:
            state.status = "stale"
            await self.session.flush()
        return state

    async def review_source(self, project_id: uuid.UUID, source_id: uuid.UUID, actor_id: Any) -> SourceState:
        state = await self.repo.one(SourceState, project_id, source_id)
        if state is None:
            raise not_found("source_not_found")
        if state.status != "extracted":
            raise conflict("source_not_reviewable")
        state.status = "reviewed"
        state.reviewed_by = actor_id
        state.reviewed_at = _now()
        await self.session.flush()
        await self._audit(actor_id, "requirement_spec_source", state.id, "review")
        return state

    # ── articles and targets ───────────────────────────────────────────────

    async def create_article(
        self,
        project_id: uuid.UUID,
        actor_id: Any,
        *,
        code: str,
        title: str = "",
        description: str = "",
        article_kind: str = "component",
        attributes: dict[str, Any] | None = None,
    ) -> Article:
        if article_kind not in ARTICLE_KINDS:
            raise RequirementSpecError("article_kind_unknown")
        row = Article(
            project_id=project_id,
            code=code.strip(),
            title=title,
            description=description,
            article_kind=article_kind,
            attributes=attributes or {},
            status="draft",
            released_version=0,
            created_by=actor_id,
        )
        await self._insert(row, "article_exists")
        await self._audit(actor_id, "requirement_spec_article", row.id, "create")
        return row

    async def patch_article(
        self, project_id: uuid.UUID, article_id: uuid.UUID, changes: dict[str, Any], actor_id: Any
    ) -> Article:
        row = await self._article(project_id, article_id)
        if "article_kind" in changes and changes["article_kind"] not in ARTICLE_KINDS:
            raise RequirementSpecError("article_kind_unknown")
        for field in ("title", "description", "article_kind", "attributes"):
            if changes.get(field) is not None:
                setattr(row, field, changes[field])
        await self.session.flush()
        await self._audit(actor_id, "requirement_spec_article", row.id, "update")
        return row

    async def articles(self, project_id: uuid.UUID) -> list[Article]:
        return await self.repo.listing(Article, project_id, Article.code)

    async def link_target(
        self,
        project_id: uuid.UUID,
        article_id: uuid.UUID,
        actor_id: Any,
        *,
        requirement_id: uuid.UUID,
        selector_kind: str = "any",
        selector_ref: str = "",
        link_source: str = "manual",
        confidence: float | None = None,
    ) -> Target:
        """Apply a requirement to an article. A manual link counts at once; extracted and AI links wait for a person."""
        await self._article(project_id, article_id)
        if not resolver.selector_valid(selector_kind, selector_ref):
            raise RequirementSpecError("selector_invalid")
        if link_source not in LINK_SOURCES:
            raise RequirementSpecError("link_source_unknown")
        if requirement_id not in await self.repo.requirements(project_id, [requirement_id]):
            raise not_found("requirement_not_found")
        manual = link_source == "manual"
        row = Target(
            project_id=project_id,
            article_id=article_id,
            requirement_id=requirement_id,
            selector_kind=selector_kind,
            selector_ref=selector_ref.strip() if selector_kind != "any" else "",
            link_source=link_source,
            confidence=None if manual else confidence,
            confirmed_by=actor_id if manual else None,
            confirmed_at=_now() if manual else None,
        )
        await self._insert(row, "target_exists")
        await self._audit(actor_id, "requirement_spec_target", row.id, "create")
        return row

    async def confirm_target(self, project_id: uuid.UUID, target_id: uuid.UUID, actor_id: Any) -> Target:
        row = await self.repo.one(Target, project_id, target_id)
        if row is None:
            raise not_found("target_not_found")
        if row.confirmed_by is None:
            row.confirmed_by = actor_id
            row.confirmed_at = _now()
            await self.session.flush()
            await self._audit(actor_id, "requirement_spec_target", row.id, "confirm")
        return row

    async def remove_target(self, project_id: uuid.UUID, target_id: uuid.UUID, actor_id: Any) -> None:
        row = await self.repo.one(Target, project_id, target_id)
        if row is None:
            raise not_found("target_not_found")
        await self.repo.delete(row)
        await self._audit(actor_id, "requirement_spec_target", target_id, "delete")

    # ── the specification of an article ────────────────────────────────────

    async def _spec(self, article: Article) -> dict[str, Any]:
        targets = [_target(t) for t in await self.repo.targets(article.id)]
        reqs = await self.repo.requirements(article.project_id, [t["requirement_id"] for t in targets])
        by_id = {rid: _req(r) for rid, r in reqs.items()}
        lines = resolver.spec_lines(by_id, targets)
        releases = await self.repo.releases(article.id)
        current = next((r for r in releases if r.status == "current"), None)
        return {
            "targets": targets,
            "requirements": by_id,
            "lines": lines,
            "boq_links": await linked_items(self.session, article.project_id, by_id),
            "hash": resolver.spec_hash(article.attributes or {}, lines),
            "releases": releases,
            "current": current,
        }

    @staticmethod
    def _linked_ids(spec: dict[str, Any]) -> list[str]:
        return [rid for rid, items in spec["boq_links"].items() if any(i["confirmed"] for i in items)]

    async def article_findings(self, article: Article, spec: dict[str, Any] | None = None) -> list[rules.Finding]:
        spec = spec or await self._spec(article)
        found = rules.article_findings(
            article_code=article.code, lines=spec["lines"], targets=spec["targets"], requirements=spec["requirements"]
        )
        found += rules.position_findings(article_code=article.code, lines=spec["lines"], linked=self._linked_ids(spec))
        found += rules.release_findings(
            article_code=article.code,
            current_hash=spec["hash"],
            released_hash=spec["current"].snapshot_hash if spec["current"] else None,
        )
        return found

    async def article_view(self, project_id: uuid.UUID, article_id: uuid.UUID) -> dict[str, Any]:
        article = await self._article(project_id, article_id)
        spec = await self._spec(article)
        findings = await self.article_findings(article, spec)
        states = [source_dict(s) for s in await self.sources(project_id)]
        current = spec["current"]
        return {
            "id": str(article.id),
            "code": article.code,
            "title": article.title,
            "description": article.description,
            "article_kind": article.article_kind,
            "attributes": article.attributes,
            "status": article.status,
            "released_version": article.released_version,
            "spec_hash": spec["hash"],
            "release_state": "none"
            if current is None
            else ("current" if current.snapshot_hash == spec["hash"] else "stale"),
            "targets": [
                {
                    **t,
                    "id": str(t["id"]),
                    "requirement_id": str(t["requirement_id"]),
                    "requirement": _jsonable(spec["requirements"].get(t["requirement_id"])),
                }
                for t in spec["targets"]
            ],
            "lines": spec["lines"],
            "boq_links": spec["boq_links"],
            "findings": [finding_dict(f) for f in findings],
            "source_findings": [finding_dict(f) for f in rules.source_findings(states)],
            "releases": [release_dict(r) for r in spec["releases"]],
            "verification": await self._verification_summary(article, current),
        }

    async def validation_payload(self, project_id: uuid.UUID, article_id: uuid.UUID) -> dict[str, Any]:
        """The payload the ``requirement_spec`` validation rules read."""
        article = await self._article(project_id, article_id)
        spec = await self._spec(article)
        return {
            "article_code": article.code,
            "lines": spec["lines"],
            "targets": spec["targets"],
            "requirements": spec["requirements"],
            "linked": self._linked_ids(spec),
            "current_hash": spec["hash"],
            "released_hash": spec["current"].snapshot_hash if spec["current"] else None,
            "sources": [source_dict(s) for s in await self.sources(project_id)],
        }

    # ── release ────────────────────────────────────────────────────────────

    async def release_article(
        self, project_id: uuid.UUID, article_id: uuid.UUID, actor_id: Any, note: str = ""
    ) -> Release:
        article = await self._article(project_id, article_id)
        spec = await self._spec(article)
        blocking = rules.errors(await self.article_findings(article, spec))
        if blocking:
            raise RequirementSpecError("release_refused", violations=[finding_dict(f) for f in blocking])
        if spec["current"] is not None and spec["current"].snapshot_hash == spec["hash"]:
            raise conflict("release_unchanged")
        previous = spec["releases"][0].version_no if spec["releases"] else 0
        issue = await self.repo.latest_brief_issue(project_id)
        for r in spec["releases"]:
            r.status = "superseded"
        row = Release(
            project_id=project_id,
            article_id=article.id,
            version_no=previous + 1,
            status="current",
            snapshot={
                "article": {
                    "code": article.code,
                    "title": article.title,
                    "article_kind": article.article_kind,
                    "attributes": article.attributes or {},
                },
                "lines": spec["lines"],
            },
            snapshot_hash=spec["hash"],
            line_count=len(spec["lines"]),
            brief_issue_id=issue.id if issue is not None else None,
            released_by=actor_id,
            released_at=_now(),
            note=note,
        )
        await self._insert(row, "release_exists")
        article.status = "released"
        article.released_version = row.version_no
        await self.session.flush()
        await self._audit(actor_id, "requirement_spec_release", row.id, "release")
        self._publish(
            "article.released",
            {"project_id": str(project_id), "article_id": str(article.id), "version_no": row.version_no},
        )
        return row

    async def release_view(self, project_id: uuid.UUID, release_id: uuid.UUID) -> dict[str, Any]:
        row = await self.repo.one(Release, project_id, release_id)
        if row is None:
            raise not_found("release_not_found")
        return release_dict(row, with_snapshot=True)

    async def release_sheet(self, project_id: uuid.UUID, release_id: uuid.UUID) -> dict[str, Any]:
        """What the printed sheet of a release says; the lines are the frozen ones, the BOQ links are live."""
        row = await self.repo.one(Release, project_id, release_id)
        if row is None:
            raise not_found("release_not_found")
        article = await self._article(project_id, row.article_id)
        spec = await self._spec(article)
        author = await self.session.get(User, row.released_by) if row.released_by else None
        ids = {uuid.UUID(str(line["requirement_id"])) for line in row.snapshot.get("lines", [])}
        superseded = row.status != "current"
        return sheet_data(
            snapshot=row.snapshot,
            version_no=row.version_no,
            released_at=row.released_at,
            released_by=(author.full_name or author.email) if author is not None else "",
            note=row.note,
            superseded_by=article.released_version if superseded else None,
            stale=not superseded and row.snapshot_hash != spec["hash"],
            verifications=[
                verification_dict(v) for v in await self.repo.verifications(article.id) if v.release_id == row.id
            ],
            links=await linked_items(self.session, project_id, ids),
            links_as_of=_now(),
        )

    # ── BOQ items of a requirement ─────────────────────────────────────────

    async def _applied_requirement(
        self, project_id: uuid.UUID, article_id: uuid.UUID, requirement_id: uuid.UUID
    ) -> None:
        article = await self._article(project_id, article_id)
        if requirement_id not in {t.requirement_id for t in await self.repo.targets(article.id)}:
            raise not_found("requirement_not_found")

    async def link_boq_item(
        self,
        project_id: uuid.UUID,
        article_id: uuid.UUID,
        requirement_id: uuid.UUID,
        position_id: uuid.UUID,
        actor_id: Any,
    ) -> None:
        """Link a requirement of the article to a BOQ item. Linking an item AI proposed confirms the proposal."""
        await self._applied_requirement(project_id, article_id, requirement_id)
        if not await item_in_project(self.session, project_id, position_id):
            raise not_found("boq_item_not_found")
        link = await RequirementsService(self.session).attach_position(
            requirement_id, PositionLinkCreate(position_id=position_id), user_id=_s(actor_id) or ""
        )
        if link.link_source == "ai" and not link.confirmed_by:
            link.confirmed_by = _s(actor_id) or ""
            await self.session.flush()
        await self._audit(actor_id, "requirement_spec_article", article_id, "link_boq_item")

    async def unlink_boq_item(
        self,
        project_id: uuid.UUID,
        article_id: uuid.UUID,
        requirement_id: uuid.UUID,
        position_id: uuid.UUID,
        actor_id: Any,
    ) -> None:
        await self._applied_requirement(project_id, article_id, requirement_id)
        items = (await linked_items(self.session, project_id, [requirement_id])).get(str(requirement_id), [])
        if str(position_id) not in {i["position_id"] for i in items}:
            raise not_found("boq_item_not_found")
        await RequirementsService(self.session).detach_position(requirement_id, position_id)
        await self._audit(actor_id, "requirement_spec_article", article_id, "unlink_boq_item")

    # ── resolution for an element ──────────────────────────────────────────

    async def resolve_element(self, project_id: uuid.UUID, element: dict[str, Any]) -> dict[str, Any]:
        """The specification that applies to one element, of a design-tools project or an imported model alike."""
        rows = {t.id: t for t in await self.repo.project_targets(project_id)}
        matched = resolver.targets_for_element([_target(t) for t in rows.values()], element)
        reqs = await self.repo.requirements(project_id, [t["requirement_id"] for t in matched])
        by_id = {rid: _req(r) for rid, r in reqs.items()}
        by_article: dict[uuid.UUID, list[dict[str, Any]]] = {}
        for t in matched:
            by_article.setdefault(rows[t["id"]].article_id, []).append(t)
        articles: list[dict[str, Any]] = []
        all_lines: list[dict[str, Any]] = []
        for article_id, ts in by_article.items():
            article = await self.repo.one(Article, project_id, article_id)
            if article is None:
                continue
            lines = resolver.spec_lines(by_id, ts)
            all_lines += lines
            articles.append(
                {
                    "code": article.code,
                    "title": article.title,
                    "status": article.status,
                    "released_version": article.released_version,
                    "lines": lines,
                }
            )
        articles.sort(key=lambda a: a["code"])
        return {
            "element": {k: v for k, v in element.items() if k in ("element_key", "ifc_class", "ifc_guid")},
            "articles": articles,
            "conflicts": [c.__dict__ for c in resolver.conflicts(all_lines)],
        }

    # ── resolution of requirements to elements ─────────────────────────────

    @staticmethod
    def _resolution_state(mark: dict[str, Any] | None, targets: list[Target]) -> str:
        if any(t.confirmed_by is not None for t in targets):
            return "resolved"
        if mark and mark.get("state") == "not_applicable":
            return "not_applicable"
        pending = [t for t in targets if t.confirmed_by is None]
        if len(pending) > 1:
            return "ambiguous"
        return "suggested" if pending else "missing"

    async def resolution_queue(self, project_id: uuid.UUID) -> dict[str, Any]:
        """The requirements whose elements nobody has settled: several suggestions, one, none, or set aside.

        In scope are the requirements read from this project's sources and every requirement a target names.
        A requirement with a confirmed target is resolved and leaves the queue.
        """
        targets = await self.repo.project_targets(project_id)
        by_req: dict[uuid.UUID, list[Target]] = {}
        for t in targets:
            by_req.setdefault(t.requirement_id, []).append(t)
        reqs = {r.id: r for r in await self.repo.source_requirements(project_id)}
        missing_ids = [rid for rid in by_req if rid not in reqs]
        reqs.update(await self.repo.requirements(project_id, missing_ids))
        articles = {a.id: a for a in await self.articles(project_id)}
        counts = dict.fromkeys(("ambiguous", "suggested", "missing", "not_applicable", "resolved"), 0)
        items: list[dict[str, Any]] = []
        for rid, req in reqs.items():
            mark = (req.metadata_ or {}).get(RESOLUTION_KEY)
            mine = by_req.get(rid, [])
            state = self._resolution_state(mark, mine)
            counts[state] += 1
            if state == "resolved":
                continue
            candidates = [
                {
                    "target_id": str(t.id),
                    "article_id": str(t.article_id),
                    "article_code": articles[t.article_id].code if t.article_id in articles else "",
                    "article_title": articles[t.article_id].title if t.article_id in articles else "",
                    "selector_kind": t.selector_kind,
                    "selector_ref": t.selector_ref,
                    "link_source": t.link_source,
                    "confidence": float(t.confidence) if t.confidence is not None else None,
                }
                for t in mine
                if t.confirmed_by is None
            ]
            candidates.sort(key=lambda c: (-(c["confidence"] or 0), c["article_code"], c["selector_ref"]))
            items.append(
                {
                    "requirement": _jsonable(_req(req)),
                    "state": state,
                    "candidates": candidates,
                    "note": str((mark or {}).get("note", "")) if state == "not_applicable" else "",
                }
            )
        items.sort(
            key=lambda i: (
                _QUEUE_ORDER[i["state"]],
                i["requirement"]["entity"].casefold(),
                i["requirement"]["attribute"].casefold(),
                i["requirement"]["id"],
            )
        )
        return {"items": items, "counts": counts}

    async def resolve_requirement(
        self,
        project_id: uuid.UUID,
        requirement_id: uuid.UUID,
        actor_id: Any,
        *,
        action: str,
        target_ids: list[uuid.UUID] | None = None,
        note: str = "",
    ) -> dict[str, Any]:
        """Settle one requirement: confirm the chosen targets, set it aside as not applicable, or reopen it.

        ``confirm`` keeps the chosen targets and drops the other unconfirmed suggestions of the requirement;
        ``not_applicable`` drops all suggestions and is refused once a target is confirmed.
        """
        if action not in RESOLUTION_ACTIONS:
            raise RequirementSpecError("resolution_action_unknown")
        req = (await self.repo.requirements(project_id, [requirement_id])).get(requirement_id)
        if req is None:
            raise not_found("requirement_not_found")
        targets = await self.repo.requirement_targets(project_id, requirement_id)
        meta = dict(req.metadata_ or {})
        if action == "confirm":
            chosen = set(target_ids or [])
            if not chosen:
                raise RequirementSpecError("resolution_needs_targets")
            if not chosen <= {t.id for t in targets}:
                raise not_found("target_not_found")
            for t in targets:
                if t.id in chosen and t.confirmed_by is None:
                    t.confirmed_by = actor_id
                    t.confirmed_at = _now()
                elif t.id not in chosen and t.confirmed_by is None:
                    await self.session.delete(t)
            meta.pop(RESOLUTION_KEY, None)
        elif action == "not_applicable":
            if any(t.confirmed_by is not None for t in targets):
                raise conflict("requirement_already_resolved")
            for t in targets:
                await self.session.delete(t)
            meta[RESOLUTION_KEY] = {
                "state": "not_applicable",
                "note": note[:500],
                "by": _s(actor_id),
                "at": _now().isoformat(),
            }
        else:
            meta.pop(RESOLUTION_KEY, None)
        req.metadata_ = meta
        await self.session.flush()
        await self._audit(actor_id, "requirement_spec_resolution", requirement_id, action)
        self._publish(
            "requirement.resolved",
            {"project_id": str(project_id), "requirement_id": str(requirement_id), "action": action},
        )
        remaining = await self.repo.requirement_targets(project_id, requirement_id)
        return {
            "requirement_id": str(requirement_id),
            "state": self._resolution_state(meta.get(RESOLUTION_KEY), remaining),
        }

    # ── verification ───────────────────────────────────────────────────────

    async def _verification_summary(self, article: Article, current: Release | None) -> dict[str, Any]:
        counts = {"pass": 0, "fail": 0, "waived": 0, "pending": 0, "unverified": 0}
        if current is None:
            return {"release_id": None, **counts, "total": 0}
        latest: dict[str, str] = {}
        for v in await self.repo.verifications(article.id):
            if v.release_id == current.id:
                latest[str(v.requirement_id)] = v.outcome
        ids = {line["requirement_id"] for line in current.snapshot.get("lines", [])}
        for rid in ids:
            counts[latest.get(rid, "unverified")] += 1
        return {"release_id": str(current.id), **counts, "total": len(ids)}

    async def record_verification(
        self,
        project_id: uuid.UUID,
        article_id: uuid.UUID,
        actor_id: Any,
        *,
        requirement_id: uuid.UUID,
        method: str,
        outcome: str,
        actual_value: str = "",
        evidence_ref: str = "",
        note: str = "",
    ) -> Verification:
        """Record proof for a requirement of the article's current release."""
        article = await self._article(project_id, article_id)
        current = (await self._spec(article))["current"]
        if current is None:
            raise conflict("article_not_released")
        if str(requirement_id) not in {line["requirement_id"] for line in current.snapshot.get("lines", [])}:
            raise not_found("requirement_not_in_release")
        if method not in VERIFICATION_METHODS:
            raise RequirementSpecError("method_unknown")
        if outcome not in OUTCOMES:
            raise RequirementSpecError("outcome_unknown")
        row = Verification(
            project_id=project_id,
            article_id=article.id,
            release_id=current.id,
            requirement_id=requirement_id,
            method=method,
            outcome=outcome,
            actual_value=actual_value[:500],
            evidence_ref=evidence_ref[:500],
            note=note,
            verified_by=actor_id,
            verified_at=_now(),
        )
        await self.repo.add(row)
        await self._audit(actor_id, "requirement_spec_verification", row.id, "create")
        self._publish(
            "verification.recorded",
            {
                "project_id": str(project_id),
                "article_id": str(article.id),
                "requirement_id": str(requirement_id),
                "outcome": outcome,
            },
        )
        return row

    async def check_release(
        self, project_id: uuid.UUID, article_id: uuid.UUID, actor_id: Any, actuals: dict[str, Any]
    ) -> dict[str, Any]:
        """Run the current release against measured values (``attribute`` or ``entity.attribute`` -> value).

        A line whose value is given is evaluated by the requirements evaluator and recorded as a ``model_check``
        verification; a line without a value is reported as missing and nothing is recorded for it.
        """
        article = await self._article(project_id, article_id)
        current = (await self._spec(article))["current"]
        if current is None:
            raise conflict("article_not_released")
        passed = failed = 0
        missing: set[str] = set()
        for line in current.snapshot.get("lines", []):
            key = next((k for k in (f"{line['entity']}.{line['attribute']}", line["attribute"]) if k in actuals), None)
            if key is None:
                missing.add(line["requirement_id"])
                continue
            result = evaluate(line["constraint_type"], line["constraint_value"], actuals[key])
            passed += result.passed
            failed += not result.passed
            await self.repo.add(
                Verification(
                    project_id=project_id,
                    article_id=article.id,
                    release_id=current.id,
                    requirement_id=uuid.UUID(line["requirement_id"]),
                    method="model_check",
                    outcome="pass" if result.passed else "fail",
                    actual_value=str(actuals[key])[:500],
                    note=result.reason,
                    verified_by=actor_id,
                    verified_at=_now(),
                )
            )
        await self._audit(actor_id, "requirement_spec_release", current.id, "check")
        return {"release_id": str(current.id), "passed": passed, "failed": failed, "missing": sorted(missing)}

    async def verifications(self, project_id: uuid.UUID, article_id: uuid.UUID) -> list[Verification]:
        await self._article(project_id, article_id)
        return await self.repo.verifications(article_id)
