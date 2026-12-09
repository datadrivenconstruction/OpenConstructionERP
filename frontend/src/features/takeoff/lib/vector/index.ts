// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Static uniform-grid spatial index over line segments (CSR layout).
 *
 * Built once per page (in the worker), queried on every pointer move. Each
 * segment is registered only in the cells it actually crosses (column walk), so
 * a long diagonal costs its length in cells, not its bounding box. Segments
 * crossing more than `MAX_CELLS_PER_SEGMENT` cells go to a short `longs` list
 * that every query scans; real sheets have few of them (frames, grid lines).
 */

import type { SegmentIndexData } from './types';

const MAX_CELLS_PER_SEGMENT = 400;
const MAX_CELLS_TOTAL = 4_000_000;

export function distanceToSegment(
  px: number, py: number,
  x1: number, y1: number, x2: number, y2: number,
): number {
  const dx = x2 - x1;
  const dy = y2 - y1;
  const l2 = dx * dx + dy * dy;
  let t = l2 > 0 ? ((px - x1) * dx + (py - y1) * dy) / l2 : 0;
  t = t < 0 ? 0 : t > 1 ? 1 : t;
  return Math.hypot(px - (x1 + t * dx), py - (y1 + t * dy));
}

/** Visit every grid cell the segment crosses (column walk, conservative). */
function walkCells(
  d: { originX: number; originY: number; cellSize: number; cols: number; rows: number },
  x1: number, y1: number, x2: number, y2: number,
  visit: (cell: number) => void,
): number {
  const inv = 1 / d.cellSize;
  let ax = x1, ay = y1, bx = x2, by = y2;
  if (ax > bx) {
    ax = x2; ay = y2; bx = x1; by = y1;
  }
  const c0 = Math.max(0, Math.min(d.cols - 1, Math.floor((ax - d.originX) * inv)));
  const c1 = Math.max(0, Math.min(d.cols - 1, Math.floor((bx - d.originX) * inv)));
  const slope = bx !== ax ? (by - ay) / (bx - ax) : 0;
  let n = 0;
  for (let c = c0; c <= c1; c++) {
    let xa = c === c0 ? ax : d.originX + c * d.cellSize;
    let xb = c === c1 ? bx : d.originX + (c + 1) * d.cellSize;
    if (xa < ax) xa = ax;
    if (xb > bx) xb = bx;
    let ya: number, yb: number;
    if (bx === ax) {
      ya = Math.min(ay, by);
      yb = Math.max(ay, by);
    } else {
      const y0 = ay + (xa - ax) * slope;
      const y1c = ay + (xb - ax) * slope;
      ya = Math.min(y0, y1c);
      yb = Math.max(y0, y1c);
    }
    const r0 = Math.max(0, Math.min(d.rows - 1, Math.floor((ya - d.originY) * inv)));
    const r1 = Math.max(0, Math.min(d.rows - 1, Math.floor((yb - d.originY) * inv)));
    for (let r = r0; r <= r1; r++) {
      visit(r * d.cols + c);
      n++;
    }
  }
  return n;
}

export function buildIndex(coords: Float32Array, count: number): SegmentIndexData {
  let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
  for (let i = 0; i < count; i++) {
    const o = i * 4;
    const xa = coords[o]!, ya = coords[o + 1]!, xb = coords[o + 2]!, yb = coords[o + 3]!;
    if (xa < minX) minX = xa;
    if (xb < minX) minX = xb;
    if (ya < minY) minY = ya;
    if (yb < minY) minY = yb;
    if (xa > maxX) maxX = xa;
    if (xb > maxX) maxX = xb;
    if (ya > maxY) maxY = ya;
    if (yb > maxY) maxY = yb;
  }
  if (count === 0) {
    minX = minY = 0;
    maxX = maxY = 1;
  }
  const w = Math.max(maxX - minX, 1e-3);
  const h = Math.max(maxY - minY, 1e-3);
  // ~2 segments per cell on average, bounded total.
  let cellSize = Math.sqrt((w * h) / Math.max(1, count / 2));
  cellSize = Math.max(cellSize, Math.max(w, h) / 2048, 1e-3);
  let cols = Math.max(1, Math.ceil(w / cellSize));
  let rows = Math.max(1, Math.ceil(h / cellSize));
  while (cols * rows > MAX_CELLS_TOTAL) {
    cellSize *= 1.5;
    cols = Math.max(1, Math.ceil(w / cellSize));
    rows = Math.max(1, Math.ceil(h / cellSize));
  }
  const geom = { originX: minX, originY: minY, cellSize, cols, rows };
  const cells = cols * rows;
  const cellStart = new Uint32Array(cells + 1);
  const isLong = new Uint8Array(count);
  const longList: number[] = [];

  // Pass 1: count.
  for (let i = 0; i < count; i++) {
    const o = i * 4;
    let nCells = 0;
    nCells = walkCells(geom, coords[o]!, coords[o + 1]!, coords[o + 2]!, coords[o + 3]!, () => {});
    if (nCells > MAX_CELLS_PER_SEGMENT) {
      isLong[i] = 1;
      longList.push(i);
      continue;
    }
    walkCells(geom, coords[o]!, coords[o + 1]!, coords[o + 2]!, coords[o + 3]!, (c) => {
      cellStart[c + 1]!++;
    });
  }
  for (let c = 0; c < cells; c++) cellStart[c + 1] = cellStart[c + 1]! + cellStart[c]!;
  const cellItems = new Uint32Array(cellStart[cells]!);
  const fill = new Uint32Array(cells);
  // Pass 2: fill.
  for (let i = 0; i < count; i++) {
    if (isLong[i]) continue;
    const o = i * 4;
    walkCells(geom, coords[o]!, coords[o + 1]!, coords[o + 2]!, coords[o + 3]!, (c) => {
      cellItems[cellStart[c]! + fill[c]!++] = i;
    });
  }
  return { coords, count, ...geom, cellStart, cellItems, longs: Uint32Array.from(longList) };
}

