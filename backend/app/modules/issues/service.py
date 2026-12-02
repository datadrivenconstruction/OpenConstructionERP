# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Issues register service: server-side aggregation, filters, KPIs, saved views.

Every source keeps its own table and its own due-date type (datetime on punch,
clash and BCF; date on NCR and neighbour complaints; ISO text on RFI and tasks)
and its assignee is free text in half of them, so a SQL ``UNION`` would have to
coerce all of that in the database. Instead each collector reads its own rows
with the project, status and document filters pushed into SQL, the rows are
normalised to :class:`IssueRow`, and the remaining filters, the counts, the
sort and the page are applied here. A source is skipped when the caller lacks
its read permission, and a failing source only blanks its own rows.
"""

from __future__ import annotations

import logging
import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.party_names import canonical_id, resolve_party_names
from app.modules.issues.linkage import staleness_for
from app.modules.issues.models import IssueGuestResponse, IssueSavedView
from app.modules.issues.presets import preset_for, week_bounds
from app.modules.issues.schemas import (
    IssueCounts,
    IssueFilters,
    IssueKpisResponse,
    IssueListResponse,
    IssueOut,
    SavedViewCreate,
    SavedViewUpdate,
    SourceKpi,
    SourceStateOut,
    StalenessOut,
)
from app.modules.issues.sources import (
    ISSUE_SOURCES,
    PRIORITY_RANK,
    IssueRow,
    IssueSource,
    SourceContext,
)

logger = logging.getLogger(__name__)

DEFAULT_STATUSES: tuple[str, ...] = ("open", "in_progress", "resolved")
MAX_PAGE = 500


# ── who is asking ────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Viewer:
    """The caller, as far as the register needs to know.

    ``user_id=None`` reads as nobody in particular, so private tasks stay
    hidden: a system read (KPIs, validation) keeps the default admin role and
    sees every source; a guest link reads with its creator's role, so a guest
    never sees a source the person who shared it could not.
    """

    user_id: str | None = None
    role: str = "admin"
    permissions: tuple[str, ...] = ()

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> Viewer:
        return cls(
            user_id=str(payload.get("sub") or "") or None,
            role=str(payload.get("role") or ""),
            permissions=tuple(payload.get("permissions") or ()),
        )

    def can(self, permission: str) -> bool:
        if self.role == "admin" or permission in self.permissions:
            return True
        from app.core.permissions import permission_registry

        return permission_registry.role_has_permission(self.role, permission)


@dataclass
class Directory:
    """Who belongs with whom on one project, for "me", "my team" and company filters."""

    me: set[str] = field(default_factory=set)
    team: set[str] = field(default_factory=set)
    company_of: dict[str, str] = field(default_factory=dict)


async def load_directory(session: AsyncSession, project_id: uuid.UUID, user_id: str | None) -> Directory:
    """Read the project roster and team memberships once per request."""
    d = Directory()
    me = canonical_id(user_id) if user_id else None
    if me:
        d.me.add(me)
    roster: list[Any] = []
    memberships: list[tuple[str, str]] = []
    try:
        from app.modules.teams.models import RosterMember, Team, TeamMembership

        async with session.begin_nested():
            roster = list(
                (
                    await session.execute(
                        select(
                            RosterMember.user_id,
                            RosterMember.contact_id,
                            RosterMember.company_name,
                            RosterMember.team_id,
                        ).where(RosterMember.project_id == project_id)
                    )
                ).all()
            )
            memberships = [
                (canonical_id(u), canonical_id(t))
                for u, t in (
                    await session.execute(
                        select(TeamMembership.user_id, TeamMembership.team_id)
                        .join(Team, Team.id == TeamMembership.team_id)
                        .where(Team.project_id == project_id)
                    )
                ).all()
            ]
    except Exception:  # noqa: BLE001 - teams module optional
        logger.debug("issues: roster lookup failed", exc_info=True)

    my_teams: set[str] = set()
    my_companies: set[str] = set()
    for user, contact, company, team in roster:
        tokens = {canonical_id(x) for x in (user, contact) if x}
        name = (company or "").strip()
        for tok in tokens:
            if name:
                d.company_of.setdefault(tok, name)
        if me and user and canonical_id(user) == me:
            if contact:
                d.me.add(canonical_id(contact))
            if team:
                my_teams.add(canonical_id(team))
            if name:
                my_companies.add(name.lower())
    for u, t in memberships:
        if me and u == me:
            my_teams.add(t)
    d.team |= d.me
    for user, contact, company, team in roster:
        same_team = team is not None and canonical_id(team) in my_teams
        same_company = bool((company or "").strip()) and (company or "").strip().lower() in my_companies
        if same_team or same_company:
            d.team |= {canonical_id(x) for x in (user, contact) if x}
    d.team |= {u for u, t in memberships if t in my_teams}
    return d


async def _fill_contact_companies(session: AsyncSession, rows: list[IssueRow], d: Directory) -> None:
    """Companies of contact-id assignees that are not on the roster."""
    wanted = set()
    for r in rows:
        if r.assignee:
            tok = canonical_id(r.assignee)
            if tok not in d.company_of and tok != r.assignee.strip():
                wanted.add(tok)
            elif tok not in d.company_of:
                try:
                    uuid.UUID(tok)
                    wanted.add(tok)
                except ValueError:
                    pass
    if not wanted:
        return
    try:
        from app.modules.contacts.models import Contact

        async with session.begin_nested():
            res = await session.execute(
                select(Contact.id, Contact.company_name).where(Contact.id.in_([uuid.UUID(w) for w in wanted]))
            )
            for cid, company in res.all():
                if company:
                    d.company_of[canonical_id(cid)] = company
    except Exception:  # noqa: BLE001 - contacts module optional
        logger.debug("issues: contact company lookup failed", exc_info=True)


# ── collection ───────────────────────────────────────────────────────────────


@dataclass
class Collected:
    rows: list[IssueRow]
    states: list[SourceStateOut]


async def collect(
    session: AsyncSession,
    project_id: uuid.UUID,
    viewer: Viewer,
    filters: IssueFilters,
    *,
    include_closed: bool,
) -> Collected:
    """Run every permitted source collector, each in its own savepoint."""
    wanted = set(filters.sources) if filters.sources else None
    ctx = SourceContext(
        project_id=project_id,
        include_closed=include_closed,
        document_id=filters.document_id,
        user_id=viewer.user_id,
    )
    rows: list[IssueRow] = []
    states: list[SourceStateOut] = []
    for src in ISSUE_SOURCES:
        if wanted is not None and src.key not in wanted:
            continue
        if not viewer.can(src.permission):
            states.append(SourceStateOut(source=src.key, status="disabled"))
            continue
        got = await _run_source(session, src, ctx)
        if got is None:
            states.append(SourceStateOut(source=src.key, status="error"))
            continue
        rows.extend(got)
        states.append(SourceStateOut(source=src.key, status="ok", truncated=len(got) >= ctx.cap))
    if viewer.user_id:
        from app.modules.cde.organisations import hidden_document_ids

        linked = [r.document_id for r in rows if r.document_id]
        hidden = await hidden_document_ids(session, project_id, viewer.user_id, linked) if linked else set()
        rows = [r for r in rows if not r.document_id or str(r.document_id) not in hidden]
    return Collected(rows=rows, states=states)


async def _run_source(session: AsyncSession, src: IssueSource, ctx: SourceContext) -> list[IssueRow] | None:
    try:
        async with session.begin_nested():
            return await src.collect(session, ctx)
    except ModuleNotFoundError:
        return []
    except Exception:  # noqa: BLE001 - one broken source must not take the register down
        logger.warning("issues: source %s failed", src.key, exc_info=True)
        return None


# ── filtering ────────────────────────────────────────────────────────────────


def is_overdue(row: IssueRow, as_of: date) -> bool:
    return row.status != "closed" and row.due_date is not None and row.due_date < as_of


def _company(row: IssueRow, d: Directory) -> str | None:
    if not row.assignee:
        return None
    return d.company_of.get(canonical_id(row.assignee))


def matches(
    row: IssueRow,
    f: IssueFilters,
    d: Directory,
    *,
    as_of: date,
    week: tuple[date, date],
    statuses: set[str],
) -> bool:
    """Every filter that was not already pushed into the source's SQL."""
    if row.status not in statuses:
        return False
    if f.ids and row.id not in f.ids:
        return False
    if f.priorities and row.priority not in f.priorities:
        return False
    assignee = canonical_id(row.assignee) if row.assignee else None
    if f.assignee:
        wanted = f.assignee.strip()
        if wanted == "__none__":
            if assignee:
                return False
        elif assignee != canonical_id(wanted) and (row.assignee or "").strip().lower() != wanted.lower():
            return False
    if f.assigned_to_me and assignee not in d.me:
        return False
    if f.issued_by_me and (not row.raised_by or canonical_id(row.raised_by) not in d.me):
        return False
    if f.raised_by and (not row.raised_by or canonical_id(row.raised_by) != canonical_id(f.raised_by)):
        return False
    if f.my_team and assignee not in d.team:
        return False
    if f.company and (_company(row, d) or "").lower() != f.company.strip().lower():
        return False
    if f.overdue and not is_overdue(row, as_of):
        return False
    if f.due_this_week and (row.due_date is None or not week[0] <= row.due_date <= week[1]):
        return False
    if f.due_from and (row.due_date is None or row.due_date < f.due_from):
        return False
    if f.due_to and (row.due_date is None or row.due_date > f.due_to):
        return False
    if f.file_version_id and (row.file_version_id or "") != f.file_version_id:
        return False
    if f.location and f.location.strip().lower() not in (row.location or "").lower():
        return False
    if f.q:
        needle = f.q.strip().lower()
        hay = f"{row.title} {row.reference or ''} {row.location or ''}".lower()
        if needle not in hay:
            return False
    return True


