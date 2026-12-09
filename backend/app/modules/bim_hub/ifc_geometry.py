# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Tessellate IFC element geometry from the STEP text, placed in world coordinates.

Used when the converter returns the element table without a 3D mesh. Covers the
common body representations: extruded and revolved profiles, triangulated and
polygonal face sets, faceted and advanced B-reps (face boundaries), mapped items,
boolean results (first operand), blocks and bounding boxes. An element whose body
cannot be read still gets a box at its real placement, sized from its ``Box``
representation, its quantities or a type default.

Coordinates follow the full ``IfcLocalPlacement`` chain with rotations, are scaled
from the file's length unit to metres and, when the model sits far from the origin
(site coordinates), are shifted by one model offset so float32 keeps precision.
"""

from __future__ import annotations

import logging
import math
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

logger = logging.getLogger(__name__)

#: Beyond this distance from the origin (metres) the model is shifted before writing float32.
LARGE_COORDINATE_M = 10_000.0
_CURVE_SEGMENTS = 24

_ENTITY_RE = re.compile(r"#(\d+)\s*=\s*([A-Za-z0-9_]+)\s*\(", re.ASCII)


@dataclass(frozen=True)
class Ref:
    id: int


@dataclass
class Typed:
    """A typed parameter such as ``IFCLENGTHMEASURE(0.3)``."""

    name: str
    args: list[Any]


def _split_records(text: str) -> list[str]:
    """Split the DATA section into records on ``;`` outside quoted strings."""
    out: list[str] = []
    start = text.find("DATA;")
    i = start + 5 if start >= 0 else 0
    buf_start = i
    in_str = False
    n = len(text)
    while i < n:
        c = text[i]
        if in_str:
            if c == "'":
                if i + 1 < n and text[i + 1] == "'":
                    i += 2
                    continue
                in_str = False
        elif c == "'":
            in_str = True
        elif c == ";":
            out.append(text[buf_start:i])
            buf_start = i + 1
        elif c == "/" and i + 1 < n and text[i + 1] == "*":
            end = text.find("*/", i + 2)
            i = n if end < 0 else end + 2
            continue
        i += 1
    return out


def _parse_args(s: str, pos: int) -> tuple[list[Any], int]:
    """Parse a parenthesised STEP list starting after its ``(``; return (items, index after ``)``)."""
    items: list[Any] = []
    n = len(s)
    while pos < n:
        c = s[pos]
        if c in " \t\r\n,":
            pos += 1
        elif c == ")":
            return items, pos + 1
        elif c == "(":
            sub, pos = _parse_args(s, pos + 1)
            items.append(sub)
        elif c == "#":
            j = pos + 1
            while j < n and s[j].isdigit():
                j += 1
            items.append(Ref(int(s[pos + 1 : j])))
            pos = j
        elif c == "'":
            j = pos + 1
            parts: list[str] = []
            while j < n:
                if s[j] == "'":
                    if j + 1 < n and s[j + 1] == "'":
                        parts.append("'")
                        j += 2
                        continue
                    break
                parts.append(s[j])
                j += 1
            items.append("".join(parts))
            pos = j + 1
        elif c == ".":
            j = s.find(".", pos + 1)
            items.append(s[pos : j + 1])
            pos = j + 1
        elif c in "$*":
            items.append(None)
            pos += 1
        elif c.isalpha():
            j = pos
            while j < n and (s[j].isalnum() or s[j] == "_"):
                j += 1
            name = s[pos:j].upper()
            k = j
            while k < n and s[k] in " \t\r\n":
                k += 1
            if k < n and s[k] == "(":
                sub, pos = _parse_args(s, k + 1)
                items.append(Typed(name, sub))
            else:
                items.append(name)
                pos = j
        else:
            j = pos
            while j < n and s[j] not in ",) \t\r\n":
                j += 1
            tok = s[pos:j]
            try:
                items.append(float(tok) if any(ch in tok for ch in ".eE") else int(tok))
            except ValueError:
                items.append(tok)
            pos = j
    return items, pos


class StepModel:
    """Entities of a STEP file, with arguments parsed on first use."""

    def __init__(self, text: str) -> None:
        self.raw: dict[int, tuple[str, str]] = {}
        self._parsed: dict[int, list[Any]] = {}
        for rec in _split_records(text):
            m = _ENTITY_RE.search(rec)
            if m:
                self.raw[int(m.group(1))] = (m.group(2).upper(), rec[m.end() :])

    @classmethod
    def from_path(cls, path: Path) -> StepModel:
        return cls(path.read_text(encoding="utf-8", errors="replace"))

    def type(self, eid: int | Ref | None) -> str:
        if isinstance(eid, Ref):
            eid = eid.id
        rec = self.raw.get(eid) if eid is not None else None
        return rec[0] if rec else ""

    def args(self, eid: int | Ref | None) -> list[Any]:
        if isinstance(eid, Ref):
            eid = eid.id
        if eid is None or eid not in self.raw:
            return []
        got = self._parsed.get(eid)
        if got is None:
            got, _ = _parse_args(self.raw[eid][1], 0)
            self._parsed[eid] = got
        return got

    def of_type(self, *names: str) -> list[int]:
        wanted = set(names)
        return [eid for eid, (t, _) in self.raw.items() if t in wanted]


def _num(v: Any, default: float = 0.0) -> float:
    if isinstance(v, Typed) and v.args:
        v = v.args[0]
    if isinstance(v, (int, float)):
        return float(v)
    return default


def _arg(args: list[Any], i: int) -> Any:
    return args[i] if i < len(args) else None


# ── units ────────────────────────────────────────────────────────────────

_SI_PREFIX = {
    ".EXA.": 1e18,
    ".PETA.": 1e15,
    ".TERA.": 1e12,
    ".GIGA.": 1e9,
    ".MEGA.": 1e6,
    ".KILO.": 1e3,
    ".HECTO.": 1e2,
    ".DECA.": 1e1,
    ".DECI.": 1e-1,
    ".CENTI.": 1e-2,
    ".MILLI.": 1e-3,
    ".MICRO.": 1e-6,
    ".NANO.": 1e-9,
}


def _unit_scale(model: StepModel, ref: Any, depth: int = 0) -> float | None:
    t = model.type(ref)
    a = model.args(ref)
    if t == "IFCSIUNIT":
        return _SI_PREFIX.get(str(_arg(a, 2)), 1.0) if _arg(a, 2) else 1.0
    if t == "IFCCONVERSIONBASEDUNIT" and depth < 4:
        mwu = model.args(_arg(a, 3))
        base = _unit_scale(model, _arg(mwu, 1), depth + 1) or 1.0
        return _num(_arg(mwu, 0), 1.0) * base
    return None


def length_unit_scale(model: StepModel) -> float:
    """Metres per file length unit (1.0 when the file declares none)."""
    for ua in model.of_type("IFCUNITASSIGNMENT"):
        units = _arg(model.args(ua), 0) or []
        for u in units:
            if not isinstance(u, Ref):
                continue
            if _arg(model.args(u), 1) == ".LENGTHUNIT.":
                return _unit_scale(model, u) or 1.0
    return 1.0


# ── placements ───────────────────────────────────────────────────────────


def _unit(v: np.ndarray, fallback: tuple[float, float, float]) -> np.ndarray:
    n = float(np.linalg.norm(v))
    return v / n if n > 1e-12 else np.array(fallback, dtype=float)


class Placements:
    def __init__(self, model: StepModel) -> None:
        self.m = model
        self._memo: dict[int, np.ndarray] = {}
        self._busy: set[int] = set()

    def point(self, ref: Any) -> np.ndarray:
        coords = _arg(self.m.args(ref), 0) or []
        p = [float(c) for c in coords if isinstance(c, (int, float))][:3]
        return np.array((p + [0.0, 0.0, 0.0])[:3], dtype=float)

    def direction(self, ref: Any) -> np.ndarray | None:
        if not isinstance(ref, Ref):
            return None
        return self.point(ref)

    def axis2(self, ref: Any) -> np.ndarray:
        """Matrix of an ``IfcAxis2Placement2D/3D``."""
        t, a = self.m.type(ref), self.m.args(ref)
        out = np.eye(4)
        if not a:
            return out
        loc = self.point(_arg(a, 0))
        if t == "IFCAXIS2PLACEMENT2D":
            xd = self.direction(_arg(a, 1))
            x = _unit(np.array([xd[0], xd[1], 0.0]) if xd is not None else np.array([1.0, 0, 0]), (1, 0, 0))
            z = np.array([0.0, 0, 1])
        else:
            zd = self.direction(_arg(a, 1))
            z = _unit(zd if zd is not None else np.array([0.0, 0, 1]), (0, 0, 1))
            xd = self.direction(_arg(a, 2))
            x = xd if xd is not None else (np.array([1.0, 0, 0]) if abs(z[0]) < 0.9 else np.array([0.0, 1, 0]))
            x = x - np.dot(x, z) * z
            x = _unit(x, (1, 0, 0) if abs(z[0]) < 0.9 else (0, 1, 0))
        y = np.cross(z, x)
        out[:3, 0], out[:3, 1], out[:3, 2], out[:3, 3] = x, y, z, loc
        return out

    def local(self, ref: Any) -> np.ndarray:
        """World matrix of an ``IfcLocalPlacement`` (follows ``PlacementRelTo``)."""
        if not isinstance(ref, Ref):
            return np.eye(4)
        eid = ref.id
        if eid in self._memo:
            return self._memo[eid]
        if eid in self._busy or self.m.type(ref) != "IFCLOCALPLACEMENT":
            return np.eye(4)
        self._busy.add(eid)
        a = self.m.args(ref)
        parent = self.local(_arg(a, 0)) if isinstance(_arg(a, 0), Ref) else np.eye(4)
        mat = parent @ self.axis2(_arg(a, 1))
        self._busy.discard(eid)
        self._memo[eid] = mat
        return mat

    def operator(self, ref: Any) -> np.ndarray:
        """Matrix of an ``IfcCartesianTransformationOperator3D`` (uniform or not)."""
        t, a = self.m.type(ref), self.m.args(ref)
        out = np.eye(4)
        if not a:
            return out
        x = self.direction(_arg(a, 0))
        y = self.direction(_arg(a, 1))
        org = self.point(_arg(a, 2))
        s = _num(_arg(a, 3), 1.0) or 1.0
        zref = _arg(a, 4) if "3D" in t else None
        z = self.direction(zref)
        s2 = _num(_arg(a, 5), s) if "NONUNIFORM" in t else s
        s3 = _num(_arg(a, 6), s) if "NONUNIFORM" in t else s
        x = _unit(x if x is not None else np.array([1.0, 0, 0]), (1, 0, 0))
        if z is None:
            yy = y if y is not None else np.array([0.0, 1, 0])
            z = _unit(np.cross(x, yy), (0, 0, 1))
        else:
            z = _unit(z, (0, 0, 1))
            x = _unit(x - np.dot(x, z) * z, (1, 0, 0))
        y = np.cross(z, x)
        out[:3, 0], out[:3, 1], out[:3, 2], out[:3, 3] = x * s, y * s2, z * s3, org
        return out


# ── polygons ─────────────────────────────────────────────────────────────


def _area2(poly: np.ndarray) -> float:
    x, y = poly[:, 0], poly[:, 1]
    return float(np.dot(x, np.roll(y, -1)) - np.dot(np.roll(x, -1), y)) / 2.0


def triangulate_2d(poly: np.ndarray) -> list[tuple[int, int, int]]:
    """Ear clipping of a simple polygon; a fan when clipping gets stuck."""
    n = len(poly)
    if n < 3:
        return []
    idx = list(range(n))
    if _area2(poly) < 0:
        idx.reverse()
    tris: list[tuple[int, int, int]] = []

    def inside(p: np.ndarray, a: np.ndarray, b: np.ndarray, c: np.ndarray) -> bool:
        d1 = (p[0] - b[0]) * (a[1] - b[1]) - (a[0] - b[0]) * (p[1] - b[1])
        d2 = (p[0] - c[0]) * (b[1] - c[1]) - (b[0] - c[0]) * (p[1] - c[1])
        d3 = (p[0] - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (p[1] - a[1])
        return not ((d1 < 0 or d2 < 0 or d3 < 0) and (d1 > 0 or d2 > 0 or d3 > 0))

    guard = 0
    while len(idx) > 3 and guard < n * n:
        guard += 1
        m = len(idx)
        for k in range(m):
            i0, i1, i2 = idx[k - 1], idx[k], idx[(k + 1) % m]
            a, b, c = poly[i0], poly[i1], poly[i2]
            if (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]) <= 1e-12:
                continue
            if any(inside(poly[j], a, b, c) for j in idx if j not in (i0, i1, i2)):
                continue
            tris.append((i0, i1, i2))
            idx.pop(k)
            break
        else:
            break
    if len(idx) >= 3:
        tris.extend((idx[0], idx[k], idx[k + 1]) for k in range(1, len(idx) - 1))
    return tris


def triangulate_3d(pts: np.ndarray) -> np.ndarray:
    """Triangles ``(k, 3, 3)`` of a planar 3D polygon."""
    if len(pts) > 3 and np.allclose(pts[0], pts[-1]):
        pts = pts[:-1]
    if len(pts) < 3:
        return np.zeros((0, 3, 3))
    normal = np.zeros(3)
    for i in range(len(pts)):
        a, b = pts[i], pts[(i + 1) % len(pts)]
        normal += np.array(
            [(a[1] - b[1]) * (a[2] + b[2]), (a[2] - b[2]) * (a[0] + b[0]), (a[0] - b[0]) * (a[1] + b[1])]
        )
    nz = _unit(normal, (0, 0, 1))
    u = _unit(np.cross(nz, [1.0, 0, 0] if abs(nz[0]) < 0.9 else [0, 1.0, 0]), (1, 0, 0))
    v = np.cross(nz, u)
    flat = np.stack([pts @ u, pts @ v], axis=1)
    tris = triangulate_2d(flat)
    if not tris:
        return np.zeros((0, 3, 3))
    out = pts[np.array(tris)]
    if _area2(flat) < 0:
        out = out[:, ::-1]
    return out


def _box_tris(lo: np.ndarray, hi: np.ndarray) -> np.ndarray:
    x0, y0, z0 = lo
    x1, y1, z1 = hi
    v = np.array(
        [[x0, y0, z0], [x1, y0, z0], [x1, y1, z0], [x0, y1, z0], [x0, y0, z1], [x1, y0, z1], [x1, y1, z1], [x0, y1, z1]]
    )
    f = [
        (0, 2, 1),
        (0, 3, 2),
        (4, 5, 6),
        (4, 6, 7),
        (0, 1, 5),
        (0, 5, 4),
        (1, 2, 6),
        (1, 6, 5),
        (2, 3, 7),
        (2, 7, 6),
        (3, 0, 4),
        (3, 4, 7),
    ]
    return v[np.array(f)]


def _transform(tris: np.ndarray, mat: np.ndarray) -> np.ndarray:
    if not len(tris):
        return tris
    flat = tris.reshape(-1, 3)
    return (flat @ mat[:3, :3].T + mat[:3, 3]).reshape(-1, 3, 3)


# ── representation items ─────────────────────────────────────────────────


class Tessellator:
    def __init__(self, model: StepModel) -> None:
        self.m = model
        self.pl = Placements(model)
        self._item_memo: dict[int, np.ndarray] = {}

    # curves and profiles (2D, profile coordinates)

    def _point_list(self, ref: Any) -> list[np.ndarray]:
        rows = _arg(self.m.args(ref), 0) or []
        return [np.array(([float(c) for c in r] + [0.0, 0.0, 0.0])[:3]) for r in rows if isinstance(r, list)]

    def curve_points(self, ref: Any, depth: int = 0) -> list[np.ndarray]:
        t, a = self.m.type(ref), self.m.args(ref)
        if depth > 8 or not a:
            return []
        if t == "IFCPOLYLINE":
            return [self.pl.point(p) for p in (_arg(a, 0) or []) if isinstance(p, Ref)]
        if t == "IFCINDEXEDPOLYCURVE":
            pts = self._point_list(_arg(a, 0))
            segs = _arg(a, 1)
            if not segs:
                return pts
            out: list[np.ndarray] = []
            for seg in segs:
                ids = seg.args[0] if isinstance(seg, Typed) and seg.args and isinstance(seg.args[0], list) else []
                for i in ids:
                    if isinstance(i, int) and 0 < i <= len(pts) and (not out or not np.allclose(out[-1], pts[i - 1])):
                        out.append(pts[i - 1])
            return out
        if t in ("IFCCIRCLE", "IFCELLIPSE"):
            mat = self.pl.axis2(_arg(a, 0))
            r1 = _num(_arg(a, 1), 0.0)
            r2 = _num(_arg(a, 2), r1) if t == "IFCELLIPSE" else r1
            return [
                (mat @ np.array([r1 * math.cos(th), r2 * math.sin(th), 0.0, 1.0]))[:3]
                for th in np.linspace(0, 2 * math.pi, _CURVE_SEGMENTS, endpoint=False)
            ]
        if t == "IFCCOMPOSITECURVE":
            out = []
            for seg in _arg(a, 0) or []:
                sa = self.m.args(seg)
                pts = self.curve_points(_arg(sa, 2), depth + 1)
                if _arg(sa, 1) == ".F.":
                    pts = pts[::-1]
                out.extend(pts)
            return out
        if t == "IFCTRIMMEDCURVE":
            return self.curve_points(_arg(a, 0), depth + 1)
        if t.startswith("IFCBSPLINECURVE") or t.startswith("IFCRATIONALBSPLINECURVE"):
            return [self.pl.point(p) for p in (_arg(a, 1) or []) if isinstance(p, Ref)]
        return []

    def profile(self, ref: Any, depth: int = 0) -> np.ndarray | None:
        """Outer boundary of a profile as an ``(n, 2)`` polygon in its own coordinates."""
        t, a = self.m.type(ref), self.m.args(ref)
        if not a or depth > 4:
            return None
        poly: list[tuple[float, float]] | None = None
        pos_ref = _arg(a, 2)
        if t in ("IFCARBITRARYCLOSEDPROFILEDEF", "IFCARBITRARYPROFILEDEFWITHVOIDS"):
            pts = self.curve_points(_arg(a, 2))
            poly = [(p[0], p[1]) for p in pts]
            pos_ref = None
        elif t == "IFCDERIVEDPROFILEDEF":
            parent = self.profile(_arg(a, 2), depth + 1)
            if parent is None:
                return None
            op = self.pl.operator(_arg(a, 3))
            return (np.c_[parent, np.zeros(len(parent)), np.ones(len(parent))] @ op.T)[:, :2]
        elif t in ("IFCCIRCLEPROFILEDEF", "IFCCIRCLEHOLLOWPROFILEDEF"):
            r = _num(_arg(a, 3))
            poly = [
                (r * math.cos(th), r * math.sin(th))
                for th in np.linspace(0, 2 * math.pi, _CURVE_SEGMENTS, endpoint=False)
            ]
        elif t == "IFCELLIPSEPROFILEDEF":
            r1, r2 = _num(_arg(a, 3)), _num(_arg(a, 4))
            poly = [
                (r1 * math.cos(th), r2 * math.sin(th))
                for th in np.linspace(0, 2 * math.pi, _CURVE_SEGMENTS, endpoint=False)
            ]
        elif t.endswith("PROFILEDEF") and t != "IFCCOMPOSITEPROFILEDEF":
            # Rectangles and the parametric steel shapes: their outer extents.
            d1, d2 = _num(_arg(a, 3)), _num(_arg(a, 4))
            if t in (
                "IFCRECTANGLEPROFILEDEF",
                "IFCRECTANGLEHOLLOWPROFILEDEF",
                "IFCROUNDEDRECTANGLEPROFILEDEF",
                "IFCISHAPEPROFILEDEF",
                "IFCASYMMETRICISHAPEPROFILEDEF",
            ):
                w, h = d1, d2
            else:
                w, h = d2, d1
            if w <= 0 or h <= 0:
                return None
            poly = [(-w / 2, -h / 2), (w / 2, -h / 2), (w / 2, h / 2), (-w / 2, h / 2)]
        if not poly or len(poly) < 3:
            return None
        arr = np.array(poly, dtype=float)
        if len(arr) > 3 and np.allclose(arr[0], arr[-1]):
            arr = arr[:-1]
        if isinstance(pos_ref, Ref):
            mat = self.pl.axis2(pos_ref)
            arr = (np.c_[arr, np.zeros(len(arr)), np.ones(len(arr))] @ mat.T)[:, :2]
        return arr

    # solids and surfaces (item coordinates)

    def _extrude(self, poly: np.ndarray, direction: np.ndarray, depth: float) -> np.ndarray:
        if _area2(poly) < 0:
            poly = poly[::-1]
        base = np.c_[poly, np.zeros(len(poly))]
        top = base + direction * depth
        cap = triangulate_2d(poly)
        out = [base[np.array(cap)][:, ::-1], top[np.array(cap)]] if cap else []
        n = len(poly)
        sides = []
        for i in range(n):
            j = (i + 1) % n
            sides.append([base[i], base[j], top[j]])
            sides.append([base[i], top[j], top[i]])
        out.append(np.array(sides))
        return np.concatenate(out) if out else np.zeros((0, 3, 3))

    def _revolve(self, poly: np.ndarray, axis_ref: Any, angle: float) -> np.ndarray:
        a = self.m.args(axis_ref)
        origin = self.pl.point(_arg(a, 0))
        d = self.pl.direction(_arg(a, 1))
        axis = _unit(d if d is not None else np.array([0.0, 0, 1]), (0, 0, 1))
        if abs(angle) > 2 * math.pi + 1e-6:  # a file in degrees
            angle = math.radians(angle)
        steps = max(4, int(_CURVE_SEGMENTS * abs(angle) / (2 * math.pi)))
        pts = np.c_[poly, np.zeros(len(poly))] - origin
        rings = []
        for th in np.linspace(0, angle, steps + 1):
            c, s = math.cos(th), math.sin(th)
            k = axis
            rot = (
                c * np.eye(3)
                + s * np.array([[0, -k[2], k[1]], [k[2], 0, -k[0]], [-k[1], k[0], 0]])
                + (1 - c) * np.outer(k, k)
            )
            rings.append(pts @ rot.T + origin)
        tris = []
        n = len(poly)
        for r in range(steps):
            a0, a1 = rings[r], rings[r + 1]
            for i in range(n):
                j = (i + 1) % n
                tris.append([a0[i], a0[j], a1[j]])
                tris.append([a0[i], a1[j], a1[i]])
        if abs(abs(angle) - 2 * math.pi) > 1e-3:
            tris.extend(triangulate_3d(rings[0]).tolist())
            tris.extend(triangulate_3d(rings[-1]).tolist())
        return np.array(tris, dtype=float).reshape(-1, 3, 3)

    def _face_loop(self, bound_ref: Any) -> list[np.ndarray]:
        loop = _arg(self.m.args(bound_ref), 0)
        t, a = self.m.type(loop), self.m.args(loop)
        if t == "IFCPOLYLOOP":
            return [self.pl.point(p) for p in (_arg(a, 0) or []) if isinstance(p, Ref)]
        if t == "IFCEDGELOOP":
            out: list[np.ndarray] = []
            for oe in _arg(a, 0) or []:
                oa = self.m.args(oe)
                edge = _arg(oa, 2)
                ea = self.m.args(edge)
                start = self.pl.point(_arg(self.m.args(_arg(ea, 0)), 0))
                end = self.pl.point(_arg(self.m.args(_arg(ea, 1)), 0))
                mid = self.curve_points(_arg(ea, 2))
                seg = (
                    [start, *mid[1:-1], end]
                    if len(mid) > 2 and self.m.type(_arg(ea, 2)) == "IFCPOLYLINE"
                    else [start, end]
                )
                if _arg(oa, 3) == ".F.":
                    seg = seg[::-1]
                for p in seg[:-1]:
                    if not out or not np.allclose(out[-1], p):
                        out.append(p)
            return out
        return []

    def _faces(self, face_refs: list[Any]) -> np.ndarray:
        tris = []
        for f in face_refs or []:
            bounds = _arg(self.m.args(f), 0) or []
            outer = next((b for b in bounds if self.m.type(b) == "IFCFACEOUTERBOUND"), bounds[0] if bounds else None)
            if outer is None:
                continue
            pts = self._face_loop(outer)
            if len(pts) >= 3:
                t = triangulate_3d(np.array(pts))
                if _arg(self.m.args(outer), 1) == ".F.":
                    t = t[:, ::-1]
                tris.append(t)
        return np.concatenate(tris) if tris else np.zeros((0, 3, 3))

    def item(self, ref: Any, depth: int = 0) -> np.ndarray:
        """Triangles ``(k, 3, 3)`` of one representation item, in its representation's coordinates."""
        if not isinstance(ref, Ref) or depth > 12:
            return np.zeros((0, 3, 3))
        if ref.id in self._item_memo:
            return self._item_memo[ref.id]
        try:
            out = self._item(ref, depth)
        except (ValueError, IndexError, TypeError, np.linalg.LinAlgError) as exc:
            logger.debug("IFC item #%d not tessellated: %s", ref.id, exc)
            out = np.zeros((0, 3, 3))
        self._item_memo[ref.id] = out
        return out

    def _item(self, ref: Ref, depth: int) -> np.ndarray:
        t, a = self.m.type(ref), self.m.args(ref)
        empty = np.zeros((0, 3, 3))
        if t in ("IFCEXTRUDEDAREASOLID", "IFCEXTRUDEDAREASOLIDTAPERED"):
            poly = self.profile(_arg(a, 0))
            if poly is None:
                return empty
            d = self.pl.direction(_arg(a, 2))
            body = self._extrude(
                poly, _unit(d if d is not None else np.array([0.0, 0, 1]), (0, 0, 1)), _num(_arg(a, 3))
            )
            return _transform(body, self.pl.axis2(_arg(a, 1)))
        if t == "IFCREVOLVEDAREASOLID":
            poly = self.profile(_arg(a, 0))
            if poly is None:
                return empty
            return _transform(self._revolve(poly, _arg(a, 2), _num(_arg(a, 3))), self.pl.axis2(_arg(a, 1)))
        if t == "IFCTRIANGULATEDFACESET":
            pts = np.array(self._point_list(_arg(a, 0)))
            idx = _arg(a, 3) or []
            pn = _arg(a, 4)
            pn = pn if isinstance(pn, list) and pn and all(isinstance(i, int) for i in pn) else None
            tris = []
            for tri in idx:
                if not isinstance(tri, list) or len(tri) != 3:
                    continue
                ii = [pn[i - 1] if pn else i for i in tri]
                if all(0 < i <= len(pts) for i in ii):
                    tris.append(pts[np.array(ii) - 1])
            return np.array(tris, dtype=float).reshape(-1, 3, 3)
        if t == "IFCPOLYGONALFACESET":
            pts = np.array(self._point_list(_arg(a, 0)))
            pn = _arg(a, 3)
            pn = pn if isinstance(pn, list) and pn and all(isinstance(i, int) for i in pn) else None
            tris = []
            for face in _arg(a, 2) or []:
                ids = _arg(self.m.args(face), 0) or []
                ii = [pn[i - 1] if pn else i for i in ids if isinstance(i, int)]
                if len(ii) >= 3 and all(0 < i <= len(pts) for i in ii):
                    tris.append(triangulate_3d(pts[np.array(ii) - 1]))
            return np.concatenate(tris) if tris else empty
        if t in ("IFCFACETEDBREP", "IFCFACETEDBREPWITHVOIDS", "IFCADVANCEDBREP", "IFCADVANCEDBREPWITHVOIDS"):
            return self._faces(_arg(self.m.args(_arg(a, 0)), 0))
        if t in ("IFCCLOSEDSHELL", "IFCOPENSHELL", "IFCCONNECTEDFACESET"):
            return self._faces(_arg(a, 0))
        if t in ("IFCFACEBASEDSURFACEMODEL", "IFCSHELLBASEDSURFACEMODEL"):
            parts = [self.item(s, depth + 1) for s in (_arg(a, 0) or [])]
            return np.concatenate(parts) if parts else empty
        if t in ("IFCBOOLEANRESULT", "IFCBOOLEANCLIPPINGRESULT"):
            return self.item(_arg(a, 1), depth + 1)
        if t == "IFCCSGSOLID":
            return self.item(_arg(a, 0), depth + 1)
        if t == "IFCBLOCK":
            box = _box_tris(np.zeros(3), np.array([_num(_arg(a, 1)), _num(_arg(a, 2)), _num(_arg(a, 3))]))
            return _transform(box, self.pl.axis2(_arg(a, 0)))
        if t == "IFCBOUNDINGBOX":
            lo = self.pl.point(_arg(a, 0))
            return _box_tris(lo, lo + np.array([_num(_arg(a, 1)), _num(_arg(a, 2)), _num(_arg(a, 3))]))
        if t == "IFCMAPPEDITEM":
            src = self.m.args(_arg(a, 0))
            origin = self.pl.axis2(_arg(src, 0)) if self.m.type(_arg(src, 0)).startswith("IFCAXIS2") else np.eye(4)
            inner = self.representation(_arg(src, 1), depth + 1)
            return _transform(inner, self.pl.operator(_arg(a, 1)) @ origin)
        return empty

    def representation(self, ref: Any, depth: int = 0) -> np.ndarray:
        parts = [self.item(i, depth + 1) for i in (_arg(self.m.args(ref), 3) or [])]
        parts = [p for p in parts if len(p)]
        return np.concatenate(parts) if parts else np.zeros((0, 3, 3))

    def product(self, eid: int) -> tuple[np.ndarray, np.ndarray, str]:
        """World matrix, body triangles (object coordinates) and the source: ``mesh``, ``box`` or ``none``."""
        a = self.m.args(eid)
        mat = self.pl.local(_arg(a, 5))
        shape = _arg(a, 6)
        reps = _arg(self.m.args(shape), 2) or []
        body, box = [], []
        for r in reps:
            ident = str(_arg(self.m.args(r), 1) or "").lower()
            if ident == "box":
                box.append(r)
            elif ident not in ("axis", "footprint", "annotation", "cog", "clearance", "profile", "surface"):
                body.append(r)
        for r in body:
            tris = self.representation(r)
            if len(tris):
                return mat, tris, "mesh"
        for r in box:
            tris = self.representation(r)
            if len(tris):
                return mat, tris, "box"
        return mat, np.zeros((0, 3, 3)), "none"


