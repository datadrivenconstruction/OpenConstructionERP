"""Splitting a client contract into a subcontract: what it copies and what it refuses."""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
import pytest_asyncio
from fastapi import HTTPException

from app.modules.contracts.models import Contract, ContractLine
from app.modules.contracts.service import ContractsService
from app.modules.projects.models import Project
from app.modules.users.models import User
from tests._pg import transactional_session

OWNER_ID = uuid.uuid4()


@pytest_asyncio.fixture
async def session():
    async with transactional_session() as s:
        s.add(User(id=OWNER_ID, email="owner@test.io", hashed_password="x", full_name="Owner"))
        await s.flush()
        yield s


async def _client_contract(s, *, status: str = "active", counterparty_type: str = "client"):
    project = Project(id=uuid.uuid4(), name="P", owner_id=OWNER_ID, currency="USD", status="active", metadata_={})
    s.add(project)
    await s.flush()
    contract = Contract(
        id=uuid.uuid4(),
        code=f"C-{uuid.uuid4().hex[:8]}",
        title="Main works",
        project_id=project.id,
        currency="USD",
        total_value=Decimal("1000"),
        status=status,
        counterparty_type=counterparty_type,
    )
    s.add(contract)
    await s.flush()
    lines = []
    for i, value in enumerate(("600", "400")):
        line = ContractLine(
            id=uuid.uuid4(), contract_id=contract.id, code=f"L{i}", description=f"Line {i}", total_value=Decimal(value)
        )
        s.add(line)
        lines.append(line)
    await s.flush()
    return contract, lines


async def _refusal(coro) -> dict:
    with pytest.raises(HTTPException) as exc:
        await coro
    return exc.value.detail


@pytest.mark.asyncio
async def test_split_makes_a_linked_draft_subcontract_and_leaves_the_client_contract(session) -> None:
    contract, lines = await _client_contract(session)
    counterparty = uuid.uuid4()

    sub = await ContractsService(session).split_subcontract(
        contract.id, "SUB-1", [lines[0].id], counterparty_id=counterparty
    )

    assert sub.counterparty_type == "subcontractor"
    assert sub.counterparty_id == counterparty
    assert sub.parent_contract_id == contract.id
    assert sub.status == "draft"
    assert sub.currency == "USD"
    assert Decimal(str(sub.total_value)) == Decimal("600")
    copied = await ContractsService(session).line_repo.list_for_contract(sub.id)
    assert [ln.code for ln in copied] == ["L0"]
    assert Decimal(str(contract.total_value)) == Decimal("1000")
    assert contract.counterparty_type == "client"


@pytest.mark.asyncio
async def test_split_refusals_carry_codes(session) -> None:
    contract, lines = await _client_contract(session)
    svc = ContractsService(session)
    other, other_lines = await _client_contract(session)

    assert (await _refusal(svc.split_subcontract(contract.id, "SUB-X", [other_lines[0].id])))["error"] == (
        "split_line_not_on_contract"
    )
    sub = await svc.split_subcontract(contract.id, "SUB-2", [lines[0].id])
    assert (await _refusal(svc.split_subcontract(contract.id, "SUB-2", [lines[1].id])))[
        "error"
    ] == "contract_code_in_use"
    assert (await _refusal(svc.split_subcontract(sub.id, "SUB-3", [lines[0].id])))["error"] == "split_source_not_client"

    done, done_lines = await _client_contract(session, status="completed")
    assert (await _refusal(svc.split_subcontract(done.id, "SUB-4", [done_lines[0].id])))[
        "error"
    ] == "split_source_closed"


def test_splitting_is_a_manager_permission() -> None:
    from app.core.permissions import Role, permission_registry
    from app.modules.contracts.permissions import register_contracts_permissions

    register_contracts_permissions()
    assert permission_registry.get_min_role("contracts.split") == Role.MANAGER
