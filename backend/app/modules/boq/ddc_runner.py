# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Run the DDC 2026.10 converters and read what they write.

The release replaced the 18.x ``*Exporter.exe`` programs with three command
lines of a different shape, and none of them writes the single "one row per
element" workbook plus COLLADA file the platform was built around:

==========  =========================================================  =====================================
format      command line                                               what it writes
==========  =========================================================  =====================================
``rvt``     ``RVTconverter.exe <in> -o <dir> --ifc``                   ``elements.csv`` (the element table),
                                                                       ``native_graph.glb``, ``native_graph.ifc``,
                                                                       ``summary.json``, ``report.json``
``ifc``     ``python.exe converter.py <in> --output <dir> --glb``      a new sub-folder with ``<stem>.xlsx``
                                                                       (Objects / Properties / Quantities /
                                                                       SpatialLinks ... sheets) and
                                                                       ``<stem>.glb`` (one node per element)
``dwg``     ``dwg2excel.exe <in> -o <dir> --json``                     a sub-folder with ``<stem>.xlsx``,
                                                                       ``<stem>.dxf``, ``report.json``
==========  =========================================================  =====================================

The Linux and macOS packages are other programs with the same outputs:

==========  =============================================================  ==================================
format      command line                                                   what it writes
==========  =============================================================  ==================================
``rvt``     ``rvt-decode native-graph <in> --out <dir> --ifc``             ``native_graph.glb``,
                                                                           ``native_graph.ifc``, ``report.json``
``ifc``     ``ifc2excel <in> --output <dir> --raw-tables``                 as on Windows; ``--raw-tables`` is
                                                                           what makes 2.0.1 write ``data.jsonl``
``dwg``     ``dwg2excel <in> -o <dir> --json``                             as on Windows
==========  =============================================================  ==================================

The command line is chosen by the executable's name, so a Windows install and a
Linux or macOS install of the same format are read by the same code below.

This module owns three things: building and running those command lines
(:func:`run_converter`), flattening the IFC and RVT output into the
one-row-per-element workbook the rest of the platform parses
(:func:`write_flat_workbook`), and renaming the GLB nodes of an RVT or IFC model
to the plain element id the 3D viewer matches on (:func:`normalize_glb_node_names`).

Honest limits, stated where the data comes from rather than papered over:

* IFC: the geometry is the converter's own tessellation (``--glb``): metres,
  glTF Y up, node ``extras.element_id`` = the STEP id (the ``ID`` column) and
  ``extras.global_id`` = the GlobalId. Elements whose geometry the converter
  cannot read have no node. A converter build without ``--glb`` is run again
  without it and yields no geometry, as before.
* RVT: the rows are the converter's own element table ``elements.csv``
  (category, family, type, level, SI quantities, every stored parameter); an
  element with no quantity there is measured on its GLB mesh
  (:mod:`glb_quantities`). Builds that write no ``elements.csv`` fall back to
  reading ``native_graph.ifc`` (:mod:`rvt_ifc_reader`).
* DWG: the converter's workbook is a record-by-record decoder log; the take-off
  table is read from the DXF it writes instead.
"""

from __future__ import annotations

import json
import logging
import os
import re
import struct
import subprocess
import sys
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.core.converter_source import PACKAGES, command_prefix
from app.core.windows_exit_status import describe_exit_code, plain_exit_message
from app.modules.boq.glb_quantities import MESH_QUANTITY_COLUMNS, glb_element_quantities
from app.modules.boq.revit_categories import revit_category_label, revit_category_name
from app.modules.boq.rvt_ifc_reader import RvtIfcElement, element_quantities, read_rvt_ifc

logger = logging.getLogger(__name__)

#: Sheet of the flattened workbook ``parse_cad_excel`` reads (it takes the active sheet).
FLAT_SHEET = "Elements"

#: An xlsx sheet holds 16384 columns; stay well below it.
_MAX_PROPERTY_COLUMNS = 12000


@dataclass
class ConverterRun:
    """Outcome of one converter invocation."""

    fmt: str
    command: list[str]
    returncode: int
    stdout: str = ""
    stderr: str = ""
    #: The folder the converter created for this input, when it reported one.
    folder: Path | None = None
    #: Files by role: ``xlsx``, ``dxf``, ``glb``, ``properties``, ``report``.
    outputs: dict[str, Path] = field(default_factory=dict)
    #: Converter-reported status (``CONVERTED``, ``WRITTEN_QUALITY_UNVERIFIED`` ...).
    status: str | None = None
    #: DWG run that skipped the workbook: the DXF is the output it is read from.
    dxf_only: bool = False

    @property
    def ok(self) -> bool:
        """True when the converter wrote the output this format is read from."""
        needed = "dxf" if self.dxf_only else {"rvt": "glb", "ifc": "xlsx", "dwg": "xlsx"}[self.fmt]
        return needed in self.outputs and self.outputs[needed].is_file() and self.outputs[needed].stat().st_size > 0

    @property
    def error(self) -> dict[str, Any] | None:
        """The converter's own ``error`` object (``code``, ``message_en``, ``message_ru``, ``detail``)."""
        err = (_last_json_line(self.stdout) or {}).get("error")
        return err if isinstance(err, dict) else None

    @property
    def failure(self) -> dict[str, Any] | None:
        """The converter's ``error``, or a report built from ``failed_outputs`` when it gave no error object."""
        if self.error:
            return self.error
        failed = (_last_json_line(self.stdout) or {}).get("failed_outputs")
        if isinstance(failed, list) and failed:
            names = ", ".join(str(f).upper() for f in failed)
            return {
                "code": str(self.status or "CONVERTED_PARTIAL_OUTPUTS"),
                "message_en": f"The converter could not write its {names} output.",
            }
        info = describe_exit_code(self.returncode)
        if info is not None:
            # Windows killed the process before it could report anything itself.
            return {"code": info.name, "message_en": plain_exit_message(self.returncode, "The converter")}
        return None

    @property
    def cancelled(self) -> bool:
        """True when the converter stopped on its own time limit (it reports that as ``DWG_DAMAGED``)."""
        err = self.error or {}
        return "Cancelled" in str(err.get("detail") or "") or str(err.get("code") or "").upper() == "TIMEOUT"


