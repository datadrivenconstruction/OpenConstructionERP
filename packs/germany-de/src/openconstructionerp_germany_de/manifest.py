"""Build the ``PartnerPackManifest`` instance for the germany-de pack.

Kept in its own module so unit tests can import the manifest without
triggering the package ``__init__`` side-effects.
"""

from __future__ import annotations

from app.core.partner_pack.manifest import PartnerBranding, PartnerPackManifest

MANIFEST = PartnerPackManifest(
    slug="germany-de",
    partner_name="Germany Construction Pack",
    partner_url=None,
    pack_version="0.1.0",
    pack_type="country",
    description=(
        "DIN 276 cost groups, VOB/C trade structure, GAEB DA XML 3.3 exchange, "
        "HOAI 2021 fee scale, BKI cost benchmarks, EUR with 19% Umsatzsteuer. "
        "German + English UI."
    ),
    default_locale="de",
    additional_locales={},
    cwicr_regions=[
        # One German CWICR catalogue is published: Berlin. Munich has a price
        # level in the currency table but no base behind it, so declaring it
        # listed a region the install then skipped. Other metros (Munich,
        # Frankfurt, Hamburg, Cologne, Stuttgart, Dusseldorf) follow when
        # their bases are; regional factors bridge the gap meanwhile.
        "cwicr-de-berlin",
    ],
    default_currency="EUR",
    default_tax_template=None,
    default_methodology="germany",
    validation_rule_packs=[
        # DIN 276 cost group hierarchy and completeness
        "din_276",
        # GAEB DA XML exchange phases (X81 / X83 / X84 / X86)
        "gaeb_x83_x86",
        # VOB 2019 Parts A (procurement) + B (contract) + C (ATVs, DIN 18299 ff.)
        "vob_2019",
        # HOAI 2021 Honorarordnung fee structure
        "hoai_2021_fees",
        # BKI Baukosteninformationszentrum cost benchmarks
        "bki_benchmarks",
    ],
    # The engine identifiers behind the documents above. These activate the
    # DIN 276 and GAEB rule sets that the core already ships. Without them
    # the rules stay off for this pack.
    validation_rule_sets=[
        "din276",
        "gaeb",
    ],
    default_modules=[],  # empty = show all (no module hiding)
    hidden_modules=[],
    menu_recommendations=[
        {
            "module": "boq",
            "reason_key": "menu_studio.reason.de_boq",
            "reason": "Bills of quantities exchanged as GAEB DA XML 3.3 (X81 to X86).",
            "standard": "GAEB DA XML 3.3",
        },
        {
            "module": "costs",
            "reason_key": "menu_studio.reason.de_costs",
            "reason": "Cost planning by DIN 276 cost groups.",
            "standard": "DIN 276:2018-12",
        },
        {
            "module": "tendering",
            "reason_key": "menu_studio.reason.de_tendering",
            "reason": "Award procedures under VOB/A.",
            "standard": "VOB/A 2019",
        },
        {
            "module": "contracts",
            "reason_key": "menu_studio.reason.de_contracts",
            "reason": "Construction contracts under VOB/B.",
            "standard": "VOB/B 2019",
        },
        {
            "module": "validation",
            "reason_key": "menu_studio.reason.de_validation",
            "reason": "Checks against DIN 276 and GAEB rule sets.",
            "standard": "DIN 276 / GAEB",
        },
        {
            "module": "dach_pack",
            "reason_key": "menu_studio.reason.de_dach_pack",
            "reason": "DACH regional data: HOAI fees, BKI benchmarks, VOB trades.",
            "standard": "HOAI 2021",
        },
    ],
    menu_templates=[
        {
            "id": "de-general-contractor",
            "name_key": "menu_studio.template.de_general_contractor",
            "name": "General contractor, Germany",
            "for_presets": ["general_contractor", "design_build", "construction_manager"],
            "modules": [
                "dashboards",
                "projects",
                "boq",
                "costs",
                "assemblies",
                "validation",
                "takeoff",
                "schedule",
                "tasks",
                "procurement",
                "tendering",
                "contracts",
                "changeorders",
                "finance",
                "documents",
                "cde",
                "rfi",
                "meetings",
                "daily_diary",
                "inspections",
                "safety",
                "punchlist",
                "dach_pack",
            ],
        },
    ],
    menu_labels={"boq": {"de": "LV"}},
    demo_template_ids=[
        "residential-berlin",
        "office-frankfurt",
        "retail-market-heidelberg",
        "retail-market-heilbronn",
        "retail-market-karlsruhe",
    ],
    branding=PartnerBranding(
        primary_color="#000000",  # Schwarz (German flag)
        accent_color="#FFCE00",  # Gold (German flag)
        logo_path=None,  # no partner logo; the UI draws the country monogram
        favicon_path=None,
        powered_by_text=None,  # use default co-branding string
    ),
    onboarding_script_path="onboarding.yaml",
    metadata={
        "country": "DE",
        "country_name_en": "Germany",
        "country_name_de": "Deutschland",
        "classification_standard": "din276",
        "measurement_system": "metric",
        "regulator_refs": [
            "DIN 276:2018-12 (Kosten im Bauwesen)",
            "VOB/A 2019 (Vergabe- und Vertragsordnung, Vergabe)",
            "VOB/B 2019 (Vergabe- und Vertragsordnung, Vertragsbedingungen)",
            "VOB/C 2019 (Allgemeine Technische Vertragsbedingungen, DIN 18299 ff.)",
            "GAEB DA XML 3.3 (Datenaustausch, X81/X83/X84/X86)",
            "HOAI 2021 (Honorarordnung fuer Architekten und Ingenieure)",
            "AHO (Projektmanagement-Honorarleitfaden)",
            "BKI Baukosteninformationszentrum (Kostenbenchmarks)",
        ],
        "cwicr_regions_available": [
            "Berlin",
            "Munich",
        ],
        "cwicr_regions_planned": [
            "Frankfurt am Main",
            "Hamburg",
            "Cologne",
            "Stuttgart",
            "Dusseldorf",
        ],
        "support_email": "info@datadrivenconstruction.io",
        # Read by the neutral product_specs module: public clients specify product-neutrally.
        "product_specs": {
            "neutrality_rule": {
                "rule_id": "de.vob_a7_neutrality",
                "severity": "error",
                "public_only": True,
                "citation": "VOB/A 2019 §7 Abs. 2",
                "message": "Brand named without 'oder gleichwertig' on a public project (VOB/A §7(2)).",
                "suggestion": "Specify by performance, or add 'oder gleichwertig' (spec type proprietary or equal).",
            },
            "equal_wording": "oder gleichwertig",
        },
    },
)
