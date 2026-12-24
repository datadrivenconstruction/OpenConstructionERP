# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Project-bundle import (Issue #109).

Inverse of :mod:`bundle_export`. Accepts a ``.ocep`` zip and reconstructs
the project on the receiving instance.

Three import modes:

* ``new_project``        - generate fresh UUIDs for every row, attachments
                           are extracted to the new project's storage roots.
                           Safe to run on the same instance that exported.
* ``merge_into_existing``- keep source UUIDs; rows that already exist are
                           skipped (idempotent re-import). Attachments only
                           land on disk if the row is newly inserted.
* ``replace_existing``   - wipes the target project's rows for every table
                           in the bundle, then inserts the bundle rows
                           verbatim. Only for the same project_id.

Validation step runs before any DB write - if the manifest is missing,
unparseable, format-version is incompatible, or the engine version is
older than the bundle's compat-min, the call fails fast and the caller
knows the bundle is unsafe.
"""

from __future__ import annotations

import io
import json
import logging
import os
import re
import shutil
import uuid
import zipfile
from pathlib import Path
from typing import Any

from sqlalchemy import delete as sa_delete
from sqlalchemy import func, select
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.storage import resolve_within
from app.modules.backup.router import deserialize_row
from app.modules.backup.service import damaged_metadata_warning
from app.modules.projects.bundle_export import (
    _BUNDLE_TABLES_BIM,
    _BUNDLE_TABLES_CORE,
    _BUNDLE_TABLES_DOCUMENTS,
    _BUNDLE_TABLES_DWG,
    _PARENT_SCOPED,
    _TABLE_CLASSES,
    BUNDLE_FORMAT,
    BUNDLE_FORMAT_VERSION,
    ENGINE_VERSION,
    _id_batches,
    _import_class,
)
from app.modules.projects.file_manager_schemas import (
    BundleManifest,
    ImportMode,
    ImportPreview,
    ImportResult,
)
from app.modules.projects.service import _without_seed_tags

logger = logging.getLogger(__name__)


# ── Validation ────────────────────────────────────────────────────────────


class BundleError(Exception):
    """Raised by :func:`validate_bundle` when the bundle is unusable."""


# Declared sizes are enforced by zipfile when reading, so they bound a zip bomb.
_MAX_BUNDLE_UNPACKED_BYTES = 16 * 1024**3
_MAX_BUNDLE_TABLE_BYTES = 512 * 1024**2


def _read_zip(raw: bytes) -> zipfile.ZipFile:
    try:
        zf = zipfile.ZipFile(io.BytesIO(raw))
    except zipfile.BadZipFile as exc:
        raise BundleError("Uploaded file is not a valid .ocep archive") from exc
    infos = zf.infolist()
    if sum(i.file_size for i in infos) > _MAX_BUNDLE_UNPACKED_BYTES or any(
        i.file_size > _MAX_BUNDLE_TABLE_BYTES for i in infos if i.filename.endswith(".json")
    ):
        raise BundleError("Bundle unpacks to more than the allowed size")
    return zf


def _semver_key(v: str) -> tuple[int, int, int]:
    """Parse ``"2.9.4"`` into ``(2, 9, 4)`` for comparison. Falls back to
    zeros on malformed strings rather than raising - the import call is
    user-facing and a single typo in the manifest shouldn't 500."""
    parts = (v or "").split(".")
    nums: list[int] = []
    for p in parts[:3]:
        digits = "".join(c for c in p if c.isdigit())
        nums.append(int(digits) if digits else 0)
    while len(nums) < 3:
        nums.append(0)
    return (nums[0], nums[1], nums[2])


# Earlier versions exported these child tables empty, so their archives have no file for them.
_OLD_ARCHIVE_GAPS = (("boqs", ("positions", "markups")), ("schedules", ("activities",)))


def _missing_children(tables: set[str]) -> list[tuple[str, list[str]]]:
    """``(parent, child tables)`` for every parent the archive carries without its children."""
    gaps = [(parent, [c for c in children if c not in tables]) for parent, children in _OLD_ARCHIVE_GAPS]
    return [(parent, missing) for parent, missing in gaps if parent in tables and missing]


async def _refuse_lossy_replace(session: AsyncSession, tables: set[str], project_id: str) -> None:
    """Stop a replace that would delete rows the archive cannot put back."""
    lost: list[str] = []
    for parent_key, missing in _missing_children(tables):
        parent = _import_class(*_TABLE_CLASSES[parent_key])
        for key in missing:
            cls = _import_class(*_TABLE_CLASSES[key])
            if cls is None or parent is None:
                continue
            fk = getattr(cls, _PARENT_SCOPED[key][1])
            stmt = select(func.count()).select_from(cls).join(parent, parent.id == fk)
            count = (await session.execute(stmt.where(parent.project_id == project_id))).scalar_one()
            if count:
                lost.append(f"{count} {key}")
    if lost:
        raise BundleError(
            "This archive was made by an earlier version that did not save these rows. "
            f"Replacing would delete {', '.join(lost)} with nothing to restore them from. "
            "Import the archive as a new project instead."
        )


