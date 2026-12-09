// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * View regions: rectangular frames on a sheet that hold one drawing view
 * (plan, section, detail). Found from axis-aligned vector rectangles so a
 * scale note can be tied to the view it belongs to.
 */
import type { VectorSheet } from '../vector/sheet';

export type Box = [number, number, number, number];

export interface ViewRegion {
  id: string;
  bbox: Box;
  /** Fraction of the page area. */
  areaFrac: number;
}

interface Line1D {
  pos: number;
  a: number;
  b: number;
}

const POS_TOL = 1.2;
const END_TOL = 3;
const MAX_LINES = 1500;

function mergeCollinear(lines: Line1D[]): Line1D[] {
  const sorted = [...lines].sort((p, q) => p.pos - q.pos || p.a - q.a);
  const out: Line1D[] = [];
  for (const l of sorted) {
    const last = out[out.length - 1];
    if (last && Math.abs(l.pos - last.pos) <= POS_TOL && l.a <= last.b + 1.5) last.b = Math.max(last.b, l.b);
    else out.push({ ...l });
  }
  return out;
}

export function boxContains(box: Box, x: number, y: number, pad = 0): boolean {
  return x >= box[0] - pad && x <= box[2] + pad && y >= box[1] - pad && y <= box[3] + pad;
}

export function boxArea(b: Box): number {
  return Math.max(0, b[2] - b[0]) * Math.max(0, b[3] - b[1]);
}

export function detectViewRegions(sheet: Pick<VectorSheet, 'count' | 'segment' | 'width' | 'height'>): ViewRegion[] {
  const W = sheet.width;
  const H = sheet.height;
  if (!(W > 0 && H > 0) || sheet.count === 0) return [];
  const minLen = 0.12 * Math.min(W, H);
  const hs: Line1D[] = [];
  const vs: Line1D[] = [];
  for (let i = 0; i < sheet.count; i++) {
    const [x1, y1, x2, y2] = sheet.segment(i);
    const dx = Math.abs(x2 - x1);
    const dy = Math.abs(y2 - y1);
    if (dy <= 0.4 && dx >= minLen * 0.2) hs.push({ pos: (y1 + y2) / 2, a: Math.min(x1, x2), b: Math.max(x1, x2) });
    else if (dx <= 0.4 && dy >= minLen * 0.2) vs.push({ pos: (x1 + x2) / 2, a: Math.min(y1, y2), b: Math.max(y1, y2) });
  }
  const mh = mergeCollinear(hs).filter((l) => l.b - l.a >= minLen).slice(0, MAX_LINES);
  const mv = mergeCollinear(vs).filter((l) => l.b - l.a >= minLen).slice(0, MAX_LINES);
  mh.sort((p, q) => p.pos - q.pos);
  const hasV = (x: number, y0: number, y1: number) =>
    mv.some((v) => Math.abs(v.pos - x) <= END_TOL && v.a <= y0 + END_TOL && v.b >= y1 - END_TOL);
  const found: Box[] = [];
  for (let i = 0; i < mh.length; i++) {
    for (let j = i + 1; j < mh.length; j++) {
      const top = mh[i]!;
      const bot = mh[j]!;
      if (bot.pos - top.pos < minLen) continue;
      if (Math.abs(top.a - bot.a) > END_TOL || Math.abs(top.b - bot.b) > END_TOL) continue;
      const x0 = Math.min(top.a, bot.a);
      const x1 = Math.max(top.b, bot.b);
      if (hasV(x0, top.pos, bot.pos) && hasV(x1, top.pos, bot.pos)) found.push([x0, top.pos, x1, bot.pos]);
    }
  }
  const pageArea = W * H;
  return found
    .map((bbox) => ({ bbox, areaFrac: boxArea(bbox) / pageArea }))
    .filter((r) => r.areaFrac >= 0.03 && r.areaFrac <= 0.85)
    .sort((p, q) => p.bbox[1] - q.bbox[1] || p.bbox[0] - q.bbox[0])
    .map((r, i) => ({ id: `v${i + 1}`, bbox: r.bbox, areaFrac: r.areaFrac }));
}

/**
 * View a point belongs to: the smallest frame containing it, else the nearest
 * frame whose bottom edge lies just above it (captions sit under their view).
 */
export function regionOfPoint(regions: readonly ViewRegion[], x: number, y: number, pageH: number): string | undefined {
  let best: ViewRegion | undefined;
  for (const r of regions) {
    if (boxContains(r.bbox, x, y) && (!best || boxArea(r.bbox) < boxArea(best.bbox))) best = r;
  }
  if (best) return best.id;
  let cap: ViewRegion | undefined;
  let capGap = Infinity;
  for (const r of regions) {
    const gap = y - r.bbox[3];
    if (gap >= 0 && gap <= 0.1 * pageH && x >= r.bbox[0] && x <= r.bbox[2] && gap < capGap) {
      cap = r;
      capGap = gap;
    }
  }
  return cap?.id;
}
