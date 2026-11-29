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
import re
from collections.abc import Callable, Iterator, Mapping
from datetime import date, datetime
from pathlib import Path
from typing import Any, NamedTuple

import pandas as pd

logger = logging.getLogger(__name__)

# Columns the importer aggregates per work item (first non-null value).
POSITION_VARIANT_COLUMNS: tuple[str, ...] = (
    "price_abstract_resource_common_start",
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


def per_unit_series(value: object) -> tuple[list[str], str]:
    """The per-unit price tokens of an abstract resource and their unit.

    ``"m3=10.5 • 11 • 12"`` gives ``(["10.5", "11", "12"], "m3")``. A series that
    holds several unit groups (``"10 m2=623.7, m=93.7 • 110.8"``) cannot be lined
    up with the variant labels, so it gives nothing.
    """
    tokens = split_bullets(value)
    if not tokens or any("=" in t for t in tokens[1:]) or _UNIT_GROUP_RE.search(tokens[0]):
        return [], ""
    unit = ""
    if "=" in tokens[0]:
        unit, first = (p.strip() for p in tokens[0].split("=", 1))
        tokens[0] = first
    return tokens, unit[:20]


_UNIT_GROUP_RE = re.compile(r",\s*[^,=•]+=")


def _median(values: list[float]) -> float:
    ordered = sorted(values)
    mid = len(ordered) // 2
    return ordered[mid] if len(ordered) % 2 else (ordered[mid - 1] + ordered[mid]) / 2


def _list_scale(prices: list[float], row: Mapping[str, Any] | pd.Series) -> float | None:
    """The factor that puts the listed prices on the base's own price level, if any.

    Some bases list the variant prices on another price level than the base's
    ``est_price_min/median/max`` and the item's own rate: one set of prices, a
    constant factor apart. When min, median and max all differ by the same factor
    (within 1%), it is returned rounded to 4 places; ``None`` when they agree or
    are not one set.
    """
    est = [safe_float(row.get(f"price_abstract_resource_est_price_{k}")) for k in ("min", "median", "max")]
    if not prices or min(est) <= 0:
        return None
    listed = [min(prices), _median(prices), max(prices)]
    ratios = [e / v for e, v in zip(est, listed, strict=True)]
    if max(ratios) - min(ratios) > 0.01 * max(ratios):
        return None
    factor = round(sum(ratios) / len(ratios), 4)
    return None if abs(factor - 1) <= 0.005 else factor


def _variant_entries(labels: list[str], values: list[str], pu_vals: list[str], common_start: str) -> list[dict]:
    """The picker entries of one abstract resource; non-positive prices are dropped.

    ``price_per_unit`` is ``None`` when the per-unit series is missing, does not
    line up with the labels, or holds no positive price for that variant.
    """
    aligned_pu = pu_vals if len(pu_vals) == len(labels) else []
    variants: list[dict] = []
    for i, (lbl, val) in enumerate(zip(labels, values, strict=False)):
        v = safe_float(val)
        if v <= 0:
            continue
        variable_part = lbl[:200]
        full_label = (f"{common_start} {variable_part}".strip() if common_start else variable_part)[:400]
        pu = safe_float(aligned_pu[i]) if aligned_pu else 0.0
        variants.append(
            {
                "index": i,
                "label": variable_part,
                "full_label": full_label,
                "price": round(v, 2),
                "price_per_unit": round(pu, 4) if pu > 0 else None,
            }
        )
    return variants


def _catalog(row: Mapping[str, Any] | pd.Series) -> tuple[list[dict], dict[str, Any]] | None:
    """Variants and statistics of one abstract-resource row, or ``None``.

    The statistics are taken from the listed prices, so the range, median and
    mean always describe the list they sit next to (``basis: "list"``).
    """
    labels = split_bullets(row.get(_PARTS))
    values = split_bullets(row.get("price_abstract_resource_est_price_all_values"))
    pu_vals, pu_unit = per_unit_series(row.get("price_abstract_resource_est_price_all_values_per_unit"))
    # Many rate rows have an empty ``..._all_values`` column and only the
    # ``_per_unit`` series populated; fall back to it.
    if labels and len(values) != len(labels) and len(pu_vals) == len(labels):
        values = pu_vals
    if len(labels) < 2 or len(values) != len(labels):
        return None
    # ``common_start`` is the shared abstract-resource base name that prefixes
    # every variant's variable part; ``full_label`` is the composed name.
    common_start = safe_str(row.get("price_abstract_resource_common_start"))[:240]
    variants = _variant_entries(labels, values, pu_vals, common_start)
    if not variants:
        return None
    scale = _list_scale([v["price"] for v in variants], row)
    if scale is not None:
        for v in variants:
            v["price"] = round(v["price"] * scale, 2)
    prices = [v["price"] for v in variants]
    stats: dict[str, Any] = {
        "min": round(min(prices), 2),
        "max": round(max(prices), 2),
        "mean": round(sum(prices) / len(prices), 2),
        "median": round(_median(prices), 2),
        "unit": safe_str(row.get("price_abstract_resource_unit"))[:20],
        "group": safe_str(row.get("price_abstract_resource_group_per_unit"))[:120],
        "count": len(variants),
        "common_start": common_start,
        "basis": "list",
    }
    if scale is not None:
        stats["scale"] = scale
    if pu_unit and any(v["price_per_unit"] is not None for v in variants):
        stats["per_unit"] = pu_unit
    return variants, stats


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
        built = _catalog(r)
        if built is None:
            continue
        out[(rc, rescode)] = {"variants": built[0], "variant_stats": built[1]}
    return out


def build_position_variants(row: Mapping[str, Any] | pd.Series) -> tuple[list[dict], dict[str, Any]] | None:
    """The position-level variant list and stats of one work item, or ``None``.

    ``row`` holds the first non-empty value of each abstract column of the item.
    """
    built = _catalog(row)
    if built is None:
        return None
    variants, stats = built
    # position_count is a single per-rate_code total in the parquet, not per-variant.
    stats["position_count"] = int(safe_float(row.get("price_abstract_resource_position_count")))
    return variants, stats


# ── Position facts and resource attributes ──────────────────────────────────

# Data revision of a stored CWICR row. A region without any row at this revision
# is brought up to it by the backfill when it is loaded again.
CWICR_DATA_REV = 2

# Per work item, parquet column -> ``metadata`` key; the first positive value.
POSITION_FACT_COLUMNS: tuple[tuple[str, str], ...] = (
    ("labor_hours_construction_workers", "labor_hours_workers"),
    ("labor_hours_operators", "labor_hours_operators"),
    ("labor_hours_engineers", "labor_hours_engineers"),
    ("count_people_per_day", "people_per_day"),
)
# Per work item, parquet column -> ``classification`` key; the first non-empty text.
CLASSIFICATION_FACT_COLUMNS: tuple[tuple[str, str], ...] = (
    ("masterformat_division", "masterformat"),
    ("masterformat_section_title", "masterformat_title"),
)
MASS_COLUMNS = ("mass_value", "mass_unit")
MACHINE_CLASS_COLUMNS = ("machine_class3_name", "machine_class2_name")
OPERATOR_GRADE_COLUMN = "personnel_operator_grade"
PRICE_DATE_COLUMN = "conversion_date"

FACT_COLUMNS: tuple[str, ...] = (
    *(c for c, _ in POSITION_FACT_COLUMNS),
    *(c for c, _ in CLASSIFICATION_FACT_COLUMNS),
    *MASS_COLUMNS,
    *MACHINE_CLASS_COLUMNS,
    OPERATOR_GRADE_COLUMN,
)

# A machine's operator line carries the same opaque code shape in every regional
# CWICR base (two, six and six letters; labour lines end in four), whatever
# language the ``row_type`` text is in.
OPERATOR_CODE_RE = re.compile(r"^[A-Z]{2}_[A-Z]{6}_[A-Z]{6}$")


def _first_positive(df: pd.DataFrame, column: str) -> pd.Series:
    values = pd.to_numeric(df[column], errors="coerce")
    keep = values > 0
    return values[keep].groupby(df.loc[keep, "rate_code"], sort=False).first()


def _first_text(df: pd.DataFrame, column: str) -> pd.Series:
    text = df[column].fillna("").astype(str).str.strip()
    keep = text.str.len() > 0
    return text[keep].groupby(df.loc[keep, "rate_code"], sort=False).first()


def position_facts(df: pd.DataFrame) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, str]]]:
    """Metadata and classification facts per raw rate code of ``df``.

    Labour hours by trade, people per day and the item's mass go to
    ``metadata``; the MasterFormat division and title to ``classification``.
    Only present, positive or non-empty values are kept.
    """
    meta: dict[str, dict[str, Any]] = {}
    cls: dict[str, dict[str, str]] = {}
    if "rate_code" not in df.columns:
        return meta, cls
    for column, key in POSITION_FACT_COLUMNS:
        if column in df.columns:
            for code, value in _first_positive(df, column).items():
                meta.setdefault(str(code), {})[key] = round(float(value), 2)
    if all(c in df.columns for c in MASS_COLUMNS):
        values = pd.to_numeric(df["mass_value"], errors="coerce")
        rows = df.loc[values > 0, ["rate_code", "mass_unit"]].assign(_v=values[values > 0])
        for code, first in rows.groupby("rate_code", sort=False).first().iterrows():
            unit = safe_str(first["mass_unit"])[:20]
            if unit:
                meta.setdefault(str(code), {}).update({"mass_value": round(float(first["_v"]), 3), "mass_unit": unit})
    for column, key in CLASSIFICATION_FACT_COLUMNS:
        if column in df.columns:
            for code, value in _first_text(df, column).items():
                cls.setdefault(str(code), {})[key] = value[:120]
    return meta, cls


