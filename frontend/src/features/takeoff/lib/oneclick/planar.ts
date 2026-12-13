// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Planarisation of a segment soup into a half-edge graph and its faces.
 *
 * Endpoints within `tol` merge into one node, segments are split where they
 * cross or where a node touches their interior, duplicate edges collapse, and
 * dangling spurs are pruned. Faces are traced with the face on the left, so a
 * bounded face has positive shoelace area and the outer boundary of every
 * connected component has negative area.
 */

import { crossParams, distToSegment } from './geom';

/** Edge origin: 0 = drawn linework, others are virtual edges added by gap closing. */
export const EK_DRAWN = 0;
export const EK_DOOR = 1;
export const EK_COLLINEAR = 2;
export const EK_EXTENSION = 3;
export const EK_WELD = 4;

export interface PlanarInput {
  /** x1,y1,x2,y2 per segment. */
  coords: ArrayLike<number>;
  count: number;
  /** Per-segment origin (`EK_*`); omitted = all drawn. */
  kind?: ArrayLike<number>;
  /** Per-segment flag bits ORed onto the resulting edges. */
  flags?: ArrayLike<number>;
}

export interface Graph {
  tol: number;
  nx: number[];
  ny: number[];
  ea: number[];
  eb: number[];
  ekind: number[];
  eflags: number[];
  /** Half-edge ids leaving each node, sorted by angle. */
  out: number[][];
  /** Position of each half-edge in its origin node's `out`. */
  pos: number[];
}

export interface Face {
  /** Node ids along the loop. */
  nodes: number[];
  /** Half-edge ids along the loop. */
  half: number[];
  area: number;
  comp: number;
}

export class CellGrid {
  readonly cells: (number[] | undefined)[];
  readonly cols: number;
  readonly rows: number;
  constructor(
    readonly ox: number, readonly oy: number, readonly cell: number,
    w: number, h: number,
  ) {
    this.cols = Math.max(1, Math.ceil(w / cell) + 1);
    this.rows = Math.max(1, Math.ceil(h / cell) + 1);
    this.cells = new Array(this.cols * this.rows);
  }
  cx(x: number): number {
    const c = Math.floor((x - this.ox) / this.cell);
    return c < 0 ? 0 : c >= this.cols ? this.cols - 1 : c;
  }
  cy(y: number): number {
    const r = Math.floor((y - this.oy) / this.cell);
    return r < 0 ? 0 : r >= this.rows ? this.rows - 1 : r;
  }
  add(c: number, id: number): void {
    const a = this.cells[c];
    if (a) a.push(id);
    else this.cells[c] = [id];
  }
  addSegment(id: number, x1: number, y1: number, x2: number, y2: number): void {
    this.forEachCell(x1, y1, x2, y2, (c) => this.add(c, id));
  }
  /** Visit every cell a segment crosses (column walk). */
  forEachCell(x1: number, y1: number, x2: number, y2: number, visit: (cell: number) => void): void {
    let ax = x1, ay = y1, bx = x2, by = y2;
    if (ax > bx) {
      ax = x2; ay = y2; bx = x1; by = y1;
    }
    const c0 = this.cx(ax);
    const c1 = this.cx(bx);
    const slope = bx !== ax ? (by - ay) / (bx - ax) : 0;
    for (let c = c0; c <= c1; c++) {
      let xa = c === c0 ? ax : this.ox + c * this.cell;
      let xb = c === c1 ? bx : this.ox + (c + 1) * this.cell;
      if (xa < ax) xa = ax;
      if (xb > bx) xb = bx;
      let ya: number, yb: number;
      if (bx === ax) {
        ya = Math.min(ay, by);
        yb = Math.max(ay, by);
      } else {
        const p = ay + (xa - ax) * slope;
        const q = ay + (xb - ax) * slope;
        ya = Math.min(p, q);
        yb = Math.max(p, q);
      }
      const r0 = this.cy(ya);
      const r1 = this.cy(yb);
      for (let r = r0; r <= r1; r++) visit(r * this.cols + c);
    }
  }
}

