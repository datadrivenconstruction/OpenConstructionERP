// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** Turn a measurement drawn on a sheet into the real-world region the layout engines take. */

import type { LengthUnit, Pt } from './materialsApi';

const KNOWN: readonly LengthUnit[] = ['m', 'mm', 'cm', 'ft', 'in'];

export interface ScaleLike {
  pixelsPerUnit: number;
  unitLabel: string;
}

export interface Region {
  polygon: Pt[];
  lengthUnit: LengthUnit;
}

/** Sheet points (pixels) to real units. Null when the sheet has no usable scale or the shape is not a region. */
export function regionFromPoints(points: readonly { x: number; y: number }[], scale: ScaleLike): Region | null {
  if (points.length < 3) return null;
  if (!(scale.pixelsPerUnit > 0) || !Number.isFinite(scale.pixelsPerUnit)) return null;
  const unit = (scale.unitLabel || 'm').trim().toLowerCase() as LengthUnit;
  if (!KNOWN.includes(unit)) return null;
  const polygon = points.map((p) => [p.x / scale.pixelsPerUnit, p.y / scale.pixelsPerUnit] as Pt);
  if (polygon.some(([x, y]) => !Number.isFinite(x) || !Number.isFinite(y))) return null;
  return { polygon, lengthUnit: unit };
}

/** The base quantity a supporting material is derived from, by measurement type. */
export function baseFromMeasurement(m: { type: string; value: number; unit: string }): { qty: number; unit: string; basis: 'area' | 'length' } | null {
  if (!(m.value > 0) || !Number.isFinite(m.value)) return null;
  if (m.type === 'area') return { qty: m.value, unit: m.unit, basis: 'area' };
  if (m.type === 'distance' || m.type === 'polyline') return { qty: m.value, unit: m.unit, basis: 'length' };
  return null;
}

/** Keep only segments near the edges a seam uses: the alignment never needs the middle of the sheet. */
export function trimToSeamEdges(
  segments: readonly { x1: number; y1: number; x2: number; y2: number }[],
  width: number,
  height: number,
  sides: readonly ('left' | 'right' | 'top' | 'bottom')[],
  fraction = 0.2,
  cap = 60000,
) {
  const bx = width * fraction;
  const by = height * fraction;
  const near = (s: { x1: number; y1: number; x2: number; y2: number }) =>
    sides.some((side) => {
      if (side === 'left') return Math.min(s.x1, s.x2) <= bx;
      if (side === 'right') return Math.max(s.x1, s.x2) >= width - bx;
      if (side === 'top') return Math.min(s.y1, s.y2) <= by;
      return Math.max(s.y1, s.y2) >= height - by;
    });
  const out = segments.filter(near);
  return out.length > cap ? out.slice(0, cap) : out;
}