def resource_attributes(df: pd.DataFrame) -> dict[tuple[str, str], dict[str, str]]:
    """Machine class and operator grade per ``(raw rate code, raw resource code)``.

    The class comes from the most specific machine class column present; the
    grade only from operator rows (a machine row whose resource code has the
    operator code shape). Which component may carry which key is decided where they
    are stamped (:func:`stamp_resource_attributes`).
    """
    out: dict[tuple[str, str], dict[str, str]] = {}
    if "rate_code" not in df.columns or "resource_code" not in df.columns:
        return out
    codes = df["resource_code"].fillna("").astype(str).str.slice(0, 50)
    klass = pd.Series("", index=df.index)
    for column in reversed(MACHINE_CLASS_COLUMNS):
        if column in df.columns:
            text = df[column].fillna("").astype(str).str.strip()
            klass = text.where(text.str.len() > 0, klass)
    grade = (
        df[OPERATOR_GRADE_COLUMN].map(_grade_text)
        if OPERATOR_GRADE_COLUMN in df.columns
        else pd.Series("", index=df.index)
    )
    grade = grade.where(codes.str.match(OPERATOR_CODE_RE.pattern), "")
    keep = (klass.str.len() > 0) | (grade.str.len() > 0)
    for rc, cd, k, g in zip(df.loc[keep, "rate_code"], codes[keep], klass[keep], grade[keep], strict=True):
        entry = out.setdefault((str(rc), cd), {})
        if k and "machine_class" not in entry:
            entry["machine_class"] = k[:80]
        if g and "grade" not in entry:
            entry["grade"] = g
    return out


