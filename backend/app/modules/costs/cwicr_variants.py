# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠Resource-variant catalogs of a CWICR base: one builder, two callers.

A CWICR work item can carry abstract-resource rows ("Ready-mix concrete" with a
list of grades and prices). Two shapes come out of them:

* per component: the catalog of one abstract resource, stamped on the matching
  entry of ``components`` as ``available_variants`` / ``available_variant_stats``;
* per position: ``metadata["variants"]`` / ``metadata["variant_stats"]``, read
  from the first abstract row of the work item.

The importer (``router._import_cwicr_codes``) builds both while it creates a row.
Catalogs imported before variant support, or by a version that dropped them, have
no variants, and the importer's ``ON CONFLICT DO NOTHING`` never revisits an
existing row. :func:`backfill_region_variants` reads the parquet again and adds
only what is missing to the rows already in the database.
"""

from __future__ import annotations

import bisect
import logging
import math
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from typing import Any

import pandas as pd

logger = logging.getLogger(__name__)

# Columns the importer aggregates per work item (first non-null value). It does
# not aggregate ``common_start``, so position-level ``full_label`` has no common
# prefix; the backfill keeps that to match a fresh import.
POSITION_VARIANT_COLUMNS: tuple[str, ...] = (
    "price_abstract_resource_variable_parts",
    "price_abstract_resource_est_price_all_values",
    "price_abstract_resource_position_count",
    "price_abstract_resource_est_price_min",
    "price_abstract_resource_est_price_max",
    "price_abstract_resource_est_price_mean",
    "price_abstract_resource_est_price_median",
    "price_abstract_resource_unit",
    "price_abstract_resource_group_per_unit",
    "price_abstract_resource_est_price_all_values_per_unit",
)

# What the per-component builder reads from each abstract row.
_COMPONENT_COLUMNS: tuple[str, ...] = (
    "rate_code",
    "resource_code",
    "price_abstract_resource_variable_parts",
    "price_abstract_resource_est_price_all_values",
    "price_abstract_resource_est_price_all_values_per_unit",
    "price_abstract_resource_common_start",
    "price_abstract_resource_est_price_min",
    "price_abstract_resource_est_price_max",
    "price_abstract_resource_est_price_mean",
    "price_abstract_resource_est_price_median",
    "price_abstract_resource_unit",
    "price_abstract_resource_group_per_unit",
)

_PARTS = "price_abstract_resource_variable_parts"
_CODE_MAX = 100


def safe_float(v: object) -> float:
    if v is None:
        return 0.0
    try:
        f = float(v)  # type: ignore[arg-type]
        return 0.0 if math.isnan(f) else f
    except (ValueError, TypeError):
        return 0.0


def safe_str(v: object) -> str:
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return ""
    return str(v).strip()


def split_bullets(value: object) -> list[str]:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return []
    return [p.strip() for p in str(value).split("•") if p.strip()]


def strip_unit_prefix(tok: str) -> str:
    # First per-unit token can be prefixed with a unit marker
    # (e.g. ``м3=20688.85``) - strip it so we can parse the number.
    if "=" in tok:
        return tok.split("=", 1)[1].strip()
    return tok


def _variant_entries(labels: list[str], values: list[str], pu_vals: list[str], common_start: str) -> list[dict]:
    """The picker entries of one abstract resource; non-positive prices are dropped."""
    variants: list[dict] = []
    for i, (lbl, val) in enumerate(zip(labels, values, strict=False)):
        v = safe_float(val)
        if v <= 0:
            continue
        variable_part = lbl[:200]
        full_label = (f"{common_start} {variable_part}".strip() if common_start else variable_part)[:400]
        variants.append(
            {
                "index": i,
                "label": variable_part,
                "full_label": full_label,
                "price": round(v, 2),
                "price_per_unit": round(safe_float(pu_vals[i]), 4) if i < len(pu_vals) else None,
            }
        )
    return variants


def build_component_variant_catalogs(df: pd.DataFrame) -> dict[tuple[str, str], dict[str, Any]]:
    """Index the abstract-resource rows of ``df`` by ``(rate_code, resource_code)``.

    Each rate_code can have several abstract rows, one per variable component
    (formwork type, board type, crane type). Each carries its own variant list,
    so the catalog is indexed per component instead of "first row wins".
    """
    out: dict[tuple[str, str], dict[str, Any]] = {}
    if _PARTS not in df.columns or "resource_code" not in df.columns:
        return out
    abs_mask = df[_PARTS].fillna("").astype(str).str.len() > 0
    # Narrow to the columns the loop reads: ``iterrows`` over all ~85 parquet
    # columns materialises a Series per row.
    cols = [c for c in _COMPONENT_COLUMNS if c in df.columns]
    for _, r in df.loc[abs_mask, cols].iterrows():
        rc = safe_str(r.get("rate_code", ""))
        rescode = safe_str(r.get("resource_code", ""))
        if not rc or not rescode:
            continue
        labels = split_bullets(r.get(_PARTS))
        values = split_bullets(r.get("price_abstract_resource_est_price_all_values"))
        pu_vals = [
            strip_unit_prefix(t) for t in split_bullets(r.get("price_abstract_resource_est_price_all_values_per_unit"))
        ]
        if not labels or len(labels) < 2:
            continue
        # Many rate rows have an empty ``..._all_values`` column and only the
        # ``_per_unit`` series populated; fall back to it.
        if len(values) != len(labels) and len(pu_vals) == len(labels):
            values = pu_vals
        if len(values) != len(labels):
            continue
        # ``common_start`` is the shared abstract-resource base name that
        # prefixes every variant's variable part; ``full_label`` is the
        # composed name the BOQ row shows after a pick.
        common_start = safe_str(r.get("price_abstract_resource_common_start"))[:240]
        variants_l = _variant_entries(labels, values, pu_vals, common_start)
        if not variants_l:
            continue
        out[(rc, rescode)] = {
            "variants": variants_l,
            "variant_stats": {
                "min": round(safe_float(r.get("price_abstract_resource_est_price_min")), 2),
                "max": round(safe_float(r.get("price_abstract_resource_est_price_max")), 2),
                "mean": round(safe_float(r.get("price_abstract_resource_est_price_mean")), 2),
                "median": round(safe_float(r.get("price_abstract_resource_est_price_median")), 2),
                "unit": safe_str(r.get("price_abstract_resource_unit"))[:20],
                "group": safe_str(r.get("price_abstract_resource_group_per_unit"))[:120],
                "count": len(variants_l),
                "common_start": common_start,
            },
        }
    return out


def build_position_variants(row: Mapping[str, Any] | pd.Series) -> tuple[list[dict], dict[str, Any]] | None:
    """The position-level variant list and stats of one work item, or ``None``.

    ``row`` holds the first non-empty value of each abstract column of the item.
    """
    labels = split_bullets(row.get(_PARTS))
    values = split_bullets(row.get("price_abstract_resource_est_price_all_values"))
    pu_vals = [
        strip_unit_prefix(t) for t in split_bullets(row.get("price_abstract_resource_est_price_all_values_per_unit"))
    ]
    # Some rate rows have an empty ``..._all_values`` series and only the
    # per-unit one is populated.
    if labels and len(values) != len(labels) and len(pu_vals) == len(labels):
        values = pu_vals
    common_start = safe_str(row.get("price_abstract_resource_common_start"))[:240]
    # position_count is a single per-rate_code total in the parquet, not per-variant.
    total_position_count = int(safe_float(row.get("price_abstract_resource_position_count")))
    if not (labels and len(labels) > 1 and len(values) == len(labels)):
        return None
    variants = _variant_entries(labels, values, pu_vals, common_start)
    if not variants:
        return None
    stats = {
        "min": round(safe_float(row.get("price_abstract_resource_est_price_min")), 2),
        "max": round(safe_float(row.get("price_abstract_resource_est_price_max")), 2),
        "mean": round(safe_float(row.get("price_abstract_resource_est_price_mean")), 2),
        "median": round(safe_float(row.get("price_abstract_resource_est_price_median")), 2),
        "unit": safe_str(row.get("price_abstract_resource_unit"))[:20],
        "group": safe_str(row.get("price_abstract_resource_group_per_unit"))[:120],
        "count": len(variants),
        "position_count": total_position_count,
        "common_start": common_start,
    }
    return variants, stats


# ── Backfill ────────────────────────────────────────────────────────────────


def _norm_resource_code(code: object) -> str:
    """Resource codes read from a float column carry a ``.0`` that an int column lacks."""
    text = safe_str(code)
    return text[:-2] if text.endswith(".0") else text


class _VariantIndex:
    """What a parquet says about variants: per component and per position."""

    def __init__(self) -> None:
        self.components: dict[tuple[str, str], dict[str, Any]] = {}
        self.positions: dict[str, tuple[list[dict], dict[str, Any]]] = {}

    def codes(self) -> list[str]:
        return sorted({c for c, _ in self.components} | set(self.positions))


_SPILL_GROUP_ROWS = 1000


def _spill_variant_rows(parquet_path: str | Path, spill_path: Path, batch_rows: int = 30_000) -> int:
    """Write the rows that carry abstract-resource data to ``spill_path``; returns their count.

    A base has ~900k rows and under 5% of them carry variants, but those rows hold
    hundreds of MB of text. The source is read in small batches over the needed
    columns only, each batch keeps just its rows with any abstract value, and the
    kept rows go straight to a small parquet file (file order, fixed-size row
    groups) instead of staying in memory.
    """
    import pyarrow as pa
    import pyarrow.compute as pc
    import pyarrow.parquet as pq

    parquet = pq.ParquetFile(str(parquet_path), buffer_size=1 << 20)
    by_lower = {n.strip().lower(): n for n in parquet.schema_arrow.names}
    if "rate_code" not in by_lower or _PARTS not in by_lower:
        return 0
    flags = [by_lower[k] for k in POSITION_VARIANT_COLUMNS if k in by_lower]
    keys = [
        by_lower[k] for k in ("rate_code", "resource_code", "price_abstract_resource_common_start") if k in by_lower
    ]
    columns = list(dict.fromkeys(flags + keys))
    writer = None
    pending: list[Any] = []
    pending_rows = 0
    total = 0

    def _flush(final: bool) -> None:
        nonlocal writer, pending, pending_rows
        while pending_rows >= _SPILL_GROUP_ROWS or (final and pending_rows):
            table = pa.concat_tables(pending)
            head, rest = table.slice(0, _SPILL_GROUP_ROWS), table.slice(_SPILL_GROUP_ROWS)
            head = head.rename_columns([str(n).strip().lower() for n in head.column_names])
            if writer is None:
                writer = pq.ParquetWriter(str(spill_path), head.schema, compression="zstd")
            writer.write_table(head, row_group_size=_SPILL_GROUP_ROWS)
            pending = [rest] if rest.num_rows else []
            pending_rows = rest.num_rows

    try:
        for batch in parquet.iter_batches(batch_size=batch_rows, columns=columns):
            mask = None
            for name in flags:
                valid = pc.is_valid(batch.column(name))
                mask = valid if mask is None else pc.or_(mask, valid)
            if mask is None:
                continue
            kept = pa.Table.from_batches([batch]).filter(mask)
            if kept.num_rows:
                pending.append(kept)
                pending_rows += kept.num_rows
                total += kept.num_rows
                _flush(False)
        _flush(True)
    finally:
        if writer is not None:
            writer.close()
    return total


def iter_variant_indexes(parquet_path: str | Path, chunk_codes: int = 50) -> Iterator[_VariantIndex]:
    """Variant indexes of the parquet, a few dozen rate codes at a time.

    The variant data of a whole base is hundreds of MB once built, so it is never
    held at once: the variant rows are spilled to a temporary parquet, and each
    chunk of rate codes is read back, turned into catalogs, and dropped by the
    caller once used.
    """
    import tempfile

    import pyarrow.parquet as pq

    with tempfile.TemporaryDirectory(prefix="cwicr_variants_", ignore_cleanup_errors=True) as tmp:
        spill = Path(tmp) / "variant_rows.parquet"
        if not _spill_variant_rows(parquet_path, spill):
            return
        spilled = pq.ParquetFile(str(spill))
        try:
            yield from _spilled_indexes(spilled, chunk_codes)
        finally:
            spilled.close()


def _spilled_indexes(spilled: Any, chunk_codes: int) -> Iterator[_VariantIndex]:
    sizes = [spilled.metadata.row_group(i).num_rows for i in range(spilled.num_row_groups)]
    starts = [sum(sizes[:i]) for i in range(len(sizes))]
    codes = [safe_str(v)[:_CODE_MAX] for v in spilled.read(columns=["rate_code"]).column(0).to_pylist()]
    rows_of: dict[str, list[int]] = {}
    for row, code in enumerate(codes):
        if code:
            rows_of.setdefault(code, []).append(row)
    names = list(rows_of)
    for start in range(0, len(names), chunk_codes):
        chunk = names[start : start + chunk_codes]
        rows = sorted(r for code in chunk for r in rows_of[code])
        groups = sorted({bisect.bisect_right(starts, r) - 1 for r in rows})
        offset = {g: sum(sizes[h] for h in groups if h < g) for g in groups}
        local = [offset[g] + r - starts[g] for r in rows for g in (bisect.bisect_right(starts, r) - 1,)]
        frame = spilled.read_row_groups(groups).take(local).to_pandas()
        frame["rate_code"] = [codes[r] for r in rows]
        index = _VariantIndex()
        for (rc, rescode), data in build_component_variant_catalogs(frame).items():
            index.components[(rc, _norm_resource_code(rescode))] = data
        # Per position: the first non-null value of every abstract column in
        # file order, which is what the importer's ``groupby().first()`` takes.
        present = [c for c in POSITION_VARIANT_COLUMNS if c in frame.columns]
        sub = frame[frame[present].notna().any(axis=1)]
        for code, values in sub.groupby("rate_code", sort=False)[present].first().iterrows():
            built = build_position_variants(values)
            if built is not None:
                index.positions[str(code)] = built
        del frame, sub
        yield index


def build_variant_index(parquet_path: str | Path) -> _VariantIndex:
    """The whole parquet's variant index in one piece; for small files and tests."""
    merged = _VariantIndex()
    for part in iter_variant_indexes(parquet_path):
        merged.components.update(part.components)
        merged.positions.update(part.positions)
    return merged


