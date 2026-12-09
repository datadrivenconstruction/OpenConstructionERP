# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
from __future__ import annotations

from app.core.demo_projects import DemoTemplate


# ---------------------------------------------------------------------------
# Demo: sewer rehabilitation of a municipal street, open trench and liner,
# DIN 276 cost view (KG 200/520/540/700), unit-price contract per VOB/B.
# Generic, invented client and companies; one site project of a fictional
# construction group. The company name of a real customer is never stored here.
# ---------------------------------------------------------------------------

TEMPLATE = DemoTemplate(
    demo_id="kanalsanierung-suedwest",
    project_name="Kanalsanierung Ortsdurchfahrt Los 1 (Demo)",
    project_description=(
        "Sanierung des Mischwasserkanals in einer Ortsdurchfahrt: rund 1.340 m offene Bauweise "
        "DN 300 und DN 400, 1.650 m Inliner, Schachtsanierung, Hausanschlüsse und vollständige "
        "Straßenwiederherstellung. Einheitspreisvertrag nach VOB/B, Leistungsverzeichnis nach GAEB. "
        "Auftragsvolumen ca. 2,7 Mio EUR netto. Alle Namen und Firmen sind erfunden."
    ),
    region="DACH",
    classification_standard="din276",
    currency="EUR",
    locale="de",
    address={
        "street": "Hauptstraße 1",
        "city": "Musterstadt",
        "postcode": "76437",
        "country": "Germany",
        "lat": 48.858,
        "lng": 8.203,
    },
    project_code="KAN-L1-2026",
    subdivision_code="DE-BW",
    validation_rule_sets=["din276", "gaeb", "boq_quality"],
    boq_name="Leistungsverzeichnis Los 1 (DIN 276, GAEB)",
    boq_description="Leistungsverzeichnis Kanalsanierung nach GAEB mit Zuordnung zu DIN 276 KG 200, 520, 540, 700.",
    boq_metadata={
        "standard": "DIN 276:2018-12",
        "phase": "Ausschreibung / Angebotskalkulation",
        "base_date": "2026-Q4",
        "price_level": "Baden-Württemberg 2026",
    },
    sections=[
        (
            "100",
            "KG 200 - Herrichten und Erschließen",
            {"din276": "200"},
            [
                (
                    "100.1",
                    "Baustelleneinrichtung und -räumung, Verkehrssicherung",
                    "psch",
                    1,
                    86000.00,
                    {"din276": "211"},
                ),
                ("100.2", "Bestandsaufnahme Kanal, TV-Inspektion nach DWA-M 149", "m", 3800, 6.80, {"din276": "212"}),
                (
                    "100.3",
                    "Wasserhaltung und Provisorium Schmutzwasser (Überpumpung)",
                    "psch",
                    1,
                    74000.00,
                    {"din276": "212"},
                ),
                ("100.4", "Aufbruch Asphalt- und Betonbefestigung", "m2", 5200, 11.50, {"din276": "213"}),
            ],
        ),
        (
            "200",
            "KG 540 - Technische Anlagen: Entwässerung, Kanalbau",
            {"din276": "540"},
            [
                ("200.1", "Grabenaushub, Bodenklasse 3-5, mit Verbau", "m3", 4800, 24.50, {"din276": "541"}),
                ("200.2", "Kanalrohre Steinzeug DN 300, Rohrzone Sand", "m", 780, 215.00, {"din276": "541"}),
                ("200.3", "Kanalrohre Steinzeug DN 400, Rohrzone Sand", "m", 560, 268.00, {"din276": "541"}),
                ("200.4", "Kanalrohre PP DN 250 Hausanschlussleitungen", "m", 640, 142.00, {"din276": "541"}),
                (
                    "200.5",
                    "Kontrollschächte DN 1000, Fertigteil, Tiefe bis 3,5 m",
                    "St",
                    54,
                    3650.00,
                    {"din276": "541"},
                ),
                ("200.6", "Inliner (Schlauchlining) DN 300, UV-gehärtet", "m", 1650, 198.00, {"din276": "541"}),
                ("200.7", "Kurzliner-Sanierung punktuell DN 300 bis DN 400", "St", 72, 1280.00, {"din276": "541"}),
                (
                    "200.8",
                    "Schachtsanierung, Epoxid-Beschichtung und Kunststoff-Auskleidung",
                    "St",
                    38,
                    2150.00,
                    {"din276": "541"},
                ),
                ("200.9", "Hausanschluss-Wiederöffnung nach Lining, Roboter", "St", 210, 168.00, {"din276": "541"}),
                ("200.10", "Dichtheitsprüfung nach DIN EN 1610, Wasserdruck", "m", 3800, 4.20, {"din276": "541"}),
                ("200.11", "Grabenverfüllung, Verdichtung und Bodenaustausch", "m3", 4200, 32.00, {"din276": "541"}),
            ],
        ),
        (
            "300",
            "KG 520 - Befestigte Flächen: Wiederherstellung",
            {"din276": "520"},
            [
                (
                    "300.1",
                    "Frostschutzschicht 0/45, d = 40 cm, Einbau und Verdichtung",
                    "m2",
                    5200,
                    18.40,
                    {"din276": "521"},
                ),
                ("300.2", "Asphalttragschicht AC 22 T S, d = 10 cm", "m2", 5200, 24.60, {"din276": "521"}),
                ("300.3", "Asphaltdeckschicht AC 11 D S, d = 4 cm", "m2", 5200, 19.80, {"din276": "521"}),
                ("300.4", "Randeinfassungen Granit, Reihe, Rückenstütze Beton", "m", 1450, 62.00, {"din276": "522"}),
                ("300.5", "Pflasterflächen Gehweg Betonstein, Bettung Splitt", "m2", 1180, 68.00, {"din276": "523"}),
                ("300.6", "Straßenabläufe und Anschlussleitungen DN 150", "St", 64, 980.00, {"din276": "541"}),
            ],
        ),
        (
            "400",
            "KG 700 - Baunebenkosten",
            {"din276": "700"},
            [
                (
                    "400.1",
                    "Vermessung, Bestandsdokumentation, Schlussvermessung",
                    "psch",
                    1,
                    32000.00,
                    {"din276": "731"},
                ),
                (
                    "400.2",
                    "Baugrund- und Schadstoffuntersuchung Aufbruchmaterial",
                    "psch",
                    1,
                    18500.00,
                    {"din276": "732"},
                ),
                ("400.3", "Regiearbeiten Stundenlohn Fachkraft", "h", 420, 58.00, {"din276": "741"}),
            ],
        ),
    ],
    markups=[
        ("Baustellengemeinkosten (BGK)", 8.0, "overhead", "direct_cost"),
        ("Allgemeine Geschäftskosten (AGK)", 7.0, "overhead", "direct_cost"),
        ("Wagnis und Gewinn (W+G)", 5.0, "profit", "direct_cost"),
        ("Umsatzsteuer 19 %", 19.0, "tax", "cumulative"),
    ],
    total_months=14,
    tender_name="Los 1 Kanalbau und Sanierung",
    tender_companies=[
        ("Rheinaue Tiefbau GmbH", "vergabe@rheinaue-tiefbau.example", 0.98),
        ("Murgtal Kanalbau GmbH & Co. KG", "angebote@murgtal-kanalbau.example", 1.02),
        ("Südwest Rohrleitungsbau", "angebote@suedwest-rohrleitungsbau.example", 1.05),
    ],
    tender_packages=[
        (
            "Los 1 Kanalbau und Sanierung",
            "Offene Bauweise, Inliner, Schächte, Hausanschlüsse",
            "evaluating",
            [
                ("Rheinaue Tiefbau GmbH", "vergabe@rheinaue-tiefbau.example", 0.98),
                ("Murgtal Kanalbau GmbH & Co. KG", "angebote@murgtal-kanalbau.example", 1.02),
                ("Südwest Rohrleitungsbau", "angebote@suedwest-rohrleitungsbau.example", 1.05),
            ],
        ),
    ],
    schedule_activities=[
        ("Planung und Bestandsaufnahme", "2026-10-05", "2026-12-18"),
        ("Ausschreibung und Vergabe Los 1", "2026-11-16", "2027-01-29"),
        ("Baustelleneinrichtung und TV-Inspektion", "2027-02-01", "2027-02-26"),
        ("Kanalbau offene Bauweise, Abschnitt 1", "2027-03-01", "2027-05-14"),
        ("Schachtsanierung und Inliner", "2027-04-12", "2027-06-25"),
        ("Kanalbau offene Bauweise, Abschnitt 2", "2027-05-17", "2027-07-30"),
        ("Hausanschlüsse und Dichtheitsprüfung", "2027-06-28", "2027-08-27"),
        ("Straßenwiederherstellung Tragschicht", "2027-08-02", "2027-09-17"),
        ("Asphaltdeckschicht und Gehweg", "2027-09-13", "2027-10-22"),
        ("Abnahme und Schlussrechnung", "2027-10-25", "2027-11-26"),
    ],
    progress_claims=(0.15, 0.35, 0.55),
    project_metadata={
        "client": "Stadtwerke Musterstadt (fiktiv)",
        "contract": "Einheitspreisvertrag VOB/B",
        "applicable_standards": [
            "DIN 276:2018-12",
            "VOB/A, VOB/B, VOB/C (DIN 18299 ff.)",
            "GAEB DA XML 3.3 (X83, X84)",
            "DIN EN 1610",
            "DWA-A 139",
        ],
        "cost_basis": "Angebotskalkulation, Preisstand 2026",
    },
)