export function newGrid(coords: ArrayLike<number>, count: number, tol: number): CellGrid {
  let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
  let sumLen = 0;
  for (let i = 0; i < count; i++) {
    const o = i * 4;
    const a = coords[o]!, b = coords[o + 1]!, c = coords[o + 2]!, d = coords[o + 3]!;
    if (a < x0) x0 = a;
    if (c < x0) x0 = c;
    if (b < y0) y0 = b;
    if (d < y0) y0 = d;
    if (a > x1) x1 = a;
    if (c > x1) x1 = c;
    if (b > y1) y1 = b;
    if (d > y1) y1 = d;
    sumLen += Math.hypot(c - a, d - b);
  }
  if (!count) {
    x0 = y0 = 0;
    x1 = y1 = 1;
  }
  const w = Math.max(x1 - x0, tol);
  const h = Math.max(y1 - y0, tol);
  let cell = Math.max(4 * tol, (sumLen / Math.max(count, 1)) * 2);
  cell = Math.max(cell, Math.sqrt((w * h) / 250_000));
  return new CellGrid(x0 - tol, y0 - tol, cell, w + 2 * tol, h + 2 * tol);
}

export function buildGraph(inp: PlanarInput, tol: number, prune = true): Graph {
  const { coords, count } = inp;
  const nx: number[] = [];
  const ny: number[] = [];
  const hash = new Map<number, number[]>();
  const inv = 1 / tol;
  const keyOf = (cx: number, cy: number) => (cx + 4_194_304) * 8_388_608 + (cy + 4_194_304);

  const node = (x: number, y: number): number => {
    const cx = Math.floor(x * inv);
    const cy = Math.floor(y * inv);
    let best = -1;
    let bd = tol * tol;
    for (let i = -1; i <= 1; i++) {
      for (let j = -1; j <= 1; j++) {
        const b = hash.get(keyOf(cx + i, cy + j));
        if (!b) continue;
        for (const id of b) {
          const dx = nx[id]! - x;
          const dy = ny[id]! - y;
          const d = dx * dx + dy * dy;
          if (d <= bd) {
            bd = d;
            best = id;
          }
        }
      }
    }
    if (best >= 0) return best;
    const id = nx.length;
    nx.push(x);
    ny.push(y);
    const k = keyOf(cx, cy);
    const b = hash.get(k);
    if (b) b.push(id);
    else hash.set(k, [id]);
    return id;
  };

  const sa = new Int32Array(count);
  const sb = new Int32Array(count);
  for (let i = 0; i < count; i++) {
    const o = i * 4;
    sa[i] = node(coords[o]!, coords[o + 1]!);
    sb[i] = node(coords[o + 2]!, coords[o + 3]!);
  }
  const endpointNodes = nx.length;

  const grid = newGrid(coords, count, tol);
  for (let i = 0; i < count; i++) {
    if (sa[i] === sb[i]) continue;
    const o = i * 4;
    grid.addSegment(i, coords[o]!, coords[o + 1]!, coords[o + 2]!, coords[o + 3]!);
  }

  // splits[i] = flat [t, node, t, node, ...]
  const splits: (number[] | undefined)[] = new Array(count);
  const addSplit = (i: number, t: number, n: number) => {
    const a = splits[i];
    if (a) a.push(t, n);
    else splits[i] = [t, n];
  };

  // T contacts: a node lying within tol of another segment's interior.
  for (let n = 0; n < endpointNodes; n++) {
    const px = nx[n]!, py = ny[n]!;
    const c0 = grid.cx(px) - 1, c1 = grid.cx(px) + 1;
    const r0 = grid.cy(py) - 1, r1 = grid.cy(py) + 1;
    for (let r = Math.max(0, r0); r <= Math.min(grid.rows - 1, r1); r++) {
      for (let c = Math.max(0, c0); c <= Math.min(grid.cols - 1, c1); c++) {
        const lst = grid.cells[r * grid.cols + c];
        if (!lst) continue;
        for (const i of lst) {
          if (sa[i] === n || sb[i] === n) continue;
          const o = i * 4;
          const x1 = coords[o]!, y1 = coords[o + 1]!, x2 = coords[o + 2]!, y2 = coords[o + 3]!;
          const dx = x2 - x1, dy = y2 - y1;
          const l2 = dx * dx + dy * dy;
          if (l2 === 0) continue;
          const t = ((px - x1) * dx + (py - y1) * dy) / l2;
          const len = Math.sqrt(l2);
          if (t * len <= tol || (1 - t) * len <= tol) continue;
          if (distToSegment(px, py, x1, y1, x2, y2) <= tol) addSplit(i, t, n);
        }
      }
    }
  }

  // Proper crossings, processed once in the cell that holds the crossing.
  for (let c = 0; c < grid.cells.length; c++) {
    const lst = grid.cells[c];
    if (!lst || lst.length < 2) continue;
    for (let a = 0; a < lst.length; a++) {
      const i = lst[a]!;
      const oi = i * 4;
      const ax = coords[oi]!, ay = coords[oi + 1]!, bx = coords[oi + 2]!, by = coords[oi + 3]!;
      for (let b = a + 1; b < lst.length; b++) {
        const j = lst[b]!;
        if (sa[i] === sa[j] || sa[i] === sb[j] || sb[i] === sa[j] || sb[i] === sb[j]) continue;
        const oj = j * 4;
        const hit = crossParams(
          ax, ay, bx, by,
          coords[oj]!, coords[oj + 1]!, coords[oj + 2]!, coords[oj + 3]!,
        );
        if (!hit) continue;
        const [t, u] = hit;
        const x = ax + t * (bx - ax);
        const y = ay + t * (by - ay);
        const cc = grid.cy(y) * grid.cols + grid.cx(x);
        if (cc !== c) continue;
        const n = node(x, y);
        addSplit(i, t, n);
        addSplit(j, u, n);
      }
    }
  }

  // Build deduplicated edges.
  const ea: number[] = [];
  const eb: number[] = [];
  const ekind: number[] = [];
  const eflags: number[] = [];
  const seen = new Map<number, number>();
  const addEdge = (u: number, v: number, kind: number, flags: number) => {
    if (u === v) return;
    const lo = u < v ? u : v;
    const hi = u < v ? v : u;
    const k = lo * 4_194_304 + hi;
    const prev = seen.get(k);
    if (prev !== undefined) {
      if (kind < ekind[prev]!) ekind[prev] = kind;
      eflags[prev] = eflags[prev]! | flags;
      return;
    }
    seen.set(k, ea.length);
    ea.push(lo);
    eb.push(hi);
    ekind.push(kind);
    eflags.push(flags);
  };
  for (let i = 0; i < count; i++) {
    const kind = inp.kind ? inp.kind[i]! : 0;
    const fl = inp.flags ? inp.flags[i]! : 0;
    const sp = splits[i];
    if (!sp) {
      addEdge(sa[i]!, sb[i]!, kind, fl);
      continue;
    }
    const items: [number, number][] = [];
    for (let k = 0; k < sp.length; k += 2) items.push([sp[k]!, sp[k + 1]!]);
    items.sort((p, q) => p[0] - q[0]);
    let prev = sa[i]!;
    for (const [, n] of items) {
      addEdge(prev, n, kind, fl);
      prev = n;
    }
    addEdge(prev, sb[i]!, kind, fl);
  }

  return finishGraph(tol, nx, ny, ea, eb, ekind, eflags, prune);
}