# ── scene ────────────────────────────────────────────────────────────────


@dataclass
class SceneStats:
    meshed: int = 0
    boxed: int = 0
    unmatched: int = 0
    offset: tuple[float, float, float] = (0.0, 0.0, 0.0)
    length_scale: float = 1.0
    sources: dict[str, str] = field(default_factory=dict)


def _element_entity(elem: dict[str, Any], by_gid: dict[str, int], model: StepModel) -> int | None:
    props = elem.get("properties") or {}
    gid = str(elem.get("stable_id") or "")
    if gid in by_gid:
        return by_gid[gid]
    for cand in (props.get("ifc_id"), elem.get("mesh_ref"), props.get("id")):
        try:
            eid = int(str(cand))
        except (TypeError, ValueError):
            continue
        if model.args(eid) and isinstance(_arg(model.args(eid), 5), Ref):
            return eid
    return None


def _fallback_box(elem: dict[str, Any], defaults: tuple[float, float, float]) -> np.ndarray:
    q = elem.get("quantities") or {}

    def qv(*keys: str, default: float) -> float:
        for k in keys:
            try:
                v = float(q.get(k) or 0)
            except (TypeError, ValueError):
                v = 0.0
            if v > 0:
                return v
        return default

    ln = qv("Length", "Laenge", default=defaults[0])
    w = qv("Width", "Breite", default=defaults[1])
    h = qv("Height", "Hoehe", default=defaults[2])
    return _box_tris(np.array([-ln / 2, -w / 2, 0.0]), np.array([ln / 2, w / 2, h]))


