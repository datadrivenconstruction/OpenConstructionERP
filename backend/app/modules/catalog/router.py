# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠Catalog API routes.

The catalog stores **resources** - single-input items (one material, one
labour rate, one machine, etc.) with one price per region. Resources do
not have a material/labour/equipment breakdown because each resource
*already is* one of those - the kind is in ``resource_type``.

Resources are referenced by **cost positions** (work compositions) in
``oe_costs_item``, exposed at ``/api/v1/costs/``. A position's
``components[]`` array names the resources it consumes by ``code`` and
adds quantity / unit-rate / cost. So:

    /api/v1/costs/         - work positions (≈55k canonical, more with
                             regional price variants). The "work items"
                             you see referenced in legacy CSV columns
                             *are* these.
    /api/v1/catalog/       - leaf resources with prices. Each maps to
                             zero or more cost positions via the
                             ``components[].code`` field.

Use ``/api/v1/catalog/{resource_id}/used-by/`` to walk the relation in
the resource→positions direction (the inverse of ``components[]``).

Endpoints:
    GET  /           -- Search/list catalog resources (public, query params)
    GET  /stats      -- Counts by type and category
    GET  /regions    -- List loaded catalog regions with counts
    POST /import/{region} -- Download catalog from GitHub and import
    DELETE /region/{region} -- Remove all resources for a region
    PATCH /adjust-prices -- Bulk price adjustment by factor
    GET  /{resource_id}            -- Get single resource by ID
    GET  /{resource_id}/used-by/   -- Cost positions that reference this resource
    POST /           -- Create a custom resource (auth required)
    POST /extract    -- Extract resources from cost items (admin)
