# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Native in-app signing on a contract: the named user signs, the paper locks.

Each test is one rule a signature is worthless without: only the named user can
sign, a signature on an older version of the paper does not count, a fully
signed paper cannot be edited, and the certificate says what was signed.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.core.audit import AuditEntry
from app.modules.contracts.models import ContractParty
from app.modules.contracts.schemas import ContractCreate, ContractUpdate
from app.modules.contracts.service import ContractsService
from app.modules.contracts.signing_bridge import register_signing_hash_resolver
from app.modules.contracts.validators import register_contracts_validation_rules
from app.modules.projects.models import Project
from app.modules.signing.schemas import NativeSignRequest
from app.modules.signing.service import SigningService
from app.modules.users.models import User


@pytest.fixture(autouse=True)
def _registered() -> None:
    register_contracts_validation_rules()
    register_signing_hash_resolver()


async def _user(session, name: str) -> str:
    u = User(email=f"{uuid.uuid4().hex[:8]}@example.test", hashed_password="x", full_name=name)
    session.add(u)
    await session.flush()
    return str(u.id)


async def _setup(session):
    owner = await _user(session, "Owner")
    emp = await _user(session, "Erika Employer")
    con = await _user(session, "Carl Contractor")
    project = Project(name="Native signing", owner_id=uuid.UUID(owner))
    session.add(project)
    await session.flush()
    service = ContractsService(session)
    contract = await service.create_contract(
        ContractCreate(
            code=f"C-{uuid.uuid4().hex[:8]}",
            title="Native signing",
            contract_type="lump_sum",
            project_id=project.id,
            total_value=Decimal("1000.00"),
            currency="EUR",
        ),
        owner,
    )
    await session.flush()
    session.add_all(
        [
            ContractParty(
                contract_id=contract.id,
                party_role="employer",
                party_type="external",
                display_name="Northlake Estates",
                is_primary=True,
            ),
            ContractParty(
                contract_id=contract.id,
                party_role="contractor",
                party_type="external",
                display_name="Bramwell Civil Works",
            ),
        ]
    )
    await session.flush()
    row = await service.open_signing_session(
        contract.id,
        actor_id=owner,
        signatories=[
            {"name": "Northlake Estates", "role": "employer", "required": True, "user_id": emp},
            {"name": "Bramwell Civil Works", "role": "contractor", "required": True, "user_id": con},
        ],
    )
    await session.flush()
    return service, SigningService(session), contract, row, emp, con


def _req(name="Erika Employer", consent=True, **kw) -> NativeSignRequest:
    return NativeSignRequest(typed_name=name, consent=consent, **kw)


@pytest.mark.asyncio
async def test_only_the_named_user_can_sign_and_only_with_consent(pg_session) -> None:
    _, signing, _, row, emp, con = await _setup(pg_session)
    stranger = await _user(pg_session, "Mallory")
    with pytest.raises(HTTPException) as e:
        await signing.sign_native(row.id, _req(), user_id=stranger)
    assert e.value.status_code == 403
    with pytest.raises(HTTPException) as e:
        await signing.sign_native(row.id, _req(consent=False), user_id=emp)
    assert e.value.status_code == 422

    await signing.sign_native(row.id, _req(), user_id=emp, ip="203.0.113.7", user_agent="UA/1")
    (sig,) = await signing.list_signatures(row.id)
    assert (sig.method, sig.signer_user_id, sig.typed_name, sig.consent_given) == (
        "native",
        emp,
        "Erika Employer",
        True,
    )
    assert (sig.signer_ip, sig.signer_user_agent) == ("203.0.113.7", "UA/1")
    assert sig.content_hash == row.document_content_hash
    with pytest.raises(HTTPException) as e:
        await signing.sign_native(row.id, _req(), user_id=emp)
    assert e.value.status_code == 409


@pytest.mark.asyncio
async def test_a_signature_on_an_older_version_does_not_complete_the_session(pg_session) -> None:
    service, signing, contract, row, emp, con = await _setup(pg_session)
    await signing.sign_native(row.id, _req(), user_id=emp)
    await service.update_contract(contract.id, ContractUpdate(title="Revised scope"))
    await pg_session.refresh(row)
    assert row.status == "awaiting_signatures"  # the employer's signature went stale
    after = await signing.sign_native(row.id, _req("Carl Contractor"), user_id=con)
    assert after.status == "partially_signed"
    # re-signing the new version completes it and supersedes the stale row
    done = await signing.sign_native(row.id, _req(), user_id=emp)
    assert done.status == "fully_signed"
    statuses = sorted(s.status for s in await signing.list_signatures(row.id))
    assert statuses == ["signed", "signed", "superseded"]


@pytest.mark.asyncio
async def test_signing_takes_the_hash_of_the_paper_as_it_is_now(pg_session) -> None:
    _, signing, contract, row, emp, _ = await _setup(pg_session)
    real = row.document_content_hash
    row.document_content_hash = "0" * 64  # a refresh that never ran
    await pg_session.flush()
    await signing.sign_native(row.id, _req(), user_id=emp)
    (sig,) = await signing.list_signatures(row.id)
    assert sig.content_hash == real
    with pytest.raises(HTTPException) as e:
        await signing.sign_native(row.id, _req("Carl Contractor", content_hash="f" * 64), user_id=emp)
    assert e.value.status_code in (403, 409)


@pytest.mark.asyncio
async def test_a_fully_signed_contract_is_locked_and_certified(pg_session) -> None:
    service, signing, contract, row, emp, con = await _setup(pg_session)
    await signing.sign_native(row.id, _req(), user_id=emp)
    done = await signing.sign_native(row.id, _req("Carl Contractor"), user_id=con)
    assert done.status == "fully_signed"

    with pytest.raises(HTTPException) as e:
        await service.update_contract(contract.id, ContractUpdate(title="Sneaky edit"))
    assert e.value.status_code == 409
    with pytest.raises(HTTPException) as e:
        await service.create_party(
            type(
                "D",
                (),
                {
                    "contract_id": contract.id,
                    "model_dump": lambda s, **k: {
                        "contract_id": contract.id,
                        "party_role": "contractor",
                        "party_type": "external",
                        "display_name": "Other Ltd",
                    },
                },
            )()
        )
    assert e.value.status_code == 409

    cert = await signing.certificate(row.id)
    assert cert["locked"] is True and cert["document_content_hash"] == row.document_content_hash
    assert [s["typed_name"] for s in cert["signatures"]] == ["Erika Employer", "Carl Contractor"]
    assert all(s["valid"] and s["signer_ip"] is None for s in cert["signatures"])

    actions = (
        (await pg_session.execute(select(AuditEntry.action).where(AuditEntry.entity_id == str(row.id)))).scalars().all()
    )
    assert sorted(actions) == ["lock", "sign", "sign"]


@pytest.mark.asyncio
async def test_a_party_change_before_signing_invalidates_and_is_audited(pg_session) -> None:
    service, signing, contract, row, emp, _ = await _setup(pg_session)
    await signing.sign_native(row.id, _req(), user_id=emp)
    pg_session.add(
        ContractParty(
            contract_id=contract.id, party_role="subcontractor", party_type="external", display_name="Added Sub"
        )
    )
    await pg_session.flush()
    await service.refresh_signing_content_hash(contract.id)
    await pg_session.refresh(row)
    assert row.status == "awaiting_signatures"
    actions = (
        (await pg_session.execute(select(AuditEntry.action).where(AuditEntry.entity_id == str(row.id)))).scalars().all()
    )
    assert "invalidate" in actions
