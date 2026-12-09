// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import type { Pt } from './types';

/** Shoelace area; positive for counter-clockwise in a y-up frame. */
export function signedArea(p: readonly Pt[]): number {
  let s = 0;
  for (let i = 0, n = p.length; i < n; i++) {
    const a = p[i]!;
    const b = p[(i + 1) % n]!;
    s += a.x * b.y - b.x * a.y;
  }
  return s / 2;
}

export function perimeter(p: readonly Pt[]): number {
  let s = 0;
  for (let i = 0, n = p.length; i < n; i++) {
    const a = p[i]!;
    const b = p[(i + 1) % n]!;
    s += Math.hypot(b.x - a.x, b.y - a.y);
  }
  return s;
}

export function bboxOf(p: readonly Pt[]): [number, number, number, number] {
  let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
  for (const q of p) {
    if (q.x < x0) x0 = q.x;
    if (q.y < y0) y0 = q.y;
    if (q.x > x1) x1 = q.x;
    if (q.y > y1) y1 = q.y;
  }
  return [x0, y0, x1, y1];
}

/** Even-odd point in polygon. */
export function pointInPolygon(x: number, y: number, p: readonly Pt[]): boolean {
  let inside = false;
  for (let i = 0, j = p.length - 1; i < p.length; j = i++) {
    const a = p[i]!;
    const b = p[j]!;
    if ((a.y > y) !== (b.y > y) && x < ((b.x - a.x) * (y - a.y)) / (b.y - a.y) + a.x) inside = !inside;
  }
  return inside;
}

export function distToSegment(
  px: number, py: number, x1: number, y1: number, x2: number, y2: number,
): number {
  const dx = x2 - x1;
  const dy = y2 - y1;
  const l2 = dx * dx + dy * dy;
  let t = l2 > 0 ? ((px - x1) * dx + (py - y1) * dy) / l2 : 0;
  t = t < 0 ? 0 : t > 1 ? 1 : t;
  return Math.hypot(px - (x1 + t * dx), py - (y1 + t * dy));
}

/**
 * Proper crossing of two segments (interior of both). Returns [t, u] along
 * each segment, or null for parallel / non-crossing / endpoint-only contacts.
 */
export function crossParams(
  ax: number, ay: number, bx: number, by: number,
  cx: number, cy: number, dx: number, dy: number,
  eps = 1e-9,
): [number, number] | null {
  const rx = bx - ax, ry = by - ay;
  const sx = dx - cx, sy = dy - cy;
  const den = rx * sy - ry * sx;
  if (Math.abs(den) < 1e-12) return null;
  const t = ((cx - ax) * sy - (cy - ay) * sx) / den;
  const u = ((cx - ax) * ry - (cy - ay) * rx) / den;
  if (t <= eps || t >= 1 - eps || u <= eps || u >= 1 - eps) return null;
  return [t, u];
}

/** Remove collinear / near-duplicate vertices of a closed loop. */
export function simplifyLoop(p: Pt[], eps: number): Pt[] {
  const pts = p.slice();
  let changed = true;
  while (changed && pts.length > 3) {
    changed = false;
    for (let i = 0; i < pts.length && pts.length > 3; i++) {
      const n = pts.length;
      const a = pts[(i + n - 1) % n]!;
      const b = pts[i]!;
      const c = pts[(i + 1) % n]!;
      if (distToSegment(b.x, b.y, a.x, a.y, c.x, c.y) <= eps) {
        pts.splice(i, 1);
        i--;
        changed = true;
      }
    }
  }
  return pts;
}

/** Key for a polygon that is stable under start-vertex rotation. */
export function loopKey(p: readonly Pt[]): string {
  let s = 0;
  let cx = 0;
  let cy = 0;
  for (const q of p) {
    cx += q.x;
    cy += q.y;
  }
  s = Math.abs(signedArea(p));
  return `${Math.round((cx / p.length) * 10)}:${Math.round((cy / p.length) * 10)}:${Math.round(s)}`;
}

/** Outer loop plus holes as one simple ring joined by zero-width slits. */
export function toKeyholePolygon(outer: readonly Pt[], holes: readonly (readonly Pt[])[]): Pt[] {
  if (!holes.length) return outer.slice();
  // Orient outer positive, holes negative so shoelace gives the net area.
  const o = signedArea(outer) >= 0 ? outer.slice() : outer.slice().reverse();
  const out: Pt[] = o.slice();
  let ring = out;
  for (const h of holes) {
    const hh = signedArea(h) <= 0 ? h.slice() : h.slice().reverse();
    // Join at the hole vertex closest to the first outer vertex.
    let bi = 0;
    let bd = Infinity;
    const a0 = ring[0]!;
    for (let i = 0; i < hh.length; i++) {
      const d = Math.hypot(hh[i]!.x - a0.x, hh[i]!.y - a0.y);
      if (d < bd) {
        bd = d;
        bi = i;
      }
    }
    const rot = hh.slice(bi).concat(hh.slice(0, bi));
    const first = rot[0]!;
    ring = ring.concat(rot, [first, a0]);
  }
  return ring;
}

/** Remove spikes (a-b-a backtracking) from a closed loop. */
export function despike(p: Pt[], eps: number): Pt[] {
  let pts = p.slice();
  let changed = true;
  while (changed && pts.length > 3) {
    changed = false;
    for (let i = 0; i < pts.length && pts.length > 3; i++) {
      const n = pts.length;
      const a = pts[(i + n - 1) % n]!;
      const c = pts[(i + 1) % n]!;
      if (Math.hypot(a.x - c.x, a.y - c.y) <= eps) {
        // Remove b and c; a stays.
        const idx = (i + 1) % n;
        const hi = Math.max(i, idx);
        const lo = Math.min(i, idx);
        pts.splice(hi, 1);
        pts.splice(lo, 1);
        changed = true;
        break;
      }
    }
  }
  return pts;
}
