# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Organisations on a project (ISO 19650 parties) and the information isolation they bring.

An organisation is the appointing party, the lead appointed party or an appointed
party (a task team). Its people are the members of a teams-module team created for
it, so project access keeps working through the usual team membership. A user
belongs to at most one organisation per project, which makes the owner of a new
container unambiguous.

Isolation rule, one predicate everywhere: a record is visible when it is not WIP,
has no owning organisation, or is owned by an organisation of the caller. The
project owner and system admins are never locked out (same convention as
``teams.access.hidden_entity_ids``). Refusals are 404 and lookups fail closed.
"""

from __future__ import annotations

import logging
import re
import uuid
from dataclasses import dataclass, field
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import String, and_, cast, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from app.core.events import publish_after_commit
from app.core.i18n import t
from app.modules.cde.models import ORG_ROLES, DocumentContainer, DocumentRevision, ProjectOrganisation
from app.modules.teams.models import Team, TeamMembership

logger = logging.getLogger(__name__)

#: Roles whose lead may invite organisations and assign people on the whole project.
MANAGING_ROLES = frozenset({"appointing_party", "lead_appointed_party"})

#: Declarative responsibility matrix per party: what each sees per CDE state and which gate it owns.
#: ``own`` = only the organisation's own records, ``all`` = every record in that state.
ORG_ROLE_MATRIX: list[dict[str, Any]] = [
    {
        "key": "appointing_party",
        "can_manage_organisations": True,
        "states": {"wip": "own", "shared": "all", "published": "all", "archived": "all"},
        "gates": ["acceptance"],
    },
    {
        "key": "lead_appointed_party",
        "can_manage_organisations": True,
        "states": {"wip": "own", "shared": "all", "published": "all", "archived": "all"},
        "gates": ["B"],
    },
    {
        "key": "appointed_party",
        "can_manage_organisations": False,
        "states": {"wip": "own", "shared": "all", "published": "all", "archived": "all"},
        "gates": ["A"],
    },
]

_CODE_RE = re.compile(r"^[A-Za-z0-9]{1,20}$")
_LIVE = ("invited", "active")


# ── caller scope and the visibility predicate ────────────────────────────────


@dataclass(frozen=True)
class OrgScope:
    """What one caller may see of organisation-owned WIP in one project."""

    bypass: bool
    org_ids: frozenset[uuid.UUID] = field(default_factory=frozenset)


async def _is_admin(session: AsyncSession, user_id: uuid.UUID) -> bool:
    from app.modules.users.models import User

    role = (await session.execute(select(User.role).where(User.id == user_id))).scalar_one_or_none()
    return role == "admin"


async def _is_owner(session: AsyncSession, project_id: uuid.UUID, user_id: uuid.UUID) -> bool:
    from app.modules.projects.models import Project

    owner = (await session.execute(select(Project.owner_id).where(Project.id == project_id))).scalar_one_or_none()
    return owner is not None and str(owner) == str(user_id)


def _uuid(value: Any) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value))
    except (ValueError, TypeError, AttributeError):
        return None


async def user_org_ids(session: AsyncSession, project_id: uuid.UUID, user_id: uuid.UUID) -> frozenset[uuid.UUID]:
    """Live organisations of ``project_id`` whose team ``user_id`` belongs to."""
    stmt = (
        select(ProjectOrganisation.id)
        .join(TeamMembership, TeamMembership.team_id == ProjectOrganisation.team_id)
        .where(
            ProjectOrganisation.project_id == project_id,
            ProjectOrganisation.status.in_(_LIVE),
            TeamMembership.user_id == user_id,
        )
    )
    return frozenset((await session.execute(stmt)).scalars().all())


async def org_scope(session: AsyncSession, project_id: uuid.UUID, user_id: Any) -> OrgScope:
    """Resolve the caller's scope. ``None`` (a system call) sees everything; a bad id sees no WIP."""
    if user_id is None:
        return OrgScope(bypass=True)
    uid = _uuid(user_id)
    if uid is None:
        return OrgScope(bypass=False)
    try:
        if await _is_admin(session, uid) or await _is_owner(session, project_id, uid):
            return OrgScope(bypass=True)
        return OrgScope(bypass=False, org_ids=await user_org_ids(session, project_id, uid))
    except Exception:  # noqa: BLE001 - fail closed, never fail open
        logger.exception("organisation scope lookup failed for project %s", project_id)
        return OrgScope(bypass=False)


