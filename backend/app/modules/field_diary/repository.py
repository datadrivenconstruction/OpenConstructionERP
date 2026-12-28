# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
"""​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠Async SQLAlchemy repositories for the Field Diary module."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import and_, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.field_diary.models import (
    DiaryActivity,
    DiaryAttachment,
    DiaryEntry,
    FieldMagicLink,
    FieldModuleGrant,
    FieldSession,
    FieldSyncLedger,
)


class _BaseRepo:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session


# ── Diary entries ─────────────────────────────────────────────────────────


class DiaryEntryRepository(_BaseRepo):
    async def create(self, entry: DiaryEntry) -> DiaryEntry:
        self.session.add(entry)
        await self.session.flush()
        await self.session.refresh(entry)
        return entry

    async def get_by_id(self, entry_id: uuid.UUID) -> DiaryEntry | None:
        return await self.session.get(DiaryEntry, entry_id)

    async def get_by_unique(
        self,
        project_id: uuid.UUID,
        author_id: uuid.UUID,
        entry_date: str,
    ) -> DiaryEntry | None:
        stmt = select(DiaryEntry).where(
            DiaryEntry.project_id == project_id,
            DiaryEntry.author_id == author_id,
            DiaryEntry.entry_date == entry_date,
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def list_for_project(
        self,
        project_id: uuid.UUID,
        *,
        date_from: str | None = None,
        date_to: str | None = None,
        offset: int = 0,
        limit: int = 100,
    ) -> list[DiaryEntry]:
        stmt = select(DiaryEntry).where(DiaryEntry.project_id == project_id)
        if date_from is not None:
            stmt = stmt.where(DiaryEntry.entry_date >= date_from)
        if date_to is not None:
            stmt = stmt.where(DiaryEntry.entry_date <= date_to)
        stmt = (
            stmt.order_by(
                DiaryEntry.entry_date.desc(),
            )
            .offset(offset)
            .limit(limit)
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def update_fields(self, entry_id: uuid.UUID, **fields: Any) -> None:
        entry = await self.session.get(DiaryEntry, entry_id)
        if entry is None:
            return
        for k, v in fields.items():
            # Map ``metadata`` keyword onto the ORM attribute name.
            attr = "metadata_" if k == "metadata" else k
            setattr(entry, attr, v)
        await self.session.flush()


# ── Activities ────────────────────────────────────────────────────────────


class DiaryActivityRepository(_BaseRepo):
    async def create(self, activity: DiaryActivity) -> DiaryActivity:
        self.session.add(activity)
        await self.session.flush()
        await self.session.refresh(activity)
        return activity

    async def get_by_id(self, activity_id: uuid.UUID) -> DiaryActivity | None:
        return await self.session.get(DiaryActivity, activity_id)

    async def list_for_entry(
        self,
        entry_id: uuid.UUID,
    ) -> list[DiaryActivity]:
        stmt = select(DiaryActivity).where(DiaryActivity.entry_id == entry_id).order_by(DiaryActivity.created_at)
        result = await self.session.execute(stmt)
        return list(result.scalars().all())


# ── Attachments ───────────────────────────────────────────────────────────


class DiaryAttachmentRepository(_BaseRepo):
    async def create(self, attachment: DiaryAttachment) -> DiaryAttachment:
        self.session.add(attachment)
        await self.session.flush()
        await self.session.refresh(attachment)
        return attachment

    async def get_by_id(self, attachment_id: uuid.UUID) -> DiaryAttachment | None:
        return await self.session.get(DiaryAttachment, attachment_id)

    async def delete(self, attachment: DiaryAttachment) -> None:
        await self.session.delete(attachment)
        await self.session.flush()

    async def list_for_entry(
        self,
        entry_id: uuid.UUID,
    ) -> list[DiaryAttachment]:
        stmt = select(DiaryAttachment).where(DiaryAttachment.entry_id == entry_id).order_by(DiaryAttachment.created_at)
        result = await self.session.execute(stmt)
        return list(result.scalars().all())


# ── Sync ledger (offline idempotency) ─────────────────────────────────────


class FieldSyncLedgerRepository(_BaseRepo):
    async def get_by_client_op_id(self, client_op_id: str, project_id: uuid.UUID) -> FieldSyncLedger | None:
        """Look an op up inside one project; the same id in another project is a different op."""
        stmt = select(FieldSyncLedger).where(
            FieldSyncLedger.client_op_id == client_op_id,
            FieldSyncLedger.project_id == project_id,
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def create(self, entry: FieldSyncLedger) -> FieldSyncLedger:
        self.session.add(entry)
        await self.session.flush()
        await self.session.refresh(entry)
        return entry

    async def list_for_session_scope(
        self,
        project_id: uuid.UUID,
        user_id: uuid.UUID,
        *,
        since: str | None = None,
        limit: int = 200,
    ) -> list[FieldSyncLedger]:
        """List a worker's applied ops, newest first, optionally since an ISO time.

        Scoped to ``(project_id, user_id)`` so a worker only ever sees their own
        op history on the session project (no cross-project leak - the caller
        passes the session's pinned project + user).
        """
        stmt = select(FieldSyncLedger).where(
            FieldSyncLedger.project_id == project_id,
            FieldSyncLedger.user_id == user_id,
        )
        if since is not None:
            from datetime import datetime as _dt

            try:
                parsed = _dt.fromisoformat(since.replace("Z", "+00:00"))
                stmt = stmt.where(FieldSyncLedger.created_at >= parsed)
            except ValueError:
                # Unparseable ``since`` is ignored rather than 500-ing; the
                # client gets the full (capped) list.
                pass
        stmt = stmt.order_by(FieldSyncLedger.created_at.desc()).limit(limit)
        result = await self.session.execute(stmt)
        return list(result.scalars().all())


# ── Field module grants ───────────────────────────────────────────────────


class FieldModuleGrantRepository(_BaseRepo):
    async def create(self, grant: FieldModuleGrant) -> FieldModuleGrant:
        self.session.add(grant)
        await self.session.flush()
        await self.session.refresh(grant)
        return grant

    async def get_by_id(
        self,
        grant_id: uuid.UUID,
    ) -> FieldModuleGrant | None:
        return await self.session.get(FieldModuleGrant, grant_id)

    async def get_active(
        self,
        user_id: uuid.UUID,
        project_id: uuid.UUID,
        module_key: str,
    ) -> FieldModuleGrant | None:
        """Return the live grant row (non-revoked) for the given tuple.

        Used to enforce uniqueness *and* by the access check. Expiry is
        evaluated by the caller against current UTC ``now()``. A database
        created without the unique index may hold several: the newest counts.
        """
        stmt = (
            select(FieldModuleGrant)
            .where(
                and_(
                    FieldModuleGrant.user_id == user_id,
                    FieldModuleGrant.project_id == project_id,
                    FieldModuleGrant.module_key == module_key,
                    FieldModuleGrant.revoked_at.is_(None),
                )
            )
            .order_by(FieldModuleGrant.granted_at.desc(), FieldModuleGrant.id)
            .limit(1)
        )
        return (await self.session.execute(stmt)).scalars().first()

    async def lock_worker(self, user_id: uuid.UUID) -> None:
        """Hold the worker's row until commit, so changes to their access happen one after another."""
        from app.modules.users.models import User

        await self.session.execute(select(User.id).where(User.id == user_id).with_for_update(key_share=True))

    async def list_for_project(
        self,
        project_id: uuid.UUID,
        *,
        include_revoked: bool = False,
        offset: int = 0,
        limit: int | None = None,
    ) -> tuple[list[FieldModuleGrant], int]:
        """One page of grants, newest first, and how many there are in all."""
        where = [FieldModuleGrant.project_id == project_id]
        if not include_revoked:
            where.append(FieldModuleGrant.revoked_at.is_(None))
        total = await self.session.scalar(select(func.count()).select_from(FieldModuleGrant).where(*where))
        stmt = (
            select(FieldModuleGrant)
            .where(*where)
            .order_by(FieldModuleGrant.granted_at.desc(), FieldModuleGrant.id)
            .offset(offset)
            .limit(limit)
        )
        return list((await self.session.execute(stmt)).scalars().all()), int(total or 0)

    async def revoke(
        self,
        grant_id: uuid.UUID,
        *,
        revoked_at: datetime,
    ) -> bool:
        grant = await self.session.get(FieldModuleGrant, grant_id)
        if grant is None or grant.revoked_at is not None:
            return False
        # Every live row for the same access goes, or a leftover duplicate would keep it open.
        await self.session.execute(
            update(FieldModuleGrant)
            .where(
                FieldModuleGrant.user_id == grant.user_id,
                FieldModuleGrant.project_id == grant.project_id,
                FieldModuleGrant.module_key == grant.module_key,
                FieldModuleGrant.revoked_at.is_(None),
            )
            .values(revoked_at=revoked_at)
        )
        return True


# ── Magic links ───────────────────────────────────────────────────────────


class FieldMagicLinkRepository(_BaseRepo):
    async def create(self, link: FieldMagicLink) -> FieldMagicLink:
        self.session.add(link)
        await self.session.flush()
        await self.session.refresh(link)
        return link

    async def get_by_token_hash(
        self,
        token_hash: str,
    ) -> FieldMagicLink | None:
        stmt = select(FieldMagicLink).where(
            FieldMagicLink.token_hash == token_hash,
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def update_fields(
        self,
        link_id: uuid.UUID,
        **fields: Any,
    ) -> None:
        link = await self.session.get(FieldMagicLink, link_id)
        if link is None:
            return
        for k, v in fields.items():
            setattr(link, k, v)
        await self.session.flush()

    async def claim(self, link_id: uuid.UUID, *, at: datetime) -> bool:
        """Use the link up; ``False`` when somebody else already did."""
        result = await self.session.execute(
            update(FieldMagicLink)
            .where(FieldMagicLink.id == link_id, FieldMagicLink.consumed_at.is_(None))
            .values(consumed_at=at)
        )
        return result.rowcount == 1

    async def burn_open(self, user_id: uuid.UUID, project_id: uuid.UUID, module_key: str, *, at: datetime) -> None:
        """Make every unused link of this worker on this project useless."""
        await self.session.execute(
            update(FieldMagicLink)
            .where(
                FieldMagicLink.user_id == user_id,
                FieldMagicLink.project_id == project_id,
                FieldMagicLink.module_key == module_key,
                FieldMagicLink.consumed_at.is_(None),
            )
            .values(consumed_at=at)
        )


# ── Sessions ──────────────────────────────────────────────────────────────


class FieldSessionRepository(_BaseRepo):
    async def create(self, sess: FieldSession) -> FieldSession:
        self.session.add(sess)
        await self.session.flush()
        await self.session.refresh(sess)
        return sess

    async def get_by_token_hash(
        self,
        token_hash: str,
    ) -> FieldSession | None:
        stmt = select(FieldSession).where(
            FieldSession.session_token_hash == token_hash,
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def update_fields(
        self,
        session_id: uuid.UUID,
        **fields: Any,
    ) -> None:
        sess = await self.session.get(FieldSession, session_id)
        if sess is None:
            return
        for k, v in fields.items():
            setattr(sess, k, v)
        await self.session.flush()

    async def revoke_open(self, user_id: uuid.UUID, project_id: uuid.UUID, module_key: str, *, at: datetime) -> None:
        """Sign the worker out of this project everywhere; the PIN lives in the session, so it goes too."""
        await self.session.execute(
            update(FieldSession)
            .where(
                FieldSession.user_id == user_id,
                FieldSession.project_id == project_id,
                FieldSession.module_key == module_key,
                FieldSession.revoked_at.is_(None),
            )
            .values(revoked_at=at)
        )