def _grade_text(value: object) -> str:
    """``6.0`` -> ``"6"``, ``9.3`` -> ``"9.3"``; empty when there is no grade."""
    f = safe_float(value)
    if f <= 0:
        return ""
    return str(int(f)) if f.is_integer() else f"{f:g}"


def stamp_resource_attributes(comp: dict[str, Any], attrs: Mapping[str, str] | None) -> bool:
    """Add the missing attributes ``attrs`` allows for ``comp``'s type; True when one was added."""
    if not attrs:
        return False
    key = {"equipment": "machine_class", "operator": "grade"}.get(str(comp.get("type") or ""))
    if key is None or key in comp or not attrs.get(key):
        return False
    comp[key] = attrs[key]
    return True


def is_operator_code(code: object) -> bool:
    return bool(OPERATOR_CODE_RE.match(safe_str(code)))


def parquet_price_date(parquet_path: str | Path) -> date | None:
    """The base's price date (``conversion_date``), read from the first row that has one."""
    import pyarrow.parquet as pq

    parquet = pq.ParquetFile(str(parquet_path))
    names = {n.strip().lower(): n for n in parquet.schema_arrow.names}
    if PRICE_DATE_COLUMN not in names:
        return None
    for batch in parquet.iter_batches(batch_size=10_000, columns=[names[PRICE_DATE_COLUMN]]):
        for value in batch.column(0).to_pylist():
            parsed = _as_date(value)
            if parsed is not None:
                return parsed
    return None