def container_visible(scope: OrgScope) -> ColumnElement[bool] | None:
    """SQL predicate for containers the scope may see (``None`` = no restriction)."""
    if scope.bypass:
        return None
    arms = [DocumentContainer.cde_state != "wip", DocumentContainer.owner_org_id.is_(None)]
    if scope.org_ids:
        arms.append(DocumentContainer.owner_org_id.in_(sorted(scope.org_ids, key=str)))
    return or_(*arms)


def viewer_container_visible(viewer: Any) -> ColumnElement[bool]:
    """Container predicate for a viewer across any number of projects, resolved in SQL.

    Same rule as :func:`container_visible` per row (admin, project owner, own organisation);
    no viewer (snapshots, alerts) sees no organisation's WIP.
    """
    from app.modules.projects.models import Project
    from app.modules.users.models import User

    uid = _uuid(viewer) if viewer is not None else None
    if uid is None:
        return container_visible(OrgScope(bypass=False))  # type: ignore[return-value]
    own_orgs = (
        select(ProjectOrganisation.id)
        .join(TeamMembership, TeamMembership.team_id == ProjectOrganisation.team_id)
        .where(ProjectOrganisation.status.in_(_LIVE), TeamMembership.user_id == uid)
    )
    return or_(
        DocumentContainer.cde_state != "wip",
        DocumentContainer.owner_org_id.is_(None),
        DocumentContainer.owner_org_id.in_(own_orgs),
        DocumentContainer.project_id.in_(select(Project.id).where(Project.owner_id == uid)),
        select(User.id).where(User.id == uid, User.role == "admin").exists(),
    )


def _wip_container_document_ids():
    """Document ids materialised from revisions of WIP containers."""
    return (
        select(DocumentRevision.document_id)
        .join(DocumentContainer, DocumentContainer.id == DocumentRevision.container_id)
        .where(DocumentContainer.cde_state == "wip", DocumentRevision.document_id.isnot(None))
    )


def document_visible(scope: OrgScope) -> ColumnElement[bool] | None:
    """SQL predicate for Documents hub rows the scope may see (``None`` = no restriction).

    A document is WIP when its own ``cde_state`` says so or when it came from a revision
    of a container that is still WIP.
    """
    if scope.bypass:
        return None
    from app.modules.documents.models import Document

    not_wip = and_(
        func.coalesce(Document.cde_state, "") != "wip",
        cast(Document.id, String).notin_(_wip_container_document_ids()),
    )
    arms = [Document.owner_org_id.is_(None), not_wip]
    if scope.org_ids:
        arms.append(Document.owner_org_id.in_(sorted(scope.org_ids, key=str)))
    return or_(*arms)


def container_is_visible(scope: OrgScope, container: Any) -> bool:
    """The same rule as :func:`container_visible`, for rows already in memory."""
    return (
        scope.bypass
        or container.cde_state != "wip"
        or container.owner_org_id is None
        or container.owner_org_id in scope.org_ids
    )


def _not_found() -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")


async def assert_container_visible(session: AsyncSession, container: Any, user_id: Any) -> None:
    """404 when a container is another organisation's WIP. Call after the project-access check."""
    if container.cde_state != "wip" or container.owner_org_id is None:
        return
    if not container_is_visible(await org_scope(session, container.project_id, user_id), container):
        raise _not_found()


async def document_hidden(session: AsyncSession, doc: Any, user_id: Any) -> bool:
    """True when the caller may not see this Documents hub row."""
    owner = getattr(doc, "owner_org_id", None)
    if owner is None:
        return False
    scope = await org_scope(session, doc.project_id, user_id)
    if scope.bypass or owner in scope.org_ids:
        return False
    if getattr(doc, "cde_state", None) == "wip":
        return True
    stmt = _wip_container_document_ids().where(DocumentRevision.document_id == str(doc.id)).limit(1)
    return (await session.execute(stmt)).first() is not None