def validate_bundle(raw: bytes) -> ImportPreview:
    """Read manifest + sanity-check format/version/compat.

    Does not write anything; safe to call before the user commits.
    """
    zf = _read_zip(raw)
    if "manifest.json" not in zf.namelist():
        raise BundleError("Bundle is missing manifest.json")

    try:
        manifest_dict = json.loads(zf.read("manifest.json"))
        manifest = BundleManifest(**manifest_dict)
    except (json.JSONDecodeError, ValueError, TypeError) as exc:
        raise BundleError(f"manifest.json is not a valid bundle manifest: {exc}") from exc

    warnings: list[str] = []

    if manifest.format != BUNDLE_FORMAT:
        raise BundleError(
            f"Unsupported bundle format '{manifest.format}' (expected '{BUNDLE_FORMAT}')",
        )

    bundle_fmt = _semver_key(manifest.format_version)
    current_fmt = _semver_key(BUNDLE_FORMAT_VERSION)
    if bundle_fmt[0] != current_fmt[0]:
        raise BundleError(
            f"Bundle format version {manifest.format_version} is incompatible with "
            f"this build (supports {BUNDLE_FORMAT_VERSION}). Update the importer.",
        )
    if bundle_fmt > current_fmt:
        warnings.append(
            f"Bundle was written with a newer format ({manifest.format_version}); "
            f"this build supports up to {BUNDLE_FORMAT_VERSION}. Some fields may be ignored.",
        )

    engine = _semver_key(ENGINE_VERSION)
    compat_min = _semver_key(manifest.compat_min_app_version)
    if engine < compat_min:
        raise BundleError(
            f"This bundle requires app version ≥ {manifest.compat_min_app_version}; "
            f"running {ENGINE_VERSION}. Upgrade and retry.",
        )

    has_attachments = manifest.attachment_count > 0
    if has_attachments and "attachments/index.json" not in zf.namelist():
        warnings.append(
            "Manifest claims attachments but attachments/index.json is missing - "
            "files may not import. The bundle was likely truncated.",
        )

    tables = {n[len("tables/") : -len(".json")] for n in zf.namelist() if n.startswith("tables/")}
    for parent, missing in _missing_children(tables):
        warnings.append(
            f"{' and '.join(missing)} were not in this archive: it was made by an earlier version "
            f"that left them out, so the imported {parent} may be incomplete"
        )

    return ImportPreview(
        manifest=manifest,
        bundle_size_bytes=len(raw),
        has_attachments=has_attachments,
        warnings=warnings,
    )


# ── UUID remapping ────────────────────────────────────────────────────────


def _is_uuidlike(val: Any) -> bool:
    if not isinstance(val, str) or len(val) != 36:
        return False
    try:
        uuid.UUID(val)
    except (ValueError, AttributeError):
        return False
    return True


def _build_uuid_map(
    table_data: dict[str, list[dict[str, Any]]],
    new_project_id: str,
    old_project_id: str,
) -> dict[str, str]:
    """For ``new_project`` mode: every PK in the bundle gets a fresh UUID
    so the inserted rows can never collide with anything already present.

    Project id is special-cased: the caller chooses the new id (so the
    UI can show it immediately) and we mirror that into the map.
    """
    mapping: dict[str, str] = {old_project_id: new_project_id}
    for key, rows in table_data.items():
        for r in rows:
            group = r.get(_GROUP_REFS.get(key, ""))
            if isinstance(group, str) and group not in mapping and _is_uuidlike(group):
                mapping[group] = str(uuid.uuid4())
            old = r.get("id")
            if isinstance(old, str) and old not in mapping:
                if _is_uuidlike(old):
                    mapping[old] = str(uuid.uuid4())
    return mapping


def _remap_row(row: dict[str, Any], mapping: dict[str, str]) -> dict[str, Any]:
    """Remap every known id in the row, however deeply a JSON column nests it."""

    def walk(value: Any) -> Any:
        if isinstance(value, str):
            return mapping.get(value, value)
        if isinstance(value, list):
            return [walk(item) for item in value]
        if isinstance(value, dict):
            return {k: walk(v) for k, v in value.items()}
        return value

    return {k: walk(v) for k, v in row.items()}


# ── Attachment extraction ──────────────────────────────────────────────────


