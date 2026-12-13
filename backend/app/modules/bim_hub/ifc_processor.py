# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""IFC/RVT file processor - uses DDC cad2data when available, text parser as fallback.

Processing pipeline:
1. Try DDC cad2data (external tool) → full DataFrame + COLLADA geometry
2. Fallback: text-based IFC STEP parser → extracts entities, properties, quantities
3. Generates simplified COLLADA boxes for 3D preview

For full geometry: install DDC cad2data or use Advanced Mode to upload CSV + DAE.

Identity mapping (DDC RvtExporter):
    The DDC COLLADA pass emits numeric ``<node id="N">`` values where ``N`` is
    the RVT ElementId (``Element.Id.IntegerValue``). The DDC Excel pass emits
    the same ElementId in its first column (header ``ID``). We use that ID as
    the element's ``mesh_ref`` so the 3D viewer can pair each BIM element row
    with its DAE node for filtering and isolation.
"""

import hashlib
import json
import logging
import re
import xml.etree.ElementTree as ET  # noqa: S405 - tree building + types; all parsing goes through defusedxml
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Any, NamedTuple

import defusedxml.ElementTree as safe_ET

_COLLADA_NS = "http://www.collada.org/2005/11/COLLADASchema"

logger = logging.getLogger(__name__)

# IFC entity types we care about - includes IFC2x3, IFC4, and IFC4x3 civil types
_ELEMENT_TYPES = {
    # ── Structural / architectural (IFC2x3+) ──
    "IFCWALL",
    "IFCWALLSTANDARDCASE",
    "IFCWALLELEMENTEDCASE",
    "IFCSLAB",
    "IFCSLABSTANDARDCASE",
    "IFCSLABELEMENTEDCASE",
    "IFCCOLUMN",
    "IFCCOLUMNSTANDARDCASE",
    "IFCBEAM",
    "IFCBEAMSTANDARDCASE",
    "IFCDOOR",
    "IFCDOORSTANDARDCASE",
    "IFCWINDOW",
    "IFCWINDOWSTANDARDCASE",
    "IFCROOF",
    "IFCSTAIR",
    "IFCSTAIRFLIGHT",
    "IFCRAMP",
    "IFCRAMPFLIGHT",
    "IFCRAILING",
    "IFCCURTAINWALL",
    "IFCPLATE",
    "IFCMEMBER",
    "IFCFOOTING",
    "IFCPILE",
    "IFCCHIMNEY",
    "IFCSHADINGDEVICE",
    "IFCBUILDINGELEMENT",
    "IFCBUILDINGELEMENTPROXY",
    # Sub-assemblies / accessories that authoring tools export as standalone
    # products (steel connections, anchors, sub-parts of a host element).
    # Without these a steel-detailing or precast IFC could parse to zero
    # elements in the text fallback even though it is full of real geometry.
    "IFCBUILDINGELEMENTPART",
    "IFCELEMENTASSEMBLY",
    "IFCDISCRETEACCESSORY",
    "IFCFASTENER",
    "IFCMECHANICALFASTENER",
    "IFCREINFORCINGBAR",
    "IFCREINFORCINGMESH",
    # ── MEP ──
    "IFCFLOWSEGMENT",
    "IFCFLOWTERMINAL",
    "IFCFLOWFITTING",
    # Domain-specific MEP product families. A mechanical / electrical /
    # plumbing model frequently carries ONLY these (valves, pumps, boilers,
    # luminaires, sanitary fixtures) and no IFCFLOWSEGMENT at all, so they
    # must classify as elements or the model imports as "zero elements".
    "IFCFLOWCONTROLLER",
    "IFCFLOWMOVINGDEVICE",
    "IFCFLOWSTORAGEDEVICE",
    "IFCFLOWTREATMENTDEVICE",
    "IFCENERGYCONVERSIONDEVICE",
    "IFCDISTRIBUTIONELEMENT",
    "IFCDISTRIBUTIONFLOWELEMENT",
    "IFCDISTRIBUTIONCONTROLELEMENT",
    "IFCLIGHTFIXTURE",
    "IFCSANITARYTERMINAL",
    "IFCSPACEHEATER",
    "IFCSTACKTERMINAL",
    "IFCWASTETERMINAL",
    "IFCAIRTERMINAL",
    "IFCCABLECARRIERSEGMENT",
    "IFCCABLECARRIERFITTING",
    "IFCCABLESEGMENT",
    "IFCCABLEFITTING",
    "IFCJUNCTIONBOX",
    "IFCFURNISHINGELEMENT",
    "IFCFURNITURE",
    "IFCSYSTEMFURNITUREELEMENT",
    "IFCCOVERING",
    "IFCSPACE",
    # ── Civil infrastructure (IFC4x3 + common proxies) ──
    "IFCALIGNMENT",
    "IFCALIGNMENTHORIZONTAL",
    "IFCALIGNMENTVERTICAL",
    "IFCALIGNMENTSEGMENT",
    "IFCALIGNMENTCANT",
    "IFCBRIDGE",
    "IFCBRIDGEPART",
    "IFCROAD",
    "IFCROADPART",
    "IFCRAILWAY",
    "IFCRAILWAYPART",
    "IFCFACILITY",
    "IFCFACILITYPART",
    "IFCPAVEMENT",
    "IFCKERB",
    "IFCCOURSE",
    "IFCEARTHWORKSFILL",
    "IFCEARTHWORKSCUT",
    "IFCEARTHWORKSELEMENT",
    "IFCREINFORCEDSOIL",
    "IFCGEOTECHNICELEMENT",
    "IFCGEOTECHNICSTRATUM",
    "IFCDEEPFOUNDATION",
    "IFCCAISSONFOOTING",
    "IFCBEARING",
    "IFCTENDON",
    "IFCTENDONANCHOR",
    "IFCTENDONCONDUIT",
    "IFCSURFACEFEATURE",
    "IFCVOIDINGELEMENT",
    # ── Generic / catch-all ──
    "IFCCIVILELEMENT",
    "IFCGEOGRAPHICELEMENT",
    "IFCTRANSPORTELEMENT",
    "IFCVIRTUALELEMENT",
    "IFCEXTERNALSPATIALELEMENT",
}

# Spatial structure types used as "storey" equivalents (IFC4x3 uses
# IfcFacilityPart for road stations, bridge spans, etc.)
_STOREY_TYPES = {"IFCBUILDINGSTOREY", "IFCFACILITYPART", "IFCBRIDGEPART", "IFCROADPART", "IFCRAILWAYPART"}

# Regex for IFC STEP line: #123= IFCWALL('guid', #owner, 'name', ...)
_LINE_RE = re.compile(r"^#(\d+)\s*=\s*(\w+)\s*\((.*)\)\s*;", re.DOTALL)
_STRING_RE = re.compile(r"'([^']*)'")

# Placeholder used to escape doubled apostrophes (''-style ISO-10303 escape)
# while parsing, then restored after _STRING_RE.findall. Without this an
# entity such as IFCWALL('22…','#5','O''Brien Tower','…') would have its
# GUID truncated to "O" because the first '' would terminate the second
# string. See audit C1 - affects every RVT export where someone typed an
# apostrophe in a name field. The placeholder is chosen so it can never
# legally appear inside a STEP P21 string (no \x00 in STEP serialisation).
_STEP_DOUBLE_QUOTE_PLACEHOLDER = "\x00DDC_STEP_DQ\x00"


def _decode_step_string(s: str) -> str:
    """Decode STEP-21 escape sequences inside a quoted string.

    Handles:
      * ``\\X\\NN``        → Latin-1 byte (one hex pair, ISO-10303-21)
      * ``\\X2\\NNNN\\X0\\`` → UTF-16BE codepoint block
      * ``\\S\\X``         → Latin-1 with high bit set (legacy)
      * ``''``             → single apostrophe (replaces our placeholder)
    Anything we cannot decode falls through unchanged. Non-ASCII text in
    BIM authoring tool exports survives intact instead of being kept
    as raw ``\\X2\\…`` escape sequences in BIMElement.name (audit C4).
    """
    if not s:
        return s
    # Restore doubled-apostrophes first so the rest of the decode sees
    # them as the user intended (single ' inside the string body).
    s = s.replace(_STEP_DOUBLE_QUOTE_PLACEHOLDER, "'")
    if "\\" not in s:
        return s

    # \X2\…\X0\ - UTF-16BE block (greedy until terminator)
    def _x2(match: "re.Match[str]") -> str:
        hexstr = match.group(1)
        try:
            return bytes.fromhex(hexstr).decode("utf-16-be", errors="replace")
        except ValueError:
            return match.group(0)

    s = re.sub(r"\\X2\\([0-9A-Fa-f]+)\\X0\\", _x2, s)

    # \X\NN - Latin-1 (single byte)
    def _x1(match: "re.Match[str]") -> str:
        try:
            return bytes.fromhex(match.group(1)).decode("latin-1", errors="replace")
        except ValueError:
            return match.group(0)

    s = re.sub(r"\\X\\([0-9A-Fa-f]{2})", _x1, s)

    # \S\X - Latin-1 high-bit (ASCII char + 0x80)
    def _ss(match: "re.Match[str]") -> str:
        ch = match.group(1)
        return chr(ord(ch) | 0x80) if len(ch) == 1 else match.group(0)

    s = re.sub(r"\\S\\(.)", _ss, s)
    return s


# ── Last-conversion failure context ───────────────────────────────────────
#
# The DDC subprocess can fail for many reasons (Wine crash, RVT version too
# new, license probe failed). When that happens, ``_try_cad2data`` returns
# None - and historically the caller had no way to know WHY. The router
# then shipped a generic "Converter Required" message that didn't help the
# user diagnose anything.
#
# We now stash the failure's structured context so the router can pick it up
# and surface it to the frontend (in ``model.error_message`` and
# ``model.metadata_``).
#
# The record belongs to one conversion, not to the process. Uploads are not
# serialised: the router runs ``process_ifc_file`` through
# ``asyncio.to_thread``, so two users' files convert on the same thread pool
# at the same time. A single module-level record would let one upload's
# stderr tail - which carries the other user's file path and file name - be
# reported on someone else's model.
#
# So the caller opens a scope around its own conversion and the record lives
# in that scope. ``asyncio.to_thread`` copies the caller's context into the
# worker thread, so the thread reads the same dict *object* that was bound
# out here and writes into it. Propagation is one way: a value the thread
# bound would not travel back out. What comes back is the mutation of a
# shared object, which is why the record is a dict that gets updated in
# place rather than a value that gets rebound.
_ddc_failure: ContextVar[dict[str, Any] | None] = ContextVar("oe_bim_ddc_failure", default=None)


@contextmanager
def ddc_failure_scope() -> Iterator[dict[str, Any]]:
    """Bind a fresh failure record to this context for one conversion.

    Open it around the conversion you want the diagnostics from, and read
    the yielded dict (or :func:`last_ddc_failure` from inside the scope)
    afterwards::

        with ddc_failure_scope() as failure:
            result = await asyncio.to_thread(process_ifc_file, path, out)
        # `failure` now holds this conversion's context and nobody else's.

    Nested scopes shadow: the innermost one collects the record, and the
    outer one is restored untouched on exit.
    """
    record: dict[str, Any] = {}
    token = _ddc_failure.set(record)
    try:
        yield record
    finally:
        _ddc_failure.reset(token)


def last_ddc_failure() -> dict[str, Any]:
    """Return this conversion's DDC failure context, if any.

    Keys are best-effort and may be missing:
      * ``reason`` - short tag: ``timeout`` / ``nonzero_exit`` / ``empty_output``
      * ``exit_code`` - int from the subprocess (may be missing on timeout)
      * ``stderr`` - last ~2 KB of stderr from the converter (decoded utf-8)
      * ``rvt_info`` - dict from ``read_rvt_revit_version`` (RVT only)
      * ``converter_info`` - dict from ``detect_converter_version``
      * ``extension`` - the file ext that failed (``rvt`` / ``ifc`` / …)

    Returns an empty dict when this conversion has not failed, and when it
    is called outside a :func:`ddc_failure_scope` - there is deliberately no
    process-wide fallback to read.
    """
    record = _ddc_failure.get()
    return dict(record) if record else {}


_OUTDATED_CLI_STDERR_MARKERS = (
    "arguments were not expected",
    "unexpected argument",
    "unknown argument",
    "unknown option",
    "unrecognized argument",
    "unrecognised argument",
)


def _infer_failure_cause(*, reason: str, exit_code: int | None, stderr_text: str) -> str:
    """Map raw subprocess output to a stable ``cause`` enum for the UI.

    The frontend dispatches on this string - keep the values stable.
    Currently supported:
      * ``converter_outdated`` - the converter rejected an argument with an
        explicit unknown/unexpected-argument message in stderr.  Triggers the
        Reinstall CTA.
      * ``timeout`` - converter hung.
      * ``empty_output`` - converter ran, produced no rows.
      * the ``cause`` of a known Windows exit status (``runtime_missing``,
        ``native_crash``, ``blocked_instruction`` ...), see
        ``app.core.windows_exit_status``.
      * ``unknown`` - anything else; UI shows the generic guidance + Retry.
    """
    lower = stderr_text.lower()
    if any(m in lower for m in _OUTDATED_CLI_STDERR_MARKERS):
        return "converter_outdated"
    if reason == "timeout":
        return "timeout"
    from app.core.windows_exit_status import describe_exit_code

    status = describe_exit_code(exit_code)
    if status is not None:
        return status.cause
    if reason == "empty_output":
        return "empty_output"
    # A bare exit code (even 15) with no unknown-argument stderr marker is NOT
    # proof the converter is outdated: a current v18 binary exits 15 when it is
    # handed an arg shape it doesn't understand (e.g. a mis-probed legacy
    # invocation), and unrelated runtime faults exit non-zero too. Only the
    # explicit markers above drive the Reinstall CTA, so a healthy converter is
    # never falsely reported as out of date - the user gets generic, retryable
    # guidance instead.
    logger.debug(
        "DDC failure not classified as outdated (exit_code=%s, reason=%s); generic guidance",
        exit_code,
        reason,
    )
    return "unknown"


def _record_ddc_failure(
    extension: str,
    reason: str,
    *,
    exit_code: int | None = None,
    stderr: bytes | str = b"",
    ifc_path: Path | None = None,
    cause: str | None = None,
) -> None:
    """Fill this conversion's failure record with everything the router
    needs to render an actionable error message.

    ``cause`` may be passed explicitly to skip the heuristic - used by
    the ``_run_ddc`` retry path which already knows the failure was a
    CLI mismatch.  When omitted, ``_infer_failure_cause`` looks at the
    exit code and stderr substrings to pick a value.

    With no :func:`ddc_failure_scope` open the context is logged and
    dropped: there is nowhere to put it that another conversion could not
    read. Callers that want the diagnostics open a scope.
    """
    try:
        from app.modules.boq.cad_import import (
            detect_converter_version as _detect,
        )
        from app.modules.boq.cad_import import (
            read_rvt_revit_version as _read_rvt,
        )

        rvt_info: dict[str, str | None] = {}
        if extension == "rvt" and ifc_path is not None and ifc_path.exists():
            rvt_info = _read_rvt(ifc_path)
        conv_info = _detect(extension)
    except Exception:  # noqa: BLE001 - diagnostics must never raise
        rvt_info = {}
        conv_info = {}

    stderr_text = stderr.decode("utf-8", errors="replace") if isinstance(stderr, (bytes, bytearray)) else str(stderr)
    # Keep the tail (where the actual error usually lives, not the boot
    # noise) up to 2 KB.
    stderr_tail = stderr_text[-2048:].strip()

    resolved_cause = cause or _infer_failure_cause(reason=reason, exit_code=exit_code, stderr_text=stderr_tail)

    record = _ddc_failure.get()
    if record is None:
        logger.debug("DDC failure recorded outside a failure scope for ext=%s; diagnostics stay in the log", extension)
    else:
        record.clear()
        record.update(
            extension=extension,
            reason=reason,
            cause=resolved_cause,
            exit_code=exit_code,
            stderr=stderr_tail,
            rvt_info=rvt_info,
            converter_info=conv_info,
        )
    logger.warning(
        "DDC failure recorded: ext=%s reason=%s cause=%s rc=%s rvt=%s converter=%s",
        extension,
        reason,
        resolved_cause,
        exit_code,
        rvt_info.get("app_name") or rvt_info.get("format"),
        conv_info.get("version"),
    )


def _detect_converter_version_safe(extension: str) -> dict[str, str | None]:
    """Best-effort wrapper around ``detect_converter_version``.

    Used by the ``_try_cad2data`` success path to attach a DDC version stamp
    to the BIM result. Re-exports the same dict shape as the underlying
    helper: ``{"version": str | None, "source": str | None,
    "binary_path": str | None}``. Never raises - diagnostics must not block
    a successful import.
    """
    try:
        from app.modules.boq.cad_import import detect_converter_version

        return detect_converter_version(extension)
    except Exception:  # noqa: BLE001
        return {"version": None, "source": None, "binary_path": None}


def _converter_saw_no_meshes(run: Any) -> bool:
    """True when the RVT converter read the file fine and it simply holds no 3D elements.

    ``summary.json`` counts the elements it inspected and the ones with a mesh;
    a model of only views, legends and definitions has the first and not the
    second. That is a property of the file, not a converter failure.
    """
    try:
        summary = json.loads((run.folder / "summary.json").read_text(encoding="utf-8"))
        totals = summary.get("totals") or {}
        return bool(totals.get("active_elements")) and not totals.get("mesh_elements")
    except (OSError, ValueError, AttributeError, TypeError):
        return False


def _try_cad2data(ifc_path: Path, output_dir: Path, *, conversion_depth: str = "standard") -> dict[str, Any] | None:
    """Try to convert CAD files using DDC converters.

    Pipeline (tried in order):
    1. DDC Community Converter (RvtExporter.exe / IfcExporter.exe) → Excel → elements
    2. cad2data binary on PATH → CSV + DAE
    """
    ext = ifc_path.suffix.lower().lstrip(".")

    # --- Method 1: DDC converter (release 2026.10; same pipeline as Data Explorer) ---
    #
    # One converter run per file. What it writes depends on the format (see
    # ``app.modules.boq.ddc_runner``): RVT gives a GLB mesh plus a stored-object
    # graph, IFC gives semantic tables plus a GLB mesh, DWG gives an entity table
    # and a DXF. The IFC and RVT output is flattened into the one-row-per-element
    # workbook that ``parse_cad_excel`` and ``_excel_elements_to_bim_result`` read,
    # so everything downstream of the converter is unchanged.
    try:
        from app.modules.boq import ddc_runner
        from app.modules.boq.cad_import import (
            _CONVERTER_FORMAT_ALIASES,
            ConverterUnavailableError,
            ensure_converter,
            parse_cad_excel,
        )

        # Resolve the converter, auto-downloading it on first use when it is
        # missing. ``ensure_converter`` is concurrency-safe (per-format install
        # lock) and idempotent - a present binary is returned with no network
        # IO. On an unsupported platform / failed download it raises
        # ``ConverterUnavailableError``; we treat that exactly like the
        # historical "converter not found" case (fall through to the
        # cad2data-on-PATH method, then the text-IFC fallback) so ingest
        # degrades gracefully instead of crashing.
        try:
            converter = ensure_converter(ext)
        except ConverterUnavailableError as exc:
            logger.info("DDC converter for .%s unavailable: %s", ext, exc)
            converter = None
        if converter:
            import subprocess

            fmt = _CONVERTER_FORMAT_ALIASES.get(ext, ext)
            logger.info("Using DDC converter: %s (%s)", converter, ddc_runner.tool_label(fmt))
            output_dir.mkdir(parents=True, exist_ok=True)

            try:
                run = ddc_runner.run_converter(fmt, converter, ifc_path, output_dir)
            except subprocess.TimeoutExpired:
                logger.error("DDC conversion timed out for %s", ifc_path.name)
                _record_ddc_failure(ext, "timeout", ifc_path=ifc_path)
                return None

            if not run.ok:
                logger.warning(
                    "DDC conversion exit %d (status %s): %s",
                    run.returncode,
                    run.status,
                    (run.stderr or run.stdout)[:300],
                )
                _record_ddc_failure(
                    ext,
                    "nonzero_exit" if run.returncode else "no_output_file",
                    exit_code=run.returncode,
                    stderr=run.stderr or run.stdout,
                    ifc_path=ifc_path,
                )
                return None

            if fmt == "dwg":
                excel_path = run.outputs["xlsx"]
            else:
                excel_path = ddc_runner.write_flat_workbook(run, output_dir / (ifc_path.stem + ".xlsx"))

            raw_elements = parse_cad_excel(excel_path)
            if not raw_elements:
                logger.warning("DDC conversion produced an empty table")
                _record_ddc_failure(
                    ext,
                    "no_model_elements" if _converter_saw_no_meshes(run) else "empty_output",
                    exit_code=run.returncode,
                    stderr=run.stderr,
                    ifc_path=ifc_path,
                )
                return None
            logger.info("DDC converter extracted %d raw rows from %s", len(raw_elements), ifc_path.name)

            real_glb_path: Path | None = None
            if fmt in ("rvt", "ifc") and "glb" in run.outputs:
                glb = run.outputs["glb"]
                try:
                    ddc_runner.normalize_glb_node_names(glb)
                    if fmt == "ifc":
                        ddc_runner.orient_glb_for_viewer(glb)
                except Exception as exc:  # noqa: BLE001 - the mesh is still usable by id
                    logger.warning("Could not normalise GLB node names: %s", exc)
                ok, reason = _validate_geometry_file(glb)
                if ok:
                    real_glb_path = glb
                else:
                    logger.warning("DDC GLB failed validation (%s): %s", glb.name, reason)

            result_excel = _excel_elements_to_bim_result(
                raw_elements,
                output_dir,
                real_glb_path=real_glb_path,
                # The DWG converter writes entities, not building geometry. IFC
                # uses the converter's GLB; a converter build without it keeps
                # the box placeholders (flagged as such).
                geometry_supported=fmt != "dwg",
                ifc_source=ifc_path if fmt == "ifc" else None,
            )
            # Surface the converter version so the frontend can render a
            # "Processed with DDC v{X}" badge on the model card. Detection is
            # best-effort and never raises.
            try:
                conv_info = _detect_converter_version_safe(ext)
                if conv_info.get("version"):
                    result_excel["converter_version"] = conv_info["version"]
                if conv_info.get("source"):
                    result_excel["converter_source"] = conv_info["source"]
            except Exception:  # noqa: BLE001 - diagnostics must never block import
                pass
            # The converters are previews and say so in their own reports;
            # carry that status so the UI can tell the user.
            if run.status:
                result_excel["converter_status"] = run.status
            # Placeholder boxes after a converter run mean "this converter writes no
            # geometry" (IFC), not "no converter": the router must not say the latter.
            result_excel["converter_used"] = True
            return result_excel
    except ImportError:
        logger.debug("cad_import module not available")
    except Exception as e:
        logger.warning("DDC Community Converter error: %s", e, exc_info=True)

    # --- Method 2: cad2data binary on PATH ---
    import csv
    import shutil

    cad2data_bin = shutil.which("cad2data")
    if not cad2data_bin:
        return None

    logger.info("Using DDC cad2data for conversion: %s", cad2data_bin)
    try:
        import subprocess

        result = subprocess.run(
            [cad2data_bin, str(ifc_path), "--output-dir", str(output_dir), "--format", "csv,dae"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=300,
        )
        if result.returncode != 0:
            logger.warning("cad2data failed: %s", result.stderr[:500])
            return None

        csv_path = output_dir / "elements.csv"
        dae_path = output_dir / "geometry.dae"
        if not csv_path.exists():
            for p in output_dir.glob("*.csv"):
                csv_path = p
                break

        elements: list[dict[str, Any]] = []
        csv_raw_rows: list[dict[str, Any]] = []
        storeys_set: set[str] = set()
        disciplines_set: set[str] = set()

        if csv_path.exists():
            with open(csv_path, encoding="utf-8") as f:
                reader = csv.DictReader(f)
                for row in reader:
                    csv_raw_rows.append(dict(row))
                    storey = row.get("storey", row.get("level", ""))
                    discipline = row.get("discipline", _classify_discipline(row.get("type", "")))
                    if storey:
                        storeys_set.add(storey)
                    disciplines_set.add(discipline)

                    quantities: dict[str, float] = {}
                    for qkey in ("area", "volume", "length", "width", "height"):
                        if qkey in row and row[qkey]:
                            try:
                                quantities[qkey.title()] = float(row[qkey])
                            except ValueError:
                                pass

                    elements.append(
                        {
                            "stable_id": row.get("global_id", row.get("id", str(len(elements)))),
                            "element_type": row.get("type", "Unknown"),
                            "name": row.get("name", ""),
                            "storey": storey or None,
                            "discipline": discipline,
                            "properties": {
                                k: v
                                for k, v in row.items()
                                if k not in ("global_id", "id", "type", "name", "storey", "discipline")
                            },
                            "quantities": quantities,
                            "geometry_hash": hashlib.md5(str(row).encode()).hexdigest()[:16],
                            "bounding_box": None,
                        }
                    )

        has_geometry = dae_path.exists()
        # Validate the DAE file BEFORE the expensive trimesh GLB conversion.
        # If the converter (DDC cad2data or our text-IFC fallback) produced a
        # malformed COLLADA, both the GLB conversion AND the frontend
        # ColladaLoader/GLTFLoader will explode with the unhelpful
        # ``getAttribute`` JS error. Detect that here, drop the path, and
        # downgrade ``geometry_type`` to ``placeholder`` so the viewer falls
        # back to the bbox-only render instead of crashing.
        if has_geometry:
            ok, reason = _validate_geometry_file(dae_path)
            if not ok:
                logger.warning(
                    "Produced DAE failed validation (%s): %s - dropping geometry path",
                    dae_path.name,
                    reason,
                )
                has_geometry = False

        # DAE → GLB post-processing
        glb_path: Path | None = None
        if has_geometry:
            glb_path = _convert_dae_to_glb(dae_path, output_dir)
            # Sanity-check the converter's output. trimesh occasionally
            # writes a header-only GLB on degenerate inputs; serving it
            # to the frontend would only confuse the loader.
            if glb_path is not None:
                ok, reason = _validate_geometry_file(glb_path)
                if not ok:
                    logger.warning(
                        "Produced GLB failed validation (%s): %s - dropping GLB path",
                        glb_path.name,
                        reason,
                    )
                    glb_path = None

        result_cad2data: dict[str, Any] = {
            "elements": elements,
            "storeys": sorted(storeys_set),
            "disciplines": sorted(disciplines_set),
            "element_count": len(elements),
            "has_geometry": has_geometry,
            "geometry_path": str(dae_path) if has_geometry else None,
            "glb_path": str(glb_path) if glb_path else None,
            "bounding_box": None,
            "geometry_type": "real" if has_geometry else "placeholder",
            "geometry_quality": "real" if has_geometry else "placeholder",
            "raw_elements": csv_raw_rows,
        }
        # Same converter-version stamp the DDC RvtExporter / IfcExporter
        # success path applies - keeps the frontend badge consistent
        # regardless of which DDC method handled the file.
        try:
            conv_info = _detect_converter_version_safe(ext)
            if conv_info.get("version"):
                result_cad2data["converter_version"] = conv_info["version"]
            if conv_info.get("source"):
                result_cad2data["converter_source"] = conv_info["source"]
        except Exception:  # noqa: BLE001
            pass
        return result_cad2data
    except Exception as e:
        logger.warning("cad2data error: %s", e)
        return None


# Header aliases (already lower-cased) that can carry the element classification
# in a DDC export, tried in priority order.  The RvtExporter uses
# ``Category``; the DDC IfcExporter and some converter builds expose the IFC
# class under ``IFC Class`` / ``IfcType`` / ``Type`` / ``Class`` / ``Object
# Type`` instead.  Keep this in sync with the dataframe-upload path's
# element_type/_category alias groups in router._BIM_COLUMN_ALIASES so both
# ingest routes classify IFC rows the same way.  Without this, IFC exports that
# do not happen to emit a ``Category`` column lost every row and produced the
# silent "0 elements from a full model" failure.
_CATEGORY_COLUMN_ALIASES: tuple[str, ...] = (
    "category",
    "ifc_class",
    "ifcclass",
    "ifc class",
    "class",
    "ifc_type",
    "ifctype",
    "ifc type",
    "object_type",
    "objecttype",
    "object type",
    "type",
    "entity",
    "entity_type",
    "entitytype",
)


#: Quantity-set property names (lowercase, no spaces) to the quantity they fill,
#: in order of preference: a net figure beats a gross one.
_QTO_PREFERENCE: dict[str, tuple[str, ...]] = {
    "Area": ("netsidearea", "netarea", "netfloorarea", "grosssidearea", "grossarea", "grossfloorarea", "area"),
    "Volume": ("netvolume", "grossvolume", "volume"),
    "Length": ("length",),
    "Width": ("width",),
    "Height": ("height",),
    "Depth": ("depth",),
    "Perimeter": ("perimeter", "grossperimeter"),
    "Weight": ("netweight", "grossweight", "weight"),
}


def _quantity_set_rank(set_name: str, ifc_class: str) -> int:
    """Lower is better: the element's own ``Qto_<Class>BaseQuantities``, any base set, the rest."""
    lowered = set_name.lower()
    own = ifc_class.lower().removeprefix("ifc").removesuffix("standardcase")
    if own and lowered == f"qto_{own}basequantities":
        return 0
    # IFC2x3 exporters name the base set plainly "BaseQuantities".
    if lowered == "basequantities" or (lowered.startswith("qto_") and lowered.endswith("basequantities")):
        return 1
    return 2


