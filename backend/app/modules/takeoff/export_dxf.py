"""Takeoff measurements to a DXF drawing.

One layer per condition (``TK-<name>``), real-world coordinates, closed
polylines plus solid hatches for areas, open polylines for lengths, markers for
counts and a text label with the reported quantity on every shape. Sheets are
laid out left to right so several pages share one modelspace without overlap.

Coordinates are ``(sheet point / calibrated scale)`` in the chosen drawing unit
and ``$INSUNITS`` says which, so the file opens at true size in any CAD tool.
A sheet whose scale was never calibrated has no real-world size: by default
those rows are skipped and counted (``uncalibrated='skip'``); ``'paper'`` places
them in paper inches instead and says so on the sheet frame layer.
"""

from __future__ import annotations

import io
import re
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Literal

import ezdxf
from ezdxf.enums import TextEntityAlignment

from app.modules.takeoff.export_model import (
    ExportMeasurement,
    centroid,
    fmt_qty,
    path_midpoint,
    quantity,
)

DxfUnit = Literal["m", "mm", "cm", "ft", "in"]

# unit -> (factor from metres, $INSUNITS code, $MEASUREMENT)
_UNITS: dict[str, tuple[float, int, int]] = {
    "m": (1.0, 6, 1),
    "mm": (1000.0, 4, 1),
    "cm": (100.0, 5, 1),
    "ft": (1 / 0.3048, 2, 0),
    "in": (1 / 0.0254, 1, 0),
}
APP_ID = "OPENCONSTRUCTION_TAKEOFF"
_BAD_LAYER = re.compile(r'[<>/\\":;?*|=`,\x00-\x1f]')
PAPER_POINTS_PER_INCH = 72.0


@dataclass
class DxfOptions:
    unit: str = "m"
    uncalibrated: str = "skip"  # skip | paper
    hatch: bool = True
    labels: bool = True
    sheet_frames: bool = True
    layer_prefix: str = "TK-"


@dataclass
class DxfReport:
    drawn: int = 0
    skipped_uncalibrated: int = 0
    skipped_no_geometry: int = 0
    skipped_annotations: int = 0
    skipped_degenerate: int = 0
    sheets: int = 0
    layers: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, object]:
        return {
            "drawn": self.drawn,
            "skipped_uncalibrated": self.skipped_uncalibrated,
            "skipped_no_geometry": self.skipped_no_geometry,
            "skipped_annotations": self.skipped_annotations,
            "skipped_degenerate": self.skipped_degenerate,
            "sheets": self.sheets,
            "layers": self.layers,
        }


def layer_name(group: str, prefix: str = "TK-") -> str:
    """A DXF-legal layer name: no reserved characters, at most 255 long, never empty."""
    cleaned = _BAD_LAYER.sub("_", group).strip().strip(".")
    cleaned = re.sub(r"\s+", " ", cleaned) or "General"
    return (prefix + cleaned)[:255]


def _rgb(hex_color: str) -> tuple[int, int, int]:
    h = hex_color.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


SheetSizes = dict[tuple[str | None, int], tuple[float, float]]


def build_dxf(
    measurements: list[ExportMeasurement],
    options: DxfOptions | None = None,
    sheet_sizes: SheetSizes | None = None,
) -> tuple[bytes, DxfReport]:
    """Render ``measurements`` to DXF bytes plus a report of what was and was not drawn.

    ``sheet_sizes`` maps ``(document_id, page)`` to the page size in PDF points
    as displayed; when absent the sheet extent is taken from the geometry.
    """
    opt = options or DxfOptions()
    if opt.unit not in _UNITS:
        raise ValueError(f"unsupported DXF unit {opt.unit!r}")
    factor, insunits, measurement = _UNITS[opt.unit]
    sizes = sheet_sizes or {}
    report = DxfReport()

    doc = ezdxf.new("R2010", setup=True)
    doc.header["$INSUNITS"] = insunits
    doc.header["$MEASUREMENT"] = measurement
    doc.appids.add(APP_ID)
    msp = doc.modelspace()

    # group measurements by sheet, keeping first-seen document order
    sheets: dict[tuple[str | None, int], list[ExportMeasurement]] = {}
    for m in measurements:
        if m.is_annotation:
            report.skipped_annotations += 1
            continue
        if not m.points:
            report.skipped_no_geometry += 1
            continue
        sheets.setdefault((m.document_id, m.page), []).append(m)
    ordered = sorted(sheets, key=lambda k: (_doc_order(measurements, k[0]), k[1]))

    # per-sheet metres-per-point and extents
    cursor = 0.0
    layers_seen: dict[str, str] = {}
    for key in ordered:
        rows = sheets[key]
        ppu_m = _sheet_scale(rows)
        paper = ppu_m is None
        if paper:
            if opt.uncalibrated != "paper":
                report.skipped_uncalibrated += len(rows)
                continue
            ppu_m = PAPER_POINTS_PER_INCH / 0.0254  # paper inches, stated on the sheet title
        to_unit = factor / ppu_m  # PDF points -> drawing units
        size_pt = sizes.get(key)
        height_pt = size_pt[1] if size_pt else None
        xs = [p[0] for m in rows for p in m.points]
        ys = [p[1] for m in rows for p in m.points]
        width_pt = size_pt[0] if size_pt else (max(xs) - min(xs) if xs else 1.0)
        if height_pt is None:
            height_pt = max(ys) if ys else 1.0
        origin_x = cursor
        sheet_w = width_pt * to_unit
        text_h = max(sheet_w * 0.0035, 1e-6)
        report.sheets += 1

        def tx(
            p: tuple[float, float], _ox: float = origin_x, _k: float = to_unit, _h: float = height_pt
        ) -> tuple[float, float]:
            return _ox + p[0] * _k, (_h - p[1]) * _k

        if opt.sheet_frames:
            frame_layer = _ensure_layer(doc, layers_seen, f"{opt.layer_prefix}SHEETS", "#808080")
            w, h = sheet_w, height_pt * to_unit
            msp.add_lwpolyline(
                [(origin_x, 0), (origin_x + w, 0), (origin_x + w, h), (origin_x, h)],
                close=True,
                dxfattribs={"layer": frame_layer, "lineweight": 13},
            )
            doc_name = rows[0].document_name or ""
            title = f"{doc_name} p.{key[1]}" + (" (paper scale, uncalibrated)" if paper else "")
            t = msp.add_text(title, height=text_h * 1.4, dxfattribs={"layer": frame_layer})
            t.set_placement((origin_x, h + text_h * 0.8), align=TextEntityAlignment.LEFT)
        cursor = origin_x + sheet_w * 1.1 + text_h * 4

        for m in rows:
            _draw(msp, doc, layers_seen, m, tx, to_unit, text_h, opt, report)

    report.layers = sorted(layers_seen.values())
    buf = io.StringIO()
    doc.write(buf)
    return buf.getvalue().encode("utf-8"), report


