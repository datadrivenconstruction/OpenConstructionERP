# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
from __future__ import annotations

from app.core.demo_projects import DemoTemplate

# ---------------------------------------------------------------------------
# Partner pack: senegal-sn - Residential block, Dakar
# ---------------------------------------------------------------------------
# Senegalese residential DQE (detail quantitatif estimatif) numbered
# chapter.item. Prices are XOF (CFA franc, no minor unit) excluding TVA at 18%,
# which is the standard rate on construction works. Dakar sits on the Cap-Vert
# peninsula: sandy and lateritic ground, shallow groundwater near the coast,
# so foundations are strip or pad footings on compacted laterite fill.
# ---------------------------------------------------------------------------

TEMPLATE = DemoTemplate(
    demo_id="residential-dakar",
    project_name="Residence - Dakar Almadies",
    project_description=(
        "Residence neuve a Almadies, Dakar, composee de deux batiments de R+5 "
        "avec 96 appartements, parkings en rez-de-chaussee et locaux communs. "
        "Surface batie environ 12 000 m2. Ossature en beton arme sur fondations "
        "superficielles, remplissage en agglos. Groupe electrogene de secours "
        "et chauffe-eau solaires. Prix de marche Dakar 2026 en XOF hors TVA."
    ),
    region="SN",
    classification_standard="masterformat",
    currency="XOF",
    locale="fr",
    address={
        "street": "Route des Almadies",
        "city": "Dakar",
        "postcode": "12500",
        "country": "Senegal",
        "lat": 14.7447,
        "lng": -17.5091,
    },
    validation_rule_sets=["masterformat", "boq_quality"],
    boq_name="DQE - Residence Almadies",
    boq_description=(
        "Detail quantitatif estimatif d'une residence de 96 appartements en deux "
        "batiments R+5 a Dakar. Prix Dakar 2026 en XOF hors TVA a 18 %."
    ),
    boq_metadata={
        "standard": "DQE chapitre.article",
        "phase": "DAO",
        "base_date": "2026-T1",
        "price_level": "Dakar 2026 (XOF, hors TVA)",
    },
    sections=[
        (
            "1",
            "1 - Installation et terrassements",
            {"masterformat": "31"},
            [
                (
                    "1.1",
                    "Installation de chantier, base vie et cloture",
                    "lsum",
                    1,
                    38000000,
                    {"masterformat": "01 50 00"},
                ),
                (
                    "1.2",
                    "Debroussaillage et decapage de la terre vegetale",
                    "m2",
                    6500,
                    900,
                    {"masterformat": "31 10 00"},
                ),
                ("1.3", "Implantation et leve topographique", "lsum", 1, 4500000, {"masterformat": "01 71 23"}),
                ("1.4", "Fouilles en pleine masse", "m3", 4200, 3800, {"masterformat": "31 23 00"}),
                ("1.5", "Fouilles en rigoles et en puits", "m3", 1350, 6500, {"masterformat": "31 23 00"}),
                ("1.6", "Evacuation des terres excedentaires", "m3", 3000, 4500, {"masterformat": "31 23 00"}),
                ("1.7", "Remblai en laterite compactee", "m3", 2800, 9500, {"masterformat": "31 23 23"}),
                ("1.8", "Epuisement des eaux de fouille", "lsum", 1, 6500000, {"masterformat": "31 23 19"}),
            ],
        ),
        (
            "2",
            "2 - Infrastructure et gros oeuvre",
            {"masterformat": "03"},
            [
                ("2.1", "Beton de proprete dose a 150 kg/m3", "m3", 180, 82000, {"masterformat": "03 30 00"}),
                ("2.2", "Semelles isolees et filantes en beton arme", "m3", 780, 148000, {"masterformat": "03 30 00"}),
                ("2.3", "Longrines en beton arme", "m3", 240, 156000, {"masterformat": "03 30 00"}),
                ("2.4", "Poteaux en beton arme", "m3", 420, 172000, {"masterformat": "03 30 00"}),
                ("2.5", "Poutres en beton arme", "m3", 560, 165000, {"masterformat": "03 30 00"}),
                ("2.6", "Dalles pleines en beton arme, 20 cm", "m2", 11800, 36000, {"masterformat": "03 30 00"}),
                ("2.7", "Voiles et murs de refend en beton arme", "m3", 360, 168000, {"masterformat": "03 30 00"}),
                ("2.8", "Acier haute adherence HA 8 a HA 25", "t", 410, 1050000, {"masterformat": "03 20 00"}),
                ("2.9", "Coffrage de tous ouvrages", "m2", 24500, 9500, {"masterformat": "03 10 00"}),
                ("2.10", "Escaliers en beton arme", "m3", 96, 185000, {"masterformat": "03 30 00"}),
                ("2.11", "Dallage sur terre-plein, 12 cm", "m2", 3400, 18500, {"masterformat": "03 30 00"}),
                ("2.12", "Etancheite des fondations et soubassements", "m2", 2200, 6800, {"masterformat": "07 10 00"}),
            ],
        ),
        (
            "3",
            "3 - Maconnerie et enduits",
            {"masterformat": "04"},
            [
                ("3.1", "Maconnerie d'agglos creux de 20 cm", "m2", 7800, 9800, {"masterformat": "04 22 00"}),
                ("3.2", "Maconnerie d'agglos creux de 15 cm", "m2", 9600, 8200, {"masterformat": "04 22 00"}),
                ("3.3", "Chainages et linteaux en beton arme", "m3", 210, 175000, {"masterformat": "03 30 00"}),
                ("3.4", "Enduit au mortier de ciment exterieur", "m2", 9200, 4200, {"masterformat": "09 24 00"}),
                ("3.5", "Enduit au mortier de ciment interieur", "m2", 32000, 3500, {"masterformat": "09 24 00"}),
                ("3.6", "Acrotere en beton arme", "m", 780, 14500, {"masterformat": "03 30 00"}),
            ],
        ),
        (
            "4",
            "4 - Etancheite et couverture",
            {"masterformat": "07"},
            [
                ("4.1", "Etancheite bicouche de la terrasse", "m2", 2050, 13500, {"masterformat": "07 50 00"}),
                ("4.2", "Forme de pente en beton leger", "m2", 2050, 7200, {"masterformat": "07 50 00"}),
                ("4.3", "Protection lourde en dalles gravillonnees", "m2", 2050, 8500, {"masterformat": "07 50 00"}),
                ("4.4", "Relevés d'etancheite et joints de dilatation", "m", 640, 6500, {"masterformat": "07 50 00"}),
                ("4.5", "Descentes d'eaux pluviales en PVC", "m", 920, 5200, {"masterformat": "22 14 00"}),
                ("4.6", "Gargouilles et naissances d'eaux pluviales", "pcs", 48, 45000, {"masterformat": "22 14 00"}),
            ],
        ),
        (
            "5",
            "5 - Menuiseries",
            {"masterformat": "08"},
            [
                ("5.1", "Fenetres en aluminium avec vitrage", "m2", 2300, 78000, {"masterformat": "08 51 00"}),
                ("5.2", "Portes-fenetres coulissantes en aluminium", "m2", 760, 85000, {"masterformat": "08 51 00"}),
                ("5.3", "Portes interieures isoplanes", "pcs", 480, 98000, {"masterformat": "08 14 00"}),
                ("5.4", "Portes palieres blindees", "pcs", 96, 320000, {"masterformat": "08 11 00"}),
                ("5.5", "Persiennes et volets en aluminium", "m2", 1900, 52000, {"masterformat": "08 90 00"}),
                ("5.6", "Garde-corps metalliques de balcons", "m", 1150, 38000, {"masterformat": "05 52 00"}),
                ("5.7", "Rampes d'escalier metalliques", "m", 420, 42000, {"masterformat": "05 52 00"}),
                ("5.8", "Portail d'entree et portillon", "pcs", 2, 3800000, {"masterformat": "32 31 00"}),
            ],
        ),
        (
            "6",
            "6 - Revetements et peinture",
            {"masterformat": "09"},
            [
                (
                    "6.1",
                    "Carrelage de sol en gres cerame, appartements",
                    "m2",
                    8200,
                    16500,
                    {"masterformat": "09 30 00"},
                ),
                ("6.2", "Carrelage de sol des parties communes", "m2", 1900, 22000, {"masterformat": "09 30 00"}),
                ("6.3", "Faience murale des cuisines et salles d'eau", "m2", 4600, 14500, {"masterformat": "09 30 00"}),
                ("6.4", "Plinthes en carrelage", "m", 9800, 2400, {"masterformat": "09 30 00"}),
                ("6.5", "Faux plafond en plaques de platre", "m2", 7400, 11500, {"masterformat": "09 21 00"}),
                ("6.6", "Peinture vinylique interieure, deux couches", "m2", 32000, 2200, {"masterformat": "09 91 00"}),
                ("6.7", "Peinture exterieure pliolite", "m2", 9200, 3200, {"masterformat": "09 91 00"}),
                ("6.8", "Chape de ciment de 5 cm", "m2", 8200, 5200, {"masterformat": "03 54 00"}),
            ],
        ),
        (
            "7",
            "7 - Electricite",
            {"masterformat": "26"},
            [
                ("7.1", "Installation electrique par appartement", "pcs", 96, 1450000, {"masterformat": "26 05 00"}),
                ("7.2", "Eclairage et prises des parties communes", "lsum", 1, 24000000, {"masterformat": "26 51 00"}),
                ("7.3", "Tableau general basse tension", "pcs", 2, 9500000, {"masterformat": "26 24 00"}),
                ("7.4", "Groupe electrogene de secours 250 kVA", "pcs", 2, 38000000, {"masterformat": "26 32 00"}),
                ("7.5", "Raccordement au reseau de distribution", "lsum", 1, 18500000, {"masterformat": "26 21 00"}),
                ("7.6", "Parafoudre et mise a la terre", "lsum", 1, 7800000, {"masterformat": "26 41 00"}),
                ("7.7", "Interphone et controle d'acces", "pcs", 96, 185000, {"masterformat": "28 13 00"}),
                ("7.8", "Eclairage exterieur et parkings", "pcs", 60, 210000, {"masterformat": "26 56 00"}),
            ],
        ),
        (
            "8",
            "8 - Plomberie et equipements",
            {"masterformat": "22"},
            [
                ("8.1", "Alimentation et evacuation par appartement", "pcs", 96, 980000, {"masterformat": "22 11 00"}),
                ("8.2", "Appareils sanitaires par appartement", "pcs", 96, 620000, {"masterformat": "22 40 00"}),
                ("8.3", "Chauffe-eau solaires", "pcs", 96, 450000, {"masterformat": "22 33 00"}),
                ("8.4", "Cuve a eau enterree et surpresseur", "lsum", 1, 21000000, {"masterformat": "22 11 00"}),
                ("8.5", "Reservoir sur toiture de 20 m3", "pcs", 2, 4200000, {"masterformat": "22 12 00"}),
                ("8.6", "Fosse septique et puits perdu", "lsum", 1, 14500000, {"masterformat": "33 36 00"}),
                ("8.7", "Ascenseurs 8 personnes, 6 niveaux", "pcs", 2, 42000000, {"masterformat": "14 21 00"}),
                ("8.8", "Extincteurs et signaletique incendie", "pcs", 80, 85000, {"masterformat": "10 44 00"}),
                ("8.9", "Climatiseurs split par appartement", "pcs", 96, 520000, {"masterformat": "23 81 00"}),
            ],
        ),
        (
            "9",
            "9 - Voirie et reseaux divers",
            {"masterformat": "32"},
            [
                ("9.1", "Voirie interne en enrobe et parkings", "m2", 2600, 14500, {"masterformat": "32 12 00"}),
                ("9.2", "Pavage des cheminements pietons", "m2", 1400, 11500, {"masterformat": "32 14 00"}),
                ("9.3", "Reseau d'eaux pluviales et caniveaux", "m", 620, 21000, {"masterformat": "33 41 00"}),
                ("9.4", "Espaces verts et plantations", "m2", 1800, 3800, {"masterformat": "32 90 00"}),
                ("9.5", "Mur de cloture et portail", "m", 360, 62000, {"masterformat": "32 31 00"}),
                ("9.6", "Local gardien et poste de garde", "pcs", 1, 7500000, {"masterformat": "13 34 00"}),
            ],
        ),
    ],
    markups=[
        ("Frais generaux et installation", 14.0, "overhead", "direct_cost"),
        ("Benefice", 8.0, "profit", "cumulative"),
        ("Aleas et imprevus", 5.0, "contingency", "direct_cost"),
        ("TVA a 18 %", 18.0, "tax", "cumulative"),
    ],
    total_months=22,
    tender_name="Marche de travaux - Residence Almadies",
    tender_companies=[
        ("Entreprise Teranga Batiment", "soumission@teranga-batiment.example", 0.98),
        ("Groupe Baobab Construction", "offres@baobab-construction.example", 1.02),
        ("Societe Sahel Travaux", "soumission@sahel-travaux.example", 1.05),
    ],
    project_metadata={
        "address": "Route des Almadies, Dakar 12500",
        "client": "Promoteur prive (illustratif)",
        "gfa_m2": 12000,
        "units": 96,
        "storeys_above": 6,
        "blocks": 2,
    },
)