_SAFE_SUFFIX = re.compile(r"^\.[A-Za-z0-9]{1,8}$")

# Attachment kind in the archive -> bundle table whose rows own those files.
_ATTACHMENT_TABLE = {
    "documents": "documents",
    "photos": "photos",
    "sheets": "sheets",
    "bim": "bim_models",
    "dwg": "dwg_drawings",
}


def _stored_name(raw: object, fallback: str) -> str:
    """Reduce a bundle-supplied file name to one plain file-name component.

    Keeps only the text after the last separator and drops NUL and control
    characters, drive colons and leading dots, so ``..``, absolute paths and
    drive-qualified names cannot reach the filesystem. Ordinary names pass
    through unchanged, so a row and its extracted attachment still agree.
    """
    text = "".join(ch for ch in str(raw or "") if ch >= " " and ch != "\x7f")
    text = text.replace("\\", "/").rsplit("/", 1)[-1].replace(":", "_").strip().lstrip(".").strip()
    return text[:180] or fallback


def _safe_suffix(raw: object, fallback: str) -> str:
    suffix = Path(_stored_name(raw, "")).suffix
    return suffix if _SAFE_SUFFIX.match(suffix) else fallback


def _display_name(raw: object) -> object:
    """Strip NUL and control characters from a label; the database rejects NUL."""
    if not isinstance(raw, str):
        return raw
    return "".join(ch for ch in raw if ch >= " " and ch != "\x7f")


def _within(base: Path, *parts: str) -> str | None:
    """Return ``base/parts`` as a string, or None when it would escape ``base``."""
    try:
        return str(resolve_within(base, *parts))
    except (OSError, ValueError):
        return None


def _target_path_for_attachment(
    arc_path: str,
    project_id: str,
    id_remap: dict[str, str],
) -> str | None:
    """Decide where ``attachments/<kind>/<id>/<filename>`` lands on disk.

    Honours the same per-module conventions :mod:`file_manager_service`
    audited. If the arc path doesn't match any known kind, returns None
    so the caller can log + skip rather than dropping the file in a
    random location.
    """
    parts = arc_path.split("/")
    if len(parts) < 3 or parts[0] != "attachments":
        return None
    kind = parts[1]
    rest = parts[2:]
    # Bundle zip is attacker-supplied: confine each remaining segment to one
    # non-traversing component. On Windows a backslash inside a single "/"
    # segment would otherwise be treated as a path separator and escape.
    if any((not seg) or seg in {".", ".."} or "/" in seg or "\\" in seg for seg in rest):
        return None

    # Documents: attachments/documents/{doc_id}/{filename}
    if kind == "documents":
        try:
            from app.modules.documents.service import UPLOAD_BASE
        except ImportError:
            return None
        doc_id = id_remap.get(rest[0], rest[0])
        return _within(UPLOAD_BASE, project_id, f"{doc_id}_{_stored_name(rest[-1], 'file')}")

    # Photos: attachments/photos/{photo_id}/{filename}
    #         attachments/photos/thumbs/{photo_id}.jpg
    if kind == "photos":
        try:
            from app.modules.documents.service import PHOTO_BASE
        except ImportError:
            return None
        if rest[0] == "thumbs":
            stem = Path(rest[-1]).stem
            stem = id_remap.get(stem, stem)
            return _within(PHOTO_BASE, project_id, "thumbs", f"{stem}{_safe_suffix(rest[-1], '.jpg')}")
        photo_id = id_remap.get(rest[0], rest[0])
        return _within(PHOTO_BASE, project_id, f"{photo_id}_{_stored_name(rest[-1], 'photo.jpg')}")

    # Sheets: attachments/sheets/thumbs/{sheet_id}.png
    if kind == "sheets":
        try:
            from app.modules.documents.service import SHEET_THUMB_BASE
        except ImportError:
            return None
        if rest[0] == "thumbs":
            stem = Path(rest[-1]).stem
            stem = id_remap.get(stem, stem)
            return _within(SHEET_THUMB_BASE, project_id, f"{stem}{_safe_suffix(rest[-1], '.png')}")
        return None

    # BIM: attachments/bim/{model_id}/{filename}
    if kind == "bim":
        try:
            from app.core.storage import _default_local_base_dir
        except ImportError:
            return None
        model_id = id_remap.get(rest[0], rest[0])
        return _within(_default_local_base_dir(), "bim", project_id, model_id, _stored_name(rest[-1], "model.bin"))

    # DWG: attachments/dwg/{drawing_id}/{filename}
    if kind == "dwg":
        # Through the platform resolver, exactly as the dwg_takeoff module's own
        # ``_dwg_data_base`` does. The old body here was ``DATA_DIR or
        # <cwd>/data``, which honoured neither OE_DATA_DIR nor OE_CLI_DATA_DIR
        # and fell back to wherever the process was started. That directory is
        # not a member of ``safe_data_roots()``, so an imported drawing landed
        # somewhere the download route is not allowed to serve from: the row
        # reads "ready" and the file answers as a placeholder.
        try:
            from app.core.storage import resolve_data_dir
        except ImportError:
            return None
        # ``dwg_uploads`` is shared by every project, so the file name carries the
        # drawing id: an imported name can never alias another project's drawing.
        drawing_id = id_remap.get(rest[0], rest[0])
        if not _is_uuidlike(drawing_id):
            return None
        return _within(resolve_data_dir(), "dwg_uploads", f"{drawing_id}_{_stored_name(rest[-1], 'drawing.dwg')}")

    return None


