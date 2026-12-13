// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * One pass over the sheet: drop hatch / door symbols, estimate wall thickness
 * and scale, build wall runs and pick the segment sets for the two topology
 * modes (wall network only, or all linework).
 */

import { findArcs, type ArcChain } from './arcs';
import { fillShare, detectHatches, materialFor, patternOfAngles } from './hatch';
import { CellGrid, newGrid } from './planar';
import {
  F_CURVE, F_FILL,
  type DoorSwing, type HatchFamily, type OneClickOptions, type OneClickSheet, type SheetAnalysis, type WallRun,
} from './types';
import { buildRuns, scanWalls, strokeWalls } from './walls';

/** Wall thickness assumed when only the drawing tells us (m). Marks the scale as estimated. */
export const ASSUMED_WALL_M = 0.25;

export interface Prepared {
  analysis: SheetAnalysis;
  tol: number;
  thickness: number;
  upm: number;
  /** Segments usable as topology in the all-linework mode. */
  allMask: Uint8Array;
  /** Segments of the wall network (wall lines, caps, big arcs). */
  wallMask: Uint8Array;
  arcs: ArcChain[];
  /** Segment flags with the curve bit set on every detected arc chain. */
  flags: Uint8Array;
  hatchMember: Uint8Array;
  hatchFamilyOf: Int32Array;
  /** Door closure bridges: x1,y1,x2,y2 flat. */
  doorBridges: number[];
  /** Drawing extent from wall lines (or all linework): x0,y0,x1,y1. */
  extent: [number, number, number, number];
  hatchFamilies: HatchFamily[];
}

export function analyzeSheet(sheet: OneClickSheet, opts: OneClickOptions = {}): Prepared {
  const n = sheet.count;
  const c = sheet.coords;
  const maxPage = Math.max(sheet.width, sheet.height);
  const active = new Uint8Array(n);
  let usable = 0;
  for (let i = 0; i < n; i++) {
    const o = i * 4;
    const l = Math.hypot(c[o + 2]! - c[o]!, c[o + 3]! - c[o + 1]!);
    if (l >= 0.05 && Number.isFinite(l)) {
      active[i] = 1;
      usable++;
    }
  }
  const hatch = detectHatches(sheet);
  const afterHatch = new Uint8Array(n);
  let dropped = 0;
  for (let i = 0; i < n; i++) {
    if (active[i] && !hatch.member[i]) afterHatch[i] = 1;
    else if (active[i]) dropped++;
  }

  const given = opts.unitsPerMetre && opts.unitsPerMetre > 0 ? opts.unitsPerMetre : 0;
  const range = given
    ? { min: Math.max(1, 0.07 * given), max: 0.7 * given }
    : { min: 1.2, max: Math.min(70, 0.05 * maxPage) };
  const scan = scanWalls(sheet, afterHatch, range);
  const T = scan.thickness;
  const upm = given || (T > 0 ? T / ASSUMED_WALL_M : maxPage / 40);
  const tol = Math.min(0.6, Math.max(0.15, T > 0 ? 0.04 * T : 0.3));

  // Arcs, doors.
  const doorRadius: [number, number] | null = T > 0
    ? given ? [0.5 * given, 1.5 * given] : [2 * T, 10 * T]
    : null;
  const arcRes = findArcs(sheet, afterHatch, tol, doorRadius);
  const allMask = new Uint8Array(n);
  for (let i = 0; i < n; i++) allMask[i] = afterHatch[i] && !arcRes.doorSegs.has(i) ? 1 : 0;
  const doorBridges: number[] = [];
  for (const d of arcRes.doors) doorBridges.push(d.x, d.y, d.tipX, d.tipY);

  // Wall runs and hatch inside walls.
  let walls: WallRun[] = T > 0 ? buildRuns(scan.pairs, T) : [];
  if (!walls.length) walls = strokeWalls(sheet, allMask);
  attachWallHatch(walls, hatch.families, sheet, scan.wallLine);

  // Wall network: wall lines, arcs of structural size, and short caps between them.
  const wallMask = new Uint8Array(n);
  let wallLen = 0;
  let totalLen = 0;
  const longMin = Math.max(4, T * 2);
  for (let i = 0; i < n; i++) {
    if (!allMask[i]) continue;
    const o = i * 4;
    const l = Math.hypot(c[o + 2]! - c[o]!, c[o + 3]! - c[o + 1]!);
    if (l >= longMin) totalLen += l;
    if (scan.wallLine[i]) {
      wallMask[i] = 1;
      wallLen += l;
    }
  }
  if (T > 0) {
    const arcMin = Math.max(1.2 * T, 3);
    for (const a of arcRes.arcs) {
      if (a.r < arcMin) continue;
      if (a.segs.some((s) => arcRes.doorSegs.has(s))) continue;
      for (const s of a.segs) {
        if (allMask[s]) wallMask[s] = 1;
      }
    }
    addCaps(sheet, allMask, wallMask, tol, T);
  }
  // Filled polygons (poche walls) bound solid walls even without parallel pairs.
  if (!scan.pairs.length) {
    for (let i = 0; i < n; i++) if (allMask[i] && (sheet.flags[i]! & F_FILL)) wallMask[i] = 1;
  }

  // Extent: wall lines when present, else all linework.
  let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
  const src = scan.pairs.length ? wallMask : allMask;
  for (let i = 0; i < n; i++) {
    if (!src[i]) continue;
    const o = i * 4;
    x0 = Math.min(x0, c[o]!, c[o + 2]!);
    x1 = Math.max(x1, c[o]!, c[o + 2]!);
    y0 = Math.min(y0, c[o + 1]!, c[o + 3]!);
    y1 = Math.max(y1, c[o + 1]!, c[o + 3]!);
  }
  if (!(x1 > x0)) {
    x0 = 0;
    y0 = 0;
    x1 = sheet.width;
    y1 = sheet.height;
  }

  const flags = Uint8Array.from(sheet.flags.subarray(0, n));
  for (const arc of arcRes.arcs) for (const s of arc.segs) flags[s] = flags[s]! | F_CURVE;

  const analysis: SheetAnalysis = {
    thickness: T,
    unitsPerMetre: upm,
    scaleEstimated: !given,
    walls,
    doors: arcRes.doors as DoorSwing[],
    hatches: hatch.families,
    droppedSegments: dropped + (n - usable),
    wallShare: totalLen > 0 ? Math.min(1, wallLen / totalLen) : 0,
  };
  return {
    analysis, tol, thickness: T, upm, allMask, wallMask, arcs: arcRes.arcs,
    flags, hatchMember: hatch.member, hatchFamilyOf: hatch.familyOf, doorBridges,
    extent: [x0, y0, x1, y1], hatchFamilies: hatch.families,
  };
}

