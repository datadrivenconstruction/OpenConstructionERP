# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠File Transmittals (W7) service layer.

Holds the create/send lifecycle, the cover-sheet generator (PDF via
``reportlab`` when available, plain-text TXT fallback otherwise) and
the ack-token mint/verify flow used by the public ACK endpoint.

The cover sheet used to be laid out on US Letter for the whole world. It was
the only document in the tree fixed at Letter that is not about the United
States - the AIA payment application next door is a US form and is right to be
- so a German or Japanese recipient got a sheet their printer tray does not
hold, from a module that has nothing to do with the US. The size now comes from
:mod:`app.core.paper_size`, which reads the sender's Settings preference and
falls back to the project's country.
"""

from __future__ import annotations

import asyncio
import logging
import secrets
import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.document_forms_i18n import register_form_catalogue
from app.modules.file_transmittals import revision_check
from app.modules.file_transmittals.models import (
    TRANSMITTAL_REASONS,
    FileTransmittal,
    FileTransmittalItem,
    FileTransmittalRecipient,
)
from app.modules.file_transmittals.schemas import (
    TransmittalCreate,
    TransmittalItemCreate,
    TransmittalRecipientCreate,
)

if TYPE_CHECKING:  # pragma: no cover
    pass

logger = logging.getLogger(__name__)

_COVER_KEY_PREFIX = "transmittals"

COVER_CATALOGUE = register_form_catalogue("file_transmittal_cover")


def _cover_sent_at(transmittal: Any, lang: str) -> str:
    """The send time in the date pattern of the cover language."""
    return transmittal.sent_at.astimezone(UTC).strftime(COVER_CATALOGUE.tr(lang, "datetime_format"))


# ── Cover-sheet generators ────────────────────────────────────────────────


def _build_cover_text(transmittal: FileTransmittal, locale: str | None = None) -> bytes:
    """Compose a deterministic plain-text cover sheet for a transmittal.

    Used both as the TXT fallback when ``reportlab`` is unavailable and
    as the text source the PDF generator lays out. The format is human-
    readable and grep-friendly so a recipient can parse it manually if
    needed.
    """
    lang = COVER_CATALOGUE.normalize(locale)

    def tr(key: str) -> str:
        return COVER_CATALOGUE.tr(lang, key)

    lines: list[str] = []
    lines.append(tr("heading"))
    lines.append("=" * 60)
    lines.append("")
    lines.append(f"{tr('number')}: {transmittal.number}")
    lines.append(f"{tr('subject')}: {transmittal.subject}")
    lines.append(f"{tr('reason')}: {transmittal.reason_code}")
    lines.append(f"{tr('sent_at')}: {_cover_sent_at(transmittal, lang)}")
    lines.append(f"{tr('status')}: {transmittal.status}")
    if transmittal.notes:
        lines.append("")
        lines.append(f"{tr('notes')}:")
        for nl in transmittal.notes.splitlines() or [transmittal.notes]:
            lines.append(f"  {nl}")
    lines.append("")
    lines.append(tr("items"))
    lines.append("-" * 60)
    if not transmittal.items:
        lines.append(f"  {tr('no_items')}")
    else:
        for idx, item in enumerate(transmittal.items, start=1):
            ver = f" (v{item.file_version_snapshot})" if item.file_version_snapshot else ""
            lines.append(f"  {idx:>2}. [{item.file_kind}] {item.canonical_name_snapshot}{ver}")
    lines.append("")
    lines.append(tr("recipients"))
    lines.append("-" * 60)
    if not transmittal.recipients:
        lines.append(f"  {tr('no_recipients')}")
    else:
        for r in transmittal.recipients:
            label = r.display_name or r.email
            role = f" - {r.role}" if r.role else ""
            lines.append(f"  - {label} <{r.email}>{role}")
    lines.append("")
    lines.append("=" * 60)
    lines.append(tr("generated_by"))
    return ("\n".join(lines) + "\n").encode("utf-8")


def _cover_snapshot(transmittal: FileTransmittal) -> SimpleNamespace:
    """Copy the fields the cover sheet reads into plain values.

    The PDF is laid out in a worker thread, and no ORM row may cross into it,
    so the send and read paths hand :func:`_build_cover_pdf` this snapshot.
    """
    return SimpleNamespace(
        number=transmittal.number,
        subject=transmittal.subject,
        reason_code=transmittal.reason_code,
        sent_at=transmittal.sent_at,
        status=transmittal.status,
        notes=transmittal.notes,
        items=[
            SimpleNamespace(
                file_kind=it.file_kind,
                canonical_name_snapshot=it.canonical_name_snapshot,
                file_version_snapshot=it.file_version_snapshot,
            )
            for it in transmittal.items
        ],
        recipients=[
            SimpleNamespace(email=r.email, display_name=r.display_name, role=r.role) for r in transmittal.recipients
        ],
    )


def _build_cover_pdf(
    transmittal: FileTransmittal | SimpleNamespace,
    pagesize: tuple[float, float],
    locale: str | None = None,
) -> bytes | None:
    """Render a PDF cover sheet via ``reportlab``, or ``None`` if unavailable.

    The PDF is intentionally minimal: title, header table, body lines.
    Falls back to ``None`` (and the caller writes the plain-text version)
    on any failure so the send path never crashes on a layout error.

    ``pagesize`` is ``(width, height)`` in points, from
    :func:`TransmittalService.cover_page_size`. It is a required argument
    rather than one defaulting to a size, so a new call site has to decide
    where its paper comes from instead of inheriting a hard-coded sheet - which
    is how this generator came to print Letter for the whole world.
    """
    try:
        from io import BytesIO

        from reportlab.lib import colors
        from reportlab.lib.styles import getSampleStyleSheet
        from reportlab.lib.units import inch
        from reportlab.platypus import (
            Paragraph,
            SimpleDocTemplate,
            Spacer,
            Table,
            TableStyle,
        )

        from app.core.pdf_branding import branded_doc_metadata, branded_header_logo, branded_letterhead
        from app.core.pdf_fonts import BODY_FONT, BOLD_FONT, register_pdf_fonts
    except Exception:  # noqa: BLE001 - optional dep
        logger.debug(
            "reportlab unavailable; transmittal cover will be TXT",
            exc_info=True,
        )
        return None

    lang = COVER_CATALOGUE.normalize(locale)

    def tr(key: str) -> str:
        return COVER_CATALOGUE.tr(lang, key)

    try:
        register_pdf_fonts()
        buf = BytesIO()
        doc = SimpleDocTemplate(
            buf,
            pagesize=pagesize,
            leftMargin=0.75 * inch,
            rightMargin=0.75 * inch,
            topMargin=0.75 * inch,
            bottomMargin=0.75 * inch,
            title=COVER_CATALOGUE.tr(lang, "title", number=transmittal.number),
            **branded_doc_metadata(),
        )
        # The three tables below were drawn in inches against the 7.0in content
        # box US Letter leaves at 0.75in margins, and the widest of them is
        # 6.9in. A4's content box is 6.77in, so those literals would have drawn
        # 0.13in past the right margin the moment this sheet stopped being
        # Letter - silently, because reportlab draws a too-wide table rather
        # than refusing it. The design is kept in the inches a reader can check
        # against the sheet and scaled to whatever frame the resolved size
        # gives, so the proportions survive and nothing leaves the page.
        design_width = 7.0 * inch

        def cols(*widths_in: float) -> list[float]:
            """The design's column widths in points, scaled to this frame."""
            scale = doc.width / design_width
            return [w * inch * scale for w in widths_in]

        styles = getSampleStyleSheet()
        styles["Title"].fontName = BOLD_FONT
        styles["Heading3"].fontName = BOLD_FONT
        styles["BodyText"].fontName = BODY_FONT
        story: list = []
        story.append(
            Paragraph(
                f"<b>{COVER_CATALOGUE.tr(lang, 'title', number=transmittal.number)}</b>",
                styles["Title"],
            )
        )
        story.append(Spacer(1, 0.15 * inch))

        header_rows = [
            [tr("subject"), transmittal.subject],
            [tr("reason"), transmittal.reason_code],
            [tr("sent_at"), _cover_sent_at(transmittal, lang)],
            [tr("status"), transmittal.status],
        ]
        if transmittal.notes:
            header_rows.append([tr("notes"), transmittal.notes])
        tbl = Table(header_rows, colWidths=cols(1.2, 5.5))
        tbl.setStyle(
            TableStyle(
                [
                    ("FONT", (0, 0), (-1, -1), BODY_FONT, 9),
                    ("FONT", (0, 0), (0, -1), BOLD_FONT, 9),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    (
                        "LINEBELOW",
                        (0, 0),
                        (-1, -1),
                        0.25,
                        colors.lightgrey,
                    ),
                ]
            )
        )
        story.append(tbl)
        story.append(Spacer(1, 0.2 * inch))

        story.append(Paragraph(f"<b>{tr('items')}</b>", styles["Heading3"]))
        if not transmittal.items:
            story.append(Paragraph(f"<i>{tr('no_items')}</i>", styles["BodyText"]))
        else:
            data: list[list[str]] = [["#", tr("col_kind"), tr("col_name"), tr("col_version")]]
            for idx, it in enumerate(transmittal.items, start=1):
                data.append(
                    [
                        str(idx),
                        it.file_kind,
                        it.canonical_name_snapshot,
                        it.file_version_snapshot or "",
                    ]
                )
            items_tbl = Table(
                data,
                colWidths=cols(0.4, 1.1, 4.7, 0.7),
            )
            items_tbl.setStyle(
                TableStyle(
                    [
                        ("FONT", (0, 0), (-1, 0), BOLD_FONT, 9),
                        ("FONT", (0, 1), (-1, -1), BODY_FONT, 9),
                        ("BACKGROUND", (0, 0), (-1, 0), colors.whitesmoke),
                        (
                            "GRID",
                            (0, 0),
                            (-1, -1),
                            0.25,
                            colors.lightgrey,
                        ),
                        ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ]
                )
            )
            story.append(items_tbl)
        story.append(Spacer(1, 0.2 * inch))

        story.append(Paragraph(f"<b>{tr('recipients')}</b>", styles["Heading3"]))
        if not transmittal.recipients:
            story.append(Paragraph(f"<i>{tr('no_recipients')}</i>", styles["BodyText"]))
        else:
            r_data: list[list[str]] = [[tr("col_email"), tr("col_name"), tr("col_role")]]
            for r in transmittal.recipients:
                r_data.append([r.email, r.display_name or "", r.role or ""])
            r_tbl = Table(
                r_data,
                colWidths=cols(2.7, 2.2, 2.0),
            )
            r_tbl.setStyle(
                TableStyle(
                    [
                        ("FONT", (0, 0), (-1, 0), BOLD_FONT, 9),
                        ("FONT", (0, 1), (-1, -1), BODY_FONT, 9),
                        ("BACKGROUND", (0, 0), (-1, 0), colors.whitesmoke),
                        (
                            "GRID",
                            (0, 0),
                            (-1, -1),
                            0.25,
                            colors.lightgrey,
                        ),
                    ]
                )
            )
            story.append(r_tbl)

        # The frame pads 6pt on each side, so this is the width a flowable can use.
        letterhead = branded_letterhead(doc.width - 12, doc_type="transmittal")
        if letterhead is not None:
            story.insert(0, letterhead)

        def _first_page(canvas, page_doc) -> None:
            # A letterhead already carries the logo; the header copy would print it twice.
            if letterhead is None:
                branded_header_logo(canvas, page_doc)

        doc.build(story, onFirstPage=_first_page, onLaterPages=branded_header_logo)
        return buf.getvalue()
    except Exception:  # noqa: BLE001 - never let cover-render crash the send
        logger.exception("Cover-sheet PDF generation failed; falling back to TXT")
        return None


