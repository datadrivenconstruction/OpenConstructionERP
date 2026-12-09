# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The group ESG seed: generic names in the repo, real ones only from outside; idempotent."""

from __future__ import annotations

import json
import uuid
from pathlib import Path

import pytest
import pytest_asyncio

from app.modules.carbon.lifecycle_service import CarbonLifecycleService
from app.scripts import seed_group_esg as sg
from tests._pg import transactional_session


def test_defaults_are_generic_and_config_comes_from_outside(tmp_path: Path) -> None:
    assert sg.load_config({}) == (sg.DEFAULT_COMPANY, sg.DEFAULT_SITES)
    cfg = tmp_path / "c.json"
    cfg.write_text(json.dumps({"company_name": "Acme Bau", "sites": ["A", "B"]}), encoding="utf-8")
    assert sg.load_config({"DEMO_CONFIG_FILE": str(cfg)}) == ("Acme Bau", ["A", "B"])
    assert sg.load_config({"DEMO_CONFIG_FILE": str(cfg), "DEMO_COMPANY_NAME": "X"})[0] == "X"


def test_readings_are_deterministic_and_cover_every_month() -> None:
    a, b = sg.build_readings(sg.DEFAULT_SITES, 2025), sg.build_readings(sg.DEFAULT_SITES, 2025)
    assert a == b
    assert {r["period"] for r in a} == {f"2025-{m:02d}" for m in range(1, 13)}
    assert {r["carrier"] for r in a} == set(sg._PROFILE)
    assert all(r["amount"] > 0 for r in a)


@pytest_asyncio.fixture
async def session():
    async with transactional_session() as s:
        yield s


@pytest.mark.asyncio
async def test_seed_builds_balance_leaves_two_open_and_is_idempotent(session) -> None:
    from app.modules.users.models import User

    user = User(
        id=uuid.uuid4(), email=f"u-{uuid.uuid4().hex[:8]}@test.local", hashed_password="x", full_name="T", role="admin"
    )
    session.add(user)
    await session.flush()
    sites = [f"Seed Site {uuid.uuid4().hex[:6]}" for _ in range(2)]
    first = await sg.seed(session, user.id, "Demo", sites, 2031)
    assert (
        first["sites"] == 2 and first["activities"] == len(sg.build_readings(sites, 2031)) and first["suggested"] == 2
    )
    bal = await CarbonLifecycleService(session).energy_balance(2031, str(user.id), True)
    assert [s["site_name"] for s in bal["sites"]] == sorted(sites, key=str.lower) and bal["pending_confirmation"] == 2
    again = await sg.seed(session, user.id, "Demo", sites, 2031)
    assert again["sites"] == 0 and again["activities"] == 0 and again["suggested"] == 0

    rep = await CarbonLifecycleService(session).branch_report(2031, str(user.id), True)
    assert [b["name"] for b in rep["branches"]] == sorted(sites, key=str.lower)
    assert all(1 <= len(b["projects"]) <= 2 for b in rep["branches"]) or len(sites) < 2
    assert first["projects"] >= 2 and all(
        float(p["embodied_co2e_kg"]) > 0 for b in rep["branches"] for p in b["projects"]
    )

    # One basis: E1 scope 3 project materials == branch-report projects embodied total (A1-A5).
    from decimal import Decimal

    svc = CarbonLifecycleService(session)
    rows, _ = await svc.collect_rows(2031, None, str(user.id), True)
    e1 = sum(
        (Decimal(str(r["co2e_kg"])) for r in rows if r["source"] == "oe_carbon_embodied_entry"), Decimal("0")
    )
    branch = sum(
        (Decimal(p["embodied_co2e_kg"]) for b in rep["branches"] for p in b["projects"]), Decimal("0")
    )
    assert e1 == branch > 0
    assert rep["embodied_basis"] == "A1-A5"