function addCaps(
  sheet: OneClickSheet, allMask: Uint8Array, wallMask: Uint8Array, tol: number, T: number,
): void {
  const c = sheet.coords;
  const n = sheet.count;
  const wl: number[] = [];
  for (let i = 0; i < n; i++) if (wallMask[i]) wl.push(i);
  if (!wl.length) return;
  const grid: CellGrid = newGrid(c, n, tol);
  for (const i of wl) {
    const o = i * 4;
    grid.addSegment(i, c[o]!, c[o + 1]!, c[o + 2]!, c[o + 3]!);
  }
  const near = (x: number, y: number): boolean => {
    const ci = grid.cx(x), cj = grid.cy(y);
    for (let r = Math.max(0, cj - 1); r <= Math.min(grid.rows - 1, cj + 1); r++) {
      for (let q = Math.max(0, ci - 1); q <= Math.min(grid.cols - 1, ci + 1); q++) {
        for (const i of grid.cells[r * grid.cols + q] ?? []) {
          const o = i * 4;
          if (distSeg(x, y, c[o]!, c[o + 1]!, c[o + 2]!, c[o + 3]!) <= tol * 1.5) return true;
        }
      }
    }
    return false;
  };
  const maxCap = 1.6 * T;
  const minCap = 0.4 * T;
  for (let i = 0; i < n; i++) {
    if (!allMask[i] || wallMask[i]) continue;
    const o = i * 4;
    const l = Math.hypot(c[o + 2]! - c[o]!, c[o + 3]! - c[o + 1]!);
    if (l < minCap || l > maxCap) continue;
    if (near(c[o]!, c[o + 1]!) && near(c[o + 2]!, c[o + 3]!)) wallMask[i] = 1;
  }
}

function distSeg(px: number, py: number, x1: number, y1: number, x2: number, y2: number): number {
  const dx = x2 - x1, dy = y2 - y1;
  const l2 = dx * dx + dy * dy;
  let t = l2 > 0 ? ((px - x1) * dx + (py - y1) * dy) / l2 : 0;
  t = t < 0 ? 0 : t > 1 ? 1 : t;
  return Math.hypot(px - (x1 + t * dx), py - (y1 + t * dy));
}

function attachWallHatch(
  walls: WallRun[], families: readonly HatchFamily[], sheet: OneClickSheet, wallLine: Uint8Array,
): void {
  if (!walls.length) return;
  for (const w of walls) {
    const mx = (w.x1 + w.x2) / 2, my = (w.y1 + w.y2) / 2;
    let best: HatchFamily | null = null;
    let bestN = 0;
    for (const f of families) {
      const [a, b, c, d] = f.bbox;
      const pad = w.thickness;
      if (mx < a - pad || mx > c + pad || my < b - pad || my > d + pad) continue;
      // The family must sit on the wall body: its box is not much larger than the wall.
      const fw = c - a, fh = d - b;
      const wl = w.length + 2 * w.thickness;
      if (Math.max(fw, fh) > wl * 1.2 + 2 * w.thickness) continue;
      if (f.count > bestN) {
        bestN = f.count;
        best = f;
      }
    }
    w.hatch = best;
  }
  void sheet;
  void wallLine;
}

export function hatchForFloor(
  families: readonly HatchFamily[], contains: (x: number, y: number) => boolean,
): HatchFamily | null {
  let best: HatchFamily | null = null;
  let bestN = 0;
  for (const f of families) {
    const cx = (f.bbox[0] + f.bbox[2]) / 2, cy = (f.bbox[1] + f.bbox[3]) / 2;
    if (!contains(cx, cy)) continue;
    if (f.count > bestN) {
      bestN = f.count;
      best = f;
    }
  }
  if (!best) return null;
  const m = materialFor(best.pattern, best.spacing, 'floor');
  return { ...best, material: m.material, confidence: m.confidence };
}

export { F_CURVE, fillShare, patternOfAngles };
