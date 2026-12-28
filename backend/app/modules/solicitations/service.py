# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Solicitation, surety program and pursuit bond service."""

from __future__ import annotations

import asyncio
import hashlib
import re
import uuid
from collections.abc import Container
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.outsider_uploads import (
    PARTNER_UPLOADS,
    UploadPolicy,
    UploadRefusedError,
    check_file,
    check_room,
    extension_of,
)
from app.core.storage import get_storage_backend
from app.core.upload_limits import read_limit
from app.dependencies import accessible_project_ids
from app.modules.documents.service import remove_file_after_commit
from app.modules.guarantees import logic as guarantee_logic
from app.modules.guarantees.models import Guarantee, GuaranteeFacility
from app.modules.guarantees.service import GuaranteesService
from app.modules.solicitations import logic
from app.modules.solicitations.models import (
    PursuitBond,
    Solicitation,
    SolicitationAward,
    SolicitationDocument,
    SolicitationEstimate,
    SolicitationEstimateLine,
    SolicitationEvent,
    SolicitationOffer,
    SolicitationOfferLine,
    SolicitationRequirement,
    SuretyProgram,
)
from app.modules.solicitations.price_sheet import PRICE_SHEETS, read_price_sheet
from app.modules.solicitations.schemas import (
    AwardSet,
    BidDecisionSet,
    BondCreate,
    BondOut,
    BondUpdate,
    DocumentCreate,
    EstimateCreate,
    EstimateLineCreate,
    EstimateLineUpdate,
    EstimateUpdate,
    ExtendBond,
    LimitWarningOut,
    OfferCreate,
    OfferLineCreate,
    OfferLineUpdate,
    OfferUpdate,
    OurResultSet,
    ProgramCreate,
    ProgramUpdate,
    RequirementCreate,
    RequirementOut,
    RequirementUpdate,
    SolicitationCreate,
    SolicitationUpdate,
)
from app.modules.solicitations.validators import evaluate
from app.modules.tendering.award_exchange import safe_file_name
from app.modules.win_loss.models import BidOutcome
from app.modules.win_loss.service import WinLossService, locked_fields

#: English text of every refusal. The client words it from ``code`` (``api_errors.solicitations.*``) and
#: falls back to this sentence.
_MESSAGES: dict[str, str] = {
    "not_found": "{what} not found.",
    "bond_program_currency_mismatch": "The surety program is in a different currency.",
    "guarantee_not_given_by_us": "Only guarantees given by the company can be linked to an award.",
    "amount_status_conflict": "An offer with an amount cannot be marked as unpublished or unknown.",
    "no_bid_needs_reason": "A no-bid decision needs a reason.",
    "decision_change_needs_reason": "Give the reason for changing the bid decision.",
    "not_applicable_needs_reason": "Give the reason why this item does not apply.",
    "estimating_not_approved": "Approve estimating for this solicitation first.",
    "revision_closed": "This revision is closed. Create a new revision to make changes.",
    "superseded_not_approvable": "A newer revision has replaced this one. Approve the latest revision.",
    "estimate_not_approved": "Approve the estimate before carrying it into a project.",
    "already_carried_to_project": "An estimate of this solicitation has already been carried into a project.",
    "estimate_currency_mismatch": "The estimate is in {estimate} and the project is in {project}.",
    "solicitation_not_won": "This solicitation is marked as lost, cancelled or not bid.",
    "filed_under_other_project": "This solicitation already belongs to another project.",
    "result_recorded": "The result of this solicitation is already recorded.",
    "award_needs_winner": "An award needs an offer or the name of the winner.",
    "award_name_mismatch": "This lot is linked to the offer of {name}. Delete the award to choose another winner.",
    "award_currency_mismatch": "The offer is in {offer} and the award is in {award}.",
    "award_lot_mix": "Award either the whole solicitation or separate lots, not both.",
    "award_lot_duplicated": "Lot {lot} has more than one award. Delete the wrong one first.",
    "date_in_future": "The date cannot be in the future.",
    "currency_invalid": "Enter a three-letter currency code.",
    "validity_before_due": "The bid validity ends before the bid due date.",
    "extension_not_later": "An extension must end after the current expiry date.",
    "bond_released": "The surety has confirmed the release of this bond, so it can no longer be changed.",
    "own_price_missing": "Record our own offer with its amount first.",
    "not_submitted": "We did not submit this bid, so it has no outcome.",
    "outcome_linked_elsewhere": "This bid outcome already belongs to another solicitation.",
    "outcome_already_linked": "Remove the current link first: that bid outcome has been edited by hand.",
    "outcome_other_project": "This bid outcome belongs to another project.",
    "outcome_currency_mismatch": "The bid outcome is in {outcome} and our offer is in {offer}.",
    "expiry_only_by_extend": "Change the expiry date with an extension, so that its history is kept.",
    "facility_currency_mismatch": "The credit line is in {facility} and the surety program is in {program}.",
    "file_missing": "This document has no stored file.",
    "document_is_source": "Prices refer to this document as their source. Change their source first.",
    "price_sheet_unreadable": "The price sheet cannot be read. Its header row must name the columns.",
    "price_sheet_empty": "The price sheet holds no items.",
    "price_sheet_repeated": "This price sheet has already been imported into this offer.",
    "premium_unknown": "The premium of this bond is not known yet.",
    "premium_already_in_estimate": "The premium of this bond is already in the estimate.",
    "premium_currency_mismatch": "The bond premium is in {bond} and the estimate is in {estimate}.",
    "unpriced_lines": "{lines} estimate line(s) have no price. Confirm that they are carried at zero.",
}


#: Files one solicitation may keep; the size is the administrator's limit for documents.
_MAX_DOCUMENTS = 500


def _upload_policy() -> UploadPolicy:
    return replace(PARTNER_UPLOADS, max_bytes=read_limit("document"), max_files=_MAX_DOCUMENTS)


#: A line verified against its source is verified for these figures.
_VERIFIED_FACTS = ("quantity", "unit_price", "amount", "unit", "currency", "price_kind", "source_record_id")

#: What the surety has given back with the release: these stay as they were.
_BOND_TERMS = frozenset(
    {
        "program_id",
        "bid_amount",
        "face_amount",
        "premium",
        "premium_covers_payment_performance",
        "reserved_amount",
        "bid_validity_until",
        "expiry_date",
    }
)


#: Ledger fields that go back to unknown when the solicitation stops knowing them.
_BLANKABLE = frozenset({"winning_price", "competitor_count", "project_id"})


def _uuid_or_none(value: str | None) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value)) if value else None
    except ValueError:
        return None


def _today() -> date:
    return datetime.now(UTC).date()


def _is_future(day: date) -> bool:
    """Later than today anywhere on earth, so a user ahead of UTC can enter their own today."""
    return day > (datetime.now(UTC) + timedelta(hours=14)).date()


def _problem(code: int, reason: str, **params: str) -> HTTPException:
    """An error the client words in the user's language from its machine-readable ``code`` and ``params``."""
    message = _MESSAGES[reason].format(**params)
    return HTTPException(
        code,
        detail={
            "reason": reason,
            **params,
            "code": f"solicitations.{reason}",
            "message": message,
            "params": params,
        },
    )


def _not_found(what: str) -> HTTPException:
    return _problem(status.HTTP_404_NOT_FOUND, "not_found", what=what)


def _currency(value: str | None) -> str:
    """Upper-case currency code; empty means not known yet and is reported by the validation rules."""
    code = (value or "").strip().upper()
    if code and not re.fullmatch("[A-Z]{3}", code):
        raise _problem(status.HTTP_422_UNPROCESSABLE_CONTENT, "currency_invalid")
    return code


def _check_bid_dates(due: date | None, validity: date | None) -> None:
    if logic.validity_ends_before_due(due, validity):
        raise _problem(status.HTTP_422_UNPROCESSABLE_CONTENT, "validity_before_due")