function finishGraph(
  tol: number, nx: number[], ny: number[],
  ea0: number[], eb0: number[], ek0: number[], ef0: number[], prune: boolean,
): Graph {
  // Prune dangling spurs (degree-1 chains); they bound no face.
  const nN = nx.length;
  const deg = new Int32Array(nN);
  const incident: number[][] = new Array(nN);
  for (let e = 0; e < ea0.length; e++) {
    deg[ea0[e]!]!++;
    deg[eb0[e]!]!++;
    (incident[ea0[e]!] ??= []).push(e);
    (incident[eb0[e]!] ??= []).push(e);
  }
  const dead = new Uint8Array(ea0.length);
  const stack: number[] = [];
  if (prune) for (let n = 0; n < nN; n++) if (deg[n] === 1) stack.push(n);
  while (stack.length) {
    const n = stack.pop()!;
    if (deg[n] !== 1) continue;
    for (const e of incident[n] ?? []) {
      if (dead[e]) continue;
      dead[e] = 1;
      const o = ea0[e] === n ? eb0[e]! : ea0[e]!;
      deg[n]!--;
      deg[o]!--;
      if (deg[o] === 1) stack.push(o);
    }
  }
  const ea: number[] = [];
  const eb: number[] = [];
  const ekind: number[] = [];
  const eflags: number[] = [];
  for (let e = 0; e < ea0.length; e++) {
    if (dead[e]) continue;
    ea.push(ea0[e]!);
    eb.push(eb0[e]!);
    ekind.push(ek0[e]!);
    eflags.push(ef0[e]!);
  }
  const out: number[][] = new Array(nN);
  for (let e = 0; e < ea.length; e++) {
    (out[ea[e]!] ??= []).push(2 * e);
    (out[eb[e]!] ??= []).push(2 * e + 1);
  }
  const pos: number[] = new Array(ea.length * 2);
  const ang = (h: number): number => {
    const e = h >> 1;
    const from = h & 1 ? eb[e]! : ea[e]!;
    const to = h & 1 ? ea[e]! : eb[e]!;
    return Math.atan2(ny[to]! - ny[from]!, nx[to]! - nx[from]!);
  };
  for (let n = 0; n < nN; n++) {
    const lst = out[n];
    if (!lst) continue;
    const keyed = lst.map((h) => [ang(h), h] as const).sort((p, q) => p[0] - q[0]);
    for (let k = 0; k < keyed.length; k++) {
      lst[k] = keyed[k]![1];
      pos[keyed[k]![1]] = k;
    }
  }
  return { tol, nx, ny, ea, eb, ekind, eflags, out, pos };
}

