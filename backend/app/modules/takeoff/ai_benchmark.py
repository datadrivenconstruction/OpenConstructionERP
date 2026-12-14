# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Synthetic fixtures and metrics for the AI takeoff pipeline (R17).

Everything here is generated: a plan is a small spec of coloured polygons, symbols and a
legend, written out as a raw single-page PDF (no PDF library needed to *write* it, the
platform's own reader reads it back). There is no customer data. ``score`` compares
pipeline candidates with the spec's ground truth and reports recall and area error, the
two numbers the roadmap gates on (recall >= 90 %, area error <= 2 % on good plans).
"""

from __future__ import annotations

import zlib
from dataclasses import dataclass, field
from typing import Any

Point = tuple[float, float]
RGB = tuple[float, float, float]


@dataclass
class Area:
    class_key: str
    label: str
    fill: RGB
    points: list[Point]  # top-left origin, PDF points
    keynote: str | None = None


@dataclass
class Symbols:
    class_key: str
    label: str
    fill: RGB
    centers: list[Point]
    size: float = 10.0


@dataclass
class Line:
    class_key: str
    label: str
    stroke: RGB
    segments: list[tuple[Point, Point]]


@dataclass
class PlanSpec:
    name: str
    width: float = 842.0
    height: float = 595.0
    scale: float = 10.0  # PDF points per metre
    areas: list[Area] = field(default_factory=list)
    symbols: list[Symbols] = field(default_factory=list)
    lines: list[Line] = field(default_factory=list)
    legend: bool = True
    dimensions: list[str] = field(default_factory=list)
    scale_text: str | None = "SCALE 1:100"
    legend_origin: Point = (660.0, 60.0)

    def truth(self) -> dict[str, Any]:
        """Ground truth: area per class (m2, list), counts and line lengths."""
        areas: list[dict[str, Any]] = []
        for a in self.areas:
            n = len(a.points)
            s = sum(
                a.points[i][0] * a.points[(i + 1) % n][1] - a.points[(i + 1) % n][0] * a.points[i][1] for i in range(n)
            )
            areas.append({"class_key": a.class_key, "area": abs(s) / 2.0 / (self.scale * self.scale)})
        counts = [{"class_key": s.class_key, "count": len(s.centers)} for s in self.symbols]
        lengths = [
            {
                "class_key": ln.class_key,
                "length": sum(((b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2) ** 0.5 for a, b in ln.segments) / self.scale,
            }
            for ln in self.lines
        ]
        return {"areas": areas, "counts": counts, "lengths": lengths}


# ── raw PDF writer ──────────────────────────────────────────────────────────


def _esc(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _assemble(objects: list[bytes]) -> bytes:
    out = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = []
    for i, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


def _page_pdf(width: float, height: float, content: str, extra_resources: str = "", extra_objects=()) -> bytes:
    stream = content.encode("latin-1")
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {width} {height}] /Contents 4 0 R "
            f"/Resources << /Font << /F1 5 0 R >> {extra_resources} >> >>"
        ).encode(),
        f"<< /Length {len(stream)} >>\nstream\n".encode() + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        *extra_objects,
    ]
    return _assemble(objs)


def render_vector_pdf(spec: PlanSpec) -> bytes:
    """Write ``spec`` as a vector PDF (top-left coordinates in the spec, PDF origin flipped here)."""
    h = spec.height
    c: list[str] = []

    def y(v: float) -> float:
        return h - v

    def poly(pts: list[Point], fill: RGB) -> None:
        c.append(f"{fill[0]} {fill[1]} {fill[2]} rg 0 0 0 RG 0.5 w")
        c.append(f"{pts[0][0]} {y(pts[0][1])} m")
        c.extend(f"{p[0]} {y(p[1])} l" for p in pts[1:])
        c.append("h B")

    def text(x: float, ty: float, s: str, size: int = 8) -> None:
        c.append(f"BT /F1 {size} Tf 0 0 0 rg {x} {y(ty)} Td ({_esc(s)}) Tj ET")

    for a in spec.areas:
        poly(a.points, a.fill)
        if a.keynote:
            xs = [p[0] for p in a.points]
            ys = [p[1] for p in a.points]
            text(sum(xs) / len(xs) - 4, sum(ys) / len(ys) + 3, a.keynote)
    for s in spec.symbols:
        half = s.size / 2.0
        for cx, cy in s.centers:
            poly(
                [(cx - half, cy - half), (cx + half, cy - half), (cx + half, cy + half), (cx - half, cy + half)], s.fill
            )
    for ln in spec.lines:
        c.append(f"{ln.stroke[0]} {ln.stroke[1]} {ln.stroke[2]} RG 2 w")
        for a, b in ln.segments:
            c.append(f"{a[0]} {y(a[1])} m {b[0]} {y(b[1])} l S")
    if spec.legend:
        lx, ly = spec.legend_origin
        rows: list[tuple[str, str, RGB, str, str | None]] = []
        seen: set[str] = set()
        for a in spec.areas:
            if a.class_key not in seen:
                seen.add(a.class_key)
                rows.append(("area", a.label, a.fill, a.class_key, a.keynote))
        for s in spec.symbols:
            if s.class_key not in seen:
                seen.add(s.class_key)
                rows.append(("area", s.label, s.fill, s.class_key, None))
        for ln in spec.lines:
            if ln.class_key not in seen:
                seen.add(ln.class_key)
                rows.append(("line", ln.label, ln.stroke, ln.class_key, None))
        for i, (shape, label, col, _key, note) in enumerate(rows):
            top = ly + i * 24
            if shape == "area":
                poly([(lx, top), (lx + 14, top), (lx + 14, top + 14), (lx, top + 14)], col)
            else:
                c.append(f"{col[0]} {col[1]} {col[2]} RG 2 w {lx} {y(top + 7)} m {lx + 14} {y(top + 7)} l S")
            text(lx + 20, top + 11, (f"{note} " if note else "") + label)
    for i, d in enumerate(spec.dimensions):
        text(40 + i * 90, spec.height - 20, d)
    if spec.scale_text:
        text(40, spec.height - 8, spec.scale_text)
    return _page_pdf(spec.width, spec.height, "\n".join(c))


def render_scanned_pdf(width: int = 600, height: int = 400) -> tuple[bytes, list[dict[str, Any]]]:
    """A raster-only page: grey image with dark room outlines. Returns the PDF and the room truth (px = pt)."""
    import numpy as np

    img = np.full((height, width), 255, dtype=np.uint8)
    rooms = [(40, 40, 260, 180), (300, 40, 560, 180), (40, 220, 300, 360)]
    for x0, y0, x1, y1 in rooms:
        img[y0 : y0 + 4, x0:x1] = 0
        img[y1 - 4 : y1, x0:x1] = 0
        img[y0:y1, x0 : x0 + 4] = 0
        img[y0:y1, x1 - 4 : x1] = 0
    data = zlib.compress(img.tobytes())
    image_obj = (
        f"<< /Type /XObject /Subtype /Image /Width {width} /Height {height} /ColorSpace /DeviceGray "
        f"/BitsPerComponent 8 /Filter /FlateDecode /Length {len(data)} >>\nstream\n".encode()
        + data
        + b"\nendstream"
    )
    content = f"q {width} 0 0 {height} 0 0 cm /Im0 Do Q"
    pdf = _page_pdf(width, height, content, "/XObject << /Im0 6 0 R >>", (image_obj,))
    truth = [{"class_key": None, "area": (x1 - x0) * (y1 - y0)} for x0, y0, x1, y1 in rooms]
    return pdf, truth


# ── fixtures ────────────────────────────────────────────────────────────────

GREEN: RGB = (0.6, 0.85, 0.4)
GREY: RGB = (0.7, 0.7, 0.7)
TAN: RGB = (0.85, 0.75, 0.55)
BROWN: RGB = (0.55, 0.4, 0.25)
DARK_GREEN: RGB = (0.2, 0.5, 0.25)
YELLOW: RGB = (1.0, 0.9, 0.2)
BLUE: RGB = (0.1, 0.2, 0.8)


def _rect(x: float, y: float, w: float, h: float) -> list[Point]:
    return [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]


def landscape_good() -> PlanSpec:
    """A drafted, dimensioned landscape plan with a legend: the 'good' class."""
    return PlanSpec(
        name="landscape_good",
        areas=[
            Area("lawn", "Lawn", GREEN, _rect(40, 40, 300, 200)),
            Area("lawn", "Lawn", GREEN, _rect(360, 300, 180, 120)),
            Area("driveway", "Driveway", GREY, [(40, 260), (340, 260), (340, 330), (200, 330), (200, 400), (40, 400)]),
            Area("walkway", "Walkway", TAN, _rect(360, 40, 40, 240)),
            Area("planting_bed", "Planting bed", DARK_GREEN, _rect(420, 40, 200, 90)),
            Area("deck", "Deck", BROWN, _rect(420, 150, 160, 110)),
        ],
        symbols=[Symbols("lighting", "Lighting", YELLOW, [(100, 440), (160, 440), (220, 440), (280, 440), (340, 440)])],
        lines=[Line("wall", "Wall", BLUE, [((40, 500), (400, 500)), ((400, 500), (400, 440))])],
        dimensions=["30'-0\"", "20'-0\"", "12.5 m", "6.0 m"],
    )


def landscape_keynoted() -> PlanSpec:
    """Two regions share one fill colour; only the keynote tag tells them apart."""
    return PlanSpec(
        name="landscape_keynoted",
        areas=[
            Area("lawn", "Lawn", GREEN, _rect(40, 40, 250, 180), keynote="1"),
            Area("planting_bed", "Planting bed", GREEN, _rect(320, 40, 200, 180), keynote="2"),
            Area("walkway", "Walkway", TAN, _rect(40, 250, 480, 40), keynote="3"),
        ],
        dimensions=["30'-0\"", "20'-0\"", "12.5 m"],
    )


def landscape_poor() -> PlanSpec:
    """Vector shapes but no legend, no dimensions, no scale text: the 'poor' class."""
    return PlanSpec(
        name="landscape_poor",
        areas=[
            Area("lawn", "Lawn", GREEN, _rect(40, 40, 300, 200)),
            Area("driveway", "Driveway", GREY, _rect(40, 260, 300, 100)),
            Area("deck", "Deck", BROWN, _rect(380, 40, 160, 110)),
        ],
        legend=False,
        dimensions=[],
        scale_text=None,
    )


# ── metrics ─────────────────────────────────────────────────────────────────


def score(candidates: list[dict[str, Any]], truth: dict[str, Any], *, area_tol: float = 0.02) -> dict[str, Any]:
    """Recall and area error against the spec's ground truth.

    Areas match greedily by class and nearest area; an item is *found* when the class is right
    and the area is within ``area_tol``. Counts and lengths match by class and exact value
    within the same tolerance. ``area_error`` is the mean relative error of matched areas.
    """
    items = len(truth["areas"]) + len(truth["counts"]) + len(truth["lengths"])
    found = 0
    errs: list[float] = []
    pool = [c for c in candidates if not c.get("unsure")]

    for t in truth["areas"]:
        best: tuple[float, dict[str, Any]] | None = None
        for c in pool:
            if c.get("type") != "area" or c.get("class_key") != t["class_key"] or c.get("value") is None:
                continue
            err = abs(c["value"] - t["area"]) / t["area"]
            if best is None or err < best[0]:
                best = (err, c)
        if best is not None:
            errs.append(best[0])
            if best[0] <= area_tol:
                found += 1
                pool.remove(best[1])
    for t in truth["counts"]:
        if any(
            c.get("type") == "count" and c.get("class_key") == t["class_key"] and c.get("count") == t["count"]
            for c in pool
        ):
            found += 1
    for t in truth["lengths"]:
        if any(
            c.get("type") == "distance"
            and c.get("class_key") == t["class_key"]
            and c.get("value") is not None
            and abs(c["value"] - t["length"]) / t["length"] <= area_tol
            for c in pool
        ):
            found += 1
    return {
        "items": items,
        "found": found,
        "recall": found / items if items else 1.0,
        "area_error": (sum(errs) / len(errs)) if errs else None,
        "unsure": sum(1 for c in candidates if c.get("unsure")),
    }