class SolicitationsService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    # -- solicitations ------------------------------------------------------

    async def create_solicitation(self, data: SolicitationCreate, user_id: str) -> Solicitation:
        _check_bid_dates(data.bid_due_date, data.bid_validity_until)
        row = Solicitation(**data.model_dump(), created_by=user_id)
        row.currency = _currency(row.currency)
        row.country = row.country.upper()
        self.session.add(row)
        await self.session.flush()
        return row

    async def check_access(self, path_ids: dict[str, Any], user_id: str) -> None:
        """404 unless the user may open the project the addressed record is filed under.

        ``path_ids`` are the ids in the URL. Unknown and malformed ones are left to the route.
        """
        from app.dependencies import verify_project_access  # noqa: PLC0415

        async def row(model: Any, name: str) -> Any:
            try:
                return await self.session.get(model, uuid.UUID(str(path_ids[name])))
            except (KeyError, ValueError):
                return None

        found: set[uuid.UUID] = set()
        for model, name in (
            (PursuitBond, "bond_id"),
            (SolicitationOffer, "offer_id"),
            (SolicitationDocument, "document_id"),
        ):
            if (record := await row(model, name)) is not None:
                found.add(record.solicitation_id)
        if (priced := await row(SolicitationOfferLine, "offer_line_id")) is not None:
            offer = await self.session.get(SolicitationOffer, priced.offer_id)
            found.add(offer.solicitation_id)
        if (item := await row(SolicitationRequirement, "requirement_id")) is not None:
            found.add(item.solicitation_id)
        estimate = await row(SolicitationEstimate, "estimate_id")
        line = await row(SolicitationEstimateLine, "line_id")
        if line is not None:
            estimate = await self.session.get(SolicitationEstimate, line.estimate_id)
        if estimate is not None:
            found.add(estimate.solicitation_id)
        if (direct := await row(Solicitation, "solicitation_id")) is not None:
            found.add(direct.id)
        for solicitation_id in found:
            solicitation = await self.session.get(Solicitation, solicitation_id)
            project_id = await self._existing_project(solicitation) if solicitation else None
            if project_id is not None:
                await verify_project_access(project_id, user_id, self.session)

    async def hidden_from(self, user_id: str) -> set[uuid.UUID]:
        """Solicitations filed under a project the user may not open; lists leave them out."""
        from app.dependencies import accessible_project_ids  # noqa: PLC0415
        from app.modules.projects.models import Project  # noqa: PLC0415

        allowed = await accessible_project_ids(self.session, user_id)
        if allowed is None:
            return set()
        filed = await self.session.execute(
            select(Solicitation.id, Solicitation.project_id).join(Project, Project.id == Solicitation.project_id)
        )
        return {sid for sid, project_id in filed.all() if project_id not in allowed}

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

    async def _locked(self, solicitation_id: uuid.UUID) -> Solicitation:
        """The solicitation, row-locked: one approval, carry-over or award change at a time."""
        stmt = select(Solicitation).where(Solicitation.id == solicitation_id).with_for_update()
        row = (await self.session.execute(stmt.execution_options(populate_existing=True))).scalar_one_or_none()
        if row is None:
            raise _not_found("Solicitation")
        return row

    async def update_solicitation(
        self, solicitation_id: uuid.UUID, data: SolicitationUpdate, user_id: str | None = None
    ) -> Solicitation:
        row = await self._locked(solicitation_id)
        changes = data.model_dump(exclude_unset=True)
        if changes.keys() & {"bid_due_date", "bid_validity_until"}:
            _check_bid_dates(
                changes.get("bid_due_date", row.bid_due_date), changes.get("bid_validity_until", row.bid_validity_until)
            )
        if "currency" in changes:
            changes["currency"] = _currency(changes["currency"])
        if "country" in changes:
            changes["country"] = changes["country"].upper()
        if changes.get("status", row.status) != row.status:
            await self._log(row.id, "status", user_id, from_value=row.status, to_value=changes["status"])
        cancelled = changes.get("status") == "cancelled" != row.status
        for key, value in changes.items():
            setattr(row, key, value)
        await self.session.flush()
        await self._sync_outcome(row, user_id, create=cancelled)
        return row

    # -- surety programs ----------------------------------------------------

    async def _check_program_input(self, changes: dict[str, Any], currency: str) -> None:
        if changes.get("capacity_confirmed_on") and _is_future(changes["capacity_confirmed_on"]):
            raise _problem(status.HTTP_422_UNPROCESSABLE_CONTENT, "date_in_future")
        if changes.get("facility_id"):
            facility = await self.session.get(GuaranteeFacility, changes["facility_id"])
            if facility is None:
                raise _not_found("Credit line")
            if facility.currency != currency:
                raise _problem(
                    status.HTTP_422_UNPROCESSABLE_CONTENT,
                    "facility_currency_mismatch",
                    facility=facility.currency,
                    program=currency,
                )

    async def create_program(self, data: ProgramCreate) -> SuretyProgram:
        await self._check_program_input(data.model_dump(), data.currency)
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
        changes = data.model_dump(exclude_unset=True, exclude={"confirm_over_limit"})
        await self._check_program_input(changes, row.currency)
        warnings = await self._lowered_limit_warnings(row, changes, data.confirm_over_limit)
        for key, value in changes.items():
            setattr(row, key, value)
        await self.session.flush()
        row.limit_warnings = warnings
        return row

    # -- bonds --------------------------------------------------------------

    async def _bond(self, bond_id: uuid.UUID) -> PursuitBond:
        row = await self.session.get(PursuitBond, bond_id)
        if row is None:
            raise _not_found("Bid bond")
        return row

    async def _locked_bond(self, bond_id: uuid.UUID) -> PursuitBond:
        """The bond, row-locked: an extension and a release never overwrite each other."""
        stmt = select(PursuitBond).where(PursuitBond.id == bond_id).with_for_update()
        row = (await self.session.execute(stmt.execution_options(populate_existing=True))).scalar_one_or_none()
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
        payload = data.model_dump(exclude={"confirm_over_limit"})
        if payload["face_amount"] is None:
            payload["face_amount"] = logic.required_face(data.bid_amount, solicitation.bond_required_pct, data.currency)
        if payload["bid_validity_until"] is None:
            payload["bid_validity_until"] = solicitation.bid_validity_until
        facts = logic.BondFacts(
            id="",
            program_id=str(data.program_id) if data.program_id else None,
            currency=data.currency,
            face_amount=payload["face_amount"],
            bid_amount=data.bid_amount,
            reserved_amount=data.reserved_amount,
            outcome="pending",
            release_status="held",
        )
        warnings = await self._limit_warnings(data.program_id, facts, None, data.confirm_over_limit)
        row = PursuitBond(**payload, created_by=user_id)
        self.session.add(row)
        await self.session.flush()
        row.limit_warnings = warnings
        return row

    async def list_bonds(self, solicitation_id: uuid.UUID | None = None) -> list[PursuitBond]:
        stmt = select(PursuitBond).order_by(PursuitBond.created_at.desc())
        if solicitation_id:
            stmt = stmt.where(PursuitBond.solicitation_id == solicitation_id)
        return list((await self.session.execute(stmt)).scalars())

    async def get_bond(self, bond_id: uuid.UUID) -> PursuitBond:
        return await self._bond(bond_id)

    async def update_bond(self, bond_id: uuid.UUID, data: BondUpdate) -> PursuitBond:
        row = await self._locked_bond(bond_id)
        sent = data.model_dump(exclude_unset=True, exclude={"confirm_over_limit"})
        changes = {k: v for k, v in sent.items() if v != getattr(row, k)}
        if row.release_status == "released_confirmed" and changes.keys() & _BOND_TERMS:
            raise _problem(status.HTTP_409_CONFLICT, "bond_released")
        if "expiry_date" in changes:
            raise _problem(status.HTTP_422_UNPROCESSABLE_CONTENT, "expiry_only_by_extend")
        if "program_id" in changes:
            await self._check_program(changes["program_id"], row.currency)
        if "bid_amount" in changes and "face_amount" not in sent:
            # No column says the face was derived: it was if it still equals what the old bid gives.
            pct = (await self.get_solicitation(row.solicitation_id)).bond_required_pct
            face = logic.required_face(changes["bid_amount"], pct, row.currency)
            if face is not None and row.face_amount == logic.required_face(row.bid_amount, pct, row.currency):
                changes["face_amount"] = face
        warnings: list[dict[str, Any]] = []
        moved = {k: changes[k] for k in ("program_id", "face_amount", "reserved_amount", "bid_amount") if k in changes}
        if moved:
            program_id = moved.get("program_id", row.program_id)
            before = self._facts(row, False)
            after = replace(before, **{**moved, "program_id": str(program_id) if program_id else None})
            warnings = await self._limit_warnings(program_id, after, before, data.confirm_over_limit)
        for key, value in changes.items():
            setattr(row, key, value)
        if changes:
            row.version += 1
        await self.session.flush()
        row.limit_warnings = warnings
        return row

    async def extend_bond(self, bond_id: uuid.UUID, data: ExtendBond, user_id: str | None = None) -> PursuitBond:
        row = await self._locked_bond(bond_id)
        if row.release_status == "released_confirmed":
            raise _problem(status.HTTP_409_CONFLICT, "bond_released")
        if row.expiry_date and data.expiry_date <= row.expiry_date:
            raise _problem(status.HTTP_422_UNPROCESSABLE_CONTENT, "extension_not_later")
        entry = {
            "from_expiry": row.expiry_date.isoformat() if row.expiry_date else None,
            "to_expiry": data.expiry_date.isoformat(),
            "note": data.note,
            "recorded_on": _today().isoformat(),
            "recorded_by": await self._user_name(user_id),
        }
        if data.bid_validity_until and data.bid_validity_until != row.bid_validity_until:
            entry["from_validity"] = row.bid_validity_until.isoformat() if row.bid_validity_until else None
            entry["to_validity"] = data.bid_validity_until.isoformat()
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
        row = await self._locked_bond(bond_id)
        if row.release_status == "released_confirmed":
            return row
        if on and _is_future(on):
            raise _problem(status.HTTP_422_UNPROCESSABLE_CONTENT, "date_in_future")
        row.release_status = "released_confirmed"
        row.release_confirmed_on = on or _today()
        await self.session.flush()
        return row

    async def link_award(self, bond_id: uuid.UUID, guarantee_ids: list[uuid.UUID]) -> PursuitBond:
        row = await self._locked_bond(bond_id)
        guarantees = await self._guarantees(guarantee_ids)
        missing = set(guarantee_ids) - {g.id for g in guarantees}
        if missing:
            raise _not_found("Guarantee")
        if any(g.direction != "given" for g in guarantees):
            raise _problem(status.HTTP_422_UNPROCESSABLE_CONTENT, "guarantee_not_given_by_us")
        solicitation = await self._locked(row.solicitation_id)
        projects = {g.project_id for g in guarantees if g.project_id is not None}
        current = await self._existing_project(solicitation)
        if current and projects - {current}:
            raise _problem(status.HTTP_409_CONFLICT, "filed_under_other_project")
        row.awarded_guarantee_ids = sorted({*row.awarded_guarantee_ids, *(str(g.id) for g in guarantees)})
        row.outcome = "awarded_us"
        if len(projects) == 1:
            solicitation.project_id = projects.pop()
        solicitation.status = "awarded"
        await self.session.flush()
        await self._carry_premium(row, solicitation)
        await self._sync_outcome(solicitation)
        return row

    async def _carry_premium(self, bond: PursuitBond, solicitation: Solicitation) -> None:
        """Note on the awarded bonds what the pursuit expected them to cost, once and only where nothing is noted.

        The quote of the pursuit counts when it covers payment and performance. Otherwise the bill the
        estimate was carried into is asked, and only a single bond line there says which figure is meant.
        """
        guarantees = await self._guarantees([uuid.UUID(i) for i in bond.awarded_guarantee_ids])
        register = GuaranteesService(self.session)
        if bond.premium is not None and bond.premium_covers_payment_performance:
            source = {"kind": "pursuit_bond", "id": str(bond.id), "name": bond.reference}
            await register.carry_premium(guarantees, bond.premium, bond.currency, source)
            return
        bills = {e.promoted_boq_id for e in await self.list_estimates(solicitation.id) if e.promoted_boq_id}
        if not bills or solicitation.project_id is None:
            return
        lines = [s for s in await register.premium_sources(solicitation.project_id) if s["boq_id"] in bills]
        if len(lines) == 1 and not lines[0]["used_by"]:
            line = lines[0]
            source = {"kind": "boq_markup", "id": str(line["markup_id"]), "name": line["name"], "boq": line["boq_name"]}
            await register.carry_premium(guarantees, line["amount"], line["currency"], source)

    async def _existing_project(self, solicitation: Solicitation) -> uuid.UUID | None:
        """The project the solicitation is filed under, unless that project has been deleted."""
        from app.modules.projects.models import Project  # noqa: PLC0415

        if solicitation.project_id is None or await self.session.get(Project, solicitation.project_id) is None:
            return None
        return solicitation.project_id

    async def current_project(self, estimate_id: uuid.UUID) -> uuid.UUID | None:
        """Project the solicitation of this estimate is already filed under."""
        estimate = await self._estimate(estimate_id)
        return await self._existing_project(await self.get_solicitation(estimate.solicitation_id))

    async def guarantee_projects(self, ids: list[uuid.UUID]) -> set[uuid.UUID]:
        """Projects the named guarantees sit on (unknown ids are left to :meth:`link_award`)."""
        return {g.project_id for g in await self._guarantees(ids) if g.project_id is not None}

    async def _guarantees(self, ids: list[uuid.UUID]) -> list[Guarantee]:
        if not ids:
            return []
        return list((await self.session.execute(select(Guarantee).where(Guarantee.id.in_(ids)))).scalars())

    # -- views --------------------------------------------------------------

    async def bond_out(self, row: PursuitBond, as_of: date | None = None) -> BondOut:
        out = BondOut.model_validate(row)
        facts = self._facts(row, False, await self._pursuit_closed(row.solicitation_id))
        out.review_flags = logic.review_flags(facts, as_of or _today())
        return out

    async def _pursuit_closed(self, solicitation_id: uuid.UUID) -> bool:
        row = await self.get_solicitation(solicitation_id)
        return logic.pursuit_is_closed(row.status, row.our_result)

    @staticmethod
    def _facts(
        row: PursuitBond, reconciled: bool, pursuit_closed: bool = False, carried: Decimal = logic.ZERO
    ) -> logic.BondFacts:
        return logic.BondFacts(
            id=str(row.id),
            program_id=str(row.program_id) if row.program_id else None,
            currency=row.currency,
            face_amount=row.face_amount,
            bid_amount=row.bid_amount,
            reserved_amount=row.reserved_amount,
            outcome=row.outcome,
            release_status=row.release_status,
            bid_validity_until=row.bid_validity_until,
            expiry_date=row.expiry_date,
            next_followup_date=row.next_followup_date,
            reconciled=reconciled,
            carried=carried,
            pursuit_closed=pursuit_closed,
        )

    async def estimating_cost(self, bond_id: uuid.UUID) -> dict[str, Any]:
        row = await self._bond(bond_id)
        return logic.estimating_cost(row.premium, row.currency, row.premium_covers_payment_performance)

    async def _program_load(
        self, program: SuretyProgram, bonds: list[PursuitBond], by_id: dict[uuid.UUID, Guarantee]
    ) -> tuple[Decimal, list[logic.BondFacts]]:
        """What the program's facility already uses, and its bonds as capacity facts."""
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
        for bond in bonds:
            linked = [
                {
                    "facility_id": str(by_id[uuid.UUID(i)].facility_id or ""),
                    "currency": by_id[uuid.UUID(i)].currency,
                    "status": by_id[uuid.UUID(i)].status,
                    "amount": by_id[uuid.UUID(i)].amount,
                }
                for i in bond.awarded_guarantee_ids
                if uuid.UUID(i) in by_id
            ]
            line = str(program.facility_id) if program.facility_id else None
            reconciled = logic.reconciles_with_program(line, linked, program.currency)
            carried = logic.carried_by_program(line, linked, program.currency)
            facts.append(self._facts(bond, reconciled, await self._pursuit_closed(bond.solicitation_id), carried))
        return used, facts

    @staticmethod
    def _program_capacity(
        program: SuretyProgram,
        facts: list[logic.BondFacts],
        used: Decimal,
        today: date,
        stale_after_days: int = logic.STALE_CONFIRMATION_DAYS,
    ) -> dict[str, Any]:
        return logic.capacity(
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

    async def _limit_warnings(
        self,
        program_id: uuid.UUID | None,
        bond: logic.BondFacts,
        before: logic.BondFacts | None,
        confirmed: bool,
    ) -> list[dict[str, Any]]:
        """Limit warnings for a bond about to be saved; 409 with the numbers until a person confirms."""
        program = await self.session.get(SuretyProgram, program_id) if program_id else None
        if program is None:
            return []
        rows = [b for b in await self.list_bonds() if b.program_id == program.id]
        by_id = {g.id: g for g in await self._guarantees([uuid.UUID(i) for b in rows for i in b.awarded_guarantee_ids])}
        used, facts = await self._program_load(program, rows, by_id)
        # The stored copy of this bond says whether an award already carries it.
        stored = next((f for f in facts if f.id == bond.id), None)
        if stored is not None:
            bond = replace(bond, reconciled=stored.reconciled, carried=stored.carried)
            before = replace(before, carried=stored.carried) if before is not None else None
        others = self._program_capacity(program, [f for f in facts if f.id != bond.id], used, _today())
        warnings = logic.limit_warnings(
            bond, before, others["used_total"], program.aggregate_limit, program.single_job_limit
        )
        if warnings and not confirmed:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                detail={
                    "reason": "bond_over_capacity",
                    "message": "The bond exceeds a surety limit. Confirm to save it anyway.",
                    "warnings": [LimitWarningOut(**w).model_dump(mode="json") for w in warnings],
                },
            )
        return warnings

    async def _lowered_limit_warnings(
        self, program: SuretyProgram, changes: dict[str, Any], confirmed: bool
    ) -> list[dict[str, Any]]:
        if not {"aggregate_limit", "single_job_limit"} & changes.keys():
            return []
        rows = [b for b in await self.list_bonds() if b.program_id == program.id]
        by_id = {g.id: g for g in await self._guarantees([uuid.UUID(i) for b in rows for i in b.awarded_guarantee_ids])}
        used, facts = await self._program_load(program, rows, by_id)
        bids = [f.bid_amount for f in facts if f.bid_amount is not None and logic.counts_against_capacity(f)]
        warnings = logic.lowered_limit_warnings(
            {
                "currency": program.currency,
                "aggregate_limit": program.aggregate_limit,
                "single_job_limit": program.single_job_limit,
            },
            changes,
            self._program_capacity(program, facts, used, _today())["used_total"],
            max(bids, default=None),
        )
        if warnings and not confirmed:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                detail={
                    "reason": "program_over_capacity",
                    "message": "The new limit is below what the program already carries. Confirm to save it anyway.",
                    "warnings": [LimitWarningOut(**w).model_dump(mode="json") for w in warnings],
                },
            )
        return warnings

    async def capacity(
        self,
        as_of: date | None = None,
        stale_after_days: int = logic.STALE_CONFIRMATION_DAYS,
        hidden: Container[uuid.UUID] = (),
    ) -> dict[str, Any]:
        """Program totals over every bond; ``hidden`` solicitations keep their single bonds out of the list."""
        today = as_of or _today()
        programs = await self.list_programs()
        bonds = await self.list_bonds()
        all_ids = [uuid.UUID(i) for b in bonds for i in b.awarded_guarantee_ids]
        by_id = {g.id: g for g in await self._guarantees(all_ids)}
        out: list[dict[str, Any]] = []
        for program in programs:
            used, facts = await self._program_load(program, [b for b in bonds if b.program_id == program.id], by_id)
            out.append(self._program_capacity(program, facts, used, today, stale_after_days))
        unassigned = [
            await self.bond_out(b, today)
            for b in bonds
            if b.program_id is None and b.release_status != "released_confirmed" and b.solicitation_id not in hidden
        ]
        return {"as_of": today, "programs": out, "unassigned_bonds": unassigned}

    # -- owner results: offers, documents, awards ----------------------------

    async def set_our_result(
        self, solicitation_id: uuid.UUID, data: OurResultSet, user_id: str | None = None
    ) -> Solicitation:
        row = await self._locked(solicitation_id)
        if (data.our_result, data.our_result_reason) != (row.our_result, row.our_result_reason):
            await self._keep_earlier(row, "our_result")
            await self._log(
                row.id,
                "our_result",
                user_id,
                from_value=row.our_result,
                to_value=data.our_result,
                reason=data.our_result_reason,
            )
        decided = data.our_result != row.our_result and data.our_result != "pending"
        row.our_result = data.our_result
        row.our_result_reason = data.our_result_reason
        await self.session.flush()
        await self._sync_outcome(row, user_id, create=decided)
        return row

    # -- our result in the bid outcome ledger --------------------------------

    async def _outcome_entry(self, solicitation_id: uuid.UUID) -> BidOutcome | None:
        stmt = select(BidOutcome).where(BidOutcome.solicitation_id == solicitation_id).with_for_update()
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def _ledger_facts(self, row: Solicitation, currency: str) -> dict[str, Any]:
        """What the solicitation knows about our bid; a field it does not know is not in the answer."""
        facts = logic.ledger_facts(
            [
                {
                    "id": o.id,
                    "parent_offer_id": o.parent_offer_id,
                    "proponent_name": o.proponent_name,
                    "is_ours": o.is_ours,
                    "status": o.status,
                    "amount": o.amount,
                    "currency": o.currency,
                }
                for o in await self.list_offers(row.id)
            ],
            [
                {"lot_code": a.lot_code, "amount": a.amount, "currency": a.currency}
                for a in await self.list_awards(row.id)
            ],
            currency,
        )
        facts["title"] = row.title
        if row.owner_name:
            facts["client_name"] = row.owner_name
        project_id = await self._existing_project(row)
        if project_id:
            facts["project_id"] = project_id
        return facts

    async def _own_tender(self, row: Solicitation, user_id: str | None) -> uuid.UUID | None:
        """The tender of the solicitation, when this user may work in its project."""
        from app.modules.tendering.models import TenderPackage  # noqa: PLC0415

        tender = await self.session.get(TenderPackage, row.tender_id) if row.tender_id and user_id else None
        if tender is None:
            return None
        allowed = await accessible_project_ids(self.session, user_id)
        return tender.id if allowed is None or tender.project_id in allowed else None

    async def _sync_outcome(
        self, row: Solicitation, user_id: str | None = None, *, create: bool = False
    ) -> BidOutcome | None:
        """Bring the linked ledger entry up to date; ``create`` also opens one when our price is known.

        Only fields the solicitation knows are written. A field it knew before and no longer knows is blanked,
        a value entered by hand stays.
        """
        entry = await self._outcome_entry(row.id)
        if entry is None and not create:
            return None
        outcome = logic.ledger_outcome(row.status, row.our_result)
        if entry is None:
            if outcome is None:
                return None
            tender_id = await self._own_tender(row, user_id)
            if tender_id:
                # The same tender is the same bid: its record is continued, unless another solicitation has it.
                stmt = select(BidOutcome).where(BidOutcome.tender_id == tender_id).with_for_update()
                entry = (await self.session.execute(stmt)).scalar_one_or_none()
                if entry is not None:
                    tender_id = None
                    own = (await self._ledger_facts(row, entry.currency)).get("currency", entry.currency)
                    if entry.solicitation_id is not None or entry.currency not in ("", own):
                        entry = None
        facts = await self._ledger_facts(row, entry.currency if entry and entry.currency else row.currency)
        if entry is None:
            if "our_price" not in facts:
                return None
            entry = BidOutcome(
                **facts,
                tender_id=tender_id,
                solicitation_id=row.id,
                outcome=outcome,
                version=1,
                created_by=_uuid_or_none(user_id),
                metadata_={"from_solicitation": sorted([*facts, "outcome"]), "auto_version": 1},
            )
            self.session.add(entry)
            await self.session.flush()
            return entry
        meta = dict(entry.metadata_ or {})
        facts["outcome"] = outcome or "withdrawn"
        gone = set(locked_fields(entry)) & _BLANKABLE - facts.keys()
        wanted = {**facts, **dict.fromkeys(gone)}
        changes = {k: v for k, v in wanted.items() if getattr(entry, k) != v}
        known = sorted(facts)
        if not changes and entry.solicitation_id == row.id and meta.get("from_solicitation") == known:
            return entry
        untouched = meta.get("auto_version") == entry.version
        for key, value in changes.items():
            setattr(entry, key, value)
        entry.solicitation_id = row.id
        entry.version += 1
        meta["from_solicitation"] = known
        if untouched:
            meta["auto_version"] = entry.version
        entry.metadata_ = meta
        await self.session.flush()
        return entry

    async def outcome_view(self, solicitation_id: uuid.UUID, user_id: str) -> dict[str, Any]:
        """The linked ledger entry, or the reason there is none (``not_recorded``: it can be recorded now)."""
        row = await self.get_solicitation(solicitation_id)
        stmt = select(BidOutcome).where(BidOutcome.solicitation_id == row.id)
        entry = (await self.session.execute(stmt)).scalar_one_or_none()
        if entry is not None:
            allowed = await accessible_project_ids(self.session, user_id)
            if entry.project_id and allowed is not None and entry.project_id not in allowed:
                return {"entry": None, "reason": "hidden"}
            return {"entry": await WinLossService(self.session).to_response(entry), "reason": ""}
        if logic.ledger_outcome(row.status, row.our_result) is None:
            return {"entry": None, "reason": "not_submitted"}
        known = "our_price" in await self._ledger_facts(row, row.currency)
        return {"entry": None, "reason": "not_recorded" if known else "own_price_missing"}

    async def link_outcome(self, solicitation_id: uuid.UUID, outcome_id: uuid.UUID | None, user_id: str) -> BidOutcome:
        """Record our result in the ledger, on the entry the user names or on a new one."""
        row = await self._locked(solicitation_id)
        if logic.ledger_outcome(row.status, row.our_result) is None:
            raise _problem(status.HTTP_409_CONFLICT, "not_submitted")
        if outcome_id is None:
            entry = await self._sync_outcome(row, user_id, create=True)
            if entry is None:
                raise _problem(status.HTTP_409_CONFLICT, "own_price_missing")
            return entry
        entry = await WinLossService(self.session).get_for_user(outcome_id, user_id)
        await self.session.refresh(entry, with_for_update=True)
        if entry.solicitation_id not in (None, row.id):
            raise _problem(status.HTTP_409_CONFLICT, "outcome_linked_elsewhere")
        facts = await self._ledger_facts(row, entry.currency or row.currency)
        if entry.project_id and facts.get("project_id") not in (None, entry.project_id):
            raise _problem(status.HTTP_409_CONFLICT, "outcome_other_project")
        if entry.currency and facts.get("currency", entry.currency) != entry.currency:
            raise _problem(
                status.HTTP_409_CONFLICT, "outcome_currency_mismatch", outcome=entry.currency, offer=facts["currency"]
            )
        current = await self._outcome_entry(row.id)
        if current is not None and current.id != entry.id:
            # Recorded automatically and never touched: the same bid twice, so the user's own entry replaces it.
            if (current.metadata_ or {}).get("auto_version") != current.version:
                raise _problem(status.HTTP_409_CONFLICT, "outcome_already_linked")
            await self.session.delete(current)
            await self.session.flush()
        entry.solicitation_id = row.id
        await self.session.flush()
        return await self._sync_outcome(row, user_id) or entry

    async def unlink_outcome(self, solicitation_id: uuid.UUID, user_id: str) -> None:
        row = await self._locked(solicitation_id)
        entry = await self._outcome_entry(row.id)
        if entry is None:
            return
        await WinLossService(self.session).get_for_user(entry.id, user_id)
        entry.solicitation_id = None
        entry.metadata_ = {
            k: v for k, v in (entry.metadata_ or {}).items() if k not in ("from_solicitation", "auto_version")
        }
        entry.version += 1
        await self.session.flush()

    async def _offer(self, offer_id: uuid.UUID, solicitation_id: uuid.UUID | None = None) -> SolicitationOffer:
        row = await self.session.get(SolicitationOffer, offer_id)
        if row is None or (solicitation_id is not None and row.solicitation_id != solicitation_id):
            raise _not_found("Offer")
        return row

    @staticmethod
    def _amount_state(amount: Decimal | None, state: str | None) -> str:
        if amount is not None:
            if state not in (None, "published"):
                raise _problem(status.HTTP_422_UNPROCESSABLE_CONTENT, "amount_status_conflict")
            return "published"
        return state if state in ("not_published", "unknown") else "unknown"

    async def add_offer(self, solicitation_id: uuid.UUID, data: OfferCreate) -> SolicitationOffer:
        solicitation = await self.get_solicitation(solicitation_id)
        if data.parent_offer_id:
            await self._offer(data.parent_offer_id, solicitation_id)
        payload = data.model_dump()
        payload["amount_status"] = self._amount_state(data.amount, data.amount_status)
        payload["currency"] = _currency(data.currency) or solicitation.currency
        row = SolicitationOffer(solicitation_id=solicitation_id, **payload)
        self.session.add(row)
        await self.session.flush()
        await self._sync_outcome(solicitation)
        return row

    async def list_offers(self, solicitation_id: uuid.UUID) -> list[SolicitationOffer]:
        stmt = (
            select(SolicitationOffer)
            .where(SolicitationOffer.solicitation_id == solicitation_id)
            .order_by(SolicitationOffer.created_at)
        )
        return list((await self.session.execute(stmt)).scalars())

    async def update_offer(self, offer_id: uuid.UUID, data: OfferUpdate) -> SolicitationOffer:
        row = await self._offer(offer_id)
        changes = data.model_dump(exclude_unset=True)
        amount = changes.get("amount", row.amount)
        if "amount" in changes or "amount_status" in changes:
            explicit = changes.get("amount_status")
            changes["amount_status"] = self._amount_state(
                amount, explicit or (None if amount is not None else row.amount_status)
            )
        if "currency" in changes:
            changes["currency"] = _currency(changes["currency"])
        for key, value in changes.items():
            setattr(row, key, value)
        await self.session.flush()
        await self._sync_outcome(await self.get_solicitation(row.solicitation_id))
        return row

    async def add_document(self, solicitation_id: uuid.UUID, data: DocumentCreate) -> SolicitationDocument:
        await self.get_solicitation(solicitation_id)
        if data.offer_id:
            await self._offer(data.offer_id, solicitation_id)
        row = SolicitationDocument(solicitation_id=solicitation_id, **data.model_dump())
        self.session.add(row)
        await self.session.flush()
        return row

    async def list_documents(
        self, solicitation_id: uuid.UUID, offer_id: uuid.UUID | None = None
    ) -> list[SolicitationDocument]:
        stmt = select(SolicitationDocument).where(SolicitationDocument.solicitation_id == solicitation_id)
        if offer_id:
            stmt = stmt.where(SolicitationDocument.offer_id == offer_id)
        return list((await self.session.execute(stmt.order_by(SolicitationDocument.created_at))).scalars())

    async def add_lines(self, offer_id: uuid.UUID, lines: list[OfferLineCreate]) -> list[SolicitationOfferLine]:
        offer = await self._offer(offer_id)
        for document_id in {line.source_record_id for line in lines}:
            await self._source(offer, document_id)
        last = (
            await self.session.execute(
                select(func.coalesce(func.max(SolicitationOfferLine.line_no), 0)).where(
                    SolicitationOfferLine.offer_id == offer_id
                )
            )
        ).scalar_one()
        rows = []
        for line_no, line in enumerate(lines, start=last + 1):
            payload = line.model_dump()
            payload["currency"] = _currency(line.currency) or offer.currency
            row = SolicitationOfferLine(offer_id=offer_id, line_no=line_no, **payload)
            self.session.add(row)
            rows.append(row)
        await self.session.flush()
        return rows

    async def list_lines(self, offer_id: uuid.UUID) -> list[SolicitationOfferLine]:
        stmt = select(SolicitationOfferLine).where(SolicitationOfferLine.offer_id == offer_id)
        stmt = stmt.order_by(SolicitationOfferLine.line_no, SolicitationOfferLine.created_at, SolicitationOfferLine.id)
        return list((await self.session.execute(stmt)).scalars())

    async def _source(self, offer: SolicitationOffer, document_id: uuid.UUID | None) -> None:
        """404 unless the source document is one of this solicitation and not another bidder's."""
        if document_id is None:
            return
        document = await self.session.get(SolicitationDocument, document_id)
        if (
            document is None
            or document.solicitation_id != offer.solicitation_id
            or document.offer_id not in (None, offer.id)
        ):
            raise _not_found("Document")

    async def _offer_line(self, line_id: uuid.UUID) -> SolicitationOfferLine:
        row = await self.session.get(SolicitationOfferLine, line_id)
        if row is None:
            raise _not_found("Offer line")
        return row

    async def update_line(self, line_id: uuid.UUID, data: OfferLineUpdate) -> SolicitationOfferLine:
        """Correct one line. A changed figure is no longer the verified one, unless the caller says so."""
        row = await self._offer_line(line_id)
        changes = data.model_dump(exclude_unset=True)
        if "source_record_id" in changes and changes["source_record_id"] != row.source_record_id:
            await self._source(await self._offer(row.offer_id), changes["source_record_id"])
        if "currency" in changes:
            changes["currency"] = _currency(changes["currency"])
        if "verification" not in changes and any(
            key in changes and changes[key] != getattr(row, key) for key in _VERIFIED_FACTS
        ):
            changes["verification"] = "unverified"
        for key, value in changes.items():
            setattr(row, key, value)
        await self.session.flush()
        return row

    async def delete_line(self, line_id: uuid.UUID) -> None:
        await self.session.delete(await self._offer_line(line_id))
        await self.session.flush()

    # -- files ---------------------------------------------------------------

    async def upload_document(
        self, solicitation_id: uuid.UUID, data: DocumentCreate, file_name: str, content: bytes, user_id: str
    ) -> SolicitationDocument:
        """Keep a file of the solicitation, or of one bidder's offer when ``offer_id`` is set."""
        await self.get_solicitation(solicitation_id)
        if data.offer_id:
            await self._offer(data.offer_id, solicitation_id)
        name = safe_file_name(file_name, "document")
        try:
            mime_type = check_file(_upload_policy(), name, content)
            standing = select(func.count(SolicitationDocument.id)).where(
                SolicitationDocument.solicitation_id == solicitation_id, SolicitationDocument.storage_key != ""
            )
            check_room(_upload_policy(), (await self.session.execute(standing)).scalar_one())
        except UploadRefusedError as refused:
            raise refused.http() from None
        key = f"solicitations/{solicitation_id}/{uuid.uuid4().hex}{extension_of(name)}"
        await get_storage_backend().put(key, content)
        row = SolicitationDocument(
            solicitation_id=solicitation_id,
            **data.model_dump(),
            storage_key=key,
            file_name=name,
            mime_type=mime_type,
            file_size=len(content),
            sha256=hashlib.sha256(content).hexdigest(),
            uploaded_by=user_id,
        )
        self.session.add(row)
        await self.session.flush()
        return row

    async def _document(self, document_id: uuid.UUID) -> SolicitationDocument:
        row = await self.session.get(SolicitationDocument, document_id)
        if row is None:
            raise _not_found("Document")
        return row

    async def read_document(self, document_id: uuid.UUID) -> tuple[SolicitationDocument, bytes]:
        row = await self._document(document_id)
        if not row.storage_key:
            raise _problem(status.HTTP_404_NOT_FOUND, "file_missing")
        try:
            return row, await get_storage_backend().get(row.storage_key)
        except FileNotFoundError:
            raise _problem(status.HTTP_404_NOT_FOUND, "file_missing") from None

    async def delete_document(self, document_id: uuid.UUID) -> None:
        """Remove a document nothing names as its source; its file goes once the removal is durable."""
        row = await self._document(document_id)
        for model in (SolicitationOffer, SolicitationOfferLine):
            named = select(func.count(model.id)).where(model.source_record_id == document_id)
            if (await self.session.execute(named)).scalar_one():
                raise _problem(status.HTTP_409_CONFLICT, "document_is_source")
        key = row.storage_key
        await self.session.delete(row)
        await self.session.flush()
        if key:
            backend = get_storage_backend()
            path = backend.local_path(key)
            if path is not None:
                remove_file_after_commit(self.session, path)
            else:
                await backend.delete(key)

    async def import_lines(
        self, offer_id: uuid.UUID, file_name: str, content: bytes, *, price_kind: str, apply: bool, user_id: str
    ) -> dict[str, Any]:
        """Read a priced spreadsheet; ``apply`` keeps the file with the offer and adds its lines, unverified."""
        offer = await self._offer(offer_id)
        name = safe_file_name(file_name, "prices")
        try:
            check_file(PRICE_SHEETS, name, content)
        except UploadRefusedError as refused:
            raise refused.http() from None
        try:
            sheet = await asyncio.to_thread(read_price_sheet, content, extension_of(name))
        except ValueError:
            raise _problem(status.HTTP_422_UNPROCESSABLE_CONTENT, "price_sheet_unreadable") from None
        lines = [line.model_copy(update={"price_kind": price_kind}) for line in sheet.lines]
        existing = len(await self.list_lines(offer_id))
        out: dict[str, Any] = {"lines": lines, "notes": sheet.notes, "existing": existing, "document": None}
        if not apply:
            return out
        if not lines:
            raise _problem(status.HTTP_422_UNPROCESSABLE_CONTENT, "price_sheet_empty")
        # Two clicks on one button must not price the offer twice.
        await self.session.get(SolicitationOffer, offer_id, with_for_update=True)
        same = (
            select(SolicitationDocument.id)
            .join(SolicitationOfferLine, SolicitationOfferLine.source_record_id == SolicitationDocument.id)
            .where(
                SolicitationOfferLine.offer_id == offer_id,
                SolicitationOfferLine.price_kind == price_kind,
                SolicitationDocument.sha256 == hashlib.sha256(content).hexdigest(),
            )
            .limit(1)
        )
        if (await self.session.execute(same)).first():
            raise _problem(status.HTTP_409_CONFLICT, "price_sheet_repeated")
        document = await self.upload_document(
            offer.solicitation_id,
            DocumentCreate(offer_id=offer_id, kind="itemized_schedule"),
            name,
            content,
            user_id,
        )
        out["document"] = document
        out["lines"] = await self.add_lines(
            offer_id, [line.model_copy(update={"source_record_id": document.id}) for line in lines]
        )
        return out

    async def set_award(self, solicitation_id: uuid.UUID, data: AwardSet) -> SolicitationAward:
        """Create or update the award of one lot; the owner may award lots to different proponents.

        On an existing award only the fields that were sent change.
        """
        solicitation = await self._locked(solicitation_id)
        changes = {**data.model_dump(exclude_unset=True), "lot_code": data.lot_code}
        existing = await self.list_awards(solicitation_id)
        # Rows older than the normalised lot codes are matched the same way.
        same_lot = [a for a in existing if logic.normalize_lot(a.lot_code) == data.lot_code]
        if len(same_lot) > 1:
            raise _problem(status.HTTP_409_CONFLICT, "award_lot_duplicated", lot=data.lot_code or "-")
        if not same_lot and any(bool(a.lot_code.strip()) != bool(data.lot_code) for a in existing):
            raise _problem(status.HTTP_409_CONFLICT, "award_lot_mix")
        row = same_lot[0] if same_lot else SolicitationAward(solicitation_id=solicitation_id)
        await self._settle_winner(row, changes, solicitation)
        for key, value in changes.items():
            setattr(row, key, value)
        self.session.add(row)
        await self.session.flush()
        await self._sync_outcome(solicitation)
        return row

    async def _settle_winner(self, row: SolicitationAward, changes: dict[str, Any], solicitation: Solicitation) -> None:
        """Make winner, currency and offer in ``changes`` agree, or refuse them."""
        if "currency" in changes:
            changes["currency"] = _currency(changes["currency"])
        offer_id = changes.get("offer_id", row.offer_id)
        offer = await self._offer(offer_id, solicitation.id) if offer_id else None
        new_offer = offer is not None and offer.id != row.offer_id
        if new_offer and row.offer_id and "amount" not in changes:
            changes["amount"] = None  # the recorded amount belonged to the previous offer
        if row.id is None or changes.keys() & {"offer_id", "awardee_name"}:
            name = changes.get("awardee_name", "" if new_offer else row.awardee_name) or ""
            if offer is None and not name.strip():
                raise _problem(status.HTTP_422_UNPROCESSABLE_CONTENT, "award_needs_winner")
            if offer is not None and name.strip().casefold() not in ("", offer.proponent_name.strip().casefold()):
                raise _problem(status.HTTP_422_UNPROCESSABLE_CONTENT, "award_name_mismatch", name=offer.proponent_name)
            changes["awardee_name"] = name.strip() or (offer.proponent_name if offer else "")
        sent = changes.get("currency")
        if offer is not None and offer.currency:
            if sent and sent != offer.currency:
                raise _problem(
                    status.HTTP_422_UNPROCESSABLE_CONTENT, "award_currency_mismatch", offer=offer.currency, award=sent
                )
            if new_offer:
                changes["currency"] = offer.currency
        elif row.id is None and not sent:
            changes["currency"] = solicitation.currency

    async def delete_award(self, solicitation_id: uuid.UUID, award_id: uuid.UUID) -> None:
        row = await self.session.get(SolicitationAward, award_id)
        if row is None or row.solicitation_id != solicitation_id:
            raise _not_found("Award")
        await self.session.delete(row)
        await self.session.flush()
        await self._sync_outcome(await self.get_solicitation(solicitation_id))

    async def list_awards(self, solicitation_id: uuid.UUID) -> list[SolicitationAward]:
        stmt = select(SolicitationAward).where(SolicitationAward.solicitation_id == solicitation_id)
        return list((await self.session.execute(stmt.order_by(SolicitationAward.lot_code))).scalars())

    async def results(self, solicitation_id: uuid.UUID) -> dict[str, Any]:
        solicitation = await self.get_solicitation(solicitation_id)
        offers = await self.list_offers(solicitation_id)
        awards = await self.list_awards(solicitation_id)
        offer_status = {o.id: o.status for o in offers}
        return logic.summarize_results(
            [
                {
                    "id": o.id,
                    "parent_offer_id": o.parent_offer_id,
                    "proponent_name": o.proponent_name,
                    "amount": o.amount,
                    "currency": o.currency,
                    "status": o.status,
                    "responsiveness": o.responsiveness,
                    "published_rank": o.published_rank,
                    "is_ours": o.is_ours,
                }
                for o in offers
            ],
            [
                {
                    "id": str(a.id),
                    "lot_code": a.lot_code,
                    "offer_id": str(a.offer_id) if a.offer_id else None,
                    "awardee_name": a.awardee_name,
                    "amount": a.amount,
                    "currency": a.currency,
                    "awarded_on": a.awarded_on,
                    "review_flags": logic.award_flags(offer_status.get(a.offer_id)),
                }
                for a in awards
            ],
            solicitation.our_result,
        )

    async def _priced_lines(self, offers: list[SolicitationOffer]) -> list[dict[str, Any]]:
        """Submitted lines per offer, with the offer's own price beside them."""
        by_id = {o.id: o for o in offers}
        stmt = select(SolicitationOfferLine).where(
            SolicitationOfferLine.offer_id.in_(by_id), SolicitationOfferLine.price_kind == "submitted"
        )
        grouped: dict[uuid.UUID, list[dict[str, Any]]] = {}
        for line in (await self.session.execute(stmt)).scalars() if by_id else ():
            grouped.setdefault(line.offer_id, []).append(
                {
                    "ref": line.item_code or line.description[:80],
                    "quantity": line.quantity,
                    "unit_price": line.unit_price,
                    "amount": line.amount,
                    "currency": line.currency,
                }
            )
        return [
            {
                "proponent_name": by_id[offer_id].proponent_name,
                "amount": by_id[offer_id].amount,
                "currency": by_id[offer_id].currency,
                "lines": lines,
            }
            for offer_id, lines in grouped.items()
        ]

    async def findings(self, solicitation_id: uuid.UUID) -> list[dict[str, Any]]:
        """Failing rules of the ``solicitations`` rule set over one solicitation."""
        row = await self.get_solicitation(solicitation_id)
        offers = await self.list_offers(solicitation_id)
        by_id = {o.id: o for o in offers}
        bonds = await self.list_bonds(solicitation_id)
        snapshot = {
            "solicitation": {
                "currency": row.currency,
                "bid_due_date": row.bid_due_date,
                "bid_validity_until": row.bid_validity_until,
                "status": row.status,
                "our_result": row.our_result,
                "bond_notice_days": row.bond_notice_days,
                "today": _today(),
            },
            "checklist": await self._checklist_facts(row, datetime.now(UTC))
            if logic.checklist_is_live(row.status, row.our_result)
            else [],
            "offers": [
                {
                    "id": o.id,
                    "parent_offer_id": o.parent_offer_id,
                    "proponent_name": o.proponent_name,
                    "published_rank": o.published_rank,
                    "status": o.status,
                    "is_ours": o.is_ours,
                    "amount": o.amount,
                }
                for o in offers
            ],
            "offer_lines": await self._priced_lines(offers),
            "awards": [
                {
                    "lot_code": a.lot_code,
                    "offer_id": a.offer_id,
                    "awardee_name": a.awardee_name,
                    "offer_status": by_id[a.offer_id].status if a.offer_id in by_id else None,
                }
                for a in await self.list_awards(solicitation_id)
            ],
            "bonds": [
                {
                    "reference": b.reference,
                    "expiry_date": b.expiry_date,
                    "bid_validity_until": b.bid_validity_until,
                    "release_status": b.release_status,
                }
                for b in bonds
            ],
            "premium_lines": await self._premium_lines(solicitation_id, bonds),
        }
        return [
            {
                "rule_id": r.rule_id,
                "severity": str(getattr(r.severity, "value", r.severity)),
                "message": r.message,
                "element_ref": r.element_ref,
            }
            for r in await evaluate(snapshot, target_id=str(solicitation_id))
        ]

    async def _premium_lines(self, solicitation_id: uuid.UUID, bonds: list[PursuitBond]) -> list[dict[str, Any]]:
        """Bond premium lines of the current estimate revision, next to what each bond says today."""
        estimates = await self.list_estimates(solicitation_id)
        if not estimates or estimates[-1].promoted_boq_id:
            return []
        by_id = {b.id: b for b in bonds}
        return [
            {
                "reference": by_id[line.source_bond_id].reference,
                "line_amount": logic.line_amount(line.quantity, line.unit_cost, line.amount, estimates[-1].currency),
                "premium": by_id[line.source_bond_id].premium,
            }
            for line in await self.list_estimate_lines(estimates[-1].id)
            if line.source_bond_id in by_id
        ]

    async def rate_benchmarks(
        self, description: str, unit: str, currency: str, hidden: Container[uuid.UUID] = ()
    ) -> list[dict[str, Any]]:
        stmt = (
            select(SolicitationOfferLine, SolicitationOffer, Solicitation)
            .join(SolicitationOffer, SolicitationOffer.id == SolicitationOfferLine.offer_id)
            .join(Solicitation, Solicitation.id == SolicitationOffer.solicitation_id)
            .where(SolicitationOfferLine.verification == "verified", SolicitationOfferLine.currency == currency.upper())
        )
        lines = [
            {
                "description": line.description,
                "unit": line.unit,
                "unit_price": line.unit_price,
                "currency": line.currency,
                "price_kind": line.price_kind,
                "verification": line.verification,
                "solicitation_title": sol.title,
                "proponent_name": offer.proponent_name,
                "source_record_id": line.source_record_id,
                "source_page": line.source_page,
            }
            for line, offer, sol in (await self.session.execute(stmt)).all()
            if sol.id not in hidden
        ]
        return logic.rate_benchmarks(lines, description, unit, currency.upper())

    # -- submission checklist ------------------------------------------------

    async def _requirement(self, requirement_id: uuid.UUID) -> SolicitationRequirement:
        row = await self.session.get(
            SolicitationRequirement, requirement_id, with_for_update=True, populate_existing=True
        )
        if row is None:
            raise _not_found("Checklist item")
        return row

    async def _requirements(self, solicitation_id: uuid.UUID) -> list[SolicitationRequirement]:
        stmt = (
            select(SolicitationRequirement)
            .where(SolicitationRequirement.solicitation_id == solicitation_id)
            .order_by(SolicitationRequirement.created_at, SolicitationRequirement.id)
        )
        return list((await self.session.execute(stmt)).scalars())

    @staticmethod
    def _item_facts(row: SolicitationRequirement) -> dict[str, Any]:
        names = ("title", "mandatory", "status", "due_at", "due_timezone", "prepared_by", "checked_by")
        return {name: getattr(row, name) for name in names}

    async def _checklist_facts(self, solicitation: Solicitation, now: datetime) -> list[dict[str, Any]]:
        facts = [self._item_facts(r) for r in await self._requirements(solicitation.id)]
        for item in facts:
            item["overdue"] = logic.item_is_overdue(item, solicitation.bid_due_date, now)
        return facts

    async def checklist(self, solicitation_id: uuid.UUID, now: datetime | None = None) -> dict[str, Any]:
        """Every checklist item with its flags, and the progress over the mandatory ones."""
        solicitation = await self.get_solicitation(solicitation_id)
        now = now or datetime.now(UTC)
        rows = await self._requirements(solicitation_id)
        live = logic.checklist_is_live(solicitation.status, solicitation.our_result)
        summary = logic.checklist_summary([self._item_facts(r) for r in rows], solicitation.bid_due_date, now)
        if not live:
            summary["mandatory_overdue"] = 0
        items = [await self.requirement_out(r, now) for r in rows]
        return {"items": items, "summary": summary}

    async def requirement_out(self, row: SolicitationRequirement, now: datetime | None = None) -> RequirementOut:
        solicitation = await self.get_solicitation(row.solicitation_id)
        facts = self._item_facts(row)
        out = RequirementOut.model_validate(row)
        out.prepared_by_name = await self._user_name(row.prepared_by)
        out.checked_by_name = await self._user_name(row.checked_by)
        out.self_checked = logic.item_self_checked(facts)
        out.overdue = logic.checklist_is_live(solicitation.status, solicitation.our_result) and logic.item_is_overdue(
            facts, solicitation.bid_due_date, now or datetime.now(UTC)
        )
        return out

    async def add_requirement(
        self, solicitation_id: uuid.UUID, data: RequirementCreate, user_id: str
    ) -> SolicitationRequirement:
        await self.get_solicitation(solicitation_id)
        row = SolicitationRequirement(solicitation_id=solicitation_id, **data.model_dump(), created_by=user_id)
        self.session.add(row)
        await self._log(solicitation_id, "requirement_added", user_id, subject=row.title)
        await self.session.flush()
        return row

    async def update_requirement(
        self, requirement_id: uuid.UUID, data: RequirementUpdate, user_id: str
    ) -> SolicitationRequirement:
        row = await self._requirement(requirement_id)
        changes = {k: v for k, v in data.model_dump(exclude_unset=True).items() if v != getattr(row, k)}
        if "file_ref" in changes and row.status == "checked":
            # The check was made on another file.
            changes.setdefault("status", "ready")
        moved = changes.get("status", row.status) != row.status
        if moved:
            changes["reason"] = (data.reason or "").strip()
        if changes.get("status", row.status) == "not_applicable" and not changes.get("reason", row.reason).strip():
            raise _problem(status.HTTP_422_UNPROCESSABLE_CONTENT, "not_applicable_needs_reason")
        if moved:
            await self._log(
                row.solicitation_id,
                "requirement_status",
                user_id,
                subject=row.title,
                from_value=row.status,
                to_value=changes["status"],
                reason=changes["reason"],
            )
            self._stamp(row, changes["status"], user_id)
        # What decides whether the item counts and by when; wording and names are left out of the history.
        for name in ("mandatory", "due_at"):
            if name in changes:
                await self._log(
                    row.solicitation_id,
                    f"requirement_{name}",
                    user_id,
                    subject=row.title,
                    from_value=self._plain(getattr(row, name)),
                    to_value=self._plain(changes[name]),
                )
        for key, value in changes.items():
            setattr(row, key, value)
        await self.session.flush()
        return row

    @staticmethod
    def _plain(value: Any) -> str:
        if isinstance(value, bool):
            return "yes" if value else "no"
        return value.astimezone(UTC).isoformat() if value is not None else ""

    @staticmethod
    def _stamp(row: SolicitationRequirement, new: str, user_id: str) -> None:
        """Who prepared and who checked the item; checking an open item directly counts as both."""
        if new == "ready" and (row.status != "checked" or row.prepared_by is None):
            row.prepared_by = user_id
        if new == "checked":
            row.prepared_by = row.prepared_by or user_id
            row.checked_by = user_id
        else:
            row.checked_by = None
        if new in ("open", "not_applicable"):
            row.prepared_by = None

    async def delete_requirement(self, requirement_id: uuid.UUID, user_id: str) -> None:
        row = await self._requirement(requirement_id)
        await self._log(row.solicitation_id, "requirement_removed", user_id, subject=row.title, from_value=row.status)
        await self.session.delete(row)
        await self.session.flush()

    # -- history -------------------------------------------------------------

    async def _user_name(self, user_id: str | None) -> str:
        from app.modules.users.models import User  # noqa: PLC0415

        try:
            user = await self.session.get(User, uuid.UUID(str(user_id))) if user_id else None
        except ValueError:
            return ""
        return (user.full_name or user.email) if user else ""

    async def _log(self, solicitation_id: uuid.UUID, kind: str, user_id: str | None, **values: Any) -> None:
        self.session.add(
            SolicitationEvent(
                solicitation_id=solicitation_id,
                kind=kind,
                user_id=user_id,
                user_name=await self._user_name(user_id),
                **values,
            )
        )
        await self.session.flush()

    async def _events(self, solicitation_id: uuid.UUID) -> list[SolicitationEvent]:
        stmt = (
            select(SolicitationEvent)
            .where(SolicitationEvent.solicitation_id == solicitation_id)
            .order_by(SolicitationEvent.created_at, SolicitationEvent.id)
        )
        return list((await self.session.execute(stmt)).scalars())

    async def _earlier(self, row: Solicitation, events: list[SolicitationEvent]) -> list[SolicitationEvent]:
        """Unsaved events for decisions the columns hold and the history does not, because they are older."""
        known = {(e.kind, e.subject if e.kind == "estimate_approved" else "") for e in events}
        old: list[SolicitationEvent] = []

        async def add(kind: str, user_id: str | None, on: date | None, **values: Any) -> None:
            if (kind, values.get("subject", "")) not in known:
                old.append(
                    SolicitationEvent(
                        solicitation_id=row.id,
                        kind=kind,
                        user_id=user_id,
                        user_name=await self._user_name(user_id),
                        decided_on=on,
                        before_history=True,
                        **values,
                    )
                )

        if row.estimating_approved_at is not None:
            await add("estimating_approved", row.estimating_approved_by, row.estimating_approved_at)
        if row.bid_decision != "pending":
            await add(
                "bid_decision",
                row.bid_decided_by,
                row.bid_decided_at,
                to_value=row.bid_decision,
                reason=row.bid_decision_reason,
            )
        for estimate in await self.list_estimates(row.id):
            if estimate.approved_at is not None:
                await add(
                    "estimate_approved", estimate.approved_by, estimate.approved_at, subject=str(estimate.revision_no)
                )
        if row.our_result != "pending":
            await add("our_result", None, None, to_value=row.our_result, reason=row.our_result_reason)
        return old

    async def _keep_earlier(self, row: Solicitation, kind: str) -> None:
        """Save the decision the columns still hold before they are overwritten for the first time."""
        self.session.add_all([e for e in await self._earlier(row, await self._events(row.id)) if e.kind == kind])
        await self.session.flush()

    async def history(self, solicitation_id: uuid.UUID) -> list[dict[str, Any]]:
        """Every decision and checklist change, oldest first; decisions older than the history come first."""
        row = await self.get_solicitation(solicitation_id)
        events = await self._events(solicitation_id)
        earlier = [e for e in events if e.before_history] + await self._earlier(row, events)
        earlier.sort(key=lambda e: e.decided_on or date.min)
        return [
            {
                **{
                    k: getattr(e, k) or "" for k in ("kind", "subject", "from_value", "to_value", "reason", "user_name")
                },
                "recorded_at": None if e.before_history else e.created_at,
                "decided_on": e.decided_on,
                "before_history": bool(e.before_history),
            }
            for e in [*earlier, *(e for e in events if not e.before_history)]
        ]

    # -- pre-bid estimate: approval to estimate, revisions, no-bid, award carry-over ---------------------------------

    async def approve_estimating(self, solicitation_id: uuid.UUID, user_id: str) -> Solicitation:
        """Approval to spend estimating time; it is not a decision to bid."""
        row = await self._locked(solicitation_id)
        if row.estimating_approved_at is None:
            await self._log(row.id, "estimating_approved", user_id)
            row.estimating_approved_at = _today()
            row.estimating_approved_by = user_id
        if row.status == "screening":
            row.status = "estimating"
        await self.session.flush()
        return row

    async def set_bid_decision(self, solicitation_id: uuid.UUID, data: BidDecisionSet, user_id: str) -> Solicitation:
        row = await self._locked(solicitation_id)
        if row.status in logic.RESULT_STATUSES:
            raise _problem(status.HTTP_409_CONFLICT, "result_recorded")
        if data.decision == "no_bid" and not data.reason.strip():
            raise _problem(status.HTTP_422_UNPROCESSABLE_CONTENT, "no_bid_needs_reason")
        if row.bid_decision not in ("pending", data.decision) and not data.reason.strip():
            raise _problem(status.HTTP_422_UNPROCESSABLE_CONTENT, "decision_change_needs_reason")
        if (data.decision, data.reason) == (row.bid_decision, row.bid_decision_reason):
            return row
        await self._keep_earlier(row, "bid_decision")
        await self._log(
            row.id,
            "bid_decision",
            user_id,
            from_value=row.bid_decision,
            to_value=data.decision,
            reason=data.reason,
        )
        row.bid_decision = data.decision
        row.bid_decision_reason = data.reason
        row.bid_decided_at = _today() if data.decision != "pending" else None
        row.bid_decided_by = user_id if data.decision != "pending" else None
        if data.decision == "no_bid":
            row.status = "no_bid"  # estimates are kept as they are
        elif data.decision == "bid" and row.status in ("screening", "no_bid"):
            row.status = "estimating"
        await self.session.flush()
        return row

    async def _estimate(self, estimate_id: uuid.UUID) -> SolicitationEstimate:
        row = await self.session.get(SolicitationEstimate, estimate_id)
        if row is None:
            raise _not_found("Estimate")
        return row

    async def list_estimates(self, solicitation_id: uuid.UUID) -> list[SolicitationEstimate]:
        stmt = select(SolicitationEstimate).where(SolicitationEstimate.solicitation_id == solicitation_id)
        return list((await self.session.execute(stmt.order_by(SolicitationEstimate.revision_no))).scalars())

    async def list_estimate_lines(self, estimate_id: uuid.UUID) -> list[SolicitationEstimateLine]:
        stmt = select(SolicitationEstimateLine).where(SolicitationEstimateLine.estimate_id == estimate_id)
        return list((await self.session.execute(stmt.order_by(SolicitationEstimateLine.line_no))).scalars())

    async def create_estimate(
        self, solicitation_id: uuid.UUID, data: EstimateCreate, user_id: str
    ) -> SolicitationEstimate:
        solicitation = await self.get_solicitation(solicitation_id)
        if solicitation.estimating_approved_at is None:
            raise _problem(status.HTTP_409_CONFLICT, "estimating_not_approved")
        previous = await self.list_estimates(solicitation_id)
        row = SolicitationEstimate(
            solicitation_id=solicitation_id,
            revision_no=(previous[-1].revision_no + 1) if previous else 1,
            method=data.method,
            currency=(data.currency or solicitation.currency or "").upper(),
            assumptions=data.assumptions,
            notes=data.notes,
            created_by=user_id,
        )
        self.session.add(row)
        await self.session.flush()
        if previous:
            last = previous[-1]
            if data.copy_previous:
                for line in await self.list_estimate_lines(last.id):
                    self.session.add(
                        SolicitationEstimateLine(
                            estimate_id=row.id,
                            **{
                                k: getattr(line, k)
                                for k in (
                                    "line_no",
                                    "kind",
                                    "description",
                                    "unit",
                                    "quantity",
                                    "unit_cost",
                                    "amount",
                                    "assumptions",
                                    "attachments",
                                    "wbs_code",
                                    "schedule_ref",
                                    "baseline_ref",
                                    "source_bond_id",
                                )
                            },
                        )
                    )
            for old in previous:
                if old.status in ("draft", "submitted"):
                    old.status = "superseded"
        await self.session.flush()
        return row

    async def update_estimate(self, estimate_id: uuid.UUID, data: EstimateUpdate) -> SolicitationEstimate:
        row = await self._editable(estimate_id)
        for key, value in data.model_dump(exclude_unset=True).items():
            setattr(row, key, value)
        await self.session.flush()
        return row

    async def _editable(self, estimate_id: uuid.UUID) -> SolicitationEstimate:
        row = await self._estimate(estimate_id)
        if row.status in ("approved", "superseded") or row.promoted_boq_id:
            raise _problem(status.HTTP_409_CONFLICT, "revision_closed")
        return row

    async def approve_estimate(self, estimate_id: uuid.UUID, user_id: str) -> SolicitationEstimate:
        row = await self._estimate(estimate_id)
        await self._locked(row.solicitation_id)
        await self.session.refresh(row)
        if row.status == "superseded":
            raise _problem(status.HTTP_409_CONFLICT, "superseded_not_approvable")
        if row.status == "approved":
            return row
        for old in await self.list_estimates(row.solicitation_id):
            if old.id != row.id and old.status == "approved" and old.promoted_boq_id is None:
                old.status = "superseded"
        row.status = "approved"
        row.approved_at = _today()
        row.approved_by = user_id
        await self._log(row.solicitation_id, "estimate_approved", user_id, subject=str(row.revision_no))
        await self.session.flush()
        return row

    async def add_estimate_lines(
        self, estimate_id: uuid.UUID, lines: list[EstimateLineCreate]
    ) -> list[SolicitationEstimateLine]:
        await self._editable(estimate_id)
        top = (
            await self.session.execute(
                select(func.coalesce(func.max(SolicitationEstimateLine.line_no), 0)).where(
                    SolicitationEstimateLine.estimate_id == estimate_id
                )
            )
        ).scalar_one()
        rows = []
        for offset, line in enumerate(lines, start=1):
            row = SolicitationEstimateLine(estimate_id=estimate_id, line_no=top + offset, **line.model_dump())
            self.session.add(row)
            rows.append(row)
        await self.session.flush()
        return rows

    async def add_bond_premium(self, estimate_id: uuid.UUID, bond_id: uuid.UUID) -> SolicitationEstimateLine:
        """The quoted premium of one bid bond as its own line of the estimate, once."""
        estimate = await self._estimate(estimate_id)
        await self._locked(estimate.solicitation_id)
        await self.session.refresh(estimate)
        await self._editable(estimate_id)
        bond = await self._bond(bond_id)
        if bond.solicitation_id != estimate.solicitation_id:
            raise _not_found("Bid bond")
        lines = await self.list_estimate_lines(estimate_id)
        if any(line.source_bond_id == bond.id for line in lines):
            raise _problem(status.HTTP_409_CONFLICT, "premium_already_in_estimate")
        if bond.premium is None:
            raise _problem(status.HTTP_409_CONFLICT, "premium_unknown")
        if bond.currency != estimate.currency:
            raise _problem(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "premium_currency_mismatch",
                bond=bond.currency,
                estimate=estimate.currency or "?",
            )
        row = SolicitationEstimateLine(
            estimate_id=estimate_id,
            line_no=max((line.line_no for line in lines), default=0) + 1,
            kind="bond_premium",
            description=" - ".join(part for part in (bond.reference, bond.issuer) if part),
            amount=bond.premium,
            source_bond_id=bond.id,
        )
        self.session.add(row)
        await self.session.flush()
        return row

    async def update_estimate_line(self, line_id: uuid.UUID, data: EstimateLineUpdate) -> SolicitationEstimateLine:
        row = await self.session.get(SolicitationEstimateLine, line_id)
        if row is None:
            raise _not_found("Estimate line")
        await self._editable(row.estimate_id)
        for key, value in data.model_dump(exclude_unset=True).items():
            setattr(row, key, value)
        await self.session.flush()
        return row

    async def delete_estimate_line(self, line_id: uuid.UUID) -> None:
        row = await self.session.get(SolicitationEstimateLine, line_id)
        if row is None:
            raise _not_found("Estimate line")
        await self._editable(row.estimate_id)
        await self.session.delete(row)
        await self.session.flush()

    async def estimate_view(self, estimate: SolicitationEstimate) -> dict[str, Any]:
        lines = await self.list_estimate_lines(estimate.id)
        totals = logic.estimate_totals(
            [
                {"kind": line.kind, "quantity": line.quantity, "unit_cost": line.unit_cost, "amount": line.amount}
                for line in lines
            ],
            estimate.currency,
        )
        return {"estimate": estimate, "lines": lines, "totals": totals}

    async def promote_estimate(
        self, estimate_id: uuid.UUID, project_id: uuid.UUID, confirm_unpriced: bool = False
    ) -> SolicitationEstimate:
        """Carry an approved estimate into an execution project's BOQ, keeping the link to each source line."""
        from app.modules.boq.models import BOQ, Position  # noqa: PLC0415
        from app.modules.projects.models import Project  # noqa: PLC0415

        estimate = await self._estimate(estimate_id)
        solicitation = await self._locked(estimate.solicitation_id)
        await self.session.refresh(estimate)
        if estimate.status != "approved":
            raise _problem(status.HTTP_409_CONFLICT, "estimate_not_approved")
        # Another revision counts while its bill exists; a deleted bill leaves room for a new revision.
        carried = (
            select(BOQ.id)
            .join(SolicitationEstimate, SolicitationEstimate.promoted_boq_id == BOQ.id)
            .where(SolicitationEstimate.solicitation_id == solicitation.id)
            .limit(1)
        )
        if estimate.promoted_boq_id or (await self.session.execute(carried)).first():
            raise _problem(status.HTTP_409_CONFLICT, "already_carried_to_project")
        if solicitation.status in ("no_bid", "lost", "cancelled") or solicitation.our_result in (
            "lost",
            "not_submitted",
        ):
            raise _problem(status.HTTP_409_CONFLICT, "solicitation_not_won")
        project = await self.session.get(Project, project_id)
        if project is None:
            raise _not_found("Project")
        if await self._existing_project(solicitation) not in (None, project_id):
            # Only a carry-over whose bill was deleted since may be redone elsewhere, and no award sits on it.
            redo = any(e.promoted_boq_id for e in await self.list_estimates(solicitation.id))
            if not redo or any(b.awarded_guarantee_ids for b in await self.list_bonds(solicitation.id)):
                raise _problem(status.HTTP_409_CONFLICT, "filed_under_other_project")
        project_currency = (project.currency or "").strip().upper()
        if estimate.currency and project_currency and estimate.currency != project_currency:
            raise _problem(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "estimate_currency_mismatch",
                estimate=estimate.currency,
                project=project_currency,
            )
        lines = await self.list_estimate_lines(estimate.id)
        unpriced = {
            line.id
            for line in lines
            if logic.line_amount(line.quantity, line.unit_cost, line.amount, estimate.currency) is None
        }
        if unpriced and not confirm_unpriced:
            raise _problem(status.HTTP_409_CONFLICT, "unpriced_lines", lines=str(len(unpriced)))
        boq = BOQ(
            project_id=project_id,
            name=f"{solicitation.reference or solicitation.title} - pursuit estimate rev {estimate.revision_no}"[:255],
            description=estimate.assumptions,
            status="draft",
            estimate_type="pursuit",
        )
        self.session.add(boq)
        await self.session.flush()
        for index, line in enumerate(lines, start=1):
            carried_line = logic.carried_position(line.quantity, line.unit, line.unit_cost, line.amount)
            self.session.add(
                Position(
                    boq_id=boq.id,
                    ordinal=(line.wbs_code or str(line.line_no or index))[:50],
                    description=line.description or line.kind,
                    unit=carried_line.unit,
                    quantity=str(carried_line.quantity),
                    unit_rate=str(carried_line.rate),
                    total=str(carried_line.total),
                    source="pursuit_estimate",
                    sort_order=index,
                    metadata_={
                        "solicitation_id": str(solicitation.id),
                        "estimate_id": str(estimate.id),
                        "estimate_line_id": str(line.id),
                        "kind": line.kind,
                        "wbs_code": line.wbs_code,
                        "schedule_ref": line.schedule_ref,
                        "baseline_ref": line.baseline_ref,
                        "assumptions": line.assumptions,
                        "attachments": line.attachments,
                        "estimate_source": {
                            "quantity": None if line.quantity is None else str(line.quantity),
                            "unit": line.unit,
                            "unit_cost": None if line.unit_cost is None else str(line.unit_cost),
                            "amount": None if line.amount is None else str(line.amount),
                        },
                        **({"unpriced": True} if line.id in unpriced else {}),
                    },
                )
            )
        estimate.promoted_boq_id = boq.id
        solicitation.project_id = project_id
        solicitation.status = "awarded"
        await self.session.flush()
        await self._sync_outcome(solicitation)
        return estimate