def _merge_quantity_sets(sets: list[tuple[str, dict[str, float]]], ifc_class: str) -> dict[str, float]:
    """Bare names from the element's canonical set; every set also under ``<set>.<name>``.

    Several IfcElementQuantity sets on one element (a wall with a lintel's beam
    set, a base set beside a custom one) share names like Length. Merging them
    flat let whichever came last win, so the canonical set fills the bare names
    first and others only fill gaps. Set-qualified keys appear only when there
    is more than one set, so single-set elements keep their shape.
    """
    ordered = sorted(enumerate(sets), key=lambda item: (_quantity_set_rank(item[1][0], ifc_class), item[0]))
    out: dict[str, float] = {}
    for _, (_, values) in ordered:
        for name, value in values.items():
            out.setdefault(name, value)
    if len({name for name, _ in sets}) > 1:
        for set_name, values in sets:
            for name, value in values.items():
                out.setdefault(f"{set_name}.{name}", value)
    return out


def _ifc_quantity_set_values(lc_row: dict[str, Any], ifc_class: str = "") -> dict[str, float]:
    """Quantities from ``[Qto_*BaseQuantities] <name>`` columns of a flattened IFC row.

    IFC4 files name their base quantity sets ``Qto_WallBaseQuantities``,
    ``Qto_SlabBaseQuantities`` and so on; the values are already SI (the
    converter normalises them). Tessellation quantities the RVT converter adds
    to its own IFC export count as well. ``ifc_class`` (e.g. ``IfcWall``)
    picks which set supplies the bare names; see :func:`_merge_quantity_sets`.
    """
    found_by_set: dict[str, dict[str, float]] = {}
    for key, val in lc_row.items():
        if not key.startswith("[") or "] " not in key:
            continue
        set_name, prop = key[1:].split("] ", 1)
        if not (set_name.startswith("qto_") or "quantities" in set_name):
            continue
        try:
            fval = float(val)
        except (TypeError, ValueError):
            continue
        if fval and fval == fval:
            found_by_set.setdefault(set_name, {}).setdefault(prop.replace(" ", "").replace("_", ""), fval)

    def normalise(found: dict[str, float]) -> dict[str, float]:
        out: dict[str, float] = {}
        for dest, names in _QTO_PREFERENCE.items():
            for name in names:
                if name in found:
                    out[dest] = found[name]
                    break
        if "Area" not in out and "surfacearea" in found:
            out["Surface Area"] = found["surfacearea"]
        return out

    sets = [(set_name, normalise(found)) for set_name, found in found_by_set.items()]
    return _merge_quantity_sets([(n, v) for n, v in sets if v], ifc_class)


#: Linear quantity columns of a converter row; areas and volumes are not touched
#: except for drawings, whose areas are in the drawing's square length unit.
_CONVERTER_LINEAR_KEYS = frozenset(
    {"Length", "Width", "Height", "Thickness", "Perimeter", "Cut Length", "Unconnected Height"}
)
_CONVERTER_AREA_KEYS = frozenset({"Area", "Gross Area", "Floor Area", "Surface Area"})
_UNIT_COLUMNS = ("length unit", "lengthunit", "length units", "units", "unit")
_UNIT_TO_M = {"mm": 0.001, "millimetre": 0.001, "millimeter": 0.001, "cm": 0.01, "m": 1.0, "metre": 1.0, "meter": 1.0}


def converter_length_unit(lc_row: dict[str, Any], *, revit: bool) -> str | None:
    """Length unit of a converter row's linear quantities, or ``None`` when unknown.

    A Revit export is millimetres whatever Revit's internal feet (sample outputs: wall
    4981.25, door 2620). IFC and DWG exports keep the source file's own unit, so a unit
    column is the only evidence; without one the unit is not guessed.
    """
    if revit:
        return "mm"
    for col in _UNIT_COLUMNS:
        raw = str(lc_row.get(col) or "").strip().lower()
        if raw in _UNIT_TO_M:
            return raw
    return None


def normalise_converter_quantities(
    quantities: dict[str, float], *, length_unit: str | None = "mm", drawing: bool = False
) -> dict[str, float]:
    """Return ``quantities`` with linear values in metres (drawing areas in m2).

    ``length_unit`` None or unknown leaves every value untouched.
    """
    factor = _UNIT_TO_M.get(length_unit or "")
    if factor is None or factor == 1.0:
        return dict(quantities)
    out: dict[str, float] = {}
    for key, value in quantities.items():
        if key in _CONVERTER_LINEAR_KEYS:
            value *= factor
        elif drawing and key in _CONVERTER_AREA_KEYS:
            value *= factor * factor
        out[key] = value
    return out


