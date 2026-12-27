# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Every pack, end to end on a fresh database: install, project, bill, documents.

For each pack: install it (no demos), create a project with nothing but a name
so every basic comes from the pack, price one position with the regional tax
template, then print the bill as PDF and Excel in the pack's locale. No app
logger may warn or fail along the way.

``OE_PACK_SMOKE=1`` runs every pack (nightly, sharded by ``OE_PACK_SHARD``);
without it a fixed subset runs on every PR so the check never leaves the PR lane:
euro, dollar/imperial, zero-decimal yen and CFA franc, rouble.
"""

from __future__ import annotations

import logging
import os
import uuid
from decimal import Decimal

import pytest

from tests.pg.test_every_pack_installs import (  # noqa: F401 - fixtures are used by name
    ALL_PACK_DIRS,
    _load_manifest,
    _shard,
    _stream_install,
    fresh_db,
    pack_template_url,
)

_PR_SUBSET = ["germany-de", "us-texas", "japan-jp", "senegal-sn", "russia-gesn"]
_FULL = os.environ.get("OE_PACK_SMOKE", "") == "1"
SMOKE_PACKS = _shard(ALL_PACK_DIRS) if _FULL else [p for p in _PR_SUBSET if p in ALL_PACK_DIRS]


def _problems(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [
        f"{r.levelname} {r.name}: {r.getMessage()[:200]}"
        for r in caplog.records
        if r.levelno >= logging.WARNING and r.name.startswith("app")
    ]


def test_the_pr_subset_names_shipped_packs() -> None:
    assert set(_PR_SUBSET) <= set(ALL_PACK_DIRS)


@pytest.mark.asyncio
@pytest.mark.timeout(900)
@pytest.mark.parametrize("pack_dir", SMOKE_PACKS)
async def test_a_pack_carries_a_project_from_install_to_printed_bill(
    pack_dir: str, fresh_db, caplog, monkeypatch
) -> None:
    from app.config import Settings
    from app.core.events import event_bus
    from app.core.partner_pack.discovery import get_active_pack
    from app.modules.boq.models import BOQ
    from app.modules.boq.pdf_export import generate_boq_pdf
    from app.modules.boq.router import _build_excel_export
    from app.modules.boq.schemas import PositionCreate
    from app.modules.boq.service import BOQService
    from app.modules.projects.schemas import ProjectCreate
    from app.modules.projects.service import ProjectService
    from app.modules.users.models import User

    m = _load_manifest(pack_dir)
    caplog.set_level(logging.WARNING)
    done = await _stream_install(m.slug, demo_count=0)
    assert done.get("ok", True), f"{m.slug}: install not ok: {done}"
    caplog.clear()  # install has its own matrix; from here on the pack must run clean
    assert get_active_pack() is not None and get_active_pack().slug == m.slug

    country = (m.metadata or {}).get("country")
    is_country = str(getattr(m.pack_type, "value", m.pack_type)) == "country"
    monkeypatch.setattr(event_bus, "publish_detached", lambda *a, **k: None)

    async with fresh_db() as s:
        owner = User(email=f"smoke-{uuid.uuid4().hex[:8]}@example.test", hashed_password="x", full_name="Smoke")
        s.add(owner)
        await s.flush()
        project = await ProjectService(s, Settings(_env_file=None)).create_project(
            ProjectCreate(name=f"Smoke {m.slug}"), owner.id
        )
        assert project.currency == m.default_currency, f"{m.slug}: project currency {project.currency!r}"
        assert project.locale == m.default_locale, f"{m.slug}: project locale {project.locale!r}"
        if is_country and country and country != "XX":
            assert project.country_code == country, f"{m.slug}: project country {project.country_code!r}"

        boq = BOQ(project_id=project.id, name="Smoke bill")
        s.add(boq)
        await s.flush()
        svc = BOQService(s)
        await svc.add_position(
            PositionCreate(
                boq_id=boq.id, ordinal="1.1", description="Concrete C30/37", unit="m3", quantity=12, unit_rate="155.5"
            )
        )
        await svc.apply_default_markups(boq.id)
        breakdown = await svc.get_cost_breakdown(boq.id)
        assert breakdown.direct_cost == Decimal("12") * Decimal("155.5")
        if is_country and country not in (None, "XX"):
            assert breakdown.grand_total > breakdown.direct_cost, f"{m.slug}: no tax/markup on the bill"

        data = await svc.get_boq_structured_for_export(boq.id, None)
        pdf = generate_boq_pdf(
            boq_data=data,
            project_name=project.name,
            currency=project.currency,
            measurement_system=(m.metadata or {}).get("measurement_system") or "metric",
            country_code=project.country_code or "",
            locale=project.locale,
        )
        assert pdf.startswith(b"%PDF"), f"{m.slug}: PDF did not render"
        xlsx = await _build_excel_export(s, svc, boq.id, None, user_id=project.owner_id)
        assert xlsx.content[:2] == b"PK", f"{m.slug}: Excel did not render"
        await s.rollback()

    assert not _problems(caplog), f"{m.slug}: {_problems(caplog)}"