def plan_row_update(
    code: str,
    metadata: dict[str, Any] | None,
    components: list[Any] | None,
    index: _VariantIndex,
) -> tuple[dict[str, Any] | None, list[Any] | None, list[str]]:
    """Missing variant keys for one stored row.

    Returns ``(new_metadata, new_components, what)``; an element is ``None`` when
    that part needs no change. Existing keys are never replaced.
    """
    what: list[str] = []
    new_meta: dict[str, Any] | None = None
    new_comps: list[Any] | None = None

    built = index.positions.get(code)
    meta = metadata if isinstance(metadata, dict) else {}
    if built is not None and "variants" not in meta:
        new_meta = dict(meta)
        new_meta["variants"] = built[0]
        if "variant_stats" not in new_meta:
            new_meta["variant_stats"] = built[1]
        what.append("variants")

    if isinstance(components, list) and components:
        stamped: list[Any] | None = None
        for i, comp in enumerate(components):
            if not isinstance(comp, dict) or "available_variants" in comp:
                continue
            data = index.components.get((code, _norm_resource_code(comp.get("code"))))
            if data is None:
                continue
            if stamped is None:
                stamped = list(components)
            patched = dict(comp)
            patched["available_variants"] = data["variants"]
            if "available_variant_stats" not in patched:
                patched["available_variant_stats"] = data["variant_stats"]
            stamped[i] = patched
        if stamped is not None:
            new_comps = stamped
            what.append("components")
    return new_meta, new_comps, what


