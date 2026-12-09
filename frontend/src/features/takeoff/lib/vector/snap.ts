// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Snap resolution against a `SegmentIndex`.
 *
 * Priority (when several are inside the catch radius): endpoint, intersection,
 * midpoint, perpendicular (needs an anchor), nearest point on a line. Within one
 * kind the closest to the cursor wins. A snap to a point that is only a curve
 * flattening cut is never offered (flags `SEG_START_REAL` / `SEG_END_REAL`).
 */

import { distanceToSegment, type SegmentIndex } from './index';
import { SEG_CURVE, SEG_END_REAL, SEG_START_REAL, type SnapHit, type SnapKind, type SnapOptions } from './types';

export const SNAP_PRIORITY: readonly SnapKind[] = [
  'endpoint',
  'intersection',
  'midpoint',
  'perpendicular',
  'nearest',
];

/** Default catch radius on screen, in CSS px. */
export const VECTOR_SNAP_SCREEN_PX = 12;

const MAX_INTERSECTION_CANDIDATES = 40;
const EPS = 1e-9;

/** Intersection of two segments (closed), or null when parallel / apart. */
export function segmentIntersection(
  a: readonly number[],
  b: readonly number[],
): { x: number; y: number } | null {
  const rx = a[2]! - a[0]!, ry = a[3]! - a[1]!;
  const sx = b[2]! - b[0]!, sy = b[3]! - b[1]!;
  const den = rx * sy - ry * sx;
  if (Math.abs(den) < EPS * (Math.hypot(rx, ry) * Math.hypot(sx, sy) + EPS)) return null;
  const qpx = b[0]! - a[0]!, qpy = b[1]! - a[1]!;
  const t = (qpx * sy - qpy * sx) / den;
  const u = (qpx * ry - qpy * rx) / den;
  const tol = 1e-6;
  if (t < -tol || t > 1 + tol || u < -tol || u > 1 + tol) return null;
  return { x: a[0]! + t * rx, y: a[1]! + t * ry };
}

/** Foot of the perpendicular from `p` on segment `s`, or null when outside it. */
export function perpendicularFoot(
  p: { x: number; y: number },
  s: readonly number[],
): { x: number; y: number } | null {
  const dx = s[2]! - s[0]!, dy = s[3]! - s[1]!;
  const l2 = dx * dx + dy * dy;
  if (l2 === 0) return null;
  const t = ((p.x - s[0]!) * dx + (p.y - s[1]!) * dy) / l2;
  if (t < 0 || t > 1) return null;
  return { x: s[0]! + t * dx, y: s[1]! + t * dy };
}

export function findSnap(
  index: SegmentIndex,
  flags: Uint8Array | null,
  cursor: { x: number; y: number },
  opts: SnapOptions,
): SnapHit | null {
  const kinds = opts.kinds;
  const on = (k: SnapKind) => !kinds || kinds.has(k);
  const r = opts.radius;
  const { ids } = index.query(cursor.x, cursor.y, r, 96);
  if (ids.length === 0) return null;

  const best = new Map<SnapKind, SnapHit>();
  const offer = (kind: SnapKind, x: number, y: number, segs: [number] | [number, number]) => {
    const d = Math.hypot(x - cursor.x, y - cursor.y);
    if (d > r) return;
    const cur = best.get(kind);
    if (!cur || d < cur.distance) best.set(kind, { kind, x, y, distance: d, segments: segs });
  };

  for (let k = 0; k < ids.length; k++) {
    const id = ids[k]!;
    const s = index.segment(id);
    const f = flags ? flags[id]! : SEG_START_REAL | SEG_END_REAL;
    if (on('endpoint')) {
      if (f & SEG_START_REAL) offer('endpoint', s[0], s[1], [id]);
      if (f & SEG_END_REAL) offer('endpoint', s[2], s[3], [id]);
    }
    // Midpoint of a flattened curve piece is meaningless.
    if (on('midpoint') && !(f & SEG_CURVE)) offer('midpoint', (s[0] + s[2]) / 2, (s[1] + s[3]) / 2, [id]);
    if (on('perpendicular') && opts.anchor) {
      const foot = perpendicularFoot(opts.anchor, s);
      if (foot) offer('perpendicular', foot.x, foot.y, [id]);
    }
    if (on('nearest')) {
      const dx = s[2] - s[0], dy = s[3] - s[1];
      const l2 = dx * dx + dy * dy;
      let t = l2 > 0 ? ((cursor.x - s[0]) * dx + (cursor.y - s[1]) * dy) / l2 : 0;
      t = Math.max(0, Math.min(1, t));
      offer('nearest', s[0] + t * dx, s[1] + t * dy, [id]);
    }
  }

  if (on('intersection')) {
    const m = Math.min(ids.length, MAX_INTERSECTION_CANDIDATES);
    for (let i = 0; i < m; i++) {
      const a = index.segment(ids[i]!);
      for (let j = i + 1; j < m; j++) {
        const p = segmentIntersection(a, index.segment(ids[j]!));
        if (p) offer('intersection', p.x, p.y, [ids[i]!, ids[j]!]);
      }
    }
  }

  for (const kind of SNAP_PRIORITY) {
    const h = best.get(kind);
    if (h) return h;
  }
  return null;
}

export { distanceToSegment };
