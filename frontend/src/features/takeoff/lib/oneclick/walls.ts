// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Wall detection from linework: pairs of parallel lines at a typical wall
 * thickness that overlap along their length. The strongest distance mode is
 * the sheet's wall thickness; other strong modes (thin partitions) are kept.
 */

import type { OneClickSheet, WallRun } from './types';

export interface WallPair {
  i: number;
  j: number;
  d: number;
  /** Centre line of the overlap. */
  x1: number;
  y1: number;
  x2: number;
  y2: number;
}

export interface WallScan {
  /** Strongest thickness mode (0 when none). */
  thickness: number;
  /** All accepted thickness bands [lo, hi]. */
  bands: [number, number][];
  pairs: WallPair[];
  /** 1 for every segment that is a wall line. */
  wallLine: Uint8Array;
}

const BIN = 0.5;

interface Rec { i: number; d: number; t0: number; t1: number }

/** Is there a line one more `dd` away from rec[k] in direction `dir` that overlaps it? */
function hasNeighbour(rec: Rec[], k: number, dir: 1 | -1, dd: number): boolean {
  const base = rec[k]!;
  const want = base.d + dir * dd;
  for (let m = k + dir; m >= 0 && m < rec.length; m += dir) {
    const r = rec[m]!;
    if ((r.d - want) * dir > 0.2 * dd) return false;
    if (Math.abs(r.d - want) <= 0.2 * dd && Math.min(r.t1, base.t1) - Math.max(r.t0, base.t0) > 0.5 * Math.min(r.t1 - r.t0, base.t1 - base.t0)) return true;
  }
  return false;
}