def _attachment_owner(arc_path: str, id_remap: dict[str, str]) -> tuple[str, str] | None:
    """Return ``(table_key, row_id)`` of the row an attachment belongs to."""
    parts = arc_path.split("/")
    if len(parts) < 4 or parts[0] != "attachments" or parts[1] not in _ATTACHMENT_TABLE:
        return None
    raw_id = Path(parts[3]).stem if parts[2] == "thumbs" else parts[2]
    return _ATTACHMENT_TABLE[parts[1]], id_remap.get(raw_id, raw_id)


def _extract_attachments(
    zf: zipfile.ZipFile,
    project_id: str,
    id_remap: dict[str, str],
    inserted: dict[str, set[str]] | None = None,
) -> tuple[int, list[str]]:
    """Pull every ``attachments/...`` entry to its target on disk.

    With ``inserted`` (table key -> ids this import wrote), a file is written
    only when its row was inserted now, so a bundle cannot overwrite the files
    of rows that already exist.

    Returns (files_written, warnings).
    """
    warnings: list[str] = []
    written = 0
    names = [
        n
        for n in zf.namelist()
        if n.startswith("attachments/") and not n.endswith("/") and n != "attachments/index.json"
    ]
    for arc in names:
        if inserted is not None:
            owner = _attachment_owner(arc, id_remap)
            if owner is None or owner[1] not in inserted.get(owner[0], set()):
                warnings.append(f"Skipped attachment without an imported row: {arc}")
                continue
        target = _target_path_for_attachment(arc, project_id, id_remap)
        if target is None:
            warnings.append(f"Skipped unknown attachment path: {arc}")
            continue
        os.makedirs(os.path.dirname(target), exist_ok=True)
        try:
            with zf.open(arc) as src, open(target, "wb") as dst:
                shutil.copyfileobj(src, dst)
            written += 1
        except OSError as exc:
            warnings.append(f"Could not write {target}: {exc}")
    return written, warnings


# ── Path rewriting on rows ─────────────────────────────────────────────────