def _as_date(value: object) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = safe_str(value)[:10]
    try:
        return date.fromisoformat(text) if len(text) == 10 else None
    except ValueError:
        return None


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


# ── Facts index (backfill) ──────────────────────────────────────────────────


class RowFacts(NamedTuple):
    """What the parquet says about one work item beyond its variants."""

    metadata: dict[str, Any]
    classification: dict[str, str]
    # Keyed by normalised resource code.
    resources: dict[str, dict[str, str]]


_CLASSIFICATION_KEYS = frozenset(k for _, k in CLASSIFICATION_FACT_COLUMNS)
_RESOURCE_FRAME_COLUMNS = ["code", "rescode", "machine_class", "grade"]


def _present(value: object) -> bool:
    if value is None or value == "":
        return False
    return not (isinstance(value, float) and math.isnan(value))


class _FactIndex:
    """Position facts and resource attributes of a whole base, held compactly.

    Two frames instead of ~300k Python dicts: per stored code its facts, and per
    (stored code, resource code) the machine class and operator grade.
    """

    def __init__(self, positions: pd.DataFrame, resources: pd.DataFrame, price_date: date | None) -> None:
        self.positions = positions
        self.resources = resources
        self.price_date = price_date
        self._rows_of: dict[str, Any] = dict(resources.groupby("code", sort=False).indices) if len(resources) else {}

    def codes(self) -> list[str]:
        return sorted(set(self.positions.index) | set(self._rows_of))

    def get(self, code: str) -> RowFacts | None:
        meta: dict[str, Any] = {}
        cls: dict[str, str] = {}
        if code in self.positions.index:
            for key, value in self.positions.loc[code].items():
                if not _present(value):
                    continue
                if key in _CLASSIFICATION_KEYS:
                    cls[str(key)] = str(value)
                else:
                    meta[str(key)] = value.item() if hasattr(value, "item") else value
        resources: dict[str, dict[str, str]] = {}
        rows = self._rows_of.get(code)
        if rows is not None:
            subset = self.resources.iloc[rows][["rescode", "machine_class", "grade"]]
            for rescode, klass, grade in subset.itertuples(index=False):
                entry = resources.setdefault(str(rescode), {})
                if _present(klass) and "machine_class" not in entry:
                    entry["machine_class"] = str(klass)
                if _present(grade) and "grade" not in entry:
                    entry["grade"] = str(grade)
        if not (meta or cls or resources):
            return None
        return RowFacts(meta, cls, resources)


def build_fact_index(parquet_path: str | Path, batch_rows: int = 30_000) -> _FactIndex:
    """Read the position facts and resource attributes of a base in small batches."""
    import pyarrow.parquet as pq

    parquet = pq.ParquetFile(str(parquet_path), buffer_size=1 << 20)
    by_lower = {n.strip().lower(): n for n in parquet.schema_arrow.names}
    wanted = [c for c in ("rate_code", "resource_code", *FACT_COLUMNS) if c in by_lower]
    pos_parts: list[pd.DataFrame] = []
    res_parts: list[pd.DataFrame] = []
    if "rate_code" in by_lower and any(c in by_lower for c in FACT_COLUMNS):
        for batch in parquet.iter_batches(batch_size=batch_rows, columns=[by_lower[c] for c in wanted]):
            frame = batch.to_pandas()
            frame.columns = [str(c).strip().lower() for c in frame.columns]
            meta, cls = position_facts(frame)
            if meta or cls:
                merged = {code: {**meta.get(code, {}), **cls.get(code, {})} for code in dict.fromkeys([*meta, *cls])}
                part = pd.DataFrame.from_dict(merged, orient="index")
                part.index = pd.Index([safe_str(c)[:_CODE_MAX] for c in part.index])
                pos_parts.append(part)
            attrs = resource_attributes(frame)
            if attrs:
                rows = [
                    (safe_str(rc)[:_CODE_MAX], _norm_resource_code(cd), a.get("machine_class"), a.get("grade"))
                    for (rc, cd), a in attrs.items()
                ]
                res_parts.append(pd.DataFrame(rows, columns=_RESOURCE_FRAME_COLUMNS).astype("category"))
            del frame
    # First value in file order per stored code, column by column.
    positions = pd.concat(pos_parts).groupby(level=0, sort=False).first() if pos_parts else pd.DataFrame()
    resources = (
        pd.concat([p.astype(object) for p in res_parts], ignore_index=True)
        if res_parts
        else pd.DataFrame(columns=_RESOURCE_FRAME_COLUMNS)
    )
    return _FactIndex(positions, resources, parquet_price_date(parquet_path))