export function scanWalls(
  sheet: OneClickSheet, active: Uint8Array,
  range: { min: number; max: number },
): WallScan {
  const c = sheet.coords;
  const n = sheet.count;
  const wallLine = new Uint8Array(n);
  const minLen = Math.max(4, range.min * 2);
  const buckets: number[][] = Array.from({ length: 180 }, () => []);
  const ang = new Float64Array(n);
  for (let i = 0; i < n; i++) {
    if (!active[i]) continue;
    const o = i * 4;
    const dx = c[o + 2]! - c[o]!;
    const dy = c[o + 3]! - c[o + 1]!;
    if (Math.hypot(dx, dy) < minLen) continue;
    let a = Math.atan2(dy, dx);
    if (a < 0) a += Math.PI;
    if (a >= Math.PI) a -= Math.PI;
    ang[i] = a;
    buckets[Math.min(179, Math.floor((a * 180) / Math.PI))]!.push(i);
  }
  const nBins = Math.ceil(range.max / BIN) + 2;
  const hist = new Float64Array(nBins);
  const pairs: WallPair[] = [];
  const addPairs = (listA: number[], listB: number[] | null) => {
    // Sorted by perpendicular offset relative to the bucket centre axis.
    const all = listB ? listA.concat(listB) : listA;
    if (all.length < 2) return;
    let sx = 0, sy = 0;
    for (const i of all) {
      sx += Math.cos(2 * ang[i]!);
      sy += Math.sin(2 * ang[i]!);
    }
    const th = Math.atan2(sy, sx) / 2;
    const ca = Math.cos(th), sa = Math.sin(th);
    const rec = all.map((i) => {
      const o = i * 4;
      const x1 = c[o]!, y1 = c[o + 1]!, x2 = c[o + 2]!, y2 = c[o + 3]!;
      const t1 = x1 * ca + y1 * sa, t2 = x2 * ca + y2 * sa;
      const d1 = -x1 * sa + y1 * ca, d2 = -x2 * sa + y2 * ca;
      return { i, d: (d1 + d2) / 2, t0: Math.min(t1, t2), t1: Math.max(t1, t2) };
    }).sort((p, q) => p.d - q.d);
    for (let a = 0; a < rec.length; a++) {
      const ra = rec[a]!;
      for (let b = a + 1; b < rec.length; b++) {
        const rb = rec[b]!;
        const dd = rb.d - ra.d;
        if (dd > range.max) break;
        if (dd < range.min) continue;
        const lo = Math.max(ra.t0, rb.t0);
        const hi = Math.min(ra.t1, rb.t1);
        const ov = hi - lo;
        if (ov < minLen * 0.75) continue;
        // Faces of one wall share a line weight; a grid line next to a wall does not.
        const wa = sheet.widths[ra.i]!, wb = sheet.widths[rb.i]!;
        if (wa > 0 && wb > 0 && Math.min(wa, wb) / Math.max(wa, wb) < 0.75) continue;
        const shorter = Math.min(ra.t1 - ra.t0, rb.t1 - rb.t0);
        if (ov < 0.5 * shorter) continue;
        // A ladder of equally spaced lines (table rows, rulers, stairs) is not a wall.
        const ladder = hasNeighbour(rec, b, 1, dd) || hasNeighbour(rec, a, -1, dd);
        hist[Math.min(nBins - 1, Math.floor(dd / BIN))]! += ladder ? ov * 0.15 : ov;
        const dm = (ra.d + rb.d) / 2;
        pairs.push({
          i: ra.i, j: rb.i, d: dd,
          x1: lo * ca - dm * sa, y1: lo * sa + dm * ca,
          x2: hi * ca - dm * sa, y2: hi * sa + dm * ca,
        });
      }
    }
  };
  for (let b = 0; b < 180; b++) {
    const here = buckets[b]!;
    if (!here.length) continue;
    addPairs(here, buckets[(b + 1) % 180]!.length ? buckets[(b + 1) % 180]! : null);
  }
  // Strongest band (smoothed).
  let best = -1;
  let bestV = 0;
  for (let k = 1; k < nBins - 1; k++) {
    const v = hist[k - 1]! + hist[k]! + hist[k + 1]!;
    if (v > bestV) {
      bestV = v;
      best = k;
    }
  }
  if (best < 0 || bestV <= 0) return { thickness: 0, bands: [], pairs: [], wallLine };
  const bands: [number, number][] = [];
  const taken = new Uint8Array(nBins);
  const peaks: [number, number][] = [];
  for (let k = 1; k < nBins - 1; k++) {
    const v = hist[k - 1]! + hist[k]! + hist[k + 1]!;
    const centre = (k + 0.5) * BIN;
    const tBest = (best + 0.5) * BIN;
    if (centre > 3 * tBest || centre < tBest / 3) continue;
    if (v >= 0.3 * bestV && hist[k]! >= hist[k - 1]! && hist[k]! >= hist[k + 1]!) peaks.push([k, v]);
  }
  peaks.sort((p, q) => q[1] - p[1]);
  for (const [k] of peaks) {
    if (taken[k]) continue;
    for (let q = k - 2; q <= k + 2; q++) if (q >= 0 && q < nBins) taken[q] = 1;
    const centre = (k + 0.5) * BIN;
    bands.push([centre - Math.max(0.9, 0.12 * centre), centre + Math.max(0.9, 0.12 * centre)]);
  }
  let thickness = (best + 0.5) * BIN;
  {
    let sw = 0, sd = 0;
    for (const p of pairs) {
      if (Math.abs(p.d - thickness) <= Math.max(0.9, 0.12 * thickness)) {
        const l = Math.hypot(p.x2 - p.x1, p.y2 - p.y1);
        sw += l;
        sd += l * p.d;
      }
    }
    if (sw > 0) thickness = sd / sw;
  }
  const accepted: WallPair[] = [];
  for (const p of pairs) {
    if (bands.some(([lo, hi]) => p.d >= lo && p.d <= hi)) {
      accepted.push(p);
      wallLine[p.i] = 1;
      wallLine[p.j] = 1;
    }
  }
  return { thickness, bands, pairs: accepted, wallLine };
}

