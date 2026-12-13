// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Hatch / pattern-family detection and material hints.
 *
 * A hatch is a run of parallel lines with regular spacing that overlap along
 * their own axis. Such runs fill walls, floors and stairs; left in the graph
 * they cut every room into slivers, so their member segments are dropped from
 * the topology and kept here as families used to tag materials.
 */

import { F_FILL, type HatchFamily, type MaterialHint, type OneClickSheet } from './types';

export interface HatchResult {
  families: HatchFamily[];
  /** 1 for every segment that belongs to a hatch run. */
  member: Uint8Array;
  /** Family index per segment, -1 when none. */
  familyOf: Int32Array;
}

const MIN_LINES = 5;
const MIN_SPACING = 0.6;
const MAX_SPACING = 30;

interface LineGroup {
  d: number;
  t0: number;
  t1: number;
  segs: number[];
}

export function patternOfAngles(angles: number[]): HatchFamily['pattern'] {
  if (angles.length >= 2) {
    const ortho = angles.some((a) => a < 10 || a > 170) && angles.some((a) => a > 80 && a < 100);
    return ortho ? 'grid' : 'cross';
  }
  const a = angles[0]!;
  if (a < 10 || a > 170) return 'horizontal';
  if (a > 80 && a < 100) return 'vertical';
  if (a >= 100) return 'diagonal-reverse';
  return 'diagonal';
}

/** Conventions differ between offices, so every mapping is a low-confidence hint. */
export function materialFor(
  pattern: HatchFamily['pattern'], spacing: number, context: 'wall' | 'floor',
): { material: MaterialHint; confidence: number } {
  if (context === 'floor') {
    if (pattern === 'grid') return { material: 'tile', confidence: 0.5 };
    if (pattern === 'horizontal' || pattern === 'vertical') return { material: 'timber', confidence: 0.4 };
    if (pattern === 'cross') return { material: 'tile', confidence: 0.35 };
    if (pattern === 'solid') return { material: 'concrete', confidence: 0.3 };
    return { material: 'unknown', confidence: 0.2 };
  }
  switch (pattern) {
    case 'solid': return { material: 'concrete', confidence: 0.5 };
    case 'cross': return { material: 'concrete', confidence: 0.45 };
    case 'grid': return { material: 'concrete', confidence: 0.35 };
    case 'diagonal': return { material: spacing <= 8 ? 'masonry' : 'insulation', confidence: 0.5 };
    case 'diagonal-reverse': return { material: 'masonry', confidence: 0.4 };
    case 'horizontal':
    case 'vertical': return { material: 'timber', confidence: 0.3 };
  }
}

