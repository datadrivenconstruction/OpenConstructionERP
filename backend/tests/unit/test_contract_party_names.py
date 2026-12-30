"""Contract parties: names as the register writes them, read in one query per directory."""

import uuid
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.modules.contracts.service import ContractsService, compute_milestone_value


class _Session:
    def __init__(self, rows: list) -> None:
        self.rows = rows
        self.queries = 0

    async def execute(self, _stmt: object) -> object:
        self.queries += 1
        return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: self.rows))


def test_contact_name_is_stripped_like_the_register() -> None:
    contact = SimpleNamespace(company_name="  ", legal_name=None, first_name=" Ada ", last_name="Ray ")

    assert ContractsService._contact_display_name(contact) == "Ada Ray"


@pytest.mark.asyncio
async def test_party_names_take_one_query_for_all_contacts() -> None:
    contacts = [
        SimpleNamespace(id=uuid.uuid4(), company_name=name, legal_name=None, first_name=None, last_name=None)
        for name in ("One", "Two")
    ]
    service = ContractsService.__new__(ContractsService)
    service.session = _Session(contacts)  # type: ignore[assignment]
    parties = [SimpleNamespace(party_type="contact", party_id=c.id) for c in contacts]

    async def listed(_contract_id: uuid.UUID) -> list:
        return parties

    service.party_repo = SimpleNamespace(list_for_contract=listed)

    pairs = await service.list_parties_with_names(uuid.uuid4())

    assert [name for _party, name in pairs] == ["One", "Two"]
    assert service.session.queries == 1


def test_a_zero_milestone_has_four_places() -> None:
    assert str(compute_milestone_value(Decimal("0"), None, Decimal("100"))) == "0.0000"


def test_a_milestone_with_no_amount_has_four_places() -> None:
    assert str(compute_milestone_value(None, None, Decimal("100"))) == "0.0000"
