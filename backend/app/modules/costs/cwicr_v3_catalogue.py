# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Registry of DDC v3 BGE-M3 catalogues - the 48-region master list.

This is the single source of truth that the ``GET /catalogues-v3/``
endpoint serves to the frontend. Each entry describes one CWICR region
DDC publishes (or plans to publish) a BGE-M3 v3 snapshot for, together
with the metadata the UI needs to render a card:

* ``region``        - canonical CWICR region id (``RU_STPETERSBURG``)
* ``country_iso``   - ISO-3166 alpha-2 / alpha-3 head, used for the
                      flag component on the frontend
* ``city``          - city / locale qualifier for the display name
* ``language``      - ISO-639-1 code (drives the
                      ``cwicr_{lang}_v3`` collection name)
* ``currency``      - ISO 4217 of the rates inside the catalogue
* ``ddc_path``      - relative path inside the DDC GitHub repo
                      (``<LANG>___DDC_CWICR/<region>_workitems_…_BGEM3_V3_DDC_CWICR.snapshot``)
* ``size_mb``       - best-effort estimated size; used so the UI can
                      warn about download cost before starting
* ``available``     - ``True`` if DDC has actually published the v3
                      snapshot today. Regions still on the v3 backlog
                      ship as ``available=False`` so the frontend can
                      grey them out with a "Coming soon" badge instead
                      of erroring on click.

How this list grows:

* DDC publishes new v3 snapshots → flip ``available`` to ``True`` and
  fill in the real ``size_mb``. A nightly probe job is on the v4
  backlog; for now this is a manual, intentional curation.
* New regions enter CWICR (e.g. an Ireland catalogue) → add a row,
  mirror in :mod:`region_language` so the language collection routes,
  ship.

The registry is intentionally *not* derived from
:mod:`region_language` - that table grows for any catalogue someone
loads (BYO third-party rates, alias rows, deprecated cities) and we
don't want every alias to surface as a downloadable card on /setup.
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class CwicrV3Catalogue:
    """One row in the v3 catalogue registry. Frozen so callers can't mutate."""

    region: str
    country_iso: str
    city: str
    language: str
    currency: str
    ddc_path: str
    size_mb: int
    available: bool

    @property
    def collection(self) -> str:
        """Target Qdrant collection - the search-time name."""
        return f"cwicr_{self.language}_v3"

    @property
    def default_classification_standard(self) -> str:
        """The classification standard this catalogue's country reads.

        This used to be a stored field, hand-written on each row, and it
        was one of six copies of the same mapping in the tree. It said
        MasterFormat for Australia, India and South Africa while the match
        pipeline said NRM, and thirty-three of the forty-eight rows
        carried a value while fifteen carried nothing, so a country could
        be in the catalogue and still have no standard to fall back on.

        It is derived now, from the one table in
        :mod:`app.core.classification_registry`, keyed on the country the
        row already declares. A row cannot disagree with the registry
        because it no longer holds an opinion of its own.

        Returns:
            The standard slug, or an empty string if the registry names
            no standard for this row's country.
        """
        from app.core.classification_registry import standard_for_country

        return standard_for_country(self.country_iso) or ""


# ── Master list ──────────────────────────────────────────────────────────
#
# Order: alphabetical by ``region`` - the UI sorts by ``country_iso`` /
# language anyway, but a stable backend order keeps diffs readable.
#
# ``size_mb`` is an estimate and reads as one in the UI, "~XXX MB
# expected". Forty-four rows carry 420 and three carry 415, against
# actuals between 380 and 416, and writing the real thirty-one figures in
# here by hand would rebuild the mirror this module has just stopped
# keeping. MN is the exception because it is the only row that departs
# from the ~400 MB norm, which is the whole reason it carries a figure of
# its own, and a number whose job is to warn about a near-gigabyte
# download had better be right: 874 is what HF serves.