def _excel_elements_to_bim_result(
    raw_elements: list[dict[str, Any]],
    output_dir: Path,
    *,
    real_dae_path: Path | None = None,
    real_glb_path: Path | None = None,
    geometry_supported: bool = True,
    ifc_source: Path | None = None,
) -> dict[str, Any]:
    """Convert parsed Excel elements (from DDC converter) into BIM result format.

    DDC RvtExporter produces Excel rows with RVT-specific columns:
    - ``category`` like "OST_Walls", "OST_Doors", "OST_PipeFitting"
    - ``name``, ``type name``, ``family name``
    - ``uniqueid`` (RVT GUID)
    - ``level`` for storey, ``length``/``area``/``volume`` for quantities
    - Many BuiltIn parameters like ``width``, ``height``, ``thickness``, etc.

    We filter out non-element rows (sun studies, materials, viewports, etc.)
    and map the meaningful RVT categories into our generic element model.

    If ``real_dae_path`` is provided (a COLLADA file from a converter), we use
    that geometry instead of the placeholder box-grid generated from element
    bounding boxes. ``real_glb_path`` is the same for a converter that writes a
    GLB directly (the 2026.10 RVT converter): the file is used as it is, with no
    COLLADA step.

    ``geometry_supported`` distinguishes "the geometry pass ran but produced
    nothing usable" from "this converter can't do geometry at all". When it
    is ``False`` (e.g. the DwgExporter, which is XLSX/JSON/CSV-only) we do NOT
    synthesise placeholder boxes and report ``geometry_quality="data_only"``
    rather than ``"placeholder"`` - the elements are the genuine, complete
    output for that format, so the UI must not nudge the user to install /
    retry a converter that is already working as designed.
    """
    # Skip these categories - they're not building elements.
    # Expanded set covers views, sheets, materials, annotations, tags,
    # dimensions, analytical model, model groups, revisions, schedules,
    # legends, and other non-physical RVT categories.
    SKIP_CATEGORIES: set[str | None] = {
        None,
        "",
        # Views, sheets, materials, settings
        "ost_materials",
        "ost_sunstudy",
        "ost_views",
        "ost_viewports",
        "ost_grids",
        "ost_levels",
        "ost_sheets",
        "ost_titleblocks",
        "ost_phases",
        "ost_previewlegendcomponents",
        "ost_designoptions",
        "ost_paramelemelectricalloadclassification",
        "ost_hvac_load_space_types",
        "ost_hvac_load_building_types",
        "ost_filldrawcolor",
        "ost_filllinepattern",
        # Annotations, tags, dimensions
        "ost_dimensions",
        "ost_textnotes",
        "ost_genericannotation",
        "ost_doortags",
        "ost_windowtags",
        "ost_roomtags",
        "ost_walltags",
        "ost_areatags",
        "ost_keynotetags",
        "ost_materialtags",
        "ost_areaschemelines",
        "ost_sketchlines",
        "ost_weakdims",
        "ost_detailcomponents",
        "ost_colorfilllegends",
        "ost_colorfillschema",
        "ost_spotdimensions",
        "ost_spotcoordinates",
        "ost_spotslopes",
        "ost_spotelevsymbols",
        "ost_callouts",
        "ost_callouthead",
        "ost_calloutheads",
        "ost_elevationmarks",
        "ost_sectionmarks",
        "ost_sectionbox",
        "ost_scopeboxes",
        "ost_referencepoints",
        "ost_referenceplane",
        "ost_referenceline",
        "ost_gridheads",
        "ost_levelheads",
        "ost_matchline",
        "ost_viewportlabel",
        # Detail & drafting
        "ost_detailitems",
        "ost_lines",
        "ost_clines",
        "ost_rasterimages",
        "ost_schedulegraphics",
        "ost_tilepatterns",
        "ost_divisionrules",
        # Revision clouds & tags
        "ost_revisionclouds",
        "ost_revisioncloudtags",
        "ost_revisions",
        "ost_revisionnumberingsequences",
        # Analytical / structural analysis
        "ost_analyticalnodes",
        "ost_analyticalmember",
        "ost_analyticalsurface",
        "ost_analyticalfloor",
        "ost_analyticalwall",
        "ost_analyticalpipeconnections",
        "ost_linksanalytical",
        "ost_loadcases",
        "ost_constraints",
        # Model groups, design options, arrays
        "ost_iosmodelgroups",
        "ost_iosdetailgroups",
        "ost_editcuts",
        "ost_iossketchgrid",
        "ost_iosgeolocations",
        "ost_iosgeosite",
        "ost_iosarrays",
        # Schedules, legends
        "ost_schedules",
        "ost_legendcomponents",
        # Profile / reference / misc
        "ost_profilefamilies",
        "ost_profileplane",
        "ost_referenceviewersymbol",
        "ost_multireferenceannotations",
        "ost_sectionheads",
        # Project / system info (not physical)
        "ost_projectinformation",
        "ost_projectbasepoint",
        "ost_sharedbasepoint",
        "ost_coordinatesystem",
        "ost_eaconstructions",
        "ost_covertype",
        # Topography / site context (huge meshes that obscure the building)
        "ost_topography",
        "ost_toposurface",
        "ost_topo",
        "ost_site",
        "ost_sitepad",
        "ost_siteregion",
        "ost_buildingpad",
        "ost_pad",
        "ost_entourage",
        "ost_planting",
        # IFC spatial/project types (from DDC IfcExporter - not physical elements)
        "ifcproject",
        "ifcsite",
        "ifcbuilding",
        "ifcbuildingstorey",
        "ifcownerhistory",
        "ifcapplication",
        "ifcpersonandorganization",
        "ifcperson",
        "ifcorganization",
        "ifcunitassignment",
        "ifcgeometricrepresentationcontext",
        # HVAC schedules / load (analytical, not physical)
        "ost_hvacloadschedules",
        "ost_hvac_load_schedules",
        # Room/area separation (lines, not geometry)
        "ost_roomseparationlines",
        "ost_areaschemes",
    }

    elements: list[dict[str, Any]] = []
    storeys_set: set[str] = set()
    disciplines_set: set[str] = set()

    # Diagnostics for the "zero elements" case.  When the loop below keeps
    # nothing we want the caller to know *why* so the user-facing message can
    # be specific: a file that only carried spatial containers (project / site
    # / building / storey) is legitimately empty of products, whereas a file
    # whose rows we could not classify at all points at a parser/column
    # mismatch.  ``skipped_spatial`` counts rows dropped because their resolved
    # category is a known spatial/non-physical type; ``skipped_unclassified``
    # counts rows dropped because we could not resolve any category column.
    skipped_spatial = 0
    skipped_unclassified = 0

    # Decide ONCE which header carries the element classification for this
    # export, rather than per row.  When the dataset has a populated ``category``
    # column (the RvtExporter case) we use it exclusively, preserving the
    # historical behaviour where orphan parameter rows with a blank category are
    # skipped.  Only when no alias before it carries any value - the DDC
    # IfcExporter and some converter builds, which expose the IFC class under
    # ``IFC Class`` / ``IfcType`` / ``Type`` / ``Class`` / ``Object Type`` - do
    # we fall through to the next available alias.  This is what lets a
    # product-rich IFC whose rows are not headed ``Category`` (or whose
    # ``Category`` column is present but empty) classify at all instead of
    # dropping every row - the silent "0 elements" failure.
    lc_rows: list[dict[str, Any]] = [{k.lower(): v for k, v in row.items()} for row in raw_elements]
    available_headers: set[str] = set()
    for _lc in lc_rows:
        available_headers.update(_lc.keys())

    def _alias_has_values(alias: str) -> bool:
        for _lc in lc_rows:
            _v = _lc.get(alias)
            if _v is None:
                continue
            _s = str(_v).strip()
            if _s and _s.lower() != "none":
                return True
        return False

    # DWG exports carry no category column - they are classified from the DWG
    # ``classname`` further down.  Leave ``category_key`` unset for them so the
    # broad ``type``/``class`` aliases never shadow that path.
    is_dwg_export = "classname" in available_headers and "category" not in available_headers
    category_key: str | None = None
    if not is_dwg_export:
        for _alias in _CATEGORY_COLUMN_ALIASES:
            if _alias in available_headers and _alias_has_values(_alias):
                category_key = _alias
                break
    if category_key and category_key != "category":
        logger.info(
            "DDC export classifies elements by '%s' (no populated 'category' column)",
            category_key,
        )

    # Patch DDC COLLADA node names: DDC writes name="node" for every element
    # but the frontend ColladaLoader uses `name` (not `id`) for Object3D.name.
    # Without this patch, mesh_ref matching in the 3D viewer is 0%.
    if real_dae_path and real_dae_path.exists():
        _patch_collada_node_names(real_dae_path)

    # Pre-parse the DAE (if provided) to extract per-node bounding boxes
    # keyed by the numeric RVT ElementId written into <node id="...">.
    dae_bboxes: dict[int, dict[str, float]] = {}
    if real_dae_path and real_dae_path.exists():
        try:
            dae_bboxes = _extract_dae_bboxes_by_node_id(real_dae_path)
            logger.info(
                "Extracted %d per-element bounding boxes from DAE",
                len(dae_bboxes),
            )
        except Exception as exc:
            logger.warning("Failed to extract DAE bboxes: %s", exc)

    for i, row in enumerate(raw_elements):
        # Normalize keys to lowercase for tolerant lookup
        lc_row = {k.lower(): v for k, v in row.items()}

        # Read the classification from the column resolved for this export
        # (``category`` for RVT, an IFC-class alias for IfcExporter output).
        category = lc_row.get(category_key) if category_key else None
        cat_lower = str(category or "").lower()

        # ── DWG fallback classification ──────────────────────────────────
        # DwgExporter rows have NO RVT ``category`` column. Instead each
        # top-level entity carries a DWG ``classname`` (AcDbLine, AcDbHatch,
        # AcDbBlockReference, …) and a drawing ``layer`` (wall / doors /
        # furniture / …). When the RVT category is absent we derive the
        # category from the classname so DWG entities become real elements
        # rather than being dropped as "no category".  Sub-geometry rows
        # (polyline segments / hatch loops) have a ``parentid`` and NO
        # ``classname`` - those are skipped so we only keep top-level
        # entities (1 element per drawing object, not per vertex).
        dwg_classname = str(lc_row.get("classname") or "").strip()
        if (not category or cat_lower in ("none", "null", "", "n/a")) and dwg_classname:
            # Strip the ``AcDb`` / ``AcDb2d`` / ``AcDb3d`` ObjectARX prefix and
            # CamelCase-split so "AcDbRotatedDimension" → "Rotated Dimension".
            friendly = re.sub(r"^acdb(?:2d|3d)?", "", dwg_classname, flags=re.IGNORECASE)
            friendly = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", friendly)
            friendly = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1 \2", friendly).strip()
            category = friendly or dwg_classname
            cat_lower = str(category).lower()

        # Skip non-element rows: those with no category at all (likely orphan
        # parameter rows from the DDC converter), and known non-element categories.
        # DDC writes the literal string "None" for elements without an RVT
        # category - treat it the same as Python None.  Track the reason so the
        # caller can tell "spatial-only file" (legitimately no products) apart
        # from "could not classify any row" (column / parser mismatch).
        if not category or cat_lower in ("none", "null", "", "n/a"):
            skipped_unclassified += 1
            continue
        if cat_lower in SKIP_CATEGORIES:
            skipped_spatial += 1
            continue

        # Friendly element type derived from OST_ category name.
        # DDC writes raw RVT built-in category names like
        # "OST_CurtainWallMullions" - we strip the prefix, split
        # CamelCase into words, and title-case the result so the
        # filter panel shows "Curtain Wall Mullions" instead of
        # "Curtainwallmullions".
        if lc_row.get("category name") and cat_lower.startswith("ost_"):
            # The RVT flattener writes Revit's own display name beside the OST_ name.
            etype = str(lc_row["category name"])
        elif cat_lower.startswith("ost_"):
            raw_name = str(category)[4:]  # preserve original casing
            # Split CamelCase: "CurtainWallMullions" → "Curtain Wall Mullions"
            spaced = re.sub(r"([a-z])([A-Z])", r"\1 \2", raw_name)
            spaced = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1 \2", spaced)
            etype = spaced.replace("_", " ").strip()
        else:
            etype = str(category) if category else "Unknown"

        # Best-effort name resolution
        name = (
            lc_row.get("name")
            or lc_row.get("type name")
            or lc_row.get("family name")
            or lc_row.get("mark")
            or f"{etype}-{i}"
        )
        name = str(name)[:200]

        # Storey: DDC writes the actual building level under "Level" for most
        # categories, but walls/columns sometimes only fill "Base Constraint"
        # or "Reference Level". Fall back through all known synonyms.  For DWG
        # entities (no RVT level) the drawing ``layer`` is the natural
        # grouping - it is tried LAST so it never shadows a real RVT level.
        storey = (
            lc_row.get("level")
            or lc_row.get("storey")
            or lc_row.get("buildingstorey")
            or lc_row.get("building storey")
            or lc_row.get("base constraint")
            or lc_row.get("base level")
            or lc_row.get("reference level")
            or lc_row.get("schedule level")
            or lc_row.get("associated level")
            or (lc_row.get("layer") if dwg_classname else "")
            or ""
        )
        storey = str(storey).strip() if storey else ""
        if storey.lower() == "none":
            storey = ""

        discipline = _classify_discipline(etype)
        if storey:
            storeys_set.add(storey)
        disciplines_set.add(discipline)

        # Numeric quantity fields - handle RVT native (mm/m²/m³) units.
        # DDC Excel columns have exact names; we map them all.
        quantities: dict[str, float] = {}
        for src_key, dest_key in (
            ("length", "Length"),
            ("area", "Area"),
            ("volume", "Volume"),
            ("width", "Width"),
            ("height", "Height"),
            ("thickness", "Thickness"),
            ("perimeter", "Perimeter"),
            ("count", "Count"),
            ("gross area", "Gross Area"),
            ("gross volume", "Gross Volume"),
            ("floor area", "Floor Area"),
            ("floor volume", "Floor Volume"),
            ("surface area", "Surface Area"),
            ("cut length", "Cut Length"),
            ("unconnected height", "Unconnected Height"),
            # DDC IfcExporter uses [BaseQuantities] prefix
            ("[basequantities] length", "Length"),
            ("[basequantities] width", "Width"),
            ("[basequantities] height", "Height"),
            ("[basequantities] area", "Area"),
            ("[basequantities] volume", "Volume"),
            ("overallwidth", "Width"),
            ("overallheight", "Height"),
        ):
            val = lc_row.get(src_key)
            if val is None:
                continue
            try:
                fval = float(val)
                if fval != 0.0:
                    quantities[dest_key] = fval
            except (ValueError, TypeError):
                pass
        length_unit = converter_length_unit(lc_row, revit=cat_lower.startswith("ost_"))
        quantities = normalise_converter_quantities(quantities, length_unit=length_unit, drawing=bool(dwg_classname))

        for dest_key, value in _ifc_quantity_set_values(lc_row, str(category)).items():
            quantities.setdefault(dest_key, value)

        # Stable ID - prefer RVT uniqueid, fall back to type ifcguid, then row index
        stable_id = str(
            lc_row.get("uniqueid") or lc_row.get("type ifcguid") or lc_row.get("globalid") or lc_row.get("id") or i
        )

        # mesh_ref - numeric RVT ElementId that matches the DAE <node id="...">.
        # DDC's Excel ``ID`` column IS ``Element.Id.IntegerValue``. If it is
        # missing we can still recover it from the last segment of ``UniqueId``
        # (which encodes the ElementId in hex).
        mesh_ref_int = _extract_revit_element_id(lc_row)
        mesh_ref: str | None = str(mesh_ref_int) if mesh_ref_int is not None else None

        # Bounding box - DDC RvtExporter Excel does NOT emit bbox columns at
        # all, so we compute bbox per element from the DAE geometry (in metres;
        # COLLADA is unit-normalised by DDC).
        bbox: dict[str, float] | None = None
        if mesh_ref_int is not None:
            bbox = dae_bboxes.get(mesh_ref_int)

        # Properties: preserve EVERY DDC column from the dataframe so the
        # viewer never loses information.  Only skip keys that are
        # genuinely duplicated as top-level fields (id → stable_id,
        # category → element_type, name → name) or in the dedicated
        # ``quantities`` map (length, area, volume, …).  Keys like
        # "design option", "workset", "versionguid" are intentionally kept
        # because designers do query them and dropping them silently
        # destroys data the user explicitly asked to preserve.
        DUPLICATE_PROP_KEYS = {
            # Already in stable_id
            "id",
            "uniqueid",
            "globalid",
            "type ifcguid",
            # Already in element_type
            "category",
            # Already in top-level name
            "name",
            # Already in quantities map (BuiltIn measurement params)
            "length",
            "area",
            "volume",
            "width",
            "height",
            "thickness",
            "perimeter",
            "count",
            "gross area",
            "gross volume",
            "floor area",
            "floor volume",
            "surface area",
            "cut length",
            "unconnected height",
            # IFC BaseQuantities mirrors of the above
            "[basequantities] length",
            "[basequantities] width",
            "[basequantities] height",
            "[basequantities] area",
            "[basequantities] volume",
        }
        properties: dict[str, str] = {}
        for k, v in row.items():
            if k.lower() in DUPLICATE_PROP_KEYS:
                continue
            if v is None:
                continue
            sval = str(v).strip()
            # Drop only truly empty values; keep "0" because for some RVT
            # parameters (e.g. counts, structural flags) zero is meaningful.
            if not sval or sval.lower() in ("none", "null", "n/a"):
                continue
            # Cap value length to keep payloads reasonable
            properties[k] = sval[:500]

        # Promote RVT hierarchy fields into properties under clean keys
        # so the frontend can build Category -> Family -> Type Name trees.
        # Use the friendly etype (with spaces) rather than the raw OST_ name.
        if etype and etype.lower() not in ("none", "null", "n/a", "-", "unknown"):
            properties["category"] = etype
        if length_unit is None and _CONVERTER_LINEAR_KEYS & quantities.keys():
            properties["quantity_length_unit"] = "unknown"
        raw_family = lc_row.get("family name") or lc_row.get("familyname") or ""
        raw_family = str(raw_family).strip()
        if raw_family and raw_family.lower() not in ("none", "null", "n/a", "-"):
            properties["family"] = raw_family
        raw_type_name = lc_row.get("type name") or lc_row.get("typename") or ""
        raw_type_name = str(raw_type_name).strip()
        if raw_type_name and raw_type_name.lower() not in ("none", "null", "n/a", "-"):
            properties["type_name"] = raw_type_name

        # ENSURE critical DDC columns are stored in properties under clean keys,
        # even if the generic property loop above missed them (capped, filtered, etc.).
        _KEY_DDC_COLUMNS = {
            "level": "level",
            "base constraint": "base_constraint",
            "base level": "base_level",
            "top level": "top_level",
            "top constraint": "top_constraint",
            "fire rating": "fire_rating",
            "material": "material",
            "phase": "phase",
            "phase created": "phase_created",
            "assembly code": "assembly_code",
            "assembly description": "assembly_description",
            "type mark": "type_mark",
            "mark": "mark",
            "structural": "structural",
            "function": "function",
            "family and type": "family_and_type",
            "cost": "cost",
            "keynote": "keynote",
            "comments": "comments",
            "description": "description",
            "type comments": "type_comments",
        }
        for ddc_key, prop_key in _KEY_DDC_COLUMNS.items():
            if prop_key in properties:
                continue  # already populated by generic loop or hierarchy promotion
            val = lc_row.get(ddc_key)
            if val is not None:
                sval = str(val).strip()
                if sval and sval.lower() not in ("none", "0", ""):
                    properties[prop_key] = sval[:500]

        # Cap properties at 30 entries to keep per-element payloads small -
        # RVT/IFC exports often expose 100+ parameters, most irrelevant.
        # Priority order: critical DDC/hierarchy keys win, then remaining
        # properties by insertion order (stable output across runs). Every
        # column stays in the Parquet sidecar, and quantity rules, dynamic
        # groups and the change review read a capped-out key back from there
        # (``bim_hub.rule_properties``).
        _PRIORITY_KEYS = (
            "category",
            "family",
            "type_name",
            "level",
            "material",
            "fire_rating",
            "phase",
            # Revit phases decide what a restoration or renovation estimate
            # counts, and a 60-parameter wall exports them near the end: kept
            # under the header key a rule names ("Phase Created") and the alias.
            "phase created",
            "phase demolished",
            "phase_created",
            "assembly_code",
            "assembly_description",
            "mark",
            "type_mark",
        )
        if len(properties) > 30:
            priority = {k: properties[k] for k in _PRIORITY_KEYS if k in properties}
            remaining_budget = 30 - len(priority)
            extras: dict[str, str] = {}
            for k, v in properties.items():
                if k in priority:
                    continue
                if len(extras) >= remaining_budget:
                    break
                extras[k] = v
            properties = {**priority, **extras}

        # Fallback quantity recovery (issue #347): the fixed-name pass above
        # only matches exact column names, so a DDC export that labels its
        # quantity columns differently (Qto_*.NetVolume, "Volume (m3)", ...)
        # lands with no quantities. Recover them from the row / properties; only
        # if there is still nothing numeric fall back to coarse bounding-box
        # figures, tagged so they read as estimated rather than measured.
        if not quantities:
            from app.modules.bim_hub.quantity_fallback import (
                derive_quantities_from_bbox,
                derive_quantities_from_columns,
            )

            derived = derive_quantities_from_columns({**row, **properties})
            for _dim, _qkey in (
                ("area", "Area"),
                ("volume", "Volume"),
                ("length", "Length"),
                ("weight", "Weight"),
            ):
                if _dim in derived:
                    quantities[_qkey] = derived[_dim]
            if not quantities and bbox:
                estimated = derive_quantities_from_bbox(bbox, etype)
                for _dim, _qkey in (
                    ("area", "Area"),
                    ("volume", "Volume"),
                    ("length", "Length"),
                ):
                    if _dim in estimated:
                        quantities[_qkey] = estimated[_dim]
                if quantities:
                    properties["quantities_source"] = "geometry_bbox"

        elements.append(
            {
                "stable_id": stable_id,
                "element_type": etype,
                "name": name,
                "storey": storey or None,
                "discipline": discipline,
                "properties": properties,
                "quantities": quantities,
                "geometry_hash": hashlib.md5(f"{stable_id}:{etype}:{name}".encode()).hexdigest()[:16],
                "bounding_box": bbox,
                "mesh_ref": mesh_ref,
            }
        )

    # Geometry: prefer the real RVT COLLADA from the second DDC pass.
    # Fall back to the simplified box-grid only when the real .dae is missing.
    geometry_path: Path | None = None
    bounding_box = None
    glb_direct: Path | None = None
    ifc_meshed = False
    if real_glb_path and real_glb_path.exists() and real_glb_path.stat().st_size > 0:
        glb_direct = real_glb_path
        logger.info(
            "Using converter GLB geometry: %s (%d KB)", real_glb_path.name, real_glb_path.stat().st_size // 1024
        )
    if real_dae_path and real_dae_path.exists() and real_dae_path.stat().st_size > 0:
        # Already named geometry.dae in output_dir - use as-is.
        geometry_path = real_dae_path
        logger.info(
            "Using real RVT COLLADA geometry: %s (%d KB)",
            real_dae_path.name,
            real_dae_path.stat().st_size // 1024,
        )
    elif glb_direct is None and elements and geometry_supported and ifc_source is not None:
        # The converter wrote the table but no mesh: tessellate the IFC body
        # representations ourselves, each element at its real placement.
        try:
            from app.modules.bim_hub.ifc_geometry import build_ifc_scene

            geometry_path, bounding_box, scene = build_ifc_scene(
                ifc_source, elements, output_dir, default_extents=_placeholder_default_extents
            )
            if scene.meshed:
                ifc_meshed = True
        except Exception as e:  # noqa: BLE001 - fall back to boxes below
            logger.warning("IFC tessellation failed: %s", e, exc_info=True)
            geometry_path = None
    if geometry_path is None and glb_direct is None and elements and geometry_supported:
        try:
            geometry_path, bounding_box = _generate_collada_boxes(elements, output_dir)
            logger.info("Generated placeholder box geometry (no real COLLADA available)")
        except Exception as e:
            logger.warning("COLLADA box generation failed: %s", e)

    # Convert DAE → GLB for 2x smaller transfer + faster browser parsing.
    # trimesh loses COLLADA node names, but we patch them back into the
    # GLB JSON chunk using the original DAE node IDs (0.09s overhead).
    glb_path: Path | None = None
    if geometry_path and geometry_path.exists():
        # Pre-validate the DAE before conversion. A broken DAE (missing
        # <visual_scene>, malformed XML, etc.) produces a broken GLB and
        # a broken frontend load. Drop the geometry path and let the
        # viewer render the bbox placeholders instead.
        ok, reason = _validate_geometry_file(geometry_path)
        if not ok:
            logger.warning(
                "Generated DAE failed validation (%s): %s - dropping geometry path",
                geometry_path.name,
                reason,
            )
            geometry_path = None
        else:
            glb_path = _convert_dae_to_glb(geometry_path, output_dir)
            if glb_path is not None:
                ok, reason = _validate_geometry_file(glb_path)
                if not ok:
                    logger.warning(
                        "Generated GLB failed validation (%s): %s - dropping GLB path",
                        glb_path.name,
                        reason,
                    )
                    glb_path = None

    if glb_direct is not None:
        glb_path = glb_direct

    # Re-check the real-dae flag after validation dropped invalid files.
    # If validation nuked the real DAE path above, ``geometry_path`` will
    # be None even though ``real_dae_path`` originally existed, so we
    # treat that as placeholder for the purpose of the metadata flag.
    is_real = glb_direct is not None or bool(
        real_dae_path and real_dae_path.exists() and geometry_path == real_dae_path
    )
    # Own tessellation: real meshes; elements left as boxes say so per element.
    is_real = is_real or (ifc_meshed and geometry_path is not None)
    # ``data_only`` is a normal, non-degraded outcome: the converter genuinely
    # can't produce geometry (e.g. DwgExporter), so no placeholder boxes were
    # synthesised and the elements carry no ``is_placeholder`` flag. Only the
    # geometry-capable path tags placeholders (real .dae missing → box-grid).
    data_only = not geometry_supported
    if not is_real and not data_only:
        # When DDC produced an Excel pass but no real .dae, we generated
        # placeholder boxes - tag the elements so downstream consumers can
        # warn the user.
        for elem in elements:
            elem["is_placeholder"] = True

    if is_real:
        geometry_quality = "real"
    elif data_only:
        geometry_quality = "data_only"
    else:
        geometry_quality = "placeholder"

    # When nothing survived the filter, classify the reason so the caller can
    # render a specific message instead of a generic "open it in a viewer".
    #   - spatial_only: the converter returned rows, but every kept candidate
    #     was a spatial container (project / site / building / storey).  The
    #     file genuinely carries no physical products.
    #   - unclassified_only: rows came back but none exposed a recognisable
    #     category column - points at a converter/column mismatch, not an
    #     empty model.
    empty_reason: str | None = None
    if not elements and raw_elements:
        if skipped_spatial and not skipped_unclassified:
            empty_reason = "spatial_only"
        elif skipped_unclassified and not skipped_spatial:
            empty_reason = "unclassified_only"
        else:
            empty_reason = "all_filtered"
        logger.warning(
            "DDC produced %d rows but 0 elements survived classification (spatial=%d, unclassified=%d, reason=%s)",
            len(raw_elements),
            skipped_spatial,
            skipped_unclassified,
            empty_reason,
        )

    return {
        "elements": elements,
        "storeys": sorted(storeys_set),
        "disciplines": sorted(disciplines_set),
        "element_count": len(elements),
        "has_geometry": geometry_path is not None or glb_path is not None,
        "geometry_path": str(geometry_path) if geometry_path else None,
        "glb_path": str(glb_path) if glb_path else None,
        "bounding_box": bounding_box,
        "geometry_type": geometry_quality,
        "geometry_quality": geometry_quality,
        # Why an otherwise-successful conversion yielded no elements (None when
        # elements were produced).  Read by the bim_hub router to pick a
        # specific, actionable "zero elements" message.
        "empty_reason": empty_reason,
        "raw_row_count": len(raw_elements),
        # Full DDC dataframe (all 1000+ columns) for Parquet cold storage.
        # The hot table only keeps ~12 indexed fields; analytical queries
        # run against the Parquet via DuckDB.
        "raw_elements": raw_elements,
    }