def build_ifc_scene(
    ifc_path: Path,
    elements: list[dict[str, Any]],
    output_dir: Path,
    *,
    default_extents: Any = None,
    max_elements: int = 20000,
) -> tuple[Path | None, dict | None, SceneStats]:
    """Write ``geometry.dae`` (Z up, metres) with one node per element named by its ``mesh_ref``.

    Sets each element's ``mesh_ref``, ``bounding_box`` (scene frame) and
    ``properties["geometry_source"]`` (``mesh`` / ``box`` / ``placement``).
    """
    model = StepModel.from_path(ifc_path)
    scale = length_unit_scale(model)
    tess = Tessellator(model)
    stats = SceneStats(length_scale=scale)
    by_gid: dict[str, int] = {}
    for eid, (_t, raw) in model.raw.items():
        m = re.match(r"\s*'([^']{22})'", raw)
        if m:
            by_gid.setdefault(m.group(1), eid)

    world: list[tuple[dict[str, Any], np.ndarray, str]] = []
    for elem in elements[:max_elements]:
        eid = _element_entity(elem, by_gid, model)
        ifc_type = str((elem.get("properties") or {}).get("ifc_type") or (model.type(eid) if eid else "")).upper()
        defaults = default_extents(ifc_type) if default_extents else (1.0, 1.0, 1.0)
        if eid is None:
            stats.unmatched += 1
            continue
        mat, tris, source = tess.product(eid)
        if not len(tris):
            tris, source = _fallback_box(elem, (defaults[0], defaults[1], defaults[2])), "placement"
            tris = tris / scale  # quantities and defaults are metres; the placement is in file units
        world.append((elem, _transform(tris, mat) * scale, source))

    if not world:
        return None, None, stats

    allpts = np.concatenate([t.reshape(-1, 3) for _, t, _ in world])
    finite = np.isfinite(allpts).all(axis=1)
    lo, hi = allpts[finite].min(axis=0), allpts[finite].max(axis=0)
    offset = np.zeros(3)
    for k in range(3):
        if max(abs(lo[k]), abs(hi[k])) > LARGE_COORDINATE_M:
            offset[k] = math.floor(lo[k] / 100.0) * 100.0
    stats.offset = (float(offset[0]), float(offset[1]), float(offset[2]))

    output_dir.mkdir(parents=True, exist_ok=True)
    dae_path = output_dir / "geometry.dae"
    root = ET.Element("COLLADA", xmlns="http://www.collada.org/2005/11/COLLADASchema", version="1.4.1")
    asset = ET.SubElement(root, "asset")
    ET.SubElement(asset, "unit", name="meter", meter="1")
    ET.SubElement(asset, "up_axis").text = "Z_UP"
    lib_geom = ET.SubElement(root, "library_geometries")
    vscene = ET.SubElement(ET.SubElement(root, "library_visual_scenes"), "visual_scene", id="Scene", name="Scene")
    g_lo, g_hi = np.full(3, np.inf), np.full(3, -np.inf)
    for i, (elem, tris, source) in enumerate(world):
        tris = tris[np.isfinite(tris).all(axis=(1, 2))] - offset
        if not len(tris):
            continue
        e_lo, e_hi = tris.reshape(-1, 3).min(axis=0), tris.reshape(-1, 3).max(axis=0)
        g_lo, g_hi = np.minimum(g_lo, e_lo), np.maximum(g_hi, e_hi)
        node_id = str(elem.get("mesh_ref") or elem.get("stable_id") or f"n{i}")
        elem["mesh_ref"] = node_id
        elem["bounding_box"] = {
            "min_x": float(e_lo[0]),
            "min_y": float(e_lo[1]),
            "min_z": float(e_lo[2]),
            "max_x": float(e_hi[0]),
            "max_y": float(e_hi[1]),
            "max_z": float(e_hi[2]),
        }
        props = elem.setdefault("properties", {})
        props["geometry_source"] = source
        stats.sources[node_id] = source
        if source == "mesh":
            stats.meshed += 1
        else:
            stats.boxed += 1
        gid = f"g{i}"
        geom = ET.SubElement(lib_geom, "geometry", id=gid, name=str(elem.get("name") or gid))
        mesh = ET.SubElement(geom, "mesh")
        src = ET.SubElement(mesh, "source", id=f"{gid}-p")
        flat = tris.reshape(-1)
        fa = ET.SubElement(src, "float_array", id=f"{gid}-pa", count=str(len(flat)))
        fa.text = " ".join(f"{v:.4f}" for v in flat)
        acc = ET.SubElement(
            ET.SubElement(src, "technique_common"),
            "accessor",
            source=f"#{gid}-pa",
            count=str(len(flat) // 3),
            stride="3",
        )
        for axis in ("X", "Y", "Z"):
            ET.SubElement(acc, "param", name=axis, type="float")
        vs = ET.SubElement(mesh, "vertices", id=f"{gid}-v")
        ET.SubElement(vs, "input", semantic="POSITION", source=f"#{gid}-p")
        tri = ET.SubElement(mesh, "triangles", count=str(len(tris)))
        ET.SubElement(tri, "input", semantic="VERTEX", source=f"#{gid}-v", offset="0")
        ET.SubElement(tri, "p").text = " ".join(str(k) for k in range(len(tris) * 3))
        node = ET.SubElement(vscene, "node", id=node_id, name=node_id)
        ET.SubElement(node, "matrix", sid="transform").text = "1 0 0 0 0 1 0 0 0 0 1 0 0 0 0 1"
        ET.SubElement(node, "instance_geometry", url=f"#{gid}")
    ET.SubElement(ET.SubElement(root, "scene"), "instance_visual_scene", url="#Scene")
    ET.ElementTree(root).write(str(dae_path), xml_declaration=True, encoding="utf-8")
    if not np.isfinite(g_lo).all():
        return None, None, stats
    bb = {
        "min": dict(zip("xyz", map(float, g_lo), strict=True)),
        "max": dict(zip("xyz", map(float, g_hi), strict=True)),
    }
    logger.info(
        "IFC scene: %d meshed, %d boxed, %d unmatched (offset %s, %.4g m/unit)",
        stats.meshed,
        stats.boxed,
        stats.unmatched,
        stats.offset,
        scale,
    )
    return dae_path, bb, stats