# ── Service ───────────────────────────────────────────────────────────────


class TransmittalService:
    """Stateless business logic for ``oe_file_transmittal``."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    # ── Paper ──────────────────────────────────────────────────────────

    async def cover_page_size(self, transmittal: FileTransmittal) -> tuple[float, float]:
        """The sheet this transmittal's cover is laid out on, in points.

        Two inputs, in this order of precedence, resolved by
        :func:`app.core.paper_size.resolve_paper_size`: the sender's Settings
        preference, and - when that is the unset ``"auto"`` - the country the
        project states.

        **The sender and not the reader**, which is the decision worth
        recording. A cover sheet is stored once at send time and handed back
        unchanged to everyone who downloads it afterwards, including recipients
        who have no account here at all, so a size read from whoever is asking
        would make one document render two ways and would change under a
        regenerate. The sender is the person who produced it and is the one the
        preference belongs to.

        Never raises. A project or user row that cannot be read leaves the
        argument ``None``, which resolves to the platform default, on the same
        reasoning the rest of this generator is written on: a document a
        recipient is waiting for must not be lost to a lookup.
        """
        from app.core.paper_size import resolve_paper_size
        from app.modules.projects.models import Project
        from app.modules.users.models import User

        preference: str | None = None
        country_code: str | None = None
        try:
            country_code = (
                await self.session.execute(select(Project.country_code).where(Project.id == transmittal.project_id))
            ).scalar_one_or_none()
            if transmittal.sender_id is not None:
                preference = (
                    await self.session.execute(select(User.paper_size).where(User.id == transmittal.sender_id))
                ).scalar_one_or_none()
        except Exception:  # noqa: BLE001 - fall back to the platform default, never break a cover sheet
            logger.debug("Could not resolve the cover sheet paper size; using the default", exc_info=True)
        return resolve_paper_size(preference, country_code)

    # ── Read ───────────────────────────────────────────────────────────

    async def list_for_project(self, project_id: uuid.UUID) -> list[FileTransmittal]:
        """Newest-first transmittal list for a project."""
        stmt = (
            select(FileTransmittal)
            .where(FileTransmittal.project_id == project_id)
            .options(
                selectinload(FileTransmittal.items),
                selectinload(FileTransmittal.recipients),
            )
            .order_by(FileTransmittal.created_at.desc())
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def get(self, transmittal_id: uuid.UUID) -> FileTransmittal:
        """Load by id (404 on miss). Items + recipients eagerly loaded."""
        stmt = (
            select(FileTransmittal)
            .where(FileTransmittal.id == transmittal_id)
            .options(
                selectinload(FileTransmittal.items),
                selectinload(FileTransmittal.recipients),
            )
        )
        row = (await self.session.execute(stmt)).scalar_one_or_none()
        if row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Transmittal {transmittal_id} not found",
            )
        return row

    # ── Number allocation ─────────────────────────────────────────────

    async def _next_number(self, project_id: uuid.UUID) -> str:
        """Allocate ``T-NNNN`` based on ``MAX(number)`` for the project.

        ``UniqueConstraint(project_id, number)`` is the final guard
        against a race; the service-level allocation is the optimistic
        path.
        """
        stmt = select(func.count(FileTransmittal.id)).where(FileTransmittal.project_id == project_id)
        current = int((await self.session.execute(stmt)).scalar_one() or 0)
        # Parse existing numbers to find the actual max (skips manual edits).
        max_stmt = select(FileTransmittal.number).where(FileTransmittal.project_id == project_id)
        max_n = 0
        for (num,) in (await self.session.execute(max_stmt)).all():
            try:
                n = int(str(num).removeprefix("T-").lstrip("0") or "0")
                if n > max_n:
                    max_n = n
            except ValueError:
                continue
        return f"T-{max(max_n, current) + 1:04d}"

    # ── Create / mutate ───────────────────────────────────────────────

    async def create_draft(
        self,
        data: TransmittalCreate,
        sender_id: str | None,
    ) -> FileTransmittal:
        """Create a draft transmittal with optional items + recipients.

        ``sent_at`` is initialised to ``utcnow()`` so the row is sortable
        immediately; the ``send/`` endpoint refreshes it to the actual
        send timestamp when the draft is dispatched.
        """
        if data.reason_code not in TRANSMITTAL_REASONS:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Unknown reason_code '{data.reason_code}'",
            )
        # Resolve every item before anything is written, so a refused item leaves no half-made draft.
        pinned: list[str | None | bool] = [
            await revision_check.pin_item(self.session, data.project_id, data.reason_code, it.file_kind, it.file_id)
            for it in data.items
        ]
        number = await self._next_number(data.project_id)
        now = datetime.now(UTC)
        sender_uuid: uuid.UUID | None = None
        if sender_id:
            try:
                sender_uuid = uuid.UUID(str(sender_id))
            except (TypeError, ValueError):
                sender_uuid = None
        transmittal = FileTransmittal(
            project_id=data.project_id,
            number=number,
            subject=data.subject,
            reason_code=data.reason_code,
            sender_id=sender_uuid,
            sent_at=now,
            status="draft",
            notes=data.notes,
        )
        self.session.add(transmittal)
        await self.session.flush()

        for idx, it in enumerate(data.items):
            self.session.add(
                FileTransmittalItem(
                    transmittal_id=transmittal.id,
                    file_kind=it.file_kind,
                    file_id=it.file_id,
                    canonical_name_snapshot=it.canonical_name_snapshot,
                    file_version_snapshot=it.file_version_snapshot if pinned[idx] is False else pinned[idx],
                    sort_order=it.sort_order or idx,
                )
            )
        for r in data.recipients:
            self.session.add(
                FileTransmittalRecipient(
                    transmittal_id=transmittal.id,
                    email=str(r.email).lower(),
                    display_name=r.display_name,
                    role=r.role,
                )
            )
        await self.session.flush()
        return await self.get(transmittal.id)

    @staticmethod
    def _assert_draft(transmittal: FileTransmittal) -> None:
        """Guard: only ``draft`` transmittals may be mutated.

        A ``sent`` / ``acknowledged`` / ``rejected`` transmittal is a formal
        historical record; adding/removing items or recipients after dispatch
        would retroactively alter what was transmitted and to whom. Mirrors the
        FSM editability guard used elsewhere (e.g. variations) - 409 with a
        descriptive message.
        """
        if transmittal.status != "draft":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(f"Transmittal is {transmittal.status} and is no longer editable"),
            )

    async def add_item(self, transmittal_id: uuid.UUID, item: TransmittalItemCreate) -> FileTransmittalItem:
        """Append an item to an existing transmittal (draft only)."""
        transmittal = await self.get(transmittal_id)
        self._assert_draft(transmittal)
        pinned = await revision_check.pin_item(
            self.session, transmittal.project_id, transmittal.reason_code, item.file_kind, item.file_id
        )
        # Compute next sort order.
        next_order = max((it.sort_order for it in transmittal.items), default=-1) + 1
        row = FileTransmittalItem(
            transmittal_id=transmittal.id,
            file_kind=item.file_kind,
            file_id=item.file_id,
            canonical_name_snapshot=item.canonical_name_snapshot,
            file_version_snapshot=item.file_version_snapshot if pinned is False else pinned,
            sort_order=item.sort_order or next_order,
        )
        self.session.add(row)
        await self.session.flush()
        return row

    async def remove_item(self, transmittal_id: uuid.UUID, item_id: uuid.UUID) -> None:
        """Delete one item from a transmittal (draft only)."""
        self._assert_draft(await self.get(transmittal_id))
        stmt = select(FileTransmittalItem).where(
            FileTransmittalItem.id == item_id,
            FileTransmittalItem.transmittal_id == transmittal_id,
        )
        row = (await self.session.execute(stmt)).scalar_one_or_none()
        if row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Item {item_id} not found in transmittal {transmittal_id}",
            )
        await self.session.delete(row)
        await self.session.flush()
        # Expire the parent transmittal's relationship cache so a
        # subsequent ``get()`` reflects the deletion. Without this the
        # SQLAlchemy identity-map keeps the stale items collection.
        parent = await self.session.get(FileTransmittal, transmittal_id)
        if parent is not None:
            await self.session.refresh(parent, ["items"])

    async def add_recipient(
        self,
        transmittal_id: uuid.UUID,
        recipient: TransmittalRecipientCreate,
    ) -> FileTransmittalRecipient:
        """Append a recipient to an existing transmittal (draft only, idempotent on email)."""
        transmittal = await self.get(transmittal_id)
        self._assert_draft(transmittal)
        email_lower = str(recipient.email).lower()
        for existing in transmittal.recipients:
            if existing.email.lower() == email_lower:
                return existing
        row = FileTransmittalRecipient(
            transmittal_id=transmittal.id,
            email=email_lower,
            display_name=recipient.display_name,
            role=recipient.role,
        )
        self.session.add(row)
        await self.session.flush()
        return row

    # ── Send (mint tokens + generate cover) ───────────────────────────

    async def send(
        self,
        transmittal_id: uuid.UUID,
        locale: str | None = None,
    ) -> FileTransmittal:
        """Flip status → sent, mint ack tokens, generate cover sheet.

        Idempotent: calling on an already-sent transmittal returns the
        existing row without re-minting tokens.
        """
        from app.core.storage import get_storage_backend

        transmittal = await self.get(transmittal_id)
        if transmittal.status != "draft":
            return transmittal

        # A revision superseded while the draft sat open must not go out.
        await revision_check.recheck_items(
            self.session, transmittal.project_id, transmittal.reason_code, list(transmittal.items)
        )

        now = datetime.now(UTC)
        transmittal.sent_at = now
        transmittal.status = "sent"

        # Mint single-use ack tokens for every recipient that doesn't
        # already have one.
        for r in transmittal.recipients:
            if not r.acknowledge_token:
                r.acknowledge_token = secrets.token_urlsafe(32)[:64]

        await self.session.flush()
        # Re-load with items + recipients to make the cover sheet.
        transmittal = await self.get(transmittal.id)

        # Generate cover sheet (PDF preferred, TXT fallback).
        # Laying out the PDF is pure CPU, so it runs in a worker thread on a plain
        # snapshot of the transmittal and the event loop keeps serving requests.
        pdf_bytes = await asyncio.to_thread(
            _build_cover_pdf, _cover_snapshot(transmittal), await self.cover_page_size(transmittal), locale
        )
        if pdf_bytes is not None:
            cover_bytes = pdf_bytes
            ext = "pdf"
        else:
            cover_bytes = _build_cover_text(transmittal, locale)
            ext = "txt"
        key = f"{_COVER_KEY_PREFIX}/{transmittal.project_id}/{transmittal.id}/cover.{ext}"
        try:
            await get_storage_backend().put(key, cover_bytes)
            transmittal.cover_sheet_path = key
        except Exception:  # noqa: BLE001 - never let storage crash the send
            logger.exception("Failed to persist transmittal cover sheet to storage")
            transmittal.cover_sheet_path = None
        await self.session.flush()
        # Refresh the scalar columns mutated above so the response builder
        # can read them synchronously (asyncpg cannot lazy-reload an expired
        # attribute outside the async greenlet). Relationships stay selectin.
        await self.session.refresh(
            transmittal,
            attribute_names=["updated_at", "cover_sheet_path", "sent_at", "status"],
        )
        return transmittal

    # ── Acknowledge (public) ──────────────────────────────────────────

    async def acknowledge_by_token(self, token: str) -> tuple[FileTransmittal, FileTransmittalRecipient]:
        """Mark the recipient identified by ``token`` as acknowledged."""
        if not token:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Invalid acknowledgement token",
            )
        stmt = select(FileTransmittalRecipient).where(FileTransmittalRecipient.acknowledge_token == token)
        recipient = (await self.session.execute(stmt)).scalar_one_or_none()
        if recipient is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Invalid acknowledgement token",
            )
        if recipient.acknowledged_at is None:
            recipient.acknowledged_at = datetime.now(UTC)
            await self.session.flush()
        # Promote the transmittal as a whole to acknowledged when every
        # recipient has acked.
        transmittal = await self.get(recipient.transmittal_id)
        if all(r.acknowledged_at is not None for r in transmittal.recipients):
            transmittal.status = "acknowledged"
            await self.session.flush()
        return transmittal, recipient

    # ── Cover read ────────────────────────────────────────────────────

    async def read_cover(self, transmittal_id: uuid.UUID, locale: str | None = None) -> tuple[bytes, str]:
        """Return ``(bytes, media_type)`` for the cover sheet, regenerating
        the bytes on the fly when storage is unavailable so the endpoint
        never 500s after a storage hiccup.
        """
        from app.core.storage import get_storage_backend

        transmittal = await self.get(transmittal_id)
        if transmittal.cover_sheet_path:
            try:
                data = await get_storage_backend().get(transmittal.cover_sheet_path)
                if transmittal.cover_sheet_path.endswith(".pdf"):
                    return data, "application/pdf"
                return data, "text/plain; charset=utf-8"
            except Exception:  # noqa: BLE001
                logger.exception(
                    "Storage read failed for transmittal %s; regenerating",
                    transmittal_id,
                )
        # Fall back to live regeneration.
        # Laying out the PDF is pure CPU, so it runs in a worker thread on a plain
        # snapshot of the transmittal and the event loop keeps serving requests.
        pdf = await asyncio.to_thread(
            _build_cover_pdf, _cover_snapshot(transmittal), await self.cover_page_size(transmittal), locale
        )
        if pdf is not None:
            return pdf, "application/pdf"
        return _build_cover_text(transmittal, locale), "text/plain; charset=utf-8"
