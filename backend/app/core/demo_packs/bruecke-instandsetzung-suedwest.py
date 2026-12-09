# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
from __future__ import annotations

from app.core.demo_projects import DemoTemplate


# ---------------------------------------------------------------------------
# Demo: repair of a reinforced-concrete road bridge (concrete removal, shotcrete,
# bearings, waterproofing, caps), DIN 276 cost view, unit-price contract.
# Generic, invented client and companies; one site project of a fictional group.
# ---------------------------------------------------------------------------

TEMPLATE = DemoTemplate(
    demo_id="bruecke-instandsetzung-suedwest",
    project_name="Brückeninstandsetzung Kreisstraße (Demo)",
    project_description=(
        "Instandsetzung einer Spannbeton-Straßenbrücke über einen Bach: Betonabtrag und Spritzbeton, "
        "Auflagerwechsel, Fahrbahnübergang, Abdichtung nach ZTV-ING, neue Kappen und Geländer. "
        "Bauen unter Verkehr in zwei Phasen. Einheitspreisvertrag nach VOB/B. "
        "Auftragsvolumen ca. 2,5 Mio EUR netto. Alle Namen und Firmen sind erfunden."
    ),
    region="DACH",
    classification_standard="din276",
    currency="EUR",
    locale="de",
    address={
        "street": "Brückenweg 3",
        "city": "Beispielburg",
        "postcode": "76530",
        "country": "Germany",
        "lat": 48.763,
        "lng": 8.24,
    },
    project_code="BRU-IN-2026",
    subdivision_code="DE-BW",
    validation_rule_sets=["din276", "gaeb", "boq_quality"],
    boq_name="Leistungsverzeichnis Instandsetzung (DIN 276, GAEB)",
    boq_description="Leistungsverzeichnis Bauwerksinstandsetzung nach GAEB mit Zuordnung zu DIN 276 KG 200, 300, 500, 700.",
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
                ("100.1", "Baustelleneinrichtung, Gerüst und Einhausung", "psch", 1, 168000.00, {"din276": "211"}),
                ("100.2", "Verkehrssicherung und Umleitung, Wochenpauschale", "Wo", 52, 3800.00, {"din276": "212"}),
                ("100.3", "Bestandsaufnahme, Bauwerksprüfung nach DIN 1076", "psch", 1, 28000.00, {"din276": "213"}),
            ],
        ),
        (
            "200",
            "KG 300 - Bauwerk: Betoninstandsetzung",
            {"din276": "300"},
            [
                ("200.1", "Hochdruckwasserstrahlen Beton, Abtrag 3 cm", "m2", 2850, 48.00, {"din276": "331"}),
                ("200.2", "Bewehrung entrosten und Korrosionsschutz", "m2", 1200, 34.00, {"din276": "331"}),
                ("200.3", "Spritzbeton, Instandsetzung Überbau, d = 5 cm", "m2", 1850, 142.00, {"din276": "331"}),
                ("200.4", "Rissverpressung Epoxidharz", "m", 640, 64.00, {"din276": "331"}),
                ("200.5", "Stahlbeton Widerlager, Ergänzung C30/37 XF2 XD2", "m3", 96, 640.00, {"din276": "331"}),
                ("200.6", "Betonstahl B500B, liefern und verlegen", "t", 14.2, 1980.00, {"din276": "331"}),
                ("200.7", "Schalung Sichtbeton, Widerlager und Flügelwände", "m2", 420, 78.00, {"din276": "331"}),
                ("200.8", "Auflagerwechsel Elastomerlager, Anheben und Absetzen", "St", 12, 8400.00, {"din276": "334"}),
                ("200.9", "Fahrbahnübergang Lamellenkonstruktion erneuern", "m", 24, 3850.00, {"din276": "334"}),
            ],
        ),
        (
            "300",
            "KG 300 - Abdichtung und Belag",
            {"din276": "300"},
            [
                ("300.1", "Brückenabdichtung Flüssigkunststoff nach ZTV-ING", "m2", 1650, 96.00, {"din276": "334"}),
                ("300.2", "Gussasphalt Schutzschicht, d = 3,5 cm", "m2", 1650, 52.00, {"din276": "334"}),
                ("300.3", "Asphaltdeckschicht SMA 11 S, d = 4 cm", "m2", 1650, 31.00, {"din276": "334"}),
                ("300.4", "Kappen Ortbeton, Schalung und Bewehrung", "m", 320, 620.00, {"din276": "335"}),
                ("300.5", "Geländer Stahl, feuerverzinkt", "m", 320, 285.00, {"din276": "339"}),
                ("300.6", "Entwässerung, Ablaufleitungen und Rinnen", "psch", 1, 64000.00, {"din276": "334"}),
                ("300.7", "Beschichtung Überbauunterseite, OS-Systeme", "m2", 2400, 38.00, {"din276": "335"}),
            ],
        ),
        (
            "400",
            "KG 500 - Außenanlagen und Anschlüsse",
            {"din276": "500"},
            [
                ("400.1", "Böschungssicherung und Wiederherstellung Rampen", "m2", 900, 56.00, {"din276": "512"}),
                ("400.2", "Lärmschutz- und Leiteinrichtungen, Schutzplanken", "m", 280, 148.00, {"din276": "529"}),
            ],
        ),
        (
            "500",
            "KG 700 - Baunebenkosten",
            {"din276": "700"},
            [
                ("500.1", "Vermessung, Dokumentation, Bestandsunterlagen", "psch", 1, 24000.00, {"din276": "731"}),
                ("500.2", "Materialprüfungen Beton und Abdichtung", "psch", 1, 42000.00, {"din276": "732"}),
                ("500.3", "Regiearbeiten Stundenlohn Fachkraft", "h", 360, 62.00, {"din276": "741"}),
            ],
        ),
    ],
    markups=[
        ("Baustellengemeinkosten (BGK)", 8.0, "overhead", "direct_cost"),
        ("Allgemeine Geschäftskosten (AGK)", 7.0, "overhead", "direct_cost"),
        ("Wagnis und Gewinn (W+G)", 5.0, "profit", "direct_cost"),
        ("Umsatzsteuer 19 %", 19.0, "tax", "cumulative"),
    ],
    total_months=17,
    tender_name="Hauptlos Betoninstandsetzung",
    tender_companies=[
        ("Rheinaue Ingenieurbau GmbH", "vergabe@rheinaue-ingenieurbau.example", 0.99),
        ("Schwarzwald Betoninstandsetzung GmbH", "angebote@sw-betoninstandsetzung.example", 1.03),
        ("Brückenbau Mittelbaden", "angebote@brueckenbau-mittelbaden.example", 1.06),
    ],
    tender_packages=[
        (
            "Hauptlos Betoninstandsetzung",
            "Betonabtrag, Spritzbeton, Abdichtung, Auflager",
            "evaluating",
            [
                ("Rheinaue Ingenieurbau GmbH", "vergabe@rheinaue-ingenieurbau.example", 0.99),
                ("Schwarzwald Betoninstandsetzung GmbH", "angebote@sw-betoninstandsetzung.example", 1.03),
                ("Brückenbau Mittelbaden", "angebote@brueckenbau-mittelbaden.example", 1.06),
            ],
        ),
    ],
    schedule_activities=[
        ("Bauwerksprüfung und Instandsetzungsplanung", "2026-10-12", "2027-01-15"),
        ("Ausschreibung und Vergabe", "2027-01-04", "2027-03-12"),
        ("Baustelleneinrichtung, Gerüst, Einhausung", "2027-03-15", "2027-04-16"),
        ("Betonabtrag und Bewehrungsinstandsetzung", "2027-04-19", "2027-07-02"),
        ("Spritzbeton und Rissverpressung", "2027-06-21", "2027-08-27"),
        ("Auflagerwechsel und Fahrbahnübergang", "2027-08-02", "2027-09-24"),
        ("Abdichtung und Beläge", "2027-09-13", "2027-10-29"),
        ("Kappen und Geländer", "2027-10-04", "2027-11-26"),
        ("Beschichtung Unterseite", "2027-11-01", "2028-01-14"),
        ("Abnahme und Schlussrechnung", "2028-01-17", "2028-02-25"),
    ],
    progress_claims=(0.1, 0.3, 0.5),
    project_metadata={
        "client": "Landkreis Beispielburg (fiktiv)",
        "contract": "Einheitspreisvertrag VOB/B",
        "applicable_standards": [
            "DIN 276:2018-12",
            "VOB/A, VOB/B, VOB/C",
            "ZTV-ING",
            "DIN 1076",
            "GAEB DA XML 3.3 (X83, X84)",
        ],
        "cost_basis": "Angebotskalkulation, Preisstand 2026",
    },
)
