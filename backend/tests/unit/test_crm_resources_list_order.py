"""Paged and per-record lists end their order with a unique key."""

import uuid

import pytest

from app.modules.changeorders.repository import ChangeOrderRepository
from app.modules.crm.repository import AccountRepository, ActivityRepository, OpportunityRepository
from app.modules.resources.repository import CertificationRepository, ResourceLinkRepository
from tests.unit.sql_capture import CaptureSession


@pytest.mark.parametrize(
    ("repository", "method", "args", "last"),
    [
        (AccountRepository, "list_all", (), "oe_crm_account.id"),
        (OpportunityRepository, "list_all", (), "oe_crm_opportunity.id DESC"),
        (ActivityRepository, "list_all", (), "oe_crm_activity.id DESC"),
        (CertificationRepository, "list_for_resource", (uuid.uuid4(),), "oe_resources_certification.id"),
        (ResourceLinkRepository, "list_for_resource", (uuid.uuid4(),), "oe_resources_resource_link.id"),
        (ChangeOrderRepository, "list_for_project", (uuid.uuid4(),), "oe_changeorders_order.id DESC"),
    ],
)
@pytest.mark.asyncio
async def test_list_order_ends_with_the_id(repository: type, method: str, args: tuple, last: str) -> None:
    session = CaptureSession()

    await getattr(repository(session), method)(*args)

    assert session.order_of_last().endswith(last)
