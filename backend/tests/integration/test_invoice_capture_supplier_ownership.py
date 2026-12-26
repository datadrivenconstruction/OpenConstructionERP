# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The supplier of a captured invoice comes from the contacts the user may open."""

from __future__ import annotations

import uuid

import pytest
from fastapi import HTTPException

from app.modules.contacts.models import Contact
from app.modules.finance import router as _finance_router  # noqa: F401  (import order: router first)
from app.modules.finance.invoice_capture_models import CapturedInvoice
from app.modules.finance.invoice_capture_service import InvoiceCaptureService
from app.modules.projects.models import Project
from app.modules.users.models import User
from tests._pg import transactional_session


@pytest.mark.asyncio
async def test_a_contact_of_someone_else_reads_as_missing() -> None:
    async with transactional_session() as session:
        users = [
            User(email=f"{n}-{uuid.uuid4().hex[:6]}@example.com", hashed_password="x", role="editor") for n in "ab"
        ]
        session.add_all(users)
        await session.flush()
        me, other = (str(u.id) for u in users)
        project = Project(name="Site", owner_id=users[0].id)
        mine = Contact(contact_type="supplier", company_name="Own GmbH", tenant_id=me, created_by=me)
        foreign = Contact(contact_type="supplier", company_name="Secret AG", tenant_id=other, created_by=other)
        session.add_all([project, mine, foreign])
        await session.flush()
        row = CapturedInvoice(project_id=project.id, direction="payable", status="captured", line_items=[])
        session.add(row)
        await session.flush()
        svc = InvoiceCaptureService(session)

        answers = []
        for contact_id in (str(foreign.id), str(uuid.uuid4()), "nonsense"):
            with pytest.raises(HTTPException) as err:
                await svc._set_supplier_contact(row, contact_id, {}, me)
            answers.append((err.value.status_code, err.value.detail))
        assert answers[0] == answers[1] == answers[2] and answers[0][0] == 422
        assert not row.supplier_name and not row.supplier_contact_id

        await svc._set_supplier_contact(row, str(mine.id), {}, me)
        assert row.supplier_name == "Own GmbH" and row.supplier_contact_id == str(mine.id)