def backfill_region_variants(
    engine_or_url: Any,
    region: str,
    parquet_path: str | Path,
    *,
    apply: bool = False,
    chunk_size: int = 50,
    on_change: Callable[[str, list[str]], None] | None = None,
) -> dict[str, Any]:
    """Add missing variant data to the CWICR rows already stored for ``region``.

    ``engine_or_url`` is a sync SQLAlchemy engine or URL (PostgreSQL or SQLite).
    Only rows with ``source = 'cwicr'`` are considered, and only absent keys are
    added: rate, description and every other metadata key stay as they are, and a
    row that already has ``variants`` is left alone. Without ``apply`` nothing is
    written and the result says what would change. Idempotent.
    """
    import sqlalchemy as sa
    from sqlalchemy.pool import NullPool

    from app.modules.costs.models import CostItem

    own_engine = isinstance(engine_or_url, str)
    engine = sa.create_engine(engine_or_url, poolclass=NullPool) if own_engine else engine_or_url
    table = CostItem.__table__
    c = table.c
    meta_col = c["metadata"]

    result: dict[str, Any] = {
        "region": region,
        "applied": apply,
        "variant_catalogs": 0,
        "position_catalogs": 0,
        "rows_scanned": 0,
        "rows_changed": 0,
        "positions_filled": 0,
        "components_stamped": 0,
    }
    try:
        for index in iter_variant_indexes(parquet_path, chunk_size):
            result["variant_catalogs"] += len(index.components)
            result["position_catalogs"] += len(index.positions)
            chunk = index.codes()
            with engine.begin() as conn:
                rows = conn.execute(
                    sa.select(c.id, c.code, meta_col, c.components).where(
                        c.region == region, c.source == "cwicr", c.code.in_(chunk)
                    )
                ).all()
                meta_updates: list[dict[str, Any]] = []
                comp_updates: list[dict[str, Any]] = []
                for row_id, code, metadata, components in rows:
                    result["rows_scanned"] += 1
                    new_meta, new_comps, what = plan_row_update(code, metadata, components, index)
                    if not what:
                        continue
                    result["rows_changed"] += 1
                    if new_meta is not None:
                        result["positions_filled"] += 1
                        meta_updates.append({"b_id": row_id, "b_val": new_meta})
                    if new_comps is not None:
                        result["components_stamped"] += sum(
                            1
                            for old, new in zip(components, new_comps, strict=True)
                            if isinstance(new, dict) and "available_variants" in new and old is not new
                        )
                        comp_updates.append({"b_id": row_id, "b_val": new_comps})
                    if on_change is not None:
                        on_change(code, what)
                if apply and meta_updates:
                    conn.execute(
                        table.update().where(c.id == sa.bindparam("b_id")).values({meta_col: sa.bindparam("b_val")}),
                        meta_updates,
                    )
                if apply and comp_updates:
                    conn.execute(
                        table.update()
                        .where(c.id == sa.bindparam("b_id"))
                        .values({c.components: sa.bindparam("b_val")}),
                        comp_updates,
                    )
    finally:
        if own_engine:
            engine.dispose()
    logger.info("CWICR variant backfill %s: %s", region, result)
    return result
