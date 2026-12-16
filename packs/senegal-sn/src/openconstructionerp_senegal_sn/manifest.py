"""Build the ``PartnerPackManifest`` instance for the Senegal pack.

Kept in its own module so unit tests can import the manifest without
triggering the package ``__init__`` side-effects.

The pack holds only what is Senegalese. What the WAEMU/UEMOA and OHADA states
share (the XOF peg, the VAT directive bands, the SYSCOHADA classes, the RCCM
number shape) lives in ``app/core/country_data/uemoa_ohada.json`` and is read
through ``app.core.uemoa_ohada``, so a pack for a neighbour reuses it.
"""

from __future__ import annotations

from app.core.partner_pack.manifest import PartnerBranding, PartnerPackManifest
from app.core.uemoa_ohada import ohada_members, uemoa_members, xof_per_eur

MANIFEST = PartnerPackManifest(
    slug="senegal-sn",
    partner_name="Senegal Construction Pack",
    partner_url=None,
    pack_version="0.1.0",
    pack_type="country",
    description=(
        "Pre-configured for the Senegalese construction market: TVA at 18 percent "
        "under the Code general des impots, CFA franc (XOF) without minor unit, "
        "SYSCOHADA chart of accounts, NINEA and RCCM identifiers, DQE and BPU bills "
        "under the Code des marches publics. Shares its WAEMU/UEMOA and OHADA data "
        "with the neighbouring states. French interface."
    ),
    default_locale="fr",
    additional_locales={},
    # The Dakar cost base is in the catalogue but not published, so the pack
    # preloads no prices rather than pointing at a region that has none.
    cwicr_regions=[],
    default_currency="XOF",
    default_tax_template=None,
    default_methodology=None,
    validation_rule_packs=[
        "senegal_tva",
        "senegal_marches_publics",
        "syscohada_chart",
    ],
    validation_rule_sets=["senegal"],
    default_modules=[],
    hidden_modules=[],
    demo_template_ids=[],
    branding=PartnerBranding(
        primary_color="#00853F",  # green of the Senegalese flag
        accent_color="#FDEF42",  # yellow of the Senegalese flag
        logo_path=None,
        favicon_path=None,
        powered_by_text=None,
    ),
    onboarding_script_path="onboarding.yaml",
    metadata={
        "country": "SN",
        "country_name_en": "Senegal",
        "iso_3166_1_alpha_2": "SN",
        "measurement_system": "metric",
        "paper_size": "A4",
        "currency": {
            "code": "XOF",
            "name": "West African CFA franc",
            "minor_unit_digits": 0,
            "peg_xof_per_eur": str(xof_per_eur()),
        },
        # CLDR fr-SN conventions: decimal comma, narrow no-break space between digit groups, day first.
        "number_format": {"locale": "fr-SN", "decimal": ",", "group": "\u202f"},
        "date_format": "dd/MM/yyyy",
        "vat_standard_rate": 18.0,
        "vat_reduced_rate": 10.0,
        "vat_reduced_scope": "hotel and tourism services; construction works are taxed at the standard rate",
        # Shared with the neighbours through core data, listed here so a reader sees the family.
        "shared_regions": {
            "uemoa_members": list(uemoa_members()),
            "ohada_members": list(ohada_members()),
            "shared_data": "backend/app/core/country_data/uemoa_ohada.json",
            "accounting_template": "OHADA-SYSCOHADA",
        },
        "identifiers": {
            "ninea": "tax_registration, printed on invoices (entity_tax_ids, identifiers catalogue)",
            "rccm": "company_register, OHADA shape shared with the other treaty states",
        },
        # Practice vocabulary of francophone West African bills mapped to platform bill terms.
        "boq_terms": {
            "DQE": "bill of quantities with prices (priced BOQ)",
            "BPU": "schedule of unit rates",
            "devis estimatif": "estimate",
            "DPF": "breakdown of a lump-sum price",
            "attachement": "measurement record of work done",
            "decompte provisoire": "interim payment certificate",
            "decompte general et definitif": "final account",
            "retenue de garantie": "retention",
        },
        "regulator_refs": [
            "Code general des impots du Senegal (loi 2012-31 du 31 decembre 2012), TVA at 18 percent",
            "Directive 02/98/CM/UEMOA harmonising VAT in the WAEMU states (rate bands 15 to 20 and 5 to 10 percent)",
            "OHADA Uniform Act on Accounting Law and Financial Reporting (SYSCOHADA revised, 2017)",
            "OHADA Uniform Act on General Commercial Law (RCCM)",
            "Code des marches publics du Senegal (decree 2022-2295 of 21 December 2022); ARMP and DCMP",
            "BCEAO (parity 655.957 XOF per EUR)",
        ],
        "review_status": "unconfirmed",
        "support_email": "info@datadrivenconstruction.io",
    },
)