def build_command(
    fmt: str,
    exe: Path,
    input_path: Path,
    out_dir: Path,
    *,
    timeout: float | None = None,
    glb: bool = True,
    dxf_only: bool = False,
) -> list[str]:
    """The argv that converts ``input_path`` into ``out_dir`` for format ``fmt``.

    For DWG, ``timeout`` (our own kill limit) is passed on a little lower so the
    converter stops itself and reports, instead of being killed without a word.
    The Linux and macOS executables (``rvt-decode``, ``ifc2excel``) take the
    arguments their own command lines need; ``dwg2excel`` takes the Windows ones.
    ``dxf_only`` skips the DWG workbook, which the take-off never reads.
    """
    prefix = command_prefix(fmt, exe)
    src = str(input_path.resolve())
    name = exe.name.lower()
    if fmt == "rvt":
        if name == "rvt-decode":
            return [*prefix, "native-graph", src, "--out", str(out_dir), "--ifc"]
        return [*prefix, src, "-o", str(out_dir), "--ifc"]
    if fmt == "ifc":
        cmd = [*prefix, src, "--output", str(out_dir)]
        if name == "ifc2excel":
            # Without --glb the Linux/macOS build writes no geometry and the viewer falls back to boxes.
            cmd.append("--raw-tables")
        return [*cmd, "--glb"] if glb else cmd
    if fmt == "dwg":
        cmd = [*prefix, src, "-o", str(out_dir), "--json", "--no-svg"]
        if dxf_only:
            cmd.append("--no-xlsx")
        if timeout:
            cmd += ["--timeout", str(max(30, int(timeout) - 15))]
        return cmd
    raise ValueError(f"No DDC converter command line for format {fmt!r}")


def _clean_env(fmt: str) -> dict[str, str] | None:
    """Environment for the child: the embedded Python must not see ours."""
    if fmt != "ifc":
        return None
    env = {k: v for k, v in os.environ.items() if k not in {"PYTHONHOME", "PYTHONPATH", "VIRTUAL_ENV", "PYTHONSTARTUP"}}
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    return env


def _last_json_line(text: str) -> dict[str, Any] | None:
    for line in reversed(text.strip().splitlines()):
        line = line.strip()
        if line.startswith("{") and line.endswith("}"):
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            if isinstance(obj, dict):
                return obj
    return None


#: Default ceiling for one conversion: large Revit models take tens of minutes.
DEFAULT_CONVERT_TIMEOUT_S = 1800


def convert_timeout_s(fmt: str) -> int:
    """Seconds one conversion may run: ``OE_CONVERT_TIMEOUT_S`` (all formats), default 30 minutes.

    ``OE_DWG_CONVERT_TIMEOUT_S`` still overrides it for DWG, as before.
    """
    default = int(os.getenv("OE_CONVERT_TIMEOUT_S") or DEFAULT_CONVERT_TIMEOUT_S)
    if fmt == "dwg":
        return int(os.getenv("OE_DWG_CONVERT_TIMEOUT_S") or default)
    return default


# ── Conversion slots ──────────────────────────────────────────────────────
#
# One RVT conversion can take more than a gigabyte of memory. On the 3 GB host
# the platform targets, two uploads converting side by side are enough to get
# the process killed, so conversions queue for a slot instead of piling up.

#: Conversions allowed at once unless ``OE_CONVERT_MAX_PARALLEL`` says otherwise.
DEFAULT_MAX_PARALLEL_CONVERSIONS = 1

#: Called (in the converter thread) once this conversion holds a slot.
slot_acquired_hook: ContextVar[Callable[[], None] | None] = ContextVar("ddc_slot_acquired_hook", default=None)

_slots_lock = threading.Lock()
_slots: threading.BoundedSemaphore | None = None
_slots_size = 0
_slots_in_use = 0


