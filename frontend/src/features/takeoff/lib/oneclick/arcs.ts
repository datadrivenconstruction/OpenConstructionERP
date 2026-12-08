// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Arc chains and door swings.
 *
 * Curves reach us as short straight pieces. A chain of pieces joined through
 * degree-2 nodes with a steady turn is fitted with a circle. A quarter-ish arc
 * of door radius with a leaf from its centre is a door swing: both are removed
 * from the room topology and replaced by one virtual edge along the opening.
 */

import type { DoorSwing, OneClickSheet } from './types';
import { CellGrid, newGrid } from './planar';

export interface ArcChain {
  segs: number[];
  cx: number;
  cy: number;
  r: number;
  /** Total turning in radians (absolute). */
  sweep: number;
  closed: boolean;
  /** First and last vertex. */
  ax: number;
  ay: number;
  bx: number;
  by: number;
}

export interface ArcResult {
  arcs: ArcChain[];
  doors: DoorSwing[];
  /** Segments to drop from the topology (door arcs and leaves). */
  doorSegs: Set<number>;
}

export function findArcs(
  sheet: OneClickSheet, active: Uint8Array, tol: number,
  doorRadius: [number, number] | null,
): ArcResult {
  const c = sheet.coords;
  const n = sheet.count;
  const inv = 1 / tol;
  const nodes = new Map<number, number[]>();
  const nx: number[] = [];
  const ny: number[] = [];
  const key = (cx: number, cy: number) => (cx + 4_194_304) * 8_388_608 + (cy + 4_194_304);
  const nodeOf = (x: number, y: number): number => {
    const cx = Math.floor(x * inv), cy = Math.floor(y * inv);
    for (let i = -1; i <= 1; i++) {
      for (let j = -1; j <= 1; j++) {
        const b = nodes.get(key(cx + i, cy + j));
        if (!b) continue;
        for (const id of b) if (Math.hypot(nx[id]! - x, ny[id]! - y) <= tol) return id;
      }
    }
    const id = nx.length;
    nx.push(x);
    ny.push(y);
    const k = key(cx, cy);
    const b = nodes.get(k);
    if (b) b.push(id);
    else nodes.set(k, [id]);
    return id;
  };
  const sa = new Int32Array(n).fill(-1);
  const sb = new Int32Array(n).fill(-1);
  const inc: number[][] = [];
  for (let i = 0; i < n; i++) {
    if (!active[i]) continue;
    const o = i * 4;
    if (Math.hypot(c[o + 2]! - c[o]!, c[o + 3]! - c[o + 1]!) < 0.05) continue;
    const a = nodeOf(c[o]!, c[o + 1]!);
    const b = nodeOf(c[o + 2]!, c[o + 3]!);
    if (a === b) continue;
    sa[i] = a;
    sb[i] = b;
    (inc[a] ??= []).push(i);
    (inc[b] ??= []).push(i);
  }
  const visited = new Uint8Array(n);
  const arcs: ArcChain[] = [];
  for (let s = 0; s < n; s++) {
    if (sa[s]! < 0 || visited[s]) continue;
    // Walk both ways through degree-2 nodes.
    const segs: number[] = [s];
    const verts: number[] = [sa[s]!, sb[s]!];
    visited[s] = 1;
    let closed = false;
    for (const dir of [1, -1]) {
      for (;;) {
        const end = dir === 1 ? verts[verts.length - 1]! : verts[0]!;
        const lst = inc[end]!;
        if (lst.length !== 2) break;
        const nxt = lst[0] === (dir === 1 ? segs[segs.length - 1] : segs[0]) ? lst[1]! : lst[0]!;
        if (nxt === (dir === 1 ? segs[segs.length - 1] : segs[0])) break;
        if (visited[nxt]) {
          if (dir === 1 && (nxt === segs[0])) closed = true;
          break;
        }
        const other = sa[nxt] === end ? sb[nxt]! : sa[nxt]!;
        const prevV = dir === 1 ? verts[verts.length - 2]! : verts[1]!;
        const ix = nx[end]! - nx[prevV]!, iy = ny[end]! - ny[prevV]!;
        const ox = nx[other]! - nx[end]!, oy = ny[other]! - ny[end]!;
        const turn = Math.abs(Math.atan2(ix * oy - iy * ox, ix * ox + iy * oy));
        if (turn > (40 * Math.PI) / 180) break;
        visited[nxt] = 1;
        if (dir === 1) {
          segs.push(nxt);
          verts.push(other);
        } else {
          segs.unshift(nxt);
          verts.unshift(other);
        }
      }
    }
    if (segs.length < 4) continue;
    if (verts[0] === verts[verts.length - 1]) closed = true;
    const arc = fitArc(segs, verts, nx, ny, tol, closed);
    if (arc) arcs.push(arc);
  }

  const doors: DoorSwing[] = [];
  const doorSegs = new Set<number>();
  if (doorRadius) {
    const live = new Uint8Array(n);
    for (let i = 0; i < n; i++) if (sa[i]! >= 0) live[i] = 1;
    const grid: CellGrid = newGrid(c, n, tol);
    for (let i = 0; i < n; i++) {
      if (!live[i]) continue;
      const o = i * 4;
      grid.addSegment(i, c[o]!, c[o + 1]!, c[o + 2]!, c[o + 3]!);
    }
    for (const a of arcs) {
      if (a.closed) continue;
      const deg = (a.sweep * 180) / Math.PI;
      if (deg < 55 || deg > 125) continue;
      if (a.r < doorRadius[0] || a.r > doorRadius[1]) continue;
      // Leaf: a straight piece from the centre to one arc end.
      let leaf = -1;
      let tipIsA = false;
      const ci = grid.cx(a.cx), cj = grid.cy(a.cy);
      for (let r = Math.max(0, cj - 1); r <= Math.min(grid.rows - 1, cj + 1) && leaf < 0; r++) {
        for (let q = Math.max(0, ci - 1); q <= Math.min(grid.cols - 1, ci + 1) && leaf < 0; q++) {
          for (const i of grid.cells[r * grid.cols + q] ?? []) {
            if (a.segs.includes(i)) continue;
            const o = i * 4;
            const e1 = [c[o]!, c[o + 1]!], e2 = [c[o + 2]!, c[o + 3]!];
            for (const [h, t] of [[e1, e2], [e2, e1]] as const) {
              if (Math.hypot(h[0]! - a.cx, h[1]! - a.cy) > tol * 2.5 + 0.03 * a.r) continue;
              const len = Math.hypot(t[0]! - h[0]!, t[1]! - h[1]!);
              if (Math.abs(len - a.r) > 0.18 * a.r + tol * 2) continue;
              const dA = Math.hypot(t[0]! - a.ax, t[1]! - a.ay);
              const dB = Math.hypot(t[0]! - a.bx, t[1]! - a.by);
              if (Math.min(dA, dB) > tol * 3 + 0.06 * a.r) continue;
              leaf = i;
              tipIsA = dA <= dB;
              break;
            }
            if (leaf >= 0) break;
          }
        }
      }
      if (leaf < 0 && (deg < 75 || deg > 105)) continue;
      for (const s of a.segs) doorSegs.add(s);
      if (leaf >= 0) doorSegs.add(leaf);
      if (leaf >= 0) {
        const tx = tipIsA ? a.bx : a.ax;
        const ty = tipIsA ? a.by : a.ay;
        doors.push({ x: a.cx, y: a.cy, radius: a.r, tipX: tx, tipY: ty });
      } else {
        doors.push({ x: a.cx, y: a.cy, radius: a.r, tipX: a.ax, tipY: a.ay });
        doors.push({ x: a.cx, y: a.cy, radius: a.r, tipX: a.bx, tipY: a.by });
      }
    }
  }
  return { arcs, doors, doorSegs };
}

