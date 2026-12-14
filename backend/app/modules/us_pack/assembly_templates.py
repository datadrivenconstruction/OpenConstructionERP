# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""US residential assembly templates: pools, accessory dwelling units, landscaping.

Same schema as ``app.modules.assemblies.templates_seed``. Quantities are per
one assembly unit in imperial units (sf, lf, ea). Every component is a free-text
``cost_match_query`` resolved against the project's bound cost catalogue when
the template is applied, so the recipes carry no prices and stay valid against
any US cost region. The factors are starting allowances for a typical
single-family lot and are meant to be edited per project.

Roles: ``material`` / ``labor`` / ``equipment`` / ``subcontractor``. A component
that is an auxiliary material (fasteners, sealants, tie wire, adhesive) also
carries ``"material_role": "auxiliary"``, which the quote-tier export reads.
"""

from __future__ import annotations

import copy
import logging
from typing import Any

logger = logging.getLogger(__name__)


def _c(query: str, factor: float, unit: str, role: str, description: str, *, aux: bool = False) -> dict[str, Any]:
    out: dict[str, Any] = {
        "cost_match_query": query,
        "factor": factor,
        "unit": unit,
        "role": role,
        "description": description,
    }
    if aux:
        out["material_role"] = "auxiliary"
    return out


US_ASSEMBLY_TEMPLATES: list[dict[str, Any]] = [
    # ── Pools ───────────────────────────────────────────────────────────
    {
        "name": "US in-ground gunite pool, per sf of water surface",
        "name_translations": {},
        "category": "pool",
        "unit": "sf",
        "components": [
            _c("excavation pool backhoe", 0.22, "cy", "equipment", "Pool excavation (avg depth 5.5 ft)"),
            _c("haul off spoil dump truck", 0.22, "cy", "equipment", "Spoil haul-off"),
            _c("reinforcing steel #4 rebar", 3.5, "lb", "material", "Shell reinforcing steel"),
            _c("tie wire rebar", 0.05, "lb", "material", "Rebar tie wire", aux=True),
            _c("shotcrete gunite 4000 psi", 0.17, "cy", "material", "Gunite shell"),
            _c("shotcrete placement crew", 0.12, "hr", "labor", "Gunite crew"),
            _c("pool plumbing pvc schedule 40", 0.35, "lf", "material", "Skimmer, return and main drain plumbing"),
            _c("pvc cement primer", 0.01, "ea", "material", "Solvent cement and primer", aux=True),
            _c("pool plaster finish", 1.1, "sf", "subcontractor", "Plaster interior finish"),
            _c("waterline tile ceramic", 0.12, "lf", "material", "Waterline tile"),
            _c("thinset mortar", 0.02, "bag", "material", "Tile setting mortar", aux=True),
            _c("tile setter", 0.05, "hr", "labor", "Tile setter"),
            _c("start-up chemicals pool", 0.01, "ea", "material", "Start-up chemicals", aux=True),
        ],
        "classification": {"masterformat": "13 11 00", "uniformat": "G2040"},
        "tags": ["us", "pool", "gunite", "residential", "swimming-pool"],
    },
    {
        "name": "US fiberglass pool, installed, per ea",
        "name_translations": {},
        "category": "pool",
        "unit": "ea",
        "components": [
            _c("fiberglass swimming pool shell", 1.0, "ea", "material", "Fiberglass pool shell"),
            _c("crane rental pool set", 1.0, "ea", "equipment", "Crane set"),
            _c("excavation pool backhoe", 55.0, "cy", "equipment", "Excavation"),
            _c("sand bedding", 4.0, "cy", "material", "Sand bed and backfill"),
            _c("pea gravel backfill", 12.0, "cy", "material", "Gravel backfill"),
            _c("pool plumbing pvc schedule 40", 90.0, "lf", "material", "Plumbing runs"),
            _c("pvc cement primer", 4.0, "ea", "material", "Solvent cement and primer", aux=True),
            _c("laborer general", 48.0, "hr", "labor", "Install crew"),
        ],
        "classification": {"masterformat": "13 11 00", "uniformat": "G2040"},
        "tags": ["us", "pool", "fiberglass", "residential"],
    },
    {
        "name": "US pool deck, broom-finish concrete with coping, per sf",
        "name_translations": {},
        "category": "pool",
        "unit": "sf",
        "components": [
            _c("concrete 4000 psi slab on grade", 0.015, "cy", "material", "Deck concrete 4 in."),
            _c("welded wire mesh 6x6", 1.05, "sf", "material", "Reinforcing mesh"),
            _c("gravel base compacted", 0.012, "cy", "material", "4 in. gravel base"),
            _c("expansion joint filler", 0.12, "lf", "material", "Joint filler", aux=True),
            _c("sealant joint polyurethane", 0.12, "lf", "material", "Joint sealant", aux=True),
            _c("pool coping bullnose", 0.07, "lf", "material", "Coping at pool edge"),
            _c("concrete finisher", 0.04, "hr", "labor", "Finishing crew"),
        ],
        "classification": {"masterformat": "03 30 00", "uniformat": "G2030"},
        "tags": ["us", "pool", "deck", "concrete"],
    },
    {
        "name": "US pool equipment package (pump, filter, heater, pad), per ea",
        "name_translations": {},
        "category": "pool",
        "unit": "ea",
        "components": [
            _c("pool pump variable speed", 1.0, "ea", "material", "Variable-speed pump"),
            _c("pool filter cartridge", 1.0, "ea", "material", "Cartridge filter"),
            _c("pool heater gas", 1.0, "ea", "material", "Gas heater"),
            _c("concrete equipment pad", 1.0, "ea", "material", "Equipment pad"),
            _c("electrical subpanel pool bonding", 1.0, "ea", "subcontractor", "Electrical hookup and bonding"),
            _c("plumber", 10.0, "hr", "labor", "Plumber"),
        ],
        "classification": {"masterformat": "13 11 00", "uniformat": "G2040"},
        "tags": ["us", "pool", "equipment"],
    },
    # ── ADU ─────────────────────────────────────────────────────────────
    {
        "name": "US detached ADU, wood frame on slab, per sf",
        "name_translations": {},
        "category": "adu",
        "unit": "sf",
        "components": [
            _c("slab on grade concrete 4 in.", 0.0125, "cy", "material", "Foundation slab and footing allowance"),
            _c("dimensional lumber 2x4 2x6 framing", 2.1, "bf", "material", "Wall, floor and roof framing lumber"),
            _c("plywood roof wall sheathing 1/2 in.", 1.9, "sf", "material", "Sheathing"),
            _c("framing nails screws hangers", 0.05, "lb", "material", "Fasteners and connectors", aux=True),
            _c("asphalt shingle roofing", 1.15, "sf", "material", "Roofing"),
            _c("exterior siding fiber cement", 1.1, "sf", "material", "Exterior siding"),
            _c("window vinyl double pane", 0.07, "ea", "material", "Windows"),
            _c("exterior door", 0.006, "ea", "material", "Exterior doors"),
            _c("batt insulation r-19", 2.2, "sf", "material", "Wall and ceiling insulation"),
            _c("gypsum board 1/2 in. taped finished", 3.0, "sf", "material", "Drywall"),
            _c("joint compound tape", 0.02, "ea", "material", "Joint compound and tape", aux=True),
            _c("interior paint two coats", 3.4, "sf", "material", "Paint"),
            _c("luxury vinyl plank flooring", 1.05, "sf", "material", "Flooring"),
            _c("mini split heat pump 1 ton", 0.001, "ea", "material", "Heating and cooling"),
            _c("plumbing rough-in fixtures kitchenette bath", 0.012, "ea", "subcontractor", "Plumbing allowance"),
            _c("electrical rough-in 100 amp subpanel", 0.01, "ea", "subcontractor", "Electrical allowance"),
            _c("carpenter framing crew", 0.16, "hr", "labor", "Framing and finish carpentry"),
            _c("laborer general", 0.1, "hr", "labor", "General labor"),
        ],
        "classification": {"masterformat": "06 10 00", "uniformat": "A-G"},
        "tags": ["us", "adu", "accessory-dwelling-unit", "residential", "new-build"],
    },
    {
        "name": "US ADU garage conversion, per sf",
        "name_translations": {},
        "category": "adu",
        "unit": "sf",
        "components": [
            _c("demolition garage door opening infill framing", 0.04, "ea", "labor", "Door opening infill"),
            _c("dimensional lumber 2x4 2x6 framing", 0.7, "bf", "material", "New framing"),
            _c("framing nails screws hangers", 0.02, "lb", "material", "Fasteners and connectors", aux=True),
            _c("batt insulation r-19", 2.0, "sf", "material", "Insulation"),
            _c("gypsum board 1/2 in. taped finished", 2.8, "sf", "material", "Drywall"),
            _c("vapor barrier slab moisture", 1.0, "sf", "material", "Slab moisture barrier"),
            _c("luxury vinyl plank flooring", 1.05, "sf", "material", "Flooring"),
            _c("mini split heat pump 1 ton", 0.001, "ea", "material", "Heating and cooling"),
            _c("electrical rough-in 100 amp subpanel", 0.01, "ea", "subcontractor", "Electrical allowance"),
            _c("carpenter framing crew", 0.12, "hr", "labor", "Carpentry"),
        ],
        "classification": {"masterformat": "06 10 00", "uniformat": "A-G"},
        "tags": ["us", "adu", "garage-conversion", "residential"],
    },
    {
        "name": "US ADU utility connections (water, sewer, electric), per ls",
        "name_translations": {},
        "category": "adu",
        "unit": "ls",
        "components": [
            _c("trench excavation utility", 60.0, "lf", "equipment", "Utility trench"),
            _c("water service line copper pex 3/4 in.", 60.0, "lf", "material", "Water service"),
            _c("sewer line pvc 4 in.", 60.0, "lf", "material", "Sewer lateral"),
            _c("electrical feeder conduit 100 amp", 60.0, "lf", "material", "Electrical feeder"),
            _c("utility connection fee tap", 1.0, "ls", "subcontractor", "Tap and permit allowance"),
            _c("plumber", 24.0, "hr", "labor", "Plumber"),
            _c("electrician", 16.0, "hr", "labor", "Electrician"),
        ],
        "classification": {"masterformat": "33 00 00", "uniformat": "G30"},
        "tags": ["us", "adu", "utilities", "sitework"],
    },
    # ── Landscape ───────────────────────────────────────────────────────
    {
        "name": "US sod lawn installation, per sf",
        "name_translations": {},
        "category": "landscape",
        "unit": "sf",
        "components": [
            _c("topsoil screened import", 0.012, "cy", "material", "4 in. topsoil"),
            _c("fine grading hand", 0.004, "hr", "labor", "Fine grading"),
            _c("starter fertilizer", 0.003, "lb", "material", "Starter fertilizer", aux=True),
            _c("sod rolls bermuda fescue", 1.08, "sf", "material", "Sod"),
            _c("landscape laborer", 0.006, "hr", "labor", "Sod installation"),
        ],
        "classification": {"masterformat": "32 92 00", "uniformat": "G2050"},
        "tags": ["us", "landscape", "lawn", "sod"],
    },
    {
        "name": "US paver patio on compacted base, per sf",
        "name_translations": {},
        "category": "landscape",
        "unit": "sf",
        "components": [
            _c("concrete pavers 2 3/8 in.", 1.05, "sf", "material", "Pavers"),
            _c("crushed stone base compacted", 0.025, "cy", "material", "6 in. base"),
            _c("bedding sand", 0.006, "cy", "material", "1 in. bedding sand"),
            _c("polymeric joint sand", 0.2, "lb", "material", "Joint sand", aux=True),
            _c("edge restraint paver", 0.25, "lf", "material", "Edge restraint", aux=True),
            _c("plate compactor", 0.01, "hr", "equipment", "Compactor"),
            _c("paver installer", 0.07, "hr", "labor", "Paver installer"),
        ],
        "classification": {"masterformat": "32 14 00", "uniformat": "G2030"},
        "tags": ["us", "landscape", "hardscape", "pavers"],
    },
    {
        "name": "US segmental retaining wall, per sf of face",
        "name_translations": {},
        "category": "landscape",
        "unit": "sf",
        "components": [
            _c("segmental retaining wall block", 1.0, "sf", "material", "Wall block"),
            _c("crushed stone drainage backfill", 0.07, "cy", "material", "Drainage aggregate"),
            _c("geogrid reinforcement", 0.6, "sf", "material", "Geogrid"),
            _c("perforated drain pipe 4 in.", 0.12, "lf", "material", "Toe drain pipe"),
            _c("block adhesive", 0.01, "ea", "material", "Cap adhesive", aux=True),
            _c("mason", 0.12, "hr", "labor", "Mason"),
            _c("mini excavator", 0.03, "hr", "equipment", "Excavator"),
        ],
        "classification": {"masterformat": "32 32 00", "uniformat": "G2040"},
        "tags": ["us", "landscape", "retaining-wall"],
    },
    {
        "name": "US drip irrigation, per sf of planted area",
        "name_translations": {},
        "category": "landscape",
        "unit": "sf",
        "components": [
            _c("drip tubing 1/2 in.", 0.45, "lf", "material", "Drip tubing"),
            _c("irrigation valve zone", 0.0015, "ea", "material", "Zone valves"),
            _c("irrigation controller", 0.0002, "ea", "material", "Controller"),
            _c("fittings couplings stakes", 0.02, "ea", "material", "Fittings and stakes", aux=True),
            _c("irrigation installer", 0.01, "hr", "labor", "Installer"),
        ],
        "classification": {"masterformat": "32 84 00", "uniformat": "G2050"},
        "tags": ["us", "landscape", "irrigation"],
    },
    {
        "name": "US planting bed with shrubs and mulch, per sf",
        "name_translations": {},
        "category": "landscape",
        "unit": "sf",
        "components": [
            _c("shrub 5 gallon", 0.12, "ea", "material", "Shrubs"),
            _c("planting soil amendment compost", 0.01, "cy", "material", "Soil amendment"),
            _c("hardwood mulch 3 in.", 0.01, "cy", "material", "Mulch"),
            _c("landscape fabric", 1.05, "sf", "material", "Weed barrier", aux=True),
            _c("landscape laborer", 0.04, "hr", "labor", "Planting crew"),
        ],
        "classification": {"masterformat": "32 93 00", "uniformat": "G2050"},
        "tags": ["us", "landscape", "planting", "mulch"],
    },
    {
        "name": "US wood deck, pressure-treated, per sf",
        "name_translations": {},
        "category": "landscape",
        "unit": "sf",
        "components": [
            _c("pressure treated lumber 2x8 joists", 1.6, "bf", "material", "Joists and beams"),
            _c("decking boards 5/4x6 composite", 1.1, "sf", "material", "Decking"),
            _c("concrete footing sonotube", 0.03, "ea", "material", "Footings"),
            _c("deck screws joist hangers", 0.06, "lb", "material", "Fasteners and hangers", aux=True),
            _c("railing 36 in.", 0.15, "lf", "material", "Railing"),
            _c("carpenter framing crew", 0.1, "hr", "labor", "Deck carpenters"),
        ],
        "classification": {"masterformat": "06 15 00", "uniformat": "B1020"},
        "tags": ["us", "landscape", "deck"],
    },
    {
        "name": "US wood privacy fence 6 ft, per lf",
        "name_translations": {},
        "category": "landscape",
        "unit": "lf",
        "components": [
            _c("fence post 4x4 pressure treated 8 ft", 0.14, "ea", "material", "Posts at 8 ft o.c."),
            _c("concrete fence post set", 0.14, "bag", "material", "Post concrete"),
            _c("cedar fence picket 6 ft", 2.0, "ea", "material", "Pickets"),
            _c("fence rail 2x4", 0.375, "ea", "material", "Rails"),
            _c("galvanized nails screws", 0.05, "lb", "material", "Fasteners", aux=True),
            _c("fence installer", 0.12, "hr", "labor", "Fence crew"),
        ],
        "classification": {"masterformat": "32 31 00", "uniformat": "G2090"},
        "tags": ["us", "landscape", "fence"],
    },
]


def get_us_templates() -> list[dict[str, Any]]:
    """A deep copy of the US residential templates."""
    return copy.deepcopy(US_ASSEMBLY_TEMPLATES)


async def seed_us_assembly_templates(session: Any) -> int:
    """Upsert the US templates by name. Returns the number written.

    The core library is seeded first: its seeder skips once the table holds as
    many rows as it has templates, so rows written here must never be what makes
    that count look complete on a fresh database.
    """
    from sqlalchemy.exc import OperationalError, ProgrammingError

    from app.modules.assemblies.repository import AssemblyTemplateRepository, seed_assembly_templates

    await seed_assembly_templates(session)
    repo = AssemblyTemplateRepository(session)
    written = 0
    try:
        for tpl in get_us_templates():
            await repo.upsert_by_name(tpl)
            written += 1
        await session.commit()
    except (OperationalError, ProgrammingError) as exc:
        logger.warning("US assembly templates not seeded: %s", exc)
        return 0
    return written
