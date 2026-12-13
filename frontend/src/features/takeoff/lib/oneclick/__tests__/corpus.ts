// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { OneClickEngine } from '../engine';
import { defaultParams, generatePlan, rasterIoU, rng, type PlanParams } from './planGen';

export function variant(seed: number): PlanParams {
  const r = rng(seed * 7919);
  const pick = <T,>(a: T[]): T => a[Math.floor(r() * a.length)]!;
  const p = defaultParams(seed);
  p.upm = pick([14.17, 28.35, 56.7, 18, 42]);
  p.thicknessM = pick([0.15, 0.2, 0.25, 0.3]);
  p.rooms = 3 + Math.floor(r() * 7);
  p.widthM = 9 + r() * 9;
  p.heightM = 7 + r() * 6;
  p.doorJambs = r() < 0.7;
  p.doorArcs = r() < 0.8;
  p.doorLeaf = r() < 0.7;
  p.hatch = r() < 0.6;
  p.windows = r() < 0.5;
  p.columns = r() < 0.6;
  p.furniture = r() < 0.7;
  p.attachedFurniture = r() < 0.5;
  p.gridLines = r() < 0.5;
  p.noise = r() < 0.5;
  p.closet = r() < 0.5;
  p.titleBlock = r() < 0.7;
  p.rotateDeg = pick([0, 0, 90, 17, 45, 180]);
  p.mirror = r() < 0.3;
  p.arcsUnflagged = r() < 0.2;
  const k = r();
  p.kind = k < 0.08 ? 'circle' : k < 0.16 ? 'stadium' : 'plan';
  return p;
}

export interface CaseResult {
  seed: number;
  kind: string;
  ok: boolean;
  iou: number;
  areaErrPct: number;
  confidence: number;
  mode: string;
  nested: boolean;
  reason?: string;
  ms: number;
}

export function evaluate(seeds: number[], givenScale: boolean): { results: CaseResult[]; allRooms: { seed: number; truth: number; found: number; matched: number; extra: number }[] } {
  const results: CaseResult[] = [];
  const allRooms: { seed: number; truth: number; found: number; matched: number; extra: number }[] = [];
  for (const seed of seeds) {
    const p = variant(seed);
    const plan = generatePlan(p);
    const eng = new OneClickEngine(plan.sheet, givenScale ? { unitsPerMetre: p.upm } : {});
    const cell = Math.max(0.5, p.upm * 0.04);
    for (const room of plan.rooms) {
      const c = room.clicks[0]!;
      const t0 = performance.now();
      const res = eng.roomAt(c.x, c.y);
      const ms = performance.now() - t0;
      if (!res.ok) {
        results.push({ seed, kind: p.kind ?? 'plan', ok: false, iou: 0, areaErrPct: 100, confidence: 0, mode: '-', nested: room.nested, reason: res.diag.reason, ms });
        continue;
      }
      const m = rasterIoU(res.room, room, cell);
      results.push({
        seed, kind: p.kind ?? 'plan', ok: true, iou: m.iou,
        areaErrPct: Math.abs(m.areaA - m.areaB) / Math.max(1, m.areaB) * 100,
        confidence: res.room.confidence, mode: res.room.mode, nested: room.nested, ms,
      });
    }
    const found = eng.allRooms();
    let matched = 0;
    const used = new Set<number>();
    for (const room of plan.rooms) {
      let best = -1, bi = 0;
      found.forEach((f, i) => {
        if (used.has(i)) return;
        const m = rasterIoU(f, room, cell * 2);
        if (m.iou > best) {
          best = m.iou;
          bi = i;
        }
      });
      if (best >= 0.9) {
        matched++;
        used.add(bi);
      }
    }
    allRooms.push({ seed, truth: plan.rooms.length, found: found.length, matched, extra: found.length - used.size });
  }
  return { results, allRooms };
}

export function pct(v: number[], q: number): number {
  if (!v.length) return NaN;
  const s = v.slice().sort((a, b) => a - b);
  return s[Math.min(s.length - 1, Math.floor(q * s.length))]!;
}

export interface ReliabilityBin {
  lo: number;
  hi: number;
  n: number;
  meanConfidence: number;
  meanIou: number;
  shareGood: number;
}

/** Confidence vs outcome. A failed click counts as IoU 0 at its (zero) confidence. */
export function reliability(results: CaseResult[], edges = [0, 0.5, 0.65, 0.75, 0.85, 0.92, 1.01]): ReliabilityBin[] {
  const bins: ReliabilityBin[] = [];
  for (let i = 0; i + 1 < edges.length; i++) {
    const lo = edges[i]!, hi = edges[i + 1]!;
    const rs = results.filter((r) => r.confidence >= lo && r.confidence < hi);
    if (!rs.length) continue;
    const m = (f: (r: CaseResult) => number) => rs.reduce((a, r) => a + f(r), 0) / rs.length;
    bins.push({ lo, hi, n: rs.length, meanConfidence: m((r) => r.confidence), meanIou: m((r) => r.iou), shareGood: m((r) => (r.iou >= 0.95 ? 1 : 0)) });
  }
  return bins;
}
