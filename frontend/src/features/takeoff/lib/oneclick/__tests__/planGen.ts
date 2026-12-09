// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Deterministic synthetic floor plans with exact ground truth.
 *
 * A plan is a BSP of axis-aligned rooms separated by walls of thickness T.
 * The linework is what a CAD export of such a plan looks like: two face lines
 * per wall, door openings with jambs and swing arcs, hatched wall bodies,
 * windows, free-standing columns, furniture, grid lines, glyph noise, a title
 * block and a sheet frame. The truth for each room is its clear polygon (net of
 * columns), which is what a takeoff measures.
 */

import { F_CURVE, F_FILL, F_STROKE, type OneClickSheet, type Pt } from '../types';

export interface PlanParams {
  seed: number;
  kind?: 'plan' | 'circle' | 'stadium';
  /** Viewer units per metre. */
  upm: number;
  thicknessM: number;
  rooms: number;
  widthM: number;
  heightM: number;
  doors: boolean;
  doorJambs: boolean;
  doorArcs: boolean;
  doorLeaf: boolean;
  hatch: boolean;
  windows: boolean;
  columns: boolean;
  furniture: boolean;
  attachedFurniture: boolean;
  gridLines: boolean;
  noise: boolean;
  closet: boolean;
  titleBlock: boolean;
  /** Whole-drawing rotation in degrees. */
  rotateDeg: number;
  /** Mirror y (CAD y-up pages). */
  mirror: boolean;
  /** Curved door arcs without the CURVE flag (plain lines). */
  arcsUnflagged: boolean;
}

export interface TruthRoom {
  outer: Pt[];
  holes: Pt[][];
  /** Safe click points inside the room, not inside any hole. */
  clicks: Pt[];
  areaM2: number;
  nested: boolean;
}

export interface GeneratedPlan {
  sheet: OneClickSheet;
  rooms: TruthRoom[];
  params: PlanParams;
  /** Points inside wall bodies. */
  wallClicks: Pt[];
}