def _far() -> date:
    return date.max


def sort_rows(rows: list[IssueRow], key: str) -> list[IssueRow]:
    """``priority``: most urgent first; ``due``: soonest due first; ``created``: newest first."""
    epoch = datetime.min.replace(tzinfo=UTC)
    if key == "due":
        return sorted(rows, key=lambda r: (r.due_date or _far(), -PRIORITY_RANK[r.priority], r.id))
    if key == "created":
        return sorted(rows, key=lambda r: (r.created_at or epoch, r.id), reverse=True)
    return sorted(rows, key=lambda r: (-PRIORITY_RANK[r.priority], r.due_date or _far(), r.id))


# ── the register ─────────────────────────────────────────────────────────────


async def _project_country(session: AsyncSession, project_id: uuid.UUID) -> str | None:
    from app.modules.projects.models import Project

    return (await session.execute(select(Project.country_code).where(Project.id == project_id))).scalar_one_or_none()


@dataclass
class Register:
    """The filtered, sorted register before paging."""

    rows: list[IssueRow]
    states: list[SourceStateOut]
    directory: Directory
    as_of: date
    week: tuple[date, date]
    staleness: dict[str, StalenessOut | None] = field(default_factory=dict)


async def build_register(
    session: AsyncSession,
    project_id: uuid.UUID,
    viewer: Viewer,
    filters: IssueFilters,
    *,
    sort: str = "priority",
    as_of: date | None = None,
) -> Register:
    """Collect, filter and sort the register of one project."""
    as_of = as_of or datetime.now(tz=UTC).date()
    preset = preset_for(await _project_country(session, project_id))
    week = week_bounds(as_of, int(preset.get("week_start", 1)))
    statuses = set(filters.statuses or DEFAULT_STATUSES)
    collected = await collect(session, project_id, viewer, filters, include_closed="closed" in statuses)
    directory = await load_directory(session, project_id, viewer.user_id)
    await _fill_contact_companies(session, collected.rows, directory)
    rows = [r for r in collected.rows if matches(r, filters, directory, as_of=as_of, week=week, statuses=statuses)]
    reg = Register(rows=rows, states=collected.states, directory=directory, as_of=as_of, week=week)
    if filters.stale_only:
        await _attach_staleness(session, reg, rows)
        reg.rows = [r for r in rows if (s := reg.staleness.get(r.id)) is not None and s.is_stale]
    reg.rows = sort_rows(reg.rows, sort)
    counts_by_source: dict[str, int] = defaultdict(int)
    for r in reg.rows:
        counts_by_source[r.source] += 1
    for st in reg.states:
        st.count = counts_by_source.get(st.source, 0)
    return reg


