# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Landscape and swimming-pool assembly templates (residential builders).

Same schema as ``templates_seed``; appended to ``ASSEMBLY_TEMPLATES`` there. Units are
imperial-neutral recipes: the factors are per unit of the assembly and are edited to
the local spec; the catalogue match supplies the prices.
"""

from __future__ import annotations

from typing import Any


def _c(query: str, factor: float, unit: str, role: str, desc: str) -> dict[str, Any]:
    return {"cost_match_query": query, "factor": factor, "unit": unit, "role": role, "description": desc}


LANDSCAPE_POOL_TEMPLATES: list[dict[str, Any]] = [
    {
        "name": "Lawn: topsoil, grading and turf per m2",
        "name_translations": {
            "de": "Rasen: Oberboden, Planum und Rollrasen je m2",
            "ru": "Газон: растительный грунт, планировка и рулонный газон, на м2",
            "es": "Césped: tierra vegetal, nivelación y tepe por m2",
        },
        "category": "landscape",
        "unit": "m2",
        "components": [
            _c("topsoil supply and spread", 0.1, "m3", "material", "Topsoil 100 mm"),
            _c("fine grading labor landscape", 0.06, "h", "labor", "Fine grading"),
            _c("rolled turf sod supply", 1.05, "m2", "material", "Sod incl. 5 percent waste"),
            _c("turf laying labor", 0.05, "h", "labor", "Laying and rolling"),
        ],
        "classification": {"din276": "510", "masterformat": "32 92 23"},
        "tags": ["landscape", "lawn", "turf", "sod"],
    },
    {
        "name": "Planting bed: soil, mulch and shrubs per m2",
        "name_translations": {
            "de": "Pflanzbeet: Substrat, Mulch und Sträucher je m2",
            "ru": "Клумба: грунт, мульча и кустарники, на м2",
            "es": "Parterre: sustrato, mantillo y arbustos por m2",
        },
        "category": "landscape",
        "unit": "m2",
        "components": [
            _c("planting soil mix supply", 0.25, "m3", "material", "Planting soil 250 mm"),
            _c("shrub container 3 gallon supply", 3.0, "pcs", "material", "Shrubs, 3 per m2"),
            _c("bark mulch supply", 0.08, "m3", "material", "Mulch 80 mm"),
            _c("landscape gardener labor planting", 0.6, "h", "labor", "Planting and mulching"),
        ],
        "classification": {"din276": "510", "masterformat": "32 93 00"},
        "tags": ["landscape", "planting", "mulch", "shrubs"],
    },
    {
        "name": "Paver patio on compacted base per m2",
        "name_translations": {
            "de": "Pflasterterrasse auf verdichtetem Unterbau je m2",
            "ru": "Мощение террасы плиткой на уплотнённом основании, на м2",
            "es": "Patio de adoquines sobre base compactada por m2",
        },
        "category": "landscape",
        "unit": "m2",
        "components": [
            _c("excavation hardscape base", 0.25, "m3", "equipment", "Excavate for base"),
            _c("crushed stone base supply", 0.2, "m3", "material", "Compacted aggregate base"),
            _c("bedding sand supply", 0.04, "m3", "material", "Bedding sand 40 mm"),
            _c("concrete paver supply", 1.05, "m2", "material", "Pavers incl. cuts"),
            _c("paver installer labor", 0.7, "h", "labor", "Laying and edge restraint"),
            _c("plate compactor hourly rate", 0.15, "h", "equipment", "Plate compactor"),
        ],
        "classification": {"din276": "520", "masterformat": "32 14 00"},
        "tags": ["landscape", "paver", "patio", "hardscape"],
    },
    {
        "name": "Concrete driveway on compacted base per m2",
        "name_translations": {
            "de": "Betoneinfahrt auf verdichtetem Unterbau je m2",
            "ru": "Бетонный подъезд на уплотнённом основании, на м2",
            "es": "Entrada de concreto sobre base compactada por m2",
        },
        "category": "landscape",
        "unit": "m2",
        "components": [
            _c("crushed rock base supply", 0.15, "m3", "material", "Compacted base rock 150 mm"),
            _c("ready-mix concrete 25 MPa supply", 0.105, "m3", "material", "Concrete 100 mm incl. 5 percent waste"),
            _c("reinforcing bar supply", 3.0, "kg", "material", "Rebar on chairs"),
            _c("concrete edge forms supply and strip", 0.35, "m", "material", "Edge forms per m2 of slab"),
            _c("concrete finisher labor driveway", 0.6, "h", "labor", "Forming, placing, finishing and curing"),
            _c("plate compactor and saw hourly rate", 0.12, "h", "equipment", "Compactor and joint saw"),
        ],
        "classification": {"din276": "530", "masterformat": "32 13 13"},
        "tags": ["landscape", "driveway", "concrete", "hardscape", "us"],
    },
    {
        "name": "Retaining wall, segmental block per m2 of face",
        "name_translations": {
            "de": "Stützmauer aus Segmentblöcken je m2 Ansichtsfläche",
            "ru": "Подпорная стенка из сегментных блоков, на м2 лицевой поверхности",
            "es": "Muro de contención de bloques segmentales por m2 de cara",
        },
        "category": "landscape",
        "unit": "m2",
        "components": [
            _c("segmental retaining wall block supply", 1.0, "m2", "material", "Wall blocks"),
            _c("crushed stone base and backfill drainage", 0.35, "m3", "material", "Base and drainage backfill"),
            _c("perforated drain pipe 100mm", 0.4, "m", "material", "Drain pipe behind wall"),
            _c("retaining wall installer labor", 1.2, "h", "labor", "Block laying"),
        ],
        "classification": {"din276": "520", "masterformat": "32 32 00"},
        "tags": ["landscape", "retaining-wall", "block"],
    },
    {
        "name": "Irrigation zone: drip and spray per zone",
        "name_translations": {
            "de": "Bewässerungszone: Tropf- und Sprühsystem je Zone",
            "ru": "Зона полива: капельный и дождевальный, за зону",
            "es": "Zona de riego: goteo y aspersión por zona",
        },
        "category": "landscape",
        "unit": "pcs",
        "components": [
            _c("irrigation valve with box", 1.0, "pcs", "material", "Zone valve"),
            _c("irrigation pipe polyethylene", 40.0, "m", "material", "Lateral pipe"),
            _c("sprinkler head pop-up", 6.0, "pcs", "material", "Spray heads"),
            _c("irrigation controller station allowance", 1.0, "pcs", "material", "Controller station"),
            _c("irrigation installer labor", 6.0, "h", "labor", "Trenching and installing"),
        ],
        "classification": {"din276": "510", "masterformat": "32 84 00"},
        "tags": ["landscape", "irrigation", "sprinkler"],
    },
    {
        "name": "Concrete (gunite) swimming pool shell per m3 of shell",
        "name_translations": {
            "de": "Schwimmbeckenrohbau Spritzbeton je m3 Beckenschale",
            "ru": "Чаша бассейна из торкрет-бетона, на м3 чаши",
            "es": "Vaso de piscina de gunita por m3 de cuenco",
        },
        "category": "pool",
        "unit": "m3",
        "components": [
            _c("pool excavation", 6.0, "m3", "equipment", "Excavation incl. haul-off"),
            _c("reinforcing steel bar", 90.0, "kg", "material", "Rebar"),
            _c("shotcrete gunite concrete", 1.0, "m3", "material", "Gunite shell"),
            _c("pool shell crew labor", 14.0, "h", "labor", "Steel, form and shoot crew"),
            _c("pool plumbing and fittings package", 0.15, "lsum", "material", "Skimmers, returns, main drain"),
        ],
        "classification": {"din276": "340", "masterformat": "13 11 00"},
        "tags": ["pool", "gunite", "shell", "excavation"],
    },
    {
        "name": "Pool interior finish and coping per m2 of water surface",
        "name_translations": {
            "de": "Beckeninnenfinish und Beckenrandstein je m2 Wasserfläche",
            "ru": "Отделка чаши бассейна и бортовой камень, на м2 зеркала воды",
            "es": "Acabado interior de piscina y coronación por m2 de lámina de agua",
        },
        "category": "pool",
        "unit": "m2",
        "components": [
            _c("pool plaster interior finish", 2.2, "m2", "material", "Interior finish"),
            _c("pool waterline tile", 0.9, "m", "material", "Waterline tile"),
            _c("pool coping stone", 0.9, "m", "material", "Coping"),
            _c("pool finisher labor", 3.0, "h", "labor", "Plaster, tile and coping"),
        ],
        "classification": {"din276": "340", "masterformat": "13 11 00"},
        "tags": ["pool", "finish", "coping", "plaster"],
    },
    {
        "name": "Pool equipment package (pump, filter, heater) per set",
        "name_translations": {
            "de": "Pooltechnik-Paket (Pumpe, Filter, Heizung) je Satz",
            "ru": "Оборудование бассейна (насос, фильтр, нагреватель), за комплект",
            "es": "Paquete de equipos de piscina (bomba, filtro, calentador) por juego",
        },
        "category": "pool",
        "unit": "pcs",
        "components": [
            _c("pool pump variable speed", 1.0, "pcs", "material", "Pump"),
            _c("pool cartridge filter", 1.0, "pcs", "material", "Filter"),
            _c("pool heater gas or heat pump", 1.0, "pcs", "material", "Heater"),
            _c("pool equipment installer labor", 10.0, "h", "labor", "Equipment pad, plumbing and start-up"),
            _c(
                "electrical subcontractor pool bonding",
                1.0,
                "lsum",
                "subcontractor",
                "Electrical and bonding by subcontractor",
            ),
        ],
        "classification": {"din276": "430", "masterformat": "13 11 00"},
        "tags": ["pool", "equipment", "pump", "filter", "heater"],
    },
]
