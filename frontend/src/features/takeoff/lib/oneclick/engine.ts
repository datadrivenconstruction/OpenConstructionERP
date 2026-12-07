// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * One-click room engine: click inside a room, get its exact polygon.
 *
 * Topology, not flood fill: the linework around the click is planarised, door
 * openings are closed with recorded virtual edges, and the smallest face that
 * contains the click and looks like a room is the answer. A second, independent
 * pass over all linework cross-checks the wall-network answer.
 */

import { analyzeSheet, hatchForFloor, type Prepared } from './analyze';
import { computeEnds, proposeBridges, type Bridge } from './gaps';
import { bboxOf, despike, perimeter, pointInPolygon, signedArea, simplifyLoop } from './geom';
import {
  buildGraph, components, traceFaces, CellGrid, newGrid, EK_DOOR, EK_DRAWN,
  type Face, type Graph, EK_COLLINEAR, EK_EXTENSION, EK_WELD,
} from './planar';
import type {
  ClosedGap, FailureDiagnostics, GapKind, Island, OneClickOptions, OneClickSheet, Pt, Reason,
  RoomProposal, SheetAnalysis, WallProposal,
} from './types';

export type RoomResult =
  | { ok: true; room: RoomProposal }
  | { ok: false; diag: FailureDiagnostics };

type Mode = 'walls' | 'all';

interface ModeIndex {
  ids: Int32Array;
  grid: CellGrid;
  stamp: Int32Array;
  tick: number;
}

interface Scene {
  g: Graph;
  faces: Face[];
  comp: Int32Array;
  polys: (Pt[] | undefined)[];
  segCount: number;
  g0: Graph | null;
}

const KIND_NAME: Record<number, GapKind> = {
  [EK_DOOR]: 'door',
  [EK_COLLINEAR]: 'collinear',
  [EK_EXTENSION]: 'extension',
  [EK_WELD]: 'weld',
};

export class OneClickEngine {
  readonly analysis: SheetAnalysis;
  private readonly prep: Prepared;
  private readonly idx: Record<Mode, ModeIndex | null> = { walls: null, all: null };
  private readonly maxGap: number;
  private readonly minArea: number;
  private readonly coords: Float32Array;
  private readonly opts: Required<Pick<OneClickOptions, 'closeGaps' | 'subtractIslands'>>;
  private readonly pageDiag: number;

  constructor(readonly sheet: OneClickSheet, opts: OneClickOptions = {}) {
    this.prep = analyzeSheet(sheet, opts);
    this.analysis = this.prep.analysis;
    this.coords = sheet.coords;
    const upm = this.prep.upm;
    this.maxGap = (opts.maxGapM ?? 1.6) * upm;
    this.minArea = (opts.minRoomAreaM2 ?? 1.2) * upm * upm;
    this.opts = { closeGaps: opts.closeGaps ?? true, subtractIslands: opts.subtractIslands ?? true };
    this.pageDiag = Math.hypot(sheet.width, sheet.height);
  }

  get hasWalls(): boolean {
    return this.analysis.thickness > 0 && this.analysis.wallShare >= 0.2;
  }

  private index(mode: Mode): ModeIndex {
    let m = this.idx[mode];
    if (m) return m;
    const mask = mode === 'walls' ? this.prep.wallMask : this.prep.allMask;
    const ids: number[] = [];
    for (let i = 0; i < this.sheet.count; i++) if (mask[i]) ids.push(i);
    const sub = new Float64Array(ids.length * 4);
    ids.forEach((id, k) => {
      for (let q = 0; q < 4; q++) sub[k * 4 + q] = this.coords[id * 4 + q]!;
    });
    const grid = newGrid(sub, ids.length, this.prep.tol);
    ids.forEach((_, k) => grid.addSegment(k, sub[k * 4]!, sub[k * 4 + 1]!, sub[k * 4 + 2]!, sub[k * 4 + 3]!));
    m = { ids: Int32Array.from(ids), grid, stamp: new Int32Array(ids.length), tick: 0 };
    this.idx[mode] = m;
    return m;
  }

