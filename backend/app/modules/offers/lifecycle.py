# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""From a sent offer to a running job: e-signature, contract value over change orders, hand-over.

The offer module owns the proposal; this file only wires it to the modules that already do the work:
``signing`` (native e-signature), ``changeorders`` (variations against the baseline), ``schedule``
(generate-from-boq), ``progress`` (one reading per position), ``tasks`` and ``bcf`` (drawing issues).
Each of those is optional: a missing module shows up as a skipped step in the result, never as a failure.
"""

from __future__ import annotations

import hashlib
import json
import logging
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select

from app.modules.offers.client_view import client_line
from app.modules.offers.models import Offer
from app.modules.offers.service import OfferService
from app.modules.offers.text_library import custom_id

logger = logging.getLogger(__name__)

OFFER_REF_PREFIX = "offer:"
CHANGEORDER_REF_PREFIX = "changeorder:"
#: Statuses of a change order that count towards the contract value.
APPROVED_CO_STATUSES = ("approved", "executed")


def _conflict(code: str, message: str, status: int = 409) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, "message": message})


def _digest(body: dict[str, Any]) -> str:
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def offer_content_hash(offer: Any) -> str:
    """SHA-256 over what the client signs: number, revision, the client-visible lines, totals and texts."""
    texts = {k: (v or {}).get("body", "") for k, v in (offer.texts or {}).items()}
    # Only offers with custom blocks carry this part, so the hash of every offer signed before stays the same.
    custom = {
        k: [v.get("title") or "", v.get("position") or ""] for k, v in (offer.texts or {}).items() if custom_id(k)
    }
    return _digest(
        {
            **({"custom_texts": custom} if custom else {}),
            "number": offer.number,
            "revision": offer.revision,
            "currency": offer.currency,
            "lines": [client_line(ln) for ln in offer.lines or []],
            "totals": offer.totals or {},
            "texts": texts,
            "scopes": (offer.metadata_ or {}).get("section_scopes") or {},
        }
    )


def change_order_content_hash(order: Any, items: list[Any] | None = None) -> str:
    """SHA-256 over the commercial body of a change order."""
    return _digest(
        {
            "code": order.code,
            "title": order.title,
            "description": order.description or "",
            "cost_impact": str(order.cost_impact),
            "currency": order.currency or "",
            "schedule_impact_days": order.schedule_impact_days,
            "items": sorted(
                f"{getattr(i, 'description', '')}|{getattr(i, 'change_type', '')}|{getattr(i, 'cost_delta', '')}"
                for i in (items or [])
            ),
        }
    )


async def _order_items(session: Any, order_id: uuid.UUID) -> list[Any]:
    from app.modules.changeorders.models import ChangeOrderItem  # noqa: PLC0415

    stmt = select(ChangeOrderItem).where(ChangeOrderItem.change_order_id == order_id)
    return list((await session.execute(stmt)).scalars().all())


async def _resolve_offer_hash(session: Any, document_ref: str) -> str | None:
    try:
        offer_id = uuid.UUID(document_ref[len(OFFER_REF_PREFIX) :])
    except ValueError:
        return None
    offer = await session.get(Offer, offer_id)
    return offer_content_hash(offer) if offer is not None else None


async def _resolve_change_order_hash(session: Any, document_ref: str) -> str | None:
    from app.modules.changeorders.service import ChangeOrderService  # noqa: PLC0415

    try:
        order_id = uuid.UUID(document_ref[len(CHANGEORDER_REF_PREFIX) :])
    except ValueError:
        return None
    order = await ChangeOrderService(session).get_order(order_id)
    return change_order_content_hash(order, await _order_items(session, order.id))


def register_signing_hash_resolvers() -> None:
    """Let native signing recompute the hash of an offer or a change order at the moment of signing."""
    try:
        from app.modules.signing.service import register_hash_resolver  # noqa: PLC0415
    except ImportError:  # pragma: no cover - deployment without the signing module
        return
    register_hash_resolver(OFFER_REF_PREFIX, _resolve_offer_hash)
    register_hash_resolver(CHANGEORDER_REF_PREFIX, _resolve_change_order_hash)


def signing_link(project_id: uuid.UUID, session_id: uuid.UUID) -> str:
    """The in-app route where the named signer signs."""
    return f"/projects/{project_id}/signing?session={session_id}"


class LifecycleService:
    def __init__(self, session: Any) -> None:
        self.session = session
        self.offers = OfferService(session)

    # -- R26: the client proposal --------------------------------------------------------------
    async def set_section_scopes(self, offer_id: uuid.UUID, scopes: dict[str, str]) -> Offer:
        """Store the scope text printed under each section heading; only a draft can change."""
        offer = await self.offers.get(offer_id)
        self.offers._assert_editable(offer)  # noqa: SLF001
        known = {str(ln.get("ordinal")) for ln in offer.lines or [] if ln.get("kind") == "section"}
        clean = {k: v.strip() for k, v in scopes.items() if k in known and v and v.strip()}
        offer.metadata_ = {**(offer.metadata_ or {}), "section_scopes": clean}
        await self.session.flush()
        return offer

    async def _open_session(
        self,
        project_id: uuid.UUID,
        ref: str,
        content_hash: str,
        signatories: list[dict[str, Any]],
        metadata: dict[str, Any],
        user_id: str | None,
    ) -> Any:
        from app.modules.signing.repository import SigningRepository  # noqa: PLC0415
        from app.modules.signing.schemas import SigningSessionCreate  # noqa: PLC0415
        from app.modules.signing.service import SigningService  # noqa: PLC0415

        service = SigningService(self.session)
        existing = await SigningRepository(self.session).list_sessions_for_document(ref)
        live = [s for s in existing if s.status not in ("declined", "expired")]
        if live:
            row = live[0]
            if row.document_content_hash != content_hash:
                await service.rehash(row, content_hash, user_id=user_id)
            return row
        return await service.create_session(
            SigningSessionCreate(
                project_id=project_id,
                document_ref=ref,
                document_content_hash=content_hash,
                signatory_map=signatories,
                status="awaiting_signatures",
                metadata=metadata,
            ),
            user_id=user_id,
        )

    async def request_offer_signature(
        self, offer_id: uuid.UUID, user_id: str | None, client_user_id: str | None
    ) -> dict[str, Any]:
        """Open (or reuse) the e-signature session of a sent offer and return the link for the client."""
        offer = await self.offers.get(offer_id)
        self.offers.refuse_superseded(offer)
        if offer.status not in ("sent", "accepted"):
            raise _conflict("offer_not_sent", "Send the offer before asking for a signature.")
        client_name = str((offer.customer or {}).get("name") or "").strip()
        if not client_name:
            raise _conflict("offer_no_client", "The offer has no client to sign.", 422)
        signatories: list[dict[str, Any]] = [
            {"name": client_name, "role": "client", "required": True, "user_id": client_user_id}
        ]
        row = await self._open_session(
            offer.project_id,
            f"{OFFER_REF_PREFIX}{offer.id}",
            offer_content_hash(offer),
            signatories,
            {"offer_id": str(offer.id), "number": offer.number, "revision": offer.revision},
            user_id,
        )
        offer.metadata_ = {**(offer.metadata_ or {}), "signing_session_id": str(row.id)}
        await self.session.flush()
        return {"session_id": row.id, "status": row.status, "link": signing_link(offer.project_id, row.id)}

    async def accept_signed(self, offer_id: uuid.UUID, user_id: str | None, create_contract: bool) -> Any:
        """Accept an offer once the client has signed it: the BOQ is locked and baselined by ``accept``."""
        from app.modules.offers.schemas import AcceptRequest  # noqa: PLC0415
        from app.modules.signing.repository import SigningRepository  # noqa: PLC0415

        offer = await self.offers.get(offer_id)
        sessions = await SigningRepository(self.session).list_sessions_for_document(f"{OFFER_REF_PREFIX}{offer.id}")
        if not any(s.status == "fully_signed" for s in sessions):
            raise _conflict("offer_not_signed", "The client has not signed this offer yet.")
        return await self.offers.accept(offer_id, AcceptRequest(create_contract=create_contract), user_id)

    # -- R27: contract value over the baseline -------------------------------------------------
    async def accepted_offer(self, project_id: uuid.UUID) -> Offer | None:
        stmt = (
            select(Offer)
            .where(Offer.project_id == project_id, Offer.status == "accepted")
            .order_by(Offer.decided_at.desc())
            .limit(1)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def contract_value(self, project_id: uuid.UUID) -> dict[str, Any]:
        """Baseline plus approved change orders, with every change order listed and its client signature."""
        offer = await self.accepted_offer(project_id)
        if offer is None:
            raise _conflict("no_baseline", "No accepted offer: the contract has no baseline yet.", 404)
        baseline = (offer.metadata_ or {}).get("baseline") or {}
        currency = str(baseline.get("currency") or offer.currency or "")
        base = Decimal(str(baseline.get("net") or "0"))
        rows: list[dict[str, Any]] = []
        approved = Decimal("0")
        pending = Decimal("0")
        skipped: list[str] = []
        try:
            from app.modules.changeorders.models import ChangeOrder  # noqa: PLC0415
            from app.modules.signing.repository import SigningRepository  # noqa: PLC0415

            orders = (
                (
                    await self.session.execute(
                        select(ChangeOrder).where(ChangeOrder.project_id == project_id).order_by(ChangeOrder.code)
                    )
                )
                .scalars()
                .all()
            )
            sign_repo = SigningRepository(self.session)
        except ImportError:  # pragma: no cover - deployment without change orders
            orders = []
        for order in orders:
            if order.status in ("rejected", "draft", "void", "cancelled"):
                continue
            amount = Decimal(str(order.approved_amount if order.approved_amount is not None else order.cost_impact))
            counts = order.status in APPROVED_CO_STATUSES
            if order.currency and currency and order.currency != currency:
                skipped.append(order.code)
                counts = False
            sessions = await sign_repo.list_sessions_for_document(f"{CHANGEORDER_REF_PREFIX}{order.id}")
            signed = any(s.status == "fully_signed" for s in sessions)
            if counts:
                approved += amount
            elif order.code not in skipped:
                pending += amount
            rows.append(
                {
                    "id": order.id,
                    "code": order.code,
                    "title": order.title,
                    "status": order.status,
                    "amount": str(amount),
                    "counted": counts,
                    "client_signed": signed,
                }
            )
        return {
            "offer_id": offer.id,
            "currency": currency,
            "baseline": str(base),
            "approved_changes": str(approved),
            "contract_value": str(base + approved),
            "pending_changes": str(pending),
            "change_orders": rows,
            "skipped_currency_mismatch": skipped,
            "baseline_at": baseline.get("at"),
        }

    async def request_change_order_signature(
        self, order_id: uuid.UUID, user_id: str | None, client_user_id: str | None
    ) -> dict[str, Any]:
        """Ask the client to sign an approved change order."""
        from app.modules.changeorders.service import ChangeOrderService  # noqa: PLC0415

        order = await ChangeOrderService(self.session).get_order(order_id)
        if order.status not in APPROVED_CO_STATUSES:
            raise _conflict("change_order_not_approved", "Only an approved change order goes to the client.")
        offer = await self.accepted_offer(order.project_id)
        client_name = str(((offer.customer if offer else None) or {}).get("name") or "").strip()
        if not client_name:
            raise _conflict("offer_no_client", "The accepted offer has no client to sign.", 422)
        row = await self._open_session(
            order.project_id,
            f"{CHANGEORDER_REF_PREFIX}{order.id}",
            change_order_content_hash(order, await _order_items(self.session, order.id)),
            [{"name": client_name, "role": "client", "required": True, "user_id": client_user_id}],
            {"change_order_id": str(order.id), "code": order.code},
            user_id,
        )
        return {"session_id": row.id, "status": row.status, "link": signing_link(order.project_id, row.id)}

    # -- R28: one-click hand-over --------------------------------------------------------------
    async def handover(self, offer_id: uuid.UUID, user_id: str | None) -> dict[str, Any]:
        """Schedule from the BOQ, a zero reading per position, a task per section, a drawing-issue topic."""
        offer = await self.offers.get(offer_id)
        if offer.status != "accepted":
            raise _conflict("offer_not_accepted", "Only an accepted offer can be handed over.")
        done = (offer.metadata_ or {}).get("handover")
        if done:
            return {**done, "already": True}
        result: dict[str, Any] = {
            "at": datetime.now(UTC).isoformat(),
            "schedule_id": None,
            "activities": 0,
            "progress_entries": 0,
            "tasks": 0,
            "bcf_topic_id": None,
            "skipped": [],
        }
        for step in (self._hand_schedule, self._hand_progress, self._hand_tasks, self._hand_drawing_issues):
            try:
                async with self.session.begin_nested():
                    await step(offer, user_id, result)
            except ImportError:
                result["skipped"].append(step.__name__.removeprefix("_hand_"))
            except HTTPException as exc:
                logger.info("Hand-over step %s refused: %s", step.__name__, exc.detail)
                result["skipped"].append(step.__name__.removeprefix("_hand_"))
        offer.metadata_ = {**(offer.metadata_ or {}), "handover": result}
        await self.session.flush()
        return {**result, "already": False}

    async def _hand_schedule(self, offer: Offer, user_id: str | None, result: dict[str, Any]) -> None:
        from app.modules.schedule.schemas import ScheduleCreate  # noqa: PLC0415
        from app.modules.schedule.service import ScheduleService  # noqa: PLC0415

        service = ScheduleService(self.session)
        existing, _ = await service.list_schedules_for_project(offer.project_id, limit=1)
        if existing:
            schedule = existing[0]
        else:
            schedule = await service.create_schedule(
                ScheduleCreate(project_id=offer.project_id, name=f"{offer.number} master schedule")
            )
        created = await service.generate_from_boq(schedule.id, offer.boq_id)
        result["schedule_id"] = str(schedule.id)
        result["activities"] = len(created)

    async def _hand_progress(self, offer: Offer, user_id: str | None, result: dict[str, Any]) -> None:
        from app.modules.progress.schemas import ProgressEntryCreate  # noqa: PLC0415
        from app.modules.progress.service import ProgressService  # noqa: PLC0415

        service = ProgressService(self.session)
        period = datetime.now(UTC).strftime("%Y-%m")
        count = 0
        for ln in offer.lines or []:
            pid = ln.get("position_id")
            if ln.get("kind") == "section" or not pid or ln.get("role") in ("optional", "alternative"):
                continue
            await service.record_entry(
                ProgressEntryCreate(
                    project_id=offer.project_id,
                    boq_position_id=uuid.UUID(str(pid)),
                    period_label=period,
                    percent_complete=0.0,
                    notes="Hand-over baseline",
                ),
                user_id=user_id,
            )
            count += 1
        result["progress_entries"] = count

    async def _hand_tasks(self, offer: Offer, user_id: str | None, result: dict[str, Any]) -> None:
        from app.modules.tasks.schemas import TaskCreate  # noqa: PLC0415
        from app.modules.tasks.service import TaskService  # noqa: PLC0415

        service = TaskService(self.session)
        sections = [ln for ln in offer.lines or [] if ln.get("kind") == "section" and ln.get("ordinal") != "M"]
        titles = [f"{offer.number}: {ln.get('ordinal', '')} {ln.get('description', '')}".strip() for ln in sections]
        for title in titles or [f"{offer.number}: kick-off"]:
            await service.create_task(
                TaskCreate(project_id=offer.project_id, task_type="task", title=title[:500]),
                user_id,
            )
        result["tasks"] = len(titles) or 1

    async def _hand_drawing_issues(self, offer: Offer, user_id: str | None, result: dict[str, Any]) -> None:
        from app.modules.bcf.schemas import TopicCreate  # noqa: PLC0415
        from app.modules.bcf.service import BCFService  # noqa: PLC0415

        topic = await BCFService(self.session).create_topic(
            offer.project_id,
            TopicCreate(
                title=f"{offer.number}: hand-over review",
                description="Pin issues to the drawings and models of this job here.",
                topic_type="Issue",
                labels=["handover"],
            ),
            author=str(user_id or ""),
            user_id=str(user_id or ""),
        )
        result["bcf_topic_id"] = str(topic.id)