def max_parallel_conversions() -> int:
    """Conversions allowed at once: ``OE_CONVERT_MAX_PARALLEL`` (a positive integer), default 1."""
    raw = (os.getenv("OE_CONVERT_MAX_PARALLEL") or "").strip()
    try:
        value = int(raw)
    except ValueError:
        return DEFAULT_MAX_PARALLEL_CONVERSIONS
    return value if value > 0 else DEFAULT_MAX_PARALLEL_CONVERSIONS


def _slot_semaphore() -> threading.BoundedSemaphore:
    global _slots, _slots_size
    with _slots_lock:
        if _slots is None:
            _slots_size = max_parallel_conversions()
            _slots = threading.BoundedSemaphore(_slots_size)
        return _slots


def converter_slots_busy() -> bool:
    """True when a new conversion would have to wait for a running one to finish."""
    _slot_semaphore()
    with _slots_lock:
        return _slots_in_use >= _slots_size


@contextmanager
def converter_slot() -> Iterator[None]:
    """Hold one conversion slot for the duration of the block, waiting for it if needed."""
    global _slots_in_use
    sem = _slot_semaphore()
    sem.acquire()
    with _slots_lock:
        _slots_in_use += 1
    try:
        hook = slot_acquired_hook.get()
        if hook is not None:
            try:
                hook()
            except Exception:  # noqa: BLE001 - a progress hint must never stop the conversion
                logger.debug("slot_acquired_hook failed", exc_info=True)
        yield
    finally:
        with _slots_lock:
            _slots_in_use -= 1
        sem.release()


def _reset_converter_slots() -> None:
    """Forget the slot pool so the next conversion re-reads ``OE_CONVERT_MAX_PARALLEL`` (tests)."""
    global _slots, _slots_size, _slots_in_use
    with _slots_lock:
        _slots = None
        _slots_size = 0
        _slots_in_use = 0


def run_converter(
    fmt: str,
    exe: Path,
    input_path: Path,
    work_dir: Path,
    *,
    timeout: float | None = None,
    dxf_only: bool = False,
) -> ConverterRun:
    """Convert one file and collect its outputs. Raises ``subprocess.TimeoutExpired``.

    Never raises for a failed conversion: the caller reads :attr:`ConverterRun.ok`
    and the captured ``stderr`` / ``stdout``.
    """
    work_dir.mkdir(parents=True, exist_ok=True)
    stem = input_path.stem
    if fmt == "rvt":
        # The RVT converter never overwrites an existing folder.
        out_dir = work_dir / f"{stem}.converted"
        n = 1
        while out_dir.exists():
            n += 1
            out_dir = work_dir / f"{stem}.converted-{n}"
    else:
        out_dir = work_dir / f"{fmt}_out"
        out_dir.mkdir(parents=True, exist_ok=True)
    if timeout is None:
        timeout = convert_timeout_s(fmt)
    dxf_only = dxf_only and fmt == "dwg"
    cmd = build_command(fmt, exe, input_path, out_dir, timeout=timeout, dxf_only=dxf_only)
    kwargs: dict[str, Any] = {}
    if sys.platform == "win32":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)

    def _call(argv: list[str]) -> subprocess.CompletedProcess[bytes]:
        logger.debug("DDC call: %s", argv)
        return subprocess.run(  # noqa: S603 - argv list, no shell
            argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=str(work_dir),
            env=_clean_env(fmt),
            timeout=timeout,
            **kwargs,
        )

    with converter_slot():
        proc = _call(cmd)
        if fmt == "ifc" and proc.returncode == 2 and b"--glb" in (proc.stderr or b""):
            # A converter build older than the 3D model option: tables only.
            cmd = build_command(fmt, exe, input_path, out_dir, timeout=timeout, glb=False)
            proc = _call(cmd)
    run = ConverterRun(
        fmt=fmt,
        command=cmd,
        returncode=proc.returncode,
        stdout=proc.stdout.decode("utf-8", errors="replace"),
        stderr=proc.stderr.decode("utf-8", errors="replace"),
        dxf_only=dxf_only,
    )
    _collect_outputs(run, out_dir, stem)
    return run