_BBox = tuple[float, float, float, float, float, float]


def _transform_bbox(bb: _BBox, matrix: Any) -> _BBox:
    """Axis-aligned bbox of *bb* after the 4x4 row-major *matrix* (column vectors)."""
    import numpy as np  # noqa: PLC0415

    xs = (bb[0], bb[3])
    ys = (bb[1], bb[4])
    zs = (bb[2], bb[5])
    corners = np.array([[x, y, z, 1.0] for x in xs for y in ys for z in zs])
    world = corners @ np.asarray(matrix, dtype=float).T
    lo = world[:, :3].min(axis=0)
    hi = world[:, :3].max(axis=0)
    return (float(lo[0]), float(lo[1]), float(lo[2]), float(hi[0]), float(hi[1]), float(hi[2]))


def _dae_element_bboxes(
    dae_path: Path,
) -> tuple[list[tuple[str, _BBox]], dict[str, str]]:
    """Parse a DDC COLLADA file and return world bounding boxes per element shape.

    Returns:
        element_bboxes: ``[(element_id, (min_x, min_y, min_z, max_x, max_y, max_z)), ...]``,
            one entry per ``<instance_geometry>`` with the node's ``<matrix>`` applied, so
            identical family instances (same local shape) stay distinguishable.
        element_to_shape: ``{element_id: first shape_id}`` (for diagnostics).

    The DDC ``RvtExporter`` writes one top-level
    ``<visual_scene>/<node id="{RvtElementId}">`` per element, each with a
    single ``<instance_geometry url="#shapeN-lib">`` pointing at the shape
    definition in ``<library_geometries>``.  We read every shape's
    ``<float_array>`` of positions to compute its axis-aligned bbox.  Under
    ``trimesh`` vertex-deduplication the count changes, but bbox is invariant
    (it's derived from coordinate extrema), which makes it a stable
    fingerprint for matching DAE shapes back to GLB meshes.
    """
    element_bboxes: list[tuple[str, _BBox]] = []
    element_to_shape: dict[str, str] = {}
    try:
        tree = safe_ET.parse(str(dae_path))
    except ET.ParseError as exc:
        logger.debug("DAE bbox extraction: XML parse error: %s", exc)
        return element_bboxes, element_to_shape

    ns = {"c": _COLLADA_NS}
    geoms = {g.get("id", ""): g for g in tree.findall(".//c:library_geometries/c:geometry", ns)}

    def _shape_bbox(
        shape_id: str,
    ) -> tuple[float, float, float, float, float, float] | None:
        g = geoms.get(shape_id)
        if g is None:
            return None
        # DDC writes positions as the first <source>/<float_array> inside <mesh>.
        fa = g.find("c:mesh/c:source/c:float_array", ns)
        if fa is None or not fa.text:
            return None
        try:
            vals = [float(x) for x in fa.text.split()]
        except ValueError:
            return None
        if len(vals) < 3:
            return None
        xs = vals[0::3]
        ys = vals[1::3]
        zs = vals[2::3]
        return (min(xs), min(ys), min(zs), max(xs), max(ys), max(zs))

    for node in tree.findall(".//c:visual_scene/c:node", ns):
        nid = node.get("id", "") or ""
        # Only numeric ids - RVT ElementId. Lights/cameras/named nodes skipped.
        if not nid.isdigit():
            continue
        matrix = None
        mx = node.find("c:matrix", ns)
        if mx is not None and mx.text:
            try:
                vals = [float(x) for x in mx.text.split()]
            except ValueError:
                vals = []
            if len(vals) == 16:
                matrix = [vals[0:4], vals[4:8], vals[8:12], vals[12:16]]
        for ig in node.findall("c:instance_geometry", ns):
            shape_id = (ig.get("url", "") or "").lstrip("#")
            if not shape_id:
                continue
            bb = _shape_bbox(shape_id)
            if bb is None:
                continue
            if matrix is not None:
                bb = _transform_bbox(bb, matrix)
            element_bboxes.append((nid, bb))
            element_to_shape.setdefault(nid, shape_id)

    return element_bboxes, element_to_shape


def _validate_geometry_file(geom_path: Path) -> tuple[bool, str]:
    """Sanity-check a DAE or GLB file produced by the pipeline.

    Returns ``(ok, reason)``. When ``ok`` is False the caller should
    treat the file as corrupt and drop the path before returning it to
    the frontend - surfacing a broken file to the BIM viewer manifests
    as an opaque ``Cannot read properties of undefined (reading
    'getAttribute')`` JS error deep inside Three.js's loader, which the
    user cannot diagnose. We re-parse the file's surface structure here
    so that failure becomes a server-side ``geometry_type=placeholder``
    fallback instead.

    Checks (cheap, file-shape only - no full mesh re-parse):

    - File exists and size > 200 bytes (smaller than any legal output)
    - GLB: starts with the 4-byte magic ``glTF`` (0x67 0x6c 0x54 0x46)
      and the version field is 2
    - DAE: parses as XML via defusedxml and has a ``<COLLADA>`` root tag
      with at least one ``<visual_scene>`` descendant
    """
    if not geom_path.exists():
        return False, "file does not exist"
    size = geom_path.stat().st_size
    if size < 200:
        return False, f"file suspiciously small ({size} bytes)"

    ext = geom_path.suffix.lower()
    if ext == ".glb":
        try:
            with geom_path.open("rb") as fh:
                head = fh.read(12)
            if len(head) < 12:
                return False, "GLB header truncated"
            if head[:4] != b"glTF":
                return False, f"GLB magic mismatch (got {head[:4]!r})"
            import struct

            version = struct.unpack("<I", head[4:8])[0]
            if version != 2:
                return False, f"unsupported GLB version {version}"
            return True, "ok"
        except Exception as exc:
            return False, f"GLB inspect failed: {exc}"

    if ext == ".dae":
        try:
            # defusedxml protects against XXE/billion-laughs.
            tree = safe_ET.parse(str(geom_path))
            root = tree.getroot()
        except Exception as exc:
            return False, f"DAE not well-formed XML: {exc}"
        # COLLADA's root tag is namespaced. Compare the local-name only so
        # we tolerate any prefix and any schema version.
        local = root.tag.rsplit("}", 1)[-1].lower()
        if local != "collada":
            return False, f"root tag is <{local}>, expected <COLLADA>"
        # Require at least one visual_scene - a COLLADA with only
        # libraries and no scene is renderable as nothing.
        ns = {"c": _COLLADA_NS}
        if root.find(".//c:visual_scene", ns) is None:
            # Some exporters drop the namespace; check without it too.
            if root.find(".//visual_scene") is None:
                return False, "no <visual_scene> in DAE"
        return True, "ok"

    return True, "unknown extension; skipped checks"


