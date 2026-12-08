// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Gap closing. Door and window openings leave wall lines that stop and later
 * resume on the same line. Three kinds of virtual edge are proposed, each
 * recorded so the UI can show exactly what was assumed:
 *
 *  - collinear: two line ends that face each other on one line within `maxGap`
 *  - extension: a dangling end extended to the nearest edge it points at
 *  - weld: a dangling end snapped to a very close node
 *
 * A virtual edge is never drawn across existing linework.
 */

import { crossParams } from './geom';
import {
  CellGrid, EK_COLLINEAR, EK_EXTENSION, EK_WELD, newGrid, type Graph,
} from './planar';

export interface Bridge {
  kind: number;
  x1: number;
  y1: number;
  x2: number;
  y2: number;
}

export interface GapParams {
  /** Largest collinear gap, viewer units. */
  maxGap: number;
  /** Wall thickness estimate (0 = unknown). */
  thickness: number;
}

const COS_CONT = Math.cos((30 * Math.PI) / 180);
const COS_ARC = Math.cos((26 * Math.PI) / 180);
const COS_ANTI = Math.cos((7 * Math.PI) / 180);

export interface EndPoint {
  n: number;
  rx: number;
  ry: number;
  deg: number;
  /** Edge that ends here. */
  e: number;
}

/** Line ends: node + outward direction where an edge stops with no continuation. */
export function computeEnds(g: Graph): EndPoint[] {
  const nN = g.nx.length;
  const ends: EndPoint[] = [];
  for (let n = 0; n < nN; n++) {
    const lst = g.out[n];
    if (!lst || !lst.length) continue;
    const dirs: [number, number][] = [];
    for (const h of lst) {
      const e = h >> 1;
      const m = h & 1 ? g.ea[e]! : g.eb[e]!;
      const dx = g.nx[m]! - g.nx[n]!;
      const dy = g.ny[m]! - g.ny[n]!;
      const l = Math.hypot(dx, dy);
      dirs.push(l > 0 ? [dx / l, dy / l] : [0, 0]);
    }
    for (let i = 0; i < lst.length; i++) {
      const [dx, dy] = dirs[i]!;
      if (dx === 0 && dy === 0) continue;
      const rx = -dx, ry = -dy;
      let continues = false;
      for (let j = 0; j < lst.length; j++) {
        if (j === i) continue;
        if (dirs[j]![0] * rx + dirs[j]![1] * ry >= COS_CONT) {
          continues = true;
          break;
        }
      }
      if (!continues) ends.push({ n, rx, ry, deg: lst.length, e: lst[i]! >> 1 });
    }
  }
  return ends;
}