def _collect_outputs(run: ConverterRun, out_dir: Path, stem: str) -> None:
    if run.fmt == "rvt":
        run.folder = out_dir
        for role, name in (
            ("glb", "native_graph.glb"),
            ("elements", "elements.csv"),
            ("ifc", "native_graph.ifc"),
            ("report", "report.json"),
            ("summary", "summary.json"),
        ):
            if (out_dir / name).is_file():
                run.outputs[role] = out_dir / name
        try:
            run.status = (json.loads((out_dir / "summary.json").read_text(encoding="utf-8")) or {}).get("status")
        except (OSError, ValueError):
            pass
        return

    info = _last_json_line(run.stdout) or {}
    run.status = info.get("status")
    folder = info.get("folder")
    folder_path = Path(folder) if isinstance(folder, str) and folder else None
    if folder_path is None or not folder_path.is_dir():
        # Fall back to the one sub-folder the converter created.
        subs = [p for p in out_dir.iterdir() if p.is_dir()] if out_dir.is_dir() else []
        folder_path = subs[0] if len(subs) == 1 else None
    run.folder = folder_path
    if folder_path is None:
        return
    if run.fmt == "ifc":
        for role, name in (("jsonl", "data.jsonl"), ("report", "result.json")):
            if (folder_path / name).is_file():
                run.outputs[role] = folder_path / name
        # 2.0.0 names the workbook after the model and reports it as ``data``;
        # older builds wrote ``drawing.xlsx``.
        reported = Path(info["data"]) if isinstance(info.get("data"), str) and info["data"] else None
        for cand in (reported, folder_path / f"{stem}.xlsx", folder_path / "drawing.xlsx"):
            if cand is not None and cand.is_file():
                run.outputs["xlsx"] = cand
                break
        else:
            found = sorted(folder_path.glob("*.xlsx"))
            if len(found) == 1:
                run.outputs["xlsx"] = found[0]
        glb = info.get("glb")
        glb_path = Path(glb) if isinstance(glb, str) and glb else None
        if glb_path is None or not glb_path.is_file():
            found = sorted(folder_path.glob("*.glb"))
            glb_path = found[0] if len(found) == 1 else None
        if glb_path is not None and glb_path.stat().st_size > 0:
            run.outputs["glb"] = glb_path
        if info.get("status") == "FAILED":
            run.outputs.pop("xlsx", None)
    else:  # dwg
        for role, name in (
            ("xlsx", f"{stem}.xlsx"),
            ("dxf", f"{stem}.dxf"),
            ("jsonl", f"{stem}.jsonl"),
            ("report", "report.json"),
        ):
            cand = folder_path / name
            if not cand.is_file():
                # The converter may sanitise the stem; fall back to any file of that kind.
                found = sorted(folder_path.glob(f"*{Path(name).suffix}")) if name != "report.json" else []
                cand = found[0] if found else cand
            if cand.is_file():
                run.outputs[role] = cand


# ── Flattening: IFC ────────────────────────────────────────────────────────

#: Tables of the IFC converter's semantic model that the flat table is built from.
_IFC_TABLES = ("Objects", "SpatialLinks", "NormalizedMeasures", "Properties", "Quantities", "TypeLinks")

#: A cell the converter could not write to Excel (too precise or out of range)
#: holds a pointer such as ``[See data.jsonl ...]`` or ``[See overflow.jsonl: path=...]``
#: instead of the number. The pointer carries a server path and must never reach a user.
_XLSX_POINTER_PREFIX = "[See "

#: Flat-table quantity column -> property names in preference order (lower case, no spaces).
_IFC_QUANTITY_PREFERENCE: dict[str, tuple[str, ...]] = {
    "Volume": ("netvolume", "grossvolume", "volume"),
    "Area": ("netsidearea", "netarea", "netfloorarea", "grosssidearea", "grossarea", "grossfloorarea", "area"),
    "Length": ("length",),
    "Height": ("height",),
}


def _is_pointer(value: Any) -> bool:
    return isinstance(value, str) and value.startswith(_XLSX_POINTER_PREFIX) and ".jsonl" in value[:40]


def _measure_si(row: dict[str, Any]) -> float | None:
    """SI value of a ``NormalizedMeasures`` row; ``exact_si_value`` stands in for a pointer cell."""
    for column in ("si_value", "exact_si_value"):
        value = row.get(column)
        if isinstance(value, bool) or value is None or _is_pointer(value):
            continue
        if isinstance(value, (int, float)):
            return float(value)
        try:
            return float(str(value))
        except ValueError:
            continue
    return None


def _norm(text: str) -> str:
    return text.replace(" ", "").replace("_", "").lower()


def _own_base_set(category: str) -> str:
    """Normalised name of the element class's standard set, e.g. ``IfcWallStandardCase`` -> ``qtowallbasequantities``."""
    stem = category.removeprefix("Ifc").removesuffix("StandardCase")
    return _norm(f"Qto_{stem}BaseQuantities") if stem else ""


def _ifc_quantities(measures: list[tuple[str, str, float]], category: str = "") -> dict[str, float]:
    """Area / Volume / Length / Height from an occurrence's SI measures.

    Set priority, applied deterministically: the element class's own base set
    (``Qto_<Class>BaseQuantities``), then other quantity sets (``Qto_*``,
    ``BaseQuantities``) in set-name order, then property sets such as
    ``Pset_Revit_Dimensions``. Within the own set, the net quantity wins over gross.
    """
    own = _own_base_set(category)

    def tier(set_name: str) -> int:
        n = _norm(set_name)
        if own and n == own:
            return 0
        return 1 if n.startswith("qto") or n == "basequantities" else 2

    ranked = sorted((tier(s), _norm(s), _norm(p), v) for s, p, v in measures if v)
    out: dict[str, float] = {}
    for column, names in _IFC_QUANTITY_PREFERENCE.items():
        for name in names:
            hit = next((v for t, _s, n, v in ranked if t == 0 and n == name), None)
            if hit is not None:
                out[column] = hit
                break
    for column, names in _IFC_QUANTITY_PREFERENCE.items():
        if column in out:
            continue
        for name in names:
            hit = next((v for _t, _s, n, v in ranked if n == name), None)
            if hit is not None:
                out[column] = hit
                break
    return out


