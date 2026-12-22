# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠DWG Takeoff service - business logic.

Stateless service layer. Handles:
- Drawing upload, processing, and retrieval
- DXF parsing via ezdxf (layers, entities, SVG thumbnail)
- Annotation CRUD and BOQ position linking
- Task/punchlist pin queries
"""

import asyncio
import json
import logging
import os
import uuid
from collections.abc import Callable, Collection
from contextlib import suppress
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from types import SimpleNamespace
from typing import Any

from fastapi import HTTPException, UploadFile, status
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.i18n import get_locale
from app.core.upload_streaming import read_upload_bounded
from app.core.validation.messages import translate
from app.database import async_session_factory
from app.modules.boq.link_quantity import LinkedQuantity, plan_linked_quantity, write_linked_quantity
from app.modules.boq.measurement_link import SOURCE_GROUP, TYPE_UNIT, DrawingMark, MeasurementLinkService
from app.modules.dwg_takeoff.extents import model_space_extents
from app.modules.dwg_takeoff.models import (
    DwgAnnotation,
    DwgDrawing,
    DwgDrawingVersion,
    DwgEntityGroup,
)
from app.modules.dwg_takeoff.repository import (
    DwgAnnotationRepository,
    DwgDrawingRepository,
    DwgDrawingVersionRepository,
    DwgEntityGroupRepository,
)
from app.modules.dwg_takeoff.schemas import (
    DwgAnnotationCreate,
    DwgAnnotationUpdate,
    DwgEntityGroupCreate,
    GroupBoqLinkRequest,
)

# Largest upload read into memory; the global body limit is far too high for this.
_MAX_DRAWING_UPLOAD_BYTES = 500 * 1024 * 1024

logger = logging.getLogger(__name__)


# Strong references to in-flight background conversion tasks. asyncio only
# keeps a WEAK reference to a task, so a detached ``create_task`` whose
# handle is dropped can be garbage-collected mid-run - cancelling the
# conversion and leaving the drawing stuck at status=uploaded/processing
# forever (the frontend poll of /drawings/{id} never completes). Holding
# the task here until it finishes prevents that; the done-callback evicts
# it so the set does not grow unbounded.
_BACKGROUND_CONVERSION_TASKS: set["asyncio.Task[None]"] = set()

#: Statuses a user may retry from, and the metadata a retry starts over without.
_RETRYABLE_STATUSES = frozenset({"error", "needs_conversion"})
_CONVERSION_META_KEYS = frozenset(
    {"error_code", "converter_error", "conversion_stage", "conversion_progress", "conversion_started_at"}
)

#: Seconds between two progress writes while a drawing is read.
_PROGRESS_INTERVAL_S = 2.0


def _spawn_dwg_conversion(drawing_id: uuid.UUID, file_path: str) -> "asyncio.Task[None]":
    """Launch the detached DWG conversion and retain a strong reference.

    Wraps ``asyncio.create_task`` so the returned task is stored in a
    module-level set (preventing premature garbage collection) and removed
    again once it completes. Returns the created task for callers/tests.
    """
    task = asyncio.create_task(_run_dwg_conversion_in_background(drawing_id, file_path))
    _BACKGROUND_CONVERSION_TASKS.add(task)
    task.add_done_callback(_BACKGROUND_CONVERSION_TASKS.discard)
    return task


# ── Orphaned-conversion (stale) detection ───────────────────────────────────
# The question this has to answer is "did the process that owned this
# conversion die?", not "has this taken too long?". Only the first one is a
# real defect: a detached asyncio task never survives a restart, so after a
# crash or reinstall nothing will ever complete or fail the row and the page
# polls "processing" forever - the "Converting... 2547m" spinner a real user
# hit.
#
# This used to be approximated with elapsed time, and the approximation was
# wrong in the expensive direction. It condemned conversions that were running
# perfectly well, and then told the user to delete the drawing, which is the
# one operation that was blocked at the time. Elapsed time cannot separate the
# two cases, because the work has no upper bound to compare against: the DDC
# subprocess is capped at OE_DWG_CONVERT_TIMEOUT_S, but the xlsx parse that
# follows it has no timeout at all and its cost tracks the size of the
# drawing. Measured on a 200,000 row export, that parse alone took 86 seconds.
# A 22 MB drawing can therefore cross any cutoff derived from the converter's
# budget while doing exactly what it should.
#
# So the task now reports that it is alive, and this reads that report. The
# cutoff stops being a guess about how long a customer's drawing takes and
# becomes a fact about how often we write, which is the one number we control.


def _heartbeat_interval_seconds() -> int:
    """How often a live conversion refreshes ``conversion_heartbeat_at``."""
    return max(1, int(os.getenv("OE_DWG_HEARTBEAT_S", "30")))


def _heartbeat_grace_seconds() -> int:
    """Silence after which a heartbeat-carrying conversion is deemed dead.

    Six missed beats. The generosity is deliberate and the errors are not
    symmetric: calling a live conversion dead tells the user to delete work
    that is still running, while calling a dead one live costs a spinner that
    lingers a while longer. Measured jitter on the heartbeat is 1.3x the
    interval even through the pure-Python xlsx parse that holds the GIL, so
    six beats is far outside anything scheduling delay can produce.
    """
    return _heartbeat_interval_seconds() * 6


def _legacy_stale_cutoff_seconds() -> int:
    """Elapsed-time cutoff used only for rows that carry no heartbeat at all.

    A NULL heartbeat means no conversion has run for this row since the
    heartbeat shipped. That is every row that predates the column, including
    genuinely orphaned ones, so the old elapsed-time rule is kept for exactly
    those and nothing else. It cannot misfire on a current conversion: the
    heartbeat is written in the same commit as the transition to
    ``processing``, so anything running today has a non-NULL value from its
    first moment.
    """
    convert_timeout = _dwg_convert_timeout_s()
    return max(convert_timeout * 2, 600)


def _dwg_convert_timeout_s() -> int:
    from app.modules.boq.ddc_runner import convert_timeout_s

    return convert_timeout_s("dwg")


_STALE_CONVERSION_MESSAGE = (
    "Conversion did not finish - it was most likely interrupted by a server "
    "restart or update while processing. Please remove this drawing and upload "
    "it again."
)


def _seconds_since(ts: datetime | None) -> float | None:
    """Age in seconds of a timestamp, or ``None`` if unset.

    Naive timestamps are treated as UTC (the app persists UTC).
    """
    if ts is None:
        return None
    now = datetime.now(UTC)
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=UTC)
    return (now - ts).total_seconds()


def _is_conversion_orphaned(
    *,
    heartbeat_at: datetime | None,
    age_seconds: float | None,
) -> bool:
    """True when the task owning a pre-terminal conversion is gone.

    Two rules, because there are two kinds of row and only one of them can
    speak for itself:

    * a heartbeat is present, so the conversion has run since this feature
      shipped and its silence is meaningful. Dead once it has stopped
      reporting for longer than the grace period.
    * the heartbeat is NULL, which is not evidence of death. It is what every
      row predating the column reads, and what a drawing that was uploaded but
      never converted reads. Fall back to elapsed time for those, which is the
      old rule kept for the only population it was ever right about.
    """
    if heartbeat_at is not None:
        silence = _seconds_since(heartbeat_at)
        return silence is not None and silence > _heartbeat_grace_seconds()
    return age_seconds is not None and age_seconds > _legacy_stale_cutoff_seconds()


class DrawingRemovedDuringConversion(Exception):
    """The drawing was deleted while its conversion was still running.

    Not an error condition. Deleting a drawing mid-conversion is something a
    user is entitled to do, and it is now the documented advice when a
    conversion really has been orphaned. Raised so the background task can
    stop and say what happened, rather than discovering it as a foreign key
    violation on the version insert and reporting a conversion failure that
    did not occur.
    """


async def _record_failure_on_fresh_session(drawing_id: uuid.UUID) -> None:
    """Mark a conversion failed from a new session; never raises."""
    try:
        async with async_session_factory() as session:
            await DwgTakeoffService(session)._mark_failed(drawing_id, "convert_failed", _CONVERT_FAILED_MESSAGE)
            await session.commit()
    except Exception:  # noqa: BLE001 - best effort after a failure already logged
        logger.warning("Could not record the failed conversion of drawing %s", drawing_id, exc_info=True)


async def _beat_while_converting(drawing_id: uuid.UUID) -> None:
    """Report the conversion alive until cancelled.

    Runs on its own session, opened and committed per beat, and this is the
    part that matters rather than an implementation detail. Sharing the
    conversion's session would put every beat inside whatever transaction the
    conversion happens to have open, holding a row lock on the drawing for the
    length of the work - which is precisely the defect that made a converting
    drawing impossible to edit or delete. A beat has to be a complete, tiny
    transaction of its own or it reintroduces the problem it exists to help
    diagnose.

    Failures are swallowed. A missed beat costs a little accuracy in the
    orphan check; a beat that raises would take down a conversion that is
    otherwise fine, and the tail wagging the dog is not a trade worth making.
    """
    interval = _heartbeat_interval_seconds()
    while True:
        try:
            async with async_session_factory() as session:
                touched = await session.execute(
                    update(DwgDrawing)
                    .where(DwgDrawing.id == drawing_id)
                    .values(conversion_heartbeat_at=datetime.now(UTC))
                )
                await session.commit()
            if touched.rowcount == 0:
                # The drawing is gone. Nothing to report alive, and continuing
                # would be a pointless write every interval until the
                # conversion notices for itself.
                return
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - a missed beat must never fail a conversion
            logger.debug("Heartbeat write failed for drawing %s", drawing_id, exc_info=True)
        await asyncio.sleep(interval)


def _sidecar_xlsx_path(file_path: str) -> str:
    """Where the DDC converter's intermediate spreadsheet lands for an upload.

    One definition with three callers: the conversion that creates it, the
    task that cleans it up afterwards, and drawing deletion. Deriving the name
    separately in each of those is how two of them end up disagreeing and the
    file survives whichever one was supposed to remove it.
    """
    return file_path.rsplit(".", 1)[0] + "_dwg.xlsx"


def _remove_sidecar_xlsx(file_path: str) -> None:
    """Delete the intermediate spreadsheet for an upload, if it is still there.

    It is a staging artefact. The entities JSON is written from it and nothing
    reads it afterwards, so keeping it costs disk proportional to the drawing
    for no benefit. A 22 MB DWG makes a large one, and a conversion that fails
    is usually retried, so the copies accumulate exactly on the installations
    least able to spare the room.

    Never raises. Cleanup that can fail a conversion is worse than the litter
    it removes.
    """
    sidecar = _sidecar_xlsx_path(file_path)
    try:
        os.remove(sidecar)
    except FileNotFoundError:
        pass
    except OSError:
        # Windows keeps a handle open a moment longer than the process that
        # held it, and a converter that was killed can leave one behind, so
        # this is expected often enough not to be a warning.
        logger.debug("Could not remove intermediate spreadsheet %s", sidecar, exc_info=True)


# ── DWG version sniff & gating (Indian-user stability ticket 2026-05-13) ────


# DWG R14 (1997) is the oldest format we will hand to DDC. Older
# versions are exotic and DDC genuinely cannot read them. Anything
# between R14 and R18 sometimes works and sometimes does not - we
# used to pre-emptively reject R14-R17 to spare users a misleading
# "empty output" error, but the 2026-05-14 bench showed several
# R16/R17 files DO convert successfully, so we now let DDC have a
# go and surface its real error if it fails.
_DWG_MIN_SUPPORTED_VERSION_CODE = "AC1014"

# Human-readable labels for the DWG magic-byte version codes we care
# about. The mapping follows the public DWG version-code table.
_DWG_VERSION_LABELS: dict[str, str] = {
    "AC1014": "DWG R14 (1997)",
    "AC1015": "DWG 2000 (R15)",
    "AC1018": "DWG 2004 (R16)",
    "AC1021": "DWG 2007 (R17)",
    "AC1024": "DWG 2010 (R18)",
    "AC1027": "DWG 2013 (R19)",
    "AC1032": "DWG 2018 (R22)",
}


def _sniff_dwg_version(path: str) -> tuple[str | None, str]:
    """Read the 6-byte DWG magic prefix and return ``(code, label)``.

    Returns ``(None, "")`` for anything that doesn't match the
    ``AC\\d{4}`` pattern - that includes:

    * Renamed PDFs (start with ``%PDF-``)
    * Renamed ZIPs (start with ``PK\\x03\\x04``)
    * Empty / truncated files
    * Files whose first 6 bytes are non-ASCII or arbitrary text

    Without this guard, the upstream DDC DwgExporter spends 90+ s
    chewing on the garbage input and then returns a misleading "empty
    output" error to the user. The Indian-user ticket (2026-05-13)
    traced 4 of 5 reported failures to PDF/ZIP files renamed with a
    ``.dwg`` extension by mistake.
    """
    try:
        with open(path, "rb") as f:
            head = f.read(6)
    except OSError:
        return None, ""

    if len(head) < 6:
        return None, ""

    # Must be ASCII first, then match the AC#### pattern.
    try:
        text = head.decode("ascii")
    except UnicodeDecodeError:
        return None, ""

    if not (text.startswith("AC") and text[2:].isdigit()):
        return None, ""

    label = _DWG_VERSION_LABELS.get(text, f"DWG ({text})")
    return text, label


def _looks_like_dxf(head: bytes) -> bool:
    """Return True if a 64-byte header looks like an ASCII or binary DXF.

    Binary DXF files start with the literal ``AutoCAD Binary DXF\\r\\n``
    sentinel (22 bytes, per the DXF reference). ASCII DXF files always
    begin with a group code line - the very first non-whitespace token
    is ``0`` followed by the line break and the ``SECTION`` keyword. We
    accept the broader ``0\\r?\\n\\s*SECTION`` shape because some CAD
    exporters use ``LF`` line endings on Linux and pad with spaces.

    A renamed PDF (``%PDF-``), ZIP (``PK\\x03\\x04``) or DWG (``AC####``)
    will fail this check, so the upload endpoint can return a clean 400
    instead of writing garbage to disk and waiting for the parse failure.
    """
    if not head:
        return False
    # Binary DXF sentinel - case-sensitive per the spec.
    if head.startswith(b"AutoCAD Binary DXF"):
        return True
    # ASCII DXF: skip leading whitespace, then group code "0", newline,
    # then "SECTION" within the first ~60 bytes. ezdxf is more lenient
    # than this but we only need to disambiguate from "this is clearly
    # something else" (PDF / ZIP / DWG / random text).
    stripped = head.lstrip()
    if not stripped.startswith(b"0"):
        return False
    # Scan a small window for the SECTION keyword to handle whitespace /
    # comment variations without bringing in a real DXF parser.
    return b"SECTION" in head[:128]


def _validate_cad_magic_bytes(content: bytes, file_format: str) -> tuple[bool, str]:
    """Sniff the first bytes of an upload and confirm the declared format.

    Returns ``(True, "")`` if the content matches the declared format, or
    ``(False, reason)`` with a user-friendly message otherwise. The upload
    endpoint surfaces this as a 400 so renamed PDFs / ZIPs / images never
    reach disk or the DDC subprocess.

    No i18n here - the message is consumed by the existing error wrapper
    which translates at render time.
    """
    head = content[:128] if content else b""
    if file_format == "dwg":
        code, _ = _sniff_dwg_version_bytes(head)
        if code is None:
            return False, (
                "This file does not look like a valid DWG. If you renamed "
                "a PDF / ZIP / image to .dwg, please upload the original "
                "CAD file instead."
            )
        return True, ""
    if file_format == "dxf":
        if not _looks_like_dxf(head):
            return False, (
                "This file does not look like a valid DXF. The file must "
                "start with a DXF group code (ASCII) or the "
                "'AutoCAD Binary DXF' sentinel."
            )
        return True, ""
    # Unknown format slips through - caller has already rejected by
    # extension by the time we get here.
    return True, ""


def _sniff_dwg_version_bytes(head: bytes) -> tuple[str | None, str]:
    """In-memory variant of :func:`_sniff_dwg_version` for upload streams.

    Operates on already-read bytes so we don't have to write the file to
    disk before deciding whether to accept it.
    """
    if len(head) < 6:
        return None, ""
    try:
        text = head[:6].decode("ascii")
    except UnicodeDecodeError:
        return None, ""
    if not (text.startswith("AC") and text[2:].isdigit()):
        return None, ""
    label = _DWG_VERSION_LABELS.get(text, f"DWG ({text})")
    return text, label


def _dwg_version_too_old(code: str | None) -> bool:
    """Return True if a sniffed DWG version code predates R18 (2010).

    ``None`` is the "couldn't sniff" sentinel - we say False (not too
    old) so the caller's downstream "is this a real DWG at all?"
    check fires first with the friendlier error message. Non-numeric
    tails are also tolerated as forward-compat: a future AC#### we
    don't recognise gets a chance instead of a blanket refusal.
    """
    if code is None:
        return False
    if not (code.startswith("AC") and code[2:].isdigit()):
        return False
    try:
        version_num = int(code[2:])
        floor_num = int(_DWG_MIN_SUPPORTED_VERSION_CODE[2:])
    except ValueError:
        return False
    return version_num < floor_num


def visible_entities(
    entities: list[dict[str, Any]],
    visible_layers: Collection[str] | None,
) -> list[dict[str, Any]]:
    """Drop entities whose layer the caller has switched off.

    Block definition members are exempt. A block's internal geometry carries
    its own authoring layer - usually "0", rarely the layer the INSERT sits on
    - so filtering them by layer deletes the definition while keeping the
    INSERT that needs it, and the block renders empty. Their visibility is
    governed by the INSERT that places them, which is how a CAD package
    resolves it too.

    Args:
        entities: Stored entity records.
        visible_layers: Layer names to keep, or ``None`` to keep every layer.

    Returns:
        The surviving records, in input order.
    """
    if visible_layers is None:
        return entities
    visible_set = set(visible_layers)
    return [e for e in entities if e.get("block") or e.get("layer", "0") in visible_set]


def _normalize_entity(raw: dict[str, Any], index: int) -> dict[str, Any]:
    """Flatten stored entity format to the shape the frontend DxfViewer expects.

    Stored format: {entity_type, layer, color, geometry_data: {…}}
    Frontend format: {id, type, layer, color, start?, end?, vertices?, …}
    """
    gd = raw.get("geometry_data", {})
    entity_type = raw.get("entity_type", "")
    # Map MTEXT → TEXT for the frontend renderer
    front_type = "TEXT" if entity_type == "MTEXT" else entity_type

    result: dict[str, Any] = {
        "id": f"e_{index}",
        "type": front_type,
        "layer": raw.get("layer", "0"),
        "color": raw.get("color", "#cccccc"),
    }

    # An entity carries EITHER the sheet it is drawn on, or the block
    # definition it belongs to. Never both. A definition member is drawn only
    # where an INSERT places it, so it has no sheet of its own and the page's
    # layout filter drops it from every sheet without needing to know why.
    if "layout" in raw:
        result["layout"] = raw["layout"]
    if raw.get("block"):
        result["block"] = raw["block"]
    # Millimetres; absent means ByBlock or default, which the viewer resolves.
    if raw.get("lineweight") is not None:
        result["lineweight"] = raw["lineweight"]

    if entity_type == "LINE":
        result["start"] = gd.get("start")
        result["end"] = gd.get("end")
    elif entity_type in ("LWPOLYLINE", "POLYLINE"):
        result["vertices"] = gd.get("points", [])
        result["closed"] = gd.get("closed", False)
    elif entity_type == "CIRCLE":
        result["start"] = gd.get("center")
        result["radius"] = gd.get("radius")
    elif entity_type == "ARC":
        result["start"] = gd.get("center")
        result["radius"] = gd.get("radius")
        result["start_angle"] = gd.get("start_angle", 0)
        result["end_angle"] = gd.get("end_angle", 6.283185307179586)
    elif entity_type == "ELLIPSE":
        result["start"] = gd.get("center")
        result["major_radius"] = gd.get("major_radius")
        result["minor_radius"] = gd.get("minor_radius")
        result["rotation"] = gd.get("rotation", 0)
        result["start_angle"] = gd.get("start_angle", 0)
        result["end_angle"] = gd.get("end_angle", 0)
        # Also provide major_axis for ezdxf-style format
        if "major_axis" in gd:
            result["major_axis"] = gd["major_axis"]
            result["ratio"] = gd.get("ratio", 1.0)
    elif entity_type in ("TEXT", "MTEXT"):
        result["start"] = gd.get("insert") or gd.get("insertion_point")
        result["text"] = gd.get("text", "")
        result["height"] = gd.get("height", 2.5)
        result["rotation"] = gd.get("rotation", 0)
        # Carry the text style + resolved font through to the viewer so it
        # renders the drawing's real font instead of a generic fallback.
        result["style"] = gd.get("style", "")
        result["font"] = gd.get("font", "")
        if entity_type == "MTEXT":
            result["attachment_point"] = gd.get("attachment_point", 1)
        elif gd.get("align_point"):
            result["halign"] = gd.get("halign", 0)
            result["valign"] = gd.get("valign", 0)
            result["align_point"] = gd["align_point"]
    elif entity_type == "INSERT":
        result["start"] = gd.get("insert") or gd.get("insertion_point")
        result["block_name"] = gd.get("block_name") or gd.get("name", "")
        result["rotation"] = gd.get("rotation", 0)
        result["x_scale"] = gd.get("x_scale", 1.0)
        result["y_scale"] = gd.get("y_scale", 1.0)
    elif entity_type == "HATCH":
        result["vertices"] = gd.get("points", [])
        result["closed"] = gd.get("closed", True)
        result["pattern_name"] = gd.get("pattern_name", "SOLID")
        result["is_solid"] = gd.get("is_solid", False)
        if gd.get("holes"):
            result["holes"] = gd["holes"]
        if gd.get("extra_loops"):
            result["extra_loops"] = gd["extra_loops"]
    elif entity_type == "SPLINE":
        result["type"] = "LWPOLYLINE"
        result["vertices"] = gd.get("points") or gd.get("control_points", [])
        result["closed"] = bool(gd.get("closed", False)) if gd.get("points") else False
    elif entity_type == "DIMENSION":
        # Drawn through its *D block when that arrived, else from these points.
        result["block_name"] = gd.get("block_name", "")
        result["dimension_type"] = gd.get("dimension_type", 0)
        result["measurement"] = gd.get("measurement")
        result["text_override"] = gd.get("text_override", "")
        result["start"] = gd.get("defpoint2") or gd.get("start")
        result["end"] = gd.get("defpoint3") or gd.get("end")
        result["dim_line_point"] = gd.get("defpoint")
        result["text_position"] = gd.get("text_midpoint")
        result["rotation"] = gd.get("angle", 0)
        if gd.get("text_height"):
            result["height"] = gd["text_height"]
    elif entity_type in ("SOLID", "TRACE"):
        result["type"] = "LWPOLYLINE"
        result["vertices"] = gd.get("points", [])
        result["closed"] = True
        result["filled"] = True

    return result


def _dwg_data_base() -> str:
    """Base directory for DWG blobs (the ACTIVE writable root).

    Defers to :func:`app.core.storage.resolve_data_dir` (lazy import) so this
    module can never disagree with where the platform actually writes blobs.
    That resolver honours ``OE_DATA_DIR`` > ``DATA_DIR`` > ``OE_CLI_DATA_DIR``
    before its persistent per-user / repo-relative default.

    Crucially this is the single root that :func:`safe_data_roots` always
    contains, so a DWG written here passes the download route's safe-root gate
    instead of being rejected and served as a placeholder. The old body
    defaulted to ``<cwd>/data`` - never a member of ``safe_data_roots()`` and
    sensitive to the process CWD - which is exactly what broke "ready" drawings
    on standalone / Docker / macOS deployments.

    Resolved PER CALL (not cached at import) so ``OE_DATA_DIR`` and test
    monkeypatching take effect. WRITES always target this root; READS may fall
    back across :func:`safe_data_roots` via :func:`_dwg_existing_path`.
    """
    from app.core.storage import resolve_data_dir

    return str(resolve_data_dir())


def _dwg_existing_path(base_subdir: str, key: str) -> str | None:
    """Resolve ``<base>/<base_subdir>/<key>`` to an existing file, READ-ONLY.

    Tries the ACTIVE data root first (``_dwg_data_base()``); if the blob is not
    there, probes every OTHER platform-owned data root from
    :func:`app.core.storage.safe_data_roots` for the same relative location.
    This lets a blob written under a prior data-dir resolution (e.g. before
    ``OE_DATA_DIR`` was honoured, the package-relative default a ``pip -U``
    replaced, or a different CWD) still be served instead of going missing.

    Reads fall back; WRITES never do. Containment is re-checked against each
    candidate root with ``relative_to`` so a crafted ``key`` can never escape a
    data root. Returns ``None`` when the file exists nowhere.
    """
    from app.core.storage import safe_data_roots

    # Reject path-traversal in the key before touching the filesystem.
    parts = [p for p in str(key).replace("\\", "/").split("/") if p and p != "."]
    if any(p == ".." for p in parts) or os.path.isabs(key):
        return None

    seen: set[str] = set()
    active = os.path.realpath(_dwg_data_base())
    roots = [active]
    for root in safe_data_roots():
        roots.append(os.path.realpath(str(root)))

    for root in roots:
        if root in seen:
            continue
        seen.add(root)
        candidate = os.path.realpath(os.path.join(root, base_subdir, *parts))
        # Containment: candidate must stay under this root.
        if os.path.commonpath([candidate, root]) != root:
            continue
        if os.path.isfile(candidate):
            if root != active:
                logger.info(
                    "dwg: %s/%s absent under active root %s; served from back-compat data root %s",
                    base_subdir,
                    key,
                    active,
                    root,
                )
            return candidate
    return None


def _get_upload_dir() -> str:
    """Get the upload directory for DWG files."""
    upload_dir = os.path.join(_dwg_data_base(), "dwg_uploads")
    os.makedirs(upload_dir, exist_ok=True)
    return upload_dir


def _get_entities_dir() -> str:
    """Get the storage directory for parsed entity JSON files."""
    entities_dir = os.path.join(_dwg_data_base(), "dwg_entities")
    os.makedirs(entities_dir, exist_ok=True)
    return entities_dir


def resolve_source_drawing_path(stored_file_path: str | None) -> str | None:
    """Resolve a drawing's source-blob path for READ, with back-compat fallback.

    The stored ``file_path`` is the absolute path captured at upload time under
    whatever data root was active then. If the data-dir resolution has since
    changed (e.g. the old ``<cwd>/data`` default, or before ``OE_DATA_DIR`` was
    honoured) that absolute path may no longer point at the file. We:

    1. return the stored path verbatim when it still exists as a regular file
       AND lives inside a platform-owned safe root (preserves the existing
       symlink / safe-root guarantees the download route relies on);
    2. otherwise recover the blob by its basename under ``dwg_uploads/`` across
       every :func:`safe_data_roots` (READ-ONLY fallback).

    Returns ``None`` when nothing resolves, so the caller keeps its existing
    placeholder / 404 behaviour. This never writes and never escapes a data
    root (``_dwg_existing_path`` re-checks containment per candidate).
    """
    from pathlib import Path

    from app.core.storage import is_within_safe_root

    if stored_file_path:
        try:
            resolved = os.path.realpath(stored_file_path)
        except OSError:
            resolved = ""
        if (
            resolved
            and os.path.isfile(resolved)
            and not os.path.islink(stored_file_path)
            and is_within_safe_root(Path(resolved))
        ):
            return resolved
        # Recover by basename across the back-compat read roots.
        basename = os.path.basename(stored_file_path)
        if basename:
            return _dwg_existing_path("dwg_uploads", basename)
    return None


def _extents_from_raw_entities(entities: list[dict[str, Any]]) -> dict[str, float] | None:
    """Compute a bounding box from stored (un-normalised) entity records.

    Used by the lazy units backfill to recover extents for legacy/seeded
    drawings whose version row stored ``extents == {}``. Returns ``None`` when
    no coordinates are found.

    This used to hold its own copy of the rule, and the copy disagreed with the
    parser's: it read the ``insert`` that every writer emits while the parser
    looked for an ``insertion_point`` nobody wrote, so the two reported
    different boxes for the same drawing and no test compared them. The rule
    now lives in one place, and the number this backfills is the number a fresh
    parse would have stored - model space, no block-local coordinates.
    """
    return model_space_extents(entities)


_CONVERT_FAILED_MESSAGE = (
    "The DWG converter could not read this file. It may be damaged or saved in a form "
    "the converter does not support. Open it in your CAD application, save it as DXF "
    "or as DWG 2018, and upload that file. You can delete this drawing."
)
_PARSE_FAILED_MESSAGE = (
    "The drawing could not be read. Open it in your CAD application, save it as DXF "
    "or as DWG 2018, and upload that file. You can delete this drawing."
)


#: Bytes hashed per read when fingerprinting an upload.
_HASH_CHUNK = 1 << 20

#: Parse results kept from a finished conversion, so the same file uploaded again is not converted again.
_CACHE_RESULT_FIELDS = ("layers", "extents", "units", "xrefs", "entity_count")


def file_sha256(path: str) -> str:
    """Hex SHA-256 of a file, read in chunks so a large drawing never sits in memory."""
    import hashlib

    digest = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(_HASH_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def _cache_dir(content_hash: str) -> str:
    return os.path.join(_get_entities_dir(), "_by_hash", content_hash[:2], content_hash)


def _link_or_copy(src: str, dst: str) -> None:
    import shutil

    os.makedirs(os.path.dirname(dst), exist_ok=True)
    with suppress(FileNotFoundError):
        os.remove(dst)
    try:
        os.link(src, dst)
    except OSError:
        shutil.copyfile(src, dst)


def store_parse_cache(content_hash: str, result: dict[str, Any], entities_key: str, thumbnail_key: str) -> None:
    """Keep a finished parse under the file's hash. Entities and thumbnail are hard links, not copies."""
    folder = _cache_dir(content_hash)
    entities_src = os.path.join(_get_entities_dir(), entities_key)
    thumb_src = os.path.join(_dwg_data_base(), "dwg_thumbnails", thumbnail_key)
    if not os.path.isfile(entities_src):
        return
    _link_or_copy(entities_src, os.path.join(folder, "entities.json"))
    if os.path.isfile(thumb_src):
        _link_or_copy(thumb_src, os.path.join(folder, "thumbnail.svg"))
    meta = {k: result.get(k) for k in _CACHE_RESULT_FIELDS}
    tmp = os.path.join(folder, "result.json.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(meta, f)
    os.replace(tmp, os.path.join(folder, "result.json"))


def load_parse_cache(content_hash: str, entities_key: str, thumbnail_key: str) -> dict[str, Any] | None:
    """Restore a cached parse into this drawing's keys, or None when the file was never parsed whole."""
    folder = _cache_dir(content_hash)
    result_path = os.path.join(folder, "result.json")
    entities_path = os.path.join(folder, "entities.json")
    if not (os.path.isfile(result_path) and os.path.isfile(entities_path)):
        return None
    try:
        with open(result_path, encoding="utf-8") as f:
            meta = json.load(f)
    except (OSError, ValueError):
        return None
    if not isinstance(meta, dict) or not isinstance(meta.get("layers"), list):
        return None
    _link_or_copy(entities_path, os.path.join(_get_entities_dir(), entities_key))
    thumb_cached = os.path.join(folder, "thumbnail.svg")
    if os.path.isfile(thumb_cached):
        _link_or_copy(thumb_cached, os.path.join(_dwg_data_base(), "dwg_thumbnails", thumbnail_key))
    meta["layers"] = [dict(layer) for layer in meta["layers"] if isinstance(layer, dict)]
    return meta


def _process_dxf_sync(
    file_path: str,
    entities_key: str,
    thumbnail_key: str,
    progress: Callable[[int, int], None] | None = None,
) -> dict[str, Any]:
    """Synchronous DXF processing - runs in a thread via asyncio.to_thread.

    Parses the DXF file, saves entities JSON, and generates SVG thumbnail.
    Returns a dict with parse results and storage keys.
    """
    from app.modules.dwg_takeoff.dxf_processor import (
        THUMBNAIL_RENDER_MAX_ENTITIES,
        generate_svg_thumbnail,
        parse_dxf,
        svg_thumbnail_from_entities,
    )

    result = parse_dxf(file_path, progress)

    # Save entities JSON to disk
    entities_path = os.path.join(_get_entities_dir(), entities_key)
    os.makedirs(os.path.dirname(entities_path), exist_ok=True)
    # Unlink first: the old file may be a hard link into the parse cache.
    with suppress(FileNotFoundError):
        os.remove(entities_path)
    with open(entities_path, "w", encoding="utf-8") as f:
        json.dump(result["entities"], f)

    # Generate and save SVG thumbnail
    if len(result["entities"]) > THUMBNAIL_RENDER_MAX_ENTITIES:
        svg_content = svg_thumbnail_from_entities(result["entities"])
    else:
        svg_content = generate_svg_thumbnail(file_path)
    thumb_dir = os.path.join(_dwg_data_base(), "dwg_thumbnails")
    thumb_path = os.path.join(thumb_dir, thumbnail_key)
    os.makedirs(os.path.dirname(thumb_path), exist_ok=True)
    with suppress(FileNotFoundError):
        os.remove(thumb_path)
    with open(thumb_path, "w", encoding="utf-8") as f:
        f.write(svg_content)

    return result


# ── Revision compare (Item 17) ──────────────────────────────────────────────


def _layer_count_map(layers: Any) -> dict[str, int]:
    """Reduce a stored ``layers`` blob to ``{layer_name: entity_count}``.

    Accepts both the canonical list-of-dicts shape and the legacy
    dict-keyed-by-name shape (mirrors
    ``DwgDrawingVersionResponse._normalize_layers``). A layer missing an
    ``entity_count`` contributes 0 so a count-less layer still appears in
    the diff as present. Never raises - a malformed blob yields ``{}`` so
    the compare degrades to "no entity changes" rather than a 500.
    """
    rows: list[Any]
    if isinstance(layers, dict):
        rows = list(layers.values())
    elif isinstance(layers, list):
        rows = layers
    else:
        return {}

    out: dict[str, int] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        name = str(row.get("name") or "").strip()
        if not name:
            continue
        try:
            count = int(row.get("entity_count") or 0)
        except (TypeError, ValueError):
            count = 0
        # Sum duplicates defensively (some parsers emit one row per layout).
        out[name] = out.get(name, 0) + count
    return out


def _compute_entity_diff(
    from_layers: Any,
    to_layers: Any,
) -> list[dict[str, Any]]:
    """Diff two versions' layer profiles into entity-diff rows.

    Entities carry no stable cross-parse identity, so we compare the
    per-layer entity count. A layer present only in the new version is
    ``added``; only in the old version ``removed``; present in both with
    a different count ``modified``; identical count ``unchanged``. Rows
    are returned sorted by layer name for deterministic output.
    """
    from_map = _layer_count_map(from_layers)
    to_map = _layer_count_map(to_layers)

    rows: list[dict[str, Any]] = []
    for layer in sorted(set(from_map) | set(to_map)):
        old_count = from_map.get(layer, 0)
        new_count = to_map.get(layer, 0)
        if layer not in from_map:
            change_type = "added"
        elif layer not in to_map:
            change_type = "removed"
        elif old_count != new_count:
            change_type = "modified"
        else:
            change_type = "unchanged"
        rows.append(
            {
                "change_type": change_type,
                "entity_id": layer,
                "entity_type": "layer",
                "layer": layer,
                "old_count": old_count,
                "new_count": new_count,
                "delta": new_count - old_count,
            }
        )
    return rows


def _summarize_diff(
    entity_rows: list[dict[str, Any]],
    annotation_rows: list[dict[str, Any]],
    *,
    from_entity_count: int,
    to_entity_count: int,
) -> dict[str, Any]:
    """Roll entity + annotation diff rows into the compare summary block.

    Shared by the single-drawing version compare and the drawing-pair
    compare so both emit an identical summary shape: per-bucket
    traffic-light tallies for entities and annotations, plus the net cost
    impact in a single base currency (never blended across currencies).
    ``unchanged`` is excluded from the headline change tallies but still
    returned in the rows for the "show all" view.
    """

    def _tally(rows: list[dict[str, Any]]) -> dict[str, int]:
        tally = {"added": 0, "removed": 0, "modified": 0, "unchanged": 0}
        for row in rows:
            tally[row["change_type"]] = tally.get(row["change_type"], 0) + 1
        return tally

    # Net cost impact across all linked annotations whose value changed.
    net_impact = Decimal("0")
    cost_currency: str | None = None
    has_cost = False
    for row in annotation_rows:
        if row.get("cost_impact") is not None:
            has_cost = True
            cost_currency = row.get("cost_currency") or cost_currency
            try:
                net_impact += Decimal(str(row["cost_impact"]))
            except (InvalidOperation, ValueError, TypeError):
                continue

    return {
        "entities": _tally(entity_rows),
        "annotations": _tally(annotation_rows),
        "net_cost_impact": (str(net_impact.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)) if has_cost else None),
        "cost_currency": cost_currency,
        "from_entity_count": from_entity_count,
        "to_entity_count": to_entity_count,
    }


def _to_float(value: Any) -> float | None:
    """Coerce a ``Decimal``/number/string measurement to ``float`` or None.

    ``DwgAnnotation.measurement_value`` round-trips as ``Decimal`` (the
    Numeric(18,6) column); the diff response exposes plain floats. A
    ``None`` or unparseable value collapses to ``None`` so a value-less
    annotation never reads as ``0`` in the diff.
    """
    if value is None:
        return None
    try:
        return float(value)
    except (ValueError, TypeError, InvalidOperation):
        return None


def _annotation_label(ann: "DwgAnnotation") -> str | None:
    """Short human label for an annotation row in the diff table."""
    text = (ann.text or "").strip()
    if text:
        return text[:120]
    return ann.annotation_type


def _calculate_cost_impact(
    *,
    old_value: float | None,
    new_value: float | None,
    unit_rate: str | int | float | Decimal | None,
) -> str | None:
    """Signed money delta ``(new - old) * unit_rate`` as a Decimal string.

    Returns ``None`` when the impact cannot be computed (either value
    missing, or the rate is unparseable / zero). The result is quantised
    to 2 fractional digits with commercial rounding (ROUND_HALF_UP), the
    same boundary the BOQ rollups use, and is expressed in the project's
    base currency - the caller never blends currencies because a BOQ
    position's ``unit_rate`` is already stored in that base currency.
    """
    if old_value is None or new_value is None:
        return None
    try:
        rate = Decimal(str(unit_rate).strip()) if unit_rate not in (None, "") else Decimal("0")
    except (InvalidOperation, ValueError, TypeError):
        return None
    if not rate.is_finite() or rate == 0:
        return None
    try:
        delta = Decimal(repr(float(new_value))) - Decimal(repr(float(old_value)))
    except (InvalidOperation, ValueError, TypeError):
        return None
    impact = (delta * rate).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return str(impact)


def _build_revision_narrative(
    *,
    entity_tally: dict[str, Any],
    annotation_tally: dict[str, Any],
    changed_linked_count: int,
) -> str:
    """Plain-text description of a revision delta for a draft variation.

    Built only from the deterministic summary tallies (no AI). Reads like
    "3 layers added, 1 removed, 2 changed; 4 annotations added, 1 removed,
    5 changed; 2 priced (linked-to-BOQ) annotation values changed." so the
    estimator sees what moved before they confirm the variation.
    """

    def _n(tally: dict[str, Any], key: str) -> int:
        try:
            return int(tally.get(key, 0) or 0)
        except (ValueError, TypeError):
            return 0

    parts = [
        (
            f"{_n(entity_tally, 'added')} layers added, "
            f"{_n(entity_tally, 'removed')} removed, "
            f"{_n(entity_tally, 'modified')} changed"
        ),
        (
            f"{_n(annotation_tally, 'added')} annotations added, "
            f"{_n(annotation_tally, 'removed')} removed, "
            f"{_n(annotation_tally, 'modified')} changed"
        ),
        f"{changed_linked_count} priced (linked-to-BOQ) annotation values changed",
    ]
    return (
        "Auto-generated from a drawing revision compare. "
        + "; ".join(parts)
        + ". Review and confirm before submitting this variation."
    )


# Drawn marks whose value is a length (1) or an area (2) in raw drawing units.
_MEASURE_POWER = {"distance": 1, "line": 1, "polyline": 1, "area": 2, "circle": 2, "rectangle": 2}


class DwgTakeoffService:
    """Business logic for DWG drawings, versions, and annotations."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.drawing_repo = DwgDrawingRepository(session)
        self.version_repo = DwgDrawingVersionRepository(session)
        self.annotation_repo = DwgAnnotationRepository(session)
        self.group_repo = DwgEntityGroupRepository(session)

    # ── Drawing upload & processing ─────────────────────────────────────

    async def upload_drawing(
        self,
        project_id: uuid.UUID,
        file: UploadFile,
        user_id: str,
        *,
        name: str | None = None,
        discipline: str | None = None,
        sheet_number: str | None = None,
    ) -> DwgDrawing:
        """Upload a DWG/DXF file and create a database record.

        The file is saved to disk and processing is triggered in a background thread.
        """
        filename = file.filename or "drawing.dxf"
        ext = os.path.splitext(filename)[1].lower()
        if ext not in (".dwg", ".dxf"):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Only .dwg and .dxf files are supported",
            )

        file_format = ext.lstrip(".")
        content = await read_upload_bounded(file, _MAX_DRAWING_UPLOAD_BYTES, what="Drawing")
        size_bytes = len(content)

        # Magic-byte validation - reject renamed PDFs/ZIPs/images BEFORE
        # writing them to disk or burning a DB row. The extension check
        # above only confirms the user typed ``.dwg`` / ``.dxf``; this
        # confirms the bytes match. Closes the class of "90+s DDC chew
        # on garbage input" reports from the 2026-05-13 stability ticket
        # for the DXF path too (the previous sniff fired only on DWG).
        ok, reason = _validate_cad_magic_bytes(content, file_format)
        if not ok:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=reason,
            )

        # Create drawing record FIRST (before writing file to disk)
        upload_dir = _get_upload_dir()
        file_id = str(uuid.uuid4())
        file_path = os.path.join(upload_dir, f"{file_id}{ext}")

        drawing = DwgDrawing(
            project_id=project_id,
            name=name or os.path.splitext(filename)[0],
            filename=filename,
            file_format=file_format,
            file_path=file_path,
            size_bytes=size_bytes,
            status="uploaded",
            discipline=discipline,
            sheet_number=sheet_number,
            created_by=user_id,
            metadata_={},
        )
        drawing = await self.drawing_repo.create(drawing)
        drawing_id = drawing.id

        # Save file to disk AFTER DB record exists; clean up on failure
        try:
            with open(file_path, "wb") as f:
                f.write(content)
        except Exception:
            await self.drawing_repo.delete(drawing_id)
            raise

        logger.info(
            "Drawing uploaded: %s (%s, %d bytes) project=%s",
            filename,
            file_format,
            size_bytes,
            project_id,
        )

        # Cross-link: create a Document row pointing at the same file on
        # disk so the drawing also appears in the Documents hub.  This is
        # best-effort - failure here MUST NOT break the drawing upload.
        # The document is NOT a copy: ``file_path`` references the same
        # blob already persisted by the dwg_takeoff module.
        try:
            from app.modules.documents.models import Document

            xlink_doc = Document(
                project_id=project_id,
                name=filename,
                description=f"DWG/DXF drawing: {name or filename}",
                category="drawing",
                file_size=size_bytes,
                mime_type=f"image/vnd.{file_format}",
                file_path=file_path,
                version=1,
                uploaded_by=user_id or "",
                tags=["dwg-takeoff", file_format] + ([discipline] if discipline else []),
                metadata_={
                    "source_module": "dwg_takeoff",
                    "source_id": str(drawing_id),
                },
            )
            self.session.add(xlink_doc)
            await self.session.flush()
            logger.info(
                "Cross-linked DWG drawing %s → document %s",
                drawing_id,
                xlink_doc.id,
            )
        except Exception as exc:
            logger.warning("Failed to cross-link DWG to documents hub: %s", exc)

        # Trigger processing.
        #
        # DXF: parsed locally with ezdxf - fast (<2 s for typical
        # drawings), runs inline so the response carries final
        # status=ready / entity counts.
        #
        # DWG: handed to the DDC DwgExporter binary which can take
        # 30-120 s and occasionally hangs / crashes. Awaiting it
        # inline used to exhaust the uvicorn worker pool - a single
        # stuck conversion would queue subsequent uploads behind it
        # until they hit the client's read timeout (observed
        # 2026-05-14: one R16 crash poisoned the next 5+ uploads with
        # HTTP 500 / ReadTimeout). We commit the upload row first so
        # a fresh AsyncSession in the background task can see it,
        # then fire-and-forget the conversion. The frontend already
        # polls /drawings/{id} to observe status transition
        # uploaded → processing → ready/error.
        if file_format == "dxf":
            await self._process_drawing(drawing_id, file_path)
        elif file_format == "dwg":
            await self.session.commit()
            # Retain a strong reference so the detached task isn't GC'd
            # mid-conversion (see _spawn_dwg_conversion).
            _spawn_dwg_conversion(drawing_id, file_path)

        await self.session.refresh(drawing)
        return drawing

    async def upload_revision(
        self,
        drawing_id: uuid.UUID,
        file: UploadFile,
        user_id: str,
    ) -> DwgDrawing:
        """Upload a new revision onto an EXISTING drawing.

        Unlike :meth:`upload_drawing`, this reuses the drawing row and
        appends the new parse as version N+1 instead of creating a second
        drawing. Mirrors the upload path for the extension check, magic-byte
        validation and on-disk storage (to a fresh path so the previous
        revision's blob is left intact), then repoints the existing row at
        the new file and re-runs the SAME processing dispatch. Both
        ``_process_drawing`` (DXF) and ``_handle_dwg`` (DWG) resolve the next
        version number via ``get_next_version_number``, so the revision
        history accrues on one drawing and the revision-compare flow works
        off a single drawing id.

        Raises 404 if the drawing does not exist, 400 on a bad extension or
        content that fails magic-byte validation.
        """
        drawing = await self.get_drawing(drawing_id)  # 404 if missing
        # Capture the project id NOW, before the upload rewrites the drawing, so
        # nothing below reloads it and raises MissingGreenlet. The cross-link
        # bump uses this captured value so it bumps the project the file was
        # uploaded against (BUG-D-TKC-002d).
        project_id = drawing.project_id

        filename = file.filename or "drawing.dxf"
        ext = os.path.splitext(filename)[1].lower()
        if ext not in (".dwg", ".dxf"):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Only .dwg and .dxf files are supported",
            )

        file_format = ext.lstrip(".")
        content = await read_upload_bounded(file, _MAX_DRAWING_UPLOAD_BYTES, what="Drawing")
        size_bytes = len(content)

        # Same magic-byte gate as the direct upload path - reject a renamed
        # PDF/ZIP/image before it reaches disk or the DDC subprocess.
        ok, reason = _validate_cad_magic_bytes(content, file_format)
        if not ok:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=reason,
            )

        # Write the revision to a NEW path so the previous version's blob is
        # left untouched. Any write failure leaves the existing row (and its
        # current file) intact - we never delete the drawing here.
        upload_dir = _get_upload_dir()
        file_id = str(uuid.uuid4())
        new_path = os.path.join(upload_dir, f"{file_id}{ext}")
        with open(new_path, "wb") as f:
            f.write(content)

        # Repoint the existing drawing row at the new revision. status resets
        # to "uploaded" so the viewer shows the in-flight state until the new
        # parse completes; error_message is cleared from any prior failure.
        await self.drawing_repo.update_fields(
            drawing_id,
            file_path=new_path,
            filename=filename,
            file_format=file_format,
            size_bytes=size_bytes,
            status="uploaded",
            error_message=None,
        )
        await self._set_error_code(drawing_id, None)

        logger.info(
            "Drawing revision uploaded: %s (%s, %d bytes) drawing=%s",
            filename,
            file_format,
            size_bytes,
            drawing_id,
        )

        # Best-effort: bump the cross-linked Document (created by the original
        # upload) so the Documents hub reflects the new revision and points at
        # the current blob. Never break the revision upload on failure.
        try:
            from sqlalchemy import select as _sa_select

            from app.modules.documents.models import Document

            stmt = _sa_select(Document).where(Document.project_id == project_id).limit(500)
            docs = (await self.session.execute(stmt)).scalars().all()
            target = str(drawing_id)
            for doc in docs:
                meta = doc.metadata_ or {}
                if str(meta.get("source_id") or "") == target:
                    doc.version = int(doc.version or 1) + 1
                    doc.file_path = new_path
                    doc.file_size = size_bytes
                    self.session.add(doc)
                    await self.session.flush()
                    break
        except Exception as exc:  # noqa: BLE001 - cross-link bump is best-effort
            logger.warning(
                "Failed to bump cross-linked document for drawing %s: %s",
                drawing_id,
                exc,
            )

        # Same dispatch policy as upload_drawing: DXF parses inline so the
        # response already carries the new version; DWG is committed first and
        # converted in a detached task while the client polls /drawings/{id}.
        # Both paths store the parse as version N+1 via get_next_version_number.
        if file_format == "dxf":
            await self._process_drawing(drawing_id, new_path)
        elif file_format == "dwg":
            await self.session.commit()
            # Retain a strong reference so the detached task isn't GC'd
            # mid-conversion (see _spawn_dwg_conversion).
            _spawn_dwg_conversion(drawing_id, new_path)

        await self.session.refresh(drawing)
        return drawing

    async def import_drawing_from_document(
        self,
        document_id: uuid.UUID,
        user_id: str,
        *,
        name: str | None = None,
        discipline: str | None = None,
    ) -> DwgDrawing:
        """Create a DWG/DXF drawing from an already-uploaded Document.

        The Documents hub and DWG takeoff module both persist files on
        disk; a CAD file uploaded through /files (or any other module)
        lives only as a ``Document`` row and has no ``DwgDrawing`` to
        render in the takeoff viewer. Opening it via "Open in DWG Takeoff"
        previously produced a blank page because the deep-link handler
        could only resolve an *existing* drawing. This method materialises
        the missing drawing on demand so the document opens immediately.

        Behaviour:

        * **Idempotent** - if a drawing already references this document
          (cross-link ``source_id`` / ``imported_from_document_id``) or
          points at the same blob on disk, the existing one is returned
          instead of creating a duplicate (re-clicking is a no-op).
        * Reads the document's bytes from disk, runs the same magic-byte
          validation as the direct upload path, copies the blob into the
          DWG upload dir, creates the drawing row, and dispatches
          processing (DXF inline → ``ready``; DWG fire-and-forget).
        * Raises 404 when the document or its file is missing, 400 when
          it is not a ``.dwg`` / ``.dxf`` file.

        The owning project's access has already been gated by the router
        (``verify_project_access`` on ``document.project_id``) before this
        runs, so ``project_id`` here is trusted.
        """
        from app.modules.documents.models import Document

        document = await self.session.get(Document, document_id)
        if document is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Document not found",
            )

        project_id = document.project_id
        source_filename = document.name or "drawing.dxf"
        ext = os.path.splitext(source_filename)[1].lower()
        if ext not in (".dwg", ".dxf"):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="This document is not a DWG/DXF file and cannot be opened in DWG Takeoff.",
            )
        file_format = ext.lstrip(".")

        # Idempotency - never create a second drawing for the same
        # document. Two earlier rows can reference it:
        #   1. A drawing imported here before (``imported_from_document_id``).
        #   2. The drawing whose own upload created this document via the
        #      cross-link (``Document.metadata.source_id`` → drawing id).
        # Both are checked so re-clicking "Open in DWG Takeoff" reuses the
        # existing drawing instead of duplicating files + DB rows.
        doc_meta = dict(document.metadata_ or {})
        if doc_meta.get("source_module") == "dwg_takeoff" and doc_meta.get("source_id"):
            try:
                existing = await self.drawing_repo.get_by_id(
                    uuid.UUID(str(doc_meta["source_id"])),
                )
            except (ValueError, TypeError):
                existing = None
            if existing is not None and existing.project_id == project_id:
                return existing

        existing_by_link = await self._find_drawing_for_document(project_id, document_id)
        if existing_by_link is not None:
            return existing_by_link

        # Read the source bytes from disk. A missing blob is a 404 (the
        # document row exists but the file is gone) rather than a 500.
        src_path = document.file_path or ""
        if not src_path or not os.path.exists(src_path):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="The document's file is no longer available on disk.",
            )
        try:
            with open(src_path, "rb") as f:
                content = f.read()
        except OSError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Unable to read the document's file.",
            ) from exc

        size_bytes = len(content)

        # Same magic-byte gate as the direct upload path - a document
        # whose name ends in .dwg/.dxf but whose bytes are a renamed
        # PDF/ZIP/image is rejected before we burn a drawing row.
        ok, reason = _validate_cad_magic_bytes(content, file_format)
        if not ok:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=reason,
            )

        # Copy the blob into the DWG upload dir under a fresh id so the
        # drawing owns its own file (deleting the drawing won't strand the
        # original document, and vice versa).
        upload_dir = _get_upload_dir()
        file_id = str(uuid.uuid4())
        file_path = os.path.join(upload_dir, f"{file_id}{ext}")

        drawing = DwgDrawing(
            project_id=project_id,
            name=name or os.path.splitext(source_filename)[0],
            filename=source_filename,
            file_format=file_format,
            file_path=file_path,
            size_bytes=size_bytes,
            status="uploaded",
            discipline=discipline,
            created_by=user_id or "",
            metadata_={"imported_from_document_id": str(document_id)},
        )
        drawing = await self.drawing_repo.create(drawing)
        drawing_id = drawing.id

        try:
            with open(file_path, "wb") as f:
                f.write(content)
        except Exception:
            await self.drawing_repo.delete(drawing_id)
            raise

        # Point the source document back at its new drawing so the
        # Documents hub deep-link resolves the drawing directly next time
        # (and the idempotency check above short-circuits future imports).
        try:
            document.metadata_ = {
                **doc_meta,
                "source_module": "dwg_takeoff",
                "source_id": str(drawing_id),
            }
            self.session.add(document)
            await self.session.flush()
        except Exception as exc:  # noqa: BLE001 - best-effort cross-link
            logger.warning(
                "Failed to back-link document %s → drawing %s: %s",
                document_id,
                drawing_id,
                exc,
            )

        logger.info(
            "Imported drawing %s from document %s (%s, %d bytes) project=%s",
            drawing_id,
            document_id,
            file_format,
            size_bytes,
            project_id,
        )

        # Same dispatch policy as upload_drawing: DXF parses inline so the
        # response already carries status=ready; DWG is committed first and
        # converted in a detached task while the client polls /drawings/{id}.
        if file_format == "dxf":
            await self._process_drawing(drawing_id, file_path)
        elif file_format == "dwg":
            await self.session.commit()
            # Retain a strong reference so the detached task isn't GC'd
            # mid-conversion (see _spawn_dwg_conversion).
            _spawn_dwg_conversion(drawing_id, file_path)

        await self.session.refresh(drawing)
        return drawing

    async def _find_drawing_for_document(
        self,
        project_id: uuid.UUID,
        document_id: uuid.UUID,
    ) -> DwgDrawing | None:
        """Return a drawing already imported from ``document_id``, if any.

        Scans the project's drawings for one whose metadata carries the
        ``imported_from_document_id`` back-reference. The drawing count
        per project is small (tens, not thousands), so a list scan is
        cheaper than adding an indexed JSON column for a once-per-open
        idempotency check.
        """
        items, _ = await self.drawing_repo.list_for_project(
            project_id,
            offset=0,
            limit=200,
        )
        target = str(document_id)
        for item in items:
            meta = item.metadata_ or {}
            if str(meta.get("imported_from_document_id") or "") == target:
                return item
        return None

    async def _process_drawing(
        self,
        drawing_id: uuid.UUID,
        file_path: str,
        *,
        content_hash: str | None = None,
        cached: dict[str, Any] | None = None,
    ) -> None:
        """Process a DXF file: parse layers/entities, generate thumbnail.

        ``cached`` is a parse already restored from the cache (no parse runs);
        ``content_hash`` stores a fresh parse under that hash for the next upload.
        """
        await self.drawing_repo.update_fields(drawing_id, status="processing")
        # Release the row lock before the parse: the heartbeat writes to this row
        # from its own session and would block for the whole parse, so a long one
        # read as an orphaned conversion and the page said "interrupted by a restart".
        await self.session.commit()

        # Prepare storage keys
        entities_key = f"{drawing_id}/entities.json"
        thumbnail_key = f"{drawing_id}/thumbnail.svg"

        try:
            if cached is not None:
                result = cached
            else:
                result = await self._parse_with_progress(drawing_id, file_path, entities_key, thumbnail_key)
                if content_hash:
                    try:
                        await asyncio.to_thread(store_parse_cache, content_hash, result, entities_key, thumbnail_key)
                    except OSError:
                        logger.warning("Parse cache not written for drawing %s", drawing_id, exc_info=True)

            await self._set_conversion_stage(drawing_id, "building_layers")
            await self.session.commit()

            # Create drawing version
            version_number = await self.version_repo.get_next_version_number(drawing_id)
            # Treat 0-entity DXFs as a user-visible failure rather than a
            # silent ``ready`` row. Without this the frontend mounts the
            # canvas, sees an empty entity list, and shows an indefinite
            # loading spinner - there's nothing to render and no banner to
            # explain. Surfaced as ``empty`` so an explicit message is
            # shown ("This DXF contains no entities"). DDC- and ezdxf-
            # generated empty files (e.g. mozman/ezdxf empty_handles.dxf
            # fixture, 1.3 KB) both land here.
            entity_count_val = int(result.get("entity_count") or 0)
            is_empty = entity_count_val == 0
            version = DwgDrawingVersion(
                drawing_id=drawing_id,
                version_number=version_number,
                layers=result["layers"],
                entities_key=entities_key,
                entity_count=entity_count_val,
                extents=result["extents"],
                units=result["units"],
                status="empty" if is_empty else "ready",
                metadata_={"xrefs": result["xrefs"]} if result.get("xrefs") else {},
            )
            await self.version_repo.create(version)

            # Update drawing status
            await self.drawing_repo.update_fields(
                drawing_id,
                status="empty" if is_empty else "ready",
                thumbnail_key=thumbnail_key,
                error_message=(
                    "This DXF/DWG contains no drawable entities - the file is empty or contains only metadata."
                    if is_empty
                    else None
                ),
            )
            await self._set_error_code(drawing_id, "empty" if is_empty else None)

            if is_empty:
                logger.warning(
                    "Drawing %s parsed as empty (0 entities, %d layers) - surfacing status=empty to the user",
                    drawing_id,
                    len(result["layers"]),
                )
            else:
                logger.info(
                    "Drawing processed: %s - %d entities, %d layers",
                    drawing_id,
                    result["entity_count"],
                    len(result["layers"]),
                )

        except ImportError:
            await self._mark_failed(
                drawing_id,
                "ezdxf_missing",
                "ezdxf is not installed - cannot process DXF files",
            )
            logger.error("ezdxf not installed - cannot process drawing %s", drawing_id)

        except Exception as exc:
            # The exception text names server paths; it goes to the log only.
            await self._mark_failed(drawing_id, "parse_failed", _PARSE_FAILED_MESSAGE)
            logger.exception("Failed to process drawing %s: %s", drawing_id, exc)

    async def _parse_with_progress(
        self, drawing_id: uuid.UUID, file_path: str, entities_key: str, thumbnail_key: str
    ) -> dict[str, Any]:
        """Parse in a worker thread and publish entities read / total while it runs."""
        state: dict[str, int] = {}

        def report(done: int, total: int) -> None:
            state["done"] = done
            state["total"] = total

        task = asyncio.ensure_future(
            asyncio.to_thread(_process_dxf_sync, file_path, entities_key, thumbnail_key, report)
        )
        published: tuple[int, int] | None = None
        while not task.done():
            await asyncio.wait({task}, timeout=_PROGRESS_INTERVAL_S)
            current = (state.get("done", 0), state.get("total", 0))
            if current != published and current[1] > 0:
                published = current
                with suppress(Exception):
                    await self._set_progress(drawing_id, *current)
        return task.result()

    async def _set_progress(self, drawing_id: uuid.UUID, done: int, total: int) -> None:
        """Record ``entities read / total`` of the running stage for the progress card."""
        drawing = await self.drawing_repo.get_by_id(drawing_id)
        if drawing is None:
            return
        meta = dict(drawing.metadata_ or {})
        meta["conversion_progress"] = {"done": int(done), "total": int(total)}
        await self.drawing_repo.update_fields(drawing_id, metadata_=meta)
        await self.session.commit()

    async def _set_error_code(self, drawing_id: uuid.UUID, code: str | None) -> None:
        """Record (or clear) the stable failure code the page translates."""
        drawing = await self.drawing_repo.get_by_id(drawing_id)
        if drawing is None:
            return
        meta = dict(drawing.metadata_ or {})
        if meta.get("error_code") == code:
            return
        if code is None:
            meta.pop("error_code", None)
        else:
            meta["error_code"] = code
        await self.drawing_repo.update_fields(drawing_id, metadata_=meta)

    async def _set_conversion_stage(self, drawing_id: uuid.UUID, stage: str, *, begin: bool = False) -> None:
        """Record the running conversion step in ``metadata`` for the progress card."""
        drawing = await self.drawing_repo.get_by_id(drawing_id)
        if drawing is None:
            return
        meta = dict(drawing.metadata_ or {})
        meta["conversion_stage"] = stage
        meta.pop("conversion_progress", None)
        if begin:
            meta["conversion_started_at"] = datetime.now(UTC).isoformat()
            meta["conversion_timeout_s"] = _dwg_convert_timeout_s()
        await self.drawing_repo.update_fields(drawing_id, metadata_=meta)

    async def retry_conversion(self, drawing_id: uuid.UUID) -> DwgDrawing:
        """Run the conversion again from the stored file after a failed or interrupted one.

        Only a drawing that ended in ``error`` (or was left at ``processing`` or
        ``uploaded`` by a dead task) can be retried; the stored file must still
        exist. The row goes back to ``uploaded`` with the stage, progress and
        error details cleared, then the same pipeline an upload uses runs.
        """
        drawing, _version, view_status, _err = await self.get_drawing_with_view_status(drawing_id)
        if view_status not in _RETRYABLE_STATUSES:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=translate("errors.dwg_drawing_not_retryable", locale=get_locale()),
            )
        if not await asyncio.to_thread(os.path.isfile, drawing.file_path):
            raise HTTPException(
                status_code=status.HTTP_410_GONE,
                detail=translate("errors.dwg_stored_file_missing", locale=get_locale()),
            )
        meta = {k: v for k, v in (drawing.metadata_ or {}).items() if k not in _CONVERSION_META_KEYS}
        await self.drawing_repo.update_fields(
            drawing_id,
            status="uploaded",
            error_message=None,
            conversion_heartbeat_at=None,
            metadata_=meta,
        )
        await self.session.commit()
        if drawing.file_format == "dwg":
            _spawn_dwg_conversion(drawing_id, drawing.file_path)
        else:
            await self._process_drawing(drawing_id, drawing.file_path)
        await self.session.refresh(drawing)
        return drawing

    async def _set_converter_error(self, drawing_id: uuid.UUID, error: dict[str, Any] | None) -> None:
        """Keep the converter's own code and messages (never its ``detail``) for the page to show."""
        if not error:
            return
        drawing = await self.drawing_repo.get_by_id(drawing_id)
        if drawing is None:
            return
        meta = dict(drawing.metadata_ or {})
        meta["converter_error"] = {k: str(error[k])[:500] for k in ("code", "message_en", "message_ru") if error.get(k)}
        await self.drawing_repo.update_fields(drawing_id, metadata_=meta)

    async def _mark_failed(self, drawing_id: uuid.UUID, code: str, message: str) -> None:
        """Put a drawing in ``error`` with an English message and a stable code.

        ``message`` is the API-level English text; the page shows the
        translation keyed by ``code`` (``metadata.error_code``) instead.
        """
        await self.drawing_repo.update_fields(drawing_id, status="error", error_message=message[:500])
        await self._set_error_code(drawing_id, code)

    async def _handle_dwg(self, drawing_id: uuid.UUID, file_path: str) -> None:
        """Process DWG via DDC DwgExporter → Excel → parse entities.

        Pre-conversion stability guards (Indian-user ticket 2026-05-13):

        1. ``_sniff_dwg_version`` checks the 6-byte ``AC####`` magic
           prefix. Renamed PDFs/ZIPs and truncated files are rejected
           here with a clean 422 instead of being handed to the
           converter (which spends 90+ s on them and then returns a
           confusing "empty output" error).

        2. ``_dwg_version_too_old`` rejects DWGs older than the
           2010 (R18) format. DDC's DwgExporter occasionally produces silent
           empty output for R14/R15/R16/R17 files; the upgrade hint
           is a much better UX than "no entities found".
        """
        version_code, version_label = _sniff_dwg_version(file_path)
        if version_code is None:
            await self._mark_failed(
                drawing_id,
                "not_dwg",
                "This file does not look like a valid DWG. "
                "If you renamed a PDF or ZIP archive to .dwg, please "
                "upload the original CAD file instead.",
            )
            return
        if _dwg_version_too_old(version_code):
            await self._mark_failed(
                drawing_id,
                "dwg_too_old",
                f"{version_label} is older than the supported DWG "
                f"format. Re-save it in DWG 2010 (R18) format or "
                f"newer from your CAD application and upload again.",
            )
            return

        # The same file converted before: reuse that parse instead of running the
        # converter again (it dominates the wait, minutes on a small server).
        content_hash: str | None = None
        try:
            content_hash = await asyncio.to_thread(file_sha256, file_path)
            cached = await asyncio.to_thread(
                load_parse_cache, content_hash, f"{drawing_id}/entities.json", f"{drawing_id}/thumbnail.svg"
            )
        except OSError:
            cached = None
        if cached is not None:
            logger.info("DWG %s restored from the parse cache", drawing_id)
            await self._set_conversion_stage(drawing_id, "reading_entities", begin=True)
            await self.session.commit()
            await self._process_drawing(drawing_id, file_path, cached=cached)
            return

        try:
            from app.modules.boq.cad_import import find_converter

            converter = find_converter("dwg")
        except ImportError:
            converter = None

        if converter is None:
            # Actionable install path - the previous message ("Please upload
            # DXF format") hid the fact that DWG conversion is supported and
            # just needs a one-time install. Surfacing the Quantities-page
            # link + the GitHub manual fallback closes the support loop the
            # multi-user reports landed in (the Offline Ready pill on the
            # /dwg-takeoff page also offers a one-click install via the
            # same /v1/takeoff/converters/dwg/install/ endpoint).
            from app.core.converter_source import release_page_url

            await self._mark_failed(
                drawing_id,
                "converter_missing",
                (
                    "DWG conversion requires the DDC DWG converter, "
                    "which was not found on this server. Click the "
                    '"Install converter" pill at the top right of /dwg-takeoff, '
                    f"or download it manually from {release_page_url()}. "
                    "DXF files work without the converter."
                ),
            )
            return

        # The first heartbeat goes in with the transition, not on the beat
        # task's first tick. That closes the window where a conversion is
        # genuinely running but carries no heartbeat, which the orphan check
        # would otherwise have to interpret - and a NULL heartbeat means
        # "predates this feature", a different thing entirely.
        await self.drawing_repo.update_fields(
            drawing_id,
            status="processing",
            conversion_heartbeat_at=datetime.now(UTC),
        )
        await self._set_conversion_stage(drawing_id, "converting", begin=True)
        # Commit the transition before the conversion, not after it.
        #
        # Everything below can run for minutes, and until this session commits,
        # the UPDATE above holds a row lock on the drawing. Every other write to
        # the same row queues behind it: setting the scale, renaming, deleting.
        # The client gives up after 45 seconds, so a large drawing under
        # conversion presented as a dead application, with the failed upload
        # stuck on screen and no way to remove it short of a restart, which is
        # exactly what issue #409 describes.
        #
        # It also makes the status true. The point of persisting
        # uploaded -> processing -> ready is that the page polling this row can
        # see it, and an uncommitted transition is visible to nobody. The page
        # was reading "uploaded" for the whole conversion.
        await self.session.commit()

        import shutil
        import subprocess
        from pathlib import Path as _Path

        from app.modules.boq.ddc_runner import run_converter

        # DDC DWG to Excel -> DXF. The converter writes the drawing as a DXF
        # beside its entity table, and the DXF goes through exactly the path an
        # uploaded DXF takes (ezdxf parse, layers, extents, units, thumbnail),
        # so a DWG and a DXF of the same drawing end up as the same entities.
        #
        # DWG conversion can take minutes on a large drawing and longer on a busy
        # server (a 1.3 MB plan: 177 s alone, about 290 s under load).
        # Overridable via env for very large sets or slow boxes.
        convert_timeout_s = _dwg_convert_timeout_s()
        work_dir = _Path(file_path).resolve().with_name(_Path(file_path).stem + "_dwg_work")
        try:
            try:
                run = await asyncio.to_thread(
                    run_converter,
                    "dwg",
                    converter,
                    _Path(file_path),
                    work_dir,
                    timeout=convert_timeout_s,
                    dxf_only=True,
                )
            except subprocess.TimeoutExpired:
                await self._mark_failed(
                    drawing_id,
                    "convert_timeout",
                    # Name the limit and how to raise it. A large drawing from a
                    # real project can legitimately need longer than the default,
                    # and without this the message reads like a permanent verdict
                    # on the file, so people retry the same upload instead.
                    (
                        f"DWG conversion timed out after {convert_timeout_s}s. "
                        "Large drawings can need longer: raise the limit by setting "
                        "OE_CONVERT_TIMEOUT_S on the server, for example "
                        "OE_CONVERT_TIMEOUT_S=3600, and upload again."
                    ),
                )
                return
            except Exception as exc:
                logger.exception("DWG conversion error for %s: %s", drawing_id, exc)
                await self._mark_failed(drawing_id, "convert_failed", _CONVERT_FAILED_MESSAGE)
                return

            dxf_path = run.outputs.get("dxf")
            if not run.ok or dxf_path is None or not dxf_path.is_file():
                # The converter's output echoes the stored upload path, so it is
                # logged for the operator and never shown to the user.
                logger.warning(
                    "DWG converter failed for %s (exit %s, %s): %s",
                    drawing_id,
                    run.returncode,
                    run.status,
                    (run.stderr or run.stdout or "").strip()[:2000],
                )
                await self._set_converter_error(drawing_id, run.failure)
                if run.cancelled:
                    await self._mark_failed(
                        drawing_id,
                        "convert_timeout",
                        f"DWG conversion stopped at the {convert_timeout_s}s limit. Raise OE_CONVERT_TIMEOUT_S "
                        "on the server, or upload the drawing as DXF.",
                    )
                else:
                    await self._mark_failed(drawing_id, "convert_failed", _CONVERT_FAILED_MESSAGE)
                return

            # The drawing may have been deleted while this ran, and telling
            # people to delete it is exactly what the orphan message does.
            # Check before writing rather than discovering it afterwards.
            if not await self._drawing_exists(drawing_id):
                raise DrawingRemovedDuringConversion(str(drawing_id))

            logger.info("DWG converted via DDC: %s (%s)", drawing_id, run.status)
            await self._set_conversion_stage(drawing_id, "reading_entities")
            await self._process_drawing(drawing_id, str(dxf_path), content_hash=content_hash)
        finally:
            shutil.rmtree(work_dir, ignore_errors=True)

    # ── Drawing CRUD ────────────────────────────────────────────────────

    async def get_drawing(self, drawing_id: uuid.UUID) -> DwgDrawing:
        """Get drawing by ID. Raises 404 if not found."""
        item = await self.drawing_repo.get_by_id(drawing_id)
        if item is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Drawing not found",
            )
        return item

    async def _drawing_exists(self, drawing_id: uuid.UUID) -> bool:
        """True when the drawing row is still there.

        Deliberately a fresh SELECT rather than a repository read: this is
        asked from a long-running background task whose session loaded the
        drawing minutes ago, and the identity map would happily hand back the
        copy it remembers from before the user deleted it.
        """
        found = await self.session.execute(select(DwgDrawing.id).where(DwgDrawing.id == drawing_id))
        return found.scalar_one_or_none() is not None

    @staticmethod
    def conversion_age_seconds(drawing: object) -> float | None:
        """Seconds since a drawing was last touched (updated_at, else created_at).

        Feeds the legacy half of the orphan check only, for rows carrying no
        heartbeat. Anything converting today reports itself alive and is
        judged on that instead; see :func:`_is_conversion_orphaned`.
        """
        return _seconds_since(getattr(drawing, "updated_at", None)) or _seconds_since(
            getattr(drawing, "created_at", None)
        )

    @staticmethod
    def resolve_view_status(
        *,
        status_value: str | None,
        file_format: str | None,
        has_entities: bool,
        converter_present: bool | None = None,
        age_seconds: float | None = None,
        heartbeat_at: datetime | None = None,
    ) -> str:
        """Resolve a definitive viewer status for a drawing.

        DWG is an open format we open directly. The frontend asks "what
        should the viewer show right now?" and must always get a terminal
        answer so it never spins forever (the fresh-install bug: demo DWG
        rows are seeded ``status="uploaded"`` and, with no DDC DwgExporter
        on disk, nothing ever transitions them).

        Resolution:

        * If parsed entities already exist -> ``ready`` (open it FAST,
          regardless of the stored lifecycle status).
        * A genuine terminal status (``ready`` / ``empty`` / ``error``) is
          passed through untouched.
        * A ``.dxf`` row still sitting at ``uploaded`` parses out of the
          box via ezdxf, so ``processing`` is the honest "give me a moment"
          state (the inline parse normally finishes before the first poll).
        * A ``.dwg`` row at ``uploaded`` with no entities and no available
          converter is reported as ``needs_conversion`` - a clear, friendly,
          actionable state ("Convert with cad2data") instead of a perpetual
          spinner. If the converter IS present the row is genuinely mid-flight,
          so we keep ``processing``.

        ``converter_present`` lets a batch caller (the list endpoint) probe the
        converter once and pass it in, avoiding a per-row filesystem probe.
        """
        if has_entities:
            return "ready"

        normalized = (status_value or "").lower()
        # An orphaned conversion (processing/uploaded, no entities, and no
        # longer reporting itself alive) is dead - report a terminal error so
        # the viewer stops spinning forever instead of passing "processing"
        # through. Judged on the heartbeat rather than elapsed time, so a slow
        # conversion that is still working is left alone.
        if normalized in ("processing", "uploaded") and _is_conversion_orphaned(
            heartbeat_at=heartbeat_at,
            age_seconds=age_seconds,
        ):
            return "error"
        if normalized in ("ready", "empty", "error", "processing", "needs_conversion"):
            return normalized

        fmt = (file_format or "").lower().lstrip(".")
        # ``uploaded`` (or any unknown pre-terminal state) with no entities.
        if fmt == "dwg":
            present = (
                converter_present
                if converter_present is not None
                else DwgTakeoffService.get_offline_readiness().get("converter_available", False)
            )
            return "processing" if present else "needs_conversion"
        # DXF parses locally; treat the brief pre-parse window as processing.
        return "processing"

    async def get_drawing_with_view_status(
        self,
        drawing_id: uuid.UUID,
    ) -> tuple[DwgDrawing, DwgDrawingVersion | None, str, str | None]:
        """Resolve a drawing, its latest version, view status and view message.

        Single read used by the single-drawing GET so the viewer always
        receives a terminal answer (see :meth:`resolve_view_status`). The
        latest version is fetched through :meth:`get_latest_version` so the
        lazy units backfill still runs.

        The orphan verdict is derived and returned, never written. It used to
        be persisted here, and that was wrong twice over. A GET that mutates
        is a surprise in itself, and this particular mutation stamped a row
        with a verdict the request had inferred rather than observed: before
        the row lock was fixed it also queued behind the very conversion it
        was declaring dead. Deriving costs one comparison per read and leaves
        the record saying only what actually happened.
        """
        drawing = await self.get_drawing(drawing_id)
        version = await self.get_latest_version(drawing_id)
        has_entities = version is not None and (version.entity_count or 0) > 0 and version.entities_key is not None
        view_status = self.resolve_view_status(
            status_value=drawing.status,
            file_format=drawing.file_format,
            has_entities=has_entities,
            age_seconds=self.conversion_age_seconds(drawing),
            heartbeat_at=getattr(drawing, "conversion_heartbeat_at", None),
        )
        return drawing, version, view_status, self.view_error_message(drawing, view_status)

    @staticmethod
    def view_error_message(drawing: object, view_status: str) -> str | None:
        """Message to show for a derived error state, or ``None``.

        Only speaks when the verdict is inferred rather than stored: a row
        that already carries its own ``error_message`` reports that, because
        the conversion's own account of what went wrong beats ours.
        """
        if view_status != "error":
            return None
        if getattr(drawing, "error_message", None):
            return None
        if (getattr(drawing, "status", "") or "").lower() not in ("processing", "uploaded"):
            return None
        return _STALE_CONVERSION_MESSAGE

    async def list_drawings(
        self,
        project_id: uuid.UUID,
        *,
        offset: int = 0,
        limit: int = 50,
        status_filter: str | None = None,
    ) -> tuple[list[DwgDrawing], int]:
        """List drawings for a project with pagination and filters."""
        return await self.drawing_repo.list_for_project(
            project_id,
            offset=offset,
            limit=limit,
            status_filter=status_filter,
        )

    async def update_drawing_scale(
        self,
        drawing_id: uuid.UUID,
        *,
        scale_denominator: float,
        scale_mode: str,
    ) -> DwgDrawing:
        """Persist a drawing's scale denominator + mode.

        The frontend also mirrors this in localStorage for instant feedback,
        but the DB value is the source of truth across devices and users -
        so a takeoff calibrated on a desktop reads correctly when the same
        drawing is opened on a tablet.
        """
        drawing = await self.get_drawing(drawing_id)
        await self.drawing_repo.update_fields(
            drawing_id,
            scale_denominator=scale_denominator,
            scale_mode=scale_mode,
        )
        # Every drawn mark of the sheet now measures something else.
        await self._resync_positions(await self._positions_of(drawing_id))
        await self.session.refresh(drawing)
        return drawing

    async def _positions_of(self, drawing_id: uuid.UUID) -> list[str]:
        """BOQ positions that marks of the drawing are linked to."""
        stmt = select(DwgAnnotation.linked_boq_position_id).where(
            DwgAnnotation.drawing_id == drawing_id, DwgAnnotation.linked_boq_position_id.is_not(None)
        )
        return list((await self.session.execute(stmt.distinct())).scalars())

    async def delete_drawing(self, drawing_id: uuid.UUID) -> None:
        """Delete a drawing and all associated files (upload, entities, thumbnails)."""
        drawing = await self.get_drawing(drawing_id)

        # Remove the uploaded drawing file
        if drawing.file_path and os.path.exists(drawing.file_path):
            try:
                os.remove(drawing.file_path)
            except OSError:
                logger.warning("Could not delete file: %s", drawing.file_path)

        # And the converter's intermediate spreadsheet beside it. The
        # conversion clears this up itself, so reaching it here means the
        # process died mid-conversion and there is nothing left that knows the
        # file exists. Deleting the drawing is the last moment anything can
        # connect the two, and a drawing big enough to matter leaves a big one.
        if drawing.file_path:
            _remove_sidecar_xlsx(drawing.file_path)

        # Remove entities and thumbnail files for all versions
        versions = await self.version_repo.list_for_drawing(drawing_id)
        entities_dir = _get_entities_dir()
        thumb_dir = os.path.join(_dwg_data_base(), "dwg_thumbnails")
        for version in versions:
            if version.entities_key:
                ent_path = os.path.join(entities_dir, version.entities_key)
                if os.path.exists(ent_path):
                    try:
                        os.remove(ent_path)
                    except OSError:
                        logger.warning("Could not delete entities file: %s", ent_path)

        # Remove thumbnail file referenced by the drawing
        if drawing.thumbnail_key:
            thumb_path = os.path.join(thumb_dir, drawing.thumbnail_key)
            if os.path.exists(thumb_path):
                try:
                    os.remove(thumb_path)
                except OSError:
                    logger.warning("Could not delete thumbnail file: %s", thumb_path)

        positions = await self._positions_of(drawing_id)
        await self.drawing_repo.delete(drawing_id)
        await self._resync_positions(positions)
        logger.info("Drawing deleted: %s", drawing_id)

    # ── Drawing version & entities ──────────────────────────────────────

    async def get_latest_version(self, drawing_id: uuid.UUID) -> DwgDrawingVersion | None:
        """Get the latest version for a drawing.

        Performs a one-time, fail-soft units backfill on the read path:
        legacy/seeded drawings were stored with ``units == null`` (and
        sometimes ``extents == {}``) which forced a 1.0 scale factor and
        made millimetre drawings read 1000x too large (BUG-D-TKC-002c).
        When the unit is unknown we recover extents from the stored
        entities, infer the unit (a >=1000-unit drawing is almost certainly
        in mm) and persist both onto the version row so the API and BOQ
        push see real-world units thereafter.
        """
        version = await self.version_repo.get_latest_for_drawing(drawing_id)
        if version is not None:
            await self._backfill_units_if_unknown(version)
        return version

    async def _backfill_units_if_unknown(self, version: DwgDrawingVersion) -> None:
        """Lazily infer + persist units/extents when the version has none.

        Fail-soft: any error here is logged and swallowed so a read never
        breaks. Only runs when ``units`` is unknown (null/"unitless"), so a
        drawing whose unit was resolved at parse time is left untouched.
        """
        if version.units not in (None, "unitless"):
            return
        try:
            from app.modules.dwg_takeoff.ddc_dwg_parser import infer_units_from_extents

            extents = version.extents if isinstance(version.extents, dict) else {}
            # Recover a bounding box from the stored entities when the row
            # never persisted one (the flagship demo was seeded that way).
            if not extents or not all(k in extents for k in ("min_x", "min_y", "max_x", "max_y")):
                raw = await self._load_raw_entities(version)
                computed = _extents_from_raw_entities(raw)
                if computed is not None:
                    extents = computed

            inferred = infer_units_from_extents(extents)
            updates: dict[str, object] = {}
            if extents and extents != version.extents:
                updates["extents"] = extents
            if inferred is not None and inferred != version.units:
                updates["units"] = inferred
            if not updates:
                return

            # Persist with a bulk UPDATE that does NOT synchronize the session,
            # then mirror the new values onto the live object so the response
            # and the BOQ push below both see them without a re-read, which on
            # the async session would raise MissingGreenlet (BUG-D-TKC-002d).
            from sqlalchemy import update as sa_update

            await self.session.execute(
                sa_update(DwgDrawingVersion)
                .where(DwgDrawingVersion.id == version.id)
                .values(**updates)
                .execution_options(synchronize_session=False)
            )
            await self.session.flush()
            for field, value in updates.items():
                setattr(version, field, value)
            logger.info(
                "Backfilled units=%s extents on drawing version %s (was unitless)",
                version.units,
                version.id,
            )
        except Exception:  # noqa: BLE001 - backfill is advisory, never break the read
            logger.warning(
                "Units backfill failed for drawing version %s",
                version.id,
                exc_info=True,
            )

    async def _load_raw_entities(self, version: DwgDrawingVersion) -> list[dict[str, Any]]:
        """Load the stored (un-normalised) entity records for a version.

        Returns the raw ``{entity_type, geometry_data: {…}}`` list straight
        from disk (no frontend flattening) so extents can be recomputed.
        """
        if version.entities_key is None:
            return []
        # Mirror get_entities: resolve through the multi-root read fallback so a
        # blob written under a prior data-dir resolution is still found (the
        # units/extents backfill must not silently no-op on back-compat roots).
        entities_path = _dwg_existing_path("dwg_entities", version.entities_key)
        if entities_path is None:
            return []
        with open(entities_path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, list) else []

    async def load_version_entities(self, version: DwgDrawingVersion) -> list[dict[str, Any]]:
        """The stored entity records of one parsed version, as the converter wrote them.

        Public read for other modules (the revision compare diffs these entity
        by entity). A missing or unreadable blob reads as no entities.
        """
        try:
            return await self._load_raw_entities(version)
        except (OSError, ValueError):
            logger.warning("Entities unreadable for drawing version %s", version.id)
            return []

    # ── Revision compare (Item 17) ──────────────────────────────────────

    async def list_drawing_versions(self, drawing_id: uuid.UUID) -> list[DwgDrawingVersion]:
        """List all parsed versions for a drawing (newest first).

        Raises 404 if the drawing does not exist so the router can gate
        access on the resolved drawing before exposing the version list.
        """
        await self.get_drawing(drawing_id)
        return await self.version_repo.list_for_drawing(drawing_id)

    async def compare_drawing_versions(
        self,
        drawing_id: uuid.UUID,
        from_version_id: uuid.UUID,
        to_version_id: uuid.UUID,
    ) -> dict[str, Any]:
        """Compare two versions of a drawing and return the diff payload.

        Computes:

        * **Entity diff** - per-layer entity-count changes between the two
          versions' stored layer profiles (entities carry no stable
          cross-parse identity).
        * **Annotation delta** - added / removed / modified annotations
          keyed by ``drawing_version_id``, with a money cost impact for
          any linked-to-BOQ annotation whose measured value changed.

        Both versions must belong to ``drawing_id`` (404 otherwise) so a
        caller cannot diff a version that lives under a foreign drawing.
        """
        drawing = await self.get_drawing(drawing_id)

        from_version = await self.version_repo.get_by_id(from_version_id)
        to_version = await self.version_repo.get_by_id(to_version_id)
        for version in (from_version, to_version):
            if version is None or version.drawing_id != drawing_id:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Drawing version not found",
                )
        assert from_version is not None  # noqa: S101 - narrowed by the loop above
        assert to_version is not None  # noqa: S101

        entity_rows = _compute_entity_diff(from_version.layers, to_version.layers)
        annotation_rows = await self._compute_annotation_delta(
            drawing.project_id,
            from_version_id,
            to_version_id,
        )
        summary = _summarize_diff(
            entity_rows,
            annotation_rows,
            from_entity_count=from_version.entity_count,
            to_entity_count=to_version.entity_count,
        )

        return {
            "drawing_id": drawing_id,
            "from_version_id": from_version.id,
            "from_version_number": from_version.version_number,
            "to_version_id": to_version.id,
            "to_version_number": to_version.version_number,
            "entity_rows": entity_rows,
            "annotation_rows": annotation_rows,
            "summary": summary,
        }

    async def compare_drawing_pair(
        self,
        project_id: uuid.UUID,
        from_drawing_id: uuid.UUID,
        to_drawing_id: uuid.UUID,
    ) -> dict[str, Any]:
        """Compare two INDEPENDENT drawings in a project and return the diff.

        Where :meth:`compare_drawing_versions` diffs two parsed versions of
        ONE drawing, this diffs the LATEST version of two separately
        uploaded drawings - the user picks (or uploads) a second drawing as
        the comparison target. The diff core (:func:`_compute_entity_diff`
        plus :meth:`_compute_annotation_delta`) is identical; only the two
        sides are resolved from different drawings, so there is no
        same-drawing guard.

        Both drawings must belong to ``project_id`` (a missing or
        foreign-project drawing 404s the same way) so a compare never
        crosses tenants or blends two base currencies. Each drawing must
        have at least one parsed version (404 otherwise).

        Note on annotation matching: annotations are matched by
        ``metadata.compare_key``; two independently uploaded drawings rarely
        share keys, so annotation rows mostly read as added/removed and the
        per-layer entity diff is the primary signal - identical to how the
        PDF two-document compare behaves.

        Returns the same payload shape as :meth:`compare_drawing_versions`,
        additionally carrying ``from_drawing_id`` / ``to_drawing_id`` so the
        UI can label both sides. ``drawing_id`` stays populated (the
        baseline drawing) for back-compat.
        """
        from_drawing = await self.get_drawing(from_drawing_id)
        to_drawing = await self.get_drawing(to_drawing_id)
        for drawing in (from_drawing, to_drawing):
            if drawing.project_id != project_id:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Drawing not found",
                )

        from_version = await self.get_latest_version(from_drawing_id)
        to_version = await self.get_latest_version(to_drawing_id)
        for version in (from_version, to_version):
            if version is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Drawing has no parsed version to compare",
                )
        assert from_version is not None  # noqa: S101 - narrowed by the loop above
        assert to_version is not None  # noqa: S101

        entity_rows = _compute_entity_diff(from_version.layers, to_version.layers)
        annotation_rows = await self._compute_annotation_delta(
            project_id,
            from_version.id,
            to_version.id,
        )
        summary = _summarize_diff(
            entity_rows,
            annotation_rows,
            from_entity_count=from_version.entity_count,
            to_entity_count=to_version.entity_count,
        )

        return {
            "drawing_id": from_drawing_id,
            "from_drawing_id": from_drawing_id,
            "to_drawing_id": to_drawing_id,
            "from_version_id": from_version.id,
            "from_version_number": from_version.version_number,
            "to_version_id": to_version.id,
            "to_version_number": to_version.version_number,
            "entity_rows": entity_rows,
            "annotation_rows": annotation_rows,
            "summary": summary,
        }

    async def _compute_annotation_delta(
        self,
        project_id: uuid.UUID,
        from_version_id: uuid.UUID,
        to_version_id: uuid.UUID,
    ) -> list[dict[str, Any]]:
        """Diff annotations across two versions, with BOQ cost impact.

        Annotations are matched by ``metadata.compare_key`` when present
        (a stable user/import key carried across re-draws), otherwise by
        their own id within each version. Because a re-uploaded drawing
        gets fresh annotation rows, the realistic match key is the
        ``compare_key`` an importer stamps; absent that, an annotation
        present only in one version is reported as added/removed.

        For an annotation that exists in BOTH versions and is linked to a
        BOQ position, the money impact ``(new - old) * unit_rate`` is
        resolved in the project's base currency via the BOQ service.
        """
        from_annos = await self.annotation_repo.list_for_version(from_version_id)
        to_annos = await self.annotation_repo.list_for_version(to_version_id)

        def _key(ann: "DwgAnnotation") -> str:
            meta = ann.metadata_ or {}
            ck = meta.get("compare_key") if isinstance(meta, dict) else None
            return str(ck).strip() if ck else f"id:{ann.id}"

        from_by_key = {_key(a): a for a in from_annos}
        to_by_key = {_key(a): a for a in to_annos}

        # Lazy per-position currency/rate cache so we never re-resolve the
        # same BOQ position (and its project FX) twice within one compare.
        rate_cache: dict[str, tuple[str | None, str | None]] = {}

        async def _rate_and_currency(position_id: str | None) -> tuple[str | None, str | None]:
            if not position_id:
                return None, None
            if position_id in rate_cache:
                return rate_cache[position_id]
            result = await self._resolve_position_rate(position_id, project_id)
            rate_cache[position_id] = result
            return result

        rows: list[dict[str, Any]] = []

        for key in sorted(set(from_by_key) | set(to_by_key)):
            old_ann = from_by_key.get(key)
            new_ann = to_by_key.get(key)

            if old_ann is not None and new_ann is None:
                rows.append(
                    {
                        "change_type": "removed",
                        "annotation_id": str(old_ann.id),
                        "annotation_type": old_ann.annotation_type,
                        "label": _annotation_label(old_ann),
                        "layer_name": old_ann.layer_name,
                        "old_measurement": _to_float(old_ann.measurement_value),
                        "new_measurement": None,
                        "measurement_unit": old_ann.measurement_unit,
                        "linked_boq_position_id": old_ann.linked_boq_position_id,
                        "cost_impact": None,
                        "cost_currency": None,
                    }
                )
                continue

            if old_ann is None and new_ann is not None:
                rows.append(
                    {
                        "change_type": "added",
                        "annotation_id": str(new_ann.id),
                        "annotation_type": new_ann.annotation_type,
                        "label": _annotation_label(new_ann),
                        "layer_name": new_ann.layer_name,
                        "old_measurement": None,
                        "new_measurement": _to_float(new_ann.measurement_value),
                        "measurement_unit": new_ann.measurement_unit,
                        "linked_boq_position_id": new_ann.linked_boq_position_id,
                        "cost_impact": None,
                        "cost_currency": None,
                    }
                )
                continue

            # Present in both - detect a measurement change and price it.
            assert old_ann is not None and new_ann is not None  # noqa: S101
            old_val = _to_float(old_ann.measurement_value)
            new_val = _to_float(new_ann.measurement_value)
            changed = old_val != new_val
            position_id = new_ann.linked_boq_position_id or old_ann.linked_boq_position_id
            cost_impact: str | None = None
            cost_currency: str | None = None
            if changed and position_id:
                rate, cost_currency = await _rate_and_currency(position_id)
                cost_impact = _calculate_cost_impact(
                    old_value=old_val,
                    new_value=new_val,
                    unit_rate=rate,
                )
            rows.append(
                {
                    "change_type": "modified" if changed else "unchanged",
                    "annotation_id": str(new_ann.id),
                    "annotation_type": new_ann.annotation_type,
                    "label": _annotation_label(new_ann),
                    "layer_name": new_ann.layer_name,
                    "old_measurement": old_val,
                    "new_measurement": new_val,
                    "measurement_unit": new_ann.measurement_unit or old_ann.measurement_unit,
                    "linked_boq_position_id": position_id,
                    "cost_impact": cost_impact,
                    "cost_currency": cost_currency if cost_impact is not None else None,
                }
            )

        return rows

    async def _resolve_position_rate(
        self,
        position_id: str,
        project_id: uuid.UUID,
    ) -> tuple[str | None, str | None]:
        """Resolve ``(unit_rate, base_currency)`` for a BOQ position.

        The position must belong to ``project_id`` (cross-tenant safety:
        a foreign-project position is treated as "no rate" so a compare
        never prices an annotation against another tenant's estimate).
        Best-effort: any lookup failure returns ``(None, None)`` so the
        compare degrades to "no cost shown" rather than a 500.
        """
        try:
            position_uuid = uuid.UUID(str(position_id))
        except (ValueError, TypeError, AttributeError):
            return None, None

        try:
            from app.modules.boq.service import BOQService

            boq_service = BOQService(self.session)
            position = await boq_service.position_repo.get_by_id(position_uuid)
            if position is None:
                return None, None
            boq = await boq_service.get_boq(position.boq_id)
            if str(boq.project_id) != str(project_id):
                # Cross-tenant link - never price against it.
                return None, None
            base_currency = await boq_service._resolve_project_currency(position.boq_id)  # noqa: SLF001
            return str(position.unit_rate), (base_currency or None)
        except HTTPException:
            return None, None
        except Exception:  # noqa: BLE001 - pricing is advisory, never break the compare
            logger.debug("Cost-impact rate lookup failed for position %s", position_id, exc_info=True)
            return None, None

    async def create_variation_from_versions(
        self,
        drawing_id: uuid.UUID,
        from_version_id: uuid.UUID,
        to_version_id: uuid.UUID,
        *,
        title: str | None = None,
        user_id: str | None = None,
    ) -> dict[str, Any]:
        """Turn a drawing revision delta into a draft VariationRequest.

        The deterministic :meth:`compare_drawing_versions` is the single
        source of truth - this method does NOT recompute the diff, it
        calls compare and shapes its summary into a controlled-change
        record. A *draft* VariationRequest is created (never submitted or
        approved): AI/automation proposes the change, a human confirms it
        in the variations workflow.

        The variation is classified ``scope_change`` and carries the net
        cost impact from the compare in the project's base currency.
        Provenance (the drawing id, the version pair, the changed linked
        annotation ids, the raw net impact) is stamped into
        ``metadata.source = "dwg_revision_compare"`` so the handoff is
        traceable and idempotent-friendly (the version pair is unique).

        Returns ``{variation_request_id, code, estimated_cost_impact,
        currency}``.
        """
        diff = await self.compare_drawing_versions(drawing_id, from_version_id, to_version_id)
        drawing = await self.get_drawing(drawing_id)

        summary = diff.get("summary") or {}
        entity_tally = summary.get("entities") or {}
        annotation_tally = summary.get("annotations") or {}
        net_impact_raw = summary.get("net_cost_impact")
        currency = summary.get("cost_currency") or ""

        changed_annotation_ids = [
            row["annotation_id"] for row in diff.get("annotation_rows", []) if row.get("change_type") == "modified"
        ]

        try:
            estimated_cost_impact = Decimal(str(net_impact_raw)) if net_impact_raw not in (None, "") else Decimal("0")
        except (InvalidOperation, ValueError, TypeError):
            estimated_cost_impact = Decimal("0")

        from_v = diff.get("from_version_number")
        to_v = diff.get("to_version_number")
        resolved_title = title or f"Drawing revision {drawing.name} v{from_v}->v{to_v}"
        description = _build_revision_narrative(
            entity_tally=entity_tally,
            annotation_tally=annotation_tally,
            changed_linked_count=len(
                [
                    row
                    for row in diff.get("annotation_rows", [])
                    if row.get("change_type") == "modified" and row.get("linked_boq_position_id")
                ]
            ),
        )

        # Lazy import (mirrors the BOQService import at _resolve_position_rate)
        # so the dwg_takeoff module load never depends on the variations
        # module being importable at import time.
        from app.modules.variations.schemas import VariationRequestCreate
        from app.modules.variations.service import VariationsService

        vr_create = VariationRequestCreate(
            project_id=drawing.project_id,
            title=resolved_title[:500],
            description=description[:20000],
            classification="scope_change",
            estimated_cost_impact=estimated_cost_impact,
            estimated_schedule_days=0,
            currency=currency[:10],
            status="draft",
            metadata={
                "source": "dwg_revision_compare",
                "drawing_id": str(drawing_id),
                "from_version_id": str(from_version_id),
                "to_version_id": str(to_version_id),
                "changed_annotation_ids": changed_annotation_ids,
                "net_cost_impact": str(estimated_cost_impact),
            },
        )
        variations_service = VariationsService(self.session)
        vr = await variations_service.create_request(vr_create, user_id=user_id)

        return {
            "variation_request_id": vr.id,
            "code": vr.code,
            "estimated_cost_impact": str(estimated_cost_impact),
            "currency": currency,
        }

    async def create_variation_from_drawing_pair(
        self,
        project_id: uuid.UUID,
        from_drawing_id: uuid.UUID,
        to_drawing_id: uuid.UUID,
        *,
        title: str | None = None,
        user_id: str | None = None,
    ) -> dict[str, Any]:
        """Turn a drawing-vs-drawing delta into a draft VariationRequest.

        Mirrors :meth:`create_variation_from_versions` for the drawing-pair
        path: the deterministic :meth:`compare_drawing_pair` is the single
        source of truth (the diff is not recomputed here), and a *draft*
        VariationRequest is created (never submitted) so a human confirms it
        in the variations workflow. The variation is classified
        ``scope_change`` and carries the net cost impact in the project's
        base currency.

        Provenance is stamped into
        ``metadata.source = "dwg_drawing_pair_compare"`` with both drawing
        ids and the changed linked-annotation ids so the handoff is
        traceable.

        Returns ``{variation_request_id, code, estimated_cost_impact,
        currency}``.
        """
        diff = await self.compare_drawing_pair(project_id, from_drawing_id, to_drawing_id)
        from_drawing = await self.get_drawing(from_drawing_id)
        to_drawing = await self.get_drawing(to_drawing_id)

        summary = diff.get("summary") or {}
        entity_tally = summary.get("entities") or {}
        annotation_tally = summary.get("annotations") or {}
        net_impact_raw = summary.get("net_cost_impact")
        currency = summary.get("cost_currency") or ""

        changed_annotation_ids = [
            row["annotation_id"] for row in diff.get("annotation_rows", []) if row.get("change_type") == "modified"
        ]

        try:
            estimated_cost_impact = Decimal(str(net_impact_raw)) if net_impact_raw not in (None, "") else Decimal("0")
        except (InvalidOperation, ValueError, TypeError):
            estimated_cost_impact = Decimal("0")

        resolved_title = title or f"Drawing compare {from_drawing.name} -> {to_drawing.name}"
        description = _build_revision_narrative(
            entity_tally=entity_tally,
            annotation_tally=annotation_tally,
            changed_linked_count=len(
                [
                    row
                    for row in diff.get("annotation_rows", [])
                    if row.get("change_type") == "modified" and row.get("linked_boq_position_id")
                ]
            ),
        )

        # Lazy import (mirrors create_variation_from_versions) so the
        # dwg_takeoff module load never depends on the variations module
        # being importable at import time.
        from app.modules.variations.schemas import VariationRequestCreate
        from app.modules.variations.service import VariationsService

        vr_create = VariationRequestCreate(
            project_id=project_id,
            title=resolved_title[:500],
            description=description[:20000],
            classification="scope_change",
            estimated_cost_impact=estimated_cost_impact,
            estimated_schedule_days=0,
            currency=currency[:10],
            status="draft",
            metadata={
                "source": "dwg_drawing_pair_compare",
                "from_drawing_id": str(from_drawing_id),
                "to_drawing_id": str(to_drawing_id),
                "changed_annotation_ids": changed_annotation_ids,
                "net_cost_impact": str(estimated_cost_impact),
            },
        )
        variations_service = VariationsService(self.session)
        vr = await variations_service.create_request(vr_create, user_id=user_id)

        return {
            "variation_request_id": vr.id,
            "code": vr.code,
            "estimated_cost_impact": str(estimated_cost_impact),
            "currency": currency,
        }

    async def get_entities(
        self,
        drawing_id: uuid.UUID,
        *,
        visible_layers: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        """Load parsed entities from storage, optionally filtered by visible layers."""
        version = await self.version_repo.get_latest_for_drawing(drawing_id)
        if version is None or version.entities_key is None:
            return []

        entities_path = _dwg_existing_path("dwg_entities", version.entities_key)
        if entities_path is None:
            return []

        try:
            with open(entities_path, encoding="utf-8") as f:
                entities = json.load(f)
        except FileNotFoundError:
            logger.warning("Entities file missing for drawing %s: %s", drawing_id, entities_path)
            return []
        except json.JSONDecodeError as exc:
            logger.error(
                "Corrupt entities JSON for drawing %s: %s",
                drawing_id,
                exc,
            )
            return []
        except Exception:
            logger.exception("Failed to load entities for drawing %s", drawing_id)
            return []

        entities = visible_entities(entities, visible_layers)

        # Normalize entity format for frontend consumption:
        # Backend stores {entity_type, geometry_data: {…}} but frontend
        # expects flat {type, id, start, end, vertices, …} structure.
        return [_normalize_entity(e, i) for i, e in enumerate(entities)]

    async def get_thumbnail_svg(self, drawing_id: uuid.UUID) -> str | None:
        """Load SVG thumbnail content for a drawing."""
        drawing = await self.get_drawing(drawing_id)
        if not drawing.thumbnail_key:
            return None

        thumb_path = _dwg_existing_path("dwg_thumbnails", drawing.thumbnail_key)
        if thumb_path is None:
            return None

        try:
            with open(thumb_path, encoding="utf-8") as f:
                return f.read()
        except Exception:
            logger.exception("Failed to load thumbnail for drawing %s", drawing_id)
            return None

    async def update_layer_visibility(
        self,
        drawing_id: uuid.UUID,
        layer_updates: dict[str, bool],
    ) -> DwgDrawingVersion | None:
        """Toggle layer visibility in the latest drawing version."""
        version = await self.version_repo.get_latest_for_drawing(drawing_id)
        if version is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="No drawing version found",
            )

        # Normalize layers to list format (legacy data may be stored as dict)
        raw = version.layers
        if isinstance(raw, dict):
            layers_list = list(raw.values()) if raw else []
        else:
            layers_list = list(raw) if raw else []

        for layer_info in layers_list:
            name = layer_info.get("name", "")
            if name in layer_updates:
                layer_info["visible"] = layer_updates[name]

        await self.version_repo.update_fields(version.id, layers=layers_list)
        await self.session.refresh(version)
        return version

    # ── Annotation CRUD ─────────────────────────────────────────────────

    async def create_annotation(
        self,
        data: DwgAnnotationCreate,
        user_id: str,
    ) -> DwgAnnotation:
        """Create a new annotation on a drawing."""
        # Verify drawing exists
        await self.get_drawing(data.drawing_id)
        if data.linked_boq_position_id:
            await self._assert_position_in_project(data.linked_boq_position_id, data.project_id)

        item = DwgAnnotation(
            project_id=data.project_id,
            drawing_id=data.drawing_id,
            drawing_version_id=data.drawing_version_id,
            annotation_type=data.annotation_type,
            geometry=data.geometry,
            text=data.text,
            color=data.color,
            line_width=data.line_width,
            thickness=data.thickness,
            layer_name=data.layer_name,
            measurement_value=data.measurement_value,
            measurement_unit=data.measurement_unit,
            scale_override=data.scale_override,
            linked_boq_position_id=data.linked_boq_position_id,
            linked_task_id=data.linked_task_id,
            linked_punch_item_id=data.linked_punch_item_id,
            created_by=user_id,
            metadata_=data.metadata,
        )
        if data.linked_boq_position_id:
            await self._plan_push(data.linked_boq_position_id, item)
        item = await self.annotation_repo.create(item)
        if data.linked_boq_position_id:
            await self._resync_positions([data.linked_boq_position_id], only_followed=True)
            await self.session.refresh(item)
        logger.info(
            "Annotation created: %s type=%s drawing=%s",
            item.id,
            data.annotation_type,
            data.drawing_id,
        )
        return item

    async def get_annotation(self, annotation_id: uuid.UUID) -> DwgAnnotation:
        """Get annotation by ID. Raises 404 if not found."""
        item = await self.annotation_repo.get_by_id(annotation_id)
        if item is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Annotation not found",
            )
        return item

    async def list_annotations(
        self,
        drawing_id: uuid.UUID,
        *,
        offset: int = 0,
        limit: int = 200,
        annotation_type: str | None = None,
    ) -> tuple[list[DwgAnnotation], int]:
        """List annotations for a drawing with pagination and filters."""
        return await self.annotation_repo.list_for_drawing(
            drawing_id,
            offset=offset,
            limit=limit,
            annotation_type=annotation_type,
        )

    async def update_annotation(
        self,
        annotation_id: uuid.UUID,
        data: DwgAnnotationUpdate,
    ) -> DwgAnnotation:
        """Update annotation fields."""
        item = await self.get_annotation(annotation_id)

        fields = data.model_dump(exclude_unset=True)
        if "metadata" in fields:
            fields["metadata_"] = fields.pop("metadata")

        if not fields:
            return item
        if fields.get("linked_boq_position_id"):
            await self._assert_position_in_project(fields["linked_boq_position_id"], item.project_id)
            if str(fields["linked_boq_position_id"]) != str(item.linked_boq_position_id or ""):
                # A new link follows the unit rule, judged on the annotation as this patch leaves it.
                read = (
                    "id",
                    "project_id",
                    "drawing_id",
                    "annotation_type",
                    "measurement_value",
                    "measurement_unit",
                    "scale_override",
                )
                patched = SimpleNamespace(**{name: fields.get(name, getattr(item, name)) for name in read})
                await self._plan_push(fields["linked_boq_position_id"], patched)

        previous_link = item.linked_boq_position_id
        await self.annotation_repo.update_fields(annotation_id, **fields)
        await self.session.refresh(item)
        link = item.linked_boq_position_id
        if link != previous_link:
            await self._resync_positions([previous_link])
            await self._resync_positions([link], only_followed=True)
        elif fields.keys() & {"annotation_type", "measurement_value", "measurement_unit", "scale_override"}:
            await self._resync_positions([link])
        await self.session.refresh(item)

        logger.info("Annotation updated: %s (fields=%s)", annotation_id, list(fields.keys()))
        return item

    async def delete_annotation(self, annotation_id: uuid.UUID) -> None:
        """Delete an annotation."""
        linked = (await self.get_annotation(annotation_id)).linked_boq_position_id  # Raises 404 if not found
        await self.annotation_repo.delete(annotation_id)
        await self._resync_positions([linked])
        logger.info("Annotation deleted: %s", annotation_id)

    async def link_annotation_to_boq(
        self,
        annotation_id: uuid.UUID,
        position_id: str,
        *,
        push_quantity: bool = False,
    ) -> DwgAnnotation:
        """Link an annotation to a BOQ position.

        Estimation-cluster wave (2026-05-28) - opt-in ``push_quantity``.
        When true, the sum of everything linked to the target BOQ position, this
        annotation included, is written to its ``quantity`` in the position's unit
        and the position total is recomputed; units that measure different things
        raise 422 and nothing is linked. An annotation with no usable value is a no-op.
        """
        item = await self.get_annotation(annotation_id)

        # Cross-tenant safety: the target BOQ position must live in the SAME
        # project as the annotation. ``position_id`` arrives from the request
        # body and the router only authorises the annotation's own project, so
        # without this gate a caller could link to - and, with push_quantity,
        # overwrite the quantity of - a foreign tenant's BOQ position.
        boq = await self._assert_position_in_project(position_id, item.project_id)
        if push_quantity:
            # A locked bill refuses every position write (BOQService._ensure_not_locked),
            # and the push rewrites the quantity and total. Refuse before the link is
            # written so a refused push leaves nothing half-done; a plain link is
            # bookkeeping and stays allowed on a locked bill.
            from app.modules.boq.service import BOQService

            await BOQService(self.session)._ensure_boq_writable(boq.id)  # noqa: SLF001 - the BOQ lock guard
        # A quantity the position cannot hold is refused before the link exists, pushed or not.
        await self._plan_push(position_id, item, total=push_quantity)

        previous_link = item.linked_boq_position_id
        await self.annotation_repo.update_fields(annotation_id, linked_boq_position_id=position_id)
        if previous_link and str(previous_link) != str(position_id):
            await self._resync_positions([previous_link])
        await self.session.refresh(item)

        logger.info("Annotation %s linked to BOQ position %s", annotation_id, position_id)

        before = await self._position_quantity(position_id)
        if push_quantity:
            await self._push_quantity_to_position(position_id, item)
        # The figure later syncs compare against to tell a hand edit apart.
        await self._record_baseline(position_id, item, before)
        # The BOQ write expires ``item``; the router serializes it synchronously.
        await self.session.refresh(item)
        return item

    async def _position_quantity(self, position_id: str) -> str:
        from app.modules.boq.models import Position

        position = await self.session.get(Position, uuid.UUID(str(position_id)))
        return "0" if position is None else str(position.quantity)

    async def _record_baseline(self, position_id: str, source_row: Any, before: str, **extra: str) -> None:
        await MeasurementLinkService(self.session).record_link(
            uuid.UUID(str(position_id)), source_row, old_quantity=before, **extra
        )

    async def _resync_positions(self, position_ids: list[str | None], *, only_followed: bool = False) -> None:
        """Bring positions back to the sum of the marks and measurements still linked to them."""
        await MeasurementLinkService(self.session).resync(position_ids, only_followed=only_followed)

    async def _assert_position_in_project(
        self,
        position_id: str,
        project_id: uuid.UUID,
    ) -> Any:
        """Raise 404 unless ``position_id`` belongs to a BOQ in ``project_id``.

        Mirrors the read-side guard in :meth:`_resolve_position_rate`: a
        foreign-project (or missing) position is reported as "not found" so the
        endpoint never confirms the existence of, links to, or writes into
        another tenant's BOQ position.

        Returns:
            The position's BOQ, so the caller can check the bill's lock.
        """
        try:
            position_uuid = uuid.UUID(str(position_id))
        except (ValueError, TypeError, AttributeError) as exc:
            raise HTTPException(status_code=404, detail="BOQ position not found") from exc

        from app.modules.boq.service import BOQService

        boq_service = BOQService(self.session)
        position = await boq_service.position_repo.get_by_id(position_uuid)
        if position is None:
            raise HTTPException(status_code=404, detail="BOQ position not found")
        try:
            boq = await boq_service.get_boq(position.boq_id)
        except HTTPException as exc:
            raise HTTPException(status_code=404, detail="BOQ position not found") from exc
        if boq is None or str(boq.project_id) != str(project_id):
            raise HTTPException(status_code=404, detail="BOQ position not found")
        return boq

    async def _real_measure(self, annotation: Any, scales: dict[Any, tuple[Any, ...]] | None = None) -> float | None:
        """The annotation's value in metres or square metres.

        A drawn mark stores raw drawing units and the viewer applies the scale when it shows them,
        so a pushed quantity needs the same scale. A ``text_pin`` backs an entity link and already
        carries the converted value. ``scales`` keeps what was read per drawing between calls.
        """
        from app.modules.dwg_takeoff.units import max_span_of, metres_per_raw

        value = _to_float(annotation.measurement_value)
        power = _MEASURE_POWER.get((annotation.annotation_type or "").strip().lower(), 0)
        if value is None or not power:
            return value
        scales = {} if scales is None else scales
        if annotation.drawing_id not in scales:
            drawing = await self.get_drawing(annotation.drawing_id)
            version = await self.version_repo.get_latest_for_drawing(drawing.id)
            units = version.units if version is not None else None
            span = None
            if (units or "").strip().lower() in ("", "unitless") and version is not None:
                span = max_span_of(await self.get_entities(drawing.id))
            scales[annotation.drawing_id] = (drawing.scale_denominator, units, span)
        denominator, units, span = scales[annotation.drawing_id]
        return value * metres_per_raw(annotation.scale_override or denominator, units, span) ** power

    async def _as_mark(self, annotation: Any, scales: dict[Any, tuple[Any, ...]] | None = None) -> DrawingMark:
        """The annotation as a shape of the shared sum, in metres, square metres or its own unit."""
        kind = (annotation.annotation_type or "").strip().lower()
        value = await self._real_measure(annotation, scales)
        # ``_real_measure`` turned a drawn mark into metres; the unit it was labelled with no longer applies.
        unit = {1: "m", 2: "m2"}.get(_MEASURE_POWER.get(kind, 0)) or annotation.measurement_unit
        return DrawingMark(
            id=annotation.id,
            project_id=annotation.project_id,
            value=None if value is None or value < 0 else Decimal(str(value)),
            unit=unit or TYPE_UNIT.get(kind, ""),
        )

    async def linked_marks(self, position_ids: list[str]) -> dict[str, list[DrawingMark]]:
        """The marks of every drawing that feed each position, keyed by position id.

        A pin or an arrow without a value is a note, not a measurement, and is left
        out; a drawn length, area or count without one stays in and blocks the sum.
        """
        out: dict[str, list[DrawingMark]] = {}
        scales: dict[Any, tuple[Any, ...]] = {}
        for start in range(0, len(position_ids), 500):
            stmt = (
                select(DwgAnnotation)
                .where(DwgAnnotation.linked_boq_position_id.in_(position_ids[start : start + 500]))
                .order_by(DwgAnnotation.created_at, DwgAnnotation.id)
            )
            for row in (await self.session.execute(stmt)).scalars():
                kind = (row.annotation_type or "").strip().lower()
                if row.measurement_value is None and kind != "count" and kind not in _MEASURE_POWER:
                    continue
                mark = await self._as_mark(row, scales)
                out.setdefault(str(row.linked_boq_position_id), []).append(mark)
        return out

    async def _push_quantity_to_position(self, position_id: str, annotation: DwgAnnotation) -> None:
        """Write the sum of everything linked to a BOQ position, this annotation included.

        An annotation with no number is a no-op: an existing quantity is never
        zeroed. A quantity the position cannot hold raises 422.
        """
        plan = await self._plan_push(position_id, annotation, total=True)
        if plan is None:
            return

        position, linked = plan
        await write_linked_quantity(self.session, position, linked)
        logger.info("push_quantity: BOQ position %s quantity set to %s", position_id, linked.quantity)

    async def _plan_push(
        self, position_id: str, annotation: Any, *, total: bool = False
    ) -> tuple[Any, LinkedQuantity] | None:
        """The position and the annotation's quantity in its unit, or ``None`` when there is nothing to push.

        With ``total`` the quantity is the sum of every mark and measurement linked to the position.
        """
        from app.modules.boq.service import BOQService

        mark = await self._as_mark(annotation)
        if mark.value is None:
            logger.info(
                "push_quantity: annotation %s has no usable value - leaving BOQ position %s untouched",
                annotation.id,
                position_id,
            )
            return None
        position = await BOQService(self.session).position_repo.get_by_id(uuid.UUID(str(position_id)))
        if position is None:
            logger.warning("push_quantity: BOQ position %s not found - skipping", position_id)
            return None
        own = await plan_linked_quantity(self.session, position, mark.value, mark.unit)
        if not total:
            return position, own
        return position, await MeasurementLinkService(self.session).plan_total(position, mark, own)

    async def link_group_to_boq(self, group_id: uuid.UUID, data: GroupBoqLinkRequest) -> DwgEntityGroup:
        """Write a group's summed quantity into a BOQ position and note the position on the group."""
        from app.modules.boq.service import BOQService

        group = await self.get_entity_group(group_id)
        drawing = await self.get_drawing(group.drawing_id)
        boq = await self._assert_position_in_project(data.position_id, drawing.project_id)
        boq_service = BOQService(self.session)
        await boq_service._ensure_boq_writable(boq.id)  # noqa: SLF001 - the BOQ lock guard
        position = await boq_service.position_repo.get_by_id(uuid.UUID(data.position_id))
        linked = await plan_linked_quantity(self.session, position, data.quantity, data.unit)
        before = str(position.quantity)
        await write_linked_quantity(self.session, position, linked)
        await self._record_baseline(data.position_id, group, before, source=SOURCE_GROUP)
        await self.session.refresh(group)
        group.metadata_ = {**(group.metadata_ or {}), "linked_boq_position_id": data.position_id}
        await self.session.flush()
        await self.session.refresh(group)
        logger.info("Entity group %s linked to BOQ position %s (%s)", group_id, data.position_id, linked.quantity)
        return group

    # ── Pins (task/punchlist) ───────────────────────────────────────────

    async def get_pins(self, drawing_id: uuid.UUID) -> list[DwgAnnotation]:
        """Get annotations linked to tasks or punchlist items for a drawing."""
        return await self.annotation_repo.list_pins_for_drawing(drawing_id)

    # ── Entity Groups (RFC 11) ──────────────────────────────────────────

    async def create_entity_group(
        self,
        data: DwgEntityGroupCreate,
        user_id: str,
    ) -> DwgEntityGroup:
        """Create a saved group of DWG entity ids on a drawing."""
        drawing = await self.get_drawing(data.drawing_id)
        linked = (data.metadata or {}).get("linked_boq_position_id")
        if linked:
            await self._assert_position_in_project(str(linked), drawing.project_id)

        item = DwgEntityGroup(
            drawing_id=data.drawing_id,
            name=data.name,
            entity_ids=list(data.entity_ids),
            metadata_=data.metadata,
            created_by=user_id,
        )
        item = await self.group_repo.create(item)
        logger.info(
            "Entity group created: %s drawing=%s n=%d",
            item.id,
            data.drawing_id,
            len(data.entity_ids),
        )
        return item

    async def get_entity_group(self, group_id: uuid.UUID) -> DwgEntityGroup:
        """Get entity group by ID. Raises 404 if not found."""
        item = await self.group_repo.get_by_id(group_id)
        if item is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Entity group not found",
            )
        return item

    async def list_entity_groups(
        self,
        drawing_id: uuid.UUID,
        *,
        offset: int = 0,
        limit: int = 200,
    ) -> tuple[list[DwgEntityGroup], int]:
        """List saved entity groups for a drawing."""
        return await self.group_repo.list_for_drawing(
            drawing_id,
            offset=offset,
            limit=limit,
        )

    async def delete_entity_group(self, group_id: uuid.UUID) -> None:
        """Delete an entity group."""
        await self.get_entity_group(group_id)
        await self.group_repo.delete(group_id)
        logger.info("Entity group deleted: %s", group_id)

    # ── Offline readiness (R3 #9) ───────────────────────────────────────

    @staticmethod
    def get_offline_readiness() -> dict[str, Any]:
        """Probe local DWG converter availability.

        The parser itself (ezdxf + ddc_dwg_parser) is fully local, so the
        only thing that could push the user online is the ``DwgExporter``
        binary needed for the ``.dwg`` path. DXF files already work without
        it. Returns a dict matching :class:`DwgOfflineReadinessResponse`.
        """
        try:
            from app.modules.boq.cad_import import find_converter

            converter = find_converter("dwg")
        except ImportError:
            converter = None

        if converter is None:
            return {
                "ready": False,
                "converter_available": False,
                "version": None,
                "message": ("Install dwg2data to enable offline DWG conversion. DXF files already work without it."),
            }

        version: str | None = None
        try:
            version = converter.name
        except Exception:  # noqa: BLE001 - defensive: filesystem quirks
            version = None

        return {
            "ready": True,
            "converter_available": True,
            "version": version,
            "message": "DWG conversion runs locally on this machine.",
        }


