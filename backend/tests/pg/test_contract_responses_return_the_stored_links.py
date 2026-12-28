# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Contract responses return the cost line and template a row holds.

The serializers name every column by hand, and a column left out answers with
the schema's default: a linked schedule line then reads as unlinked.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
import pytest_asyncio

from app.modules.boq.models import BOQ, Position
from app.modules.contracts import router
from app.modules.contracts.models import Contract, ContractLine
from app.modules.contracts.schemas import ContractLineBulkCreate, ContractLineCreate, ContractLineUpdate
from app.modules.contracts.validators import register_contracts_validation_rules
from app.modules.costmodel.inheritance_service import set_vector
from app.modules.costmodel.models import CostLine
from app.modules.projects.models import Project
from app.modules.users.models import User
from tests._pg import transactional_session

pytestmark = pytest.mark.asyncio

D = Decimal
OWNER_ID = uuid.uuid4()
USER = str(OWNER_ID)


@pytest_asyncio.fixture
async def ctx():
    register_contracts_validation_rules()
    async with transactional_session() as session:
        session.add(User(id=OWNER_ID, email=f"links-{uuid.uuid4().hex[:8]}@test.io", hashed_password="x"))
        await session.flush()
        project = Project(id=uuid.uuid4(), name="Links", owner_id=OWNER_ID, currency="EUR", fx_rates=[])
        session.add(project)
        await session.flush()
        walls = CostLine(project_id=project.id, code="331", description="Walls", currency="EUR")
        roofs = CostLine(project_id=project.id, code="361", description="Roofs", currency="EUR")
        boq = BOQ(project_id=project.id, name="Bill")
        session.add_all([walls, roofs, boq])
        await session.flush()
        wall = Position(
            boq_id=boq.id,
            ordinal="01.001",
            description="Wall",
            unit="m3",
            quantity="4",
            unit_rate="100",
            total="400",
            cost_line_id=walls.id,
        )
        inner = Position(
            boq_id=boq.id,
            ordinal="01.002",
            description="Inner wall",
            unit="m3",
            quantity="4",
            unit_rate="100",
            total="400",
            cost_line_id=walls.id,
        )
        contract = Contract(
            code=f"C-{uuid.uuid4().hex[:6]}",
            title="Main",
            project_id=project.id,
            contract_type="unit_price",
            counterparty_type="client",
            currency="EUR",
            total_value=D("0"),
            status="draft",
            terms={},
        )
        session.add_all([wall, inner, contract])
        await session.flush()
        yield session, project, contract, wall, inner, walls, roofs


def _line(contract, code: str, **meta) -> ContractLineCreate:
    return ContractLineCreate(
        contract_id=contract.id, code=code, quantity=D("4"), unit="m3", unit_rate=D("100"), metadata=meta
    )


async def test_every_line_response_names_the_stored_cost_line(ctx) -> None:
    session, project, contract, wall, inner, walls, roofs = ctx
    linked = await router.create_contract_line(
        contract.id, _line(contract, "A", boq_position_id=str(wall.id)), session, USER, None
    )
    assert linked.cost_line_id == walls.id
    assert linked.metadata["cost_line_source"] == "position"

    bulk = await router.bulk_create_contract_lines(
        contract.id,
        ContractLineBulkCreate(lines=[_line(contract, "B", boq_position_id=str(inner.id)), _line(contract, "C")]),
        session,
        USER,
        None,
    )
    assert {r.code: r.cost_line_id for r in bulk} == {"B": walls.id, "C": None}

    changed = await router.update_contract_line(
        linked.id, ContractLineUpdate(description="Outer walls"), session, USER, None
    )
    assert (changed.description, changed.cost_line_id) == ("Outer walls", walls.id)

    await set_vector(
        session,
        project.id,
        kind="contract_line",
        target_id=linked.id,
        mode="set",
        cost_line_id=roofs.id,
        reason="Costed on the roof account",
        user_id=USER,
    )
    listed = {r.code: r for r in await router.list_contract_lines(contract.id, session, USER, None)}
    assert listed["A"].cost_line_id == roofs.id
    assert listed["A"].metadata["cost_line_override"]
    assert listed["B"].cost_line_id == walls.id
    assert listed["C"].cost_line_id is None
    for row in listed.values():
        assert row.cost_line_id == (await session.get(ContractLine, row.id)).cost_line_id


async def test_no_contract_serializer_leaves_a_stored_field_to_its_default(ctx) -> None:
    session, _project, contract, _wall, _inner, walls, _roofs = ctx
    contract.cost_line_id = walls.id
    contract.pay_when_paid = True
    contract.template_code = "own-form"
    contract.template_version = 3
    contract.tax_components = [{"name": "VAT", "rate": "19"}]
    line = ContractLine(contract_id=contract.id, code="Z", description="Z", total_value=D("1"))
    session.add(line)
    await session.flush()
    await session.refresh(contract)

    header = router._contract_to_response(contract)
    assert (header.cost_line_id, header.pay_when_paid) == (walls.id, True)
    assert (header.template_code, header.template_version) == ("own-form", 3)
    assert header.tax_components == contract.tax_components
    for response in (header, router._line_to_response(line)):
        assert set(type(response).model_fields) == response.model_fields_set