export function rng(seed: number): () => number {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

export const defaultParams = (seed: number): PlanParams => ({
  seed, kind: 'plan', upm: 28.35, thicknessM: 0.25, rooms: 6, widthM: 12, heightM: 8,
  doors: true, doorJambs: true, doorArcs: true, doorLeaf: true, hatch: true, windows: true,
  columns: true, furniture: true, attachedFurniture: true, gridLines: true, noise: true, closet: true,
  titleBlock: true, rotateDeg: 0, mirror: false, arcsUnflagged: false,
});

interface Seg { x1: number; y1: number; x2: number; y2: number; flags: number; w: number }
interface Rect { x0: number; y0: number; x1: number; y1: number }

class Builder {
  segs: Seg[] = [];
  line(x1: number, y1: number, x2: number, y2: number, flags = F_STROKE, w = 0.5): void {
    this.segs.push({ x1, y1, x2, y2, flags, w });
  }
  rect(r: Rect, flags = F_STROKE, w = 0.5): void {
    this.line(r.x0, r.y0, r.x1, r.y0, flags, w);
    this.line(r.x1, r.y0, r.x1, r.y1, flags, w);
    this.line(r.x1, r.y1, r.x0, r.y1, flags, w);
    this.line(r.x0, r.y1, r.x0, r.y0, flags, w);
  }
}

function clipLineToRect(
  cx: number, r: Rect,
): [number, number, number, number] | null {
  // Line x - y = cx clipped to rect.
  const pts: [number, number][] = [];
  const y0 = r.x0 - cx, y1 = r.x1 - cx;
  const x0y = r.y0 + cx, x1y = r.y1 + cx;
  if (y0 >= r.y0 && y0 <= r.y1) pts.push([r.x0, y0]);
  if (y1 >= r.y0 && y1 <= r.y1) pts.push([r.x1, y1]);
  if (x0y >= r.x0 && x0y <= r.x1) pts.push([x0y, r.y0]);
  if (x1y >= r.x0 && x1y <= r.x1) pts.push([x1y, r.y1]);
  if (pts.length < 2) return null;
  pts.sort((a, b) => a[0] - b[0]);
  const a = pts[0]!, b = pts[pts.length - 1]!;
  if (Math.hypot(b[0] - a[0], b[1] - a[1]) < 0.5) return null;
  return [a[0], a[1], b[0], b[1]];
}

function hatchRect(b: Builder, r: Rect, spacing: number): void {
  const s = spacing * Math.SQRT2;
  const lo = r.x0 - r.y1, hi = r.x1 - r.y0;
  for (let c = Math.ceil(lo / s) * s; c <= hi; c += s) {
    const seg = clipLineToRect(c, r);
    if (seg) b.line(seg[0], seg[1], seg[2], seg[3], F_STROKE, 0.25);
  }
}

function arcPoints(cx: number, cy: number, r: number, a0: number, a1: number, n: number): Pt[] {
  const out: Pt[] = [];
  for (let i = 0; i <= n; i++) {
    const a = a0 + ((a1 - a0) * i) / n;
    out.push({ x: cx + r * Math.cos(a), y: cy + r * Math.sin(a) });
  }
  return out;
}

function polyline(b: Builder, pts: Pt[], flags: number, w = 0.5): void {
  for (let i = 0; i + 1 < pts.length; i++) b.line(pts[i]!.x, pts[i]!.y, pts[i + 1]!.x, pts[i + 1]!.y, flags, w);
}

function rectPoly(r: Rect): Pt[] {
  return [{ x: r.x0, y: r.y0 }, { x: r.x1, y: r.y0 }, { x: r.x1, y: r.y1 }, { x: r.x0, y: r.y1 }];
}

function subtractIntervals(a: number, b: number, cuts: [number, number][]): [number, number][] {
  let out: [number, number][] = [[a, b]];
  for (const [c0, c1] of cuts) {
    const next: [number, number][] = [];
    for (const [s, e] of out) {
      if (c1 <= s || c0 >= e) next.push([s, e]);
      else {
        if (c0 > s) next.push([s, c0]);
        if (c1 < e) next.push([c1, e]);
      }
    }
    out = next;
  }
  return out.filter(([s, e]) => e - s > 1e-6);
}

export function generatePlan(p: PlanParams): GeneratedPlan {
  const rnd = rng(p.seed);
  const T = p.thicknessM;
  const b = new Builder();
  const truth: TruthRoom[] = [];
  const wallClicks: Pt[] = [];
  const kind = p.kind ?? 'plan';
  const arcFlag = p.arcsUnflagged ? F_STROKE : F_STROKE | F_CURVE;

  if (kind === 'circle' || kind === 'stadium') {
    const R = 2.2 + rnd() * 1.2;
    const cx = 10, cy = 10;
    const n = 48;
    const inner: Pt[] = [];
    const doorA = rnd() * Math.PI * 2;
    const doorW = 0.9;
    const dA = doorW / R;
    const addRing = (rad: number, cutA: number | null, list: Pt[] | null) => {
      const a0 = cutA === null ? 0 : cutA + dA;
      const a1 = cutA === null ? Math.PI * 2 : cutA + Math.PI * 2;
      const pts = arcPoints(cx, cy, rad, a0, a1, n);
      polyline(b, pts, arcFlag, 0.5);
      if (cutA === null) b.line(pts[n]!.x, pts[n]!.y, pts[0]!.x, pts[0]!.y, arcFlag, 0.5);
      if (list) for (let i = 0; i < n; i++) list.push(pts[i]!);
    };
    if (kind === 'circle') {
      addRing(R, p.doors ? doorA : null, inner);
      addRing(R + T, p.doors ? doorA : null, null);
      if (p.doors) {
        for (const a of [doorA, doorA + dA]) {
          b.line(cx + R * Math.cos(a), cy + R * Math.sin(a), cx + (R + T) * Math.cos(a), cy + (R + T) * Math.sin(a));
        }
      }
      truth.push({ outer: inner, holes: [], clicks: [{ x: cx + 0.3, y: cy - 0.2 }], areaM2: 0, nested: false });
      wallClicks.push({ x: cx + (R + T / 2), y: cy });
      if (p.hatch) {
        // radial-ish hatch is not parallel; skip for curved rooms.
      }
    } else {
      // stadium: rectangle with a semicircle on the right.
      const w = 2 * R + 1.5, h = 2 * R;
      const x0 = cx - w / 2, y0 = cy - h / 2;
      const build = (off: number): Pt[] => {
        const pts: Pt[] = [{ x: x0 - off, y: y0 - off }, { x: x0 + w - R, y: y0 - off }];
        const arc = arcPoints(x0 + w - R, cy, R + off, -Math.PI / 2, Math.PI / 2, 24);
        pts.push(...arc);
        pts.push({ x: x0 - off, y: y0 + h + off });
        return pts;
      };
      const innerPts = build(0);
      const outerPts = build(T);
      const draw = (pts: Pt[], skipDoor: boolean) => {
        for (let i = 0; i < pts.length; i++) {
          const a = pts[i]!, c2 = pts[(i + 1) % pts.length]!;
          const isArc = i >= 1 && i <= 24;
          if (skipDoor && i === pts.length - 1) {
            // Door in the left wall: gap of 0.9 m centred.
            const ya = Math.min(a.y, c2.y), yb = Math.max(a.y, c2.y);
            const mid = (ya + yb) / 2;
            b.line(a.x, yb, a.x, mid + doorW / 2);
            b.line(a.x, mid - doorW / 2, a.x, ya);
            continue;
          }
          b.line(a.x, a.y, c2.x, c2.y, isArc ? arcFlag : F_STROKE, 0.5);
        }
      };
      draw(innerPts, p.doors);
      draw(outerPts, p.doors);
      if (p.doors) {
        const mid = cy;
        for (const yy of [mid - doorW / 2, mid + doorW / 2]) b.line(x0 - T, yy, x0, yy);
      }
      truth.push({ outer: innerPts, holes: [], clicks: [{ x: cx - 0.4, y: cy + 0.1 }], areaM2: 0, nested: false });
      wallClicks.push({ x: x0 - T / 2, y: cy - 1.2 });
    }
  } else {
    // BSP of rooms.
    const cells: Rect[] = [{ x0: 0, y0: 0, x1: p.widthM, y1: p.heightM }];
    const walls: { vertical: boolean; pos: number; a: number; b: number }[] = [];
    let guard = 0;
    while (cells.length < p.rooms && guard++ < 200) {
      cells.sort((a, c) => (c.x1 - c.x0) * (c.y1 - c.y0) - (a.x1 - a.x0) * (a.y1 - a.y0));
      const c = cells.shift()!;
      const w = c.x1 - c.x0, h = c.y1 - c.y0;
      const vertical = w >= h;
      const len = vertical ? w : h;
      if (len < 2 * 2.4 + T) {
        cells.push(c);
        break;
      }
      const t = 0.38 + rnd() * 0.24;
      const pos = (vertical ? c.x0 : c.y0) + len * t;
      if (vertical) {
        cells.push({ ...c, x1: pos - T / 2 }, { ...c, x0: pos + T / 2 });
        walls.push({ vertical: true, pos, a: c.y0, b: c.y1 });
      } else {
        cells.push({ ...c, y1: pos - T / 2 }, { ...c, y0: pos + T / 2 });
        walls.push({ vertical: false, pos, a: c.x0, b: c.x1 });
      }
    }
    // Door positions per wall (in metres along the wall).
    interface Door { wall: number; at: number }
    const doors: Door[] = [];
    if (p.doors) {
      walls.forEach((w, i) => {
        const span = w.b - w.a;
        const nDoors = span > 6 ? 2 : 1;
        for (let k = 0; k < nDoors; k++) {
          const lo = w.a + 0.5 + (span * k) / nDoors;
          const hi = w.a + (span * (k + 1)) / nDoors - 1.4;
          if (hi > lo) doors.push({ wall: i, at: lo + rnd() * (hi - lo) });
        }
      });
    }
    const doorW = 0.9;
    // Per cell edges with door cuts.
    const cutsFor = (vertical: boolean, pos: number, side: 'lo' | 'hi'): [number, number][] => {
      void side;
      const cuts: [number, number][] = [];
      walls.forEach((w, i) => {
        if (w.vertical !== vertical || Math.abs(w.pos - pos) > T) return;
        for (const d of doors) if (d.wall === i) cuts.push([d.at, d.at + doorW]);
      });
      return cuts;
    };
    const drawEdge = (vertical: boolean, fixed: number, a0: number, a1: number, cuts: [number, number][]) => {
      for (const [s, e] of subtractIntervals(a0, a1, cuts)) {
        if (vertical) b.line(fixed, s, fixed, e);
        else b.line(s, fixed, e, fixed);
      }
    };
    const outerR: Rect = { x0: -T, y0: -T, x1: p.widthM + T, y1: p.heightM + T };
    b.rect(outerR);
    for (const c of cells) {
      // Which edges are shared with a wall (door cuts apply)?
      for (const [vertical, fixed, a0, a1] of [
        [false, c.y0, c.x0, c.x1], [false, c.y1, c.x0, c.x1],
        [true, c.x0, c.y0, c.y1], [true, c.x1, c.y0, c.y1],
      ] as const) {
        const onOuter = (vertical ? (fixed === 0 || fixed === p.widthM) : (fixed === 0 || fixed === p.heightM));
        // Exterior edges coincide with the building inner face.
        const cuts = onOuter ? [] : cutsFor(vertical, fixed + (fixed === (vertical ? c.x0 : c.y0) ? -T / 2 : T / 2), 'lo');
        drawEdge(vertical, fixed, a0, a1, cuts);
      }
    }
    // Jambs, leaves, arcs, hatch.
    for (const d of doors) {
      const w = walls[d.wall]!;
      for (const e of [d.at, d.at + doorW]) {
        if (p.doorJambs) {
          if (w.vertical) b.line(w.pos - T / 2, e, w.pos + T / 2, e);
          else b.line(e, w.pos - T / 2, e, w.pos + T / 2);
        }
      }
      if (p.doorArcs || p.doorLeaf) {
        // Swing into the low-side room, hinge at the lower jamb.
        const face = w.pos - T / 2;
        const hingeA = d.at;
        if (w.vertical) {
          const hx = face, hy = hingeA;
          if (p.doorLeaf) b.line(hx, hy, hx - doorW, hy);
          if (p.doorArcs) polyline(b, arcPoints(hx, hy, doorW, Math.PI / 2, Math.PI, 10), arcFlag);
        } else {
          const hx = hingeA, hy = face;
          if (p.doorLeaf) b.line(hx, hy, hx, hy - doorW);
          if (p.doorArcs) polyline(b, arcPoints(hx, hy, doorW, 0, Math.PI / 2, 10).map((q) => ({ x: q.x, y: q.y - 2 * (q.y - hy) })), arcFlag);
        }
      }
    }
    const hs = 0.1;
    walls.forEach((w, i) => {
      const cuts: [number, number][] = doors.filter((d) => d.wall === i).map((d) => [d.at, d.at + doorW]);
      for (const [s, e] of subtractIntervals(w.a, w.b, cuts)) {
        const r: Rect = w.vertical
          ? { x0: w.pos - T / 2, x1: w.pos + T / 2, y0: s, y1: e }
          : { x0: s, x1: e, y0: w.pos - T / 2, y1: w.pos + T / 2 };
        if (p.hatch) hatchRect(b, r, hs * p.upm / p.upm);
        if (e - s > 1) wallClicks.push({ x: (r.x0 + r.x1) / 2, y: (r.y0 + r.y1) / 2 });
      }
    });
    if (p.hatch) {
      // Exterior walls.
      const strips: Rect[] = [
        { x0: -T, y0: -T, x1: p.widthM + T, y1: 0 },
        { x0: -T, y0: p.heightM, x1: p.widthM + T, y1: p.heightM + T },
        { x0: -T, y0: 0, x1: 0, y1: p.heightM },
        { x0: p.widthM, y0: 0, x1: p.widthM + T, y1: p.heightM },
      ];
      for (const r of strips) hatchRect(b, r, hs);
    }
    if (p.windows) {
      // Two glass lines inside the top exterior wall.
      for (let k = 0; k < 2; k++) {
        const x0 = 1 + rnd() * (p.widthM - 4);
        b.line(x0, -T / 3, x0 + 1.4, -T / 3);
        b.line(x0, -2 * T / 3, x0 + 1.4, -2 * T / 3);
      }
    }

    // Rooms, closets, columns, furniture.
    for (const c of cells) {
      let outer = rectPoly(c);
      const holes: Pt[][] = [];
      const nested = false;
      const blocked: Rect[] = [];
      if (p.closet && (c.x1 - c.x0) > 4 && (c.y1 - c.y0) > 4 && rnd() < 0.6) {
        // A closet in the top-left corner sharing two room walls: L-shaped parent.
        const cw = 1.4 + rnd() * 0.6, ch = 1.2 + rnd() * 0.6;
        const inner: Rect = { x0: c.x0, y0: c.y0, x1: c.x0 + cw, y1: c.y0 + ch };
        const wallR: Rect = { x0: c.x0, y0: c.y0, x1: inner.x1 + T, y1: inner.y1 + T };
        // Closet walls: right and bottom, thickness T; inner lines at inner edge.
        b.line(inner.x1, inner.y0, inner.x1, inner.y1);
        b.line(inner.x0, inner.y1, inner.x1, inner.y1);
        b.line(wallR.x1, wallR.y0, wallR.x1, wallR.y1);
        b.line(wallR.x0, wallR.y1, wallR.x1, wallR.y1);
        // Wall ends close against the room walls (no cap needed: they touch).
        outer = [
          { x: wallR.x1, y: c.y0 }, { x: c.x1, y: c.y0 }, { x: c.x1, y: c.y1 },
          { x: c.x0, y: c.y1 }, { x: c.x0, y: wallR.y1 }, { x: wallR.x1, y: wallR.y1 },
        ];
        blocked.push(wallR);
        truth.push({
          outer: rectPoly(inner), holes: [], clicks: [{ x: (inner.x0 + inner.x1) / 2, y: (inner.y0 + inner.y1) / 2 }],
          areaM2: (inner.x1 - inner.x0) * (inner.y1 - inner.y0), nested: true,
        });
        // The closet carves its footprint out of the cell polygon above; interior clicks avoid it.
      }
      const clicks: Pt[] = [];
      const freeClick = (): Pt | null => {
        for (let k = 0; k < 20; k++) {
          const q = { x: c.x0 + 0.5 + rnd() * (c.x1 - c.x0 - 1), y: c.y0 + 0.5 + rnd() * (c.y1 - c.y0 - 1) };
          if (blocked.some((r) => q.x > r.x0 - 0.3 && q.x < r.x1 + 0.3 && q.y > r.y0 - 0.3 && q.y < r.y1 + 0.3)) continue;
          return q;
        }
        return null;
      };
      const placeBox = (size: number, margin: number): Rect | null => {
        for (let k = 0; k < 20; k++) {
          const x = c.x0 + margin + rnd() * (c.x1 - c.x0 - 2 * margin - size);
          const y = c.y0 + margin + rnd() * (c.y1 - c.y0 - 2 * margin - size);
          const r: Rect = { x0: x, y0: y, x1: x + size, y1: y + size };
          if (blocked.some((q) => r.x1 > q.x0 - 0.4 && r.x0 < q.x1 + 0.4 && r.y1 > q.y0 - 0.4 && r.y0 < q.y1 + 0.4)) continue;
          return r;
        }
        return null;
      };
      if (p.columns && rnd() < 0.5 && c.x1 - c.x0 > 3 && c.y1 - c.y0 > 3) {
        const r = placeBox(0.4, 1.0);
        if (r) {
          const filled = rnd() < 0.5;
          b.rect(r, filled ? F_STROKE | F_FILL : F_STROKE, 0.4);
          if (!filled) {
            b.line(r.x0, r.y0, r.x1, r.y1);
            b.line(r.x1, r.y0, r.x0, r.y1);
          }
          holes.push(rectPoly(r));
          blocked.push(r);
        }
      }
      if (p.furniture) {
        for (let k = 0; k < 2; k++) {
          const sz = 0.6 + rnd() * 0.8;
          const r = placeBox(sz, 0.5);
          if (r) {
            b.rect(r, F_STROKE, 0.3);
            blocked.push(r);
          }
        }
      }
      if (p.attachedFurniture && rnd() < 0.7 && c.x1 - c.x0 > 3) {
        // Cabinet against the bottom wall.
        const x = c.x0 + 1.2 + rnd() * (c.x1 - c.x0 - 3);
        const r: Rect = { x0: x, y0: c.y1 - 0.6, x1: x + 1.2, y1: c.y1 };
        if (!blocked.some((q) => r.x1 > q.x0 - 0.2 && r.x0 < q.x1 + 0.2 && r.y1 > q.y0 - 0.2 && r.y0 < q.y1 + 0.2)) {
          b.line(r.x0, r.y0, r.x1, r.y0, F_STROKE, 0.3);
          b.line(r.x0, r.y0, r.x0, r.y1, F_STROKE, 0.3);
          b.line(r.x1, r.y0, r.x1, r.y1, F_STROKE, 0.3);
          blocked.push({ ...r, y0: r.y0 });
        }
      }
      if (p.noise) {
        const tx = c.x0 + 0.4 + rnd() * Math.max(0.1, c.x1 - c.x0 - 1.2);
        const ty = c.y0 + 0.4 + rnd() * Math.max(0.1, c.y1 - c.y0 - 1.0);
        if (!blocked.some((q) => tx > q.x0 - 0.3 && tx < q.x1 + 0.3 && ty > q.y0 - 0.3 && ty < q.y1 + 0.3)) {
          for (let k = 0; k < 14; k++) {
            const gx = tx + (k % 7) * 0.06, gy = ty + Math.floor(k / 7) * 0.1;
            b.line(gx, gy, gx + 0.02 + rnd() * 0.03, gy + 0.03 + rnd() * 0.04, F_STROKE, 0.1);
          }
        }
      }
      for (let k = 0; k < 3; k++) {
        const q = freeClick();
        if (q && !blocked.some((r) => q.x > r.x0 - 0.1 && q.x < r.x1 + 0.1 && q.y > r.y0 - 0.1 && q.y < r.y1 + 0.1)) clicks.push(q);
      }
      if (!clicks.length) clicks.push({ x: (c.x0 + c.x1) / 2, y: (c.y0 + c.y1) / 2 });
      truth.push({ outer, holes, clicks, areaM2: 0, nested });
    }
    if (p.gridLines) {
      const gy = p.heightM * (0.3 + rnd() * 0.4);
      b.line(-T - 2, gy, p.widthM + T + 2, gy, F_STROKE, 0.2);
      const gx = p.widthM * (0.3 + rnd() * 0.4);
      b.line(gx, -T - 2, gx, p.heightM + T + 2, F_STROKE, 0.2);
    }
  }

  // Metres -> viewer units, centred on a page with margins.
  const upm = p.upm;
  let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
  for (const s of b.segs) {
    minX = Math.min(minX, s.x1, s.x2);
    maxX = Math.max(maxX, s.x1, s.x2);
    minY = Math.min(minY, s.y1, s.y2);
    maxY = Math.max(maxY, s.y1, s.y2);
  }
  const margin = 4 * upm;
  const ox = margin - minX * upm;
  const oy = margin - minY * upm;
  const W0 = (maxX - minX) * upm + 2 * margin;
  const H0 = (maxY - minY) * upm + 2 * margin + (p.titleBlock ? 3 * upm : 0);
  const rot = (p.rotateDeg * Math.PI) / 180;
  const cr = Math.cos(rot), sr = Math.sin(rot);
  const corners = [[0, 0], [W0, 0], [W0, H0], [0, H0]].map(([x, y]) => [x! * cr - y! * sr, x! * sr + y! * cr]);
  const rx0 = Math.min(...corners.map((q) => q[0]!)), ry0 = Math.min(...corners.map((q) => q[1]!));
  const rx1 = Math.max(...corners.map((q) => q[0]!)), ry1 = Math.max(...corners.map((q) => q[1]!));
  const PW = rx1 - rx0, PH = ry1 - ry0;
  const tx = (x: number, y: number): Pt => {
    const X = x * upm + ox, Y = y * upm + oy;
    const rx = X * cr - Y * sr - rx0, ry = X * sr + Y * cr - ry0;
    return { x: rx, y: p.mirror ? PH - ry : ry };
  };
  const tp = (x: number, y: number): Pt => tx(x, y);

  // Extra clutter outside the building: frame and title block (page space, before rotation).
  const extra: Seg[] = [];
  if (p.titleBlock) {
    const fx0 = 6, fy0 = 6, fx1 = PW - 6, fy1 = PH - 6;
    extra.push(
      { x1: fx0, y1: fy0, x2: fx1, y2: fy0, flags: F_STROKE, w: 1 },
      { x1: fx1, y1: fy0, x2: fx1, y2: fy1, flags: F_STROKE, w: 1 },
      { x1: fx1, y1: fy1, x2: fx0, y2: fy1, flags: F_STROKE, w: 1 },
      { x1: fx0, y1: fy1, x2: fx0, y2: fy0, flags: F_STROKE, w: 1 },
    );
    // Title block table: 3x4 cells bottom right.
    const cw = 5 * upm, ch = 0.5 * upm;
    const bx = fx1 - 3 * cw, by = fy1 - 4 * ch;
    for (let i = 0; i <= 3; i++) extra.push({ x1: bx + i * cw, y1: by, x2: bx + i * cw, y2: fy1, flags: F_STROKE, w: 0.5 });
    for (let j = 0; j <= 4; j++) extra.push({ x1: bx, y1: by + j * ch, x2: fx1, y2: by + j * ch, flags: F_STROKE, w: 0.5 });
  }

  const n = b.segs.length + extra.length;
  const coords = new Float32Array(n * 4);
  const flags = new Uint8Array(n);
  const widths = new Float32Array(n);
  b.segs.forEach((s, i) => {
    const a = tp(s.x1, s.y1), c = tp(s.x2, s.y2);
    coords.set([a.x, a.y, c.x, c.y], i * 4);
    flags[i] = s.flags;
    widths[i] = s.w;
  });
  extra.forEach((s, k) => {
    const i = b.segs.length + k;
    coords.set([s.x1, s.y1, s.x2, s.y2], i * 4);
    flags[i] = s.flags;
    widths[i] = s.w;
  });

  const mapPts = (pts: Pt[]): Pt[] => pts.map((q) => tp(q.x, q.y));
  const rooms: TruthRoom[] = truth.map((t) => {
    const area = Math.abs(shoelace(t.outer)) - t.holes.reduce((a, h) => a + Math.abs(shoelace(h)), 0);
    return {
      outer: mapPts(t.outer), holes: t.holes.map(mapPts), clicks: mapPts(t.clicks),
      areaM2: area, nested: t.nested,
    };
  });
  return {
    sheet: { width: PW, height: PH, coords, flags, widths, count: n },
    rooms, params: p, wallClicks: mapPts(wallClicks),
  };
}

function shoelace(p: Pt[]): number {
  let s = 0;
  for (let i = 0; i < p.length; i++) {
    const a = p[i]!, c = p[(i + 1) % p.length]!;
    s += a.x * c.y - c.x * a.y;
  }
  return s / 2;
}

/** IoU of two polygons-with-holes by rasterisation (cell in viewer units). */
export function rasterIoU(
  a: { outer: Pt[]; holes: Pt[][] }, b: { outer: Pt[]; holes: Pt[][] }, cell: number,
): { iou: number; areaA: number; areaB: number } {
  const all = [...a.outer, ...b.outer];
  let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
  for (const q of all) {
    x0 = Math.min(x0, q.x);
    y0 = Math.min(y0, q.y);
    x1 = Math.max(x1, q.x);
    y1 = Math.max(y1, q.y);
  }
  const inPoly = (x: number, y: number, o: Pt[], hs: Pt[][]): boolean => {
    if (!inside(x, y, o)) return false;
    for (const h of hs) if (inside(x, y, h)) return false;
    return true;
  };
  let inter = 0, ca = 0, cb = 0;
  for (let y = y0 + cell / 2; y < y1; y += cell) {
    for (let x = x0 + cell / 2; x < x1; x += cell) {
      const ia = inPoly(x, y, a.outer, a.holes);
      const ib = inPoly(x, y, b.outer, b.holes);
      if (ia) ca++;
      if (ib) cb++;
      if (ia && ib) inter++;
    }
  }
  const union = ca + cb - inter;
  return { iou: union ? inter / union : 1, areaA: ca * cell * cell, areaB: cb * cell * cell };
}

function inside(x: number, y: number, p: Pt[]): boolean {
  let r = false;
  for (let i = 0, j = p.length - 1; i < p.length; j = i++) {
    const a = p[i]!, c = p[j]!;
    if ((a.y > y) !== (c.y > y) && x < ((c.x - a.x) * (y - a.y)) / (c.y - a.y) + a.x) r = !r;
  }
  return r;
}
