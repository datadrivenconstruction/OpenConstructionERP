"""Every import draft can be paged to."""

import pytest

from app.modules.norms_registry.service import NormsRegistryService
from tests.unit.sql_capture import CaptureSession


@pytest.mark.asyncio
async def test_the_page_is_cut_in_sql_and_the_total_counted() -> None:
    session = CaptureSession()

    rows, total = await NormsRegistryService(session).list_drafts(offset=400, limit=10)  # type: ignore[arg-type]

    assert (rows, total) == ([], 0)
    assert "count(" in str(session.statements[0])
    assert session.order_of_last().endswith("oe_norms_registry_import_draft.id")