async def assert_document_visible(session: AsyncSession, doc: Any, user_id: Any) -> None:
    """404 when a document is another organisation's WIP."""
    if await document_hidden(session, doc, user_id):
        raise _not_found()


async def hidden_document_ids(session: AsyncSession, project_id: uuid.UUID, user_id: Any, ids: list[str]) -> set[str]:
    """The subset of document ids (as strings) the caller may not see."""
    if not ids:
        return set()
    scope = await org_scope(session, project_id, user_id)
    clause = document_visible(scope)
    if clause is None:
        return set()
    from app.modules.documents.models import Document

    wanted = [i for i in (_uuid(x) for x in ids) if i is not None]
    stmt = select(Document.id).where(Document.project_id == project_id, Document.id.in_(wanted), clause)
    visible = {str(row[0]) for row in (await session.execute(stmt)).all()}
    return {i for i in ids if i not in visible}


# ── membership lookups ───────────────────────────────────────────────────────


async def org_of_user(session: AsyncSession, project_id: uuid.UUID, user_id: Any) -> ProjectOrganisation | None:
    """The live organisation ``user_id`` belongs to on the project, if any."""
    uid = _uuid(user_id)
    if uid is None:
        return None
    ids = await user_org_ids(session, project_id, uid)
    if not ids:
        return None
    return await session.get(ProjectOrganisation, sorted(ids, key=str)[0])


async def list_orgs(
    session: AsyncSession, project_id: uuid.UUID, *, live_only: bool = True
) -> list[ProjectOrganisation]:
    stmt = select(ProjectOrganisation).where(ProjectOrganisation.project_id == project_id)
    if live_only:
        stmt = stmt.where(ProjectOrganisation.status.in_(_LIVE))
    return list((await session.execute(stmt.order_by(ProjectOrganisation.code))).scalars().all())


async def orgs_by_id(session: AsyncSession, ids: set[uuid.UUID]) -> dict[uuid.UUID, ProjectOrganisation]:
    if not ids:
        return {}
    rows = (await session.execute(select(ProjectOrganisation).where(ProjectOrganisation.id.in_(ids)))).scalars()
    return {o.id: o for o in rows}


async def members_of(session: AsyncSession, org: ProjectOrganisation) -> list[dict[str, Any]]:
    from app.modules.users.models import User

    if org.team_id is None:
        return []
    stmt = (
        select(TeamMembership.user_id, TeamMembership.role, User.email, User.full_name)
        .join(User, User.id == TeamMembership.user_id)
        .where(TeamMembership.team_id == org.team_id)
        .order_by(User.email)
    )
    return [
        {"user_id": uid, "role": role, "email": email or "", "full_name": name or ""}
        for uid, role, email, name in (await session.execute(stmt)).all()
    ]


async def container_counts(session: AsyncSession, project_id: uuid.UUID) -> dict[uuid.UUID, int]:
    stmt = (
        select(DocumentContainer.owner_org_id, func.count())
        .where(DocumentContainer.project_id == project_id, DocumentContainer.owner_org_id.isnot(None))
        .group_by(DocumentContainer.owner_org_id)
    )
    return {k: v for k, v in (await session.execute(stmt)).all()}


# ── authority ────────────────────────────────────────────────────────────────


async def _is_org_lead(session: AsyncSession, org: ProjectOrganisation, user_id: uuid.UUID) -> bool:
    if org.lead_user_id is not None and str(org.lead_user_id) == str(user_id):
        return True
    if org.team_id is None:
        return False
    stmt = select(TeamMembership.id).where(
        TeamMembership.team_id == org.team_id, TeamMembership.user_id == user_id, TeamMembership.role == "lead"
    )
    return (await session.execute(stmt)).first() is not None


async def can_manage_project(session: AsyncSession, project_id: uuid.UUID, user_id: Any) -> bool:
    """Admin, project owner, or the lead of a live appointing / lead appointed party."""
    uid = _uuid(user_id)
    if uid is None:
        return False
    if await _is_admin(session, uid) or await _is_owner(session, project_id, uid):
        return True
    for org in await list_orgs(session, project_id):
        if org.status == "active" and org.role in MANAGING_ROLES and await _is_org_lead(session, org, uid):
            return True
    return False