async def _attach_staleness(session: AsyncSession, reg: Register, rows: list[IssueRow]) -> None:
    cache: dict[tuple[str | None, str | None], StalenessOut | None] = {}
    for r in rows:
        if r.id in reg.staleness:
            continue
        if not r.document_id and not r.file_version_id:
            reg.staleness[r.id] = None
            continue
        key = (r.document_id, r.file_version_id)
        if key not in cache:
            s = await staleness_for(session, document_id=r.document_id, file_version_id=r.file_version_id)
            cache[key] = StalenessOut(**s.__dict__) if s else None
        reg.staleness[r.id] = cache[key]


def counts_for(reg: Register) -> IssueCounts:
    c = IssueCounts(total=len(reg.rows))
    by_source: dict[str, int] = defaultdict(int)
    by_status: dict[str, int] = defaultdict(int)
    by_priority: dict[str, int] = defaultdict(int)
    for r in reg.rows:
        by_source[r.source] += 1
        by_status[r.status] += 1
        by_priority[r.priority] += 1
        if is_overdue(r, reg.as_of):
            c.overdue += 1
        if r.due_date and reg.week[0] <= r.due_date <= reg.week[1] and r.status != "closed":
            c.due_this_week += 1
        assignee = canonical_id(r.assignee) if r.assignee else None
        if assignee is None:
            c.unassigned += 1
        elif assignee in reg.directory.me:
            c.assigned_to_me += 1
        if r.raised_by and canonical_id(r.raised_by) in reg.directory.me:
            c.issued_by_me += 1
    c.by_source, c.by_status, c.by_priority = dict(by_source), dict(by_status), dict(by_priority)
    return c