def _rewrite_paths_for_target(
    table_key: str,
    rows: list[dict[str, Any]],
    project_id: str,
    id_remap: dict[str, str],
) -> list[dict[str, Any]]:
    """File rows store absolute paths from the *source* host. We rewrite
    them to absolute paths on *this* host so the row points at the file
    we just extracted.

    Tables we know to touch:
      - documents     : ``file_path``
      - project_photos: ``file_path``, ``thumbnail_path``
      - sheets        : ``thumbnail_path``
      - bim_models    : ``canonical_file_path``
      - dwg_drawings  : ``file_path``
    """
    if table_key == "documents":
        try:
            from app.modules.documents.service import UPLOAD_BASE
        except ImportError:
            return rows
        for r in rows:
            doc_id = id_remap.get(str(r.get("id")), str(r.get("id")))
            r["name"] = _display_name(r.get("name"))
            # The bundle name is only a label: the stored name is one component
            # under this project's own upload directory.
            stored = f"{doc_id}_{_stored_name(r.get('name'), 'file')}"
            r["file_path"] = _within(UPLOAD_BASE, project_id, stored) or ""
        return rows

    if table_key == "photos":
        try:
            from app.modules.documents.service import PHOTO_BASE
        except ImportError:
            return rows
        for r in rows:
            pid = id_remap.get(str(r.get("id")), str(r.get("id")))
            r["filename"] = _display_name(r.get("filename"))
            stored = f"{pid}_{_stored_name(r.get('filename'), 'photo.jpg')}"
            r["file_path"] = _within(PHOTO_BASE, project_id, stored) or ""
            if r.get("thumbnail_path"):
                ext = _safe_suffix(r["thumbnail_path"], ".jpg")
                r["thumbnail_path"] = _within(PHOTO_BASE, project_id, "thumbs", f"{pid}{ext}")
        return rows

    if table_key == "sheets":
        try:
            from app.modules.documents.service import SHEET_THUMB_BASE
        except ImportError:
            return rows
        for r in rows:
            sid = id_remap.get(str(r.get("id")), str(r.get("id")))
            if r.get("thumbnail_path"):
                ext = _safe_suffix(r["thumbnail_path"], ".png")
                r["thumbnail_path"] = _within(SHEET_THUMB_BASE, project_id, f"{sid}{ext}")
        return rows

    if table_key == "bim_models":
        try:
            from app.core.storage import _default_local_base_dir
        except ImportError:
            return rows
        for r in rows:
            mid = id_remap.get(str(r.get("id")), str(r.get("id")))
            old = r.get("canonical_file_path") or ""
            if old:
                fname = _stored_name(old, "model.bin")
                r["canonical_file_path"] = _within(_default_local_base_dir(), "bim", project_id, mid, fname)
        return rows

    if table_key == "dwg_drawings":
        # Same resolver as the extraction target above. This one is written into
        # the database, so a working-directory-derived value here outlives the
        # import that produced it and points every later read at a directory
        # that only existed for the process that ran the import.
        try:
            from app.core.storage import resolve_data_dir
        except ImportError:
            return rows
        base = resolve_data_dir()
        for r in rows:
            did = id_remap.get(str(r.get("id")), str(r.get("id")))
            old = r.get("file_path") or ""
            if old:
                # Same name the extractor writes (the exporter names the file
                # after ``filename``), prefixed with this drawing's own id.
                fname = _stored_name(r.get("filename") or old, "drawing.dwg")
                r["file_path"] = _within(base, "dwg_uploads", f"{did}_{fname}") or ""
            if r.get("thumbnail_key"):
                r["thumbnail_key"] = f"{did}/thumbnail.svg"
        return rows

    if table_key == "dwg_drawing_versions":
        # Entity extracts are keyed by drawing under a shared directory; a key
        # from the bundle could name another project's drawing.
        for r in rows:
            if r.get("entities_key"):
                r["entities_key"] = f"{r.get('drawing_id')}/entities.json"
        return rows

    return rows


# ── Database write ─────────────────────────────────────────────────────────


def _all_table_defs() -> list[tuple[str, str, str, bool]]:
    """Same FK-ordering as the exporter, deduplicated."""
    seen: set[str] = set()
    out: list[tuple[str, str, str, bool]] = []
    for src in (
        _BUNDLE_TABLES_CORE,
        _BUNDLE_TABLES_DOCUMENTS,
        _BUNDLE_TABLES_BIM,
        _BUNDLE_TABLES_DWG,
    ):
        for entry in src:
            if entry[0] in seen:
                continue
            seen.add(entry[0])
            out.append(entry)
    return out


async def _existing_ids(
    session: AsyncSession,
    cls: type,
    ids: list[Any],
) -> set[Any]:
    found: set[Any] = set()
    for batch in _id_batches(ids):
        res = await session.execute(select(cls.id).where(cls.id.in_(batch)))
        found.update(row[0] for row in res.all())
    return found


# Id columns with no foreign key behind them: (table, column) -> bundled table.
_SOFT_REFS: dict[tuple[str, str], str] = {
    ("positions", "wbs_id"): "project_wbs",
    ("positions", "image_document_id"): "documents",
    ("positions", "cad_model_id"): "bim_models",
    ("activities", "boq_position_ids"): "positions",
    ("budget_lines", "boq_position_id"): "positions",
    ("budget_lines", "activity_id"): "activities",
}
# Rows of the source project that no bundle carries: a copy must not keep pointing at them.
_LEFT_BEHIND_REFS: dict[str, tuple[str, ...]] = {
    "positions": ("cost_line_id", "contract_id", "funding_source_id"),
    "activities": ("calendar_id",),
}
# Grouping ids looked up without a project filter: a copy gets its own, consistently.
_GROUP_REFS = {"positions": "link_group_id", "boqs": "variation_request_id"}
# These may hold ids from outside the database (CAD ids), which are left alone.
_ELEMENT_REFS = {("positions", "cad_element_ids"), ("activities", "bim_element_ids")}


async def _owned_ids(session: AsyncSession, table_key: str, ids: list[str], project_id: str) -> set[str]:
    """Which of ``ids`` are rows of ``table_key`` that already belong to the project."""
    cls = _import_class(*_TABLE_CLASSES[table_key])
    if cls is None or not ids:
        return set()
    stmt = select(cls.id)
    if table_key in _PARENT_SCOPED:
        parent_key, fk = _PARENT_SCOPED[table_key]
        parent = _import_class(*_TABLE_CLASSES[parent_key])
        stmt = stmt.join(parent, parent.id == getattr(cls, fk)).where(parent.project_id == uuid.UUID(project_id))
    else:
        stmt = stmt.where(cls.project_id == uuid.UUID(project_id))
    owned: set[str] = set()
    for batch in _id_batches(ids):
        owned.update(str(row[0]) for row in (await session.execute(stmt.where(cls.id.in_(batch)))).all())
    return owned