async def _require_manage(session: AsyncSession, project_id: uuid.UUID, user_id: Any) -> None:
    if not await can_manage_project(session, project_id, user_id):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not allowed to manage organisations")


async def can_manage_members(session: AsyncSession, org: ProjectOrganisation, user_id: Any) -> bool:
    """The org's own lead (while active), or anyone who can manage the project."""
    uid = _uuid(user_id)
    if uid is not None and org.status == "active" and await _is_org_lead(session, org, uid):
        return True
    return await can_manage_project(session, org.project_id, user_id)


async def _require_manage_members(session: AsyncSession, org: ProjectOrganisation, user_id: Any) -> None:
    if not await can_manage_members(session, org, user_id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail=t("cde.errors.manage_organisations_forbidden")
        )


# ── naming integration ───────────────────────────────────────────────────────


def code_problems(code: str, scheme: Any | None) -> list[str]:
    """Why an originator code cannot be used, checked against the mask in force when there is one."""
    if not _CODE_RE.fullmatch(code or ""):
        return ["org_code_format"]
    if scheme is None:
        return []
    from app.core import naming_scheme as ns

    problems = []
    if not re.fullmatch(scheme.allowed_chars, code.upper() if scheme.case != "any" else code):
        problems.append("org_code_chars")
    f = scheme.field("originator")
    if f is not None and ns.field_issue(scheme, f.model_copy(update={"code_list": "free"}), code) is not None:
        problems.append("org_code_mask")
    return problems


def code_warnings(code: str, scheme: Any | None) -> list[str]:
    """Soft findings: the mask keeps an explicit originator list that does not contain the code."""
    if scheme is None:
        return []
    f = scheme.field("originator")
    codes = f.codes() if f is not None else None
    return ["org_code_not_in_mask_list"] if codes is not None and code not in codes else []


async def with_org_codes(session: AsyncSession, project_id: uuid.UUID, rules: Any) -> Any:
    """The naming rules with the organisations' codes as the originator code list.

    Only for a mask whose originator field is free text: an explicit list the project
    typed keeps priority. Applied at evaluation time only, never written back.
    """
    scheme = getattr(rules, "scheme", None)
    if scheme is None:
        return rules
    f = scheme.field("originator")
    if f is None or f.code_list != "free":
        return rules
    orgs = await list_orgs(session, project_id)
    if not orgs:
        return rules
    from app.core.naming_scheme import CodeListEntry

    entries = [CodeListEntry(code=o.code, labels={"en": o.name}) for o in orgs]
    fields = [x.model_copy(update={"code_list": entries}) if x.code == "originator" else x for x in scheme.fields]
    from dataclasses import replace

    return replace(rules, scheme=scheme.model_copy(update={"fields": fields}))


async def _project_scheme(session: AsyncSession, project_id: uuid.UUID) -> Any | None:
    from app.modules.cde.naming_service import get_naming_rules

    try:
        return (await get_naming_rules(session, project_id)).scheme
    except Exception:  # noqa: BLE001 - the mask is advisory for the code check
        logger.exception("naming rules unavailable for project %s", project_id)
        return None


async def originator_mismatches(session: AsyncSession, project_id: uuid.UUID) -> list[dict[str, Any]]:
    """Containers whose originator code is not the code of the organisation that owns them."""
    stmt = (
        select(
            DocumentContainer.id,
            DocumentContainer.container_code,
            DocumentContainer.originator_code,
            ProjectOrganisation.code,
        )
        .join(ProjectOrganisation, ProjectOrganisation.id == DocumentContainer.owner_org_id)
        .where(DocumentContainer.project_id == project_id)
    )
    return [
        {"id": str(cid), "name": code, "originator": orig or "", "org_code": org_code}
        for cid, code, orig, org_code in (await session.execute(stmt)).all()
        if (orig or "").upper() != org_code.upper()
    ]


# ── writes ───────────────────────────────────────────────────────────────────