function fitArc(
  segs: number[], verts: number[], nx: number[], ny: number[], tol: number, closed: boolean,
): ArcChain | null {
  const pts = verts.map((v) => [nx[v]!, ny[v]!] as const);
  const m = pts.length;
  if (m < 4) return null;
  // Steady turn.
  let sign = 0;
  let sweep = 0;
  let minL = Infinity, maxL = 0;
  for (let i = 0; i + 1 < m; i++) {
    const l = Math.hypot(pts[i + 1]![0] - pts[i]![0], pts[i + 1]![1] - pts[i]![1]);
    minL = Math.min(minL, l);
    maxL = Math.max(maxL, l);
  }
  if (maxL > 4 * minL + 4 * tol) return null;
  const limit = closed ? m : m - 1;
  for (let i = 1; i < limit; i++) {
    const a = pts[i - 1]!, b = pts[i]!, d = pts[(i + 1) % m]!;
    const cr = (b[0] - a[0]) * (d[1] - b[1]) - (b[1] - a[1]) * (d[0] - b[0]);
    const dt = (b[0] - a[0]) * (d[0] - b[0]) + (b[1] - a[1]) * (d[1] - b[1]);
    const turn = Math.atan2(cr, dt);
    if (Math.abs(turn) > (40 * Math.PI) / 180) return null;
    if (Math.abs(turn) < 0.02) continue;
    const s = Math.sign(turn);
    if (sign === 0) sign = s;
    else if (s !== sign) return null;
    sweep += Math.abs(turn);
  }
  if (sweep < 0.35) return null;
  // Kasa circle fit.
  let sx = 0, sy = 0;
  for (const p of pts) {
    sx += p[0];
    sy += p[1];
  }
  const mx = sx / m, my = sy / m;
  let suu = 0, svv = 0, suv = 0, suuu = 0, svvv = 0, suvv = 0, svuu = 0;
  for (const p of pts) {
    const u = p[0] - mx, v = p[1] - my;
    suu += u * u;
    svv += v * v;
    suv += u * v;
    suuu += u * u * u;
    svvv += v * v * v;
    suvv += u * v * v;
    svuu += v * u * u;
  }
  const det = suu * svv - suv * suv;
  if (Math.abs(det) < 1e-9) return null;
  const uc = (svv * (suuu + suvv) / 2 - suv * (svvv + svuu) / 2) / det;
  const vc = (suu * (svvv + svuu) / 2 - suv * (suuu + suvv) / 2) / det;
  const cx = uc + mx, cy = vc + my;
  let r = 0;
  for (const p of pts) r += Math.hypot(p[0] - cx, p[1] - cy);
  r /= m;
  if (!(r > 0)) return null;
  for (const p of pts) if (Math.abs(Math.hypot(p[0] - cx, p[1] - cy) - r) > Math.max(0.05 * r, 2 * tol)) return null;
  const a = pts[0]!, b = pts[m - 1]!;
  return { segs, cx, cy, r, sweep, closed, ax: a[0], ay: a[1], bx: b[0], by: b[1] };
}