CWICR_V3_CATALOGUES: tuple[CwicrV3Catalogue, ...] = (
    # ── German-speaking (DACH) ────────────────────────────────────────
    CwicrV3Catalogue(
        region="DE_BERLIN",
        country_iso="DE",
        city="Berlin",
        language="de",
        currency="EUR",
        ddc_path="DE___DDC_CWICR/DE_BERLIN_workitems_costs_resources_EMBEDDINGS_BGEM3_V3_DDC_CWICR.snapshot",
        size_mb=420,
        available=False,
    ),
    CwicrV3Catalogue(
        region="DE_MUNICH",
        country_iso="DE",
        city="Munich",
        language="de",
        currency="EUR",
        ddc_path="DE___DDC_CWICR/DE_MUNICH_workitems_costs_resources_EMBEDDINGS_BGEM3_V3_DDC_CWICR.snapshot",
        size_mb=420,
        available=False,
    ),
    CwicrV3Catalogue(
        region="AT_VIENNA",
        country_iso="AT",
        city="Vienna",
        language="de",
        currency="EUR",
        ddc_path="AT___DDC_CWICR/AT_VIENNA_workitems_costs_resources_EMBEDDINGS_BGEM3_V3_DDC_CWICR.snapshot",
        size_mb=420,
        available=False,
    ),
    CwicrV3Catalogue(
        region="CH_ZURICH",
        country_iso="CH",
        city="Zurich",
        language="de",
        currency="CHF",
        ddc_path="CH___DDC_CWICR/CH_ZURICH_workitems_costs_resources_EMBEDDINGS_BGEM3_V3_DDC_CWICR.snapshot",
        size_mb=420,
        available=False,
    ),
    # ── English-speaking ─────────────────────────────────────────────
    CwicrV3Catalogue(
        region="USA_USD",
        country_iso="US",
        city="National (USD)",
        language="en",
        currency="USD",
        ddc_path="EN___DDC_CWICR/USA_USD_workitems_costs_resources_EMBEDDINGS_BGEM3_V3_DDC_CWICR.snapshot",
        size_mb=420,
        available=False,
    ),
    CwicrV3Catalogue(
        region="GB_LONDON",
        country_iso="GB",
        city="London",
        language="en",
        currency="GBP",
        ddc_path="EN___DDC_CWICR/GB_LONDON_workitems_costs_resources_EMBEDDINGS_BGEM3_V3_DDC_CWICR.snapshot",
        size_mb=420,
        available=False,
    ),
    CwicrV3Catalogue(
        region="CA_TORONTO",
        country_iso="CA",
        city="Toronto",
        language="en",
        currency="CAD",
        # DDC publishes this snapshot under the legacy `ENG_TORONTO_*`
        # filename (region_language treats ENG_TORONTO as an alias for
        # CA_TORONTO). Pulls the real file from GitHub LFS; the row stays
        # keyed to CA_TORONTO so cwicr_en_v3 routing is unchanged.
        ddc_path="EN___DDC_CWICR/ENG_TORONTO_workitems_costs_resources_EMBEDDINGS_BGEM3_V3_DDC_CWICR.snapshot",
        size_mb=415,
        available=True,
    ),
    CwicrV3Catalogue(
        region="AU_SYDNEY",
        country_iso="AU",
        city="Sydney",
        language="en",
        currency="AUD",
        ddc_path="EN___DDC_CWICR/AU_SYDNEY_workitems_costs_resources_EMBEDDINGS_BGEM3_V3_DDC_CWICR.snapshot",
        size_mb=420,
        available=False,
    ),
    CwicrV3Catalogue(
        region="IN_MUMBAI",
        country_iso="IN",
        city="Mumbai",
        language="en",
        currency="INR",
        ddc_path="EN___DDC_CWICR/IN_MUMBAI_workitems_costs_resources_EMBEDDINGS_BGEM3_V3_DDC_CWICR.snapshot",
        size_mb=420,
        available=False,
    ),
    CwicrV3Catalogue(
        region="NG_LAGOS",
        country_iso="NG",
        city="Lagos",
        language="en",
        currency="NGN",
        ddc_path="EN___DDC_CWICR/NG_LAGOS_workitems_costs_resources_EMBEDDINGS_BGEM3_V3_DDC_CWICR.snapshot",
        size_mb=420,
        available=False,
    ),
    CwicrV3Catalogue(
        region="ZA_JOHANNESBURG",
        country_iso="ZA",
        city="Johannesburg",
        language="en",
        currency="ZAR",
        ddc_path="EN___DDC_CWICR/ZA_JOHANNESBURG_workitems_costs_resources_EMBEDDINGS_BGEM3_V3_DDC_CWICR.snapshot",
        size_mb=420,
        available=False,
    ),
    CwicrV3Catalogue(
        region="KE_NAIROBI",
        country_iso="KE",
        city="Nairobi",
        language="en",
        currency="KES",
        ddc_path="EN___DDC_CWICR/KE_NAIROBI_workitems_costs_resources_EMBEDDINGS_BGEM3_V3_DDC_CWICR.snapshot",
        size_mb=420,
        available=False,
    ),
    CwicrV3Catalogue(
        region="GH_ACCRA",
        country_iso="GH",
        city="Accra",
        language="en",
        currency="GHS",
        ddc_path="EN___DDC_CWICR/GH_ACCRA_workitems_costs_resources_EMBEDDINGS_BGEM3_V3_DDC_CWICR.snapshot",
        size_mb=420,
        available=False,
    ),
    CwicrV3Catalogue(
        region="UG_KAMPALA",
        country_iso="UG",
        city="Kampala",
        language="en",
        currency="UGX",
        ddc_path="EN___DDC_CWICR/UG_KAMPALA_workitems_costs_resources_EMBEDDINGS_BGEM3_V3_DDC_CWICR.snapshot",
        size_mb=420,
        available=False,
    ),
    CwicrV3Catalogue(
        region="TZ_DARESSALAAM",
        country_iso="TZ",
        city="Dar es Salaam",
        language="en",
        currency="TZS",
        ddc_path="EN___DDC_CWICR/TZ_DARESSALAAM_workitems_costs_resources_EMBEDDINGS_BGEM3_V3_DDC_CWICR.snapshot",
        size_mb=420,
        available=False,
    ),
    # ── Romance ──────────────────────────────────────────────────────
    CwicrV3Catalogue(
        region="FR_PARIS",
        country_iso="FR",
        city="Paris",
        language="fr",
        currency="EUR",
        ddc_path="FR___DDC_CWICR/FR_PARIS_workitems_costs_resources_EMBEDDINGS_BGEM3_V3_DDC_CWICR.snapshot",
        size_mb=420,
        available=False,
    ),
    CwicrV3Catalogue(
        region="SN_DAKAR",
        country_iso="SN",
        city="Dakar",
        language="fr",
        currency="XOF",
        ddc_path="FR___DDC_CWICR/SN_DAKAR_workitems_costs_resources_EMBEDDINGS_BGEM3_V3_DDC_CWICR.snapshot",
        size_mb=420,
        available=False,
    ),
    CwicrV3Catalogue(
        region="CI_ABIDJAN",
        country_iso="CI",
        city="Abidjan",
        language="fr",
        currency="XOF",
        ddc_path="FR___DDC_CWICR/CI_ABIDJAN_workitems_costs_resources_EMBEDDINGS_BGEM3_V3_DDC_CWICR.snapshot",
        size_mb=420,
        available=False,
    ),
    CwicrV3Catalogue(
        region="CM_DOUALA",
        country_iso="CM",
        city="Douala",
        language="fr",
        currency="XAF",
        ddc_path="FR___DDC_CWICR/CM_DOUALA_workitems_costs_resources_EMBEDDINGS_BGEM3_V3_DDC_CWICR.snapshot",
        size_mb=420,
        available=False,
    ),
    CwicrV3Catalogue(
        region="ES_MADRID",
        country_iso="ES",
        city="Madrid",
        language="es",
        currency="EUR",
        ddc_path="ES___DDC_CWICR/ES_MADRID_workitems_costs_resources_EMBEDDINGS_BGEM3_V3_DDC_CWICR.snapshot",
        size_mb=420,
        available=False,
    ),
    CwicrV3Catalogue(
        region="IT_ROME",
        country_iso="IT",
        city="Rome",
        language="it",
        currency="EUR",
        ddc_path="IT___DDC_CWICR/IT_ROME_workitems_costs_resources_EMBEDDINGS_BGEM3_V3_DDC_CWICR.snapshot",
        size_mb=420,
        available=False,
    ),
    CwicrV3Catalogue(
        region="PT_LISBON",
        country_iso="PT",
        city="Lisbon",
        language="pt",
        currency="EUR",
        ddc_path="PT___DDC_CWICR/PT_LISBON_workitems_costs_resources_EMBEDDINGS_BGEM3_V3_DDC_CWICR.snapshot",
        size_mb=420,
        available=False,
    ),
    CwicrV3Catalogue(
        region="BR_SAOPAULO",
        country_iso="BR",
        city="São Paulo",
        language="pt",
        currency="BRL",
        ddc_path="PT___DDC_CWICR/BR_SAOPAULO_workitems_costs_resources_EMBEDDINGS_BGEM3_V3_DDC_CWICR.snapshot",
        size_mb=420,
        available=False,
        # Brazil's de-facto reference cost base is Caixa/IBGE SINAPI; pin it
        # so a project that picks the São Paulo catalogue without an explicit
        # standard still gets the right validation pack at import time.
    ),
    CwicrV3Catalogue(
        region="AO_LUANDA",
        country_iso="AO",
        city="Luanda",
        language="pt",
        currency="AOA",
        ddc_path="PT___DDC_CWICR/AO_LUANDA_workitems_costs_resources_EMBEDDINGS_BGEM3_V3_DDC_CWICR.snapshot",
        size_mb=420,
        available=False,
    ),
    CwicrV3Catalogue(
        region="MX_MEXICO",
        country_iso="MX",
        city="Mexico City",
        language="es",
        currency="MXN",
        ddc_path="ES___DDC_CWICR/MX_MEXICO_workitems_costs_resources_EMBEDDINGS_BGEM3_V3_DDC_CWICR.snapshot",
        size_mb=420,
        available=False,
    ),
    CwicrV3Catalogue(
        region="AR_BUENOSAIRES",
        country_iso="AR",
        city="Buenos Aires",
        language="es",
        currency="ARS",
        ddc_path="ES___DDC_CWICR/AR_BUENOSAIRES_workitems_costs_resources_EMBEDDINGS_BGEM3_V3_DDC_CWICR.snapshot",
        size_mb=420,
        available=False,
    ),
    # ── Slavic / CIS ─────────────────────────────────────────────────
    CwicrV3Catalogue(
        region="RU_STPETERSBURG",
        country_iso="RU",
        city="St. Petersburg",
        language="ru",
        currency="RUB",
        ddc_path="RU___DDC_CWICR/RU_STPETERSBURG_workitems_costs_resources_EMBEDDINGS_BGEM3_V3_DDC_CWICR.snapshot",
        size_mb=415,
        available=True,
    ),
    CwicrV3Catalogue(
        region="RU_MOSCOW",
        country_iso="RU",
        city="Moscow",
        language="ru",
        currency="RUB",
        ddc_path="RU___DDC_CWICR/RU_MOSCOW_workitems_costs_resources_EMBEDDINGS_BGEM3_V3_DDC_CWICR.snapshot",
        size_mb=415,
        available=False,
    ),
    CwicrV3Catalogue(
        region="PL_WARSAW",
        country_iso="PL",
        city="Warsaw",
        language="pl",
        currency="PLN",
        ddc_path="PL___DDC_CWICR/PL_WARSAW_workitems_costs_resources_EMBEDDINGS_BGEM3_V3_DDC_CWICR.snapshot",
        size_mb=420,
        available=False,
    ),
    CwicrV3Catalogue(
        region="CZ_PRAGUE",
        country_iso="CZ",
        city="Prague",
        language="cs",
        currency="CZK",
        ddc_path="CZ___DDC_CWICR/CZ_PRAGUE_workitems_costs_resources_EMBEDDINGS_BGEM3_V3_DDC_CWICR.snapshot",
        size_mb=420,
        available=False,
    ),
    CwicrV3Catalogue(
        region="RO_BUCHAREST",
        country_iso="RO",
        city="Bucharest",
        language="ro",
        currency="RON",
        ddc_path="RO___DDC_CWICR/RO_BUCHAREST_workitems_costs_resources_EMBEDDINGS_BGEM3_V3_DDC_CWICR.snapshot",
        size_mb=420,
        available=False,
    ),
    # ── Benelux / Nordic ─────────────────────────────────────────────
    CwicrV3Catalogue(
        region="NL_AMSTERDAM",
        country_iso="NL",
        city="Amsterdam",
        language="nl",
        currency="EUR",
        ddc_path="NL___DDC_CWICR/NL_AMSTERDAM_workitems_costs_resources_EMBEDDINGS_BGEM3_V3_DDC_CWICR.snapshot",
        size_mb=420,
        available=False,
    ),
    CwicrV3Catalogue(
        region="SV_STOCKHOLM",
        country_iso="SE",
        city="Stockholm",
        language="sv",
        currency="SEK",
        ddc_path="SV___DDC_CWICR/SV_STOCKHOLM_workitems_costs_resources_EMBEDDINGS_BGEM3_V3_DDC_CWICR.snapshot",
        size_mb=420,
        available=False,
    ),
    # ── Asia / MENA ──────────────────────────────────────────────────
    CwicrV3Catalogue(
        region="ZH_SHANGHAI",
        country_iso="CN",
        city="Shanghai",
        language="zh",
        currency="CNY",
        ddc_path="ZH___DDC_CWICR/ZH_SHANGHAI_workitems_costs_resources_EMBEDDINGS_BGEM3_V3_DDC_CWICR.snapshot",
        size_mb=420,
        available=False,
    ),
    CwicrV3Catalogue(
        region="JP_TOKYO",
        country_iso="JP",
        city="Tokyo",
        language="ja",
        currency="JPY",
        ddc_path="JA___DDC_CWICR/JP_TOKYO_workitems_costs_resources_EMBEDDINGS_BGEM3_V3_DDC_CWICR.snapshot",
        size_mb=420,
        available=False,
    ),
    CwicrV3Catalogue(
        region="KR_SEOUL",
        country_iso="KR",
        city="Seoul",
        language="ko",
        currency="KRW",
        ddc_path="KO___DDC_CWICR/KR_SEOUL_workitems_costs_resources_EMBEDDINGS_BGEM3_V3_DDC_CWICR.snapshot",
        size_mb=420,
        available=False,
    ),
    CwicrV3Catalogue(
        region="TR_ISTANBUL",
        country_iso="TR",
        city="Istanbul",
        language="tr",
        currency="TRY",
        ddc_path="TR___DDC_CWICR/TR_ISTANBUL_workitems_costs_resources_EMBEDDINGS_BGEM3_V3_DDC_CWICR.snapshot",
        size_mb=420,
        available=False,
    ),
    CwicrV3Catalogue(
        region="AE_DUBAI",
        country_iso="AE",
        city="Dubai",
        language="ar",
        currency="AED",
        ddc_path="AR___DDC_CWICR/AE_DUBAI_workitems_costs_resources_EMBEDDINGS_BGEM3_V3_DDC_CWICR.snapshot",
        size_mb=420,
        available=False,
    ),
    CwicrV3Catalogue(
        region="MA_CASABLANCA",
        country_iso="MA",
        city="Casablanca",
        language="ar",
        currency="MAD",
        ddc_path="AR___DDC_CWICR/MA_CASABLANCA_workitems_costs_resources_EMBEDDINGS_BGEM3_V3_DDC_CWICR.snapshot",
        size_mb=420,
        available=False,
    ),
    CwicrV3Catalogue(
        region="EG_CAIRO",
        country_iso="EG",
        city="Cairo",
        language="ar",
        currency="EGP",
        ddc_path="AR___DDC_CWICR/EG_CAIRO_workitems_costs_resources_EMBEDDINGS_BGEM3_V3_DDC_CWICR.snapshot",
        size_mb=420,
        available=False,
    ),
    CwicrV3Catalogue(
        region="TN_TUNIS",
        country_iso="TN",
        city="Tunis",
        language="ar",
        currency="TND",
        ddc_path="AR___DDC_CWICR/TN_TUNIS_workitems_costs_resources_EMBEDDINGS_BGEM3_V3_DDC_CWICR.snapshot",
        size_mb=420,
        available=False,
    ),
    CwicrV3Catalogue(
        region="ID_JAKARTA",
        country_iso="ID",
        city="Jakarta",
        language="id",
        currency="IDR",
        ddc_path="ID___DDC_CWICR/ID_JAKARTA_workitems_costs_resources_EMBEDDINGS_BGEM3_V3_DDC_CWICR.snapshot",
        size_mb=420,
        available=False,
    ),
    # ── Newly published on HF 2026-05-14 ────────────────────────────────
    # All six rows below are flipped to ``available=True`` via the
    # ``_HF_PUBLISHED`` mapping after construction, so the ``ddc_path``
    # here is the legacy GitHub path used for documentation only.
    CwicrV3Catalogue(
        region="MN_ULAANBAATAR",
        country_iso="MN",
        city="Ulaanbaatar",
        language="mn",
        currency="MNT",
        ddc_path="MN___DDC_CWICR/MN_ULAANBAATAR_workitems_costs_resources_EMBEDDINGS_BGEM3_V3_DDC_CWICR.snapshot",
        size_mb=874,
        available=False,
    ),
    CwicrV3Catalogue(
        region="BG_SOFIA",
        country_iso="BG",
        city="Sofia",
        language="bg",
        currency="BGN",
        ddc_path="BG___DDC_CWICR/BG_SOFIA_workitems_costs_resources_EMBEDDINGS_BGEM3_V3_DDC_CWICR.snapshot",
        size_mb=420,
        available=False,
    ),
    CwicrV3Catalogue(
        region="HR_ZAGREB",
        country_iso="HR",
        city="Zagreb",
        language="hr",
        currency="EUR",
        ddc_path="HR___DDC_CWICR/HR_ZAGREB_workitems_costs_resources_EMBEDDINGS_BGEM3_V3_DDC_CWICR.snapshot",
        size_mb=420,
        available=False,
    ),
    CwicrV3Catalogue(
        region="NZ_AUCKLAND",
        country_iso="NZ",
        city="Auckland",
        language="en",
        currency="NZD",
        ddc_path="NZ___DDC_CWICR/NZ_AUCKLAND_workitems_costs_resources_EMBEDDINGS_BGEM3_V3_DDC_CWICR.snapshot",
        size_mb=420,
        available=False,
    ),
    CwicrV3Catalogue(
        region="TH_BANGKOK",
        country_iso="TH",
        city="Bangkok",
        language="th",
        currency="THB",
        ddc_path="TH___DDC_CWICR/TH_BANGKOK_workitems_costs_resources_EMBEDDINGS_BGEM3_V3_DDC_CWICR.snapshot",
        size_mb=420,
        available=False,
    ),
    CwicrV3Catalogue(
        region="VI_HANOI",
        country_iso="VN",
        city="Hanoi",
        language="vi",
        currency="VND",
        ddc_path="VI___DDC_CWICR/VI_HANOI_workitems_costs_resources_EMBEDDINGS_BGEM3_V3_DDC_CWICR.snapshot",
        size_mb=420,
        available=False,
    ),
    # ── Eight national bases (base_registry._NATIONAL_FAMILIES) ──────────
    # Built from each base's home parquet by reindex_cwicr_vectors --unified,
    # one snapshot per base; size_mb is estimated at ~8.5 KB a point until measured.
    *(
        CwicrV3Catalogue(
            region=region,
            country_iso=iso,
            city="National" if city is None else city,
            language=lang,
            currency=cur,
            ddc_path=f"{lang.upper()}___DDC_CWICR/{region}_workitems_costs_resources_EMBEDDINGS_BGEM3_V3_DDC_CWICR.snapshot",
            size_mb=size_mb,
            available=False,
        )
        for region, iso, city, lang, cur, size_mb in (
            ("ZH_CHINA", "CN", None, "zh", "CNY", 95),
            ("TR_NATIONAL", "TR", None, "tr", "TRY", 190),
            ("BR_NATIONAL", "BR", None, "pt", "BRL", 85),
            ("ES_ANDALUCIA", "ES", "Andalucia", "es", "EUR", 55),
            ("IT_TOSCANA", "IT", "Toscana", "it", "EUR", 50),
            ("GR_NATIONAL", "GR", None, "el", "EUR", 25),
            ("VN_NATIONAL", "VN", None, "vi", "VND", 40),
            ("ID_NATIONAL", "ID", None, "id", "IDR", 25),
        )
    ),
)


