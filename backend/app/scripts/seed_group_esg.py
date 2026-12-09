# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Seed a fictional construction group: sites as projects with a year of energy data.

Usage: python -m app.scripts.seed_group_esg [--year 2025]

The repo only knows generic site names. A real company name and site labels come
from outside the repo: ``DEMO_COMPANY_NAME`` and/or ``DEMO_CONFIG_FILE`` (JSON with
``company_name`` and ``sites``: a list of names). Idempotent: a site that already
carries activities for the year is left untouched.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import uuid
from decimal import Decimal
from pathlib import Path
from typing import Any

from sqlalchemy import func, select

DEFAULT_COMPANY = "Konzern Südwest (Demo)"
DEFAULT_SITES = ["Standort Zentrale", "Standort Nord", "Standort Süd", "Standort West", "Standort Ost"]

# carrier -> (unit, monthly base amount, seasonal amplitude 0..1, winter peak)
_PROFILE: dict[str, tuple[str, int, float, bool]] = {
    "electricity": ("kWh", 38000, 0.15, True),
    "natural_gas": ("kWh", 21000, 0.80, True),
    "diesel": ("L", 7200, 0.30, False),
    "heating_oil": ("L", 900, 0.90, True),
}
_SITE_SCALE = (1.4, 1.0, 0.8, 0.7, 1.1)


def load_config(env: dict[str, str] | None = None) -> tuple[str, list[str]]:
    """Company name and site names, with real values only from env or an external file."""
    env = os.environ if env is None else env
    name, sites = DEFAULT_COMPANY, list(DEFAULT_SITES)
    path = env.get("DEMO_CONFIG_FILE", "")
    if path:
        data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
        name = str(data.get("company_name") or name)
        sites = [str(s) for s in data.get("sites") or sites]
    return env.get("DEMO_COMPANY_NAME") or name, sites


def build_readings(sites: list[str], year: int) -> list[dict[str, Any]]:
    """Deterministic monthly carrier readings for every site (no randomness, reruns match)."""
    out: list[dict[str, Any]] = []
    for i, site in enumerate(sites):
        scale = _SITE_SCALE[i % len(_SITE_SCALE)]
        for carrier, (unit, base, amp, winter) in _PROFILE.items():
            if carrier == "heating_oil" and i % 2 == 0:
                continue
            for month in range(1, 13):
                cold = abs(6.5 - month) / 5.5 if winter else 1 - abs(6.5 - month) / 5.5
                amount = base * scale * (1 + amp * (cold - 0.5)) * (0.97 + 0.01 * ((i + month) % 7))
                out.append(
                    {
                        "site": site,
                        "carrier": carrier,
                        "unit": unit,
                        "amount": Decimal(str(round(amount, 0))),
                        "period": f"{year}-{month:02d}",
                    }
                )
    return out


async def seed(session: Any, owner_id: Any, company: str, sites: list[str], year: int) -> dict[str, int]:
    from app.modules.carbon.lifecycle_service import CarbonLifecycleService
    from app.modules.carbon.models import CarbonCompanyActivity
    from app.modules.projects.models import Project

    svc = CarbonLifecycleService(session)
    stats = {"sites": 0, "activities": 0, "suggested": 0}
    ids: dict[str, uuid.UUID] = {}
    for name in sites:
        proj = (await session.execute(select(Project).where(Project.name == name).limit(1))).scalar_one_or_none()
        if proj is None:
            proj = Project(
                id=uuid.uuid4(),
                name=name,
                description="Betriebshof / Niederlassung (Standort) für die Energie- und CO2-Bilanz.",
                region="DACH",
                classification_standard="din276",
                currency="EUR",
                locale="de",
                status="active",
                owner_id=owner_id,
                metadata_={"kind": "site", "company": company},
            )
            session.add(proj)
            await session.flush()
            stats["sites"] += 1
        ids[name] = proj.id
    seeded: set[uuid.UUID] = set()
    for pid in ids.values():
        have = (
            await session.execute(
                select(func.count())
                .select_from(CarbonCompanyActivity)
                .where(CarbonCompanyActivity.project_id == pid, CarbonCompanyActivity.reporting_year == year)
            )
        ).scalar_one()
        if have:
            seeded.add(pid)
    for reading in build_readings(sites, year):
        pid = ids[reading["site"]]
        if pid in seeded:
            continue
        row = await svc.suggest_from_invoice(
            {
                "project_id": pid,
                "carrier": reading["carrier"],
                "unit": reading["unit"],
                "amount": reading["amount"],
                "period": reading["period"],
                "document_ref": f"DEMO-{reading['carrier'][:3].upper()}-{reading['period']}",
            },
            str(owner_id),
        )
        await svc.confirm_activity(row.id, {}, str(owner_id), True)
        stats["activities"] += 1
    # Two readings stay open so the confirm flow has something to show.
    first = ids[sites[0]]
    for text in (
        ()
        if first in seeded
        else (
            f"Stromrechnung Nr. SR-{year}-0412\nAbrechnungszeitraum 12/{year}\nVerbrauch 41.870 kWh",
            f"Tankbeleg Diesel {year}-12 Menge 6.340 Liter",
        )
    ):
        await svc.suggest_from_invoice({"project_id": first, "text": text, "reporting_year": year}, str(owner_id))
        stats["suggested"] += 1
    return stats


async def main(year: int) -> None:
    from app.core.demo_projects import find_showcase_owner
    from app.database import async_session_factory

    company, sites = load_config()
    async with async_session_factory() as session:
        owner = await find_showcase_owner(session)
        if owner is None:
            raise SystemExit("No active user to own the sites; register one first")
        stats = await seed(session, owner.id, company, sites, year)
        await session.commit()
    print(f"{company}: {stats}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--year", type=int, default=2025)
    asyncio.run(main(ap.parse_args().year))
