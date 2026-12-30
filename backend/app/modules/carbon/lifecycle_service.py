# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Life-cycle​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠ stages, carbon budget, checks and company E1 reporting.

Extends ``CarbonService`` with A4 transport, A5 site energy and waste, EPD file
import (ILCD+EPD XML and CSV) attached to supplier catalogue products, project
hotspots, budget, material swap, bid carbon, the carbon checks behind the
validation rules, and company-level ESRS E1 aggregation with an audit trail.
"""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import extract, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.events import event_bus
from app.core.i18n import get_locale
from app.core.validation.messages import translate
from app.modules.carbon import csrd, lifecycle, site_energy
from app.modules.carbon.models import (
    CarbonCompanyActivity,
    CarbonCompanyReport,
    CarbonInventory,
    CarbonTarget,
    EmbodiedCarbonEntry,
    EPDRecord,
    MaterialCarbonFactor,
    Scope1Entry,
    Scope2Entry,
    Scope3Entry,
)
from app.modules.carbon.service import (
    CarbonService,
    UnitMismatchError,
    compute_embodied_entry_carbon,
    lookup_grid_factor_default,
)

BUDGET_TARGET_TYPE = "budget"
EMBODIED_STAGES = ("a1a3", "a4", "a5")
EMBODIED_BASIS = "A1-A5"


def _bad(detail: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=detail)


class CarbonLifecycleService:
    """Life-cycle and company reporting operations on top of ``CarbonService``."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.base = CarbonService(session)

    # ── EPD import ───────────────────────────────────────────────────────

    async def import_epd_file(
        self,
        payload: bytes,
        filename: str,
        *,
        material_class: str = "other",
        supplier_catalog_item_id: uuid.UUID | None = None,
    ) -> dict[str, Any]:
        """Import ILCD+EPD XML (one dataset) or a CSV of EPDs; upsert by epd_id."""
        name = (filename or "").lower()
        head = payload.lstrip(b"\xef\xbb\xbf").lstrip()[:1]
        errors: list[str] = []
        if name.endswith(".xml") or head == b"<":
            try:
                rows = [lifecycle.parse_ilcd_epd_xml(payload)]
            except ValueError as exc:
                raise _bad(f"epd_parse_failed: {exc}") from None
            fmt = "ilcd_xml"
        elif name.endswith(".csv"):
            try:
                text = payload.decode("utf-8-sig")
            except UnicodeDecodeError:
                raise _bad("epd_parse_failed: CSV must be UTF-8") from None
            rows, errors = lifecycle.parse_epd_csv(text)
            fmt = "csv"
        else:
            raise HTTPException(status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, detail="expected .xml or .csv")

        created: list[EPDRecord] = []
        for row in rows:
            existing = (
                await self.session.execute(select(EPDRecord).where(EPDRecord.epd_id == row["epd_id"]))
            ).scalar_one_or_none()
            rec = existing or EPDRecord(epd_id=row["epd_id"], source="custom")
            rec.product_name = row.get("product_name") or row["epd_id"]
            rec.material_class = row.get("material_class") or material_class
            rec.manufacturer = row.get("manufacturer")
            rec.region = row.get("region") or rec.region or ""
            rec.declared_unit = row.get("declared_unit") or "kg"
            for key in ("gwp_a1a3", "gwp_a4", "gwp_a5", "gwp_b_total", "gwp_c_total", "gwp_d_credits"):
                if key in row:
                    setattr(rec, key, row[key] if row[key] is not None or key != "gwp_a1a3" else Decimal("0"))
            vu = row.get("validity_until")
            rec.validity_until = date.fromisoformat(vu) if isinstance(vu, str) and vu else None
            rec.epd_format = fmt
            if supplier_catalog_item_id is not None:
                rec.supplier_catalog_item_id = supplier_catalog_item_id
            meta = dict(rec.metadata_ or {})
            if row.get("reference_year"):
                meta["reference_year"] = row["reference_year"]
            rec.metadata_ = meta
            if existing is None:
                self.session.add(rec)
            created.append(rec)
        await self.session.flush()
        event_bus.publish_detached(
            "carbon.epd.imported",
            {"count": len(created), "format": fmt, "epd_ids": [r.epd_id for r in created]},
            source_module="carbon",
        )
        return {"format": fmt, "imported": [str(r.id) for r in created], "errors": errors}

    async def epds_for_catalog_item(self, item_id: uuid.UUID) -> list[EPDRecord]:
        stmt = select(EPDRecord).where(EPDRecord.supplier_catalog_item_id == item_id)
        return list((await self.session.execute(stmt)).scalars())

    # ── Stage lines ──────────────────────────────────────────────────────

    async def _add_entry(
        self,
        inventory_id: uuid.UUID,
        *,
        stage: str,
        description: str,
        quantity: Decimal,
        unit: str,
        factor_value: Decimal,
        carbon_kg: Decimal,
        data_quality: str,
        meta: dict[str, Any],
    ) -> EmbodiedCarbonEntry:
        if data_quality not in lifecycle.DATA_QUALITY:
            raise _bad("data_quality must be measured, calculated or estimated")
        await self.base.get_inventory(inventory_id)
        entry = EmbodiedCarbonEntry(
            inventory_id=inventory_id,
            description=description,
            quantity=quantity,
            unit=unit,
            factor_value_used=factor_value,
            carbon_kg=carbon_kg,
            stage=stage,
            source="manual",
            data_quality=data_quality,
        )
        entry.metadata_ = meta
        self.session.add(entry)
        await self.session.flush()
        return entry

    async def add_transport_a4(
        self,
        inventory_id: uuid.UUID,
        *,
        mass_kg: Decimal,
        distance_km: Decimal,
        mode: str,
        description: str = "",
        factor_per_tkm: Decimal | None = None,
        supplier: str | None = None,
        data_quality: str = "calculated",
    ) -> EmbodiedCarbonEntry:
        try:
            kg = lifecycle.compute_a4_transport(mass_kg, distance_km, mode, factor_per_tkm)
        except ValueError as exc:
            raise _bad(str(exc)) from None
        factor = factor_per_tkm if factor_per_tkm is not None else lifecycle.TRANSPORT_MODE_FACTORS[mode]
        tkm = Decimal(str(mass_kg)) / Decimal("1000") * Decimal(str(distance_km))
        return await self._add_entry(
            inventory_id,
            stage="a4",
            description=description or f"Transport {mode} {distance_km} km",
            quantity=tkm,
            unit="tkm",
            factor_value=Decimal(str(factor)),
            carbon_kg=kg,
            data_quality=data_quality,
            meta={
                "kind": "transport",
                "mode": mode,
                "mass_kg": str(mass_kg),
                "distance_km": str(distance_km),
                "supplier": supplier,
                "factor_source": "user" if factor_per_tkm is not None else lifecycle.TRANSPORT_FACTOR_SOURCE,
            },
        )

    async def add_site_energy_a5(
        self,
        inventory_id: uuid.UUID,
        *,
        fuel_litres: dict[str, Decimal] | None = None,
        electricity_kwh: Decimal = Decimal("0"),
        grid_factor: Decimal | None = None,
        description: str = "",
        data_quality: str = "measured",
    ) -> EmbodiedCarbonEntry:
        inv = await self.base.get_inventory(inventory_id)
        grid_source = "user"
        if grid_factor is None:
            country = await self._project_country(inv.project_id)
            hit = lookup_grid_factor_default(country, date.today().year) if country else None
            grid_factor = Decimal(str(hit["factor_kg_co2e_per_kwh"])) if hit else Decimal("0.48")
            grid_source = hit["source"] if hit else "World average default"
        try:
            parts = lifecycle.compute_a5_site_energy(fuel_litres, electricity_kwh, grid_factor)
        except ValueError as exc:
            raise _bad(str(exc)) from None
        return await self._add_entry(
            inventory_id,
            stage="a5",
            description=description or "Site energy and fuel",
            quantity=Decimal(str(electricity_kwh)),
            unit="kWh",
            factor_value=Decimal(str(grid_factor)),
            carbon_kg=parts["total_kg"],
            data_quality=data_quality,
            meta={
                "kind": "site_energy",
                "fuel_litres": {k: str(v) for k, v in (fuel_litres or {}).items()},
                "fuel_kg": str(parts["fuel_kg"]),
                "electricity_kg": str(parts["electricity_kg"]),
                "grid_factor_source": grid_source,
                "fuel_factor_source": lifecycle.FUEL_FACTOR_SOURCE,
            },
        )

    async def import_equipment_fuel_a5(
        self, inventory_id: uuid.UUID, *, period_start: date, period_end: date
    ) -> EmbodiedCarbonEntry | None:
        """Sum fuel logs of equipment rented to the project in the period into one A5 line."""
        from app.modules.equipment.models import EquipmentRental, FuelLog

        inv = await self.base.get_inventory(inventory_id)
        stmt = (
            select(FuelLog.fuel_type, FuelLog.fuel_liters, FuelLog.id)
            .join(EquipmentRental, EquipmentRental.equipment_id == FuelLog.equipment_id)
            .where(EquipmentRental.project_id == inv.project_id)
            .where(FuelLog.logged_at >= period_start.isoformat())
            .where(FuelLog.logged_at <= f"{period_end.isoformat()}T23:59:59")
        )
        litres: dict[str, Decimal] = {}
        refs: set[str] = set()
        for fuel_type, qty, log_id in (await self.session.execute(stmt)).all():
            if str(log_id) in refs:
                continue
            refs.add(str(log_id))
            key = (fuel_type or "diesel").lower()
            key = key if key in lifecycle.FUEL_FACTORS else "diesel"
            litres[key] = litres.get(key, Decimal("0")) + Decimal(str(qty or 0))
        if not litres:
            return None
        entry = await self.add_site_energy_a5(
            inventory_id,
            fuel_litres=litres,
            grid_factor=Decimal("0"),
            description=f"Equipment fuel {period_start} to {period_end}",
            data_quality="measured",
        )
        entry.metadata_ = {**entry.metadata_, "source": "equipment_fuel_log", "fuel_log_ids": sorted(refs)}
        await self.session.flush()
        return entry

    async def add_waste_a5(
        self,
        inventory_id: uuid.UUID,
        *,
        material_carbon_kg: Decimal,
        material_mass_kg: Decimal,
        waste_rate_pct: Decimal,
        treatment: str,
        description: str = "",
        data_quality: str = "estimated",
    ) -> EmbodiedCarbonEntry:
        try:
            kg = lifecycle.compute_a5_waste(material_carbon_kg, material_mass_kg, waste_rate_pct, treatment)
        except ValueError as exc:
            raise _bad(str(exc)) from None
        mass = Decimal(str(material_mass_kg)) * Decimal(str(waste_rate_pct)) / Decimal("100")
        return await self._add_entry(
            inventory_id,
            stage="a5",
            description=description or f"Construction waste ({treatment})",
            quantity=mass,
            unit="kg",
            factor_value=lifecycle.WASTE_TREATMENT_FACTORS[treatment],
            carbon_kg=kg,
            data_quality=data_quality,
            meta={"kind": "waste", "treatment": treatment, "waste_rate_pct": str(waste_rate_pct)},
        )

    # ── Analysis ─────────────────────────────────────────────────────────

    async def _project_country(self, project_id: uuid.UUID) -> str:
        from app.modules.projects.models import Project

        proj = await self.session.get(Project, project_id)
        return (getattr(proj, "country_code", None) or "").upper()

    async def hotspots(self, inventory_id: uuid.UUID, system: str = "din276") -> list[dict[str, Any]]:
        from app.modules.boq.models import Position

        entries = await self.base.embodied_repo.list_for_inventory(inventory_id)
        ids = []
        for e in entries:
            pid = (e.metadata_ or {}).get("boq_position_id")
            try:
                ids.append(uuid.UUID(str(pid)))
            except (TypeError, ValueError):
                continue
        classification: dict[str, dict[str, Any]] = {}
        if ids:
            rows = await self.session.execute(select(Position.id, Position.classification).where(Position.id.in_(ids)))
            classification = {str(pid): (cls or {}) for pid, cls in rows.all()}
        try:
            return lifecycle.hotspots_by_group(entries, classification, system)
        except ValueError as exc:
            raise _bad(str(exc)) from None

    async def _latest_inventory(self, project_id: uuid.UUID) -> CarbonInventory | None:
        stmt = (
            select(CarbonInventory)
            .where(CarbonInventory.project_id == project_id)
            .order_by(CarbonInventory.created_at.desc())
            .limit(1)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def budget(self, project_id: uuid.UUID) -> dict[str, Any]:
        """Project carbon budget (a target with ``target_type='budget'``) vs the latest inventory."""
        stmt = select(CarbonTarget).where(
            CarbonTarget.project_id == project_id, CarbonTarget.target_type == BUDGET_TARGET_TYPE
        )
        target = (await self.session.execute(stmt.order_by(CarbonTarget.created_at.desc()).limit(1))).scalar()
        inv = await self._latest_inventory(project_id)
        actual = Decimal("0")
        if inv is not None:
            totals = await self.base.compute_inventory_totals_fresh(inv.id)
            actual = sum(
                (Decimal(str(totals.get(k, 0))) for k in ("embodied_a1a5", "embodied_b", "embodied_c")), Decimal("0")
            )
        result = lifecycle.budget_status(actual, target.target_value if target else 0)
        result.update(
            {
                "project_id": str(project_id),
                "target_id": str(target.id) if target else None,
                "inventory_id": str(inv.id) if inv else None,
            }
        )
        if result["over_budget"]:
            event_bus.publish_detached("carbon.budget.exceeded", result, source_module="carbon")
        return result

    async def dashboard_widget(self, project_id: uuid.UUID) -> dict[str, Any]:
        """Dashboard card: budget against target plus the top hotspot of the latest inventory."""
        from app.modules.projects.models import Project

        budget = await self.budget(project_id)
        proj = await self.session.get(Project, project_id)
        std = (getattr(proj, "classification_standard", "") or "din276").lower()
        system = std if std in lifecycle.CLASSIFICATION_SYSTEMS else "din276"
        top = None
        if budget["inventory_id"]:
            rows = await self.hotspots(uuid.UUID(budget["inventory_id"]), system)
            top = next((r for r in rows if r["group"] != "unclassified"), rows[0] if rows else None)
        return {"budget": budget, "system": system, "top_hotspot": top}

    async def swap(
        self,
        entry_id: uuid.UUID,
        *,
        alternative_factor_id: uuid.UUID,
        current_unit_rate: Decimal,
        alternative_unit_rate: Decimal,
    ) -> dict[str, Any]:
        entry = await self.base.get_embodied_entry(entry_id)
        alt = await self.base.get_factor(alternative_factor_id)
        alt_value = await self._factor_value(alt)
        current = Decimal(str(entry.factor_value_used or 0))
        qty = Decimal(str(entry.carbon_kg or 0)) / current if current else Decimal(str(entry.quantity or 0))
        out = lifecycle.compare_swap(qty, current, current_unit_rate, alt_value, alternative_unit_rate)
        out.update({"entry_id": str(entry_id), "alternative_factor_id": str(alternative_factor_id)})
        return out

    async def _factor_value(self, factor: MaterialCarbonFactor) -> Decimal:
        if factor.manual_override_factor is not None:
            return Decimal(str(factor.manual_override_factor))
        if factor.epd_id is not None:
            epd = await self.session.get(EPDRecord, factor.epd_id)
            if epd is not None:
                return Decimal(str(epd.gwp_a1a3 or 0))
        return Decimal("0")

    async def bid_carbon(self, lines: list[dict[str, Any]]) -> dict[str, Any]:
        """Carbon per bid line via the factor linked to its cost item (tender comparison column)."""
        cost_ids = {str(line.get("cost_item_id")) for line in lines if line.get("cost_item_id")}
        factors: dict[str, MaterialCarbonFactor] = {}
        if cost_ids:
            uuids = [uuid.UUID(c) for c in cost_ids]
            rows = await self.session.execute(
                select(MaterialCarbonFactor).where(MaterialCarbonFactor.cost_item_id.in_(uuids))
            )
            for f in rows.scalars():
                factors.setdefault(str(f.cost_item_id), f)
        # BOQ positions priced in a tender carry their carbon through the embodied line assigned to them.
        refs = [f"boq:{line['position_id']}" for line in lines if line.get("position_id")]
        per_unit: dict[str, tuple[Decimal, str]] = {}
        if refs:
            rows = await self.session.execute(
                select(EmbodiedCarbonEntry).where(
                    EmbodiedCarbonEntry.element_ref.in_(refs), EmbodiedCarbonEntry.stage == "a1a3"
                )
            )
            for e in rows.scalars():
                qty = Decimal(str(e.quantity or 0))
                if qty > 0 and e.element_ref not in per_unit:
                    per_unit[e.element_ref] = (Decimal(str(e.carbon_kg or 0)) / qty, e.unit)
        out: list[dict[str, Any]] = []
        total = Decimal("0")
        for line in lines:
            f = factors.get(str(line.get("cost_item_id")))
            row: dict[str, Any] = {"ref": line.get("ref"), "carbon_kg": None, "status": "no_factor"}
            hit = per_unit.get(f"boq:{line.get('position_id')}") if f is None else None
            if hit is not None:
                try:
                    kg = compute_embodied_entry_carbon(
                        line.get("quantity", 0), line.get("unit") or hit[1], hit[0], hit[1]
                    )
                    row.update({"carbon_kg": str(kg), "status": "ok"})
                    total += kg
                except (UnitMismatchError, ValueError):
                    row["status"] = "unit_mismatch"
            elif f is not None:
                try:
                    kg = compute_embodied_entry_carbon(
                        line.get("quantity", 0),
                        line.get("unit") or f.unit_for_factor,
                        await self._factor_value(f),
                        f.unit_for_factor,
                    )
                    row.update({"carbon_kg": str(kg), "status": "ok"})
                    total += kg
                except (UnitMismatchError, ValueError):
                    row["status"] = "unit_mismatch"
            out.append(row)
        return {"lines": out, "total_kg": str(total)}

    async def checks(self, project_id: uuid.UUID, today: date | None = None) -> dict[str, Any]:
        """Facts the carbon validation rule judges: missing factors, outdated sets, budget, EPDs, units."""
        inv = await self._latest_inventory(project_id)
        issues: dict[str, list[str]] = {
            "no_factor": [],
            "outdated_factor_set": [],
            "expired_epd": [],
            "unit_mismatch": [],
        }
        if inv is not None:
            for e in await self.base.embodied_repo.list_for_inventory(inv.id):
                if e.stage == "a1a3" and e.factor_id is None and not Decimal(str(e.factor_value_used or 0)):
                    issues["no_factor"].append(str(e.id))
                    continue
                if e.factor_id is None:
                    continue
                f = await self.session.get(MaterialCarbonFactor, e.factor_id)
                if f is None:
                    continue
                if lifecycle.is_factor_set_outdated(f.factor_set_year, today):
                    issues["outdated_factor_set"].append(str(e.id))
                try:
                    compute_embodied_entry_carbon(e.quantity, e.unit, Decimal("1"), f.unit_for_factor)
                except UnitMismatchError:
                    issues["unit_mismatch"].append(str(e.id))
                except ValueError:
                    pass
                if f.epd_id is not None:
                    epd = await self.session.get(EPDRecord, f.epd_id)
                    if epd is not None and lifecycle.is_epd_expired(epd.validity_until, today):
                        issues["expired_epd"].append(str(e.id))
        budget = await self.budget(project_id)
        return {"project_id": str(project_id), "inventory_id": str(inv.id) if inv else None, **issues, "budget": budget}

    # ── Company reporting ────────────────────────────────────────────────

    async def create_activity(self, data: dict[str, Any], user_id: str | None) -> CarbonCompanyActivity:
        if data.get("data_quality", "calculated") not in lifecycle.DATA_QUALITY:
            raise _bad("data_quality must be measured, calculated or estimated")
        if int(data.get("scope", 0)) not in (1, 2, 3):
            raise _bad("scope must be 1, 2 or 3")
        amount = Decimal(str(data.get("activity_amount") or 0))
        factor = Decimal(str(data.get("emission_factor") or 0))
        if amount < 0 or factor < 0:
            raise _bad("activity and factor must not be negative")
        if data.get("carrier") and data["carrier"] not in site_energy.CARRIERS:
            raise _bad(f"carrier must be one of: {', '.join(site_energy.CARRIERS)}")
        await self._site_name(data.get("project_id"))
        row = CarbonCompanyActivity(**{**data, "co2e_kg": amount * factor, "created_by": user_id})
        self.session.add(row)
        await self.session.flush()
        return row

    async def list_activities(
        self, year: int, user_id: str | None, admin: bool, status_filter: str | None = None
    ) -> list[CarbonCompanyActivity]:
        stmt = select(CarbonCompanyActivity).where(CarbonCompanyActivity.reporting_year == year)
        if status_filter:
            stmt = stmt.where(CarbonCompanyActivity.status == status_filter)
        if not admin:
            stmt = stmt.where(CarbonCompanyActivity.created_by == user_id)
        return list((await self.session.execute(stmt.order_by(CarbonCompanyActivity.created_at))).scalars())

    async def delete_activity(self, activity_id: uuid.UUID, user_id: str | None, admin: bool) -> None:
        row = await self.session.get(CarbonCompanyActivity, activity_id)
        if row is None or (not admin and row.created_by != user_id):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Activity not found")
        await self.session.delete(row)
        await self.session.flush()

    async def _site_name(self, project_id: uuid.UUID | None) -> str:
        if project_id is None:
            return ""
        from app.modules.projects.models import Project

        proj = await self.session.get(Project, project_id)
        if proj is None:
            raise _bad("site (project) not found")
        return proj.name

    def _apply_reading(self, row: CarbonCompanyActivity, carrier: str, amount: Decimal, unit: str) -> None:
        """Set amount, unit, kWh, scope, factor and CO2e of an activity from a carrier quantity."""
        if carrier not in site_energy.CARRIERS:
            raise _bad(f"carrier must be one of: {', '.join(site_energy.CARRIERS)}")
        if amount < 0:
            raise _bad("amount must not be negative")
        try:
            amount, unit, kwh = site_energy.to_canonical(carrier, amount, unit)
        except ValueError as exc:
            raise _bad(str(exc)) from None
        spec = site_energy.CARRIERS[carrier]
        row.carrier, row.scope, row.category = carrier, spec["scope"], carrier
        row.activity_amount, row.activity_unit, row.energy_kwh = amount, unit, kwh
        if not Decimal(str(row.emission_factor or 0)):
            row.emission_factor, row.factor_source = spec["factor"], site_energy.FACTOR_SOURCE
        row.co2e_kg = amount * Decimal(str(row.emission_factor))

    async def suggest_from_invoice(self, data: dict[str, Any], user_id: str | None) -> CarbonCompanyActivity:
        """Read an invoice (text and/or explicit fields) into a *suggested* activity for one site.

        Explicit fields win over the text reading. Nothing reaches a report before ``confirm_activity``.
        """
        read = site_energy.read_invoice_text(data.get("text") or "")
        carrier = data.get("carrier") or read.carrier
        unit = data.get("unit") or read.unit
        amount = data.get("amount") if data.get("amount") is not None else read.amount
        period = data.get("period") or read.period
        if not carrier or amount is None or not unit:
            raise _bad(
                "invoice_unreadable: carrier, amount and unit are required (give them or paste the invoice text)"
            )
        if period and not site_energy.valid_period(period):
            raise _bad("period must be YYYY-MM")
        site_name = await self._site_name(data.get("project_id"))
        explicit = sum(1 for k in ("carrier", "unit", "amount", "period") if data.get(k))
        confidence = (
            min(Decimal("1"), read.confidence + Decimal("0.1") * explicit) if data.get("text") else Decimal("0.5")
        )
        year = int(period[:4]) if period else int(data.get("reporting_year") or 0)
        if not year:
            raise _bad("period or reporting_year is required")
        row = CarbonCompanyActivity(
            reporting_year=year,
            scope=1,
            project_id=data.get("project_id"),
            period=period or "",
            document_ref=data.get("document_ref") or read.document_ref,
            description=f"{site_name}: {carrier} invoice".strip(": "),
            emission_factor=Decimal(str(data.get("emission_factor") or 0)),
            factor_source=data.get("factor_source") or "",
            status="suggested",
            confidence=confidence,
            data_quality="calculated",
            source_module="invoice",
            source_ref=data.get("source_ref"),
            created_by=user_id,
        )
        self._apply_reading(row, carrier, Decimal(str(amount)), unit)
        self.session.add(row)
        await self.session.flush()
        return row

    async def confirm_activity(
        self, activity_id: uuid.UUID, edits: dict[str, Any], user_id: str | None, admin: bool
    ) -> CarbonCompanyActivity:
        """A person confirms (optionally corrects) a suggested activity; it then counts in reports."""
        row = await self.session.get(CarbonCompanyActivity, activity_id)
        if row is None or (not admin and row.created_by != user_id):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=translate("errors.carbon_activity_not_found", locale=get_locale()),
            )
        if row.status != "suggested":
            raise _bad("only a suggested activity can be confirmed")
        if edits.get("project_id") is not None:
            await self._site_name(edits["project_id"])
            row.project_id = edits["project_id"]
        if edits.get("period"):
            if not site_energy.valid_period(edits["period"]):
                raise _bad("period must be YYYY-MM")
            row.period, row.reporting_year = edits["period"], int(edits["period"][:4])
        if edits.get("emission_factor") is not None:
            row.emission_factor = Decimal(str(edits["emission_factor"]))
            row.factor_source = edits.get("factor_source") or "Confirmed by user"
        carrier = edits.get("carrier") or row.carrier
        amount = Decimal(str(edits["amount"])) if edits.get("amount") is not None else Decimal(str(row.activity_amount))
        unit = edits.get("unit") or row.activity_unit
        if carrier != row.carrier and edits.get("emission_factor") is None:
            row.emission_factor = Decimal("0")  # factor of the old carrier does not carry over
        self._apply_reading(row, carrier, amount, unit)
        row.status, row.confirmed_by, row.data_quality = "confirmed", user_id, "measured"
        await self.session.flush()
        return row

    async def energy_balance(self, year: int, user_id: str | None, admin: bool) -> dict[str, Any]:
        """Energy and CO2e per site and carrier from confirmed activities; counts open suggestions."""
        from app.modules.projects.models import Project

        names = {
            pid: name
            for pid, name in (
                await self.session.execute(
                    select(Project.id, Project.name).where(
                        Project.id.in_(
                            select(CarbonCompanyActivity.project_id).where(CarbonCompanyActivity.reporting_year == year)
                        )
                    )
                )
            ).all()
        }
        rows: list[dict[str, Any]] = []
        pending = 0
        for act in await self.list_activities(year, user_id, admin):
            if act.status != "confirmed":
                pending += 1
                continue
            if not act.carrier:
                continue
            rows.append(
                {
                    "site_id": str(act.project_id) if act.project_id else "",
                    "site_name": names.get(act.project_id, ""),
                    "carrier": act.carrier,
                    "period": act.period,
                    "amount": act.activity_amount,
                    "unit": act.activity_unit,
                    "energy_kwh": act.energy_kwh,
                    "co2e_kg": act.co2e_kg,
                }
            )
        return {"year": year, "pending_confirmation": pending, **site_energy.energy_balance(rows)}

    async def project_embodied(
        self, year: int, project_ids: set[uuid.UUID] | None
    ) -> dict[uuid.UUID, tuple[CarbonInventory, list[EmbodiedCarbonEntry]]]:
        """Single basis for project embodied carbon: A1-A5 lines of each project's latest inventory dated in the year."""
        stmt = select(CarbonInventory).where(extract("year", CarbonInventory.as_of_date) == year)
        if project_ids is not None:
            stmt = stmt.where(CarbonInventory.project_id.in_(project_ids))
        latest: dict[uuid.UUID, CarbonInventory] = {}
        for inv in (await self.session.execute(stmt.order_by(CarbonInventory.created_at.asc()))).scalars():
            latest[inv.project_id] = inv
        if not latest:
            return {}
        by_inv: dict[uuid.UUID, list[EmbodiedCarbonEntry]] = {}
        lines = select(EmbodiedCarbonEntry).where(
            EmbodiedCarbonEntry.inventory_id.in_([i.id for i in latest.values()]),
            EmbodiedCarbonEntry.stage.in_(EMBODIED_STAGES),
        )
        for e in (await self.session.execute(lines)).scalars():
            by_inv.setdefault(e.inventory_id, []).append(e)
        return {pid: (inv, by_inv.get(inv.id, [])) for pid, inv in latest.items()}

    async def branch_report(
        self, year: int, user_id: str | None, admin: bool, project_ids: set[uuid.UUID] | None = None
    ) -> dict[str, Any]:
        """Branches (top-level sites) with own scope 1/2 energy and their construction projects.

        A project belongs to a branch through ``Project.parent_project_id``. Project CO2e is the
        embodied A1-A5 total of its latest inventory dated in the year plus confirmed energy
        activities booked on the project itself.
        """
        from app.modules.projects.models import Project

        acts = [a for a in await self.list_activities(year, user_id, admin, status_filter="confirmed") if a.project_id]
        by_proj: dict[uuid.UUID, list[CarbonCompanyActivity]] = {}
        for a in acts:
            by_proj.setdefault(a.project_id, []).append(a)
        stmt = select(Project.id, Project.name, Project.parent_project_id)
        if project_ids is not None:
            stmt = stmt.where(Project.id.in_(project_ids))
        projs = {pid: (name, parent) for pid, name, parent in (await self.session.execute(stmt)).all()}
        children: dict[uuid.UUID, list[uuid.UUID]] = {}
        for pid, (_, parent) in projs.items():
            if parent in projs:
                children.setdefault(parent, []).append(pid)
        branch_ids = [
            pid for pid, (_, parent) in projs.items() if parent not in projs and (pid in by_proj or pid in children)
        ]

        def energy(rows: list[CarbonCompanyActivity]) -> tuple[Decimal, Decimal, Decimal, Decimal]:
            kwh = sum((Decimal(str(r.energy_kwh or 0)) for r in rows), Decimal("0"))
            s1 = sum((Decimal(str(r.co2e_kg or 0)) for r in rows if r.scope == 1), Decimal("0"))
            s2 = sum((Decimal(str(r.co2e_kg or 0)) for r in rows if r.scope == 2), Decimal("0"))
            return kwh, s1, s2, s1 + s2

        embodied = await self.project_embodied(year, set(projs))
        out = []
        for bid in branch_ids:
            own_rows = by_proj.get(bid, [])
            kwh, s1, s2, tot = energy(own_rows)
            plist = []
            for cid in children.get(bid, []):
                inv, erows = embodied.get(cid, (None, []))
                emb, n = sum((Decimal(str(e.carbon_kg or 0)) for e in erows), Decimal("0")), len(erows)
                p_kwh, _, _, p_co2 = energy(by_proj.get(cid, []))
                plist.append(
                    {
                        "id": str(cid),
                        "name": projs[cid][0],
                        "inventory_id": str(inv.id) if inv else None,
                        "entries": n,
                        "embodied_kg": emb,
                        "site_energy_kwh": p_kwh,
                        "site_energy_co2e_kg": p_co2,
                        "activity_ids": [str(r.id) for r in by_proj.get(cid, [])],
                    }
                )
            out.append(
                {
                    "id": str(bid),
                    "name": projs[bid][0],
                    "own_kwh": kwh,
                    "own_co2e_kg": tot,
                    "own_scope1_kg": s1,
                    "own_scope2_kg": s2,
                    "own_activity_ids": [str(r.id) for r in own_rows],
                    "projects": plist,
                }
            )
        return {"year": year, "embodied_basis": EMBODIED_BASIS, **site_energy.rollup_branches(out)}

    async def import_fleet_fuel(self, year: int, user_id: str | None) -> list[CarbonCompanyActivity]:
        """Company fleet fuel (all fuel logs of the year) as measured scope 1 activities."""
        from app.modules.equipment.models import FuelLog

        stmt = select(FuelLog.fuel_type, FuelLog.fuel_liters).where(FuelLog.logged_at.like(f"{year}-%"))
        litres: dict[str, Decimal] = {}
        for fuel_type, qty in (await self.session.execute(stmt)).all():
            key = (fuel_type or "diesel").lower()
            key = key if key in lifecycle.FUEL_FACTORS else "diesel"
            litres[key] = litres.get(key, Decimal("0")) + Decimal(str(qty or 0))
        out = []
        for fuel, qty in litres.items():
            out.append(
                await self.create_activity(
                    {
                        "reporting_year": year,
                        "scope": 1,
                        "category": "fleet_fuel",
                        "description": f"Fleet {fuel}",
                        "activity_amount": qty,
                        "activity_unit": "L",
                        "emission_factor": lifecycle.FUEL_FACTORS[fuel],
                        "factor_source": lifecycle.FUEL_FACTOR_SOURCE,
                        "energy_kwh": qty * csrd.FUEL_KWH_PER_UNIT.get(fuel, Decimal("10")),
                        "data_quality": "measured",
                        "source_module": "equipment",
                    },
                    user_id,
                )
            )
        return out

    async def collect_rows(
        self, year: int, project_ids: set[uuid.UUID] | None, user_id: str | None, admin: bool
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """Flat source rows for the E1 aggregate, plus the targets."""
        rows: list[dict[str, Any]] = []

        def scoped(stmt: Any, model: Any) -> Any:
            stmt = stmt.join(CarbonInventory, CarbonInventory.id == model.inventory_id)
            if project_ids is not None:
                stmt = stmt.where(CarbonInventory.project_id.in_(project_ids))
            return stmt

        for scope, model, energy in ((1, Scope1Entry, None), (2, Scope2Entry, "kwh"), (3, Scope3Entry, None)):
            stmt = scoped(select(model, CarbonInventory.project_id), model).where(
                extract("year", model.period_start) == year
            )
            for rec, pid in (await self.session.execute(stmt)).all():
                row = {
                    "scope": scope,
                    "co2e_kg": rec.total_co2e_kg,
                    "data_quality": rec.data_quality,
                    "source": model.__tablename__,
                    "source_id": rec.id,
                    "project_id": pid,
                }
                if energy:
                    row["energy_kwh"] = rec.kwh
                    row["renewable_share_pct"] = (rec.metadata_ or {}).get("renewable_share_pct", 0)
                    if rec.market_or_location == "market":
                        row["market_co2e_kg"] = rec.total_co2e_kg
                if scope == 1:
                    kwh = csrd.FUEL_KWH_PER_UNIT.get(rec.fuel_type)
                    if kwh:
                        row["energy_kwh"] = Decimal(str(rec.litres_or_m3)) * kwh
                rows.append(row)

        # Purchased materials (scope 3 category 1): shared A1-A5 basis, same as the branch report.
        for pid, (_, erows) in (await self.project_embodied(year, project_ids)).items():
            for rec in erows:
                rows.append(
                    {
                        "scope": 3,
                        "co2e_kg": rec.carbon_kg,
                        "data_quality": rec.data_quality,
                        "source": "oe_carbon_embodied_entry",
                        "source_id": rec.id,
                        "project_id": pid,
                    }
                )

        for act in await self.list_activities(year, user_id, admin, status_filter="confirmed"):
            if project_ids is not None and act.project_id is not None and act.project_id not in project_ids:
                continue
            rows.append(
                {
                    "scope": act.scope,
                    "co2e_kg": act.co2e_kg,
                    "market_co2e_kg": act.market_based_co2e_kg,
                    "energy_kwh": act.energy_kwh,
                    "renewable_share_pct": act.renewable_share_pct,
                    "data_quality": act.data_quality,
                    "source": "oe_carbon_company_activity",
                    "source_id": act.id,
                    "project_id": act.project_id,
                }
            )

        tstmt = select(CarbonTarget).where(CarbonTarget.target_type != BUDGET_TARGET_TYPE)
        if project_ids is not None:
            tstmt = tstmt.where(CarbonTarget.project_id.in_(project_ids))
        targets = [
            {
                "id": str(t.id),
                "name": t.name,
                "baseline_year": t.baseline_year,
                "target_year": t.target_year,
                "baseline_value": str(t.baseline_value),
                "target_value": str(t.target_value),
            }
            for t in (await self.session.execute(tstmt)).scalars()
        ]
        return rows, targets

    async def generate_company_report(
        self,
        *,
        year: int,
        template: str,
        net_revenue: Decimal,
        currency: str,
        company_name: str,
        project_ids: set[uuid.UUID] | None,
        user_id: str | None,
        admin: bool,
    ) -> CarbonCompanyReport:
        if template not in csrd.report_templates():
            raise _bad(f"unknown template: {template}")
        rows, targets = await self.collect_rows(year, project_ids, user_id, admin)
        datapoints, audit = csrd.build_e1_datapoints(rows, net_revenue=net_revenue, targets=targets, template=template)
        report = CarbonCompanyReport(
            reporting_year=year,
            template=template,
            company_name=company_name,
            net_revenue=net_revenue,
            currency=currency,
            datapoints=datapoints,
            audit={**audit, "branches": await self.branch_report(year, user_id, admin, project_ids)},
            created_by=user_id,
        )
        self.session.add(report)
        await self.session.flush()
        event_bus.publish_detached(
            "carbon.company_report.generated",
            {"report_id": str(report.id), "year": year, "template": template},
            source_module="carbon",
        )
        return report

    async def get_company_report(self, report_id: uuid.UUID, user_id: str | None, admin: bool) -> CarbonCompanyReport:
        rep = await self.session.get(CarbonCompanyReport, report_id)
        if rep is None or (not admin and rep.created_by != user_id):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Report not found")
        return rep

    async def list_company_reports(self, user_id: str | None, admin: bool) -> list[CarbonCompanyReport]:
        stmt = select(CarbonCompanyReport).order_by(CarbonCompanyReport.reporting_year.desc(), CarbonCompanyReport.id)
        if not admin:
            stmt = stmt.where(CarbonCompanyReport.created_by == user_id)
        return list((await self.session.execute(stmt)).scalars())


__all__ = ["BUDGET_TARGET_TYPE", "CarbonLifecycleService"]