def _doc_order(all_rows: list[ExportMeasurement], doc_id: str | None) -> int:
    for i, m in enumerate(all_rows):
        if m.document_id == doc_id:
            return i
    return 0


def _sheet_scale(rows: list[ExportMeasurement]) -> float | None:
    """Points per metre for the sheet: the most common calibrated scale, ``None`` if there is none."""
    counts: dict[float, int] = defaultdict(int)
    for m in rows:
        if m.scale_pixels_per_unit and m.scale_pixels_per_unit > 0:
            counts[round(m.scale_pixels_per_unit, 6)] += 1
    if not counts:
        return None
    return max(counts, key=lambda k: counts[k])


def _ensure_layer(doc: ezdxf.document.Drawing, seen: dict[str, str], name: str, color: str) -> str:
    if name in seen:
        return seen[name]
    layer = doc.layers.add(name)
    layer.rgb = _rgb(color)
    seen[name] = name
    return name


def _label(m: ExportMeasurement) -> str:
    q = quantity(m)
    text = fmt_qty(*q) if q else ""
    if m.is_deduction:
        text = f"-{text}"
    return f"{m.annotation} {text}".strip() if m.annotation else text


def _draw(
    msp, doc, seen, m: ExportMeasurement, tx, to_unit: float, text_h: float, opt: DxfOptions, report: DxfReport
) -> None:  # noqa: ANN001
    pts = [tx(p) for p in m.points]
    base = layer_name(m.group_name, opt.layer_prefix)
    layer = _ensure_layer(doc, seen, base + ("-OPENINGS" if m.is_deduction else ""), m.color)
    attribs = {"layer": layer}
    kind = "area" if m.type in ("area", "volume") else "line" if m.type in ("distance", "polyline") else m.type
    entity = None
    if kind == "area":
        if len(pts) < 3:
            report.skipped_degenerate += 1
            return
        entity = msp.add_lwpolyline(
            pts, close=True, dxfattribs={**attribs, **({"linetype": "DASHED"} if m.is_deduction else {})}
        )
        if opt.hatch and not m.is_deduction:
            hatch = msp.add_hatch(dxfattribs={"layer": layer})
            hatch.set_solid_fill(color=7)
            hatch.rgb = _rgb(m.color)
            hatch.transparency = 0.7
            hatch.paths.add_polyline_path(pts, is_closed=True)
        cx, cy = centroid(pts)
        label_at = (cx, cy)
    elif kind == "line":
        if len(pts) < 2:
            report.skipped_degenerate += 1
            return
        entity = msp.add_lwpolyline(pts, dxfattribs=attribs)
        label_at = path_midpoint(pts)
    elif kind == "count":
        r = text_h * 0.9
        for p in pts:
            circle = msp.add_circle(p, r, dxfattribs=attribs)
            entity = entity or circle
            msp.add_point(p, dxfattribs=attribs)
        label_at = (pts[0][0] + r * 1.3, pts[0][1] + r * 1.3)
    else:
        report.skipped_annotations += 1
        return
    if entity is not None:
        entity.set_xdata(
            APP_ID,
            [
                (1000, m.id),
                (1000, m.group_name[:200]),
                (1000, m.type),
                (1040, float(m.measurement_value or 0.0)),
                (1000, m.measurement_unit),
            ],
        )
    if opt.labels:
        text = _label(m)
        if text:
            t = msp.add_text(text, height=text_h, dxfattribs={"layer": layer})
            t.set_placement(
                label_at, align=TextEntityAlignment.MIDDLE_CENTER if kind == "area" else TextEntityAlignment.LEFT
            )
    report.drawn += 1