def _event(session: AsyncSession, verb: str, org: ProjectOrganisation, actor: Any, **extra: Any) -> None:
    publish_after_commit(
        session,
        f"cde.organisation.{verb}",
        {
            "organisation_id": str(org.id),
            "project_id": str(org.project_id),
            "code": org.code,
            "role": org.role,
            "user_id": str(actor) if actor else None,
            **extra,
        },
        source_module="oe_cde",
    )


async def _audit(session: AsyncSession, action: str, org: ProjectOrganisation, actor: Any, **details: Any) -> None:
    from app.core.audit import audit_log

    try:
        async with session.begin_nested():
            await audit_log(
                session,
                action=action,
                entity_type="cde_organisation",
                entity_id=str(org.id),
                user_id=str(actor) if actor else None,
                details={"project_id": str(org.project_id), "code": org.code, **details},
            )
    except Exception:  # noqa: BLE001 - the audit trail must not undo the change it records
        logger.exception("audit write failed for organisation %s", org.id)


async def _notify_lead(session: AsyncSession, org: ProjectOrganisation, actor: Any) -> None:
    if org.lead_user_id is None or str(org.lead_user_id) == str(actor):
        return
    from app.modules.notifications.service import NotificationService

    try:
        async with session.begin_nested():
            await NotificationService(session).create(
                user_id=org.lead_user_id,
                notification_type="cde_org_invited",
                title_key="cde.org_notif_invited_title",
                body_key="cde.org_notif_invited_body",
                body_context={"organisation": org.name, "code": org.code, "role": org.role},
                entity_type="cde_organisation",
                entity_id=str(org.id),
                action_url=f"/projects/{org.project_id}/settings#organisations",
            )
    except Exception:  # noqa: BLE001 - a lost notice must not undo the invitation
        logger.exception("invitation notice failed for organisation %s", org.id)


async def _check_code(session: AsyncSession, project_id: uuid.UUID, code: str, exclude: uuid.UUID | None) -> None:
    problems = code_problems(code, await _project_scheme(session, project_id))
    if problems:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=problems[0])
    stmt = select(ProjectOrganisation.id).where(
        ProjectOrganisation.project_id == project_id,
        func.upper(ProjectOrganisation.code) == code.upper(),
    )
    if exclude is not None:
        stmt = stmt.where(ProjectOrganisation.id != exclude)
    if (await session.execute(stmt)).first() is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="org_code_taken")


async def _ensure_member(session: AsyncSession, org: ProjectOrganisation, user_id: uuid.UUID, role: str) -> None:
    """Put a user in the organisation's team; 409 when they already sit in another one of the project."""
    from app.modules.users.models import User

    user = await session.get(User, user_id)
    if user is None or not getattr(user, "is_active", True):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    current = await user_org_ids(session, org.project_id, user_id)
    if current - {org.id}:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="user_in_other_org")
    existing = (
        await session.execute(
            select(TeamMembership).where(TeamMembership.team_id == org.team_id, TeamMembership.user_id == user_id)
        )
    ).scalar_one_or_none()
    if existing is not None:
        existing.role = role
    else:
        session.add(TeamMembership(team_id=org.team_id, user_id=user_id, role=role))
    await session.flush()


async def get_org(session: AsyncSession, org_id: uuid.UUID) -> ProjectOrganisation:
    org = await session.get(ProjectOrganisation, org_id)
    if org is None:
        raise _not_found()
    return org


async def invite_org(session: AsyncSession, data: Any, actor: Any) -> ProjectOrganisation:
    """Add an organisation to the project, create its team, seat and notify its lead."""
    await _require_manage(session, data.project_id, actor)
    if data.role not in ORG_ROLES:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="org_role")
    code = data.code.strip().upper()
    await _check_code(session, data.project_id, code, None)
    team = Team(project_id=data.project_id, name=data.name[:255], metadata_={"cde_org_code": code})
    session.add(team)
    await session.flush()
    org = ProjectOrganisation(
        project_id=data.project_id,
        name=data.name,
        code=code,
        role=data.role,
        status="invited",
        contact_id=data.contact_id,
        team_id=team.id,
        lead_user_id=data.lead_user_id,
        invited_by=str(actor) if actor else None,
    )
    session.add(org)
    await session.flush()
    team.metadata_ = {"cde_org_code": code, "cde_org_id": str(org.id)}
    if data.lead_user_id is not None:
        await _ensure_member(session, org, data.lead_user_id, "lead")
    await _audit(session, "invite", org, actor, role=org.role, lead_user_id=str(data.lead_user_id or ""))
    await _notify_lead(session, org, actor)
    _event(session, "invited", org, actor, lead_user_id=str(data.lead_user_id) if data.lead_user_id else None)
    return org