async def _drop_outside_refs(
    session: AsyncSession,
    table_key: str,
    rows: list[dict[str, Any]],
    allowed: dict[str, set[str]],
    warnings: list[str],
    project_id: str,
    mode: ImportMode,
) -> None:
    """Clear id references to rows that are neither imported nor the target's own."""
    if mode == "new_project":
        for column in _LEFT_BEHIND_REFS.get(table_key, ()):
            cleared = sum(1 for row in rows if row.get(column))
            for row in rows:
                if row.get(column):
                    row[column] = None
            if cleared:
                warnings.append(f"Cleared {table_key}.{column} on {cleared} row(s): the archive does not carry it")
    for (key, column), target in _SOFT_REFS.items():
        if key != table_key:
            continue
        inside = allowed.get(target, set())
        if mode != "new_project":
            named = [
                v for row in rows for v in (row[column] if isinstance(row.get(column), list) else [row.get(column)])
            ]
            candidates = [str(v) for v in named if v is not None and _is_uuidlike(str(v)) and str(v) not in inside]
            inside = inside | await _owned_ids(session, target, candidates, project_id)
        cleared = 0
        for row in rows:
            value = row.get(column)
            if isinstance(value, list):
                kept = [v for v in value if not _is_uuidlike(str(v)) or str(v) in inside]
                cleared += len(value) - len(kept)
                row[column] = kept
            elif value is not None and _is_uuidlike(str(value)) and str(value) not in inside:
                row[column] = None
                cleared += 1
        if cleared:
            warnings.append(f"Cleared {cleared} {key}.{column} link(s) to rows that are not in the archive")

    columns = [column for key, column in _ELEMENT_REFS if key == table_key]
    if not columns:
        return
    element = _import_class("app.modules.bim_hub.models", "BIMElement")
    if element is None:
        return
    for column in columns:
        ids = {str(v) for row in rows if isinstance(row.get(column), list) for v in row[column]}
        candidates = [v for v in ids - allowed.get("bim_elements", set()) if _is_uuidlike(v)]
        foreign = {str(i) for i in await _existing_ids(session, element, candidates)}
        if mode != "new_project":
            foreign -= await _owned_ids(session, "bim_elements", list(foreign), project_id)
        if not foreign:
            continue
        for row in rows:
            if isinstance(row.get(column), list):
                row[column] = [v for v in row[column] if str(v) not in foreign]
        warnings.append(f"Cleared {table_key}.{column} links to BIM elements outside the imported project")


def _parents_first(rows: list[dict[str, Any]], self_columns: list[str]) -> list[dict[str, Any]]:
    """Order a self-referencing table so every row follows the rows it points at."""
    if not self_columns:
        return rows
    ordered: list[dict[str, Any]] = []
    pending = list(rows)
    while pending:
        waiting = {str(r.get("id")) for r in pending}
        ready = [r for r in pending if not any(str(r.get(c)) in waiting for c in self_columns)]
        if not ready:
            # A cycle: keep the rows as they came and let the database judge.
            return ordered + pending
        ordered += ready
        taken = {id(r) for r in ready}
        pending = [r for r in pending if id(r) not in taken]
    return ordered


def _bundle_parent_columns(cls: type, table_keys: dict[str, str]) -> list[tuple[str, str, bool]]:
    """``(column key, bundle table key, nullable)`` for each FK into a bundled table."""
    out: list[tuple[str, str, bool]] = []
    for col in cls.__table__.columns:
        for fk in col.foreign_keys:
            target = table_keys.get(fk.column.table.name)
            if target is not None:
                out.append((col.key, target, bool(col.nullable)))
    return out


async def _existing_in_project(
    session: AsyncSession,
    cls: type,
    ids: set[str],
    project_id: str,
    parents: list[tuple[str, str, bool]],
    allowed: dict[str, set[str]],
    table_key: str,
) -> set[str]:
    """Which already-present rows belong to ``project_id``, directly or through their parents."""
    if not ids:
        return set()
    keys = [c.key for c in sa_inspect(cls).primary_key]
    if keys != ["id"]:
        return set()
    if "project_id" in cls.__table__.columns:
        mine: set[str] = set()
        for batch in _id_batches(ids):
            res = await session.execute(
                select(cls.id).where(cls.id.in_(batch), cls.project_id == uuid.UUID(project_id)),
            )
            mine.update(str(row[0]) for row in res.all())
        return mine
    if not parents:
        return set()
    cols = [getattr(cls, c) for c, _t, _n in parents]
    pending: list[Any] = []
    for batch in _id_batches(ids):
        pending.extend((await session.execute(select(cls.id, *cols).where(cls.id.in_(batch)))).all())
    owned: set[str] = set()
    # Repeated because a row's parent may be another existing row of this table.
    while True:
        found = set()
        for row in pending:
            values = row[1:]
            linked = [(v, t) for v, (_c, t, _n) in zip(values, parents, strict=True) if v is not None]
            if linked and all(
                str(v) in allowed.get(t, set()) or (t == table_key and str(v) in owned) for v, t in linked
            ):
                found.add(str(row[0]))
        if found <= owned:
            return owned
        owned |= found