export function detectHatches(sheet: OneClickSheet): HatchResult {
  const n = sheet.count;
  const c = sheet.coords;
  const member = new Uint8Array(n);
  const familyOf = new Int32Array(n).fill(-1);
  const maxPage = Math.max(sheet.width, sheet.height);
  const lenCap = 0.25 * maxPage;
  const buckets: number[][] = Array.from({ length: 180 }, () => []);
  const theta = new Float32Array(n);
  for (let i = 0; i < n; i++) {
    const o = i * 4;
    const dx = c[o + 2]! - c[o]!;
    const dy = c[o + 3]! - c[o + 1]!;
    const len = Math.hypot(dx, dy);
    if (len < 1.2 || len > lenCap) continue;
    let a = Math.atan2(dy, dx);
    if (a < 0) a += Math.PI;
    if (a >= Math.PI) a -= Math.PI;
    theta[i] = a;
    buckets[Math.min(179, Math.floor((a * 180) / Math.PI))]!.push(i);
  }

  interface Run { angle: number; spacing: number; segs: number[]; bbox: [number, number, number, number] }
  const runs: Run[] = [];

  for (let b = 0; b < 180; b++) {
    const ids = buckets[b]!;
    if (ids.length < MIN_LINES) continue;
    let sx = 0, sy = 0;
    for (const i of ids) {
      sx += Math.cos(2 * theta[i]!);
      sy += Math.sin(2 * theta[i]!);
    }
    const ang = Math.atan2(sy, sx) / 2;
    const ca = Math.cos(ang), sa = Math.sin(ang);
    // Perpendicular offset and axial range per segment.
    const rec = ids.map((i) => {
      const o = i * 4;
      const x1 = c[o]!, y1 = c[o + 1]!, x2 = c[o + 2]!, y2 = c[o + 3]!;
      const t1 = x1 * ca + y1 * sa, t2 = x2 * ca + y2 * sa;
      return { i, d: -x1 * sa + y1 * ca, t0: Math.min(t1, t2), t1: Math.max(t1, t2) };
    }).sort((p, q) => p.d - q.d);
    // Merge collinear pieces into lines.
    const lines: LineGroup[] = [];
    for (const r of rec) {
      const last = lines[lines.length - 1];
      if (last && r.d - last.d < 0.25) {
        last.segs.push(r.i);
        last.t0 = Math.min(last.t0, r.t0);
        last.t1 = Math.max(last.t1, r.t1);
      } else lines.push({ d: r.d, t0: r.t0, t1: r.t1, segs: [r.i] });
    }
    let start = 0;
    const flush = (end: number) => {
      const cnt = end - start;
      if (cnt >= MIN_LINES) {
        const gaps: number[] = [];
        for (let k = start + 1; k < end; k++) gaps.push(lines[k]!.d - lines[k - 1]!.d);
        const sorted = gaps.slice().sort((p, q) => p - q);
        const s = sorted[sorted.length >> 1]!;
        if (s >= MIN_SPACING && s <= MAX_SPACING) {
          const segs: number[] = [];
          let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
          for (let k = start; k < end; k++) {
            for (const i of lines[k]!.segs) {
              segs.push(i);
              const o = i * 4;
              x0 = Math.min(x0, c[o]!, c[o + 2]!);
              x1 = Math.max(x1, c[o]!, c[o + 2]!);
              y0 = Math.min(y0, c[o + 1]!, c[o + 3]!);
              y1 = Math.max(y1, c[o + 1]!, c[o + 3]!);
            }
          }
          const maxLen = Math.max(...lines.slice(start, end).map((l) => l.t1 - l.t0));
          if (maxLen <= 24 * s + 4) {
            runs.push({ angle: ((ang * 180) / Math.PI + 180) % 180, spacing: s, segs, bbox: [x0, y0, x1, y1] });
          }
        }
      }
      start = end;
    };
    for (let k = 1; k <= lines.length; k++) {
      if (k === lines.length) {
        flush(k);
        break;
      }
      const prev = lines[k - 1]!;
      const cur = lines[k]!;
      const gap = cur.d - prev.d;
      const overlap = Math.min(prev.t1, cur.t1) - Math.max(prev.t0, cur.t0);
      const runCnt = k - start;
      let ref = gap;
      if (runCnt >= 2) {
        const gs: number[] = [];
        for (let m = start + 1; m < k; m++) gs.push(lines[m]!.d - lines[m - 1]!.d);
        gs.sort((p, q) => p - q);
        ref = gs[gs.length >> 1]!;
      }
      const regular = gap >= MIN_SPACING && gap <= MAX_SPACING && gap >= 0.7 * ref && gap <= 1.45 * ref;
      if (!regular || overlap <= 0) flush(k);
    }
  }

  // Cross / grid: merge runs of different angles whose bounding boxes overlap.
  const fam: HatchFamily[] = [];
  const used = new Uint8Array(runs.length);
  const ov = (a: Run['bbox'], b: Run['bbox']): number => {
    const w = Math.min(a[2], b[2]) - Math.max(a[0], b[0]);
    const h = Math.min(a[3], b[3]) - Math.max(a[1], b[1]);
    if (w <= 0 || h <= 0) return 0;
    const inter = w * h;
    const ua = (a[2] - a[0]) * (a[3] - a[1]);
    const ub = (b[2] - b[0]) * (b[3] - b[1]);
    return inter / Math.max(1e-9, Math.min(ua, ub));
  };
  for (let a = 0; a < runs.length; a++) {
    if (used[a]) continue;
    used[a] = 1;
    const group = [runs[a]!];
    for (let b = a + 1; b < runs.length; b++) {
      if (used[b]) continue;
      const rb = runs[b]!;
      const diff = Math.abs(rb.angle - group[0]!.angle);
      const ang = Math.min(diff, 180 - diff);
      if (ang >= 30 && ov(group[0]!.bbox, rb.bbox) >= 0.5 && group.length < 2) {
        used[b] = 1;
        group.push(rb);
      }
    }
    const angles = group.map((g) => Math.round(g.angle));
    const pattern = patternOfAngles(angles);
    const spacing = group.reduce((s, g) => s + g.spacing, 0) / group.length;
    const bbox: [number, number, number, number] = [Infinity, Infinity, -Infinity, -Infinity];
    let count = 0;
    for (const g of group) {
      bbox[0] = Math.min(bbox[0], g.bbox[0]);
      bbox[1] = Math.min(bbox[1], g.bbox[1]);
      bbox[2] = Math.max(bbox[2], g.bbox[2]);
      bbox[3] = Math.max(bbox[3], g.bbox[3]);
      count += g.segs.length;
    }
    const m = materialFor(pattern, spacing, 'wall');
    const idx = fam.length;
    fam.push({
      id: `${pattern}-a${angles.join('_')}-s${spacing.toFixed(1)}-n${idx}`,
      angles,
      spacing,
      count,
      bbox,
      pattern,
      material: m.material,
      confidence: m.confidence,
    });
    for (const g of group) {
      for (const i of g.segs) {
        member[i] = 1;
        familyOf[i] = idx;
      }
    }
  }
  return { families: fam, member, familyOf };
}

/** Share of a wall's boundary segments that are filled polygons (poche). */
export function fillShare(sheet: OneClickSheet, segs: readonly number[]): number {
  if (!segs.length) return 0;
  let f = 0;
  for (const i of segs) if (sheet.flags[i]! & F_FILL) f++;
  return f / segs.length;
}