# ── Row update ──────────────────────────────────────────────────────────────


class RowUpdate(NamedTuple):
    """New values for one stored row; ``None`` where that column needs no change."""

    metadata: dict[str, Any] | None
    components: list[Any] | None
    classification: dict[str, Any] | None
    what: list[str]


def _labels(variants: object) -> list[Any] | None:
    if not isinstance(variants, list):
        return None
    return [v.get("label") for v in variants if isinstance(v, dict)]


def _is_old_catalog(variants: object, stats: object, built: tuple[list[dict], dict[str, Any]]) -> bool:
    """A stored catalog an older import wrote: same labels, statistics without a ``basis``."""
    return isinstance(stats, dict) and "basis" not in stats and _labels(variants) == _labels(built[0])


def _plan_components(
    code: str, components: list[Any], index: _VariantIndex, facts: RowFacts | None
) -> list[Any] | None:
    stamped: list[Any] = list(components)
    changed = False
    for i, comp in enumerate(components):
        if not isinstance(comp, dict):
            continue
        patched = dict(comp)
        rescode = _norm_resource_code(comp.get("code"))
        if patched.get("type") == "equipment" and is_operator_code(comp.get("code")):
            patched["type"] = "operator"
        data = index.components.get((code, rescode))
        if data is not None:
            built = (data["variants"], data["variant_stats"])
            if "available_variants" not in comp:
                patched["available_variants"] = data["variants"]
                patched.setdefault("available_variant_stats", data["variant_stats"])
            elif _is_old_catalog(comp.get("available_variants"), comp.get("available_variant_stats"), built):
                patched["available_variants"], patched["available_variant_stats"] = built
        if facts is not None:
            stamp_resource_attributes(patched, facts.resources.get(rescode))
        if patched != comp:
            stamped[i] = patched
            changed = True
    return stamped if changed else None


def plan_row_update(
    code: str,
    metadata: dict[str, Any] | None,
    components: list[Any] | None,
    index: _VariantIndex,
    facts: RowFacts | None = None,
    classification: dict[str, Any] | None = None,
) -> RowUpdate:
    """What one stored CWICR row lacks against the parquet.

    Missing keys are added and existing ones kept, with two repairs of what an
    older import wrote: a variant catalog whose statistics sat on another basis
    than its list (same labels, no ``basis``) is rebuilt, and a machine line with
    the operator code shape becomes an ``operator`` line. Every row the parquet
    describes is stamped with :data:`CWICR_DATA_REV`.
    """
    what: list[str] = []
    meta = metadata if isinstance(metadata, dict) else {}
    new_meta = dict(meta)

    built = index.positions.get(code)
    if built is not None:
        if "variants" not in meta:
            new_meta["variants"] = built[0]
            new_meta.setdefault("variant_stats", built[1])
            what.append("variants")
        elif _is_old_catalog(meta.get("variants"), meta.get("variant_stats"), built):
            new_meta["variants"], new_meta["variant_stats"] = built
            what.append("variants")
    if facts is not None:
        added = {k: v for k, v in facts.metadata.items() if k not in meta}
        if added:
            new_meta.update(added)
            what.append("facts")

    new_cls: dict[str, Any] | None = None
    if facts is not None and facts.classification:
        base_cls = classification if isinstance(classification, dict) else {}
        added_cls = {k: v for k, v in facts.classification.items() if k not in base_cls}
        if added_cls:
            new_cls = {**base_cls, **added_cls}
            what.append("classification")

    new_comps = _plan_components(code, components, index, facts) if isinstance(components, list) else None
    if new_comps is not None:
        what.append("components")
    new_meta["cwicr_rev"] = max(int(safe_float(meta.get("cwicr_rev"))), CWICR_DATA_REV)
    return RowUpdate(new_meta if new_meta != meta else None, new_comps, new_cls, what)