export function proposeBridges(g: Graph, p: GapParams): Bridge[] {
  const tol = g.tol;
  const T = p.thickness > 0 ? p.thickness : tol * 20;
  const nN = g.nx.length;
  const ends = computeEnds(g);
  if (!ends.length) return [];

  // Edge grid for crossing checks and extension hits.
  const E = g.ea.length;
  const ec = new Float64Array(E * 4);
  for (let e = 0; e < E; e++) {
    ec[e * 4] = g.nx[g.ea[e]!]!;
    ec[e * 4 + 1] = g.ny[g.ea[e]!]!;
    ec[e * 4 + 2] = g.nx[g.eb[e]!]!;
    ec[e * 4 + 3] = g.ny[g.eb[e]!]!;
  }
  const eg: CellGrid = newGrid(ec, E, tol);
  for (let e = 0; e < E; e++) eg.addSegment(e, ec[e * 4]!, ec[e * 4 + 1]!, ec[e * 4 + 2]!, ec[e * 4 + 3]!);
  const stamp = new Int32Array(E);
  let tick = 0;

  const crossesAny = (x1: number, y1: number, x2: number, y2: number, skipA: number, skipB: number): boolean => {
    tick++;
    let hit = false;
    eg.forEachCell(x1, y1, x2, y2, (c) => {
      if (hit) return;
      const lst = eg.cells[c];
      if (!lst) return;
      for (const e of lst) {
        if (stamp[e] === tick) continue;
        stamp[e] = tick;
        const a = g.ea[e]!, b = g.eb[e]!;
        if (a === skipA || a === skipB || b === skipA || b === skipB) continue;
        if (crossParams(x1, y1, x2, y2, ec[e * 4]!, ec[e * 4 + 1]!, ec[e * 4 + 2]!, ec[e * 4 + 3]!, 1e-6)) {
          hit = true;
          return;
        }
      }
    });
    return hit;
  };

  const bridges: Bridge[] = [];
  const done = new Set<number>();
  const push = (kind: number, a: number, b: number) => {
    const lo = Math.min(a, b), hi = Math.max(a, b);
    const k = lo * 4_194_304 + hi;
    if (done.has(k)) return;
    done.add(k);
    bridges.push({ kind, x1: g.nx[a]!, y1: g.ny[a]!, x2: g.nx[b]!, y2: g.ny[b]! });
  };

  // Collinear: end <-> end facing each other.
  const G = p.maxGap;
  const offTol = Math.max(2 * tol, 0.25 * T);
  const cell = Math.max(G, tol * 4);
  const buckets = new Map<number, number[]>();
  const bk = (cx: number, cy: number) => (cx + 1_000_000) * 2_000_003 + (cy + 1_000_000);
  ends.forEach((en, i) => {
    const k = bk(Math.floor(g.nx[en.n]! / cell), Math.floor(g.ny[en.n]! / cell));
    const b = buckets.get(k);
    if (b) b.push(i);
    else buckets.set(k, [i]);
  });
  const claimed = new Set<number>();
  for (let i = 0; i < ends.length; i++) {
    const a = ends[i]!;
    const ax = g.nx[a.n]!, ay = g.ny[a.n]!;
    const cx = Math.floor(ax / cell), cy = Math.floor(ay / cell);
    let best = -1;
    let bestD = Infinity;
    for (let di = -1; di <= 1; di++) {
      for (let dj = -1; dj <= 1; dj++) {
        const b = buckets.get(bk(cx + di, cy + dj));
        if (!b) continue;
        for (const j of b) {
          const o = ends[j]!;
          if (o.n === a.n) continue;
          const vx = g.nx[o.n]! - ax, vy = g.ny[o.n]! - ay;
          const d = Math.hypot(vx, vy);
          if (d <= tol * 1.5 || d > G || d >= bestD) continue;
          if (vx * a.rx + vy * a.ry <= 0) continue;
          const curved = (g.eflags[a.e]! & 4) !== 0 && (g.eflags[o.e]! & 4) !== 0;
          if (curved) {
            // Two arc ends: tangents turn toward each other, so test against the chord.
            if ((vx * a.rx + vy * a.ry) / d < COS_ARC) continue;
            if (-(vx * o.rx + vy * o.ry) / d < COS_ARC) continue;
          } else {
            if (Math.abs(vx * a.ry - vy * a.rx) > offTol) continue;
            if (Math.abs(vx * o.ry - vy * o.rx) > offTol) continue;
            if (a.rx * o.rx + a.ry * o.ry > -COS_ANTI) continue;
          }
          best = j;
          bestD = d;
        }
      }
    }
    if (best < 0) continue;
    const o = ends[best]!;
    if (crossesAny(ax, ay, g.nx[o.n]!, g.ny[o.n]!, a.n, o.n)) continue;
    push(EK_COLLINEAR, a.n, o.n);
    claimed.add(a.n);
    claimed.add(o.n);
  }

  // Dangling ends: weld to a very close node, else extend onto an edge.
  const weldD = Math.max(0.6 * T, 3 * tol);
  const nodeCell = Math.max(weldD, tol * 2);
  const nb = new Map<number, number[]>();
  for (let n = 0; n < nN; n++) {
    if (!g.out[n]?.length) continue;
    const k = bk(Math.floor(g.nx[n]! / nodeCell), Math.floor(g.ny[n]! / nodeCell));
    const b = nb.get(k);
    if (b) b.push(n);
    else nb.set(k, [n]);
  }
  for (const a of ends) {
    if (a.deg !== 1 || claimed.has(a.n)) continue;
    const ax = g.nx[a.n]!, ay = g.ny[a.n]!;
    const my = a.n;
    const cx = Math.floor(ax / nodeCell), cy = Math.floor(ay / nodeCell);
    let best = -1;
    let bestD = weldD;
    for (let di = -1; di <= 1; di++) {
      for (let dj = -1; dj <= 1; dj++) {
        const b = nb.get(bk(cx + di, cy + dj));
        if (!b) continue;
        for (const m of b) {
          if (m === my) continue;
          const vx = g.nx[m]! - ax, vy = g.ny[m]! - ay;
          const d = Math.hypot(vx, vy);
          if (d > bestD || d <= tol * 1.5) continue;
          if ((vx * a.rx + vy * a.ry) / d < 0.2) continue;
          best = m;
          bestD = d;
        }
      }
    }
    if (best >= 0) {
      if (!crossesAny(ax, ay, g.nx[best]!, g.ny[best]!, my, best)) {
        push(EK_WELD, my, best);
        continue;
      }
    }
    // Extension: nearest edge hit along the ray within weldD (+ a little).
    const reach = weldD * 1.5;
    const ex = ax + a.rx * reach, ey = ay + a.ry * reach;
    let bestT = Infinity;
    let hx = 0, hy = 0;
    tick++;
    eg.forEachCell(ax, ay, ex, ey, (c) => {
      const lst = eg.cells[c];
      if (!lst) return;
      for (const e of lst) {
        if (stamp[e] === tick) continue;
        stamp[e] = tick;
        if (g.ea[e] === my || g.eb[e] === my) continue;
        const r = rayHit(ax, ay, ex, ey, ec[e * 4]!, ec[e * 4 + 1]!, ec[e * 4 + 2]!, ec[e * 4 + 3]!);
        if (r !== null && r < bestT) {
          bestT = r;
          hx = ax + (ex - ax) * r;
          hy = ay + (ey - ay) * r;
        }
      }
    });
    if (bestT < Infinity) bridges.push({ kind: EK_EXTENSION, x1: ax, y1: ay, x2: hx, y2: hy });
  }
  return bridges;
}

/** Parameter along ray a->b where it meets segment c->d (inclusive of the far end), or null. */
function rayHit(
  ax: number, ay: number, bx: number, by: number,
  cx: number, cy: number, dx: number, dy: number,
): number | null {
  const rx = bx - ax, ry = by - ay;
  const sx = dx - cx, sy = dy - cy;
  const den = rx * sy - ry * sx;
  if (Math.abs(den) < 1e-12) return null;
  const t = ((cx - ax) * sy - (cy - ay) * sx) / den;
  const u = ((cx - ax) * ry - (cy - ay) * rx) / den;
  if (t <= 0 || t > 1 || u < -0.02 || u > 1.02) return null;
  return t;
}