def _unwrap(value: Any) -> Any:
    """Reduce an IFC value record to a scalar.

    Handles ``{"NominalValue": {"ifc_type": .., "value": ..}}`` (properties) and
    ``{"LengthValue": 9.6, "Formula": null}`` (quantities).
    """
    if isinstance(value, dict):
        if "NominalValue" in value:
            return _unwrap(value["NominalValue"])
        if "value" in value and "ifc_type" in value:
            return _unwrap(value["value"])
        measures = [k for k in value if k.endswith("Value") and k != "NominalValue"]
        if len(measures) == 1:
            return _unwrap(value[measures[0]])
        if len(value) == 1:
            return _unwrap(next(iter(value.values())))
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, list):
        return json.dumps(value, ensure_ascii=False)
    if _is_pointer(value):
        return None
    return value


def _cell_value(raw: Any) -> Any:
    if raw is None:
        return None
    if isinstance(raw, str):
        if _is_pointer(raw):
            return None
        try:
            return _unwrap(json.loads(raw))
        except ValueError:
            return raw
    return _unwrap(raw)


def _sheet_rows(wb: Any, name: str) -> Any:
    """Yield dict rows of a sheet; nothing when the sheet is absent."""
    if name not in wb.sheetnames:
        return
    rows = wb[name].iter_rows(values_only=True)
    header = next(rows, None)
    if not header:
        return
    keys = [str(h or "").strip() for h in header]
    for row in rows:
        if not any(v is not None for v in row):
            continue
        yield dict(zip(keys, row, strict=False))


_TABLE_RE = re.compile(r'"table"\s*:\s*"(\w+)"')


def _ifc_tables_from_jsonl(data_jsonl: Path) -> dict[str, list[dict[str, Any]]]:
    """The needed tables of ``data.jsonl``: exact values, no Excel cell limits, no openpyxl."""
    tables: dict[str, list[dict[str, Any]]] = {t: [] for t in _IFC_TABLES}
    with data_jsonl.open("r", encoding="utf-8") as fh:
        for line in fh:
            m = _TABLE_RE.search(line, 0, 64)
            table = m.group(1) if m else None
            if table not in tables:
                continue
            try:
                record = json.loads(line).get("record")
            except ValueError:
                continue
            if isinstance(record, dict):
                tables[table].append(record)
    return tables


def _ifc_tables_from_xlsx(drawing_xlsx: Path) -> dict[str, list[dict[str, Any]]]:
    import openpyxl

    wb = openpyxl.load_workbook(drawing_xlsx, read_only=True, data_only=True)
    try:
        return {t: list(_sheet_rows(wb, t)) for t in _IFC_TABLES}
    finally:
        wb.close()


