# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠Cost item data access layer.

All database queries for cost items live here.
No business logic - pure data access.
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

from sqlalchemy import String, and_, case, cast, func, or_, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import set_committed_value
from sqlalchemy.orm.util import identity_key
from sqlalchemy.sql.elements import ClauseElement
from sqlalchemy.sql.expression import ColumnElement

from app.core import cost_scope
from app.modules.costs.hazards import hazard_sql_flag, query_names_a_hazard
from app.modules.costs.models import CostItem
from app.modules.costs.schemas import UNSPECIFIED_CATEGORY

# ── Classification-path helpers ──────────────────────────────────────────────
#
# CWICR rows store classification as a JSON map with four logical depths:
#   collection > department > section > subsection
# We expose these as a slash-delimited path so the UI can drive a single
# breadcrumb / tree picker and the backend can prefix-match at any depth.

_CLASSIFICATION_DEPTHS: tuple[str, ...] = (
    "collection",
    "department",
    "section",
    "subsection",
)


from app.core.sql_json import json_path_text


def _split_classification_path(path: str) -> list[str | None]:
    """Split a slash-delimited prefix path into per-depth filters.

    Empty path → empty list (no filter).
    Empty segments in the middle (``"Buildings//Walls"``) → ``None`` for
    that depth, meaning "match anything at this depth".
    Trailing/leading slashes are stripped before splitting.
    Trailing depths that aren't in the path are unconstrained.
    """
    cleaned = path.strip().strip("/")
    if not cleaned:
        return []
    parts: list[str | None] = []
    for raw in cleaned.split("/"):
        seg = raw.strip()
        parts.append(seg if seg else None)
    # Drop trailing empty segments - they add no filter and would force
    # an unnecessary IS NOT NULL when the user just typed "X/".
    while parts and parts[-1] is None:
        parts.pop()
    # Cap at the four real depths; anything deeper is meaningless.
    return parts[: len(_CLASSIFICATION_DEPTHS)]


def _classification_expr(depth_key: str) -> Any:
    """Return a dialect-aware SQL expression that extracts classification[depth].

    Uses ``json_extract`` on SQLite and the ``->>`` operator on PostgreSQL,
    mirroring the existing ``category`` filter path so the same data
    behaves identically across dev (SQLite) and prod (Postgres).
    """
    from app.database import engine as _engine

    if "sqlite" in str(_engine.url):
        return json_path_text(CostItem.classification, f"$.{depth_key}")
    return CostItem.classification[depth_key].as_string()


def _classification_predicate(depth_key: str, segment: str) -> Any:
    """Return the WHERE predicate that selects one classification segment.

    ``UNSPECIFIED_CATEGORY`` is not a value any row carries. The tree mints
    it in Python for rows whose level is NULL, missing, empty or whitespace
    (see ``_norm`` in :meth:`CostRepository.get_category_tree`), so asking
    for it by equality matches nothing. That is how a node counting 4580
    rows could open onto "no cost items found": the count came from the
    coalescing side and the filter came from the literal side.

    Selecting those rows back has to ask the same question the tree asked,
    which is what this does. Every caller that turns a path segment into a
    filter must go through here rather than comparing the segment itself.
    """
    expr = _classification_expr(depth_key)
    if segment == UNSPECIFIED_CATEGORY:
        return or_(expr.is_(None), func.trim(expr) == "")
    return expr == segment


# ── Multilingual free-text search ────────────────────────────────────────────
#
# The main cost browser and its autocomplete route their ``q`` through the same
# forgiving, international matcher the Cost Explorer already ships, so an
# estimator who types the word they know - in any of the supported languages,
# with or without accents, singular or plural - still lands on the right priced
# work. Substring recall is preserved (the word the user typed is matched as an
# escaped ``ILIKE`` pattern), and cross-language synonyms are added on top.