  private query(mode: Mode, x0: number, y0: number, x1: number, y1: number): number[] {
    const m = this.index(mode);
    const out: number[] = [];
    m.tick++;
    const g = m.grid;
    const c = this.coords;
    for (let r = g.cy(y0); r <= g.cy(y1); r++) {
      for (let q = g.cx(x0); q <= g.cx(x1); q++) {
        for (const k of g.cells[r * g.cols + q] ?? []) {
          if (m.stamp[k] === m.tick) continue;
          m.stamp[k] = m.tick;
          const id = m.ids[k]!;
          const o = id * 4;
          const lx = Math.min(c[o]!, c[o + 2]!), hx = Math.max(c[o]!, c[o + 2]!);
          const ly = Math.min(c[o + 1]!, c[o + 3]!), hy = Math.max(c[o + 1]!, c[o + 3]!);
          if (hx >= x0 && lx <= x1 && hy >= y0 && ly <= y1) out.push(id);
        }
      }
    }
    return out;
  }

  private scene(mode: Mode, ids: number[], rect: [number, number, number, number], close: boolean): Scene {
    const c = this.coords;
    const doors: number[] = [];
    if (close) {
      const b = this.prep.doorBridges;
      for (let k = 0; k < b.length; k += 4) {
        const x0 = Math.min(b[k]!, b[k + 2]!), x1 = Math.max(b[k]!, b[k + 2]!);
        const y0 = Math.min(b[k + 1]!, b[k + 3]!), y1 = Math.max(b[k + 1]!, b[k + 3]!);
        if (x1 >= rect[0] && x0 <= rect[2] && y1 >= rect[1] && y0 <= rect[3]) {
          doors.push(b[k]!, b[k + 1]!, b[k + 2]!, b[k + 3]!);
        }
      }
    }
    const n = ids.length;
    const nd = doors.length / 4;
    const coords = new Float64Array((n + nd) * 4);
    const kind = new Uint8Array(n + nd);
    const flags = new Uint8Array(n + nd);
    for (let k = 0; k < n; k++) {
      for (let q = 0; q < 4; q++) coords[k * 4 + q] = c[ids[k]! * 4 + q]!;
      flags[k] = this.prep.flags[ids[k]!]!;
    }
    for (let k = 0; k < nd; k++) {
      for (let q = 0; q < 4; q++) coords[(n + k) * 4 + q] = doors[k * 4 + q]!;
      kind[n + k] = EK_DOOR;
    }
    const tol = this.prep.tol;
    let g: Graph;
    let g0: Graph | null = null;
    if (close) {
      g0 = buildGraph({ coords, count: n + nd, kind, flags }, tol, false);
      const br: Bridge[] = proposeBridges(g0, { maxGap: this.maxGap, thickness: this.prep.thickness });
      if (br.length) {
        const total = n + nd + br.length;
        const c2 = new Float64Array(total * 4);
        c2.set(coords);
        const k2 = new Uint8Array(total);
        k2.set(kind);
        const f2 = new Uint8Array(total);
        f2.set(flags);
        br.forEach((b, i) => {
          const o = (n + nd + i) * 4;
          c2[o] = b.x1;
          c2[o + 1] = b.y1;
          c2[o + 2] = b.x2;
          c2[o + 3] = b.y2;
          k2[n + nd + i] = b.kind;
        });
        g = buildGraph({ coords: c2, count: total, kind: k2, flags: f2 }, tol, true);
      } else g = buildGraph({ coords, count: n + nd, kind, flags }, tol, true);
    } else {
      g = buildGraph({ coords, count: n, kind, flags }, tol, true);
    }
    const comp = components(g);
    const faces = traceFaces(g, comp);
    return { g, faces, comp, polys: new Array(faces.length), segCount: n, g0 };
  }

  private poly(s: Scene, fi: number): Pt[] {
    let p = s.polys[fi];
    if (!p) {
      const f = s.faces[fi]!;
      p = f.nodes.map((n) => ({ x: s.g.nx[n]!, y: s.g.ny[n]! }));
      s.polys[fi] = p;
    }
    return p;
  }

  private faceBox(s: Scene, fi: number): [number, number, number, number] {
    return bboxOf(this.poly(s, fi));
  }

  /** Is this region a room, or a wall body / sheet frame / speck? */
  private judge(area: number, perim: number): 'ok' | 'too_small' | 'is_wall' | 'frame' {
    const T = this.prep.thickness;
    const [x0, y0, x1, y1] = this.prep.extent;
    const ext = Math.max(1, (x1 - x0) * (y1 - y0));
    if (area > 0.85 * ext) return 'frame';
    if (T > 0 && (2 * area) / Math.max(perim, 1e-9) < 1.7 * T) return 'is_wall';
    if (area < this.minArea) return 'too_small';
    return 'ok';
  }