def flatten_ifc_workbook(drawing_xlsx: Path) -> tuple[list[str], list[dict[str, Any]]]:
    """Turn the IFC converter's output into ``(header, rows)``, one row per occurrence.

    ``data.jsonl`` next to the workbook is read when present: it carries the
    same tables with full-precision values, where the workbook replaces a number
    Excel cannot hold with a pointer string.
    """
    data_jsonl = drawing_xlsx.with_name("data.jsonl")
    tables = None
    if data_jsonl.is_file() and data_jsonl.stat().st_size > 2:
        tables = _ifc_tables_from_jsonl(data_jsonl)
        if not tables["Objects"]:
            tables = None
    if tables is None:
        tables = _ifc_tables_from_xlsx(drawing_xlsx)

    objects: dict[str, dict[str, Any]] = {}
    for row in tables["Objects"]:
        objects[str(row.get("ID"))] = row

    parent: dict[str, str] = {}
    for row in tables["SpatialLinks"]:
        child, par = str(row.get("child_step_id")), str(row.get("parent_step_id"))
        parent.setdefault(child, par)

    def ancestor_name(step_id: str, category: str) -> str:
        seen: set[str] = set()
        cur = parent.get(step_id)
        while cur is not None and cur not in seen:
            seen.add(cur)
            obj = objects.get(cur)
            if obj and str(obj.get("Category")) == category:
                return str(obj.get("Name") or "")
            cur = parent.get(cur)
        return ""

    type_of: dict[str, str] = {}
    for row in tables["TypeLinks"]:
        type_of.setdefault(str(row.get("owner_step_id")), str(row.get("type_step_id")))

    si_values: dict[tuple[str, str], Any] = {}
    for row in tables["NormalizedMeasures"]:
        si = _measure_si(row)
        if si is not None:
            si_values[(str(row.get("owner_step_id")), str(row.get("property_step_id")))] = si

    props: dict[str, dict[str, Any]] = {}
    measures: dict[str, list[tuple[str, str, float]]] = {}
    columns: dict[str, None] = {}
    for sheet in ("Properties", "Quantities"):
        for row in tables[sheet]:
            owner = str(row.get("owner_step_id"))
            if str(row.get("scope")) not in {"OCCURRENCE", "None"}:
                continue
            set_name = str(row.get("set_name") or "")
            prop = str(row.get("property_name") or "")
            if not prop:
                continue
            key = f"[{set_name}] {prop}" if set_name else prop
            if key not in columns:
                if len(columns) >= _MAX_PROPERTY_COLUMNS:
                    continue
                columns[key] = None
            value = si_values.get((owner, str(row.get("property_step_id"))))
            if value is None:
                value = _cell_value(row.get("value"))
            elif isinstance(value, (int, float)):
                measures.setdefault(owner, []).append((set_name, prop, float(value)))
            props.setdefault(owner, {})[key] = value

    quantity_columns = [c for c in _IFC_QUANTITY_PREFERENCE if c not in columns]
    header = [
        "ID",
        "GlobalId",
        "Category",
        "Name",
        "Type Name",
        "Description",
        "Level",
        "Building",
        *quantity_columns,
        *columns,
    ]
    rows: list[dict[str, Any]] = []
    for step_id, obj in objects.items():
        if str(obj.get("IsType")).lower() == "true":
            continue
        type_obj = objects.get(type_of.get(step_id, ""))
        row: dict[str, Any] = {
            "ID": int(step_id) if step_id.isdigit() else step_id,
            "GlobalId": obj.get("GlobalId"),
            "Category": obj.get("Category"),
            "Name": obj.get("Name"),
            "Type Name": (type_obj.get("Name") if type_obj else None) or None,
            "Description": obj.get("Description"),
            "Level": ancestor_name(step_id, "IfcBuildingStorey") or None,
            "Building": ancestor_name(step_id, "IfcBuilding") or None,
        }
        row.update(_ifc_quantities(measures.get(step_id, []), str(obj.get("Category") or "")))
        row.update(props.get(step_id, {}))
        rows.append(row)
    return header, rows


# ── Flattening: RVT ────────────────────────────────────────────────────────


def read_glb_element_ids(glb_path: Path) -> set[int]:
    """Element ids the GLB carries a node for (``extras.element_id``)."""
    json_chunk = _read_glb_json(glb_path)
    ids: set[int] = set()
    for node in json_chunk.get("nodes", []):
        eid = (node.get("extras") or {}).get("element_id")
        if isinstance(eid, int):
            ids.add(eid)
    return ids


def _read_glb_json(glb_path: Path) -> dict[str, Any]:
    with glb_path.open("rb") as fh:
        head = fh.read(20)
        if len(head) < 20 or head[:4] != b"glTF":
            raise ValueError(f"{glb_path.name} is not a GLB file")
        length = struct.unpack("<I", head[12:16])[0]
        return json.loads(fh.read(length).decode("utf-8"))