def _escape_like(term: str) -> str:
    r"""Escape LIKE/ILIKE wildcards so a literal ``%`` / ``_`` stays literal.

    Without this a query of ``%`` becomes the pattern ``%%%`` and matches every
    row, and a ``_`` matches any single character. Mirrors the catalog and
    cost-explorer repositories; pair the escaped pattern with
    ``.ilike(pattern, escape="\\")``.
    """
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def synonym_text_predicate(query: str) -> ColumnElement[bool] | None:
    """Build a multilingual, accent-folding free-text filter for the cost browser.

    Routes ``query`` through the shared construction-vocabulary matcher
    (:func:`app.modules.cost_explorer.search.match_terms`) so a single-word
    search for ``rebar`` also reaches ``reinforcement`` / ``Bewehrung`` /
    ``armatura``, ``beton`` reaches ``concrete``, and an accent-free
    ``hormigon`` still reaches the accented row. The word the user typed is
    matched as an escaped substring (``ILIKE``) so partial typing keeps landing;
    the machine-injected cross-language synonyms are matched on word boundaries
    (PostgreSQL ``~*``) so a short foreign word cannot hide inside an unrelated
    word (French ``porte`` inside "supported"). LIKE wildcards in the term are
    escaped, so a literal ``%`` / ``_`` matches literally instead of returning
    the whole catalogue.

    Args:
        query: The raw free-text search string.

    Returns:
        An ``OR`` predicate over ``code`` and ``description``, or ``None`` when
        the query is blank so the caller can skip the text filter entirely.
    """
    if not query or not query.strip():
        return None
    from app.modules.cost_explorer import search as cost_search

    clauses: list[ColumnElement[bool]] = []
    for variant, whole_word in cost_search.match_terms(query):
        if whole_word:
            # Cross-language synonym: word-boundary regex so a short foreign
            # word cannot poison the result by hiding inside another word.
            rx = rf"\y{cost_search.boundary_pattern(variant)}\y"
            clauses.append(CostItem.code.op("~*")(rx))
            clauses.append(CostItem.description.op("~*")(rx))
        else:
            # The user's own word / its folded and singular-plural forms:
            # matched as an escaped substring so partial typing still lands.
            pattern = f"%{_escape_like(variant)}%"
            clauses.append(CostItem.code.ilike(pattern, escape="\\"))
            clauses.append(CostItem.description.ilike(pattern, escape="\\"))
    if not clauses:
        return None
    return or_(*clauses)


# ── Fuzzy (trigram) search availability ──────────────────────────────────────
#
# Fuzzy, ranked cost search uses PostgreSQL's pg_trgm extension
# (``similarity`` / ``word_similarity``). The extension has to be
# ``CREATE EXTENSION``-installed on the connected database, which is not
# guaranteed: the embedded runtime builds its schema via ``create_all`` (not the
# Alembic migration that installs pg_trgm), and a locked-down managed cluster may
# refuse ``CREATE EXTENSION``. So availability is probed at query time and the
# search transparently falls back to the plain ILIKE path when pg_trgm is absent.
#
# Probing on every request would add a round-trip, so the result is cached for
# the process. ``reset_trgm_probe`` clears the cache - used by tests that toggle
# the extension, and available to call after an operator installs pg_trgm on a
# running cluster (otherwise a restart is needed to pick it up).
_TRGM_AVAILABLE: bool | None = None

#: word_similarity / similarity cutoff for the fuzzy recall arm. 0.3 mirrors
#: pg_trgm's own default ``similarity_threshold`` - permissive enough to catch a
#: single-character typo while still rejecting unrelated rows.
_FUZZY_SIMILARITY_THRESHOLD = 0.3


async def pg_trgm_available(session: AsyncSession) -> bool:
    """Return True when the pg_trgm extension is installed on the bound database.

    The check is a cheap system-catalogue lookup (``pg_extension``) whose result
    is cached for the process after the first call. Returns False for any
    non-PostgreSQL bind and for any error, so a caller can treat False as
    "use the ILIKE fallback".
    """
    global _TRGM_AVAILABLE
    if _TRGM_AVAILABLE is not None:
        return _TRGM_AVAILABLE
    bind = session.bind
    dialect = bind.dialect.name if bind is not None else ""
    if dialect != "postgresql":
        _TRGM_AVAILABLE = False
        return _TRGM_AVAILABLE
    try:
        result = await session.execute(text("SELECT 1 FROM pg_extension WHERE extname = 'pg_trgm'"))
        _TRGM_AVAILABLE = result.first() is not None
    except Exception:
        # A permission error or a backend without the catalogue row: treat as
        # unavailable and fall back to ILIKE rather than surfacing an error.
        _TRGM_AVAILABLE = False
    return _TRGM_AVAILABLE


def reset_trgm_probe() -> None:
    """Clear the cached pg_trgm probe so the next call re-checks the database."""
    global _TRGM_AVAILABLE
    _TRGM_AVAILABLE = None