  /** Recent answers: hovering inside a room already solved costs a point-in-polygon test. */
  private readonly recent: { close: boolean; room: RoomProposal; box: [number, number, number, number] }[] = [];

  private fromRecent(x: number, y: number, close: boolean): RoomProposal | null {
    for (const r of this.recent) {
      if (r.close !== close) continue;
      const b = r.box;
      if (x < b[0] || x > b[2] || y < b[1] || y > b[3]) continue;
      if (!pointInPolygon(x, y, r.room.outer)) continue;
      // Inside a hole or any island the answer may differ (nested room, ignored object).
      if (r.room.holes.some((h) => pointInPolygon(x, y, h))) continue;
      if (r.room.islands.some((i) => pointInPolygon(x, y, i.polygon))) continue;
      return r.room;
    }
    return null;
  }

  roomAt(x: number, y: number, over: Partial<OneClickOptions> = {}): RoomResult {
    const close = over.closeGaps ?? this.opts.closeGaps;
    const cacheable = Object.keys(over).every((k) => k === 'closeGaps');
    if (cacheable) {
      const hit = this.fromRecent(x, y, close);
      if (hit) return { ok: true, room: hit };
    }
    const res = this.solve(x, y, over, close);
    if (cacheable && res.ok) {
      this.recent.unshift({ close, room: res.room, box: bboxOf(res.room.outer) });
      if (this.recent.length > 48) this.recent.pop();
    }
    return res;
  }

  private solve(x: number, y: number, over: Partial<OneClickOptions>, close: boolean): RoomResult {
    const modes: Mode[] = this.hasWalls ? ['walls', 'all'] : ['all'];
    let lastDiag: FailureDiagnostics | null = null;
    for (const mode of modes) {
      const r = this.tryMode(mode, x, y, close, over);
      if (r.ok) {
        const room = r.room;
        // Cross-check with the other mode.
        if (mode === 'walls') {
          const other = this.tryMode('all', x, y, close, over);
          this.applyCrossCheck(room, other.ok ? other.room : null);
        }
        return { ok: true, room };
      }
      lastDiag = r.diag;
      if (r.diag.reason === 'is_wall' || r.diag.reason === 'too_small') break;
    }
    return { ok: false, diag: lastDiag ?? { reason: 'no_linework', openEnds: [] } };
  }

  private applyCrossCheck(room: RoomProposal, other: RoomProposal | null): void {
    if (!other) {
      room.confidence = Math.max(0.05, room.confidence - 0.04);
      return;
    }
    // Gross outline: the all-lines pass may subtract furniture the wall pass never sees.
    const a = Math.abs(signedArea(room.outer)), b = Math.abs(signedArea(other.outer));
    const ratio = Math.min(a, b) / Math.max(a, b);
    if (ratio >= 0.97) {
      room.reasons.push({ code: 'modes_agree', tone: 1, params: { ratio } });
      room.confidence = Math.min(0.99, room.confidence + 0.02);
    } else {
      room.reasons.push({ code: 'modes_differ', tone: -1, params: { ratio } });
      room.confidence = Math.max(0.05, room.confidence - Math.min(0.25, (1 - ratio) * 0.6));
    }
  }