async def update_org(session: AsyncSession, org: ProjectOrganisation, data: Any, actor: Any) -> ProjectOrganisation:
    await _require_manage(session, org.project_id, actor)
    changes = data.model_dump(exclude_unset=True)
    if "code" in changes and changes["code"]:
        changes["code"] = changes["code"].strip().upper()
        await _check_code(session, org.project_id, changes["code"], org.id)
    new_lead = changes.get("lead_user_id")
    for key, value in changes.items():
        if value is not None or key in ("contact_id", "lead_user_id"):
            setattr(org, key, value)
    await session.flush()
    if new_lead is not None:
        await _ensure_member(session, org, new_lead, "lead")
        await _notify_lead(session, org, actor)
    await _audit(session, "update", org, actor, changes={k: str(v) for k, v in changes.items()})
    _event(session, "updated", org, actor, fields=sorted(changes))
    return org


async def accept_org(session: AsyncSession, org: ProjectOrganisation, actor: Any) -> ProjectOrganisation:
    """The organisation's lead (or a manager) accepts the invitation."""
    uid = _uuid(actor)
    if org.status != "invited":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="org_not_invited")
    if uid is None or not (
        await _is_org_lead(session, org, uid) or await can_manage_project(session, org.project_id, uid)
    ):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not allowed")
    org.status = "active"
    await session.flush()
    await _audit(session, "accept", org, actor)
    _event(session, "accepted", org, actor)
    return org


async def remove_org(session: AsyncSession, org: ProjectOrganisation, actor: Any) -> None:
    """Take an organisation off the project: its people lose the access it gave them."""
    await _require_manage(session, org.project_id, actor)
    org.status = "removed"
    if org.team_id is not None:
        for m in (await session.execute(select(TeamMembership).where(TeamMembership.team_id == org.team_id))).scalars():
            await session.delete(m)
    await session.flush()
    await _audit(session, "remove", org, actor)
    _event(session, "removed", org, actor)


async def add_member(
    session: AsyncSession, org: ProjectOrganisation, user_id: uuid.UUID, role: str, actor: Any
) -> None:
    await _require_manage_members(session, org, actor)
    if org.status == "removed":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="org_removed")
    await _ensure_member(session, org, user_id, role)
    await _audit(session, "member_add", org, actor, member=str(user_id), member_role=role)
    _event(session, "member_added", org, actor, member_id=str(user_id), member_role=role)


async def remove_member(session: AsyncSession, org: ProjectOrganisation, user_id: uuid.UUID, actor: Any) -> None:
    await _require_manage_members(session, org, actor)
    row = (
        await session.execute(
            select(TeamMembership).where(TeamMembership.team_id == org.team_id, TeamMembership.user_id == user_id)
        )
    ).scalar_one_or_none()
    if row is None:
        raise _not_found()
    await session.delete(row)
    if org.lead_user_id is not None and str(org.lead_user_id) == str(user_id):
        org.lead_user_id = None
    await session.flush()
    await _audit(session, "member_remove", org, actor, member=str(user_id))
    _event(session, "member_removed", org, actor, member_id=str(user_id))


__all__ = [
    "MANAGING_ROLES",
    "ORG_ROLE_MATRIX",
    "OrgScope",
    "accept_org",
    "add_member",
    "can_manage_members",
    "assert_container_visible",
    "assert_document_visible",
    "can_manage_project",
    "code_problems",
    "code_warnings",
    "container_is_visible",
    "container_visible",
    "document_hidden",
    "document_visible",
    "hidden_document_ids",
    "invite_org",
    "list_orgs",
    "org_of_user",
    "org_scope",
    "remove_member",
    "remove_org",
    "update_org",
    "with_org_codes",
]