def _apply_structured_filters(
    base: Any,
    *,
    unit: str | None = None,
    source: str | None = None,
    region: str | None = None,
    catalog_id: uuid.UUID | None = None,
    category: str | None = None,
    classification_path: str | None = None,
    resource_type: str | None = None,
) -> Any:
    """The deterministic cost filters, shared by text search and the semantic prefilter."""
    if unit:
        base = base.where(CostItem.unit == unit)

    if source:
        base = base.where(CostItem.source == source)

    if region:
        base = base.where(CostItem.region == region)

    if catalog_id is not None:
        base = base.where(CostItem.catalog_id == catalog_id)

    if category:
        # Use database-agnostic JSON access: json_extract for SQLite,
        # ->> operator for PostgreSQL.  Both are handled via SQLAlchemy's
        # generic JSON subscript when we fall back to text matching.
        from app.database import engine as _engine

        _url = str(_engine.url)
        if "sqlite" in _url:
            collection_expr = json_path_text(CostItem.classification, "$.collection")
            base = base.where(collection_expr == category)
        else:
            # PostgreSQL: use the ->> operator via SQLAlchemy column subscript
            base = base.where(CostItem.classification["collection"].as_string() == category)

    if resource_type:
        from app.database import engine as _engine

        if "sqlite" in str(_engine.url):
            base = base.where(json_path_text(CostItem.classification, "$.resource_type") == resource_type)
        else:
            base = base.where(CostItem.classification["resource_type"].as_string() == resource_type)

    if classification_path:
        # Prefix-filter at every depth supplied. Empty middle segments
        # ⇒ no filter at that depth (wildcard). Reuses the same
        # dialect-aware extractor as ``category`` so semantics match.
        for depth_idx, segment in enumerate(_split_classification_path(classification_path)):
            if segment is None:
                continue
            base = base.where(_classification_predicate(_CLASSIFICATION_DEPTHS[depth_idx], segment))

    return base