export function halfFrom(g: Graph, h: number): number {
  return h & 1 ? g.eb[h >> 1]! : g.ea[h >> 1]!;
}
export function halfTo(g: Graph, h: number): number {
  return h & 1 ? g.ea[h >> 1]! : g.eb[h >> 1]!;
}

/** Connected component id per node (-1 for isolated). */
export function components(g: Graph): Int32Array {
  const comp = new Int32Array(g.nx.length).fill(-1);
  let id = 0;
  const stack: number[] = [];
  for (let s = 0; s < g.nx.length; s++) {
    if (comp[s] !== -1 || !g.out[s]) continue;
    comp[s] = id;
    stack.push(s);
    while (stack.length) {
      const n = stack.pop()!;
      for (const h of g.out[n]!) {
        const m = halfTo(g, h);
        if (comp[m] === -1) {
          comp[m] = id;
          stack.push(m);
        }
      }
    }
    id++;
  }
  return comp;
}

export function traceFaces(g: Graph, comp: Int32Array): Face[] {
  const H = g.ea.length * 2;
  const seen = new Uint8Array(H);
  const faces: Face[] = [];
  for (let h0 = 0; h0 < H; h0++) {
    if (seen[h0]) continue;
    const nodes: number[] = [];
    const half: number[] = [];
    let h = h0;
    let guard = 0;
    let area2 = 0;
    do {
      seen[h] = 1;
      const u = halfFrom(g, h);
      const v = halfTo(g, h);
      nodes.push(u);
      half.push(h);
      area2 += g.nx[u]! * g.ny[v]! - g.nx[v]! * g.ny[u]!;
      const lst = g.out[v]!;
      const p = g.pos[h ^ 1]!;
      h = lst[(p - 1 + lst.length) % lst.length]!;
      if (++guard > H + 2) break;
    } while (h !== h0);
    faces.push({ nodes, half, area: area2 / 2, comp: comp[nodes[0]!]! });
  }
  return faces;
}