export class SegmentIndex {
  private readonly stamp: Uint32Array;
  private tick = 0;

  constructor(readonly data: SegmentIndexData) {
    this.stamp = new Uint32Array(data.count);
  }

  static build(coords: Float32Array, count: number): SegmentIndex {
    return new SegmentIndex(buildIndex(coords, count));
  }

  get count(): number {
    return this.data.count;
  }

  /** Segment endpoints as `[x1, y1, x2, y2]`. */
  segment(i: number): [number, number, number, number] {
    const o = i * 4;
    const c = this.data.coords;
    return [c[o]!, c[o + 1]!, c[o + 2]!, c[o + 3]!];
  }

  /**
   * Ids of segments within `r` of (x, y), nearest first, at most `limit`.
   * Each entry is `[id, distance]` flattened into the returned arrays.
   */
  query(x: number, y: number, r: number, limit = 64): { ids: number[]; dists: number[] } {
    const d = this.data;
    const ids: number[] = [];
    const dists: number[] = [];
    if (d.count === 0 || !(r >= 0)) return { ids, dists };
    if (++this.tick === 0xffffffff) {
      this.stamp.fill(0);
      this.tick = 1;
    }
    const tick = this.tick;
    const inv = 1 / d.cellSize;
    const c0 = Math.max(0, Math.floor((x - r - d.originX) * inv));
    const c1 = Math.min(d.cols - 1, Math.floor((x + r - d.originX) * inv));
    const r0 = Math.max(0, Math.floor((y - r - d.originY) * inv));
    const r1 = Math.min(d.rows - 1, Math.floor((y + r - d.originY) * inv));
    const co = d.coords;
    const consider = (id: number) => {
      if (this.stamp[id] === tick) return;
      this.stamp[id] = tick;
      const o = id * 4;
      const dist = distanceToSegment(x, y, co[o]!, co[o + 1]!, co[o + 2]!, co[o + 3]!);
      if (dist <= r) {
        ids.push(id);
        dists.push(dist);
      }
    };
    for (let rr = r0; rr <= r1; rr++) {
      for (let cc = c0; cc <= c1; cc++) {
        const cell = rr * d.cols + cc;
        for (let k = d.cellStart[cell]!; k < d.cellStart[cell + 1]!; k++) consider(d.cellItems[k]!);
      }
    }
    for (let k = 0; k < d.longs.length; k++) consider(d.longs[k]!);
    if (ids.length <= 1) return { ids, dists };
    const order = ids.map((_, i) => i).sort((a, b) => dists[a]! - dists[b]!).slice(0, limit);
    return { ids: order.map((i) => ids[i]!), dists: order.map((i) => dists[i]!) };
  }

  /** Segments whose bounding box intersects the rectangle (for region fills / sweeps). */
  queryRect(minX: number, minY: number, maxX: number, maxY: number): number[] {
    const d = this.data;
    const out: number[] = [];
    if (d.count === 0) return out;
    if (++this.tick === 0xffffffff) {
      this.stamp.fill(0);
      this.tick = 1;
    }
    const tick = this.tick;
    const inv = 1 / d.cellSize;
    const c0 = Math.max(0, Math.floor((minX - d.originX) * inv));
    const c1 = Math.min(d.cols - 1, Math.floor((maxX - d.originX) * inv));
    const r0 = Math.max(0, Math.floor((minY - d.originY) * inv));
    const r1 = Math.min(d.rows - 1, Math.floor((maxY - d.originY) * inv));
    const co = d.coords;
    const consider = (id: number) => {
      if (this.stamp[id] === tick) return;
      this.stamp[id] = tick;
      const o = id * 4;
      const lx = Math.min(co[o]!, co[o + 2]!), hx = Math.max(co[o]!, co[o + 2]!);
      const ly = Math.min(co[o + 1]!, co[o + 3]!), hy = Math.max(co[o + 1]!, co[o + 3]!);
      if (hx >= minX && lx <= maxX && hy >= minY && ly <= maxY) out.push(id);
    };
    for (let rr = r0; rr <= r1; rr++) {
      for (let cc = c0; cc <= c1; cc++) {
        const cell = rr * d.cols + cc;
        for (let k = d.cellStart[cell]!; k < d.cellStart[cell + 1]!; k++) consider(d.cellItems[k]!);
      }
    }
    for (let k = 0; k < d.longs.length; k++) consider(d.longs[k]!);
    return out;
  }
}