class CostItemRepository:
    """Data access for CostItem model."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_id(self, item_id: uuid.UUID) -> CostItem | None:
        """Get cost item by ID."""
        return await cost_scope.get_cost_item(self.session, item_id)

    async def get_by_code(self, code: str, region: str | None = None) -> CostItem | None:
        """Get cost item by code and optional region.

        The DB unique constraint is on (code, region), so the same code can
        exist for different regions.  When *region* is None the query matches
        rows where region IS NULL.
        """
        stmt = select(CostItem).where(CostItem.code == code)
        if region is None:
            stmt = stmt.where(CostItem.region.is_(None))
        else:
            stmt = stmt.where(CostItem.region == region)
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def code_holder(self, code: str, region: str | None = None) -> CostItem | None:
        """The row holding ``(code, region)``, whether or not the caller may read it.

        The unique key is installation-wide, so a write has to see every row
        to answer "is this code taken": a probe scoped to the caller would let
        the insert through and fail on the constraint instead. Use it only to
        decide a write; never return what it finds to a caller who could not
        have read it (check with ``cost_scope.visible_ids``).
        """
        with cost_scope.system_scope():
            return await self.get_by_code(code, region=region)

    async def get_by_codes(self, codes: list[str]) -> list[CostItem]:
        """Get multiple cost items by their codes."""
        if not codes:
            return []
        stmt = select(CostItem).where(CostItem.code.in_(codes))
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def list_all(
        self,
        *,
        offset: int = 0,
        limit: int = 50,
        q: str | None = None,
    ) -> tuple[list[CostItem], int]:
        """List cost items with pagination and optional text search.

        Args:
            offset: Number of items to skip.
            limit: Maximum number of items to return.
            q: Optional free-text query. Expanded with multilingual
                construction synonyms (see :func:`synonym_text_predicate`)
                and matched against code and description, so a single word
                like ``rebar`` also finds ``reinforcement`` / ``Bewehrung``.

        Returns:
            Tuple of (items, total_count).
        """
        base = select(CostItem).where(CostItem.is_active.is_(True))

        if q:
            predicate = synonym_text_predicate(q)
            if predicate is not None:
                base = base.where(predicate)

        # Count
        count_stmt = select(func.count()).select_from(base.subquery())
        total = (await self.session.execute(count_stmt)).scalar_one()

        # Fetch
        stmt = base.order_by(CostItem.code, CostItem.id).offset(offset).limit(limit)
        result = await self.session.execute(stmt)
        items = list(result.scalars().all())

        return items, total

    async def create(self, item: CostItem) -> CostItem:
        """Insert a new cost item."""
        self.session.add(item)
        await self.session.flush()
        return item

    async def update_fields(self, item_id: uuid.UUID, **fields: object) -> None:
        """Update specific fields on a cost item."""
        stmt = update(CostItem).where(CostItem.id == item_id).values(**fields)
        await self.session.execute(stmt)
        await self.session.flush()
        # Expire cached ORM instances so the next get_by_id re-reads from DB
        instance = self.session.identity_map.get(identity_key(CostItem, item_id))
        if instance is None:
            return
        computed = [name for name, value in fields.items() if isinstance(value, ClauseElement)]
        for name, value in fields.items():
            if name not in computed:
                set_committed_value(instance, name, value)
        if computed:
            self.session.expire(instance, computed)

    async def bulk_create(self, items: list[CostItem]) -> list[CostItem]:
        """Insert multiple cost items at once."""
        self.session.add_all(items)
        await self.session.flush()
        return items

    async def count(self) -> int:
        """Total number of active cost items."""
        stmt = select(func.count()).select_from(select(CostItem).where(CostItem.is_active.is_(True)).subquery())
        return (await self.session.execute(stmt)).scalar_one()

    async def search(
        self,
        *,
        q: str | None = None,
        name: str | None = None,
        description: str | None = None,
        unit: str | None = None,
        source: str | None = None,
        region: str | None = None,
        category: str | None = None,
        resource_type: str | None = None,
        classification_path: str | None = None,
        catalog_id: uuid.UUID | None = None,
        min_rate: Decimal | float | None = None,
        max_rate: Decimal | float | None = None,
        offset: int = 0,
        limit: int = 50,
        cursor: tuple[str, str] | None = None,
        skip_count: bool = False,
        fuzzy: bool = True,
        lite: bool = False,
    ) -> tuple[list[CostItem | SimpleNamespace], int | None, bool]:
        """Advanced search with multiple filters and keyset pagination.

        Args:
            q: Text search on code OR description (canonical free-text param).
                Routed through the shared multilingual construction-vocabulary
                matcher (:func:`synonym_text_predicate`), so a single-word query
                like ``rebar`` also finds ``reinforcement`` / ``Bewehrung`` /
                ``armatura`` and ``beton`` finds ``concrete``. The word the user
                typed still matches as an escaped ``ILIKE`` substring so partial
                typing keeps landing; cross-language synonyms are matched on word
                boundaries. Always returns at least the substring matches; the
                vector layer is a best-effort re-ranker on top, never the only
                source of recall.
            name: Substring filter against ``code`` only. CostItem rows
                have no separate ``name`` column - ``code`` is the catalog
                identifier clients call "name", so this aliases there.
            description: Substring filter against ``description`` only.
                AND-combined with ``q`` and ``name`` so callers can
                narrow further on a long description.
            unit: Filter by unit (exact match).
            source: Filter by source (exact match).
            region: Filter by region (exact match, e.g. "DE_BERLIN").
            category: Filter by classification.collection value (exact match).
            classification_path: Slash-delimited prefix path
                (collection/department/section/subsection). Empty middle
                segments act as wildcards. AND-combined with all other
                filters.
            catalog_id: Filter to items belonging to one user-owned cost
                catalog (exact match on ``CostItem.catalog_id``).
            min_rate: Minimum rate (inclusive). Compares as float via CAST.
            max_rate: Maximum rate (inclusive). Compares as float via CAST.
            offset: Number of items to skip (ignored when *cursor* is set).
            limit: Maximum number of items to return.
            cursor: Decoded ``(code, id_str)`` tuple from a previous page.
                When supplied, results resume strictly after that pair on
                the ``(code ASC, id ASC)`` ordering.
            skip_count: When True, the total-count query is skipped and
                the second tuple element is ``None``. The router uses this
                for cursor-paginated requests to avoid the count cost.
            fuzzy: When True (and ``q`` is set, the bind is PostgreSQL and the
                pg_trgm extension is installed), ``q`` is matched with typo- and
                word-order-tolerant trigram similarity and results are ranked by
                relevance (exact, then prefix, then similarity). That branch
                paginates by OFFSET/LIMIT because the relevance ordering has no
                monotonic (code, id) keyset to resume after, so the ``cursor``
                argument is ignored there and the caller wraps the offset in its
                own cursor token. Any other case (fuzzy off, empty ``q``,
                non-PostgreSQL bind, or pg_trgm absent) uses the plain ILIKE +
                keyset path unchanged, so recall never drops below substring
                matching.

        Returns:
            Tuple of (items, total_count_or_None, has_more).
        """
        from app.core.sql_numeric import numeric_value

        use_fuzzy = await self.fuzzy_search_enabled(q, fuzzy)

        base = select(CostItem).where(CostItem.is_active.is_(True))

        if q:
            if use_fuzzy:
                # Trigram-broadened recall: keep the substring (ILIKE) hits AND
                # add rows whose description/code are trigram-similar to the
                # query, so a typo or reordered phrase still matches. Ranking
                # happens in the ORDER BY of the fuzzy pagination branch below.
                base = base.where(self._fuzzy_recall_condition(q))
            else:
                # No pg_trgm (embedded runtime or a cluster without the
                # extension): fall back to the multilingual synonym matcher,
                # which still broadens recall across languages and accents and
                # preserves substring hits. Only when it yields no clauses does
                # the query add no text filter.
                predicate = synonym_text_predicate(q)
                if predicate is not None:
                    base = base.where(predicate)

        if name:
            base = base.where(CostItem.code.ilike(f"%{name}%"))

        if description:
            base = base.where(CostItem.description.ilike(f"%{description}%"))

        base = _apply_structured_filters(
            base,
            unit=unit,
            source=source,
            region=region,
            catalog_id=catalog_id,
            category=category,
            classification_path=classification_path,
            resource_type=resource_type,
        )

        # Coerce to float for cross-dialect comparison - the rate column is
        # String(50) for SQLite Decimal compat (see models.py). ``numeric_value``
        # is tolerant of non-numeric strings on PostgreSQL (a bare ``cast(.., Float)``
        # would raise "invalid input syntax" on one malformed row), matching
        # SQLite's silent 0.0 coercion. Pre-cast the bound so Decimal inputs
        # (Round-7) don't end up with mixed precision.
        if min_rate is not None:
            base = base.where(numeric_value(CostItem.rate) >= float(min_rate))

        if max_rate is not None:
            base = base.where(numeric_value(CostItem.rate) <= float(max_rate))

        # Total count - only when explicitly requested. Cursor-paginated
        # queries skip this since counting on every page is wasteful and
        # the frontend doesn't show a total beyond the first page.
        total: int | None
        if skip_count:
            total = None
        else:
            count_stmt = select(func.count()).select_from(base.subquery())
            total = (await self.session.execute(count_stmt)).scalar_one()

        if lite:
            from app.modules.costs.list_projection import lite_columns

            base = base.with_only_columns(*lite_columns(), maintain_column_froms=True)

        if use_fuzzy and q:
            # Relevance-ranked page. This branch cannot use the (code, id)
            # keyset cursor because rows are ordered by a computed relevance
            # score, not by code, so there is no monotonic column pair to
            # resume after. It paginates by OFFSET/LIMIT instead; the service
            # packs the offset into the opaque cursor token so cursor-based
            # clients keep working (see service.encode_offset_cursor). The
            # tradeoff vs a true keyset is the usual OFFSET one - a concurrent
            # insert/delete can shift a row across a page boundary - which is
            # acceptable for a relevance search where page 1 is what matters.
            score = self._fuzzy_score_expr(q)
            ordering: list[Any] = [score.desc(), CostItem.code.asc(), cast(CostItem.id, String).asc()]
            # Items made of a hazardous material (asbestos-cement above all)
            # rank after every other hit, unless the search asks for one by
            # name. They stay in the results: removal and refurbishment work
            # is priced from them.
            if not query_names_a_hazard(q):
                ordering.insert(0, hazard_sql_flag(CostItem.description).asc())
            page_stmt = base.order_by(*ordering).offset(offset).limit(limit + 1)
            result = await self.session.execute(page_stmt)
            rows = [SimpleNamespace(**row) for row in result.mappings()] if lite else list(result.scalars().all())
            has_more = len(rows) > limit
            return rows[:limit], total, has_more

        # Apply keyset filter AFTER the count query so the total reflects
        # the full result set, not the post-cursor remainder.
        page_stmt = base
        if cursor is not None:
            cursor_code, cursor_id = cursor
            # Cast UUID column to text for the tiebreaker comparison -
            # SQLite stores UUIDs as VARCHAR(36) via the ``GUID`` type
            # decorator, and PostgreSQL has a built-in UUID → text cast.
            # Comparing on the string form keeps the ordering consistent
            # with what the encoded cursor carries.
            id_text = cast(CostItem.id, String)
            page_stmt = page_stmt.where(
                or_(
                    CostItem.code > cursor_code,
                    and_(CostItem.code == cursor_code, id_text > cursor_id),
                )
            )

        # Fetch limit+1 to detect "has_more" without an extra count query.
        # Order by the SAME ``cast(id, String)`` expression we use in the
        # keyset filter so the lexicographic ordering of cursor.id matches
        # the ORDER BY at the database - both SQLite (string-stored UUID)
        # and Postgres (UUID-with-text-cast) sort identically that way.
        page_stmt = (
            page_stmt.order_by(CostItem.code.asc(), cast(CostItem.id, String).asc())
            .offset(offset if cursor is None else 0)
            .limit(limit + 1)
        )
        result = await self.session.execute(page_stmt)
        rows = [SimpleNamespace(**row) for row in result.mappings()] if lite else list(result.scalars().all())
        has_more = len(rows) > limit
        items = rows[:limit]

        return items, total, has_more

    # ── Fuzzy (trigram) search helpers ────────────────────────────────────
    #
    # These power the typo- and word-order-tolerant ranking. Everything
    # degrades to the plain ILIKE keyset path when the extension is missing
    # (embedded runtime built via create_all, or a cluster where CREATE
    # EXTENSION was denied) or on a non-PostgreSQL bind, so recall never
    # regresses below the legacy substring behaviour.

    async def fuzzy_search_enabled(self, q: str | None, fuzzy: bool) -> bool:
        """Return True when the fuzzy trigram path should handle ``q``.

        Fuzzy ranking runs only when the caller opted in (``fuzzy``), there is a
        non-empty query, the bound backend is PostgreSQL, and pg_trgm is
        installed. Any other case returns False so the search falls back to the
        plain ILIKE + keyset path.
        """
        if not fuzzy or not q or not q.strip():
            return False
        bind = self.session.bind
        dialect = bind.dialect.name if bind is not None else ""
        if dialect != "postgresql":
            return False
        return await pg_trgm_available(self.session)

    def _fuzzy_recall_condition(self, q: str) -> Any:
        """Build the WHERE recall predicate for a fuzzy query.

        Keeps the substring (ILIKE) recall AND adds a trigram-similarity arm on
        description and code so a mistyped or reordered query still matches. The
        trigram arms are only added for queries of at least 3 characters (a
        trigram needs 3 characters); below that, similarity is meaningless and
        the ILIKE arms carry recall on their own.
        """
        q_norm = q.strip().lower()
        pattern = f"%{q}%"
        conditions: list[Any] = [
            CostItem.code.ilike(pattern),
            CostItem.description.ilike(pattern),
        ]
        if len(q_norm) >= 3:
            desc_lower = func.lower(CostItem.description)
            code_lower = func.lower(CostItem.code)
            conditions.append(func.word_similarity(q_norm, desc_lower) >= _FUZZY_SIMILARITY_THRESHOLD)
            conditions.append(func.similarity(code_lower, q_norm) >= _FUZZY_SIMILARITY_THRESHOLD)
        return or_(*conditions)

    def _fuzzy_score_expr(self, q: str) -> Any:
        """Relevance score expression: exact > prefix > trigram similarity.

        Returns ``tier + similarity`` where ``tier`` is 3.0 for an exact
        code/description match, 2.0 for a prefix match and 1.0 otherwise, and
        ``similarity`` is the greater of the description word-similarity and the
        code similarity (both 0..1). Ordering by this expression descending puts
        exact hits first, then prefixes, then the closest trigram matches. The
        tier gap (1.0) exceeds the maximum similarity bonus a lower tier can
        earn, so a lower tier never leapfrogs a higher one.
        """
        q_norm = q.strip().lower()
        desc_lower = func.lower(CostItem.description)
        code_lower = func.lower(CostItem.code)
        prefix = f"{q_norm}%"
        tier = case(
            (or_(code_lower == q_norm, desc_lower == q_norm), 3.0),
            (or_(code_lower.like(prefix), desc_lower.like(prefix)), 2.0),
            else_=1.0,
        )
        similarity = func.greatest(
            func.word_similarity(q_norm, desc_lower),
            func.similarity(code_lower, q_norm),
        )
        return tier + similarity

    async def ids_matching(
        self,
        *,
        unit: str | None = None,
        source: str | None = None,
        region: str | None = None,
        catalog_id: uuid.UUID | None = None,
        category: str | None = None,
        classification_path: str | None = None,
        resource_type: str | None = None,
    ) -> list[str]:
        """Ids of the active items a semantic search may rank, by the same filters as :meth:`search`."""
        stmt = _apply_structured_filters(
            select(CostItem.id).where(CostItem.is_active.is_(True)),
            unit=unit,
            source=source,
            region=region,
            catalog_id=catalog_id,
            category=category,
            classification_path=classification_path,
            resource_type=resource_type,
        )
        return [str(row[0]) for row in (await self.session.execute(stmt)).all()]

    async def search_for_autocomplete(
        self,
        *,
        q: str,
        region: str | None = None,
        limit: int = 8,
    ) -> list[CostItem]:
        """Autocomplete-tuned search: ORDER BY components-first IN SQL.

        Hot path for ``/v1/costs/autocomplete/``. The previous
        implementation fetched ``limit*3`` rows via the generic
        :meth:`search` then resorted them in Python by "items with
        components first" (richer cards for the estimator). On a 110k-row
        catalogue this issued a 24-row fetch + Python sort per keystroke
        when the user only ever saw 8 - pure waste.

        Pushing the priority into the ORDER BY uses the same single index
        the generic search already exploits (``ix_costs_active_code``)
        for the WHERE clause, then leans on the planner's tiebreaker
        sort over a tiny post-filter set. Result: 1 query, ``limit``
        rows returned, no Python-side resort.

        The "has components" predicate is encoded as a CASE expression so
        it compiles identically on SQLite (json_array_length) and
        PostgreSQL (jsonb_array_length). Empty JSON arrays sort AFTER
        non-empty ones (DESC on the CASE) which matches the legacy
        Python order ``(0 if has else 1, code)``.

        Args:
            q: Free-text match against code OR description. Expanded with
                multilingual construction synonyms (see
                :func:`synonym_text_predicate`) and kept as an escaped ``ILIKE``
                substring for the user's own word. Required - no q means use
                the generic listing endpoint.
            region: Optional region filter (e.g. ``"DE_BERLIN"``).
            limit: Hard cap on returned rows (matches the public endpoint
                cap of 20).

        Returns:
            Up to ``limit`` ``CostItem`` rows, items-with-components
            first then code-ascending.
        """
        base = select(CostItem).where(CostItem.is_active.is_(True))

        predicate = synonym_text_predicate(q)
        if predicate is not None:
            base = base.where(predicate)

        if region:
            base = base.where(CostItem.region == region)

        # Dialect-aware "has components" predicate. We treat any non-empty
        # JSON array as 1, empty/NULL as 0 - matches the Python ``_has_components``
        # helper the router used to call. Postgres ships JSONB whose
        # ``jsonb_array_length`` is the canonical helper; SQLite has
        # ``json_array_length`` which mirrors it semantically (both return
        # 0 for ``[]`` and NULL for non-arrays / NULL).
        #
        # Detect the dialect from THIS session's bind, not the global
        # ``app.database.engine``: under the PG test lane the global engine is
        # still SQLite while the session runs on PostgreSQL, and picking the
        # wrong branch emits ``json_array_length(jsonb)`` which PG rejects.
        dialect_name = self.session.bind.dialect.name if self.session.bind else "sqlite"
        if dialect_name == "sqlite":
            comp_len = func.coalesce(func.json_array_length(CostItem.components), 0)
        else:
            # CostItem.components is declared as generic ``JSON`` but
            # ``pg_optimizations`` rewrites it to JSONB on PostgreSQL DDL, so the
            # column is physically ``jsonb`` - and ``json_array_length(jsonb)``
            # does NOT exist on PG (it raises "function does not exist"). The
            # JSONB-domain helper is ``jsonb_array_length``; same coalesce
            # semantics so NULL rows sort AFTER empty arrays.
            comp_len = func.coalesce(func.jsonb_array_length(CostItem.components), 0)

        # CASE(comp_len > 0 → 1 else 0) - items WITH components first.
        # DESC so the "1" rows lead.
        from sqlalchemy import case

        priority = case((comp_len > 0, 1), else_=0).label("priority")

        ordering: list[Any] = [priority.desc(), CostItem.code.asc()]
        # Hazardous-material items after the rest, as in :meth:`search`.
        if not query_names_a_hazard(q):
            ordering.insert(0, hazard_sql_flag(CostItem.description).asc())
        stmt = base.order_by(*ordering).limit(limit)
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def category_tree(
        self,
        region: str | None = None,
        depth: int = 4,
        parent_path: str | None = None,
        catalog_id: uuid.UUID | None = None,
    ) -> list[dict[str, Any]]:
        """Aggregate cost items into a classification tree.

        Runs a single GROUP BY across the requested classification depths
        and nests the resulting flat rows in Python. NULL / empty values
        at any depth coalesce into the :data:`UNSPECIFIED_CATEGORY`
        sentinel so the frontend can localize the label.

        Args:
            region: Optional region filter (e.g. ``"DE_BERLIN"``). When
                ``None``, every active region contributes.
            depth: How many classification levels to return (1..4). Lower
                depth = much cheaper query (fewer GROUP BY columns and
                fewer output rows). The modal opens with ``depth=2`` to
                paint the sidebar within ~150 ms even on cold catalogs;
                deeper levels are reachable via ``classification_path``
                filtering on the search query, which doesn't need them
                pre-aggregated.
            parent_path: Optional slash-delimited prefix to scope the
                aggregation to a sub-branch (e.g. ``"Concrete/Walls"``).
                Reuses :func:`_split_classification_path` for empty-segment
                wildcard semantics. Returned nodes start at ``depth+1``
                relative to the root, but the caller renders them as if
                they were a fresh top-level - combine with the existing
                cached top-level tree on the client to lazily extend.

        Returns:
            A list of root nodes, each shaped as
            ``{"name": str, "count": int, "children": [...]}``.
        """
        depth = max(1, min(4, depth))

        # Build the extracted expressions and label them so we can access
        # by name on the result rows. coalesce() doesn't help here
        # (json_extract returns NULL for missing keys, which IS what we
        # want to detect) - we coerce in Python instead so empty strings
        # and missing keys collapse into the same sentinel.
        all_exprs = [_classification_expr(key) for key in _CLASSIFICATION_DEPTHS]
        all_cols = [expr.label(key) for expr, key in zip(all_exprs, _CLASSIFICATION_DEPTHS, strict=True)]
        cnt = func.count(CostItem.id).label("cnt")

        # Slice to requested depth.  The GROUP BY expression list and the row
        # tuple length follow the same slice so the Python loop below
        # iterates the correct number of segments per row. GROUP BY must
        # reference the actual JSONB-extraction *expressions*, not the SELECT
        # aliases: PostgreSQL rejects ``GROUP BY <output-alias>`` (the column
        # "collection" does not exist), while SQLite accepted it as a
        # non-standard extension.
        active_cols = all_cols[:depth]
        active_exprs = all_exprs[:depth]
        active_keys = list(_CLASSIFICATION_DEPTHS[:depth])  # label names for row access

        stmt = select(*active_cols, cnt).where(CostItem.is_active.is_(True)).group_by(*active_exprs)
        if region:
            stmt = stmt.where(CostItem.region == region)
        if catalog_id is not None:
            stmt = stmt.where(CostItem.catalog_id == catalog_id)

        # When a parent prefix is supplied, AND in equality filters at the
        # appropriate depths so we only aggregate the sub-branch.
        if parent_path:
            for depth_idx, segment in enumerate(_split_classification_path(parent_path)):
                if segment is None:
                    continue
                stmt = stmt.where(_classification_predicate(_CLASSIFICATION_DEPTHS[depth_idx], segment))

        result = await self.session.execute(stmt)
        rows = result.all()

        # Nested dict accumulator: {collection: {"count": N, "children":
        # {department: {"count": N, "children": {section: {...}}}}}}
        tree: dict[str, dict[str, Any]] = {}

        def _norm(val: object) -> str:
            if val is None:
                return UNSPECIFIED_CATEGORY
            text = str(val).strip()
            return text if text else UNSPECIFIED_CATEGORY

        for row in rows:
            path = tuple(_norm(getattr(row, key)) for key in active_keys)
            count = int(row.cnt)
            level: dict[str, dict[str, Any]] = tree
            for segment in path:
                node = level.setdefault(segment, {"count": 0, "children": {}})
                node["count"] += count
                level = node["children"]

        # Convert nested dicts to the public list-of-nodes shape, sorted
        # alphabetically at each level for stable output (the sentinel
        # sorts last to keep "real" labels at the top).
        def _to_list(level_dict: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
            sorted_items = sorted(
                level_dict.items(),
                key=lambda kv: (kv[0] == UNSPECIFIED_CATEGORY, kv[0].lower(), kv[0]),
            )
            return [
                {
                    "name": name,
                    "count": node["count"],
                    "children": _to_list(node["children"]),
                }
                for name, node in sorted_items
            ]

        return _to_list(tree)