# ── HuggingFace overrides ─────────────────────────────────────────────────
#
# DDC publishes the production v3 BGE-M3 snapshots on HF dataset
# `DataDrivenConstruction/cwicr-vector-db-bgem3-v3`. Folder layout uses
# 2-letter language/locale codes; some filenames use legacy region IDs that
# differ from our internal ``region`` keys (e.g. our CA_TORONTO maps to
# the legacy ENG_TORONTO file). Where DDC publishes only one snapshot per
# language, every region in that language family reuses it - same pattern
# as PT_LISBON sharing PT_SAOPAULO. Cross-locale BGE-M3 embeddings make
# the lexical drift (e.g. "vidrio templado" vs "cristal") tolerable; pricing
# differences are folded in by the FX layer at match time.
HF_CWICR_DATASET = "DataDrivenConstruction/cwicr-vector-db-bgem3-v3"
HF_CWICR_BASE_URL = f"https://huggingface.co/datasets/{HF_CWICR_DATASET}/resolve/main"

_HF_PUBLISHED: dict[str, tuple[str, str]] = {
    # internal region id -> (hf_folder, hf_filename_stem)
    "AE_DUBAI": ("AR", "AR_DUBAI"),
    "MA_CASABLANCA": ("AR", "AR_DUBAI"),
    "EG_CAIRO": ("AR", "AR_DUBAI"),
    "TN_TUNIS": ("AR", "AR_DUBAI"),
    "AU_SYDNEY": ("AU", "AU_SYDNEY"),
    "CZ_PRAGUE": ("CS", "CS_PRAGUE"),
    "DE_BERLIN": ("DE", "DE_BERLIN"),
    "DE_MUNICH": ("DE", "DE_BERLIN"),
    "AT_VIENNA": ("DE", "DE_BERLIN"),
    "CH_ZURICH": ("DE", "DE_BERLIN"),
    "CA_TORONTO": ("EN", "ENG_TORONTO"),
    "KE_NAIROBI": ("EN", "ENG_TORONTO"),
    "GH_ACCRA": ("EN", "ENG_TORONTO"),
    "UG_KAMPALA": ("EN", "ENG_TORONTO"),
    "TZ_DARESSALAAM": ("EN", "ENG_TORONTO"),
    "ES_MADRID": ("ES", "SP_BARCELONA"),
    "AR_BUENOSAIRES": ("ES", "SP_BARCELONA"),
    "FR_PARIS": ("FR", "FR_PARIS"),
    "SN_DAKAR": ("FR", "FR_PARIS"),
    "CI_ABIDJAN": ("FR", "FR_PARIS"),
    "CM_DOUALA": ("FR", "FR_PARIS"),
    "IN_MUMBAI": ("HI", "HI_MUMBAI"),
    "ID_JAKARTA": ("ID", "ID_JAKARTA"),
    "IT_ROME": ("IT", "IT_ROME"),
    "JP_TOKYO": ("JA", "JA_TOKYO"),
    "KR_SEOUL": ("KO", "KO_SEOUL"),
    "MX_MEXICO": ("MX", "MX_MEXICOCITY"),
    "NG_LAGOS": ("NG", "NG_LAGOS"),
    "NL_AMSTERDAM": ("NL", "NL_AMSTERDAM"),
    "PL_WARSAW": ("PL", "PL_WARSAW"),
    "BR_SAOPAULO": ("PT", "PT_SAOPAULO"),
    "PT_LISBON": ("PT", "PT_SAOPAULO"),
    "AO_LUANDA": ("PT", "PT_SAOPAULO"),
    "RO_BUCHAREST": ("RO", "RO_BUCHAREST"),
    "RU_STPETERSBURG": ("RU", "RU_STPETERSBURG"),
    "RU_MOSCOW": ("RU", "RU_STPETERSBURG"),
    "SV_STOCKHOLM": ("SV", "SV_STOCKHOLM"),
    "GB_LONDON": ("UK", "UK_GBP"),
    "USA_USD": ("US", "USA_USD"),
    "ZA_JOHANNESBURG": ("ZA", "ZA_JOHANNESBURG"),
    # Published 2026-05-11 with the batch above. Both were left out when the
    # mapping was first written, so the cards read "coming soon" for months
    # while the files were live. These are the global-market catalogues, and
    # the rows carry their own ids: they used to be filed under ZH_CHINA and
    # TR_NATIONAL, the national Dinge and Birim Fiyat bases, which are
    # different catalogues with no published snapshot of their own.
    "ZH_SHANGHAI": ("ZH", "ZH_SHANGHAI"),
    "TR_ISTANBUL": ("TR", "TR_ISTANBUL"),
    # Newly published 2026-05-14 - folder/stem match the HF tree directly.
    "MN_ULAANBAATAR": ("MN", "MN_ULAANBAATAR"),
    "BG_SOFIA": ("BG", "BG_SOFIA"),
    "HR_ZAGREB": ("HR", "HR_ZAGREB"),
    "NZ_AUCKLAND": ("NZ", "NZ_AUCKLAND"),
    "TH_BANGKOK": ("TH", "TH_BANGKOK"),
    "VI_HANOI": ("VI", "VI_HANOI"),
    # National bases: one snapshot each, stem = own region id, never shared
    # with a global market. Must be uploaded to the dataset before this ships.
    "ZH_CHINA": ("ZH", "ZH_CHINA"),
    "TR_NATIONAL": ("TR", "TR_NATIONAL"),
    "BR_NATIONAL": ("PT", "BR_NATIONAL"),
    "ES_ANDALUCIA": ("ES", "ES_ANDALUCIA"),
    "IT_TOSCANA": ("IT", "IT_TOSCANA"),
    "GR_NATIONAL": ("EL", "GR_NATIONAL"),
    "VN_NATIONAL": ("VI", "VN_NATIONAL"),
    "ID_NATIONAL": ("ID", "ID_NATIONAL"),
}


