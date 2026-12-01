# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""SAML data access."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.saml.models import SamlAssertionReplay, SamlIdentity, SamlIdentityProvider, SamlLogin, SamlRequest
from app.modules.users.models import User, UserSession


class SamlRepository:
    """Queries for IdPs, identities, request state, replay cache and logins."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    # IdPs
    async def list_idps(self, *, enabled_only: bool = False) -> list[SamlIdentityProvider]:
        stmt = select(SamlIdentityProvider).order_by(SamlIdentityProvider.display_name)
        if enabled_only:
            stmt = stmt.where(SamlIdentityProvider.enabled.is_(True))
        return list((await self.session.execute(stmt)).scalars().all())

    async def idp_by_slug(self, slug: str) -> SamlIdentityProvider | None:
        stmt = select(SamlIdentityProvider).where(SamlIdentityProvider.slug == slug)
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def idp_by_id(self, idp_id: uuid.UUID) -> SamlIdentityProvider | None:
        return await self.session.get(SamlIdentityProvider, idp_id)

    # Identities and users
    async def identity(self, idp_id: uuid.UUID, name_id: str) -> SamlIdentity | None:
        stmt = select(SamlIdentity).where(SamlIdentity.idp_id == idp_id, SamlIdentity.name_id == name_id)
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def user_by_email(self, email: str) -> User | None:
        stmt = select(User).where(func.lower(User.email) == email.lower().strip())
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def count_active_admins(self) -> int:
        stmt = select(func.count()).select_from(User).where(User.role == "admin", User.is_active.is_(True))
        return int((await self.session.execute(stmt)).scalar_one())

    # Request state
    async def open_request_ids(self, idp_id: uuid.UUID, now: datetime) -> frozenset[str]:
        stmt = (
            select(SamlRequest.request_id)
            .where(SamlRequest.idp_id == idp_id, SamlRequest.expires_at > now)
            .order_by(SamlRequest.created_at.desc())
            .limit(1000)
        )
        return frozenset((await self.session.execute(stmt)).scalars().all())

    async def pop_request(self, request_id: str) -> SamlRequest | None:
        row = (
            await self.session.execute(select(SamlRequest).where(SamlRequest.request_id == request_id))
        ).scalar_one_or_none()
        if row is not None:
            await self.session.delete(row)
            await self.session.flush()
        return row

    async def remember_assertion(self, idp_id: uuid.UUID, assertion_id: str, expires_at: datetime) -> bool:
        """Insert the assertion id; False when it was already there (a replay)."""
        stmt = (
            pg_insert(SamlAssertionReplay)
            .values(id=uuid.uuid4(), idp_id=idp_id, assertion_id=assertion_id, expires_at=expires_at)
            .on_conflict_do_nothing(constraint="uq_saml_replay_idp_assertion")
            .returning(SamlAssertionReplay.id)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none() is not None

    async def prune(self, now: datetime, login_horizon: datetime) -> None:
        """Drop expired request state and replay rows, and logins past the refresh horizon."""
        await self.session.execute(delete(SamlRequest).where(SamlRequest.expires_at < now))
        await self.session.execute(delete(SamlAssertionReplay).where(SamlAssertionReplay.expires_at < now))
        await self.session.execute(delete(SamlLogin).where(SamlLogin.created_at < login_horizon))
        await self.session.execute(delete(SamlLogin).where(SamlLogin.used_at.is_(None), SamlLogin.expires_at < now))

    # Logins and sessions
    async def login_by_code_hash(self, code_hash: str) -> SamlLogin | None:
        stmt = select(SamlLogin).where(SamlLogin.code_hash == code_hash).with_for_update()
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def login_by_sid(self, sid: str) -> SamlLogin | None:
        stmt = select(SamlLogin).where(SamlLogin.sid == sid)
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def sids_for(self, idp_id: uuid.UUID, name_id: str, session_index: str | None) -> list[str]:
        stmt = select(SamlLogin.sid).where(
            SamlLogin.idp_id == idp_id, SamlLogin.name_id == name_id, SamlLogin.sid.is_not(None)
        )
        if session_index:
            stmt = stmt.where(SamlLogin.session_index == session_index)
        return [s for s in (await self.session.execute(stmt)).scalars().all() if s]

    async def revoke_sids(self, sids: list[str], now: datetime) -> int:
        if not sids:
            return 0
        res = await self.session.execute(
            update(UserSession)
            .where(UserSession.sid.in_(sids), UserSession.revoked_at.is_(None))
            .values(revoked_at=now)
        )
        return int(res.rowcount or 0)
