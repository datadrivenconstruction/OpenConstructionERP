# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠Contacts data access layer.

All database queries for contacts live here.
No business logic - pure data access.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection

from sqlalchemy import String, and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.orm_write import apply_update
from app.modules.contacts.models import Contact


def _tenant_scope(owner_id: str):  # type: ignore[no-untyped-def]
    """Produce the WHERE clause that scopes contacts to ``owner_id``.

    Prefers the ``tenant_id`` column (populated from v2.3.1 onwards) and
    falls back to ``created_by`` so rows inserted before the migration
    backfill still resolve correctly.

    Both branches are indexed, and both have to stay that way. PostgreSQL
    can only turn an ``OR`` of two equality tests into a BitmapOr when it
    has an index for each side; drop either one and the planner gives up on
    both and scans the table. ``created_by`` carried no index until the
    2026-09-23 perf pass, which is what made this clause a sequential scan
    on every load of the contacts list. This docstring claimed both were
    indexed for some time before it was true - if you remove an index here,
    fix the sentence too.
    """
    owner = str(owner_id)
    return or_(Contact.tenant_id == owner, Contact.created_by == owner)


def _project_scope(project_id: str):  # type: ignore[no-untyped-def]
    """WHERE clause for contacts recorded against one project (``metadata.project_id``)."""
    return Contact.metadata_["project_id"].as_string() == str(project_id)


def name_sort_key():  # type: ignore[no-untyped-def]
    """SQL expression the keyset list sorts on (case-insensitive display name)."""
    return func.lower(
        func.coalesce(
            Contact.company_name,
            Contact.last_name,
            Contact.first_name,
            "",
        )
    )


def _pickable_scope(owner_id: str, roster_project_ids: set[uuid.UUID] | None):  # type: ignore[no-untyped-def]
    """Contacts a non-admin may pick: their own plus the roster of the given projects."""
    if not roster_project_ids:
        return _tenant_scope(owner_id)
    from app.modules.teams.models import RosterMember

    on_roster = select(RosterMember.contact_id).where(
        RosterMember.project_id.in_(roster_project_ids),
        RosterMember.contact_id.is_not(None),
    )
    return or_(_tenant_scope(owner_id), Contact.id.in_(on_roster))