def _apply_hf_overrides(
    entries: tuple[CwicrV3Catalogue, ...],
) -> tuple[CwicrV3Catalogue, ...]:
    """Rewrite ddc_path + available=True for catalogues HF actually hosts.

    Frozen dataclass means a new tuple of replaced rows is built; entries
    not in ``_HF_PUBLISHED`` pass through unchanged (still ``available=False``,
    still pointing at their legacy GitHub path).
    """

    out: list[CwicrV3Catalogue] = []
    for cat in entries:
        hf = _HF_PUBLISHED.get(cat.region)
        if hf is None:
            out.append(cat)
            continue
        folder, stem = hf
        out.append(
            dataclasses.replace(
                cat,
                ddc_path=(f"{folder}/{stem}_workitems_costs_resources_EMBEDDINGS_BGEM3_V3_DDC_CWICR.snapshot"),
                available=True,
            )
        )
    return tuple(out)


CWICR_V3_CATALOGUES = _apply_hf_overrides(CWICR_V3_CATALOGUES)


# Only renames belong here. ZH_SHANGHAI and TR_ISTANBUL used to point at
# ZH_CHINA and TR_NATIONAL, as though each pair were one base under two names;
# they are separate bases (see 9bcc6bc03), and the national ones have no v3
# snapshot, so asking for one finds nothing rather than the other catalogue.
_REGION_ALIASES: dict[str, str] = {
    "CN_SHANGHAI": "ZH_SHANGHAI",
}


