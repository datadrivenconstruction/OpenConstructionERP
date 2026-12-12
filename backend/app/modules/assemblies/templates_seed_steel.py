# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Steel-fabrication assembly templates: workshop hours, material by weight, bolts and
anchors, galvanizing subcontract, erection plant and haulage by distance.

Same schema as ``templates_seed``; appended to ``ASSEMBLY_TEMPLATES`` there. Quantities
are per unit of the assembly and meant to be edited: the factor on the haulage and
vehicle rows is the distance in km (default 100).
"""

from __future__ import annotations

from typing import Any


def _c(query: str, factor: float, unit: str, role: str, desc: str) -> dict[str, Any]:
    return {"cost_match_query": query, "factor": factor, "unit": unit, "role": role, "description": desc}


STEEL_FABRICATION_TEMPLATES: list[dict[str, Any]] = [
    {
        "name": "Steel fabrication workshop per kg (cut, fit, weld, prime)",
        "name_translations": {
            "de": "Stahlbau Werkstattfertigung je kg (Schneiden, Passen, Schweißen, Grundierung)",
            "ru": "Изготовление стальных конструкций в цехе, на кг (резка, сборка, сварка, грунтовка)",
            "es": "Fabricación de acero en taller por kg (corte, ajuste, soldadura, imprimación)",
        },
        "category": "steel",
        "unit": "kg",
        "components": [
            _c(
                "structural steel plate and section S355",
                1.05,
                "kg",
                "material",
                "Structural steel incl. 5 percent cutting waste",
            ),
            _c("steel cutting labor workshop", 0.012, "h", "labor", "Cutting and drilling hours"),
            _c("steel fitter labor workshop", 0.015, "h", "labor", "Fitting and tacking hours"),
            _c("steel welder labor workshop", 0.02, "h", "labor", "Welding hours"),
            _c("welding consumables wire gas", 0.01, "kg", "material", "Welding wire and shielding gas"),
            _c("anti-corrosion primer steel", 0.02, "m2", "material", "Shop primer"),
        ],
        "classification": {"din276": "340", "masterformat": "05 12 00"},
        "tags": ["steel", "fabrication", "workshop", "welding", "cutting"],
    },
    {
        "name": "Steel welding per metre of weld",
        "name_translations": {
            "de": "Schweißnaht je Meter",
            "ru": "Сварной шов, на погонный метр",
            "es": "Soldadura por metro de cordón",
        },
        "category": "steel",
        "unit": "m",
        "components": [
            _c("steel welder labor workshop", 0.25, "h", "labor", "Welder hours per metre of weld"),
            _c("welding consumables wire gas", 0.08, "kg", "material", "Welding wire and shielding gas"),
            _c("welding machine hourly rate", 0.25, "h", "equipment", "Welding set"),
            _c("weld non-destructive testing", 0.05, "h", "labor", "Weld inspection allowance"),
        ],
        "classification": {"din276": "340", "masterformat": "05 05 21"},
        "tags": ["steel", "welding", "per-metre"],
    },
    {
        "name": "Steel flame cutting per metre of cut",
        "name_translations": {
            "de": "Brennschneiden je Meter Schnittlänge",
            "ru": "Газовая резка стали, на погонный метр реза",
            "es": "Oxicorte de acero por metro de corte",
        },
        "category": "steel",
        "unit": "m",
        "components": [
            _c("steel cutting labor workshop", 0.08, "h", "labor", "Operator hours per metre of cut"),
            _c("cutting gas oxygen acetylene", 0.15, "m3", "material", "Cutting gas"),
            _c("plasma cutting machine hourly rate", 0.08, "h", "equipment", "Cutting equipment"),
        ],
        "classification": {"din276": "340", "masterformat": "05 05 21"},
        "tags": ["steel", "cutting", "per-metre"],
    },
    {
        "name": "Bolted steel connection set M20 8.8 (per piece)",
        "name_translations": {
            "de": "Schraubverbindung M20 8.8 (je Stück)",
            "ru": "Болтовое соединение M20 8.8 (за штуку)",
            "es": "Unión atornillada M20 8.8 (por pieza)",
        },
        "category": "steel",
        "unit": "pcs",
        "components": [
            _c("hex bolt M20 grade 8.8 galvanized", 1.0, "pcs", "material", "Bolt M20 8.8"),
            _c("hex nut M20 grade 8 galvanized", 1.0, "pcs", "material", "Nut M20"),
            _c("washer M20 galvanized", 2.0, "pcs", "material", "Washers M20"),
            _c("steel erector labor structural", 0.08, "h", "labor", "Fitting and tightening"),
        ],
        "classification": {"din276": "340", "masterformat": "05 05 23"},
        "tags": ["steel", "bolts", "connection"],
    },
    {
        "name": "Chemical anchor M24 in concrete (per piece)",
        "name_translations": {
            "de": "Verbundanker M24 in Beton (je Stück)",
            "ru": "Химический анкер M24 в бетоне (за штуку)",
            "es": "Anclaje químico M24 en hormigón (por pieza)",
        },
        "category": "steel",
        "unit": "pcs",
        "components": [
            _c("threaded rod anchor M24 galvanized", 1.0, "pcs", "material", "Threaded anchor rod M24"),
            _c("chemical anchor mortar cartridge", 0.3, "pcs", "material", "Injection mortar"),
            _c("core drilling labor anchor installation", 0.25, "h", "labor", "Drilling, cleaning and setting"),
        ],
        "classification": {"din276": "340", "masterformat": "05 05 19"},
        "tags": ["steel", "anchor", "baseplate"],
    },
    {
        "name": "Steel erection per tonne (crane and crew)",
        "name_translations": {
            "de": "Stahlmontage je Tonne (Kran und Kolonne)",
            "ru": "Монтаж стальных конструкций, на тонну (кран и бригада)",
            "es": "Montaje de acero por tonelada (grúa y cuadrilla)",
        },
        "category": "steel",
        "unit": "t",
        "components": [
            _c("steel erector labor structural", 10.0, "h", "labor", "Erection crew hours"),
            _c("mobile crane operation", 1.5, "h", "equipment", "Mobile crane, hours"),
            _c("aerial work platform hire", 1.0, "h", "equipment", "Lift platform, hours"),
            _c("bolt tightening torque wrench hire", 0.5, "h", "equipment", "Tools"),
        ],
        "classification": {"din276": "340", "masterformat": "05 12 00"},
        "tags": ["steel", "erection", "crane", "equipment"],
    },
    {
        "name": "Steel delivery and crew travel by distance per tonne",
        "name_translations": {
            "de": "Stahllieferung und Montagereise nach Entfernung je Tonne",
            "ru": "Доставка стали и проезд бригады по расстоянию, на тонну",
            "es": "Transporte de acero y desplazamiento de cuadrilla por distancia y tonelada",
        },
        "category": "steel",
        "unit": "t",
        "components": [
            _c("heavy haulage per tonne kilometre", 100.0, "tkm", "material", "Haulage; factor is the distance in km"),
            _c(
                "accommodation and per diem erection crew",
                0.8,
                "day",
                "labor",
                "Crew accommodation, man-days per tonne",
            ),
            _c("crew travel vehicle per km", 100.0, "km", "equipment", "Crew vehicle; factor is the distance in km"),
        ],
        "classification": {"din276": "340", "masterformat": "01 54 00"},
        "tags": ["steel", "transport", "accommodation", "distance"],
    },
    {
        "name": "Hot-dip galvanizing subcontract per kg",
        "name_translations": {
            "de": "Feuerverzinken im Fremdauftrag je kg",
            "ru": "Горячее цинкование по субподряду, на кг",
            "es": "Galvanizado en caliente subcontratado por kg",
        },
        "category": "steel",
        "unit": "kg",
        "components": [
            _c("hot-dip galvanizing subcontractor", 1.0, "kg", "subcontractor", "Galvanizing by subcontractor"),
            _c("transport to galvanizing plant per tonne", 0.002, "t", "material", "Return haulage to the plant"),
        ],
        "classification": {"din276": "340", "masterformat": "05 05 13"},
        "tags": ["steel", "galvanizing", "subcontractor"],
    },
]