def normalize_glb_node_names(glb_path: Path) -> int:
    """Rename GLB nodes ``element_<id>`` to ``<id>``; returns nodes renamed.

    The 3D viewer matches a mesh to a table row by node name equal to the row's
    element id. The RVT converter names nodes ``element_<id>`` and keeps the id in
    ``extras.element_id``; rewriting the JSON chunk makes the two agree without
    touching the binary chunk.
    """
    data = glb_path.read_bytes()
    if data[:4] != b"glTF" or data[16:20] != b"JSON":
        raise ValueError(f"{glb_path.name} is not a GLB file")
    json_len = struct.unpack("<I", data[12:16])[0]
    doc = json.loads(data[20 : 20 + json_len].decode("utf-8"))
    renamed = 0
    for node in doc.get("nodes", []):
        eid = (node.get("extras") or {}).get("element_id")
        if isinstance(eid, int) and node.get("name") != str(eid):
            node["name"] = str(eid)
            renamed += 1
    if not renamed:
        return 0
    new_json = json.dumps(doc, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    new_json += b" " * (-len(new_json) % 4)
    rest = data[20 + json_len :]
    total = 12 + 8 + len(new_json) + len(rest)
    out = data[:8] + struct.pack("<I", total) + struct.pack("<I", len(new_json)) + b"JSON" + new_json + rest
    tmp = glb_path.with_suffix(".glb.tmp")
    tmp.write_bytes(out)
    tmp.replace(glb_path)
    return renamed


#: +90 degrees about X: turns a Y-up glTF scene into the Z-up frame the 3D viewer
#: rotates back (it treats every GLB as Z-up, which is what the RVT output is).
_Y_UP_TO_Z_UP = [0.7071067811865476, 0.0, 0.0, 0.7071067811865476]


def orient_glb_for_viewer(glb_path: Path) -> bool:
    """Wrap a Y-up GLB (``extras.up_axis == "Y"``, the IFC converter) in a Z-up root node.

    Only the JSON chunk changes; returns True when the file was rewritten.
    """
    data = glb_path.read_bytes()
    if data[:4] != b"glTF" or data[16:20] != b"JSON":
        raise ValueError(f"{glb_path.name} is not a GLB file")
    json_len = struct.unpack("<I", data[12:16])[0]
    doc = json.loads(data[20 : 20 + json_len].decode("utf-8"))
    extras = doc.get("extras") or {}
    if str(extras.get("up_axis", "")).upper() != "Y":
        return False
    nodes = doc.setdefault("nodes", [])
    scenes = doc.get("scenes") or [{"nodes": list(range(len(nodes)))}]
    scene_index = doc.get("scene") if isinstance(doc.get("scene"), int) else 0
    if not 0 <= scene_index < len(scenes):
        scene_index = 0
    roots = list(scenes[scene_index].get("nodes") or [])
    nodes.append({"name": "ifc_model_root", "rotation": _Y_UP_TO_Z_UP, "children": roots})
    scenes[scene_index]["nodes"] = [len(nodes) - 1]
    doc["scenes"] = scenes
    doc["scene"] = scene_index
    doc["extras"] = {**extras, "up_axis": "Z", "source_up_axis": "Y"}
    new_json = json.dumps(doc, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    new_json += b" " * (-len(new_json) % 4)
    rest = data[20 + json_len :]
    total = 12 + 8 + len(new_json) + len(rest)
    out = data[:8] + struct.pack("<I", total) + struct.pack("<I", len(new_json)) + b"JSON" + new_json + rest
    tmp = glb_path.with_suffix(".glb.tmp")
    tmp.write_bytes(out)
    tmp.replace(glb_path)
    return True


#: Quantity columns of ``elements.csv`` in order of preference, all SI.
_CSV_QUANTITY_PREFERENCE: dict[str, tuple[str, ...]] = {
    "Volume": ("NetVolume", "GrossVolume", "Volume"),
    "Area": ("NetSideArea", "NetArea", "GrossSideArea", "GrossArea", "Area"),
    "Length": ("Length",),
    "Height": ("Height",),
    "Surface Area": ("NetSurfaceArea",),
}
_CSV_IDENTITY = ("ElementId", "GlobalId", "Category", "IfcClass", "Family", "Type Name", "Level")
_CSV_QUANTITY_SOURCES = {name for names in _CSV_QUANTITY_PREFERENCE.values() for name in names} | {
    "Width",
    "Perimeter",
    "Depth",
    "CrossSectionArea",
}


def _csv_value(raw: str) -> Any:
    """A cell of ``elements.csv``: empty is ``None``, numbers become numbers."""
    if raw == "":
        return None
    try:
        num = float(raw)
    except ValueError:
        return raw
    return int(num) if num.is_integer() and "." not in raw and "e" not in raw.lower() else num


def _category_ost_by_label() -> dict[str, str]:
    from app.modules.boq.revit_categories import REVIT_CATEGORIES

    return {label: ost for ost, label in REVIT_CATEGORIES.values()}


def flatten_rvt_elements_csv(csv_path: Path, glb_path: Path | None) -> tuple[list[str], list[dict[str, Any]]]:
    """``(header, rows)`` from the converter's own element table ``elements.csv``.

    The table is the converter's flat Revit export: one row per element with
    category, family, type, level, SI quantities and every stored parameter.
    Elements it gives no quantity for are measured on their GLB mesh.
    """
    import csv

    with csv_path.open("r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        source_rows = list(reader)
        fields = list(reader.fieldnames or [])
    measured: dict[int, dict[str, float]] = {}
    if glb_path is not None and glb_path.is_file():
        try:
            measured = glb_element_quantities(glb_path)
        except Exception:  # noqa: BLE001 - a mesh we cannot read still leaves the table
            logger.warning("Could not measure the GLB meshes of %s", glb_path.name, exc_info=True)
    ost_by_label = _category_ost_by_label()
    params = [f for f in fields if f not in _CSV_IDENTITY and f not in _CSV_QUANTITY_SOURCES][:_MAX_PROPERTY_COLUMNS]

    rows: list[dict[str, Any]] = []
    for src in source_rows:
        eid = _csv_value(src.get("ElementId", ""))
        if eid is None:
            continue
        label = src.get("Category") or "Unknown"
        type_name = src.get("Type Name") or None
        row: dict[str, Any] = {
            "ID": eid,
            "Category": ost_by_label.get(label, label),
            "Category Name": label,
            "Name": f"{type_name} {eid}" if type_name else f"{label} {eid}",
            "Family": src.get("Family") or None,
            "Type Name": type_name,
            "Level": src.get("Level") or None,
            "GlobalId": src.get("GlobalId") or None,
            "IfcClass": src.get("IfcClass") or None,
        }
        if isinstance(eid, int):
            row.update(measured.get(eid, {}))
        for column, names in _CSV_QUANTITY_PREFERENCE.items():
            for name in names:
                value = _csv_value(src.get(name, ""))
                if isinstance(value, (int, float)) and value:
                    row[column] = float(value)
                    break
        for extra in ("Width", "Perimeter", "Depth", "CrossSectionArea"):
            value = _csv_value(src.get(extra, ""))
            if value is not None:
                row[extra] = value
        for key in params:
            value = _csv_value(src.get(key, ""))
            if value is not None:
                row[key] = value
        rows.append(row)
    qty_cols = [c for c in MESH_QUANTITY_COLUMNS if any(c in r for r in rows)]
    extra_cols = [c for c in ("Width", "Perimeter", "Depth", "CrossSectionArea") if any(c in r for r in rows)]
    header = ["ID", "Category", "Category Name", "Name", "Family", "Type Name", "Level", "GlobalId", "IfcClass"]
    return [*header, *qty_cols, *extra_cols, *params], rows


def flatten_rvt_output(glb_path: Path, ifc_path: Path | None) -> tuple[list[str], list[dict[str, Any]]]:
    """``(header, rows)`` for the elements of an RVT conversion that have a mesh.

    Fallback for converter builds that write no ``elements.csv``: identity,
    stored parameters and Revit's base quantities come from ``native_graph.ifc``.
    Elements the IFC gives no quantity for are measured on their GLB mesh.
    """
    ids = read_glb_element_ids(glb_path)
    info: dict[int, RvtIfcElement] = {}
    if ifc_path is not None and ifc_path.is_file():
        info = read_rvt_ifc(ifc_path)
    else:
        logger.warning("RVT conversion wrote no native_graph.ifc; rows carry ids and mesh quantities only")
    if info:
        # The IFC leaves out analytical-model elements (analytical walls, beams,
        # nodes); the GLB draws them. They are not building quantities.
        ids = (ids & set(info)) if ids else set(info)
    try:
        measured = glb_element_quantities(glb_path)
    except Exception:  # noqa: BLE001 - a mesh we cannot read still leaves the semantic table
        logger.warning("Could not measure the GLB meshes of %s", glb_path.name, exc_info=True)
        measured = {}

    columns: dict[str, None] = {}
    rows: list[dict[str, Any]] = []
    for eid in sorted(ids):
        el = info.get(eid) or RvtIfcElement()
        ident = el.identity
        cat_id = ident.get("CategoryId") if isinstance(ident.get("CategoryId"), int) else None
        label = ident.get("CategoryName") or revit_category_label(cat_id)
        type_name = ident.get("TypeName")
        row: dict[str, Any] = {
            "ID": eid,
            "Category": revit_category_name(cat_id, label if ident.get("CategoryName") else None),
            "Category Name": label,
            "Name": f"{type_name} {eid}" if type_name else f"{label} {eid}",
            "Family": ident.get("FamilyName"),
            "Type Name": type_name,
            "Level": ident.get("LevelName") or el.storey,
            "Phase Created": ident.get("PhaseCreated"),
        }
        row.update(measured.get(eid, {}))
        row.update(element_quantities(el))
        for key, value in el.values.items():
            if key not in columns:
                if len(columns) >= _MAX_PROPERTY_COLUMNS:
                    continue
                columns[key] = None
            row[key] = value
        rows.append(row)
    qty_cols = [c for c in MESH_QUANTITY_COLUMNS if any(c in r for r in rows)]
    header = ["ID", "Category", "Category Name", "Name", "Family", "Type Name", "Level", "Phase Created"]
    return [*header, *qty_cols, *columns], rows


# ── Writing the flat workbook ──────────────────────────────────────────────


def write_flat_workbook(run: ConverterRun, out_xlsx: Path) -> Path:
    """Write the one-row-per-element workbook for an IFC or RVT run; returns its path."""
    if run.fmt == "ifc":
        header, rows = flatten_ifc_workbook(run.outputs["xlsx"])
    elif run.fmt == "rvt" and run.outputs.get("elements"):
        header, rows = flatten_rvt_elements_csv(run.outputs["elements"], run.outputs.get("glb"))
    elif run.fmt == "rvt":
        header, rows = flatten_rvt_output(run.outputs["glb"], run.outputs.get("ifc"))
    else:
        raise ValueError(f"{run.fmt!r} output is already a flat table")
    import openpyxl

    wb = openpyxl.Workbook(write_only=True)
    ws = wb.create_sheet(FLAT_SHEET)
    ws.append(header)
    for row in rows:
        ws.append([_xlsx_safe(row.get(col)) for col in header])
    out_xlsx.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out_xlsx)
    return out_xlsx


def _xlsx_safe(value: Any) -> Any:
    if isinstance(value, (str, int, float, bool)) or value is None:
        if isinstance(value, str):
            # openpyxl refuses control characters in cells.
            return "".join(ch for ch in value if ch >= " " or ch in "\t\n\r")[:32000]
        return value
    return str(value)


def tool_label(fmt: str) -> str:
    pkg = PACKAGES[fmt]
    return f"{pkg.name} {pkg.version}"