async def _guest_response_counts(session: AsyncSession, project_id: uuid.UUID, rows: list[IssueRow]) -> dict[str, int]:
    if not rows:
        return {}
    ids = {r.raw_id for r in rows}
    res = await session.execute(
        select(IssueGuestResponse.source, IssueGuestResponse.source_id, func.count())
        .where(IssueGuestResponse.project_id == project_id, IssueGuestResponse.source_id.in_(ids))
        .group_by(IssueGuestResponse.source, IssueGuestResponse.source_id)
    )
    return {f"{s}:{sid}": int(n) for s, sid, n in res.all()}


async def to_out(
    session: AsyncSession,
    project_id: uuid.UUID,
    reg: Register,
    rows: list[IssueRow],
    *,
    names: bool = True,
) -> list[IssueOut]:
    """Page rows as response models, with staleness, names and guest-response counts."""
    await _attach_staleness(session, reg, rows)
    people: dict[str, str] = {}
    if names:
        try:
            people = await resolve_party_names(session, [v for r in rows for v in (r.assignee, r.raised_by) if v])
        except Exception:  # noqa: BLE001
            people = {}
    responses = await _guest_response_counts(session, project_id, rows)
    out = []
    for r in rows:
        out.append(
            IssueOut(
                id=r.id,
                raw_id=r.raw_id,
                source=r.source,
                title=r.title,
                reference=r.reference,
                status=r.status,
                raw_status=r.raw_status,
                priority=r.priority,
                assignee=r.assignee,
                assignee_name=people.get(r.assignee or "") or None,
                company=_company(r, reg.directory),
                raised_by=r.raised_by,
                raised_by_name=people.get(r.raised_by or "") or None,
                due_date=r.due_date,
                created_at=r.created_at,
                closed_at=r.closed_at,
                is_overdue=is_overdue(r, reg.as_of),
                document_id=r.document_id,
                file_version_id=r.file_version_id,
                location=r.location,
                deep_link=r.deep_link,
                staleness=reg.staleness.get(r.id),
                guest_responses=responses.get(r.id, 0),
            )
        )
    return out


async def list_issues(
    session: AsyncSession,
    project_id: uuid.UUID,
    viewer: Viewer,
    filters: IssueFilters,
    *,
    sort: str = "priority",
    offset: int = 0,
    limit: int = 50,
    as_of: date | None = None,
) -> IssueListResponse:
    """One page of the register plus counts over the whole filtered set."""
    reg = await build_register(session, project_id, viewer, filters, sort=sort, as_of=as_of)
    limit = max(1, min(limit, MAX_PAGE))
    page = reg.rows[offset : offset + limit]
    items = await to_out(session, project_id, reg, page)
    counts = counts_for(reg)
    counts.stale = sum(1 for i in items if i.staleness and i.staleness.is_stale)
    return IssueListResponse(
        items=items,
        total=len(reg.rows),
        offset=offset,
        limit=limit,
        counts=counts,
        sources=reg.states,
        week_start=reg.week[0],
        week_end=reg.week[1],
        as_of=reg.as_of,
    )


# ── KPIs ─────────────────────────────────────────────────────────────────────