async def _run_dwg_conversion_in_background(
    drawing_id: uuid.UUID,
    file_path: str,
) -> None:
    """Detached DDC conversion task with its own DB session.

    Decouples the slow / occasionally-hanging DDC DwgExporter
    subprocess from the HTTP upload request. The request returns
    immediately with status=uploaded and the conversion progresses
    in the background, persisting status transitions (uploaded →
    processing → ready/error) on a fresh AsyncSession.

    Without this isolation, a single DDC crash or timeout pinned a
    uvicorn worker for up to 120 s and the next 5+ DWG uploads
    queued behind it eventually 500-d on the client side. The
    upload row is committed before this task is spawned so the
    fresh session here can find the row.
    """
    beat = asyncio.create_task(_beat_while_converting(drawing_id))
    async with async_session_factory() as session:
        try:
            svc = DwgTakeoffService(session)
            await svc._handle_dwg(drawing_id, file_path)
            await session.commit()
        except DrawingRemovedDuringConversion:
            # Not a failure. The user deleted the drawing while it was
            # converting, which they are entitled to do, and the work simply
            # has nowhere to land. Rolled back and reported as what it is:
            # calling this a conversion failure sends the next person reading
            # the log after a bug that never happened.
            await session.rollback()
            logger.info(
                "Drawing %s was deleted while converting; discarding the result",
                drawing_id,
            )
        except Exception:
            await session.rollback()
            logger.exception(
                "Background DDC conversion failed for drawing %s",
                drawing_id,
            )
            # The failure may have broken this session (a dropped connection), and
            # a row left in "processing" is later reported as a server restart.
            await _record_failure_on_fresh_session(drawing_id)
        finally:
            beat.cancel()
            with suppress(asyncio.CancelledError):
                await beat
            # Cleared here rather than inside the conversion because this is
            # the only place every ending meets. ``_handle_dwg`` leaves by one
            # of five returns, a raise, or success, and a removal written at
            # each of those is a removal that will be missed the next time one
            # is added. Deriving the path from ``file_path`` costs the caller
            # nothing: it is the same input the conversion derived it from.
            await asyncio.to_thread(_remove_sidecar_xlsx, file_path)