def _gltf_node_matrix(node: dict[str, Any]) -> Any:
    """Local 4x4 transform of one glTF node (``matrix`` or TRS), row-major."""
    import numpy as np  # noqa: PLC0415

    if "matrix" in node and len(node["matrix"]) == 16:
        return np.asarray(node["matrix"], dtype=float).reshape(4, 4).T  # glTF is column-major
    t = np.eye(4)
    t[:3, 3] = node.get("translation", [0.0, 0.0, 0.0])
    x, y, z, w = node.get("rotation", [0.0, 0.0, 0.0, 1.0])
    r = np.eye(4)
    r[:3, :3] = [
        [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
        [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
        [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
    ]
    s = np.diag([*node.get("scale", [1.0, 1.0, 1.0]), 1.0])
    return t @ r @ s


def _gltf_world_matrices(gltf: dict[str, Any]) -> dict[int, Any]:
    """World transform of every glTF node reachable from the scenes (parents applied)."""
    import numpy as np  # noqa: PLC0415

    nodes = gltf.get("nodes", [])
    out: dict[int, Any] = {}
    roots: list[int] = []
    for scene in gltf.get("scenes", []):
        roots.extend(scene.get("nodes", []))
    if not roots:
        children = {c for n in nodes for c in n.get("children", [])}
        roots = [i for i in range(len(nodes)) if i not in children]
    stack = [(i, np.eye(4)) for i in roots]
    while stack:
        idx, parent = stack.pop()
        if idx in out or idx >= len(nodes):
            continue
        world = parent @ _gltf_node_matrix(nodes[idx])
        out[idx] = world
        stack.extend((c, world) for c in nodes[idx].get("children", []))
    return out


def _convert_dae_to_glb(dae_path: Path, output_dir: Path) -> Path | None:
    """Convert a COLLADA .dae file to binary glTF (.glb) using trimesh.

    For DAE files larger than ``MAX_DAE_FOR_GLB_BYTES`` (default 250 MB)
    we skip the conversion entirely: trimesh loads the whole mesh into
    Python memory and routinely OOMs on a 200+ MB DAE produced from a
    large RVT model (204MB RVT). The browser can
    still load the raw DAE - it's ~3x larger over the wire but parses
    fine in ColladaLoader on a modern desktop.

    Returns the GLB path on success, ``None`` on failure.  Failure is
    non-fatal - the DAE file remains available as a fallback.

    Trimesh handles DAE -> GLB natively (via collada-exporter + numpy).
    Typical conversion: 32 MB DAE -> 9.5 MB GLB (3.4x smaller).
    With server-side gzip the transfer shrinks to ~1.7 MB (19x smaller).

    **Important**: trimesh.load() on DAE files does NOT guarantee that GLB
    ``node.name`` still corresponds to the mesh at ``node.mesh``.  Trimesh
    internally reorders/regroups meshes by material, so the node-name and
    mesh-geometry pairing is unreliable (observed in the wild: node named
    "135248" pointing at the roof geometry of element 140056, and vice-versa).

    We therefore rebuild the name↔geometry pairing post-export by matching
    each GLB mesh's POSITION bbox against the per-element bboxes parsed
    directly from the DAE ``<visual_scene>/<node>/<instance_geometry>``
    chain.  Bounding boxes survive trimesh's vertex-deduplication /
    primitive-splitting unchanged, making them a robust fingerprint.
    """
    # Hard size guard - trimesh.load() materialises the entire mesh
    # graph into Python memory; on a 200+ MB DAE (typical for a 200+ MB
    # RVT through DDC) it routinely OOMs or thrashes for 5+ minutes.
    # Skip the conversion and let the frontend ColladaLoader stream the
    # DAE directly - slower over the wire, but it actually works.
    MAX_DAE_FOR_GLB_BYTES = 1000 * 1024 * 1024  # 1000 MB
    try:
        dae_size = dae_path.stat().st_size
    except OSError:
        dae_size = 0
    if dae_size > MAX_DAE_FOR_GLB_BYTES:
        logger.info(
            "DAE is %d MB (>%d MB threshold) - skipping GLB conversion and serving DAE directly to avoid trimesh OOM",
            dae_size // (1024 * 1024),
            MAX_DAE_FOR_GLB_BYTES // (1024 * 1024),
        )
        return None

    glb_target = (output_dir / "geometry.glb").resolve()
    try:
        import trimesh

        scene = trimesh.load(str(dae_path))
        glb_data: bytes = scene.export(file_type="glb")  # type: ignore[union-attr]

        # Post-process: reassign GLB node/mesh names using bbox matching
        # against DAE shapes.  This replaces the previous approach which
        # blindly trusted trimesh's scene-graph names.
        #
        # Trimesh reorders meshes, so an unpatched GLB carries scrambled
        # names that force the viewer into positional fallback - the same
        # "grouping snaps back to the whole model" failure the DAE node-name
        # fix addresses.  Track whether the names can be trusted: if patching
        # has bboxes to work with but matches none, or the patch step throws,
        # we drop the GLB and let the viewer load the DAE, whose <node name>
        # equals the element id by construction.
        patch_failed = False
        had_element_bboxes = False
        total_mesh_nodes = 0
        mesh_bbox_read = 0
        matched = 0
        try:
            import json as _json
            import struct as _struct

            element_bboxes, _element_to_shape = _dae_element_bboxes(dae_path)
            had_element_bboxes = bool(element_bboxes)
            if element_bboxes:
                # Parse GLB: header(12) + json_chunk_header(8) + json
                json_len = _struct.unpack("<I", glb_data[12:16])[0]
                gltf = _json.loads(glb_data[20 : 20 + json_len])
                glb_nodes = gltf.get("nodes", [])
                glb_meshes = gltf.get("meshes", [])
                accessors = gltf.get("accessors", [])
                buffer_views = gltf.get("bufferViews", [])

                # Locate the binary (BIN) chunk so we can decode POSITION data
                # when the accessor omits min/max. The JSON chunk is padded to a
                # 4-byte boundary; the BIN chunk header (8 bytes: length + type)
                # follows it. Newer trimesh / numpy combinations frequently emit
                # POSITION accessors WITHOUT the optional min/max bounds, so we
                # can no longer rely on those fields alone.
                bin_chunk_data = b""
                try:
                    bin_off = 20 + json_len
                    if len(glb_data) >= bin_off + 8:
                        bin_len = _struct.unpack("<I", glb_data[bin_off : bin_off + 4])[0]
                        bin_type = glb_data[bin_off + 4 : bin_off + 8]
                        if bin_type == b"BIN\x00":
                            bin_chunk_data = glb_data[bin_off + 8 : bin_off + 8 + bin_len]
                except Exception:  # noqa: BLE001 - decode fallback is best-effort
                    bin_chunk_data = b""

                # glTF componentType -> (struct format char, byte size).
                _COMPONENT_FMT = {
                    5120: ("b", 1),  # BYTE
                    5121: ("B", 1),  # UNSIGNED_BYTE
                    5122: ("h", 2),  # SHORT
                    5123: ("H", 2),  # UNSIGNED_SHORT
                    5125: ("I", 4),  # UNSIGNED_INT
                    5126: ("f", 4),  # FLOAT
                }

                def _accessor_bbox(
                    acc_idx: int,
                ) -> tuple[float, float, float, float, float, float] | None:
                    """Bbox for one accessor, decoding the buffer if min/max are absent.

                    Prefers the accessor's optional ``min``/``max`` bounds (cheap,
                    no buffer read). When they are missing - the common case under
                    newer trimesh/numpy - decode the POSITION VEC3 stream straight
                    from the BIN chunk and take coordinate extrema. The bbox is
                    invariant under vertex reordering, so it stays a stable
                    fingerprint either way.
                    """
                    if acc_idx >= len(accessors):
                        return None
                    acc = accessors[acc_idx]
                    mn = acc.get("min")
                    mx = acc.get("max")
                    if mn and mx and len(mn) >= 3 and len(mx) >= 3:
                        return (mn[0], mn[1], mn[2], mx[0], mx[1], mx[2])

                    # Fallback: decode the POSITION stream from the buffer.
                    if not bin_chunk_data:
                        return None
                    if acc.get("type") != "VEC3":
                        return None
                    comp = _COMPONENT_FMT.get(acc.get("componentType"))
                    if comp is None:
                        return None
                    fmt_char, comp_size = comp
                    count = acc.get("count", 0)
                    if count <= 0:
                        return None
                    bv_idx = acc.get("bufferView")
                    if bv_idx is None or bv_idx >= len(buffer_views):
                        return None
                    bv = buffer_views[bv_idx]
                    base = bv.get("byteOffset", 0) + acc.get("byteOffset", 0)
                    vec_size = comp_size * 3
                    stride = bv.get("byteStride") or vec_size
                    lo = [float("inf")] * 3
                    hi = [float("-inf")] * 3
                    found = False
                    for v in range(count):
                        start = base + v * stride
                        chunk = bin_chunk_data[start : start + vec_size]
                        if len(chunk) < vec_size:
                            break
                        try:
                            x, y, z = _struct.unpack("<" + fmt_char * 3, chunk)
                        except _struct.error:
                            break
                        if x < lo[0]:
                            lo[0] = x
                        if y < lo[1]:
                            lo[1] = y
                        if z < lo[2]:
                            lo[2] = z
                        if x > hi[0]:
                            hi[0] = x
                        if y > hi[1]:
                            hi[1] = y
                        if z > hi[2]:
                            hi[2] = z
                        found = True
                    if not found:
                        return None
                    return (lo[0], lo[1], lo[2], hi[0], hi[1], hi[2])

                def _mesh_bbox(
                    mesh_idx: int,
                ) -> tuple[float, float, float, float, float, float] | None:
                    """Union bbox over every primitive's POSITION accessor."""
                    if mesh_idx >= len(glb_meshes):
                        return None
                    primitives = glb_meshes[mesh_idx].get("primitives", [])
                    lo = [float("inf")] * 3
                    hi = [float("-inf")] * 3
                    any_found = False
                    for prim in primitives:
                        pos_idx = prim.get("attributes", {}).get("POSITION")
                        if pos_idx is None or pos_idx >= len(accessors):
                            continue
                        bb = _accessor_bbox(pos_idx)
                        if bb is None:
                            continue
                        for i in range(3):
                            if bb[i] < lo[i]:
                                lo[i] = bb[i]
                            if bb[i + 3] > hi[i]:
                                hi[i] = bb[i + 3]
                        any_found = True
                    if not any_found:
                        return None
                    return (lo[0], lo[1], lo[2], hi[0], hi[1], hi[2])

                # Build a spatial bucket over DAE element bboxes keyed by
                # rounded bbox-center.  This turns O(N*M) into O(N+M) for
                # typical models (5k+ elements).  Collisions are resolved by
                # scoring all candidates in the bucket.
                def _key(
                    bb: tuple[float, float, float, float, float, float],
                ) -> tuple[int, int, int]:
                    # 0.5-unit bucket - trimesh preserves coords exactly, so
                    # the match is effectively exact; the bucket is only a
                    # prefilter for speed.
                    cx = (bb[0] + bb[3]) * 0.5
                    cy = (bb[1] + bb[4]) * 0.5
                    cz = (bb[2] + bb[5]) * 0.5
                    return (int(cx * 2), int(cy * 2), int(cz * 2))

                buckets: dict[tuple[int, int, int], list[int]] = {}
                for idx, (_eid, bb) in enumerate(element_bboxes):
                    buckets.setdefault(_key(bb), []).append(idx)

                def _score(
                    a: tuple[float, float, float, float, float, float],
                    b: tuple[float, float, float, float, float, float],
                ) -> float:
                    return sum(abs(a[i] - b[i]) for i in range(6))

                # Size of a typical model is ~5k elements; searching all
                # buckets in a 1-unit radius is cheap and handles float
                # rounding at bucket boundaries.
                def _find_element(
                    bb: tuple[float, float, float, float, float, float],
                ) -> tuple[str | None, float]:
                    k = _key(bb)
                    best_eid: str | None = None
                    best_score = float("inf")
                    for dx in (-1, 0, 1):
                        for dy in (-1, 0, 1):
                            for dz in (-1, 0, 1):
                                neighbors = buckets.get((k[0] + dx, k[1] + dy, k[2] + dz))
                                if not neighbors:
                                    continue
                                for idx in neighbors:
                                    s = _score(bb, element_bboxes[idx][1])
                                    if s < best_score:
                                        best_score = s
                                        best_eid = element_bboxes[idx][0]
                    return best_eid, best_score

                # Tolerance: trimesh preserves coordinates exactly, so a
                # perfect match is ~0.  We accept up to 0.01 (1 cm summed
                # over 6 floats) to tolerate float round-trips.
                match_tol = 0.01
                matched = 0
                total_mesh_nodes = 0
                mesh_bbox_read = 0
                assigned_mesh: set[int] = set()
                world_matrices = _gltf_world_matrices(gltf)
                for node_idx, node in enumerate(glb_nodes):
                    if "mesh" not in node:
                        continue
                    total_mesh_nodes += 1
                    mi = node["mesh"]
                    mb = _mesh_bbox(mi)
                    if mb is None:
                        continue
                    world = world_matrices.get(node_idx)
                    if world is not None:
                        mb = _transform_bbox(mb, world)
                    mesh_bbox_read += 1
                    eid, s = _find_element(mb)
                    if eid is not None and s <= match_tol:
                        node["name"] = eid
                        if mi not in assigned_mesh and mi < len(glb_meshes):
                            glb_meshes[mi]["name"] = eid
                            assigned_mesh.add(mi)
                        matched += 1

                logger.info(
                    "GLB post-process: bbox-matched %d/%d mesh nodes (read %d bboxes) "
                    "to DAE element ids (of %d DAE elements)",
                    matched,
                    total_mesh_nodes,
                    mesh_bbox_read,
                    len(element_bboxes),
                )

                if matched > 0:
                    # Rebuild GLB with patched JSON
                    new_json = _json.dumps(gltf, separators=(",", ":")).encode("utf-8")
                    # Pad to 4-byte alignment
                    while len(new_json) % 4:
                        new_json += b" "
                    bin_offset = 20 + json_len
                    # Find binary chunk
                    bin_chunk = glb_data[bin_offset:]
                    total = 12 + 8 + len(new_json) + len(bin_chunk)
                    glb_data = (
                        _struct.pack("<III", 0x46546C67, 2, total)
                        + _struct.pack("<II", len(new_json), 0x4E4F534A)
                        + new_json
                        + bin_chunk
                    )
        except Exception as patch_err:  # noqa: BLE001 - non-fatal post-process
            patch_failed = True
            logger.warning("GLB node-name patching failed: %s - serving the DAE instead", patch_err)

        # If the names are unreliable, prefer the DAE: its <node name> equals
        # the element id, so mesh matching (and therefore filtering/grouping)
        # stays correct.  A larger wire transfer is the right trade for that.
        #
        # Two distinct failure shapes, only ONE of which justifies dropping:
        #   * patch threw, OR we READ mesh bboxes but matched NONE -> a genuine
        #     name scramble; drop the GLB so the DAE (correct names) is served.
        #   * we could not read ANY mesh bbox (accessor lacks min/max AND the
        #     POSITION buffer was undecodable - an exporter-shape quirk of some
        #     trimesh/numpy combinations) -> this is NOT proof the names are
        #     wrong, so keep the GLB rather than discard usable geometry. The
        #     node-name happy path stays non-None.
        scrambled = mesh_bbox_read > 0 and matched == 0
        if patch_failed or (had_element_bboxes and scrambled):
            logger.warning(
                "GLB node names unreliable (patch_failed=%s, bbox-matched %d/%d, read %d) - "
                "dropping GLB so the viewer loads the DAE with correct element ids",
                patch_failed,
                matched,
                total_mesh_nodes,
                mesh_bbox_read,
            )
            return None

        glb_target.write_bytes(glb_data)

        if glb_target.stat().st_size > 1000:
            logger.info(
                "GLB conversion: %d bytes DAE -> %d bytes GLB (%.1fx smaller)",
                dae_path.stat().st_size,
                glb_target.stat().st_size,
                dae_path.stat().st_size / max(glb_target.stat().st_size, 1),
            )
            return glb_target

        logger.warning(
            "GLB conversion produced a suspiciously small file (%d bytes)",
            glb_target.stat().st_size,
        )
    except ImportError:
        # trimesh is in requirements-desktop.lock, so a bundle that cannot
        # import it is damaged rather than lean, and the reader needs the
        # repair wording rather than an instruction to add what it already has.
        from app.core.self_upgrade import repair_hint  # noqa: PLC0415

        logger.warning(
            "GLB conversion skipped: trimesh not installed. %s",
            repair_hint("Install it with: pip install trimesh"),
        )
    except Exception as exc:
        logger.warning("GLB conversion failed: %s", exc, exc_info=True)
    return None


_TEXT_STEP_FALLBACK: ContextVar[bool] = ContextVar("oe_text_step_fallback", default=True)


@contextmanager
def text_step_fallback_disabled() -> Iterator[None]:
    """Turn the text STEP parser off for the current context (real user uploads)."""
    token = _TEXT_STEP_FALLBACK.set(False)
    try:
        yield
    finally:
        _TEXT_STEP_FALLBACK.reset(token)


def process_ifc_file(
    ifc_path: Path,
    output_dir: Path,
    conversion_depth: str = "standard",
) -> dict[str, Any]:
    """Process an IFC/RVT file.

    Pipeline:
    1. Try DDC cad2data (full conversion with geometry)
    2. Fallback: text-based IFC parser (elements only, box geometry). It exists
       for demo placeholders and tests; real uploads run inside
       :func:`text_step_fallback_disabled`, so a missing or failing converter
       is an error, not a degraded import.

    Args:
        conversion_depth: 'standard' (~15 key columns, faster) or
            'complete' (~1000+ RVT parameters, slower). Passed
            to the DDC converter as the export mode argument.

    Returns dict with elements, storeys, disciplines, geometry info.
    """
    # Step 1: Try cad2data
    cad_result = _try_cad2data(ifc_path, output_dir, conversion_depth=conversion_depth)
    if cad_result and cad_result["element_count"] > 0:
        logger.info("cad2data conversion successful: %d elements", cad_result["element_count"])
        return cad_result

    # cad2data ran and returned rows but none survived classification.  Capture
    # WHY (spatial-only vs unclassified) so a zero-element outcome can carry a
    # specific, actionable message all the way back to the router even after
    # the text-parser fallback below also comes up empty.
    cad_empty_reason: str | None = None
    cad_raw_row_count = 0
    if cad_result:
        cad_empty_reason = cad_result.get("empty_reason")
        cad_raw_row_count = int(cad_result.get("raw_row_count") or 0)

    # Step 2: Fallback to text parser (IFC only)
    ext = ifc_path.suffix.lower()
    if not _TEXT_STEP_FALLBACK.get():
        result = _empty_result()
        if cad_empty_reason:
            result["empty_reason"] = cad_empty_reason
            result["raw_row_count"] = cad_raw_row_count
        return result
    if ext != ".ifc":
        logger.warning("Text parser only supports IFC, not %s. Use cad2data for RVT.", ext)
        result = _empty_result()
        if cad_empty_reason:
            result["empty_reason"] = cad_empty_reason
            result["raw_row_count"] = cad_raw_row_count
        return result

    try:
        content = ifc_path.read_text(encoding="utf-8", errors="replace")
    except Exception as e:
        logger.error("Failed to read IFC file %s: %s", ifc_path, e)
        result = _empty_result()
        if cad_empty_reason:
            result["empty_reason"] = cad_empty_reason
            result["raw_row_count"] = cad_raw_row_count
        return result

    # Verify it's IFC
    if not content.strip().startswith("ISO-10303-21") and "%PDF" not in content[:20]:
        # Try to detect if it's at least STEP format
        if "HEADER;" not in content[:500] and "DATA;" not in content[:2000]:
            logger.warning("File does not appear to be valid IFC: %s", ifc_path.name)
            result = _empty_result()
            if cad_empty_reason:
                result["empty_reason"] = cad_empty_reason
                result["raw_row_count"] = cad_raw_row_count
            return result

    logger.info("Processing IFC (text parser): %s (%d bytes)", ifc_path.name, len(content))

    # Parse all entities.
    #
    # Bugfix (C5): split by ';' instead of '\n'. STEP-21 statements are
    # terminated by ';', and exporters routinely write multi-line entities
    # (large IFCRELAGGREGATES, IFCPOLYLOOP, IFCINDEXEDPOLYCURVE). Splitting
    # by newline lost those entities silently - only single-line
    # statements were ever parsed.
    #
    # Bugfix (C6): strip /* … */ comments before tokenising. Some BIM authoring tools'
    # exports embed comments with #N-style references that would otherwise
    # match _LINE_RE and produce false phantom entities.
    #
    # Bugfix (C1): replace '' (doubled apostrophe = escaped quote in
    # STEP-21) with a placeholder before regex tokenisation so apostrophes
    # inside string bodies do not terminate the match prematurely. The
    # placeholder is restored to a single ' by _decode_step_string when
    # individual fields are extracted.
    #
    # Get rid of inline /* */ blocks (multi-line safe).
    content_clean = re.sub(r"/\*.*?\*/", "", content, flags=re.DOTALL)
    # Escape doubled-apostrophes so they survive regex tokenisation.
    content_clean = content_clean.replace("''", _STEP_DOUBLE_QUOTE_PLACEHOLDER)
    entities: dict[int, dict] = {}
    for raw in content_clean.split(";"):
        line = raw.strip()
        if not line.startswith("#"):
            continue
        # The closing ';' is now implicit (we split on it). Re-add for the
        # _LINE_RE pattern below.
        m = _LINE_RE.match(line + ";")
        if m:
            eid = int(m.group(1))
            etype = m.group(2).upper()
            args_str = m.group(3)
            entities[eid] = {
                "id": eid,
                "type": etype,
                "args_raw": args_str,
                "strings": [_decode_step_string(s) for s in _STRING_RE.findall(args_str)],
            }

    logger.info("Parsed %d IFC entities", len(entities))

    # Audit C2 v3 - full ISO 16739-1 §5.4.3 IFCUNITASSIGNMENT parser.
    #
    # The text-fallback used to only PROBE units (flag non-SI files,
    # refuse to roll their numbers into a BOQ).  As of v3.0.2 we
    # actually parse the unit assignment, resolve every per-dimension
    # unit through SI prefixes and IFCMEASUREWITHUNIT conversion
    # factors, and apply the resulting scale table to every IfcQuantity
    # so the output is always in canonical SI.  See _parse_unit_assignment.
    #
    # ``unit_uncertain`` is preserved for back-compat: it's now ``True``
    # iff the file shipped without an IFCUNITASSIGNMENT block at all
    # (legacy BIM authoring tool exporter bug) - in that case we DO fall
    # back to metric defaults per ISO 16739, but downstream callers
    # may still want to flag the file for review.
    unit_ctx = _parse_unit_assignment(entities)
    unit_uncertain = not unit_ctx.had_assignment
    if unit_uncertain:
        logger.warning(
            "IFC text-fallback: file has no IFCUNITASSIGNMENT block. "
            "Falling back to ISO 16739 metric defaults (m, m^2, m^3, kg). "
            "Quantities will be marked unit_uncertain=True."
        )
    elif not unit_ctx.is_canonical:
        logger.info(
            "IFC text-fallback: declared units rescaled to canonical SI (unit_system=%s, length_scale=%.6g)",
            unit_ctx.unit_system,
            unit_ctx.scale_for.get("LENGTHUNIT", 1.0),
        )

    # Extract storeys (IFC2x3 IfcBuildingStorey + IFC4x3 facility parts)
    storeys: dict[int, str] = {}
    for eid, ent in entities.items():
        if ent["type"] in _STOREY_TYPES:
            name = ent["strings"][1] if len(ent["strings"]) > 1 else f"Storey-{eid}"
            storeys[eid] = name

    # Extract spatial containment (IfcRelContainedInSpatialStructure)
    element_to_storey: dict[int, str] = {}
    for ent in entities.values():
        if ent["type"] == "IFCRELCONTAINEDINSPATIALSTRUCTURE":
            # Last arg before closing is the spatial element ref
            refs = re.findall(r"#(\d+)", ent["args_raw"])
            if refs:
                spatial_id = int(refs[-1])
                storey_name = storeys.get(spatial_id, "")
                # All other refs (except first 4 standard args) are contained elements
                for ref_str in refs[:-1]:
                    ref_id = int(ref_str)
                    if ref_id in entities and storey_name:
                        element_to_storey[ref_id] = storey_name

    # Extract building elements
    elements: list[dict[str, Any]] = []
    storeys_set: set[str] = set()
    disciplines_set: set[str] = set()

    quantity_definitions = _quantity_definitions(entities)
    quantity_warnings: list[dict[str, Any]] = []
    for eid, ent in entities.items():
        if ent["type"] in _ELEMENT_TYPES:
            strings = ent["strings"]
            global_id = strings[0] if strings else str(eid)
            name = strings[1] if len(strings) > 1 else ""

            ifc_type = ent["type"]
            discipline = _classify_discipline(ifc_type)
            storey = element_to_storey.get(eid, "")
            simplified_type = _simplify_type(ifc_type)

            if storey:
                storeys_set.add(storey)
            disciplines_set.add(discipline)

            # Extract quantities from related IfcElementQuantity (simplified).
            # Audit C2 - pass the unit context so values are returned in
            # canonical SI (m, m², m³, kg, s) regardless of declared units.
            quantities = _extract_quantities_for_element(
                eid, entities, unit_ctx, quantity_definitions, quantity_warnings
            )
            if len(quantity_warnings) > _MAX_QUANTITY_WARNINGS:
                del quantity_warnings[_MAX_QUANTITY_WARNINGS:]

            geo_hash = hashlib.md5(f"{global_id}:{ifc_type}:{name}".encode()).hexdigest()[:16]

            elements.append(
                {
                    "stable_id": global_id,
                    "element_type": simplified_type,
                    "name": name or simplified_type,
                    "storey": storey or None,
                    "discipline": discipline,
                    "properties": {"ifc_type": ifc_type, "ifc_id": eid},
                    "quantities": quantities,
                    # Audit C2 - propagate the unit-assignment probe result
                    # so downstream code (validation rules, BOQ aggregator,
                    # frontend viewer) can decide whether to trust these
                    # numbers. True when units are not canonical SI metres
                    # OR when no LENGTHUNIT row is declared at all.
                    "unit_uncertain": unit_uncertain,
                    "geometry_hash": geo_hash,
                    # Both bbox and mesh_ref are populated post-loop from the
                    # placeholder COLLADA we generate (node id = "n{index}").
                    "bounding_box": None,
                    "mesh_ref": None,
                }
            )

    # Try to extract real placement coordinates from IFC before generating
    # geometry.  Issue #53: IfcCartesianPoint coordinates are in the file's
    # declared LENGTHUNIT (often millimetres), so they must be rescaled to
    # canonical metres exactly like the IfcQuantity values above, otherwise
    # a mm-authored model's placements come out 1000x too large and the
    # generated bounding box (placement + metre-scale extents) is mangled,
    # breaking viewer framing and any geometry-derived quantity.
    _extract_placements(elements, entities, length_scale=unit_ctx.scale_for.get("LENGTHUNIT", 1.0))

    # Generate simplified COLLADA
    geometry_path = None
    has_geometry = False
    bounding_box = None

    if elements:
        try:
            geometry_path, bounding_box = _generate_collada_boxes(elements, output_dir)
            has_geometry = geometry_path is not None
        except Exception as e:
            logger.warning("COLLADA generation failed: %s", e)

    logger.info(
        "IFC text-parsed: %d elements, %d storeys, %d disciplines",
        len(elements),
        len(storeys_set),
        len(disciplines_set),
    )

    # Classify a zero-element outcome so the router can show a specific message.
    # Prefer the reason cad2data already determined; otherwise derive it from
    # what the text parser saw.  A file that parsed entities but only spatial
    # containers (project / site / building / storey) is legitimately empty of
    # products; a file that parsed nothing at all is a malformed / unreadable
    # STEP payload.
    text_empty_reason: str | None = None
    if not elements:
        if cad_empty_reason:
            text_empty_reason = cad_empty_reason
        elif not entities:
            text_empty_reason = "no_entities"
        elif storeys:
            text_empty_reason = "spatial_only"
        else:
            text_empty_reason = "no_products"

    # Tag every element with `is_placeholder=True` so downstream consumers
    # (frontend viewer, validation rules) can distinguish synthesized boxes
    # from real DDC-converted geometry. This branch is reached ONLY when
    # the DDC cad2data binary is unavailable AND the input is a text-IFC,
    # so every element here has a placeholder bounding box.
    for elem in elements:
        elem["is_placeholder"] = True

    # Audit C2 - surface the resolved unit system + scale table in
    # canonical.metadata.units so the BOQ aggregator, validation
    # rules, and the frontend viewer all see the same authoritative
    # answer.  ``unit_system`` is one of "metric" / "imperial" /
    # "mixed" / "unknown"; ``scale_table`` is the per-dimension
    # multiplier that was applied to extracted quantities (1.0
    # means the source was already in canonical SI).
    metadata_units = {
        "unit_system": unit_ctx.unit_system,
        "had_assignment": unit_ctx.had_assignment,
        "is_canonical": unit_ctx.is_canonical,
        "currency_code": unit_ctx.currency_code,
        "scale_table": dict(unit_ctx.scale_for),
        "label_table": dict(unit_ctx.label_for),
        "canonical_base": dict(_CANONICAL_SI_BASE),
    }

    return {
        "elements": elements,
        "storeys": sorted(storeys_set),
        "disciplines": sorted(disciplines_set),
        "element_count": len(elements),
        "has_geometry": has_geometry,
        "geometry_path": str(geometry_path) if geometry_path else None,
        "bounding_box": bounding_box,
        "geometry_type": "placeholder",
        # Why this conversion produced no elements (None when elements were
        # found).  Read by the bim_hub router to pick a specific zero-element
        # message instead of a generic one.
        "empty_reason": text_empty_reason,
        "raw_row_count": cad_raw_row_count,
        # Zero or negative quantities the file states (not read into the elements).
        "quantity_warnings": quantity_warnings,
        # Top-level quality flag - read by the bim_hub router and copied
        # into BIMModel.metadata_ so the frontend can show a "placeholder
        # geometry" banner without having to inspect every element.
        "geometry_quality": "placeholder",
        # Audit C2 - back-compat flag.  True iff the file shipped
        # without any IFCUNITASSIGNMENT block (legacy exporter bug).
        # The new parser still produces canonical-SI quantities by
        # falling back to ISO 16739 defaults, but downstream consumers
        # may still want to flag the file for human review.
        "unit_uncertain": unit_uncertain,
        # Audit C2 v3 - full parsed unit context surfaced for
        # downstream consumers (frontend viewer label, validation
        # rules, BOQ aggregator).  Schema is documented on
        # canonical.metadata.units in bim_hub/schemas.py.
        "metadata": {
            "units": metadata_units,
        },
    }


# ─── IFC unit-assignment parser (audit C2 v3 - full ISO 16739-1 §5.4.3) ──
#
# Earlier revisions of this module shipped a "probe" that merely flagged
# files with non-SI-metre length units and refused to roll their numbers
# into a BOQ.  That was safe but useless: roughly a third of real-world
# BIM authoring tool exports ship in millimetres or feet and the UI ended up
# rejecting them all.
#
# This rewrite (per ISO 16739-1:2024 §5.4.3) parses IFCUNITASSIGNMENT in
# full, resolves every per-dimension unit through SI prefixes and
# IFCMEASUREWITHUNIT conversion factors, and applies the resulting scale
# table to every IfcQuantity*.  Result: extracted quantities are always
# expressed in canonical SI (m, m², m³, kg, s, rad, J, Pa, Hz) regardless
# of the source file's preference.
#
# The old ``_ifc_units_are_non_si_metres`` probe is kept around for
# backward compatibility (the v3.0.0 regression tests still call it) but
# is now a thin wrapper over the new ``_parse_unit_assignment``.

# IFC unit-type tokens (per ISO 16739-1 IfcUnitEnum + IfcDerivedUnitEnum).
_IFC_UNIT_TYPES: tuple[str, ...] = (
    "LENGTHUNIT",
    "AREAUNIT",
    "VOLUMEUNIT",
    "MASSUNIT",
    "TIMEUNIT",
    "PLANEANGLEUNIT",
    "SOLIDANGLEUNIT",
    # PLANEANGLEUNIT is the spec spelling; ANGLEUNIT is a common shorthand
    # that some exporters (some BIM authoring tools) emit. We accept both.
    "ANGLEUNIT",
    "TEMPERATUREUNIT",
    "THERMODYNAMICTEMPERATUREUNIT",
    "ELECTRICCURRENTUNIT",
    "AMOUNTOFSUBSTANCEUNIT",
    "LUMINOUSINTENSITYUNIT",
    "FREQUENCYUNIT",
    "ENERGYUNIT",
    "FORCEUNIT",
    "PRESSUREUNIT",
    "POWERUNIT",
    # Derived-unit enum values
    "VOLUMETRICFLOWRATEUNIT",
    "MASSDENSITYUNIT",
    "LINEARVELOCITYUNIT",
    "DYNAMICVISCOSITYUNIT",
    "ACCELERATIONUNIT",
    "ANGULARVELOCITYUNIT",
    "MOMENTOFINERTIAUNIT",
    "HEATFLUXDENSITYUNIT",
    "HEATINGVALUEUNIT",
)

# SI prefix multipliers (per ISO 80000-1).  An IfcSIUnit with no Prefix
# token ($) maps to the unity entry under ``""``.
_SI_PREFIX_FACTOR: dict[str, float] = {
    "": 1.0,
    "EXA": 1e18,
    "PETA": 1e15,
    "TERA": 1e12,
    "GIGA": 1e9,
    "MEGA": 1e6,
    "KILO": 1e3,
    "HECTO": 1e2,
    "DECA": 1e1,
    "DECI": 1e-1,
    "CENTI": 1e-2,
    "MILLI": 1e-3,
    "MICRO": 1e-6,
    "NANO": 1e-9,
    "PICO": 1e-12,
    "FEMTO": 1e-15,
    "ATTO": 1e-18,
}

# Imperial / customary conversion factors (canonical SI exponent = 1).
# All values are the conversion factor that turns one source unit into
# the canonical SI base for that dimension:
#   length  → metre              (1 inch = 0.0254 m)
#   area    → square metre       (1 sq ft = 0.09290304 m²)
#   volume  → cubic metre        (1 cu yd = 0.764554857984 m³)
#   mass    → kilogram           (1 lb    = 0.45359237 kg)
#   angle   → radian             (1 deg   = π/180)
#   time    → second             (1 hour  = 3600 s)
#   pressure→ pascal             (1 psi   = 6894.757293168 Pa)
#   energy  → joule              (1 BTU_IT = 1055.05585262 J)
#
# Keys are upper-cased Name fields from IFCCONVERSIONBASEDUNIT (the IFC
# specification fixes these strings - see ISO 16739-1 Table 75-77).
# Aliases (FT vs FOOT, etc.) handle exporter inconsistency.
_CONVERSION_BASED_FACTORS: dict[str, float] = {
    # ── Length ──
    "INCH": 0.0254,
    "INCHES": 0.0254,
    "IN": 0.0254,
    "FOOT": 0.3048,
    "FT": 0.3048,
    "FEET": 0.3048,
    "YARD": 0.9144,
    "YD": 0.9144,
    "MILE": 1609.344,
    "MILES": 1609.344,
    "NAUTICALMILE": 1852.0,
    # ── Area ──
    "SQUAREINCH": 0.00064516,
    "SQUAREFOOT": 0.09290304,
    "SQ FT": 0.09290304,
    "SQFT": 0.09290304,
    "SQUAREYARD": 0.83612736,
    "ACRE": 4046.8564224,
    "SQUAREMILE": 2589988.110336,
    # ── Volume ──
    "CUBICINCH": 0.000016387064,
    "CUBICFOOT": 0.028316846592,
    "CU FT": 0.028316846592,
    "CUFT": 0.028316846592,
    "CUBICYARD": 0.764554857984,
    "CU YD": 0.764554857984,
    "CUYD": 0.764554857984,
    "GALLON": 0.003785411784,  # US liquid gallon
    "USGALLON": 0.003785411784,
    "UKGALLON": 0.00454609,
    "LITRE": 0.001,
    "LITER": 0.001,
    # ── Mass ──
    "POUND": 0.45359237,
    "LB": 0.45359237,
    "LBS": 0.45359237,
    "OUNCE": 0.028349523125,
    "OZ": 0.028349523125,
    "TONNE": 1000.0,
    "TON": 907.18474,  # US short ton (ISO default)
    "STONE": 6.35029318,
    # ── Plane angle ──
    "DEGREE": 0.0174532925199432957692,  # π/180
    "DEG": 0.0174532925199432957692,
    "GRADIAN": 0.0157079632679489661923,  # π/200
    # ── Time ──
    "MINUTE": 60.0,
    "MIN": 60.0,
    "HOUR": 3600.0,
    "HR": 3600.0,
    "DAY": 86400.0,
    "WEEK": 604800.0,
    "YEAR": 31557600.0,  # Julian year (365.25 d)
    # ── Temperature offsets are handled separately; here are scale-only
    # entries used for differences (ΔT). Absolute conversions need a
    # bias term that is dimension-specific and is applied at quantity
    # extraction, not here.
    "FAHRENHEIT": 0.5555555555555556,  # 5/9 (scale only - bias 32 °F → 0 °C handled at extract)
    "RANKINE": 0.5555555555555556,  # 5/9
    # ── Pressure ──
    "PSI": 6894.757293168,
    "POUNDPERSQUAREINCH": 6894.757293168,
    "BAR": 100000.0,
    "ATMOSPHERE": 101325.0,
    "ATM": 101325.0,
    "TORR": 133.322387415,
    "MMHG": 133.322387415,
    # ── Energy ──
    "BTU": 1055.05585262,
    "BRITISHTHERMALUNIT": 1055.05585262,
    "CALORIE": 4.184,
    "CAL": 4.184,
    "KILOCALORIE": 4184.0,
    "KCAL": 4184.0,
    "KILOWATTHOUR": 3600000.0,
    "KWH": 3600000.0,
    # ── Power ──
    "HORSEPOWER": 745.6998715822702,
    "HP": 745.6998715822702,
    # ── Force ──
    "POUNDFORCE": 4.4482216152605,
    "LBF": 4.4482216152605,
    "KIP": 4448.2216152605,
}

# Map an IfcUnitEnum token to a tuple of (BOQ-relevant SI base unit, …)
# we report as the canonical destination so the metadata block can label
# what the scale-table is converting INTO.
_CANONICAL_SI_BASE: dict[str, str] = {
    "LENGTHUNIT": "m",
    "AREAUNIT": "m^2",
    "VOLUMEUNIT": "m^3",
    "MASSUNIT": "kg",
    "TIMEUNIT": "s",
    "PLANEANGLEUNIT": "rad",
    "ANGLEUNIT": "rad",
    "SOLIDANGLEUNIT": "sr",
    "TEMPERATUREUNIT": "K",
    "THERMODYNAMICTEMPERATUREUNIT": "K",
    "FREQUENCYUNIT": "Hz",
    "ENERGYUNIT": "J",
    "FORCEUNIT": "N",
    "PRESSUREUNIT": "Pa",
    "POWERUNIT": "W",
    "ELECTRICCURRENTUNIT": "A",
    "LUMINOUSINTENSITYUNIT": "cd",
    "AMOUNTOFSUBSTANCEUNIT": "mol",
    "MASSDENSITYUNIT": "kg/m^3",
    "LINEARVELOCITYUNIT": "m/s",
    "ACCELERATIONUNIT": "m/s^2",
    "ANGULARVELOCITYUNIT": "rad/s",
    "VOLUMETRICFLOWRATEUNIT": "m^3/s",
    "DYNAMICVISCOSITYUNIT": "Pa.s",
    "HEATFLUXDENSITYUNIT": "W/m^2",
}

# IFCQUANTITY* → IfcUnitEnum dimension lookup.  Drives which scale we
# apply when rolling a value into the canonical element output.
_QUANTITY_KIND_TO_UNIT: dict[str, str] = {
    "IFCQUANTITYLENGTH": "LENGTHUNIT",
    "IFCQUANTITYAREA": "AREAUNIT",
    "IFCQUANTITYVOLUME": "VOLUMEUNIT",
    "IFCQUANTITYWEIGHT": "MASSUNIT",
    "IFCQUANTITYTIME": "TIMEUNIT",
    "IFCQUANTITYCOUNT": "",  # dimensionless - no scale
    "IFCQUANTITYNUMBER": "",
}


def _step_args_top_level(args_raw: str) -> list[str]:
    """Split a STEP-21 argument list at top-level commas only.

    Commas inside (…) sets, '…' string literals, or .…. enum tokens
    must NOT split.  Returns the raw argument tokens with surrounding
    whitespace stripped but otherwise untouched (so callers can still
    inspect the original ``#42`` ref / ``.METRE.`` enum / ``'INCH'``
    string form).
    """
    out: list[str] = []
    depth = 0
    in_string = False
    buf: list[str] = []
    i = 0
    n = len(args_raw)
    while i < n:
        ch = args_raw[i]
        if in_string:
            buf.append(ch)
            if ch == "'":
                # STEP-21 escapes single quotes by doubling (the doubled-
                # apostrophe placeholder has already been substituted in
                # by the caller, so a lone ' here truly closes the literal).
                in_string = False
        else:
            if ch == "'":
                in_string = True
                buf.append(ch)
            elif ch == "(":
                depth += 1
                buf.append(ch)
            elif ch == ")":
                depth -= 1
                buf.append(ch)
            elif ch == "," and depth == 0:
                out.append("".join(buf).strip())
                buf.clear()
            else:
                buf.append(ch)
        i += 1
    if buf:
        out.append("".join(buf).strip())
    return out


def _resolve_ifc_si_unit(ent: dict[str, Any]) -> tuple[str, float, str] | None:
    """Resolve an IFCSIUNIT entity into ``(unit_type, scale, label)``.

    Returns ``None`` when the entity is malformed (no Name token, etc.) so
    the caller can fall back to defaults.  ``scale`` is the multiplier
    that converts a value expressed in this unit into the canonical SI
    base for the same dimension (so KILOMETRE → 1000.0).

    IfcSIUnit signature (ISO 16739-1 §8.10.3.4):
        IfcSIUnit(Dimensions, UnitType, Prefix, Name)
    """
    parts = _step_args_top_level(ent["args_raw"])
    if len(parts) < 4:
        return None
    unit_type_raw = parts[1].strip().strip(".").upper()
    prefix_raw = parts[2].strip()
    name_raw = parts[3].strip().strip(".").upper()
    # Unity prefix is encoded as '$' (or '*' on legacy exporters).
    if prefix_raw in ("$", "*", ""):
        prefix_name = ""
    else:
        prefix_name = prefix_raw.strip(".").upper()
    prefix_factor = _SI_PREFIX_FACTOR.get(prefix_name)
    if prefix_factor is None:
        # Unknown prefix → treat as unity but log; better than crashing.
        logger.debug("Unknown SI prefix %r - assuming unity", prefix_name)
        prefix_factor = 1.0
    # Dimensional scaling: for AREAUNIT the prefix applies to the LENGTH
    # part inside the area, so the area scale is prefix^2; for VOLUMEUNIT
    # it's prefix^3.  This is the rule that turns MILLI+SQUARE_METRE into
    # 1e-6 (mm² → m²) and MILLI+CUBIC_METRE into 1e-9 (mm³ → m³).
    exponent = 1
    if name_raw in ("SQUARE_METRE", "SQUAREMETRE"):
        exponent = 2
    elif name_raw in ("CUBIC_METRE", "CUBICMETRE"):
        exponent = 3
    scale = prefix_factor**exponent
    label_prefix = prefix_name.lower() if prefix_name else ""
    label = f"{label_prefix}{name_raw.lower().replace('_', '')}"
    return unit_type_raw, scale, label


def _resolve_measure_with_unit(
    ent: dict[str, Any],
    entities: dict[int, dict],
    seen: set[int],
) -> float | None:
    """Read an IFCMEASUREWITHUNIT and return its numeric value times the
    referenced unit's own scale.

    Signature: IfcMeasureWithUnit(ValueComponent, UnitComponent)
    ``ValueComponent`` is a typed measure such as ``IFCLENGTHMEASURE(0.0254)``;
    ``UnitComponent`` is a #ref to an IFCSIUNIT or another IFCCONVERSIONBASEDUNIT.

    Returns ``None`` for malformed entities so callers can default.
    """
    parts = _step_args_top_level(ent["args_raw"])
    if len(parts) < 2:
        return None
    value_part = parts[0]
    unit_part = parts[1]

    # Pull the first numeric literal out of the value part. The typed
    # wrapper (``IFCLENGTHMEASURE(0.0254)``) parses identically.
    val_match = re.search(r"-?\d+(?:\.\d+)?(?:[Ee][+-]?\d+)?", value_part)
    if not val_match:
        return None
    try:
        value = float(val_match.group(0))
    except ValueError:
        return None

    # Resolve the unit reference recursively.  When unit_part is not a
    # #ref the value is taken as already in canonical SI.
    ref_match = re.search(r"#(\d+)", unit_part)
    unit_scale = 1.0
    if ref_match:
        ref_id = int(ref_match.group(1))
        ref_ent = entities.get(ref_id)
        if ref_ent and ref_id not in seen:
            seen.add(ref_id)
            t = ref_ent["type"]
            if t == "IFCSIUNIT":
                resolved = _resolve_ifc_si_unit(ref_ent)
                if resolved:
                    unit_scale = resolved[1]
            elif t == "IFCCONVERSIONBASEDUNIT":
                cb = _resolve_conversion_based_unit(ref_ent, entities, seen)
                if cb is not None:
                    unit_scale = cb[1]
    return value * unit_scale


def _resolve_conversion_based_unit(
    ent: dict[str, Any],
    entities: dict[int, dict],
    seen: set[int],
) -> tuple[str, float, str] | None:
    """Resolve an IFCCONVERSIONBASEDUNIT into ``(unit_type, scale, label)``.

    Signature (IFC4): IfcConversionBasedUnit(Dimensions, UnitType, Name,
    ConversionFactor).  ConversionFactor is a #ref to an
    IFCMEASUREWITHUNIT giving the equivalent in another (typically SI)
    unit.  Chained conversion-based units (referencing other
    conversion-based units) are dereferenced recursively via ``seen`` to
    guard against pathological cycles.
    """
    parts = _step_args_top_level(ent["args_raw"])
    if len(parts) < 4:
        return None
    unit_type_raw = parts[1].strip().strip(".").upper()
    name_raw = parts[2].strip().strip("'").upper()
    conv_part = parts[3]

    # The conversion factor is normally a #ref → IFCMEASUREWITHUNIT.
    ref_match = re.search(r"#(\d+)", conv_part)
    scale: float | None = None
    if ref_match:
        ref_id = int(ref_match.group(1))
        ref_ent = entities.get(ref_id)
        if ref_ent and ref_id not in seen:
            seen.add(ref_id)
            if ref_ent["type"] == "IFCMEASUREWITHUNIT":
                scale = _resolve_measure_with_unit(ref_ent, entities, seen)

    # Fall back to the hard-coded customary-unit table when the IFC
    # writer omitted or mangled the conversion factor.  Real-world IFC
    # files from some BIM authoring tools ship with the Name field but a
    # null conversion factor, expecting consumers to know the value.
    if scale is None or scale <= 0:
        normalised = name_raw.replace(" ", "").replace("_", "").upper()
        scale = _CONVERSION_BASED_FACTORS.get(normalised)
    if scale is None or scale <= 0:
        logger.debug(
            "Unresolvable IFCCONVERSIONBASEDUNIT %r - assuming SI canonical",
            name_raw,
        )
        scale = 1.0

    return unit_type_raw, scale, name_raw.lower()


def _resolve_derived_unit(
    ent: dict[str, Any],
    entities: dict[int, dict],
    seen: set[int],
) -> tuple[str, float, str] | None:
    """Resolve an IFCDERIVEDUNIT into ``(unit_type, scale, label)``.

    Signature: IfcDerivedUnit(Elements, UnitType, UserDefinedType?, Name?)
    Elements is a SET of IfcDerivedUnitElement, each carrying
    (Unit=#ref, Exponent=int).  The composite scale is the product of
    each element's own scale raised to its exponent - so for ``m³/h``
    (CubicMetre^+1, Hour^-1) we end up with 1.0 * (3600)^-1 = 1/3600.
    """
    parts = _step_args_top_level(ent["args_raw"])
    if len(parts) < 2:
        return None
    set_match = re.search(r"\((.*)\)", parts[0])
    if not set_match:
        return None
    elem_refs = [int(x) for x in re.findall(r"#(\d+)", set_match.group(1))]
    unit_type_raw = parts[1].strip().strip(".").upper()

    composite_scale = 1.0
    label_pieces: list[str] = []
    for elem_id in elem_refs:
        elem = entities.get(elem_id)
        if not elem or elem["type"] != "IFCDERIVEDUNITELEMENT":
            continue
        ep = _step_args_top_level(elem["args_raw"])
        if len(ep) < 2:
            continue
        unit_ref = re.search(r"#(\d+)", ep[0])
        try:
            exponent = int(ep[1])
        except ValueError:
            continue
        if not unit_ref:
            continue
        ref_id = int(unit_ref.group(1))
        ref_ent = entities.get(ref_id)
        if not ref_ent or ref_id in seen:
            continue
        seen.add(ref_id)
        unit_scale: float | None = None
        unit_label = ""
        if ref_ent["type"] == "IFCSIUNIT":
            r = _resolve_ifc_si_unit(ref_ent)
            if r:
                unit_scale = r[1]
                unit_label = r[2]
        elif ref_ent["type"] == "IFCCONVERSIONBASEDUNIT":
            r = _resolve_conversion_based_unit(ref_ent, entities, seen)
            if r:
                unit_scale = r[1]
                unit_label = r[2]
        elif ref_ent["type"] == "IFCDERIVEDUNIT":
            r = _resolve_derived_unit(ref_ent, entities, seen)
            if r:
                unit_scale = r[1]
                unit_label = r[2]
        if unit_scale is None or unit_scale <= 0:
            continue
        composite_scale *= unit_scale**exponent
        sign = "" if exponent >= 0 else "-"
        label_pieces.append(f"{unit_label}^{sign}{abs(exponent)}")

    return unit_type_raw, composite_scale, "*".join(label_pieces) or "derived"


def _resolve_monetary_unit(ent: dict[str, Any]) -> tuple[str, float, str] | None:
    """Resolve an IFCMONETARYUNIT - currency code only, no scale.

    Signature (IFC4+): IfcMonetaryUnit(Currency)
    Legacy IFC2x3 used IfcMonetaryUnit(Currency=enum).  We extract the
    currency code string and report scale=1.0 because the canonical SI
    base for money is "the value as written" - currency conversion is
    out of scope for this parser.
    """
    parts = _step_args_top_level(ent["args_raw"])
    if not parts:
        return None
    code = parts[0].strip().strip("'").strip(".").upper()
    return "MONETARYUNIT", 1.0, code


class UnitContext:
    """Parsed view of an IFC file's IFCUNITASSIGNMENT block.

    Attributes:
        scale_for: {unit_type → multiplier to canonical SI}
        label_for: {unit_type → human-readable unit name}
        unit_system: "metric" | "imperial" | "mixed" | "unknown"
        currency_code: ISO 4217 currency code from IfcMonetaryUnit, if any
        is_canonical: True iff every unit in scale_for has scale=1.0
                      AND there are no non-metric units. UI uses this to
                      decide whether to display a "values rescaled" hint.
        had_assignment: True iff the file declared a non-empty
                        IFCUNITASSIGNMENT (vs falling back to defaults).
    """

    __slots__ = (
        "scale_for",
        "label_for",
        "unit_system",
        "currency_code",
        "is_canonical",
        "had_assignment",
    )

    def __init__(self) -> None:
        # Default scale = 1.0 (canonical SI) for every dimension we know
        # how to handle. When the IFC declares a unit we overwrite the
        # entry; when it doesn't we keep the SI default (ISO 16739-1
        # §5.4.3 explicitly says "metric SI" is the default).
        self.scale_for: dict[str, float] = dict.fromkeys(_IFC_UNIT_TYPES, 1.0)
        self.label_for: dict[str, str] = {
            "LENGTHUNIT": "metre",
            "AREAUNIT": "squaremetre",
            "VOLUMEUNIT": "cubicmetre",
            "MASSUNIT": "kilogram",
            "TIMEUNIT": "second",
            "PLANEANGLEUNIT": "radian",
            "ANGLEUNIT": "radian",
            "FREQUENCYUNIT": "hertz",
            "ENERGYUNIT": "joule",
            "PRESSUREUNIT": "pascal",
            "POWERUNIT": "watt",
            "FORCEUNIT": "newton",
        }
        self.unit_system: str = "metric"
        self.currency_code: str | None = None
        self.is_canonical: bool = True
        self.had_assignment: bool = False

    def scale(self, quantity_kind: str) -> float:
        """Return the canonical-SI scale for an IFCQUANTITY* entity type."""
        unit_type = _QUANTITY_KIND_TO_UNIT.get(quantity_kind.upper(), "")
        if not unit_type:
            return 1.0
        return self.scale_for.get(unit_type, 1.0)


def _parse_unit_assignment(entities: dict[int, dict]) -> UnitContext:
    """Build a UnitContext from a parsed IFC entity table.

    Walks every IFCUNITASSIGNMENT (there may be multiple - IFC4 attaches
    them via IfcContext.UnitsInContext; legacy IFC2x3 via
    IfcProject.UnitsInContext) and resolves each referenced unit entity.
    When no IFCUNITASSIGNMENT is found we fall back to ISO 16739-1
    metric defaults so legacy files without an explicit block still
    parse correctly.

    The result is always a non-empty UnitContext - callers don't need
    to guard against ``None``.
    """
    ctx = UnitContext()

    # Collect every unit ref mentioned by every IFCUNITASSIGNMENT block.
    unit_refs: set[int] = set()
    for ent in entities.values():
        if ent["type"] != "IFCUNITASSIGNMENT":
            continue
        ctx.had_assignment = True
        # Args is a single set literal: ((#1, #2, …)).
        for m in re.findall(r"#(\d+)", ent["args_raw"]):
            unit_refs.add(int(m))

    # Some exporters (some BIM authoring tools) emit no IFCUNITASSIGNMENT and
    # expect consumers to default to metric.  We honour that.
    if not unit_refs:
        # Still walk standalone IFCSIUNIT entities so we pick up
        # any explicit declarations (some BIM authoring tool exports define units
        # without bundling them into an assignment block).
        for ent in entities.values():
            if ent["type"] != "IFCSIUNIT":
                continue
            resolved = _resolve_ifc_si_unit(ent)
            if resolved:
                ctx.scale_for[resolved[0]] = resolved[1]
                ctx.label_for[resolved[0]] = resolved[2]
        # No assignment block = fall back to metric defaults.
        return ctx

    saw_imperial = False
    saw_metric = False
    for ref_id in unit_refs:
        ent = entities.get(ref_id)
        if not ent:
            continue
        t = ent["type"]
        seen: set[int] = {ref_id}
        if t == "IFCSIUNIT":
            r = _resolve_ifc_si_unit(ent)
            if r:
                ctx.scale_for[r[0]] = r[1]
                ctx.label_for[r[0]] = r[2]
                saw_metric = True
                if r[1] != 1.0:
                    ctx.is_canonical = False
        elif t == "IFCCONVERSIONBASEDUNIT":
            r = _resolve_conversion_based_unit(ent, entities, seen)
            if r:
                ctx.scale_for[r[0]] = r[1]
                ctx.label_for[r[0]] = r[2]
                ctx.is_canonical = False
                saw_imperial = True
        elif t == "IFCDERIVEDUNIT":
            r = _resolve_derived_unit(ent, entities, seen)
            if r:
                ctx.scale_for[r[0]] = r[1]
                ctx.label_for[r[0]] = r[2]
                if r[1] != 1.0:
                    ctx.is_canonical = False
        elif t == "IFCMONETARYUNIT":
            r = _resolve_monetary_unit(ent)
            if r:
                ctx.currency_code = r[2]
        else:
            # Some exporters reference IFCCONTEXTDEPENDENTUNIT here.
            # We don't have a scale for those (definition is opaque),
            # but we record the existence so is_canonical drops.
            ctx.is_canonical = False

    if saw_imperial and saw_metric:
        ctx.unit_system = "mixed"
    elif saw_imperial:
        ctx.unit_system = "imperial"
    else:
        # Pure SI (any prefix) OR no recognised units at all → metric default.
        ctx.unit_system = "metric"
    return ctx


def _ifc_units_are_non_si_metres(entities: dict[int, dict]) -> bool:
    """Return True iff the IFC's length unit is anything other than SI metres.

    Backward-compatibility shim.  Older regression tests called this to
    obtain a single boolean "is the LENGTHUNIT non-canonical?" answer.
    The current parser computes a full UnitContext but we keep the
    helper for those tests - it now just inspects the context's
    LENGTHUNIT scale.

    Probe shape (IFC2x3 + IFC4 + IFC4x3 all use the same):

        #N= IFCSIUNIT($,.LENGTHUNIT.,$,.METRE.);            ← SI metres → False
        #N= IFCSIUNIT($,.LENGTHUNIT.,.MILLI.,.METRE.);      ← mm        → True
        #N= IFCCONVERSIONBASEDUNIT(...,.LENGTHUNIT.,'INCH',...);  ← imp  → True

    Behaviour preserved from v3.0.0:
      * Returns ``True`` when a non-SI length unit is declared.
      * Returns ``True`` when no IFCSIUNIT / IFCCONVERSIONBASEDUNIT row
        mentions LENGTHUNIT at all (conservative - exporter bug).
      * Returns ``True`` if BOTH an SI metre row AND a conversion-based
        length unit are declared (mixed-unit file is suspicious).
    """
    found_si_metre = False
    found_other = False
    for ent in entities.values():
        if ent["type"] not in ("IFCSIUNIT", "IFCCONVERSIONBASEDUNIT"):
            continue
        args_raw = ent["args_raw"].upper()
        if "LENGTHUNIT" not in args_raw:
            continue
        if ent["type"] == "IFCSIUNIT":
            # IFCSIUNIT(Dimensions, UnitType, Prefix, Name).
            # SI-metre = no prefix ($) + METRE.
            #
            # Splitting by ',' is approximate (we ignore parenthesised
            # sub-arguments) but for IFCSIUNIT every positional arg is
            # atomic so the simple split is safe.
            parts = [p.strip() for p in args_raw.split(",")]
            # Find the prefix arg - it's the one right before .METRE.
            # The canonical SI-metre row is:
            #   ($,.LENGTHUNIT.,$,.METRE.)
            # Anything with a non-$ prefix (MILLI, CENTI, …) is NOT
            # canonical SI-metre even though the name is still METRE.
            is_metre = ".METRE." in args_raw
            # Walk parts to find ".LENGTHUNIT." then take the next
            # positional element as the prefix.
            prefix: str | None = None
            for i, p in enumerate(parts):
                if ".LENGTHUNIT." in p and i + 1 < len(parts):
                    prefix = parts[i + 1]
                    break
            if is_metre and prefix == "$":
                found_si_metre = True
            else:
                found_other = True
        else:
            # IFCCONVERSIONBASEDUNIT is by definition non-SI (inch, ft, …).
            found_other = True
    if found_si_metre and not found_other:
        return False
    if found_other:
        return True
    # No length unit declared at all → conservative "uncertain".
    return True


_MAX_QUANTITY_WARNINGS = 500


class _QuantityIndex(NamedTuple):
    """IfcElementQuantity set ids per element: its own, and those of its type."""

    own: dict[int, list[int]]
    by_type: dict[int, list[int]]


def quantity_warning_metadata(result: dict[str, Any]) -> dict[str, Any]:
    """The ``quantity_warnings`` of a processing result, as the model metadata carries them."""
    found = result.get("quantity_warnings") or []
    return {"quantity_warnings": list(found)[:_MAX_QUANTITY_WARNINGS]} if found else {}


def _quantity_definitions(entities: dict[int, dict]) -> _QuantityIndex:
    """Element id -> ids of the IfcElementQuantity sets related to it, in file order.

    Built once per file: scanning every relationship for every element made the
    text parser quadratic, which a model with tens of thousands of elements
    does not survive. ``by_type`` holds the sets listed in the HasPropertySets of
    the element's IfcRelDefinesByType type.
    """
    own: dict[int, list[int]] = {}
    by_type: dict[int, list[int]] = {}
    for ent in entities.values():
        kind = ent["type"]
        if kind not in ("IFCRELDEFINESBYPROPERTIES", "IFCRELDEFINESBYTYPE"):
            continue
        # (GlobalId, OwnerHistory, Name, Description, RelatedObjects=(#a,#b,...),
        # RelatingPropertyDefinition / RelatingType=#z). The related objects live
        # INSIDE the parenthesised list (an OwnerHistory id can collide with an
        # element id); the relating entity is the last ref.
        args_raw = ent["args_raw"]
        set_match = re.search(r"\(([^()]*)\)\s*,\s*#\d+\s*$", args_raw)
        related_ids: list[int] = []
        if set_match:
            related_ids = [int(x) for x in re.findall(r"#(\d+)", set_match.group(1))]
        all_refs = re.findall(r"#(\d+)", args_raw)
        if not related_ids:
            # A single related object written without the list: skip OwnerHistory.
            related_ids = [int(x) for x in all_refs[2:-1]]
        if not all_refs:
            continue
        relating = entities.get(int(all_refs[-1]))
        if not relating:
            continue
        if kind == "IFCRELDEFINESBYPROPERTIES":
            if relating["type"] != "IFCELEMENTQUANTITY":
                continue
            pdef_ids = [int(all_refs[-1])]
            target = own
        else:
            pdef_ids = [
                int(ref)
                for ref in re.findall(r"#(\d+)", relating["args_raw"])
                if entities.get(int(ref), {}).get("type") == "IFCELEMENTQUANTITY"
            ]
            target = by_type
        for related in related_ids:
            target.setdefault(related, []).extend(pdef_ids)
    return _QuantityIndex(own, by_type)


def _extract_quantities_for_element(
    element_id: int,
    entities: dict[int, dict],
    unit_ctx: UnitContext | None = None,
    quantity_definitions: _QuantityIndex | None = None,
    warnings: list[dict[str, Any]] | None = None,
) -> dict[str, float]:
    """Try to find quantities related to an element via IfcRelDefinesByProperties.

    When ``unit_ctx`` is supplied each extracted IfcQuantity value is
    multiplied by the scale appropriate to its dimension (length /
    area / volume / mass / time) so the output is always in canonical
    SI metres / square metres / cubic metres / kilograms / seconds.
    Callers that pass ``None`` get the raw IFC value (used by the
    legacy regression tests that build entities by hand).

    Each IfcElementQuantity set is read on its own and merged by
    :func:`_merge_quantity_sets`, so a foreign set never overwrites the
    element's own base quantities. Sets of the element's type (IfcRelDefinesByType)
    fill what the element does not state itself; the element's value wins.

    A quantity of zero or below is left out of the result and, when ``warnings``
    is given, listed there with its set and value, so a missing figure can be told
    from a model that never had one.
    """
    index = quantity_definitions if quantity_definitions is not None else _quantity_definitions(entities)
    element = entities.get(element_id)
    ifc_class = element["type"] if element else ""

    def read(pdef_ids: list[int], origin: str) -> dict[str, float]:
        sets: list[tuple[str, dict[str, float]]] = []
        for pdef_id in pdef_ids:
            pdef = entities[pdef_id]
            # IFCELEMENTQUANTITY args: (GlobalId, OwnerHistory, Name,
            # Description, MethodOfMeasurement, Quantities=(#q1, #q2, ...))
            name_match = re.match(r"\s*'[^']*'\s*,\s*(?:#\d+|\$)\s*,\s*'([^']*)'", pdef["args_raw"])
            set_name = name_match.group(1) if name_match else f"#{pdef_id}"
            quantities: dict[str, float] = {}
            sets.append((set_name, quantities))
            for qr in re.findall(r"#(\d+)", pdef["args_raw"]):
                q_ent = entities.get(int(qr))
                if not q_ent or q_ent["type"] not in _QUANTITY_ENTITY_TYPES:
                    continue
                q_strings = q_ent["strings"]
                q_name = q_strings[0] if q_strings else "unknown"
                # Strip #N references (an area of #5 is not 5) and quoted text (an
                # IFC4 Formula 'L*2.5' or a digit in the name is not the value);
                # the measure is the last number left.
                args_clean = re.sub(r"'(?:[^']|'')*'", "", re.sub(r"#\d+", "", q_ent["args_raw"]))
                nums = re.findall(r"-?\d+\.?\d*(?:[Ee][+-]?\d+)?", args_clean)
                if not nums:
                    continue
                try:
                    val = float(nums[-1])
                except ValueError:
                    continue
                if val <= 0:
                    if warnings is not None:
                        warnings.append(
                            {
                                "element_id": element_id,
                                "set": set_name,
                                "quantity": q_name,
                                "value": val,
                                "origin": origin,
                                "reason": "zero" if val == 0 else "negative",
                            }
                        )
                    continue
                # Audit C2: canonical SI whatever unit the file declares; unit_ctx
                # is None for tests that build entities by hand.
                scale = unit_ctx.scale(q_ent["type"]) if unit_ctx else 1.0
                quantities[q_name] = val * scale
        return _merge_quantity_sets([(n, v) for n, v in sets if v], ifc_class)

    from_type = read(index.by_type.get(element_id, []), "type") if element_id in index.by_type else {}
    own = read(index.own.get(element_id, []), "element")
    return {**from_type, **own}


_QUANTITY_ENTITY_TYPES = frozenset(
    {
        "IFCQUANTITYLENGTH",
        "IFCQUANTITYAREA",
        "IFCQUANTITYVOLUME",
        "IFCQUANTITYWEIGHT",
        "IFCQUANTITYCOUNT",
        "IFCQUANTITYTIME",
        "IFCQUANTITYNUMBER",
    }
)


def _classify_discipline(ifc_type: str) -> str:
    """Classify IFC type into a discipline."""
    t = ifc_type.lower()
    # Check architecture first - curtainwall contains "wall" so must precede structural
    if any(x in t for x in ["door", "window", "curtainwall", "covering", "furnishing"]):
        return "architecture"
    # Revit display names ("Structural Framing", "Curtain Wall Mullions", "Pipe Fittings", ...).
    if any(x in t for x in ["curtain", "furniture", "ceiling", "casework", "room", "generic model", "wall sweep"]):
        return "architecture"
    # IfcDeepFoundation (IFC 4.3) is geotechnical civil work; the Revit "foundation" match below would take it.
    if "deepfoundation" in t:
        return "civil"
    if any(x in t for x in ["structural", "foundation", "framing", "floor", "rebar", "slab edge"]):
        return "structural"
    if any(
        x in t
        for x in ["fixture", "equipment", "sprinkler", "conduit", "fitting", "air terminal", "lighting", "mep space"]
    ):
        return "mep"
    if any(x in t for x in ["topography", "planting", "parking", "building pad", "entourage"]):
        return "civil"
    if any(
        x in t
        for x in [
            "wall",
            "slab",
            "column",
            "beam",
            "footing",
            "pile",
            "stair",
            "railing",
            "roof",
            "plate",
            "member",
            "tendon",
            "bearing",
        ]
    ):
        return "structural"
    if any(
        x in t
        for x in [
            "flow",
            "distribution",
            "pipe",
            "duct",
            "cable",
            "terminal",
            "lightfixture",
            "sanitary",
            "spaceheater",
            "junctionbox",
            "energyconversion",
        ]
    ):
        return "mep"
    if any(
        x in t
        for x in [
            "alignment",
            "road",
            "railway",
            "bridge",
            "pavement",
            "kerb",
            "course",
            "earthworks",
            "civil",
            "facility",
            "geographic",
            "geotechnic",
            "caisson",
            "deepfoundation",
            "surfacefeature",
            "transport",
            "reinforcedsoil",
        ]
    ):
        return "civil"
    if "space" in t:
        return "architecture"
    return "other"


_TYPE_DISPLAY_MAP: dict[str, str] = {
    "IFCWALLSTANDARDCASE": "Wall",
    "IFCBUILDINGELEMENTPROXY": "Generic Element",
    "IFCALIGNMENT": "Alignment",
    "IFCALIGNMENTHORIZONTAL": "Horizontal Alignment",
    "IFCALIGNMENTVERTICAL": "Vertical Alignment",
    "IFCALIGNMENTSEGMENT": "Alignment Segment",
    "IFCALIGNMENTCANT": "Alignment Cant",
    "IFCBRIDGE": "Bridge",
    "IFCBRIDGEPART": "Bridge Part",
    "IFCROAD": "Road",
    "IFCROADPART": "Road Part",
    "IFCRAILWAY": "Railway",
    "IFCRAILWAYPART": "Railway Part",
    "IFCPAVEMENT": "Pavement",
    "IFCKERB": "Kerb",
    "IFCCOURSE": "Course",
    "IFCEARTHWORKSFILL": "Earthworks Fill",
    "IFCEARTHWORKSCUT": "Earthworks Cut",
    "IFCEARTHWORKSELEMENT": "Earthworks Element",
    "IFCREINFORCEDSOIL": "Reinforced Soil",
    "IFCGEOTECHNICELEMENT": "Geotechnic Element",
    "IFCGEOTECHNICSTRATUM": "Geotechnic Stratum",
    "IFCDEEPFOUNDATION": "Deep Foundation",
    "IFCCAISSONFOOTING": "Caisson Footing",
    "IFCBEARING": "Bearing",
    "IFCTENDON": "Tendon",
    "IFCTENDONANCHOR": "Tendon Anchor",
    "IFCTENDONCONDUIT": "Tendon Conduit",
    "IFCSURFACEFEATURE": "Surface Feature",
    "IFCCIVILELEMENT": "Civil Element",
    "IFCGEOGRAPHICELEMENT": "Geographic Element",
    "IFCFACILITY": "Facility",
    "IFCFACILITYPART": "Facility Part",
}


def _simplify_type(ifc_type: str) -> str:
    """Simplify IFC type name for display."""
    up = ifc_type.upper()
    if up in _TYPE_DISPLAY_MAP:
        return _TYPE_DISPLAY_MAP[up]
    return ifc_type.replace("IFC", "").title()


def _extract_placements(
    elements: list[dict[str, Any]],
    entities: dict[int, dict],
    length_scale: float = 1.0,
) -> None:
    """Try to extract real XYZ placement coordinates from IFC entities.

    Parses ``IfcLocalPlacement → IfcAxis2Placement3D → IfcCartesianPoint``
    and stores the result in ``elem["_placement"]`` as ``(x, y, z)``.
    Elements without recoverable placement keep ``_placement = None``.

    Args:
        elements: Parsed element dicts; mutated in place with ``_placement``.
        entities: The full parsed IFC entity table.
        length_scale: Multiplier that converts the file's declared LENGTHUNIT
            into canonical metres (e.g. ``0.001`` for a millimetre model,
            ``0.3048`` for feet, ``1.0`` for SI metres). Issue #53:
            IfcCartesianPoint coordinates are expressed in this unit, so we
            apply the scale at read time to keep every exported coordinate in
            metres, consistent with the IfcQuantity rescaling done by
            ``_extract_quantities_for_element``.
    """
    # Build map: element_ifc_id → placement ref. Coordinates are rescaled to
    # canonical metres as they are read (see ``length_scale`` above).
    placement_map: dict[int, tuple[float, float, float]] = {}

    for eid, ent in entities.items():
        if ent["type"] == "IFCCARTESIANPOINT":
            nums = re.findall(r"[-\d.]+(?:E[+-]?\d+)?", ent["args_raw"])
            if len(nums) >= 3:
                try:
                    placement_map[eid] = (
                        float(nums[0]) * length_scale,
                        float(nums[1]) * length_scale,
                        float(nums[2]) * length_scale,
                    )
                except ValueError as exc:
                    logger.debug(
                        "IFC placement skipped: malformed 3D coordinate at #%d (%r): %s",
                        eid,
                        nums[:3],
                        exc,
                    )
            elif len(nums) == 2:
                try:
                    placement_map[eid] = (
                        float(nums[0]) * length_scale,
                        float(nums[1]) * length_scale,
                        0.0,
                    )
                except ValueError as exc:
                    logger.debug(
                        "IFC placement skipped: malformed 2D coordinate at #%d (%r): %s",
                        eid,
                        nums[:2],
                        exc,
                    )

    # Build IfcAxis2Placement3D → location point
    axis_to_point: dict[int, tuple[float, float, float]] = {}
    for eid, ent in entities.items():
        if ent["type"] in ("IFCAXIS2PLACEMENT3D", "IFCAXIS2PLACEMENT2D"):
            refs = re.findall(r"#(\d+)", ent["args_raw"])
            if refs:
                pt_id = int(refs[0])
                if pt_id in placement_map:
                    axis_to_point[eid] = placement_map[pt_id]

    # Build IfcLocalPlacement → resolved point (simplified: only direct placements)
    local_placement_pt: dict[int, tuple[float, float, float]] = {}
    for eid, ent in entities.items():
        if ent["type"] == "IFCLOCALPLACEMENT":
            refs = re.findall(r"#(\d+)", ent["args_raw"])
            for ref_str in refs:
                ref_id = int(ref_str)
                if ref_id in axis_to_point:
                    local_placement_pt[eid] = axis_to_point[ref_id]
                    break

    # Map elements to their placements via ObjectPlacement ref (typically #N in arg index 5)
    for elem in elements:
        ifc_id = elem.get("properties", {}).get("ifc_id")
        if ifc_id is None:
            elem["_placement"] = None
            continue

        ent = entities.get(ifc_id)
        if not ent:
            elem["_placement"] = None
            continue

        # The ObjectPlacement reference is typically the 6th arg in IFC entity definition.
        # We look for any ref that points to a known IfcLocalPlacement.
        refs = re.findall(r"#(\d+)", ent["args_raw"])
        placed = False
        for ref_str in refs:
            ref_id = int(ref_str)
            if ref_id in local_placement_pt:
                elem["_placement"] = local_placement_pt[ref_id]
                placed = True
                break
        if not placed:
            elem["_placement"] = None

    placed_count = sum(1 for e in elements if e.get("_placement") is not None)
    logger.info("Placement extraction: %d/%d elements have coordinates", placed_count, len(elements))


def _assign_logical_grid_positions(elements: list[dict[str, Any]]) -> None:
    """Assign logical XYZ positions so placeholder boxes form a building-like layout.

    Layout rules:
    - **Z axis** = storey height.  Each storey is stacked vertically at
      ``storey_index * STOREY_HEIGHT``.  Elements without a storey go to Z=0.
    - **Y axis** = discipline lane.  Each discipline (structural, architecture,
      MEP, civil, other) occupies its own Y-offset lane within the storey.
    - **X axis** = sequential placement within the discipline lane.

    The result is a recognisable building silhouette: floors stacked
    vertically, trades separated horizontally, elements in reading order.
    """
    STOREY_HEIGHT = 3.5  # metres between storey base planes
    DISCIPLINE_SPACING = 6.0  # Y gap between discipline lanes
    ELEM_SPACING = 2.5  # X gap between elements in a lane
    MAX_PER_ROW = 25  # wrap to next sub-row after this many

    # Discover unique storeys in the order they appear, then sort
    storey_order: list[str] = []
    seen_storeys: set[str] = set()
    for elem in elements:
        s = elem.get("storey") or ""
        if s and s not in seen_storeys:
            storey_order.append(s)
            seen_storeys.add(s)
    storey_order.sort()  # alphabetical ≈ floor order for most naming schemes

    # Add a pseudo-storey for elements without one
    storey_index: dict[str, int] = {}
    for idx, name in enumerate(storey_order):
        storey_index[name] = idx + 1  # Z starts at STOREY_HEIGHT for first real storey
    storey_index[""] = 0  # unassigned → ground level

    discipline_order = ["structural", "architecture", "mep", "civil", "other"]
    discipline_lane: dict[str, int] = {d: i for i, d in enumerate(discipline_order)}

    # Counters: (storey, discipline) → next element index within that lane
    lane_counter: dict[tuple[str, str], int] = {}

    for elem in elements:
        storey = elem.get("storey") or ""
        disc = elem.get("discipline", "other")
        if disc not in discipline_lane:
            disc = "other"

        key = (storey, disc)
        idx = lane_counter.get(key, 0)
        lane_counter[key] = idx + 1

        q = elem.get("quantities", {})
        ln = max(float(q.get("Length", q.get("Laenge", 1.0))), 0.5)

        col = idx % MAX_PER_ROW
        sub_row = idx // MAX_PER_ROW

        x = col * max(ln + 0.5, ELEM_SPACING)
        y = discipline_lane[disc] * DISCIPLINE_SPACING + sub_row * 3.0
        z = storey_index.get(storey, 0) * STOREY_HEIGHT

        elem["_grid_pos"] = (x, y, z)


# IFC-type → typical placeholder extents (length × width × height in metres).
# Used only when real Width/Height/Length quantities are absent from the
# IFC quantity sets - otherwise the real values win in ``_generate_collada_boxes``.
# The numbers come from common building-element averages (rooms ~4×4×3, slabs
# wide-and-flat, doors slim-and-tall) so the resulting placeholder scene reads
# as a building rather than a uniform grid of identical rectangles.
_PLACEHOLDER_EXTENTS_BY_IFC_TYPE: dict[str, tuple[float, float, float]] = {
    # length, width, height
    "IFCSPACE": (4.0, 4.0, 3.0),
    "IFCWALL": (3.0, 0.24, 2.7),
    "IFCWALLSTANDARDCASE": (3.0, 0.24, 2.7),
    "IFCSLAB": (5.0, 5.0, 0.3),
    "IFCROOF": (5.0, 5.0, 0.3),
    "IFCFLOOR": (5.0, 5.0, 0.3),
    "IFCCOVERING": (3.0, 3.0, 0.05),
    "IFCDOOR": (0.9, 0.1, 2.1),
    "IFCWINDOW": (1.2, 0.1, 1.5),
    "IFCCOLUMN": (0.4, 0.4, 3.0),
    "IFCBEAM": (4.0, 0.3, 0.5),
    "IFCSTAIR": (3.0, 1.2, 3.0),
    "IFCSTAIRFLIGHT": (3.0, 1.2, 1.5),
    "IFCRAILING": (2.0, 0.05, 1.0),
    "IFCFURNISHINGELEMENT": (1.0, 0.6, 0.8),
    "IFCBUILDINGELEMENTPROXY": (1.0, 1.0, 1.0),
    "IFCCURTAINWALL": (5.0, 0.1, 3.0),
    "IFCMEMBER": (2.0, 0.1, 0.1),
    "IFCPLATE": (1.0, 1.0, 0.05),
}

_PLACEHOLDER_DEFAULT_EXTENTS: tuple[float, float, float] = (1.0, 0.3, 3.0)


def _placeholder_default_extents(ifc_type_upper: str) -> tuple[float, float, float]:
    """Return ``(length, width, height)`` placeholder defaults for an ifc_type.

    Falls back to the legacy ``(1.0, 0.3, 3.0)`` so historic behaviour
    is preserved for any ifc_type not listed above.
    """
    return _PLACEHOLDER_EXTENTS_BY_IFC_TYPE.get(
        ifc_type_upper,
        _PLACEHOLDER_DEFAULT_EXTENTS,
    )


def _generate_collada_boxes(
    elements: list[dict],
    output_dir: Path,
    *,
    max_elements: int = 2000,
) -> tuple[Path | None, dict | None]:
    """Generate simplified COLLADA with box placeholders per element.

    When real IFC placement coordinates are available (populated by
    ``_extract_placements``), elements are positioned at their actual
    locations.  Otherwise falls back to a grid layout.
    """
    output_dir.mkdir(parents=True, exist_ok=True)
    dae_path = output_dir / "geometry.dae"

    NS = "http://www.collada.org/2005/11/COLLADASchema"
    root = ET.Element("COLLADA", xmlns=NS, version="1.4.1")

    asset = ET.SubElement(root, "asset")
    ET.SubElement(asset, "up_axis").text = "Z_UP"

    lib_geom = ET.SubElement(root, "library_geometries")
    lib_scenes = ET.SubElement(root, "library_visual_scenes")
    vscene = ET.SubElement(lib_scenes, "visual_scene", id="Scene", name="Scene")

    # Check how many elements have real placements
    has_real_coords = sum(1 for e in elements if e.get("_placement")) > len(elements) * 0.3

    # ── Build logical layout when no real coordinates ──────────────────
    # Group elements by storey, then by discipline within each storey.
    # Each storey is placed at a different Z level (floor height).
    # Within a storey, disciplines are arranged along Y axis.
    # Elements within a discipline group run along X axis.
    if not has_real_coords:
        _assign_logical_grid_positions(elements[:max_elements])

    # Track global bounding box
    g_min_x = g_min_y = g_min_z = float("inf")
    g_max_x = g_max_y = g_max_z = float("-inf")

    for i, elem in enumerate(elements[:max_elements]):
        q = elem.get("quantities", {})
        # Per-ifc-type default extents so the placeholder scene reads as
        # a building rather than a uniform grid of identical rectangles
        # (audit P3 minor 2026-05-06). Real IFC quantities still win
        # when present - these are only used when Width/Height/Length
        # are missing or zero.
        ifc_type_raw = (elem.get("properties") or {}).get("ifc_type", "")
        ifc_type_upper = str(ifc_type_raw).upper()
        default_w, default_h, default_ln = _placeholder_default_extents(ifc_type_upper)
        w = max(float(q.get("Width", q.get("Breite", default_w))), 0.05)
        h = max(float(q.get("Height", q.get("Hoehe", default_h))), 0.05)
        ln = max(float(q.get("Length", q.get("Laenge", default_ln))), 0.05)

        # Use real placement if available, otherwise pre-computed logical grid
        placement = elem.get("_placement")
        if has_real_coords and placement:
            x, y, z = placement
        else:
            grid = elem.get("_grid_pos", (0.0, 0.0, 0.0))
            x, y, z = grid

        # Update global bbox
        g_min_x = min(g_min_x, x)
        g_min_y = min(g_min_y, y)
        g_min_z = min(g_min_z, z)
        g_max_x = max(g_max_x, x + ln)
        g_max_y = max(g_max_y, y + w)
        g_max_z = max(g_max_z, z + h)

        # Use the element's original mesh_ref (RVT ElementId / IFC GlobalId)
        # as the COLLADA node identity so the frontend viewer can match meshes
        # to elements. Fall back to stable_id or index.
        node_id = str(elem.get("mesh_ref") or elem.get("stable_id") or f"n{i}")
        elem["mesh_ref"] = node_id
        elem["bounding_box"] = {
            "min_x": float(x),
            "min_y": float(y),
            "min_z": float(z),
            "max_x": float(x + ln),
            "max_y": float(y + w),
            "max_z": float(z + h),
        }

        gid = f"g{i}"
        geom = ET.SubElement(lib_geom, "geometry", id=gid, name=elem.get("name", f"e{i}"))
        mesh_el = ET.SubElement(geom, "mesh")

        verts = [
            (0, 0, 0),
            (ln, 0, 0),
            (ln, w, 0),
            (0, w, 0),
            (0, 0, h),
            (ln, 0, h),
            (ln, w, h),
            (0, w, h),
        ]
        pos_str = " ".join(f"{v[0]:.4f} {v[1]:.4f} {v[2]:.4f}" for v in verts)

        src = ET.SubElement(mesh_el, "source", id=f"{gid}-p")
        fa = ET.SubElement(src, "float_array", id=f"{gid}-pa", count=str(len(verts) * 3))
        fa.text = pos_str
        tc = ET.SubElement(src, "technique_common")
        acc = ET.SubElement(tc, "accessor", source=f"#{gid}-pa", count=str(len(verts)), stride="3")
        ET.SubElement(acc, "param", name="X", type="float")
        ET.SubElement(acc, "param", name="Y", type="float")
        ET.SubElement(acc, "param", name="Z", type="float")

        vs = ET.SubElement(mesh_el, "vertices", id=f"{gid}-v")
        ET.SubElement(vs, "input", semantic="POSITION", source=f"#{gid}-p")

        tri = ET.SubElement(mesh_el, "triangles", count="12")
        ET.SubElement(tri, "input", semantic="VERTEX", source=f"#{gid}-v", offset="0")
        p = ET.SubElement(tri, "p")
        p.text = "0 1 2 0 2 3 4 6 5 4 7 6 0 4 5 0 5 1 2 6 7 2 7 3 0 3 7 0 7 4 1 5 6 1 6 2"

        # Three.js ColladaLoader sets Object3D.name from the node's ``name``
        # attribute (NOT ``id``), and the frontend matches meshes to elements
        # on that name against ``mesh_ref``. So the node name MUST be node_id,
        # not the human label - otherwise matching falls back to the positional
        # nearest-bbox pairing and filtering/grouping stops lining up with the
        # geometry (the IFC "grouping shows the whole model" symptom). This is
        # the same correction _patch_collada_node_names applies to the DDC/RVT
        # real-DAE path; here we just emit it correctly at generation time. The
        # human label is preserved on the <geometry name=...> above.
        node = ET.SubElement(vscene, "node", id=node_id, name=node_id)
        mat = ET.SubElement(node, "matrix", sid="transform")
        mat.text = f"1 0 0 {x:.4f} 0 1 0 {y:.4f} 0 0 1 {z:.4f} 0 0 0 1"
        ET.SubElement(node, "instance_geometry", url=f"#{gid}")

    scene = ET.SubElement(root, "scene")
    ET.SubElement(scene, "instance_visual_scene", url="#Scene")

    tree = ET.ElementTree(root)
    ET.indent(tree, space="  ")
    tree.write(str(dae_path), xml_declaration=True, encoding="utf-8")

    n = min(len(elements), max_elements)
    if g_min_x == float("inf"):
        g_min_x = g_min_y = g_min_z = 0.0
        g_max_x = g_max_y = g_max_z = 10.0
    bb = {
        "min": {"x": g_min_x, "y": g_min_y, "z": g_min_z},
        "max": {"x": g_max_x, "y": g_max_y, "z": g_max_z},
    }

    logger.info(
        "Generated COLLADA boxes: %d elements (%s coordinates)",
        n,
        "real" if has_real_coords else "grid",
    )
    return dae_path, bb


def _extract_revit_element_id(lc_row: dict[str, Any]) -> int | None:
    """Pull the RVT ``Element.Id.IntegerValue`` out of a DDC Excel row.

    Tries, in order:
    1. The lowercase ``id`` column (DDC's first column, already an integer).
    2. The last hyphenated segment of ``uniqueid`` parsed as hex - the RVT
       UniqueId format is ``<EpisodeGUID>-<ElementIdHex>``.
    3. Any column whose normalised name matches one of the known aliases for
       "RVT element id".

    Returns ``None`` if no numeric id can be recovered.
    """
    # 1) Direct ID column from DDC RvtExporter.
    raw = lc_row.get("id")
    if raw is not None:
        try:
            return int(raw)
        except (TypeError, ValueError) as exc:
            logger.debug(
                "DDC id column not numeric (%r) - trying UniqueId fallback: %s",
                raw,
                exc,
            )

    # 2) UniqueId -> hex element id
    uid = lc_row.get("uniqueid")
    if isinstance(uid, str) and "-" in uid:
        last = uid.rsplit("-", 1)[-1]
        try:
            return int(last, 16)
        except ValueError as exc:
            logger.debug(
                "UniqueId tail not hex (%r) - trying alternate columns: %s",
                last,
                exc,
            )

    # 3) Alternate column names used by other CAD tools.
    for key in ("element_id", "elementid", "revit_id", "revitid", "elem_id"):
        val = lc_row.get(key)
        if val is None:
            continue
        try:
            return int(val)
        except (TypeError, ValueError):
            continue

    return None


def _extract_dae_bboxes_by_node_id(dae_path: Path) -> dict[int, dict[str, float]]:
    """Parse a COLLADA file and compute a bounding box per scene node.

    Returns a mapping ``{element_id: {min_x, min_y, min_z,
    max_x, max_y, max_z}}`` keyed by the integer ``<node id="...">`` value
    (which DDC RvtExporter sets to the RVT ElementId).

    Non-numeric node ids are skipped - they correspond to lights, cameras,
    and other auxiliary scene entries that do not map to BIM elements.

    Coordinates are returned in the DAE's own units (DDC emits metres).
    """
    tree = safe_ET.parse(str(dae_path))
    root = tree.getroot()
    ns = {"c": _COLLADA_NS}

    # Index geometries by id so we can resolve <instance_geometry url="#gid">.
    geom_positions: dict[str, list[tuple[float, float, float]]] = {}
    for geom in root.findall(".//c:library_geometries/c:geometry", ns):
        gid = geom.get("id") or ""
        # Prefer the <vertices>-referenced <source> when present; otherwise
        # fall back to the first float_array in the mesh.
        fa = geom.find(".//c:mesh//c:float_array", ns)
        if fa is None or not fa.text:
            continue
        try:
            nums = [float(x) for x in fa.text.split()]
        except ValueError:
            continue
        # Positions are 3-tuples. Ignore trailing values.
        pts = [(nums[i], nums[i + 1], nums[i + 2]) for i in range(0, len(nums) - 2, 3)]
        if pts:
            geom_positions[gid] = pts

    result: dict[int, dict[str, float]] = {}

    def _parse_matrix(text: str) -> tuple[float, ...] | None:
        try:
            vals = tuple(float(v) for v in text.split())
        except ValueError:
            return None
        return vals if len(vals) == 16 else None

    def _apply_matrix(
        m: tuple[float, ...],
        pt: tuple[float, float, float],
    ) -> tuple[float, float, float]:
        x, y, z = pt
        # COLLADA matrices are row-major 4x4.
        nx = m[0] * x + m[1] * y + m[2] * z + m[3]
        ny = m[4] * x + m[5] * y + m[6] * z + m[7]
        nz = m[8] * x + m[9] * y + m[10] * z + m[11]
        return nx, ny, nz

    for node in root.findall(".//c:visual_scene//c:node", ns):
        nid = node.get("id") or ""
        if not nid.isdigit():
            continue
        elem_id = int(nid)

        # Collect parent-chain transforms - DDC usually flattens geometry,
        # but we still respect any direct <matrix> on the node.
        matrix: tuple[float, ...] | None = None
        mat_el = node.find("c:matrix", ns)
        if mat_el is not None and mat_el.text:
            matrix = _parse_matrix(mat_el.text)

        min_x = min_y = min_z = float("inf")
        max_x = max_y = max_z = float("-inf")

        for inst in node.findall("c:instance_geometry", ns):
            url = inst.get("url") or ""
            if not url.startswith("#"):
                continue
            pts = geom_positions.get(url[1:])
            if not pts:
                continue
            for pt in pts:
                tp = _apply_matrix(matrix, pt) if matrix else pt
                if tp[0] < min_x:
                    min_x = tp[0]
                if tp[1] < min_y:
                    min_y = tp[1]
                if tp[2] < min_z:
                    min_z = tp[2]
                if tp[0] > max_x:
                    max_x = tp[0]
                if tp[1] > max_y:
                    max_y = tp[1]
                if tp[2] > max_z:
                    max_z = tp[2]

        if min_x == float("inf"):
            continue  # No geometry attached - skip.

        result[elem_id] = {
            "min_x": round(min_x, 4),
            "min_y": round(min_y, 4),
            "min_z": round(min_z, 4),
            "max_x": round(max_x, 4),
            "max_y": round(max_y, 4),
            "max_z": round(max_z, 4),
        }

    return result


def _patch_collada_node_names(dae_path: Path) -> int:
    """Rewrite COLLADA ``<node name="...">`` to match ``<node id="...">``.

    DDC RvtExporter writes ``<node id="ELEMENT_ID" name="node">`` for every
    element. Three.js ColladaLoader uses the ``name`` attribute (not ``id``)
    to set ``Object3D.name``, so every mesh ends up with ``name="node"`` and
    the frontend element-to-mesh matching fails (0% match rate).

    This function rewrites each ``<node>`` so ``name`` equals ``id``, which
    lets the existing ``stableIdToElement.get(nodeName)`` lookup succeed.

    Returns the number of nodes patched.
    """
    try:
        tree = safe_ET.parse(str(dae_path))
    except ET.ParseError as exc:
        logger.warning("Cannot patch COLLADA node names: XML parse error: %s", exc)
        return 0

    root = tree.getroot()
    patched = 0

    for node in root.iter(f"{{{_COLLADA_NS}}}node"):
        nid = node.get("id") or ""
        nname = node.get("name") or ""
        # Only patch element nodes (numeric id from DDC) that have a generic
        # name like "node" - leave lights/cameras/named nodes alone.
        if nid and nid != nname and (nname in ("node", "") or nid.isdigit()):
            node.set("name", nid)
            patched += 1

    if patched > 0:
        ET.indent(tree, space="  ")
        # Bind the COLLADA namespace to the empty prefix in ET's global prefix
        # table. With that binding in place, the subsequent tree.write() produces
        # the default-namespace serialisation <COLLADA xmlns="..."> rather than
        # the prefixed <ns0:COLLADA xmlns:ns0="..."> form. ET falls back to the
        # ns0: spelling for any namespace it does not already know about, and the
        # frontend's plain "<COLLADA" substring detection then treats the output
        # as "Not a COLLADA document".
        # We deliberately avoid the write(default_namespace=...) route: ET raises
        # ValueError("cannot use non-qualified names with default_namespace
        # option") as soon as a node or attribute has an un-namespaced name, and
        # the <COLLADA> element's `version` attribute is exactly such a case.
        default_prefix = ""
        ET.register_namespace(default_prefix, _COLLADA_NS)
        tree.write(str(dae_path), xml_declaration=True, encoding="utf-8")
        logger.info(
            "Patched %d COLLADA node name attributes to match id in %s",
            patched,
            dae_path.name,
        )
    return patched


def _empty_result() -> dict[str, Any]:
    return {
        "elements": [],
        "storeys": [],
        "disciplines": [],
        "element_count": 0,
        "has_geometry": False,
        "geometry_path": None,
        "bounding_box": None,
        "status": "error",
        "error_message": "No elements could be extracted. The converter may not support this file format.",
        "geometry_type": "unknown",
        "geometry_quality": "unknown",
        # Reason classification for the zero-element case; callers may overwrite
        # it with a more specific value (spatial_only / unclassified_only / ...).
        "empty_reason": None,
        "raw_row_count": 0,
    }
