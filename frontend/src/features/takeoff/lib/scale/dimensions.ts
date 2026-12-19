// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Dimension-string signal: a number printed on a dimension line says how long
 * that line is in the real world; the vector geometry says how long it is on
 * paper. Their ratio is the sheet scale. Many agreeing samples make a signal.
 */
import type { VectorSheet } from '../vector/sheet';
import { snapRatio } from './decide';
import type { TextLine } from './text';

export interface DimValue {
  /** Real length in millimetres. */
  mm: number;
  /** How the unit was known. */
  basis: 'explicit' | 'imperial' | 'assumed_mm' | 'assumed_m';
}

const UNIT_MM: Record<string, number> = { mm: 1, cm: 10, m: 1000 };

export function parseDimensionText(raw: string): DimValue | null {
  const s = raw.trim().replace(/[\u2032\u2019\u2018]/g, "'").replace(/[\u2033\u201d\u201c]/g, '"');
  // Millimetres are whole numbers on drawings: `1,250 mm` and `1 250 mm` carry a thousands group.
  let m = /^(\d{1,3}(?:[,\s\u00a0]\d{3})+)\s*mm$/i.exec(s);
  if (m) return { mm: Number(m[1]!.replace(/[,\s\u00a0]/g, '')), basis: 'explicit' };
  m = /^(\d+(?:[.,]\d+)?)\s*(mm|cm|m)$/i.exec(s);
  if (m) {
    const v = Number(m[1]!.replace(',', '.')) * UNIT_MM[m[2]!.toLowerCase()]!;
    return v > 0 ? { mm: v, basis: 'explicit' } : null;
  }
  // Unit words for imperial lengths: `15 ft`, `186 in`.
  m = /^(\d+(?:[.,]\d+)?)\s*(ft|feet|foot|in|inch|inches)$/i.exec(s);
  if (m) {
    const n = Number(m[1]!.replace(',', '.'));
    const inches = /^(?:ft|feet|foot)$/i.test(m[2]!) ? n * 12 : n;
    return inches > 0 ? { mm: inches * 25.4, basis: 'imperial' } : null;
  }
  m = /^(?:(\d+(?:\.\d+)?)\s*')?\s*-?\s*(?:(\d+(?:\.\d+)?)(?:\s+(\d+)\/(\d+))?\s*")?$/.exec(s);
  if (m && (m[1] !== undefined || m[2] !== undefined) && /['"]/.test(s)) {
    const inches = (m[1] ? Number(m[1]) * 12 : 0) + (m[2] ? Number(m[2]) : 0) + (m[3] && m[4] && Number(m[4]) ? Number(m[3]) / Number(m[4]) : 0);
    return inches > 0 ? { mm: inches * 25.4, basis: 'imperial' } : null;
  }
  // Fraction-only inches: `3/4"`.
  m = /^(\d+)\/(\d+)\s*"$/.exec(s);
  if (m && Number(m[2]) > 0) return { mm: (Number(m[1]) / Number(m[2])) * 25.4, basis: 'imperial' };
  m = /^(\d{2,6})$/.exec(s);
  if (m) {
    const v = Number(m[1]);
    return v >= 10 ? { mm: v, basis: 'assumed_mm' } : null;
  }
  m = /^(\d{1,3}[.,]\d{1,3})$/.exec(s);
  if (m) {
    const v = Number(m[1]!.replace(',', '.'));
    return v >= 0.1 && v <= 500 ? { mm: v * 1000, basis: 'assumed_m' } : null;
  }
  return null;
}

export interface DimensionSample {
  line: TextLine;
  value: DimValue;
  /** Length of the dimension line on the page, viewer units. */
  paperLen: number;
  /** Real mm per viewer unit (ratio = realMm / (paperLen*25.4/72)). */
  ratio: number;
}

const cross = (ax: number, ay: number, bx: number, by: number) => ax * by - ay * bx;

/** Length of the dimension line carrying `line`'s text along direction (ux, uy), or null. */
function measureAlong(sheet: VectorSheet, line: TextLine, ux: number, uy: number): number | null {
  const h = line.h;
  const R = Math.max(2.5 * h, line.w / 2 + 1.5 * h);
  const { ids } = sheet.index.query(line.cx, line.cy, R, 400);
  const nx = -uy;
  const ny = ux;
  const ivs: Array<[number, number, number]> = []; // t0, t1, offset
  for (const id of ids) {
    const [x1, y1, x2, y2] = sheet.segment(id);
    const dx = x2 - x1;
    const dy = y2 - y1;
    const len = Math.hypot(dx, dy);
    if (len < 0.5 * h) continue;
    if (Math.abs(cross(dx, dy, ux, uy)) > 0.03 * len) continue;
    const off = (x1 - line.cx) * nx + (y1 - line.cy) * ny;
    if (Math.abs(off) > 2.5 * h) continue;
    const t1 = (x1 - line.cx) * ux + (y1 - line.cy) * uy;
    const t2 = (x2 - line.cx) * ux + (y2 - line.cy) * uy;
    ivs.push([Math.min(t1, t2), Math.max(t1, t2), off]);
  }
  if (ivs.length === 0) return null;
  // Prefer the offset band closest to the text, then chain intervals across the text gap.
  ivs.sort((p, q) => Math.abs(p[2]) - Math.abs(q[2]));
  const band = ivs[0]![2];
  const sameBand = ivs.filter((v) => Math.abs(v[2] - band) <= 0.6 * h).sort((p, q) => p[0] - q[0]);
  // Union touching intervals, then bridge the break the text itself makes.
  const comps: Array<[number, number]> = [];
  for (const [a, b] of sameBand) {
    const last = comps[comps.length - 1];
    if (last && a <= last[1] + 0.6 * h) last[1] = Math.max(last[1], b);
    else comps.push([a, b]);
  }
  const half = line.w / 2 + 0.6 * h;
  for (let i = 0; i + 1 < comps.length; ) {
    const left = comps[i]!;
    const right = comps[i + 1]!;
    if (left[1] <= half && right[0] >= -half && right[0] - left[1] <= line.w + 2.6 * h) {
      left[1] = Math.max(left[1], right[1]);
      comps.splice(i + 1, 1);
    } else i++;
  }
  const hit = comps.find((c) => c[0] <= half && c[1] >= -half);
  if (!hit) return null;
  const [lo, hi] = hit;
  const L = hi - lo;
  if (L < Math.max(2.5 * h, line.w * 1.1)) return null;
  // Both ends need a terminator: an arrow, tick or extension line crossing the dimension line.
  for (const t of [lo, hi]) {
    const ex = line.cx + ux * t + nx * band;
    const ey = line.cy + uy * t + ny * band;
    const near = sheet.index.query(ex, ey, Math.max(1.2, 0.5 * h), 60);
    const ok = near.ids.some((id) => {
      const [x1, y1, x2, y2] = sheet.segment(id);
      const dx = x2 - x1;
      const dy = y2 - y1;
      const len = Math.hypot(dx, dy);
      return len > 0 && Math.abs(cross(dx, dy, ux, uy)) >= 0.2 * len;
    });
    if (!ok) return null;
  }
  return L;
}

export function measureDimensionLine(sheet: VectorSheet, line: TextLine): number | null {
  const ux = Math.cos(line.angle);
  const uy = Math.sin(line.angle);
  // Aligned dimension (text along the line) first, then unidirectional (text across it).
  return measureAlong(sheet, line, ux, uy) ?? measureAlong(sheet, line, -uy, ux);
}

export function collectDimensionSamples(sheet: VectorSheet, lines: readonly TextLine[], maxLines = 4000): DimensionSample[] {
  const out: DimensionSample[] = [];
  let seen = 0;
  for (const line of lines) {
    if (seen++ > maxLines) break;
    const value = parseDimensionText(line.str);
    if (!value) continue;
    const paperLen = measureDimensionLine(sheet, line);
    if (!paperLen) continue;
    out.push({ line, value, paperLen, ratio: value.mm / ((paperLen * 25.4) / 72) });
  }
  return out;
}

export interface DimensionCluster {
  ratio: number;
  members: DimensionSample[];
  /** Unit assumption the cluster relied on. */
  assumed: boolean;
  standard: boolean;
}

/** Largest group of samples whose ratios agree within `tol` (relative). */
export function clusterRatios<T extends { ratio: number }>(items: readonly T[], tol = 0.03): T[] {
  const s = [...items].filter((i) => i.ratio > 0).sort((a, b) => a.ratio - b.ratio);
  let best: T[] = [];
  let j = 0;
  for (let i = 0; i < s.length; i++) {
    while (s[i]!.ratio > s[j]!.ratio * (1 + 2 * tol)) j++;
    if (i - j + 1 > best.length) best = s.slice(j, i + 1);
  }
  return best;
}

/**
 * Best dimension cluster. Plain integers are read as millimetres; if that does
 * not give a standard scale but centimetres does, centimetres win (and the
 * cluster is flagged as assumed).
 */
export function bestDimensionCluster(samples: readonly DimensionSample[], minMembers = 3): DimensionCluster | null {
  const attempt = (factor: number): DimensionCluster | null => {
    const scaled = samples.map((s) => ({
      ...s,
      ratio: s.value.basis === 'assumed_mm' ? s.ratio * factor : s.ratio,
    }));
    const members = clusterRatios(scaled);
    if (members.length < minMembers) return null;
    const sorted = members.map((m) => m.ratio).sort((a, b) => a - b);
    const med = sorted[Math.floor(sorted.length / 2)]!;
    const snapped = snapRatio(med);
    const standard = Math.abs(snapped - med) / snapped <= 0.04 && snapped !== Math.round(med) ? true : Math.abs(snapped - med) / snapped <= 0.04;
    return {
      ratio: standard ? snapped : med,
      members,
      assumed: members.some((m) => m.value.basis.startsWith('assumed')),
      standard,
    };
  };
  const mm = attempt(1);
  if (mm?.standard) return mm;
  const cm = attempt(10);
  if (cm?.standard) return cm;
  return mm ?? cm;
}
