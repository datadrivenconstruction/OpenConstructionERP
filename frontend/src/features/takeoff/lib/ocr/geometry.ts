// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** Small planar geometry used by text detection: convex hull, minimum-area rectangle, box helpers. */

import type { OrientedBox, Pt } from './types';

/** Convex hull (Andrew's monotone chain), counter-clockwise on a y-up plane. Input is not mutated. */
export function convexHull(points: ReadonlyArray<Pt>): Pt[] {
  const pts = points.map((p) => ({ x: p.x, y: p.y })).sort((a, b) => a.x - b.x || a.y - b.y);
  if (pts.length <= 2) return pts;
  const cross = (o: Pt, a: Pt, b: Pt) => (a.x - o.x) * (b.y - o.y) - (a.y - o.y) * (b.x - o.x);
  const lower: Pt[] = [];
  for (const p of pts) {
    while (lower.length >= 2 && cross(lower[lower.length - 2]!, lower[lower.length - 1]!, p) <= 0) lower.pop();
    lower.push(p);
  }
  const upper: Pt[] = [];
  for (let i = pts.length - 1; i >= 0; i--) {
    const p = pts[i]!;
    while (upper.length >= 2 && cross(upper[upper.length - 2]!, upper[upper.length - 1]!, p) <= 0) upper.pop();
    upper.push(p);
  }
  lower.pop();
  upper.pop();
  return lower.concat(upper);
}

/**
 * Minimum-area enclosing rectangle by rotating callipers over the hull edges. The reading axis is the
 * longer side, normalised to point right (and down when vertical), so `w >= h` and `angle` is in
 * (-pi/2, pi/2].
 */
export function minAreaRect(points: ReadonlyArray<Pt>): OrientedBox {
  const hull = convexHull(points);
  if (hull.length === 0) return { cx: 0, cy: 0, w: 0, h: 0, angle: 0 };
  if (hull.length === 1) return { cx: hull[0]!.x, cy: hull[0]!.y, w: 0, h: 0, angle: 0 };
  let best: { area: number; ux: number; uy: number; minU: number; maxU: number; minV: number; maxV: number } | null = null;
  const n = hull.length;
  for (let i = 0; i < n; i++) {
    const a = hull[i]!;
    const b = hull[(i + 1) % n]!;
    const len = Math.hypot(b.x - a.x, b.y - a.y);
    if (len === 0) continue;
    const ux = (b.x - a.x) / len;
    const uy = (b.y - a.y) / len;
    let minU = Infinity;
    let maxU = -Infinity;
    let minV = Infinity;
    let maxV = -Infinity;
    for (const p of hull) {
      const u = p.x * ux + p.y * uy;
      const v = -p.x * uy + p.y * ux;
      if (u < minU) minU = u;
      if (u > maxU) maxU = u;
      if (v < minV) minV = v;
      if (v > maxV) maxV = v;
    }
    const area = (maxU - minU) * (maxV - minV);
    if (best === null || area < best.area - 1e-9) best = { area, ux, uy, minU, maxU, minV, maxV };
  }
  if (best === null) {
    // all points identical or collinear in a degenerate way
    const xs = hull.map((p) => p.x);
    const ys = hull.map((p) => p.y);
    const x0 = Math.min(...xs);
    const x1 = Math.max(...xs);
    const y0 = Math.min(...ys);
    const y1 = Math.max(...ys);
    return orient({ cx: (x0 + x1) / 2, cy: (y0 + y1) / 2, w: x1 - x0, h: y1 - y0, angle: 0 });
  }
  const { ux, uy, minU, maxU, minV, maxV } = best;
  const cu = (minU + maxU) / 2;
  const cv = (minV + maxV) / 2;
  return orient({
    cx: cu * ux - cv * uy,
    cy: cu * uy + cv * ux,
    w: maxU - minU,
    h: maxV - minV,
    angle: Math.atan2(uy, ux),
  });
}

/** Make `w` the longer side and the angle point right (or down when vertical). */
export function orient(box: OrientedBox): OrientedBox {
  let { w, h, angle } = box;
  if (h > w) {
    [w, h] = [h, w];
    angle += Math.PI / 2;
  }
  // wrap to (-pi/2, pi/2]
  while (angle > Math.PI / 2 + 1e-9) angle -= Math.PI;
  while (angle <= -Math.PI / 2 + 1e-9) angle += Math.PI;
  return { cx: box.cx, cy: box.cy, w, h, angle };
}

/** Grow a box by `d` on every side. */
export function growBox(box: OrientedBox, d: number): OrientedBox {
  return { ...box, w: box.w + 2 * d, h: box.h + 2 * d };
}

/** Rotate a box about the origin of the plane and scale it (used to map tile coordinates to the sheet). */
export function transformBox(box: OrientedBox, scale: number, dx: number, dy: number): OrientedBox {
  return { cx: box.cx * scale + dx, cy: box.cy * scale + dy, w: box.w * scale, h: box.h * scale, angle: box.angle };
}

/** The four corners in reading order (top-left, top-right, bottom-right, bottom-left of the text frame). */
export function boxCorners(box: OrientedBox): [Pt, Pt, Pt, Pt] {
  const c = Math.cos(box.angle);
  const s = Math.sin(box.angle);
  const hw = box.w / 2;
  const hh = box.h / 2;
  const at = (u: number, v: number): Pt => ({ x: box.cx + u * c - v * s, y: box.cy + u * s + v * c });
  return [at(-hw, -hh), at(hw, -hh), at(hw, hh), at(-hw, hh)];
}

/** Axis-aligned envelope `[minX, minY, maxX, maxY]` of a box. */
export function boxBounds(box: OrientedBox): [number, number, number, number] {
  const q = boxCorners(box);
  let x0 = Infinity;
  let y0 = Infinity;
  let x1 = -Infinity;
  let y1 = -Infinity;
  for (const p of q) {
    if (p.x < x0) x0 = p.x;
    if (p.x > x1) x1 = p.x;
    if (p.y < y0) y0 = p.y;
    if (p.y > y1) y1 = p.y;
  }
  return [x0, y0, x1, y1];
}

export function boundsArea(b: readonly [number, number, number, number]): number {
  return Math.max(0, b[2] - b[0]) * Math.max(0, b[3] - b[1]);
}

export function boundsIntersection(a: readonly [number, number, number, number], b: readonly [number, number, number, number]): number {
  const w = Math.min(a[2], b[2]) - Math.max(a[0], b[0]);
  const h = Math.min(a[3], b[3]) - Math.max(a[1], b[1]);
  return w > 0 && h > 0 ? w * h : 0;
}

/** Whether a point is inside an oriented box. */
export function boxContains(box: OrientedBox, x: number, y: number): boolean {
  const c = Math.cos(box.angle);
  const s = Math.sin(box.angle);
  const dx = x - box.cx;
  const dy = y - box.cy;
  const u = dx * c + dy * s;
  const v = -dx * s + dy * c;
  return Math.abs(u) <= box.w / 2 && Math.abs(v) <= box.h / 2;
}