/** Merge pair centre lines into wall runs, extended to junctions. */
export function buildRuns(pairs: readonly WallPair[], thickness: number): WallRun[] {
  interface R { ax: number; ay: number; off: number; t0: number; t1: number; th: number; w: number }
  const list: R[] = [];
  for (const p of pairs) {
    const dx = p.x2 - p.x1, dy = p.y2 - p.y1;
    const l = Math.hypot(dx, dy);
    if (l < 1e-6) continue;
    let ax = dx / l, ay = dy / l;
    if (ax < -1e-9 || (Math.abs(ax) <= 1e-9 && ay < 0)) {
      ax = -ax;
      ay = -ay;
    }
    const t0 = p.x1 * ax + p.y1 * ay, t1 = p.x2 * ax + p.y2 * ay;
    list.push({ ax, ay, off: -p.x1 * ay + p.y1 * ax, t0: Math.min(t0, t1), t1: Math.max(t0, t1), th: p.d, w: l });
  }
  list.sort((a, b) => Math.atan2(a.ay, a.ax) - Math.atan2(b.ay, b.ax) || a.off - b.off);
  const merged: R[] = [];
  const used = new Uint8Array(list.length);
  const offTol = Math.max(0.6, 0.15 * thickness);
  const gapTol = 1.25 * thickness;
  for (let a = 0; a < list.length; a++) {
    if (used[a]) continue;
    used[a] = 1;
    const cur = { ...list[a]!, sum: list[a]!.th * list[a]!.w };
    let grew = true;
    while (grew) {
      grew = false;
      for (let b = 0; b < list.length; b++) {
        if (used[b]) continue;
        const o = list[b]!;
        const da = Math.abs(Math.atan2(cur.ax * o.ay - cur.ay * o.ax, cur.ax * o.ax + cur.ay * o.ay));
        if (da > 0.021) continue;
        if (Math.abs(o.off - cur.off) > offTol) continue;
        if (o.t0 > cur.t1 + gapTol || o.t1 < cur.t0 - gapTol) continue;
        used[b] = 1;
        cur.t0 = Math.min(cur.t0, o.t0);
        cur.t1 = Math.max(cur.t1, o.t1);
        cur.sum += o.th * o.w;
        cur.w += o.w;
        grew = true;
      }
    }
    merged.push({ ax: cur.ax, ay: cur.ay, off: cur.off, t0: cur.t0, t1: cur.t1, th: cur.sum / cur.w, w: cur.w });
  }
  // Extend run ends to perpendicular runs they meet (centre-to-centre lengths).
  const toXY = (r: R, t: number): [number, number] => [t * r.ax - r.off * r.ay, t * r.ay + r.off * r.ax];
  const out: WallRun[] = [];
  for (let a = 0; a < merged.length; a++) {
    const r = merged[a]!;
    let t0 = r.t0, t1 = r.t1;
    let d0 = Infinity, d1 = Infinity;
    for (let b = 0; b < merged.length; b++) {
      if (b === a) continue;
      const o = merged[b]!;
      const den = r.ax * o.ay - r.ay * o.ax;
      if (Math.abs(den) < 0.5) continue;
      const [px, py] = toXY(r, 0);
      const [qx, qy] = toXY(o, 0);
      const tr = ((qx - px) * o.ay - (qy - py) * o.ax) / den;
      const to = ((qx - px) * r.ay - (qy - py) * r.ax) / den;
      const reach = Math.max(r.th, o.th) * 0.75 + 0.5;
      if (to < o.t0 - reach || to > o.t1 + reach) continue;
      const e0 = Math.abs(tr - r.t0), e1 = Math.abs(tr - r.t1);
      if (e0 <= reach && e0 < d0 && e0 <= e1) {
        d0 = e0;
        t0 = tr;
      } else if (e1 <= reach && e1 < d1) {
        d1 = e1;
        t1 = tr;
      }
    }
    const [x1, y1] = toXY(r, t0);
    const [x2, y2] = toXY(r, t1);
    out.push({
      x1, y1, x2, y2, length: Math.hypot(x2 - x1, y2 - y1),
      thickness: r.th, source: 'pair', hatch: null,
    });
  }
  return out.filter((w) => w.length >= thickness).sort((a, b) => b.length - a.length);
}

/** Single heavy strokes as walls when no parallel pairs exist. */
export function strokeWalls(sheet: OneClickSheet, active: Uint8Array): WallRun[] {
  const widths: number[] = [];
  for (let i = 0; i < sheet.count; i++) if (active[i] && sheet.widths[i]! > 0) widths.push(sheet.widths[i]!);
  if (widths.length < 10) return [];
  widths.sort((a, b) => a - b);
  const med = widths[widths.length >> 1]!;
  const out: WallRun[] = [];
  for (let i = 0; i < sheet.count; i++) {
    if (!active[i]) continue;
    const w = sheet.widths[i]!;
    if (w < 2.5 * med || w < 1.5) continue;
    const o = i * 4;
    const x1 = sheet.coords[o]!, y1 = sheet.coords[o + 1]!, x2 = sheet.coords[o + 2]!, y2 = sheet.coords[o + 3]!;
    const length = Math.hypot(x2 - x1, y2 - y1);
    if (length < 8 * w) continue;
    out.push({ x1, y1, x2, y2, length, thickness: w, source: 'stroke', hatch: null });
  }
  return out;
}
