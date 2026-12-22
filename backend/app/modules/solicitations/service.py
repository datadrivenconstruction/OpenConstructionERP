# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Solicitation, surety program and pursuit bond service."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.guarantees import logic as guarantee_logic
from app.modules.guarantees.models import Guarantee
from app.modules.solicitations import logic
from app.modules.solicitations.models import PursuitBond, Solicitation, SuretyProgram
from app.modules.solicitations.schemas import (
    BondCreate,
    BondOut,
    BondUpdate,
    ExtendBond,
    ProgramCreate,
    ProgramUpdate,
    SolicitationCreate,
    SolicitationUpdate,
)


def _today() -> date:
    return datetime.now(UTC).date()


def _problem(code: int, reason: str, **params: str) -> HTTPException:
    """An error the client words in the user's language from the machine-readable ``reason``."""
    return HTTPException(code, detail={"reason": reason, **params})


def _not_found(what: str) -> HTTPException:
    return _problem(status.HTTP_404_NOT_FOUND, "not_found", what=what)


class SolicitationsService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    # -- solicitations ------------------------------------------------------

    async def create_solicitation(self, data: SolicitationCreate, user_id: str) -> Solicitation:
        row = Solicitation(**data.model_dump(), created_by=user_id)
        row.currency = row.currency.upper()
        row.country = row.country.upper()
        self.session.add(row)
        await self.session.flush()
        return row

    async def list_solicitations(self, status_filter: str | None = None) -> list[Solicitation]:
        stmt = select(Solicitation).order_by(Solicitation.created_at.desc())
        if status_filter:
            stmt = stmt.where(Solicitation.status == status_filter)
        return list((await self.session.execute(stmt)).scalars())

    async def get_solicitation(self, solicitation_id: uuid.UUID) -> Solicitation:
        row = await self.session.get(Solicitation, solicitation_id)
        if row is None:
            raise _not_found("Solicitation")
        return row

    async def update_solicitation(self, solicitation_id: uuid.UUID, data: SolicitationUpdate) -> Solicitation:
        row = await self.get_solicitation(solicitation_id)
        for key, value in data.model_dump(exclude_unset=True).items():
            setattr(row, key, value.upper() if key in {"currency", "country"} and value else value)
        await self.session.flush()
        return row

    # -- surety programs ----------------------------------------------------

    async def create_program(self, data: ProgramCreate) -> SuretyProgram:
        row = SuretyProgram(**data.model_dump())
        self.session.add(row)
        await self.session.flush()
        return row

    async def list_programs(self) -> list[SuretyProgram]:
        return list((await self.session.execute(select(SuretyProgram).order_by(SuretyProgram.surety_name))).scalars())

    async def update_program(self, program_id: uuid.UUID, data: ProgramUpdate) -> SuretyProgram:
        row = await self.session.get(SuretyProgram, program_id)
        if row is None:
            raise _not_found("Surety program")
        for key, value in data.model_dump(exclude_unset=True).items():
            setattr(row, key, value)
        await self.session.flush()
        return row

    # -- bonds --------------------------------------------------------------

    async def _bond(self, bond_id: uuid.UUID) -> PursuitBond:
        row = await self.session.get(PursuitBond, bond_id)
        if row is None:
            raise _not_found("Bid bond")
        return row

    async def _check_program(self, program_id: uuid.UUID | None, currency: str) -> None:
        if program_id is None:
            return
        program = await self.session.get(SuretyProgram, program_id)
        if program is None:
            raise _not_found("Surety program")
        if program.currency != currency:
            raise _problem(status.HTTP_422_UNPROCESSABLE_CONTENT, "bond_program_currency_mismatch")

    async def create_bond(self, data: BondCreate, user_id: str) -> PursuitBond:
        solicitation = await self.get_solicitation(data.solicitation_id)
        await self._check_program(data.program_id, data.currency)
        payload = data.model_dump()
        if payload["face_amount"] is None:
            payload["face_amount"] = logic.required_face(data.bid_amount, solicitation.bond_required_pct, data.currency)
        if payload["bid_validity_until"] is None:
            payload["bid_validity_until"] = solicitation.bid_validity_until
        row = PursuitBond(**payload, created_by=user_id)
        self.session.add(row)
        await self.session.flush()
        return row

    async def list_bonds(self, solicitation_id: uuid.UUID | None = None) -> list[PursuitBond]:
        stmt = select(PursuitBond).order_by(PursuitBond.created_at.desc())
        if solicitation_id:
            stmt = stmt.where(PursuitBond.solicitation_id == solicitation_id)
        return list((await self.session.execute(stmt)).scalars())

    async def get_bond(self, bond_id: uuid.UUID) -> PursuitBond:
        return await self._bond(bond_id)

    async def update_bond(self, bond_id: uuid.UUID, data: BondUpdate) -> PursuitBond:
        row = await self._bond(bond_id)
        changes = data.model_dump(exclude_unset=True)
        if "program_id" in changes:
            await self._check_program(changes["program_id"], row.currency)
        for key, value in changes.items():
            setattr(row, key, value)
        row.version += 1
        await self.session.flush()
        return row

    async def extend_bond(self, bond_id: uuid.UUID, data: ExtendBond) -> PursuitBond:
        row = await self._bond(bond_id)
        entry = {
            "from_expiry": row.expiry_date.isoformat() if row.expiry_date else None,
            "to_expiry": data.expiry_date.isoformat(),
            "note": data.note,
            "recorded_on": _today().isoformat(),
        }
        row.extensions = [*row.extensions, entry]
        row.expiry_date = data.expiry_date
        if data.bid_validity_until:
            row.bid_validity_until = data.bid_validity_until
        row.version += 1
        await self.session.flush()
        return row

    async def request_release(self, bond_id: uuid.UUID) -> PursuitBond:
        row = await self._bond(bond_id)
        if row.release_status == "held":
            row.release_status = "release_requested"
        await self.session.flush()
        return row

    async def confirm_release(self, bond_id: uuid.UUID, on: date | None) -> PursuitBond:
        """Only the surety's confirmation returns capacity; it is recorded here by a person."""
        row = await self._bond(bond_id)
        row.release_status = "released_confirmed"
        row.release_confirmed_on = on or _today()
        await self.session.flush()
        return row

    async def link_award(self, bond_id: uuid.UUID, guarantee_ids: list[uuid.UUID]) -> PursuitBond:
        row = await self._bond(bond_id)
        guarantees = await self._guarantees(guarantee_ids)
        missing = set(guarantee_ids) - {g.id for g in guarantees}
        if missing:
            raise _not_found("Guarantee")
        if any(g.direction != "given" for g in guarantees):
            raise _problem(status.HTTP_422_UNPROCESSABLE_CONTENT, "guarantee_not_given_by_us")
        row.awarded_guarantee_ids = sorted({*row.awarded_guarantee_ids, *(str(g.id) for g in guarantees)})
        row.outcome = "awarded_us"
        solicitation = await self.get_solicitation(row.solicitation_id)
        projects = {g.project_id for g in guarantees}
        if len(projects) == 1:
            solicitation.project_id = projects.pop()
        solicitation.status = "awarded"
        await self.session.flush()
        return row

    async def _guarantees(self, ids: list[uuid.UUID]) -> list[Guarantee]:
        if not ids:
            return []
        return list((await self.session.execute(select(Guarantee).where(Guarantee.id.in_(ids)))).scalars())

    # -- views --------------------------------------------------------------

    async def bond_out(self, row: PursuitBond, as_of: date | None = None) -> BondOut:
        out = BondOut.model_validate(row)
        out.review_flags = logic.review_flags(self._facts(row, False), as_of or _today())
        return out

    @staticmethod
    def _facts(row: PursuitBond, reconciled: bool) -> logic.BondFacts:
        return logic.BondFacts(
            id=str(row.id),
            program_id=str(row.program_id) if row.program_id else None,
            currency=row.currency,
            face_amount=row.face_amount,
            reserved_amount=row.reserved_amount,
            outcome=row.outcome,
            release_status=row.release_status,
            bid_validity_until=row.bid_validity_until,
            expiry_date=row.expiry_date,
            next_followup_date=row.next_followup_date,
            reconciled=reconciled,
        )

    async def estimating_cost(self, bond_id: uuid.UUID) -> dict[str, Any]:
        row = await self._bond(bond_id)
        return logic.estimating_cost(row.premium, row.currency, row.premium_covers_payment_performance)

    async def capacity(
        self, as_of: date | None = None, stale_after_days: int = logic.STALE_CONFIRMATION_DAYS
    ) -> dict[str, Any]:
        today = as_of or _today()
        programs = await self.list_programs()
        bonds = await self.list_bonds()
        all_ids = [uuid.UUID(i) for b in bonds for i in b.awarded_guarantee_ids]
        by_id = {g.id: g for g in await self._guarantees(all_ids)}
        out: list[dict[str, Any]] = []
        for program in programs:
            used = Decimal(0)
            if program.facility_id:
                rows = (
                    await self.session.execute(
                        select(Guarantee).where(
                            Guarantee.facility_id == program.facility_id,
                            Guarantee.direction == "given",
                            Guarantee.currency == program.currency,
                        )
                    )
                ).scalars()
                used = sum((g.amount for g in rows if guarantee_logic.is_live(g.status)), Decimal(0))
            facts = []
            for bond in (b for b in bonds if b.program_id == program.id):
                linked = [
                    {
                        "facility_id": str(by_id[uuid.UUID(i)].facility_id or ""),
                        "currency": by_id[uuid.UUID(i)].currency,
                    }
                    for i in bond.awarded_guarantee_ids
                    if uuid.UUID(i) in by_id
                ]
                reconciled = logic.reconciles_with_program(
                    str(program.facility_id) if program.facility_id else None, linked, program.currency
                )
                facts.append(self._facts(bond, reconciled))
            out.append(
                logic.capacity(
                    {
                        "id": program.id,
                        "surety_name": program.surety_name,
                        "program_name": program.program_name,
                        "currency": program.currency,
                        "aggregate_limit": program.aggregate_limit,
                        "single_job_limit": program.single_job_limit,
                        "capacity_confirmed_on": program.capacity_confirmed_on,
                    },
                    facts,
                    used,
                    today,
                    stale_after_days,
                )
            )
        unassigned = [
            await self.bond_out(b, today)
            for b in bonds
            if b.program_id is None and b.release_status != "released_confirmed"
        ]
        return {"as_of": today, "programs": out, "unassigned_bonds": unassigned}