  private tryMode(
    mode: Mode, x: number, y: number, close: boolean, over: Partial<OneClickOptions>,
  ): RoomResult {
    const upm = this.prep.upm;
    const [ex0, ey0, ex1, ey1] = this.prep.extent;
    const pad = this.maxGap * 2;
    let R = Math.max(4 * upm, 12 * Math.max(this.prep.thickness, 1));
    let scene: Scene | null = null;
    let diag: FailureDiagnostics = { reason: 'no_linework', openEnds: [] };
    for (let iter = 0; iter < 8; iter++) {
      const rect: [number, number, number, number] = [x - R, y - R, x + R, y + R];
      const whole = rect[0] <= ex0 - pad && rect[1] <= ey0 - pad && rect[2] >= ex1 + pad && rect[3] >= ey1 + pad;
      const ids = this.query(mode, rect[0], rect[1], rect[2], rect[3]);
      if (!ids.length) {
        if (whole || R > this.pageDiag) return { ok: false, diag };
        R *= 2;
        continue;
      }
      scene = this.scene(mode, ids, rect, close);
      const pick = this.pick(scene, x, y);
      if (pick.kind === 'face') {
        const fb = this.faceBox(scene, pick.fi);
        const inside = fb[0] > rect[0] + 1 && fb[1] > rect[1] + 1 && fb[2] < rect[2] - 1 && fb[3] < rect[3] - 1;
        if (inside || whole) {
          return { ok: true, room: this.assemble(scene, pick.fi, mode, over, pick.rejected) };
        }
      } else if (pick.kind === 'fail') {
        // A thin or frame-sized face fully inside the window is final.
        diag = { reason: pick.reason, openEnds: [] };
        if (pick.reason === 'is_wall' || pick.reason === 'too_small') {
          const wall = this.wallNear(x, y);
          if (wall) diag.wall = wall;
          return { ok: false, diag };
        }
      }
      if (whole) break;
      R *= 2;
    }
    diag.openEnds = scene ? this.openEnds(scene, x, y) : [];
    if (diag.reason === 'no_linework' && scene) diag.reason = 'not_enclosed';
    return { ok: false, diag };
  }

  private openEnds(s: Scene, x: number, y: number): Pt[] {
    const g = s.g0 ?? s.g;
    const ends = computeEnds(g);
    return ends
      .map((e) => ({ x: g.nx[e.n]!, y: g.ny[e.n]!, d: Math.hypot(g.nx[e.n]! - x, g.ny[e.n]! - y) }))
      .sort((a, b) => a.d - b.d)
      .slice(0, 3)
      .map(({ x: px, y: py }) => ({ x: px, y: py }));
  }

  private pick(
    s: Scene, x: number, y: number,
  ): { kind: 'face'; fi: number; rejected: Reason[] } | { kind: 'fail'; reason: FailureDiagnostics['reason'] } | { kind: 'none' } {
    const cands: number[] = [];
    for (let fi = 0; fi < s.faces.length; fi++) {
      const f = s.faces[fi]!;
      if (f.area <= 0) continue;
      const poly = this.poly(s, fi);
      const b = bboxOf(poly);
      if (x < b[0] || x > b[2] || y < b[1] || y > b[3]) continue;
      if (pointInPolygon(x, y, poly)) cands.push(fi);
    }
    cands.sort((a, b) => s.faces[a]!.area - s.faces[b]!.area);
    const rejected: Reason[] = [];
    let firstFail: FailureDiagnostics['reason'] | null = null;
    for (const fi of cands) {
      const poly = this.poly(s, fi);
      const verdict = this.judge(s.faces[fi]!.area, perimeter(poly));
      if (verdict === 'ok') return { kind: 'face', fi, rejected };
      if (verdict === 'is_wall') {
        return { kind: 'fail', reason: 'is_wall' };
      }
      if (verdict === 'frame') {
        firstFail ??= 'outside_sheet_frame';
        break;
      }
      firstFail ??= 'too_small';
      rejected.push({
        code: 'ignored_small_enclosure', tone: 0,
        params: { areaM2: s.faces[fi]!.area / (this.prep.upm * this.prep.upm) },
      });
    }
    if (firstFail) return { kind: 'fail', reason: firstFail };
    return { kind: 'none' };
  }

  private wallNear(x: number, y: number): WallProposal | null {
    let best: WallProposal | null = null;
    let bd = Infinity;
    for (const w of this.analysis.walls) {
      const dx = w.x2 - w.x1, dy = w.y2 - w.y1;
      const l2 = dx * dx + dy * dy;
      let t = l2 > 0 ? ((x - w.x1) * dx + (y - w.y1) * dy) / l2 : 0;
      t = Math.max(0, Math.min(1, t));
      const d = Math.hypot(x - (w.x1 + t * dx), y - (w.y1 + t * dy));
      if (d < bd && d <= w.thickness * 0.75 + this.prep.tol) {
        bd = d;
        best = { kind: 'wall', ...w, confidence: 0.8 };
      }
    }
    return best;
  }

  /** Walls as proposals, longest first. */
  walls(): WallProposal[] {
    return this.analysis.walls.map((w) => ({
      kind: 'wall' as const,
      x1: w.x1, y1: w.y1, x2: w.x2, y2: w.y2, length: w.length, thickness: w.thickness,
      confidence: w.source === 'pair' ? 0.85 : 0.6,
      hatch: w.hatch,
    }));
  }