class ContactRepository:
    """Data access for Contact model."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, contact_id: uuid.UUID) -> Contact | None:
        """Get contact by ID."""
        return await self.session.get(Contact, contact_id)

    async def get_by_email(self, email: str) -> Contact | None:
        """Get first active contact by primary email.

        Returns the first match (preferring active contacts) so duplicate
        emails in legacy data do not raise MultipleResultsFound.
        """
        stmt = (
            select(Contact)
            .where(Contact.primary_email == email.lower())
            .order_by(Contact.is_active.desc(), Contact.created_at.desc())
            .limit(1)
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    @staticmethod
    def _filtered(  # type: ignore[no-untyped-def]
        *,
        contact_type: str | None,
        country_code: str | None,
        search: str | None,
        is_active: bool,
        owner_id: str | None,
        tags: list[str] | None,
        project_id: str | None = None,
    ):
        base = select(Contact).where(Contact.is_active == is_active)
        if project_id is not None:
            base = base.where(_project_scope(project_id))

        if contact_type is not None:
            base = base.where(Contact.contact_type == contact_type)
        if country_code is not None:
            base = base.where(Contact.country_code == country_code)
        if owner_id is not None:
            base = base.where(_tenant_scope(owner_id))
        if search is not None:
            term = f"%{search}%"
            base = base.where(
                or_(
                    Contact.first_name.ilike(term),
                    Contact.last_name.ilike(term),
                    Contact.company_name.ilike(term),
                    Contact.primary_email.ilike(term),
                )
            )
        if tags:
            # Tags live in metadata.tags as a JSON array of strings. We
            # filter by casting metadata to text and substring-matching
            # the quoted tag - portable across SQLite and Postgres without
            # dialect-specific JSON operators. AND-combined: a contact
            # must carry every requested tag.
            metadata_text = func.cast(Contact.metadata_, String)
            tag_clauses = [metadata_text.ilike(f'%"{t}"%') for t in tags if t]
            if tag_clauses:
                base = base.where(and_(*tag_clauses))
        return base

    async def list_keyset(
        self,
        *,
        contact_type: str | None = None,
        country_code: str | None = None,
        is_active: bool = True,
        owner_id: str | None = None,
        tags: list[str] | None = None,
        project_id: str | None = None,
        limit: int = 50,
        after: tuple[str, uuid.UUID] | None = None,
    ) -> tuple[list[Contact], tuple[str, uuid.UUID] | None]:
        """Keyset page ordered by ``(name_sort_key, id)`` ascending.

        Returns ``(contacts, next_after)``; ``next_after`` is ``None`` on the
        last page. Rows inserted between pages are never duplicated or
        skipped past the cursor position.
        """
        key = name_sort_key()
        stmt = self._filtered(
            contact_type=contact_type,
            country_code=country_code,
            search=None,
            is_active=is_active,
            owner_id=owner_id,
            tags=tags,
            project_id=project_id,
        )
        if after is not None:
            k, last_id = after
            stmt = stmt.where(or_(key > k, and_(key == k, Contact.id > last_id)))
        # The key is read back from the database so the cursor compares with
        # exactly the value (and collation) the next query orders by.
        stmt = stmt.add_columns(key.label("sort_key")).order_by(key.asc(), Contact.id.asc()).limit(limit + 1)
        rows = list((await self.session.execute(stmt)).all())
        has_more = len(rows) > limit
        rows = rows[:limit]
        contacts = [r[0] for r in rows]
        if not has_more:
            return contacts, None
        return contacts, (rows[-1][1], contacts[-1].id)

    async def list(
        self,
        *,
        contact_type: str | None = None,
        country_code: str | None = None,
        search: str | None = None,
        is_active: bool = True,
        owner_id: str | None = None,
        tags: list[str] | None = None,
        project_id: str | None = None,
        limit: int = 50,
        offset: int = 0,
        sort_by: str | None = None,
        sort_order: str = "desc",
        companies_only: bool = False,
    ) -> tuple[list[Contact], int]:
        """List contacts with filters and pagination.

        ``owner_id`` scopes the result to contacts in the caller's
        tenant (``tenant_id`` column, with a fallback to ``created_by``
        for rows inserted before the v2.3.1 migration).  Pass ``None``
        to skip the scope filter - only admins should ever do that.

        Returns (contacts, total_count).
        """
        base = self._filtered(
            contact_type=contact_type,
            country_code=country_code,
            search=search,
            is_active=is_active,
            owner_id=owner_id,
            tags=tags,
            project_id=project_id,
        )
        if companies_only:
            # A company is a row that names one and is not recorded as a person.
            base = base.where(
                func.trim(func.coalesce(Contact.company_name, "")) != "",
                or_(Contact.party_kind.is_(None), Contact.party_kind != "natural_person"),
            )

        count_stmt = select(func.count()).select_from(base.subquery())
        total = (await self.session.execute(count_stmt)).scalar_one()

        # Sorting
        order_clause = None
        if sort_by:
            col = getattr(Contact, sort_by, None)
            if col is not None:
                order_clause = col.desc() if sort_order == "desc" else col.asc()
        if order_clause is None:
            order_clause = Contact.created_at.desc()

        stmt = base.order_by(order_clause).offset(offset).limit(limit)
        result = await self.session.execute(stmt)
        contacts = list(result.scalars().all())

        return contacts, total

    async def list_pickable(
        self,
        *,
        search: str | None,
        team_contact_ids: list[uuid.UUID],
        limit: int,
        owner_id: str | None,
        roster_project_ids: set[uuid.UUID] | None,
    ) -> tuple[list[Contact], list[Contact]]:
        """Contacts a picker offers: project team first, then the rest the caller may see.

        Visible to a non-admin: the caller's own contacts plus contacts on the
        roster of the projects in ``roster_project_ids``. ``owner_id=None`` means
        no scope (admin). Read-only; writes keep the owner-or-admin gate.
        """
        base = self._filtered(
            contact_type=None,
            country_code=None,
            search=search,
            is_active=True,
            owner_id=None,
            tags=None,
        )
        visible_base = base if owner_id is None else base.where(_pickable_scope(owner_id, roster_project_ids))
        order = (func.lower(func.coalesce(Contact.last_name, Contact.company_name, "")), Contact.id)
        team: list[Contact] = []
        if team_contact_ids:
            # The caller was cleared for the project, so its roster is theirs to pick from.
            res = await self.session.execute(base.where(Contact.id.in_(team_contact_ids)).order_by(*order).limit(limit))
            team = list(res.scalars().all())
            visible_base = visible_base.where(Contact.id.notin_(team_contact_ids))
        company = list((await self.session.execute(visible_base.order_by(*order).limit(limit))).scalars().all())
        return team, company

    async def pickable_ids(
        self,
        contact_ids: Collection[uuid.UUID],
        *,
        owner_id: str | None,
        roster_project_ids: set[uuid.UUID] | None,
    ) -> set[uuid.UUID]:
        """Those of ``contact_ids`` that :meth:`list_pickable` would offer the same caller."""
        if not contact_ids:
            return set()
        stmt = select(Contact.id).where(Contact.id.in_(contact_ids), Contact.is_active.is_(True))
        if owner_id is not None:
            stmt = stmt.where(_pickable_scope(owner_id, roster_project_ids))
        return set((await self.session.execute(stmt)).scalars().all())

    async def create(self, contact: Contact) -> Contact:
        """Insert a new contact."""
        self.session.add(contact)
        await self.session.flush()
        return contact

    async def update(self, contact_id: uuid.UUID, **fields: object) -> None:
        """Update specific fields on a contact."""
        await apply_update(self.session, Contact, contact_id, **fields)

    async def count(self, contact_type: str | None = None) -> int:
        """Count contacts, optionally filtered by type."""
        base = select(func.count()).select_from(Contact)
        if contact_type is not None:
            base = select(func.count()).select_from(
                select(Contact).where(Contact.contact_type == contact_type).subquery()
            )
        return (await self.session.execute(base)).scalar_one()

    async def stats(self, *, owner_id: str | None = None, project_id: str | None = None) -> dict:
        """Compute aggregate contact statistics.

        ``owner_id`` scopes the aggregates to a single tenant via the
        ``tenant_id`` column (``created_by`` fallback for legacy rows).
        Pass ``None`` for the global view - admins only.

        Returns dict with keys: total, by_type, by_country_top10,
        with_expiring_prequalification.
        """
        # Reused base predicate for all 4 sub-queries below.
        owner_filter = _tenant_scope(owner_id) if owner_id is not None else None
        project_filter = _project_scope(project_id) if project_id is not None else None

        def _scope(stmt):  # type: ignore[no-untyped-def]
            if owner_filter is not None:
                stmt = stmt.where(owner_filter)
            return stmt.where(project_filter) if project_filter is not None else stmt

        # Total active contacts
        total_stmt = _scope(select(func.count()).select_from(Contact).where(Contact.is_active.is_(True)))
        total = (await self.session.execute(total_stmt)).scalar_one()

        # Count by type
        type_stmt = _scope(
            select(Contact.contact_type, func.count()).where(Contact.is_active.is_(True)).group_by(Contact.contact_type)
        )
        type_rows = (await self.session.execute(type_stmt)).all()
        by_type = {row[0]: row[1] for row in type_rows}

        # Top 10 countries
        country_stmt = _scope(
            select(Contact.country_code, func.count())
            .where(Contact.is_active.is_(True))
            .where(Contact.country_code.isnot(None))
            .group_by(Contact.country_code)
            .order_by(func.count().desc())
            .limit(10)
        )
        country_rows = (await self.session.execute(country_stmt)).all()
        by_country_top10 = {row[0]: row[1] for row in country_rows}

        # Contacts with expiring prequalification (approved + qualified_until set)
        expiring_stmt = _scope(
            select(func.count())
            .select_from(Contact)
            .where(Contact.is_active.is_(True))
            .where(Contact.prequalification_status == "approved")
            .where(Contact.qualified_until.isnot(None))
        )
        with_expiring = (await self.session.execute(expiring_stmt)).scalar_one()

        return {
            "total": total,
            "by_type": by_type,
            "by_country_top10": by_country_top10,
            "with_expiring_prequalification": with_expiring,
        }

    async def tag_facets(
        self,
        *,
        owner_id: str | None = None,
        limit: int = 60,
    ) -> list[tuple[str, int]]:
        """Aggregate tag counts from active contacts.

        Returns the top ``limit`` tags as ``(tag, count)`` tuples, sorted
        by count desc. Walks the metadata.tags arrays in Python - at
        contact-list scale (a few thousand rows) this is cheaper than
        dialect-specific JSON unnest queries.
        """
        base = select(Contact.metadata_).where(Contact.is_active.is_(True))
        if owner_id is not None:
            base = base.where(_tenant_scope(owner_id))

        rows = (await self.session.execute(base)).scalars().all()
        counts: dict[str, int] = {}
        for meta in rows:
            if not isinstance(meta, dict):
                continue
            tags = meta.get("tags")
            if not isinstance(tags, list):
                continue
            for t in tags:
                if isinstance(t, str) and t:
                    counts[t] = counts.get(t, 0) + 1

        return sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:limit]

    async def list_by_company(
        self,
        company_name: str,
        *,
        owner_id: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Contact], int]:
        """List all contacts at the same company.

        Uses case-insensitive matching on company_name.  ``owner_id``
        scopes the result by ``tenant_id`` (with ``created_by`` fallback).
        """
        base = (
            select(Contact)
            .where(Contact.is_active.is_(True))
            .where(func.lower(Contact.company_name) == company_name.lower())
        )
        if owner_id is not None:
            base = base.where(_tenant_scope(owner_id))

        count_stmt = select(func.count()).select_from(base.subquery())
        total = (await self.session.execute(count_stmt)).scalar_one()

        stmt = base.order_by(Contact.last_name.asc()).offset(offset).limit(limit)
        result = await self.session.execute(stmt)
        contacts = list(result.scalars().all())

        return contacts, total