def get_catalogue(region: str) -> CwicrV3Catalogue | None:
    """Return the registry entry for ``region`` or ``None`` if unknown.

    Lookup is case-insensitive and follows only explicit compatibility
    aliases for region ids that were renamed to canonical product ids.
    """

    if not region:
        return None
    key = _REGION_ALIASES.get(region.strip().upper(), region.strip().upper())
    for cat in CWICR_V3_CATALOGUES:
        if cat.region == key:
            return cat
    return None


def catalogue_positions(region: str) -> tuple[str, int]:
    """``(base_key, positions)`` of the cost base a catalogue row is built from.

    A national base is its own catalogue. Every other row is a market of the
    one global catalogue, repriced and translated, so they all share its key.
    """
    from app.modules.costs import base_registry

    if base_registry.is_national_region(region):
        fam = base_registry.family_by_region(region)
        if fam is not None:
            return fam.key, fam.variants[0].positions
    glob = base_registry.BASE_FAMILIES[0]
    return glob.key, glob.variants[0].positions


def total_positions(regions: Any = None) -> int:
    """Distinct positions across the bases behind ``regions`` (default: every row).

    Counts each base once, so thirty global markets add 55,719, not thirty times it.
    """
    seen: dict[str, int] = {}
    for region in regions if regions is not None else (c.region for c in CWICR_V3_CATALOGUES):
        key, n = catalogue_positions(region)
        if key:
            seen[key] = n
    return sum(seen.values())


__all__ = [
    "CWICR_V3_CATALOGUES",
    "catalogue_positions",
    "total_positions",
    "CwicrV3Catalogue",
    "HF_CWICR_BASE_URL",
    "HF_CWICR_DATASET",
    "get_catalogue",
]