  wallAt(x: number, y: number): WallProposal | null {
    return this.wallNear(x, y);
  }

  private assemble(
    s: Scene, fi: number, mode: Mode, over: Partial<OneClickOptions>, rejected: Reason[],
  ): RoomProposal {
    const g = s.g;
    const f = s.faces[fi]!;
    const eps = Math.max(this.prep.tol * 0.8, 0.05);
    const outer = simplifyLoop(despike(this.poly(s, fi), eps), eps);
    const outerArea = Math.abs(signedArea(outer));
    const perim = perimeter(outer);

    // Virtual edges used by this face.
    const gaps: ClosedGap[] = [];
    let bridged = 0;
    let doorBridged = 0;
    let total = 0;
    const seen = new Set<number>();
    for (const h of f.half) {
      const e = h >> 1;
      const a = g.ea[e]!, b = g.eb[e]!;
      const len = Math.hypot(g.nx[a]! - g.nx[b]!, g.ny[a]! - g.ny[b]!);
      total += len;
      const k = g.ekind[e]!;
      if (k !== EK_DRAWN) {
        bridged += len;
        if (k === EK_DOOR) doorBridged += len;
        if (!seen.has(e)) {
          seen.add(e);
          gaps.push({
            kind: KIND_NAME[k] ?? 'collinear',
            x1: g.nx[a]!, y1: g.ny[a]!, x2: g.nx[b]!, y2: g.ny[b]!, length: len,
          });
        }
      }
    }
    const drawnShare = total > 0 ? 1 - bridged / total : 1;

    // Islands: component outlines inside this face.
    const islands: Island[] = [];
    const subtract = over.subtractIslands ?? this.opts.subtractIslands;
    const T = this.prep.thickness;
    const upm = this.prep.upm;
    const outerBox = bboxOf(outer);
    const cand: { poly: Pt[]; area: number; fi: number }[] = [];
    for (let k = 0; k < s.faces.length; k++) {
      const o = s.faces[k]!;
      if (o.area >= 0 || o.comp === f.comp) continue;
      const poly = this.poly(s, k);
      const b = bboxOf(poly);
      if (b[0] < outerBox[0] || b[1] < outerBox[1] || b[2] > outerBox[2] || b[3] > outerBox[3]) continue;
      const p0 = poly[0]!;
      if (!pointInPolygon(p0.x, p0.y, outer)) continue;
      cand.push({ poly: simplifyLoop(despike(poly, eps), eps), area: Math.abs(o.area), fi: k });
    }
    cand.sort((a, b) => b.area - a.area);
    const kept: typeof cand = [];
    for (const c of cand) {
      const p0 = c.poly[0]!;
      if (kept.some((k) => k.area > c.area && pointInPolygon(p0.x, p0.y, k.poly))) continue;
      kept.push(c);
    }
    let columnCount = 0;
    for (const c of kept) {
      const b = bboxOf(c.poly);
      const w = b[2] - b[0], h = b[3] - b[1];
      const aspect = Math.max(w, h) / Math.max(1e-9, Math.min(w, h));
      const fill = c.area / Math.max(1e-9, w * h);
      const side = Math.sqrt(c.area);
      const sMin = T > 0 ? 0.5 * T : 0.1 * upm;
      const sMax = T > 0 ? 8 * T : 1.8 * upm;
      let kind: Island['kind'] = 'other';
      if (side >= sMin && side <= sMax && aspect <= 3 && fill >= 0.45) kind = 'column';
      else if (mode === 'walls' && side > sMax) kind = 'core';
      else if (mode === 'walls' && side >= sMin) kind = 'column';
      const sub = subtract && (kind === 'column' || kind === 'core');
      islands.push({ kind, polygon: c.poly, area: c.area, subtracted: sub });
      if (kind === 'column' && sub) columnCount++;
    }
    const holes = islands.filter((i) => i.subtracted).map((i) => i.polygon);
    const holeArea = islands.filter((i) => i.subtracted).reduce((a, i) => a + i.area, 0);
    const area = Math.max(0, outerArea - holeArea);

    const floorHatch = hatchForFloor(this.prep.hatchFamilies, (hx, hy) => pointInPolygon(hx, hy, outer));
    const reasons: Reason[] = [];
    reasons.push({ code: mode === 'walls' ? 'walls_mode' : 'all_lines_mode', tone: mode === 'walls' ? 1 : 0 });
    if (this.analysis.scaleEstimated) reasons.push({ code: 'scale_estimated', tone: -1 });
    const doorGaps = gaps.filter((g2) => g2.kind === 'door');
    const otherGaps = gaps.filter((g2) => g2.kind !== 'door');
    if (doorGaps.length) reasons.push({ code: 'closed_door', tone: 1, params: { count: doorGaps.length } });
    if (otherGaps.length) {
      reasons.push({
        code: 'closed_gap', tone: -1,
        params: { count: otherGaps.length, lengthM: otherGaps.reduce((a, g2) => a + g2.length, 0) / upm },
      });
    }
    if (bridged > 0) reasons.push({ code: 'bridged_share', tone: -1, params: { share: 1 - drawnShare } });
    if (columnCount) reasons.push({ code: 'column_subtracted', tone: 0, params: { count: columnCount } });
    const ignored = islands.filter((i) => !i.subtracted).length;
    if (ignored) reasons.push({ code: 'island_ignored', tone: 0, params: { count: ignored } });
    if (this.analysis.hatches.length) {
      reasons.push({ code: 'hatch_ignored', tone: 0, params: { count: this.analysis.hatches.length } });
    }
    if (f.nodes.some((_, i) => (s.g.eflags[f.half[i]! >> 1]! & 4) !== 0)) {
      reasons.push({ code: 'curved_wall', tone: 0 });
    }
    reasons.push(...rejected.slice(0, 2));

    // Confidence.
    let conf = 0.97;
    // A door closed on a detected swing has symbol evidence; an unexplained gap does not.
    const inferred = total > 0 ? (bridged - 0.7 * doorBridged) / total : 0;
    conf -= 1.1 * inferred;
    let pen = 0;
    for (const g2 of gaps) {
      if (g2.kind === 'collinear') pen += 0.015;
      else if (g2.kind === 'extension') pen += 0.03;
      else if (g2.kind === 'weld') pen += 0.01;
      if (g2.length > 2.2 * upm) pen += 0.08;
    }
    conf -= Math.min(0.25, pen);
    if (mode === 'all') conf -= 0.07;
    if (this.analysis.scaleEstimated) conf -= 0.03;
    if (outerArea < 2 * this.minArea) conf -= 0.04;
    if (T > 0 && (2 * outerArea) / perim < 3 * T) conf -= 0.05;
    if (islands.some((i) => i.kind === 'other' && i.area > 0.05 * outerArea)) conf -= 0.05;
    conf = Math.max(0.05, Math.min(0.99, conf));

    const key = `${Math.round(outer.reduce((a, p) => a + p.x, 0) / outer.length * 10)}:${Math.round(outer.reduce((a, p) => a + p.y, 0) / outer.length * 10)}:${Math.round(outerArea)}`;
    return {
      kind: 'room', outer, holes, area, perimeter: perim, confidence: conf, mode, gaps, islands,
      reasons, drawnShare, floorHatch, key,
    };
  }

  /** Every room on the sheet. Uses the wall network when the sheet has one. */
  allRooms(over: Partial<OneClickOptions> = {}): RoomProposal[] {
    const close = over.closeGaps ?? this.opts.closeGaps;
    const mode: Mode = this.hasWalls ? 'walls' : 'all';
    const [x0, y0, x1, y1] = this.prep.extent;
    const pad = this.maxGap * 2;
    const ids = this.query(mode, x0 - pad, y0 - pad, x1 + pad, y1 + pad);
    if (!ids.length) return [];
    const s = this.scene(mode, ids, [x0 - pad, y0 - pad, x1 + pad, y1 + pad], close);
    const out: RoomProposal[] = [];
    for (let fi = 0; fi < s.faces.length; fi++) {
      const f = s.faces[fi]!;
      if (f.area <= 0) continue;
      const poly = this.poly(s, fi);
      if (this.judge(f.area, perimeter(poly)) !== 'ok') continue;
      out.push(this.assemble(s, fi, mode, over, []));
    }
    out.sort((a, b) => a.outer[0]!.y - b.outer[0]!.y || a.outer[0]!.x - b.outer[0]!.x);
    return out;
  }
}