def backfill_region_variants(
    engine_or_url: Any,
    region: str,
    parquet_path: str | Path,
    *,
    apply: bool = False,
    chunk_size: int = 50,
    on_change: Callable[[str, list[str]], None] | None = None,
) -> dict[str, Any]:
    """Bring the CWICR rows already stored for ``region`` up to what an import stores now.

    ``engine_or_url`` is a sync SQLAlchemy engine or URL (PostgreSQL or SQLite).
    Only rows with ``source = 'cwicr'`` are considered. Absent keys are added
    (variants, position facts, classification, resource attributes, and the
    price date where ``price_as_of`` is empty); rate, description and every
    other key stay as they are, a catalog this module did not write is left
    alone, and the two repairs of :func:`plan_row_update` apply. Without
    ``apply`` nothing is written and the result says what would change.
    Idempotent.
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
        "facts_filled": 0,
        "price_dates": 0,
    }

    def _apply_chunk(codes: list[str], index: _VariantIndex, facts: _FactIndex) -> None:
        with engine.begin() as conn:
            rows = conn.execute(
                sa.select(c.id, c.code, meta_col, c.components, c.classification).where(
                    c.region == region, c.source == "cwicr", c.code.in_(codes)
                )
            ).all()
            updates: dict[str, list[dict[str, Any]]] = {"metadata": [], "components": [], "classification": []}
            for row_id, code, metadata, components, classification in rows:
                result["rows_scanned"] += 1
                plan = plan_row_update(code, metadata, components, index, facts.get(code), classification)
                if plan.metadata is None and plan.components is None and plan.classification is None:
                    continue
                result["rows_changed"] += 1
                result["positions_filled"] += "variants" in plan.what
                result["facts_filled"] += "facts" in plan.what or "classification" in plan.what
                if plan.metadata is not None:
                    updates["metadata"].append({"b_id": row_id, "b_val": plan.metadata})
                if plan.components is not None:
                    result["components_stamped"] += sum(
                        1 for old, new in zip(components, plan.components, strict=True) if old is not new
                    )
                    updates["components"].append({"b_id": row_id, "b_val": plan.components})
                if plan.classification is not None:
                    updates["classification"].append({"b_id": row_id, "b_val": plan.classification})
                if on_change is not None:
                    on_change(code, plan.what or ["revision"])
            if not apply:
                return
            for name, batch in updates.items():
                if batch:
                    col = meta_col if name == "metadata" else c[name]
                    conn.execute(
                        table.update().where(c.id == sa.bindparam("b_id")).values({col: sa.bindparam("b_val")}),
                        batch,
                    )

    try:
        facts = build_fact_index(parquet_path)
        remaining = dict.fromkeys(facts.codes())
        seen_variant_codes: set[str] = set()
        for index in iter_variant_indexes(parquet_path, chunk_size):
            result["variant_catalogs"] += len(index.components)
            result["position_catalogs"] += len(index.positions)
            chunk = index.codes()
            seen_variant_codes.update(chunk)
            _apply_chunk(chunk, index, facts)
            for code in chunk:
                remaining.pop(code, None)
        rest = list(remaining)
        for start in range(0, len(rest), 500):
            _apply_chunk(rest[start : start + 500], _VariantIndex(), facts)
        # Parquet rows with neither variants nor facts still get the revision stamp an import writes.
        import pyarrow.parquet as pq

        seen = set(facts.codes()) | seen_variant_codes
        described = pq.read_table(parquet_path, columns=["rate_code"]).column("rate_code").to_pylist()
        bare = sorted({safe_str(code)[:100] for code in described} - seen - {""})
        for start in range(0, len(bare), 500):
            _apply_chunk(bare[start : start + 500], _VariantIndex(), facts)
        if facts.price_date is not None:
            where = sa.and_(c.region == region, c.source == "cwicr", c.price_as_of.is_(None))
            with engine.begin() as conn:
                if apply:
                    done = conn.execute(table.update().where(where).values(price_as_of=facts.price_date))
                    result["price_dates"] = max(done.rowcount or 0, 0)
                else:
                    count = sa.select(sa.func.count()).select_from(table).where(where)
                    result["price_dates"] = conn.execute(count).scalar_one()
    finally:
        if own_engine:
            engine.dispose()
    logger.info("CWICR backfill %s: %s", region, result)
    return result