def _kpi_bucket(rows: list[IssueRow], as_of: date) -> SourceKpi:
    k = SourceKpi()
    durations: list[float] = []
    for r in rows:
        if r.status == "closed":
            k.closed += 1
            if r.closed_at and r.created_at and r.closed_at >= r.created_at:
                durations.append((r.closed_at - r.created_at).total_seconds() / 86400)
        else:
            k.open += 1
            if is_overdue(r, as_of):
                k.overdue += 1
    k.avg_days_to_close = round(sum(durations) / len(durations), 1) if durations else None
    return k


async def kpis(
    session: AsyncSession,
    project_id: uuid.UUID,
    viewer: Viewer,
    *,
    as_of: date | None = None,
) -> IssueKpisResponse:
    """Open, overdue and average days to close, overall, by source and by company."""
    filters = IssueFilters(statuses=["open", "in_progress", "resolved", "closed"])
    reg = await build_register(session, project_id, viewer, filters, as_of=as_of)
    total = _kpi_bucket(reg.rows, reg.as_of)
    by_source: dict[str, list[IssueRow]] = defaultdict(list)
    by_company: dict[str, list[IssueRow]] = defaultdict(list)
    for r in reg.rows:
        by_source[r.source].append(r)
        by_company[_company(r, reg.directory) or ("unassigned" if not r.assignee else "unknown")].append(r)
    return IssueKpisResponse(
        open=total.open,
        overdue=total.overdue,
        closed=total.closed,
        avg_days_to_close=total.avg_days_to_close,
        by_source={k: _kpi_bucket(v, reg.as_of) for k, v in by_source.items()},
        by_company={k: _kpi_bucket(v, reg.as_of) for k, v in by_company.items()},
        as_of=reg.as_of,
    )


# ── saved views ──────────────────────────────────────────────────────────────


def _not_found() -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Saved view not found")


async def list_views(session: AsyncSession, project_id: uuid.UUID, user_id: str) -> list[IssueSavedView]:
    uid = uuid.UUID(str(user_id))
    res = await session.execute(
        select(IssueSavedView)
        .where(
            IssueSavedView.project_id == project_id,
            (IssueSavedView.owner_id == uid) | (IssueSavedView.is_shared.is_(True)),
        )
        .order_by(IssueSavedView.name)
    )
    return list(res.scalars().all())


async def get_view(session: AsyncSession, view_id: uuid.UUID, user_id: str | None) -> IssueSavedView:
    view = await session.get(IssueSavedView, view_id)
    if view is None:
        raise _not_found()
    if user_id is not None and not view.is_shared and str(view.owner_id) != canonical_id(user_id):
        raise _not_found()
    return view


async def create_view(session: AsyncSession, data: SavedViewCreate, user_id: str) -> IssueSavedView:
    view = IssueSavedView(
        project_id=data.project_id,
        owner_id=uuid.UUID(str(user_id)),
        name=data.name.strip(),
        filters=data.filters.model_dump(mode="json", exclude_defaults=True),
        sort=data.sort,
        is_shared=data.is_shared,
    )
    session.add(view)
    await session.flush()
    return view


async def update_view(session: AsyncSession, view_id: uuid.UUID, data: SavedViewUpdate, user_id: str) -> IssueSavedView:
    view = await get_view(session, view_id, user_id)
    if str(view.owner_id) != canonical_id(user_id):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only the owner can change a saved view")
    if data.name is not None:
        view.name = data.name.strip()
    if data.filters is not None:
        view.filters = data.filters.model_dump(mode="json", exclude_defaults=True)
    if data.sort is not None:
        view.sort = data.sort
    if data.is_shared is not None:
        view.is_shared = data.is_shared
    await session.flush()
    return view


async def delete_view(session: AsyncSession, view_id: uuid.UUID, user_id: str) -> None:
    view = await get_view(session, view_id, user_id)
    if str(view.owner_id) != canonical_id(user_id):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only the owner can delete a saved view")
    await session.delete(view)
    await session.flush()


def freeze_filters(filters: IssueFilters, viewer: Viewer, directory: Directory) -> IssueFilters:
    """Resolve "me"-relative filters for a guest link, which has no "me" of its own.

    "Assigned to me" becomes the creator's own id; "my team" has no single
    value and is refused rather than silently widened.
    """
    data = filters.model_dump()
    if filters.my_team:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="A guest link can not use the 'my team' filter; pick an assignee or a company instead",
        )
    if filters.assigned_to_me:
        data["assigned_to_me"] = False
        data["assignee"] = viewer.user_id
    if filters.issued_by_me:
        data["issued_by_me"] = False
        data["raised_by"] = viewer.user_id
    return IssueFilters(**data)