async def _delete_project_rows(
    session: AsyncSession,
    project_id: str,
) -> None:
    """Wipe every bundle-managed row for ``project_id`` (replace mode)."""
    # Reverse FK-order to delete children first.
    for key, mod, cls_name, _opt in reversed(_all_table_defs()):
        cls = _import_class(mod, cls_name)
        if cls is None:
            continue
        if key == "projects":
            continue  # we keep the project row itself in replace mode
        pid_col = getattr(cls, "project_id", None)
        if pid_col is None:
            continue
        try:
            await session.execute(sa_delete(cls).where(pid_col == project_id))
        except Exception:  # noqa: BLE001
            logger.exception("replace mode: failed to wipe %s", key)


# ── Public entry point ─────────────────────────────────────────────────────


async def import_bundle(
    session: AsyncSession,
    raw: bytes,
    *,
    mode: ImportMode = "new_project",
    target_project_id: str | None = None,
    new_project_name: str | None = None,
) -> ImportResult:
    """Read the bundle and write rows + attachments according to ``mode``.

    Parameters
    ----------
    raw : bytes
        The .ocep file bytes.
    mode : ImportMode
        - ``new_project``: fresh UUIDs everywhere (target_project_id ignored).
        - ``merge_into_existing``: insert new rows under ``target_project_id``,
          skip ones whose PK already exists.
        - ``replace_existing``: wipe ``target_project_id``'s data, insert
          bundle rows verbatim.
    target_project_id : str | None
        Required for merge / replace modes.
    new_project_name : str | None
        Override for the project's name in ``new_project`` mode (used when
        the user wants a different label than the source).
    """
    preview = validate_bundle(raw)
    manifest = preview.manifest

    if mode in ("merge_into_existing", "replace_existing") and not target_project_id:
        raise BundleError(
            f"mode={mode!r} requires target_project_id",
        )

    zf = _read_zip(raw)

    # 1. Read every table from the zip into memory.
    table_data: dict[str, list[dict[str, Any]]] = {}
    for entry in zf.namelist():
        if not entry.startswith("tables/") or not entry.endswith(".json"):
            continue
        key = entry[len("tables/") : -len(".json")]
        try:
            table_data[key] = json.loads(zf.read(entry))
        except json.JSONDecodeError:
            logger.warning("Bundle has malformed tables/%s.json - skipping", key)

    # 2. Decide effective project_id + UUID remap.
    source_project_id = str(manifest.project_id)
    if mode == "new_project":
        effective_project_id = str(uuid.uuid4())
        id_remap = _build_uuid_map(
            table_data,
            effective_project_id,
            source_project_id,
        )
    else:
        effective_project_id = str(target_project_id)
        # No PK remap; we keep source ids so re-imports are idempotent.
        # For the in-memory id_remap (used by attachment path rewriting) we
        # still want ``source_project_id -> effective_project_id`` mapped so
        # paths land in the right per-project folder.
        id_remap = {source_project_id: effective_project_id}

    # 3. In replace mode, wipe the target's existing rows first.
    if mode == "replace_existing":
        await _refuse_lossy_replace(session, set(table_data), effective_project_id)
        await _delete_project_rows(session, effective_project_id)

    # 4. Insert rows in FK order.
    imported_counts: dict[str, int] = {}
    skipped_counts: dict[str, int] = {}
    warnings: list[str] = list(preview.warnings)

    # Every row lands in the target project, and a parent it points at must be
    # a row of this import or one the target project already owns. The bundle
    # is caller-supplied, so a foreign project_id or parent id would otherwise
    # write into a project the caller cannot open.
    classes: dict[str, type] = {}
    for key, mod, cls_name, _opt in _all_table_defs():
        cls = _import_class(mod, cls_name)
        if cls is not None and key in table_data:
            classes[key] = cls
    table_keys = {cls.__tablename__: key for key, cls in classes.items()}
    remapped: dict[str, list[dict[str, Any]]] = {}
    allowed: dict[str, set[str]] = {"projects": {effective_project_id}}
    for key, cls in classes.items():
        remapped[key] = [_remap_row(r, id_remap) for r in table_data[key]]
        if key == "projects":
            continue
        ids = {str(r["id"]) for r in remapped[key] if r.get("id") is not None}
        present = {str(i) for i in await _existing_ids(session, cls, list(ids))}
        allowed[key] = ids - present
    inserted: dict[str, set[str]] = {}

    for key, mod, cls_name, _opt in _all_table_defs():
        if key not in table_data:
            continue
        cls = classes.get(key)
        if cls is None:
            warnings.append(f"Module for table '{key}' is not loaded - skipped")
            skipped_counts[key] = len(table_data[key])
            continue
        rows = _rewrite_paths_for_target(key, remapped[key], effective_project_id, id_remap)
        if key == "projects":
            # Only the project itself, never another row id, and no storage
            # override carried over from the source host.
            rows = [r for r in rows if str(r.get("id")) == effective_project_id and mode == "new_project"]
            for r in rows:
                if "storage_path_override" in r:
                    r["storage_path_override"] = None
                # An imported copy of a demo project is the user's own work.
                if isinstance(r.get("metadata"), dict):
                    r["metadata"] = _without_seed_tags(r["metadata"])
        elif "project_id" in cls.__table__.columns:
            for r in rows:
                r["project_id"] = effective_project_id
        parents = _bundle_parent_columns(cls, table_keys)

        # Special-case the projects row: rename if requested + override
        # storage flags so the new project has its own settings.
        if key == "projects":
            for r in rows:
                if mode == "new_project" and new_project_name:
                    r["name"] = new_project_name
                # The project row's id is already remapped; just make sure
                # we don't overwrite the merge-into target.
                if mode == "merge_into_existing":
                    # We do not insert a new project row when merging - the
                    # caller already chose the destination.
                    pass

            if mode == "merge_into_existing":
                imported_counts[key] = 0
                skipped_counts[key] = len(rows)
                continue

        # Filter out rows whose PK already exists (merge mode is idempotent).
        if mode == "merge_into_existing":
            ids = [r.get("id") for r in rows if r.get("id") is not None]
            existing = {str(i) for i in await _existing_ids(session, cls, ids)}
            keep_rows = [r for r in rows if str(r.get("id")) not in existing]
            skipped_counts[key] = len(rows) - len(keep_rows)
            rows = keep_rows
            if key != "projects":
                owned = await _existing_in_project(session, cls, existing, effective_project_id, parents, allowed, key)
                allowed[key] = allowed.get(key, set()) | owned
        else:
            skipped_counts.setdefault(key, 0)

        await _drop_outside_refs(session, key, rows, allowed, warnings, effective_project_id, mode)
        rows = _parents_first(rows, [col for col, target, _nullable in parents if target == key])

        damaged = damaged_metadata_warning(key, rows)
        if damaged:
            warnings.append(damaged)

        count = 0
        for data in rows:
            outside = None
            for col, target, nullable in parents:
                value = data.get(col)
                if value is None or str(value) in allowed.get(target, set()):
                    continue
                if not nullable:
                    outside = col
                    break
                data[col] = None
                warnings.append(f"Cleared {key}.{col}: it pointed outside the imported project")
            if outside is not None:
                warnings.append(f"Skipped a {key} row: {outside} points outside the imported project")
                skipped_counts[key] = skipped_counts.get(key, 0) + 1
                continue
            try:
                obj = deserialize_row(cls, data)
                session.add(obj)
                count += 1
                inserted.setdefault(key, set()).add(str(data.get("id")))
            except Exception as exc:  # noqa: BLE001
                warnings.append(f"Failed to import row in {key}: {exc}")

        imported_counts[key] = count

        # Per table: the unit of work does not order tables that lack a relationship().
        try:
            await session.flush()
        except Exception as exc:  # noqa: BLE001
            await session.rollback()
            raise BundleError(f"Database write failed: {exc}") from exc

    # 6. Extract attachments to the right roots.
    attachment_count, attach_warnings = _extract_attachments(
        zf,
        effective_project_id,
        id_remap,
        inserted,
    )
    warnings.extend(attach_warnings)

    await session.commit()

    return ImportResult(
        project_id=effective_project_id,
        mode=mode,
        imported_counts=imported_counts,
        skipped_counts=skipped_counts,
        attachment_count=attachment_count,
        warnings=warnings,
    )


__all__ = [
    "BundleError",
    "validate_bundle",
    "import_bundle",
]


# Re-export for tests
def _all_keys_for_test() -> list[str]:  # pragma: no cover - utility only
    return [k for k, *_ in _all_table_defs()]