"""

import asyncio
import logging
import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import String
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.i18n import get_locale
from app.core.validation.messages import translate
from app.dependencies import (
    CurrentUserId,
    CurrentUserPayload,
    OptionalUserPayload,
    RequirePermission,
    SessionDep,
)
from app.modules.catalog.fx_view import CatalogFxView
from app.modules.catalog.schemas import (
    CatalogResourceCreate,
    CatalogResourceResponse,
    CatalogResourceTaxUpdate,
    CatalogSearchResponse,
    CatalogStatsResponse,
)
from app.modules.catalog.service import CatalogResourceService
from app.modules.costs import base_registry

router = APIRouter(tags=["catalog"])
logger = logging.getLogger(__name__)


def _get_service(session: SessionDep) -> CatalogResourceService:
    return CatalogResourceService(session)


def _fmt_price(value: float) -> str:
    """Serialise a price without lossy fixed-2dp truncation (CAT-003).

    Prices are stored as ``String(50)``. The previous code wrote
    ``round(x, 2)`` on every adjustment, so applying a factor N times
    compounded a sub-cent error per step and ``factor`` then ``1/factor``
    never restored the original. We keep full IEEE-754 precision and use
    ``repr``-grade formatting (``%.12g``) so round-trips stay stable while
    trailing-zero noise is still trimmed for display.
    """
    # %.12g keeps enough significant digits to survive repeated
    # multiply/divide cycles, then normalise -0.0 → 0.
    out = f"{value:.12g}"
    return "0" if out in ("-0", "-0.0") else out


def _normalise_band(base: float, lo: float, hi: float) -> tuple[float, float, float]:
    """Enforce the price-band invariant ``min <= base <= max`` (CAT-001).

    ``CatalogResourceCreate._check_price_band`` rejects an inverted /
    out-of-band resource at create time, but the bulk ``adjust-prices``
    and GitHub-import write paths bypassed that model validator, so an
    inverted band could still be *persisted* (a pre-existing inversion
    survives a uniform multiply; a CSV row may already be inverted).
    Every downstream "is the rate within band?" check then becomes
    meaningless.

    A band is only meaningful when both ``lo`` and ``hi`` are > 0 (0 is
    the documented "no band" sentinel, mirroring the create validator);
    single-price resources are left untouched. We *normalise* rather
    than reject so a bulk run / large import is not aborted by a few
    dirty rows: swap an inverted ``lo``/``hi``, then clamp ``base`` into
    ``[lo, hi]``. Returns the corrected ``(base, lo, hi)`` triple.
    """
    if lo > 0 and hi > 0:
        if lo > hi:
            lo, hi = hi, lo
        if base < lo:
            base = lo
        elif base > hi:
            base = hi
    return base, lo, hi


# ── Region-to-GitHub mapping ─────────────────────────────────────────────

# The 30 metro-coded regional catalogs DDC publishes, plus the authentic
# national / regional bases we generate locally from official government
# sources. Each key is the region id that names the catalog CSV
# (DDC_CWICR_<region>_Catalog.csv); the value is the repo folder used only as
# the GitHub fallback path (locally generated catalogs resolve from the source
# checkout in ``data/catalog/regions`` first), and follows the same
# uppercased-language-code convention as the published metros.
# Region id to the repo folder holding its resource-catalog CSV. Derived from
# the single-source base registry (app.modules.costs.base_registry) so the
# catalog download path, the cost-item parquet path and the /base-catalog API
# stay in lockstep. The 30 global-CWICR markets resolve to a nested
# ``CIS-Russia-GESN-FER-TER/<XX>___DDC_CWICR`` folder; each national base to its
# own folder root. The national catalog CSVs live in the repository's
# ``data/catalog/regions`` and resolve from there first in a source checkout;
# no released artefact carries them, so for an install the folder below is the
# only source. See the note above ``_LOCAL_CATALOG_SUBPATH``.
REGION_MAP: dict[str, str] = {v.region: v.catalog_folder for v in base_registry.iter_variants()}

_GITHUB_BASE = "https://raw.githubusercontent.com/datadrivenconstruction/OpenConstructionEstimate-DDC-CWICR/main"

# Local cache for downloaded catalog CSVs. Shares the parent directory with the
# CWICR parquet cache in app.modules.costs.router so one folder holds all
# downloaded reference data, and a region imported once stays available offline.
_CATALOG_CACHE_DIR = Path.home() / ".openestimator" / "cache" / "catalog"

# ── Locally generated catalogue CSVs ─────────────────────────────────────
# The bytes themselves are deliberately NOT shipped. desktop/pyinstaller.spec
# records that decision at the top of the file and NOTICE carries the reason:
# the catalogue is derived from national norm systems, and for the largest base
# in it the licensing basis is still recorded as PENDING. A wheel or a signed
# installer cannot be taken back, so the data stays out of both until that basis
# is written down. What follows is therefore about WHERE the runtime looks, not
# about what it carries: a source checkout, a container image or a distributor
# that populates the directory is found, and an installation that carries none
# says so instead of pointing at a path that has never existed.

# Path of the catalogue directory, relative to an install root or a repo root.
# The same three components in every layout.
_LOCAL_CATALOG_SUBPATH = ("data", "catalog", "regions")

# What makes a directory the catalogue directory rather than a directory that
# merely sits at the right path: it holds at least one catalogue CSV. The check
# is not there to prevent a wrong read - lookups are by exact file name, so an
# unrelated directory would simply miss - it is there so the resolver can tell
# "this installation carries no catalogue at all" apart from "the catalogue is
# here and this region is not in it". Those are two different situations for
# whoever is reading the log, and the old code could report neither.
_LOCAL_CATALOG_GLOB = "DDC_CWICR_*_Catalog.csv"


def _package_dir_of(module_file: Path, module_name: str) -> Path | None:
    """Return the directory of the top-level package ``module_name`` lives in.

    The depth is read off the module's own dotted name rather than written down
    as a number. ``app.modules.catalog.router`` is four components, so the
    ``app`` directory is two parents above this file, and the import system
    supplies that arithmetic wherever the package happens to sit.

    This replaces a fixed count of five parent directories, which is only ever
    right in a source checkout: in a pip or desktop install the same expression
    walks out of ``site-packages/app`` and lands on the virtualenv's ``Lib``,
    where no ``data`` directory has ever existed. Measured on this machine, the
    old expression resolved to ``.venv-run/Lib/data/catalog/regions``.
    """
    parts = module_name.split(".")
    if len(parts) < 2:
        return None
    try:
        return module_file.resolve().parents[len(parts) - 2]
    except IndexError:
        return None


def _is_local_catalog_dir(candidate: Path) -> bool:
    """True when ``candidate`` actually holds catalogue CSVs, not just the path."""
    try:
        return candidate.is_dir() and any(candidate.glob(_LOCAL_CATALOG_GLOB))
    except OSError:
        return False


def _local_catalog_dirs_for(module_file: Path, module_name: str, cwd: Path | None) -> tuple[Path, ...]:
    """Locate every catalogue directory reachable from ``module_file``.

    Three layouts put the directory in three places and all of them have to
    work:

    * Installed (pip wheel, and the frozen desktop bundle where ``app`` is
      unpacked beside its data): the directory would sit next to ``app``, the
      convention that already places ``locales`` and ``alembic`` there. Nothing
      populates it today, but a container image or a distributor can, and
      before this it was not even looked at.
    * Source checkout: ``app`` lives under ``backend/``, so the repo's own
      ``data/catalog/regions`` is one directory further up.
    * Working directory: the drop folder an operator can fill next to wherever
      the server was started.

    Every candidate that passes the shape check is returned, in that order, so
    a region missing from one is still found in another. Returns an empty tuple
    when this installation reaches no catalogue directory at all.
    """
    candidates: list[Path] = []
    package_dir = _package_dir_of(module_file, module_name)
    if package_dir is not None:
        install_root = package_dir.parent
        candidates.append(install_root.joinpath(*_LOCAL_CATALOG_SUBPATH))
        candidates.append(install_root.parent.joinpath(*_LOCAL_CATALOG_SUBPATH))
    if cwd is not None:
        candidates.append(cwd.joinpath(*_LOCAL_CATALOG_SUBPATH))

    found: list[Path] = []
    for candidate in candidates:
        resolved = candidate.resolve()
        if resolved not in found and _is_local_catalog_dir(resolved):
            found.append(resolved)
    return tuple(found)


def _local_catalog_dirs() -> tuple[Path, ...]:
    """Return this installation's catalogue directories, best first.

    Resolved per call rather than frozen at import. The working-directory
    candidate makes that a correctness requirement rather than a preference:
    the old tuple captured ``Path.cwd()`` at import time, so a process that
    changed directory afterwards - and the CLI does - kept answering for the
    directory it no longer ran in.
    """
    try:
        cwd = Path.cwd()
    except OSError:
        cwd = None
    return _local_catalog_dirs_for(Path(__file__), __name__, cwd)


_LOCAL_CATALOG_FILE_ALIASES: dict[str, tuple[str, ...]] = {
    # The authentic China resource CSV was regenerated under the legacy
    # language-prefixed catalogue filename. Resolve the product id without
    # duplicating the generated CSV/XLSX artifacts.
    "ZH_CHINA": ("ZH_SHANGHAI",),
}

# Downloaded market-catalog CSVs (one national base repriced into a market).
# Cached per base under ``markets/<base_region>/`` because the SAME market token
# holds different prices for each base (China's London file is Chinese resources
# at London prices; Greece's London file is Greek resources at London prices).
_MARKET_CATALOG_CACHE_DIR = _CATALOG_CACHE_DIR / "markets"


def _read_region_catalog_csv(region: str, folder: str) -> tuple[bytes, str]:
    """Resolve the catalog CSV bytes for one region.

    The regional CWICR catalogs are not shipped inside the package; they are
    downloaded on demand from the public CWICR data repository and cached
    locally, so a region imported once stays available without network.

    Lookup order:
      1. Local cache dir (a previous successful download).
      2. Every catalogue directory this layout reaches, for locally generated
         catalogues that have not been published upstream yet. In a source
         checkout that is the repository's own ``data/catalog/regions``; in an
         install it is whatever the host has populated, which by default is
         nothing (``_local_catalog_dirs``).
      3. GitHub download (cached on success for the next offline run).

    Runs in a worker thread (blocking I/O). Returns ``(raw_bytes, source)``
    where ``source`` is ``cache`` / ``local`` / ``github``. Raises
    ``RuntimeError`` with an actionable message when all three fail, naming the
    directories that were searched.
    """
    # The national bases export their catalog CSV under a short country token
    # (e.g. TR_NATIONAL -> DDC_CWICR_TR_Catalog.csv) that differs from the
    # platform region id; the registry knows that token, so try it as a
    # fallback name after the region-id name and any explicit local alias.
    registry_token = base_registry.catalog_token(region)
    candidate_csv_names = (
        f"DDC_CWICR_{region}_Catalog.csv",
        *((f"DDC_CWICR_{registry_token}_Catalog.csv",) if registry_token and registry_token != region else ()),
        *(f"DDC_CWICR_{alias}_Catalog.csv" for alias in _LOCAL_CATALOG_FILE_ALIASES.get(region, ())),
    )
    csv_name = candidate_csv_names[0]

    # 1. Local cache from a previous download. The 1 KB floor skips a stuck
    #    0-byte file left by an interrupted write.
    for candidate_csv_name in candidate_csv_names:
        cached = _CATALOG_CACHE_DIR / candidate_csv_name
        try:
            if cached.is_file() and cached.stat().st_size > 1000:
                return cached.read_bytes(), "cache"
        except OSError:
            logger.warning("Unreadable cached catalog CSV at %s, ignoring", cached)

    # 2. Locally generated catalogues, wherever this layout keeps them. Resolved
    # per call, never frozen at import - see ``_local_catalog_dirs``.
    local_dirs = _local_catalog_dirs()
    for local_dir in local_dirs:
        for candidate_csv_name in candidate_csv_names:
            local_csv = local_dir / candidate_csv_name
            try:
                if local_csv.is_file() and local_csv.stat().st_size > 1000:
                    return local_csv.read_bytes(), "local"
            except OSError:
                logger.warning("Unreadable local catalog CSV at %s, ignoring", local_csv)

    # Say which of the two situations this is before reaching for the network,
    # because they need different things from whoever reads the log. An install
    # carries no catalogue directory by design (the data is not shipped, see the
    # note above), so an air-gapped host has to be told that the download it is
    # about to attempt is the only remaining source.
    if local_dirs:
        logger.info(
            "No local catalog CSV for '%s' in %s; falling back to the download.",
            region,
            ", ".join(str(d) for d in local_dirs),
        )
    else:
        logger.info(
            "This installation carries no catalog directory (looked for %s beside the app package, "
            "one level above it, and under the working directory), so '%s' can only come from the "
            "download. An offline host should place %s in %s.",
            "/".join(_LOCAL_CATALOG_SUBPATH),
            region,
            csv_name,
            _CATALOG_CACHE_DIR,
        )

    # 3. GitHub download (cached on success for the next offline run).
    # Belt-and-braces: `folder` and `region` come from the static REGION_MAP
    # only (already validated by the caller), but URL-quote them anyway and
    # verify the final URL still has the trusted host. This makes the trust
    # boundary explicit and silences CodeQL's `py/partial-ssrf` finding.
    import urllib.request
    from urllib.parse import quote, urlparse

    last_error: Exception | None = None
    last_url = ""
    for candidate_csv_name in candidate_csv_names:
        # ``safe='/'`` keeps the path separators in a nested base folder
        # (CIS-Russia-GESN-FER-TER/XX___DDC_CWICR) intact; the host is still
        # pinned below, so the SSRF trust boundary is unchanged.
        url = f"{_GITHUB_BASE}/{quote(folder, safe='/')}/{quote(candidate_csv_name, safe='')}"
        last_url = url
        if urlparse(url).netloc != "raw.githubusercontent.com":
            raise RuntimeError("Catalog source host is not allowed.")
        logger.info("Downloading catalog CSV: %s", url)

        req = urllib.request.Request(
            url,
            headers={"User-Agent": ("OpenConstructionERP (+https://datadrivenconstruction.io; DDC-CWICR-OE-2026)")},
        )
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:  # noqa: S310 - host pinned above
                raw_bytes = resp.read()
        except Exception as exc:
            logger.error("Failed to download catalog CSV from %s: %s", url, exc)
            last_error = exc
            continue

        # Cache under the canonical name for the next (possibly offline) run.
        try:
            _CATALOG_CACHE_DIR.mkdir(parents=True, exist_ok=True)
            (_CATALOG_CACHE_DIR / csv_name).write_bytes(raw_bytes)
        except OSError:
            logger.warning("Could not cache catalog CSV at %s", _CATALOG_CACHE_DIR / csv_name)
        return raw_bytes, "github"

    searched = ", ".join(str(d) for d in local_dirs) if local_dirs else "none on this installation"
    raise RuntimeError(
        f"Could not load the '{region}' resource catalog: it is not in the local "
        f"cache, no bundled catalog directory carries it (searched: {searched}) and the GitHub "
        f"download failed "
        f"({last_error.__class__.__name__}: {last_error}). URL: {last_url}. Check that this server "
        f"can reach raw.githubusercontent.com, or place the CSV at {_CATALOG_CACHE_DIR / csv_name} "
        f"and retry."
    ) from last_error


# ── Market catalog reader (base repriced into a market) ──────────────────


def _read_market_catalog_csv(base_region: str, market_token: str) -> tuple[bytes, str]:
    """Resolve the bytes of one market catalog CSV for a national base.

    A market catalog lives under the base's own folder,
    ``<base_folder>/markets/DDC_CWICR_<market_token>_Catalog.csv``, where
    ``base_folder`` is resolved from the single-source base registry. Reuses the
    same cache-then-GitHub mechanism as :func:`_read_region_catalog_csv`, but the
    cache is scoped per base (the same market token carries different prices for
    each base). Runs in a worker thread (blocking I/O). Returns
    ``(raw_bytes, source)`` with ``source`` in ``cache`` / ``github``. Raises
    ``RuntimeError`` on an unknown base or a failed download.
    """
    base_folder = base_registry.github_catalog_folder(base_region)
    if not base_folder:
        raise RuntimeError(f"Unknown base region '{base_region}'; no catalog folder is registered for it.")

    csv_name = f"DDC_CWICR_{market_token}_Catalog.csv"
    cached = _MARKET_CATALOG_CACHE_DIR / base_region / csv_name

    # 1. Per-base local cache from a previous download (1 KB floor skips a stuck
    #    0-byte file left by an interrupted write).
    try:
        if cached.is_file() and cached.stat().st_size > 1000:
            return cached.read_bytes(), "cache"
    except OSError:
        logger.warning("Unreadable cached market CSV at %s, ignoring", cached)

    # 2. GitHub download (cached on success for the next offline run). ``folder``
    #    and ``market_token`` are validated by the caller, but URL-quote them and
    #    re-pin the host anyway so the SSRF trust boundary stays explicit.
    import urllib.request
    from urllib.parse import quote, urlparse

    url = f"{_GITHUB_BASE}/{quote(base_folder, safe='/')}/markets/{quote(csv_name, safe='')}"
    if urlparse(url).netloc != "raw.githubusercontent.com":
        raise RuntimeError("Catalog source host is not allowed.")
    logger.info("Downloading market catalog CSV: %s", url)

    req = urllib.request.Request(
        url,
        headers={"User-Agent": ("OpenConstructionERP (+https://datadrivenconstruction.io; DDC-CWICR-OE-2026)")},
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:  # noqa: S310 - host pinned above
            raw_bytes = resp.read()
    except Exception as exc:
        logger.error("Failed to download market catalog CSV from %s: %s", url, exc)
        raise RuntimeError(
            f"Could not download the '{market_token}' market catalog for base '{base_region}' "
            f"({exc.__class__.__name__}: {exc}). URL: {url}. Check that this server can reach "
            f"raw.githubusercontent.com and retry."
        ) from exc

    try:
        (_MARKET_CATALOG_CACHE_DIR / base_region).mkdir(parents=True, exist_ok=True)
        cached.write_bytes(raw_bytes)
    except OSError:
        logger.warning("Could not cache market CSV at %s", cached)
    return raw_bytes, "github"


async def fetch_market_catalog_rows(base_region: str, market_token: str) -> list[dict[str, Any]]:
    """Download + parse one market catalog CSV into a list of row dicts.

    Reuses the region-catalog CSV parse (``csv.DictReader``) but reads from the
    base's ``markets/`` subfolder and returns the parsed rows WITHOUT inserting
    any ``CatalogResource`` - the caller (the base-market reprice endpoint) folds
    the rows straight into the resource price sheet. Each market CSV downloads
    once and is cached per base. Raises ``RuntimeError`` on download failure.
    """
    import csv
    import io

    raw_bytes, source = await asyncio.to_thread(_read_market_catalog_csv, base_region, market_token)
    logger.info(
        "Market catalog for %s/%s resolved from %s (%d bytes)",
        base_region,
        market_token,
        source,
        len(raw_bytes),
    )
    text = raw_bytes.decode("utf-8-sig")
    reader = csv.DictReader(io.StringIO(text))
    return [dict(row) for row in reader]


# ── Import from bundled data / cache / GitHub ────────────────────────────


@router.post("/import/{region}")
async def import_catalog_from_github(
    region: str,
    session: SessionDep,
    _user_id: CurrentUserId,
    _perm: None = Depends(RequirePermission("catalog.create")),
) -> dict[str, Any]:
    """Import the resource catalog CSV for a region into the DB.

    Resolves the CSV from the local cache first, then downloads it from the
    public CWICR data repository and caches it, so a region imported once
    stays available without network access.

    Accepts any of the region ids in ``REGION_MAP``: the 30 metro locales
    (AR_DUBAI, AU_SYDNEY, BG_SOFIA, CS_PRAGUE, DE_BERLIN, ENG_TORONTO,
    SP_BARCELONA, FR_PARIS, HI_MUMBAI, HR_ZAGREB, ID_JAKARTA, IT_ROME,
    JA_TOKYO, KO_SEOUL, MX_MEXICOCITY, NG_LAGOS, NL_AMSTERDAM, NZ_AUCKLAND,
    PL_WARSAW, PT_SAOPAULO, RO_BUCHAREST, RU_STPETERSBURG, SV_STOCKHOLM,
    TH_BANGKOK, TR_ISTANBUL, TR_NATIONAL, UK_GBP, USA_USD, VI_HANOI,
    ZA_JOHANNESBURG, ZH_SHANGHAI, ZH_CHINA) plus the authentic national /
    regional bases (BR_NATIONAL, ES_ANDALUCIA, IT_TOSCANA, GR_NATIONAL). The
    codeless coefficient bases VN_NATIONAL and ID_NATIONAL are recognised keys
    but have no resource catalog to import.
    """
    if region not in REGION_MAP:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unknown region '{region}'. Valid regions: {', '.join(sorted(REGION_MAP))}",
        )
    try:
        return await import_region_catalog(session, region)
    except RuntimeError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(exc),
        ) from exc


async def import_region_catalog(session: AsyncSession, region: str) -> dict[str, Any]:
    """Replace the resource catalogue of ``region`` with the published CSV.

    The body of ``POST /catalog/import/{region}``, taken out so the one-click
    pack install can load a country's catalogue through the same code the
    Catalog page uses. The caller owns the transaction.

    Args:
        session: Session the rows are flushed into; not committed here.
        region: A key of ``REGION_MAP``.

    Returns:
        ``{"imported", "skipped", "region", "source"}``.

    Raises:
        ValueError: ``region`` has no catalogue in ``REGION_MAP``.
        RuntimeError: The CSV could be neither found locally nor downloaded, or
            it held no importable row (the region is then left unchanged).
    """
    import csv
    import io

    folder = REGION_MAP.get(region)
    if folder is None:
        raise ValueError(f"Unknown catalogue region '{region}'")

    # Offload blocking file/network I/O to a worker thread so the event loop
    # stays responsive during the 60-second download window.
    raw_bytes, csv_source = await asyncio.to_thread(_read_region_catalog_csv, region, folder)
    logger.info("Catalog CSV for %s resolved from %s (%d bytes)", region, csv_source, len(raw_bytes))

    text = raw_bytes.decode("utf-8-sig")
    rows = list(csv.DictReader(io.StringIO(text)))

    from sqlalchemy import delete as sql_delete

    from app.modules.catalog.models import CatalogResource

    # Replace the region's rows inside a savepoint: a file that yields no usable
    # row must fail the request and leave the existing catalogue as it was,
    # never report success over an empty or half-replaced region.
    async with session.begin_nested():
        await session.execute(sql_delete(CatalogResource).where(CatalogResource.region == region))
        await session.flush()
        imported, skipped = await _add_catalog_rows(session, region, rows, source="github_import")
        if imported == 0:
            raise RuntimeError(
                f"The '{region}' catalogue file was read ({len(rows)} rows, {skipped} skipped) "
                "but no resource could be imported from it. The existing catalogue was left unchanged."
            )

    logger.info(
        "Catalog import complete for %s: %d imported, %d skipped",
        region,
        imported,
        skipped,
    )

    return {"imported": imported, "skipped": skipped, "region": region, "source": csv_source}


# CSV columns that map onto a CatalogResource column; every other non-empty
# column is kept in ``specifications``.
_CATALOG_MAPPED_FIELDS = frozenset(
    {
        "resource_code",
        "name",
        "type",
        "category",
        "unit",
        "price_avg",
        "price_min",
        "price_max",
        "currency",
        "usage_count",
    }
)

#: ``source`` values of catalogue rows a cost-base load wrote, as opposed to
#: rows a person created. Only these are replaced when a base changes market.
IMPORTED_CATALOG_SOURCES: tuple[str, ...] = ("github_import", "market_import")

#: What a market switch rewrites on a catalogue row it keeps: everything the
#: CSV row carries. ``id``, ``region``, ``metadata_`` and ``is_active`` are left
#: to :func:`replace_imported_catalog_rows`.
_CATALOG_REPLACED_FIELDS: tuple[str, ...] = (
    "name",
    "resource_type",
    "category",
    "unit",
    "base_price",
    "min_price",
    "max_price",
    "currency",
    "usage_count",
    "source",
    "specifications",
)


def _catalog_resource_from_row(row: dict[str, Any], region: str, source: str) -> Any:
    """Build one CatalogResource from a catalogue CSV row, or ``None`` to skip it.

    Shared by the region import and the market import so both read the same
    columns the same way. Raises ``ValueError``/``TypeError`` on a number that
    does not parse, which the callers count as skipped.
    """
    from app.modules.catalog.models import CatalogResource
    from app.modules.costs.region_currency import REGION_CURRENCY

    resource_code = (row.get("resource_code") or "").strip()
    if not resource_code:
        return None

    # Build specifications from unmapped fields
    specifications: dict[str, Any] = {}
    for key, val in row.items():
        if key and key not in _CATALOG_MAPPED_FIELDS and val:
            specifications[key] = val

    # CAT-001: normalise the price band on import - a CSV row may
    # ship price_min > price_max (or an avg outside the band),
    # and this write path bypasses the create-time validator.
    _b, _lo, _hi = _normalise_band(
        float(row.get("price_avg") or 0),
        float(row.get("price_min") or 0),
        float(row.get("price_max") or 0),
    )
    return CatalogResource(
        resource_code=resource_code,
        name=(row.get("name") or resource_code).strip()[:500],
        resource_type=(row.get("type") or "material").strip().lower(),
        category=(row.get("category") or "General").strip(),
        unit=(row.get("unit") or "unit").strip()[:20],
        # CAT-003: preserve source precision; do not truncate to
        # 2dp on import (compounds with later adjust-prices passes).
        base_price=_fmt_price(_b),
        min_price=_fmt_price(_lo),
        max_price=_fmt_price(_hi),
        currency=(row.get("currency") or "").strip().upper() or REGION_CURRENCY.get(region, ""),
        usage_count=int(float(row.get("usage_count") or 0)),
        source=source,
        region=region,
        specifications=specifications,
        metadata_={},
    )


async def _add_catalog_rows(session: AsyncSession, region: str, rows: Any, *, source: str) -> tuple[int, int]:
    """Add catalogue CSV rows under ``region`` in flushed batches; return (imported, skipped)."""
    imported = 0
    skipped = 0
    batch: list[Any] = []
    batch_size = 500
    for row in rows:
        try:
            resource = _catalog_resource_from_row(row, region, source)
        except (ValueError, TypeError):
            skipped += 1
            continue
        if resource is None:
            skipped += 1
            continue
        batch.append(resource)
        imported += 1
        if len(batch) >= batch_size:
            session.add_all(batch)
            await session.flush()
            batch.clear()
    if batch:
        session.add_all(batch)
        await session.flush()
    return imported, skipped


async def replace_imported_catalog_rows(
    session: AsyncSession,
    region: str,
    rows: list[dict[str, Any]],
    *,
    source: str,
) -> dict[str, Any]:
    """Put a base's catalogue rows under ``region`` in place of the imported ones.

    Used when a cost base changes market: the Resource Catalog then lists the
    resources at the prices and in the currency the base's work items now use.
    Only rows a load wrote (:data:`IMPORTED_CATALOG_SOURCES`) are touched, so a
    resource a person added under the region stays.

    The rows are updated in place, matched on ``resource_code``, and never
    deleted: an assembly component links a catalogue resource by id with
    ``ON DELETE SET NULL``, so a delete and re-insert on every market switch
    silently cut every such link and the component stopped following the
    resource's price. An imported row whose code the new set does not carry is
    retired (``is_active = False``) instead, which hides it from the catalogue
    and keeps the link; it comes back when a later set carries the code again.
    An empty ``rows`` (the caller could not read a catalogue) therefore retires
    every imported row and deletes none. There is no unique constraint on
    (region, code), so duplicates on either side are paired off one by one and
    an extra CSV row is added as a new resource.

    Flushed, not committed: the caller owns the transaction.
    """
    from sqlalchemy import select

    from app.modules.catalog.models import CatalogResource

    existing_rows = (
        (
            await session.execute(
                select(CatalogResource)
                .where(
                    CatalogResource.region == region,
                    CatalogResource.source.in_(IMPORTED_CATALOG_SOURCES),
                )
                .order_by(CatalogResource.id)
            )
        )
        .scalars()
        .all()
    )
    by_code: dict[str, list[Any]] = {}
    for existing in existing_rows:
        by_code.setdefault(existing.resource_code, []).append(existing)

    updated = 0
    added = 0
    skipped = 0
    fresh: list[Any] = []
    for row in rows:
        try:
            resource = _catalog_resource_from_row(row, region, source)
        except (ValueError, TypeError):
            skipped += 1
            continue
        if resource is None:
            skipped += 1
            continue
        matches = by_code.get(resource.resource_code)
        if not matches:
            fresh.append(resource)
            added += 1
            continue
        target = matches.pop(0)
        for field in _CATALOG_REPLACED_FIELDS:
            setattr(target, field, getattr(resource, field))
        target.is_active = True
        updated += 1
    if fresh:
        session.add_all(fresh)

    # Whatever no row of the new set claimed is retired, not deleted.
    retired = 0
    for leftovers in by_code.values():
        for existing in leftovers:
            if existing.is_active:
                existing.is_active = False
                retired += 1
    await session.flush()
    return {
        "region": region,
        "imported": updated + added,
        "updated": updated,
        "added": added,
        "retired": retired,
        "skipped": skipped,
        "source": source,
    }


async def fetch_region_catalog_rows(region: str) -> list[dict[str, Any]]:
    """Read and parse a region's own catalogue CSV without writing anything.

    The same lookup ``POST /import/{region}`` uses (cache, local catalogue
    directory, then the download). Raises ``ValueError`` for a region without a
    catalogue and ``RuntimeError`` when the CSV cannot be found or downloaded.
    """
    import csv
    import io

    folder = REGION_MAP.get(region)
    if folder is None:
        raise ValueError(f"Unknown catalogue region '{region}'")
    raw_bytes, _source = await asyncio.to_thread(_read_region_catalog_csv, region, folder)
    return [dict(row) for row in csv.DictReader(io.StringIO(raw_bytes.decode("utf-8-sig")))]


# ── List loaded regions ──────────────────────────────────────────────────


@router.get("/regions/")
async def list_catalog_regions(
    session: SessionDep,
) -> list[dict[str, Any]]:
    """List loaded catalog regions with resource counts."""
    from app.modules.catalog.repository import CatalogResourceRepository

    repo = CatalogResourceRepository(session)
    return await repo.stats_by_region()


# ── Delete region ────────────────────────────────────────────────────────


@router.delete("/region/{region}")
async def delete_catalog_region(
    region: str,
    session: SessionDep,
    _user_id: CurrentUserId,
    _perm: None = Depends(RequirePermission("catalog.delete")),
) -> dict[str, Any]:
    """Remove all resources for a specific region."""
    from app.modules.catalog.repository import CatalogResourceRepository

    repo = CatalogResourceRepository(session)
    deleted = await repo.delete_by_region(region)
    logger.info("Deleted %d catalog resources for region %s", deleted, region)
    return {"deleted": deleted, "region": region}


# ── Bulk Price Adjustment ─────────────────────────────────────────────────


@router.patch(
    "/adjust-prices/",
    dependencies=[Depends(RequirePermission("catalog.create"))],
)
async def adjust_prices(
    session: SessionDep,
    _user_id: CurrentUserId,
    factor: float = Query(
        ..., gt=0, le=10, description="Multiplication factor (e.g. 1.05 for +5%), must be 0 < f ≤ 10"
    ),
    resource_type: str | None = Query(default=None, description="Filter by type: material, labor, equipment"),
    category: str | None = Query(default=None, description="Filter by category"),
    region: str | None = Query(default=None, description="Filter by region"),
) -> dict:
    """Adjust prices by a factor for filtered resources.

    Use cases:
    - Inflation adjustment: factor=1.05 (+5%)
    - Regional coefficient: factor=1.12 (Munich vs Berlin)
    - Discount: factor=0.95 (-5%)
    """
    # Explicit validation - Query(gt=, le=) may not be enforced in all FastAPI versions
    if factor <= 0 or factor > 10:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Factor must be between 0 (exclusive) and 10 (inclusive), got {factor}",
        )

    from sqlalchemy import func, select

    from app.modules.catalog.models import CatalogResource

    # Build filter conditions using SQLAlchemy (DB-agnostic)
    conditions = [CatalogResource.is_active.is_(True)]
    if resource_type:
        conditions.append(CatalogResource.resource_type == resource_type)
    if category:
        conditions.append(CatalogResource.category == category)
    if region:
        conditions.append(CatalogResource.region == region)

    # Count matching rows first
    count_stmt = select(func.count()).select_from(CatalogResource).where(*conditions)
    count = (await session.execute(count_stmt)).scalar_one()

    if count > 0:
        # Fetch and update in batches via ORM to stay DB-agnostic
        stmt = select(CatalogResource).where(*conditions)
        result = await session.execute(stmt)
        resources = list(result.scalars().all())

        adjusted_ids: list[str] = []
        for res in resources:
            try:
                # CAT-003: keep full precision internally. Stored as
                # String(50); previously each write was truncated to 2dp
                # so repeated factor passes drifted (and factor→1/factor
                # never restored the original). ``_fmt_price`` trims only
                # trailing-zero noise, not significant digits.
                new_base = float(res.base_price) * factor
                new_lo = float(res.min_price) * factor
                new_hi = float(res.max_price) * factor
                # CAT-001: a uniform positive multiply preserves order,
                # so it cannot *create* an inversion - but a row that
                # was ALREADY inverted (e.g. from an old import that
                # predated the band validator) would survive every bulk
                # run untouched. Normalise here so the invariant is
                # restored on the next adjust-prices pass.
                new_base, new_lo, new_hi = _normalise_band(new_base, new_lo, new_hi)
                res.base_price = _fmt_price(new_base)
                res.min_price = _fmt_price(new_lo)
                res.max_price = _fmt_price(new_hi)
                adjusted_ids.append(str(res.id))
            except (ValueError, TypeError):
                pass

        await session.flush()

        # CAT-002: a bulk price change must notify subscribers so
        # assemblies / BOQ snapshots derived from these resources can
        # refresh - consistent with the costs.item.updated → assemblies
        # flow. Best-effort: never fail the request on a publish error.
        try:
            from app.core.events import event_bus

            event_bus.publish_detached(
                "catalog.resources.updated",
                {
                    "count": len(adjusted_ids),
                    "resource_ids": adjusted_ids,
                    "factor": factor,
                    "filters": {
                        "resource_type": resource_type,
                        "category": category,
                        "region": region,
                    },
                },
                source_module="oe_catalog",
            )
        except Exception:
            logger.debug("catalog.resources.updated publish skipped", exc_info=True)

    logger.info(
        "Adjusted %d resource prices by factor %.4f (type=%s, category=%s, region=%s)",
        count,
        factor,
        resource_type,
        category,
        region,
    )

    return {
        "adjusted": count,
        "factor": factor,
        "filters": {
            "resource_type": resource_type,
            "category": category,
            "region": region,
        },
    }


# ── Search / List ─────────────────────────────────────────────────────────


@router.get("/", response_model=CatalogSearchResponse)
async def search_catalog(
    # Public endpoint (mirrors the unauthenticated ``/regions/`` route and
    # the "(public, query params)" contract in this module's docstring).
    # Use OPTIONAL auth: ``CurrentUserId = None`` looks optional but is an
    # ``Annotated[..., Depends()]`` param - FastAPI ignores the ``= None``
    # default and ALWAYS resolves the dependency, so an anonymous /
    # expired-token request got a 401 here while ``/regions/`` returned
    # 200. The catalog page then rendered region tabs (with counts) but an
    # empty resource list. ``OptionalUserPayload`` returns ``None`` for an
    # anonymous request instead of raising, restoring the intended public
    # behaviour. ``_user`` is unused - kept only as a presence marker.
    _user: OptionalUserPayload = None,
    service: CatalogResourceService = Depends(_get_service),
    q: str | None = Query(default=None, description="Text search on code and name"),
    resource_type: str | None = Query(default=None, description="Filter: material, equipment, labor, operator"),
    category: str | None = Query(default=None, description="Filter by category"),
    region: str | None = Query(default=None, description="Filter by region"),
    unit: str | None = Query(default=None, description="Filter by unit"),
    min_price: float | None = Query(default=None, ge=0, description="Min base price"),
    max_price: float | None = Query(default=None, ge=0, description="Max base price"),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    semantic: bool = Query(
        default=False,
        description="Rank the filtered subset by meaning; falls back to text search without a vector index",
    ),
) -> CatalogSearchResponse:
    """Search and list catalog resources with optional filters.

    Type, category, region, unit and price filter in SQL first. With
    ``semantic`` only that subset is ranked by vector similarity (#563).
    """
    from app.modules.catalog.schemas import CatalogSearchQuery

    query = CatalogSearchQuery(
        q=q,
        resource_type=resource_type,
        category=category,
        region=region,
        unit=unit,
        min_price=min_price,
        max_price=max_price,
        limit=limit,
        offset=offset,
        semantic=semantic,
    )
    items, total, mode = await service.search_resources_ranked(query)
    return CatalogSearchResponse(
        items=[CatalogResourceResponse.model_validate(item) for item in items],
        total=total,
        limit=limit,
        offset=offset,
        search_mode=mode,
    )


@router.post("/vector/reindex/", dependencies=[Depends(RequirePermission("catalog.create"))])
async def reindex_catalog_vectors(
    session: SessionDep,
    payload: CurrentUserPayload,
    region: str | None = Query(default=None, description="Index one region only"),
    purge_first: bool = Query(default=False),
) -> dict[str, Any]:
    """Embed catalogue resources so semantic search can rank them (administrators)."""
    if not (payload and payload.get("role") == "admin"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="A vector reindex requires an administrator.")
    from sqlalchemy import select

    from app.core.vector_routes import reindex_statement_in_pages
    from app.modules.catalog.models import CatalogResource
    from app.modules.catalog.vector_adapter import catalog_resource_adapter

    stmt = select(CatalogResource).where(CatalogResource.is_active.is_(True))
    if region:
        stmt = stmt.where(CatalogResource.region == region)
    return await reindex_statement_in_pages(session, catalog_resource_adapter, stmt, purge_first=purge_first)


@router.get("/fx-view/", response_model=CatalogFxView)
async def catalog_fx_view(
    session: SessionDep,
    user_id: CurrentUserId,
    project_id: uuid.UUID = Query(description="Project whose currency the rates are quoted in"),
    currencies: str = Query(default="", description="Comma separated ISO 4217 codes present in the listing"),
) -> CatalogFxView:
    """Rate from each listed catalogue currency into the project's currency."""
    from app.dependencies import verify_project_access
    from app.modules.assemblies.fx_bridge import load_fx_context
    from app.modules.catalog.fx_view import build_fx_view
    from app.modules.projects.repository import ProjectRepository

    await verify_project_access(project_id, user_id, session)
    project = await ProjectRepository(session).get_by_id(project_id)
    context = await load_fx_context(session, project)
    return build_fx_view(context, currencies.split(","))


# ── Stats ─────────────────────────────────────────────────────────────────


@router.get("/stats/", response_model=CatalogStatsResponse)
async def catalog_stats(
    region: str | None = Query(
        default=None,
        description="Scope counts to a single region so they match the region-filtered resource list",
    ),
    # Public endpoint - same optional-auth fix as ``search_catalog`` above
    # (a forced 401 here left the page's type/category badges empty).
    _user: OptionalUserPayload = None,
    service: CatalogResourceService = Depends(_get_service),
) -> CatalogStatsResponse:
    """Get aggregated counts by type and category (optionally per region)."""
    return await service.get_stats(region=region)


# ── Inverse lookup: positions that use a resource ─────────────────────────
# Declared BEFORE ``/{resource_id}`` so FastAPI's ordered path-matcher
# considers the longer pattern first - otherwise the bare resource-id
# route can shadow this one.


@router.get("/{resource_id}/used-by/")
async def list_cost_positions_using_resource(
    resource_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    """List the cost positions that reference this resource.

    The catalog resource is the *leaf* (one material / labour rate /
    equipment item). Cost positions are the *compositions* - each one
    carries a ``components[]`` array naming the resources it consumes.
    This endpoint walks that link in the resource→positions direction:
    given a resource id, return every cost position whose
    ``components[].code`` matches the resource's ``resource_code``.

    Result shape:

    ::

        {
          "resource_code": "...",
          "items": [
            {"id": "...", "code": "...", "description": "...",
             "unit": "...", "rate": "...", "currency": "...",
             "region": "...",
             "component": {"quantity": 1.0, "unit_rate": ..., "cost": ..., "type": "material"}}
          ],
          "total": 106,
          "limit": 50,
          "offset": 0,
        }

    Implementation: SQLAlchemy + DB-side JSON ``LIKE`` filter on the
    serialised ``components`` column. We post-filter in Python to extract
    the matched ``component`` dict (the row may carry many components).
    For SQLite/Postgres parity we don't use JSON-path operators here -
    the LIKE on a small per-row payload is fast enough for catalog UI.
    """
    from sqlalchemy import func, or_, select

    from app.modules.catalog.models import CatalogResource
    from app.modules.costs.models import CostItem

    resource = (
        await session.execute(select(CatalogResource).where(CatalogResource.id == resource_id))
    ).scalar_one_or_none()
    if resource is None:
        raise HTTPException(
            status_code=404,
            detail=translate("errors.resource_not_found", locale=get_locale()),
        )

    code = resource.resource_code
    # JSON column stored as text - match the code as a quoted substring so
    # we don't false-positive on prefix collisions ("ME_X" matching "ME_XYZ").
    needle = f'"code": "{code}"'
    needle_alt = f'"code":"{code}"'  # compact JSON variant

    base_filter = or_(
        func.cast(CostItem.components, String).ilike(f"%{needle}%"),
        func.cast(CostItem.components, String).ilike(f"%{needle_alt}%"),
    )

    total = (await session.execute(select(func.count()).select_from(CostItem).where(base_filter))).scalar_one()

    rows = (
        (
            await session.execute(
                select(CostItem).where(base_filter).order_by(CostItem.code, CostItem.id).limit(limit).offset(offset)
            )
        )
        .scalars()
        .all()
    )

    items: list[dict[str, Any]] = []
    for row in rows:
        matched_component: dict[str, Any] | None = None
        for c in row.components or []:
            if isinstance(c, dict) and c.get("code") == code:
                matched_component = c
                break
        items.append(
            {
                "id": str(row.id),
                "code": row.code,
                "description": row.description,
                "unit": row.unit,
                "rate": row.rate,
                "currency": row.currency,
                "region": row.region,
                "component": matched_component,
            }
        )

    return {
        "resource_code": code,
        "items": items,
        "total": total,
        "limit": limit,
        "offset": offset,
    }


# ── Single resource ───────────────────────────────────────────────────────


@router.get("/{resource_id}", response_model=CatalogResourceResponse)
async def get_catalog_resource(
    resource_id: uuid.UUID,
    user_id: CurrentUserId = None,  # type: ignore[assignment]
    service: CatalogResourceService = Depends(_get_service),
) -> CatalogResourceResponse:
    """Get a single catalog resource by ID."""
    resource = await service.get_resource(resource_id)
    return CatalogResourceResponse.model_validate(resource)


@router.patch("/{resource_id}/tax/", response_model=CatalogResourceResponse)
async def update_catalog_resource_tax(
    resource_id: uuid.UUID,
    data: CatalogResourceTaxUpdate,
    service: CatalogResourceService = Depends(_get_service),
    _user: str = Depends(RequirePermission("catalog.create")),
) -> CatalogResourceResponse:
    """Set the optional input-tax profile of a catalog resource."""
    resource = await service.update_tax_profile(resource_id, data)
    return CatalogResourceResponse.model_validate(resource)


# ── Create ────────────────────────────────────────────────────────────────


@router.post("/", response_model=CatalogResourceResponse, status_code=201)
async def create_catalog_resource(
    data: CatalogResourceCreate,
    service: CatalogResourceService = Depends(_get_service),
    _user: str = Depends(RequirePermission("catalog.create")),
) -> CatalogResourceResponse:
    """Create a new custom catalog resource."""
    resource = await service.create_resource(data)
    return CatalogResourceResponse.model_validate(resource)


# ── Extract from cost items ──────────────────────────────────────────────


@router.post("/extract/")
async def extract_resources(
    service: CatalogResourceService = Depends(_get_service),
    _user: str = Depends(RequirePermission("catalog.extract")),
) -> dict[str, Any]:
    """Extract top 100 resources from existing cost item components.

    This is an admin-level operation that:
    1. Scans all cost items for components
    2. Aggregates by component code and type
    3. Computes avg/min/max rates
    4. Categorizes resources
    5. Inserts top 100 (50 materials, 30 equipment, 10 labor, 10 operators)
    """
    counts = await service.extract_from_cost_items()
    total = sum(counts.values())
    return {
        "status": "success",
        "total_extracted": total,
        "by_type": counts,
    }
