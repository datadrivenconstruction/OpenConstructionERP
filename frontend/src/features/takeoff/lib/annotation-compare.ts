// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * "Compare to annotation" (RFC 38 R9): find the quantity the drawing prints next
 * to a measured shape ("375 SF") and report how far the measurement is from it.
 * Mirrors `scale_math.parse_annotation_quantity` on the server, which re-checks
 * the stored text as the `takeoff.scale.annotation_mismatch` validation rule.
 */
import type { TextLine } from './scale/text';

const SQ_FT = 0.3048 * 0.3048;
const CU_YD = (0.3048 * 3) ** 3;

export type AnnotationKind = 'area' | 'length' | 'volume';

/** Flag a measurement that differs from the printed figure by more than this. */
export const ANNOTATION_TOLERANCE_PCT = 2;

const UNITS: Record<string, [AnnotationKind, number]> = {
  sf: ['area', SQ_FT],
  's.f.': ['area', SQ_FT],
  sqft: ['area', SQ_FT],
  'sq ft': ['area', SQ_FT],
  'sq. ft.': ['area', SQ_FT],
  ft2: ['area', SQ_FT],
  'ft\u00B2': ['area', SQ_FT],
  sy: ['area', 0.83612736],
  'sq yd': ['area', 0.83612736],
  m2: ['area', 1],
  'm\u00B2': ['area', 1],
  sqm: ['area', 1],
  'sq m': ['area', 1],
  lf: ['length', 0.3048],
  'l.f.': ['length', 0.3048],
  'lin ft': ['length', 0.3048],
  ft: ['length', 0.3048],
  m: ['length', 1],
  lm: ['length', 1],
  cy: ['volume', CU_YD],
  'cu yd': ['volume', CU_YD],
  m3: ['volume', 1],
  'm\u00B3': ['volume', 1],
};

const ALT = Object.keys(UNITS)
  .sort((a, b) => b.length - a.length)
  .map((u) => u.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'))
  .join('|');
const QUANTITY_RE = new RegExp(`(?<![\\w.])(\\d[\\d,]*(?:\\.\\d+)?)\\s*(${ALT})(?![\\w])`, 'i');

export interface AnnotationQuantity {
  text: string;
  kind: AnnotationKind;
  /** Value in m, m2 or m3. */
  si: number;
}

/** Read the first `<number> <unit>` quantity from drawing text. */
export function parseAnnotationQuantity(raw: string): AnnotationQuantity | null {
  const m = QUANTITY_RE.exec(raw ?? '');
  if (!m) return null;
  const value = Number(m[1]!.replace(/,/g, ''));
  const entry = UNITS[m[2]!.toLowerCase()];
  if (!entry || !Number.isFinite(value)) return null;
  return { text: m[0], kind: entry[0], si: value * entry[1] };
}

/**
 * The printed quantity nearest to a shape: a text line whose centre lies inside
 * the shape's bounding box grown by a margin, of the same kind as the measurement.
 */
export function nearestAnnotation(
  lines: readonly TextLine[],
  points: ReadonlyArray<{ x: number; y: number }>,
  kind: AnnotationKind,
): AnnotationQuantity | null {
  if (points.length === 0) return null;
  const xs = points.map((p) => p.x);
  const ys = points.map((p) => p.y);
  const minX = Math.min(...xs);
  const maxX = Math.max(...xs);
  const minY = Math.min(...ys);
  const maxY = Math.max(...ys);
  const margin = Math.max(36, 0.15 * Math.max(maxX - minX, maxY - minY));
  const cx = (minX + maxX) / 2;
  const cy = (minY + maxY) / 2;
  let best: { q: AnnotationQuantity; d: number } | null = null;
  for (const line of lines) {
    if (line.cx < minX - margin || line.cx > maxX + margin || line.cy < minY - margin || line.cy > maxY + margin) continue;
    const q = parseAnnotationQuantity(line.str);
    if (!q || q.kind !== kind) continue;
    const d = Math.hypot(line.cx - cx, line.cy - cy);
    if (!best || d < best.d) best = { q, d };
  }
  return best ? best.q : null;
}

export interface AnnotationComparison {
  diffPct: number;
  flagged: boolean;
}

/** Measured vs printed, both in SI. `null` when the printed figure is unusable. */
export function compareToAnnotation(measuredSi: number, statedSi: number): AnnotationComparison | null {
  if (!Number.isFinite(measuredSi) || !Number.isFinite(statedSi) || statedSi <= 0) return null;
  const diffPct = ((measuredSi - statedSi) / statedSi) * 100;
  return { diffPct, flagged: Math.abs(diffPct) > ANNOTATION_TOLERANCE_PCT };
}
