// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** Pure mapping from detector proposals to takeoff measurements. */

import type { Measurement } from '../takeoff-types';
import { formatFixedDigits } from '../measurement-format';
import { UNIT_TO_METERS, type CalibrationUnit } from '../../../../modules/pdf-takeoff/data/scale-helpers';
import type { RoomProposal, WallProposal, Pt } from './types';

export interface ScaleLike {
  pixelsPerUnit: number;
  unitLabel: string;
}

export interface ConvertCtx {
  scale: ScaleLike;
  page: number;
  group: string;
  /** Next free id suffix source, injected for deterministic tests. */
  newId: () => string;
  annotation: string;
  suggested?: boolean;
  format: (value: number, unit: string) => string;
}

/** Viewer units per metre for a calibrated scale, null when uncalibrated or the unit is unknown. */
export function unitsPerMetre(scale: ScaleLike | null | undefined): number | null {
  if (!scale || !(scale.pixelsPerUnit > 0)) return null;
  const f = UNIT_TO_METERS[scale.unitLabel as CalibrationUnit];
  return f ? scale.pixelsPerUnit / f : null;
}

export function polygonArea(p: readonly Pt[]): number {
  let s = 0;
  for (let i = 0; i < p.length; i++) {
    const a = p[i]!;
    const b = p[(i + 1) % p.length]!;
    s += a.x * b.y - b.x * a.y;
  }
  return Math.abs(s) / 2;
}

function realArea(viewerArea: number, scale: ScaleLike): number {
  return scale.pixelsPerUnit > 0 ? viewerArea / (scale.pixelsPerUnit * scale.pixelsPerUnit) : 0;
}

/**
 * The room is stored as its outer boundary (the quantity the server derives from
 * the points) and every subtracted island as a deduction row, so net area is
 * the same on screen and after a round trip.
 */
export function roomToMeasurements(room: RoomProposal, ctx: ConvertCtx): { room: Measurement; deductions: Measurement[] } {
  const { scale } = ctx;
  const areaUnit = `${scale.unitLabel}\u00B2`;
  const gross = polygonArea(room.outer);
  const value = realArea(gross, scale);
  const perim = scale.pixelsPerUnit > 0 ? room.perimeter / scale.pixelsPerUnit : 0;
  const id = ctx.newId();
  const notes: string[] = [];
  if (room.floorHatch) notes.push(`${room.floorHatch.pattern}/${room.floorHatch.material}`);
  const main: Measurement = {
    id,
    type: 'area',
    points: room.outer.map((p) => ({ x: p.x, y: p.y })),
    value,
    unit: areaUnit,
    label: `${ctx.format(value, areaUnit)} (P: ${ctx.format(perim, scale.unitLabel)})`,
    annotation: ctx.annotation,
    page: ctx.page,
    group: ctx.group,
    confidence: room.confidence,
    ...(ctx.suggested ? { suggested: true } : {}),
    ...(notes.length ? { notes: notes.join('; ') } : {}),
  };
  const deductions: Measurement[] = [];
  room.holes.forEach((h, i) => {
    const isl = room.islands.filter((x) => x.subtracted)[i];
    const a = realArea(polygonArea(h), scale);
    deductions.push({
      id: `${id}_d${i}`,
      type: 'area',
      points: h.map((p) => ({ x: p.x, y: p.y })),
      value: a,
      unit: areaUnit,
      label: ctx.format(a, areaUnit),
      annotation: `${ctx.annotation} - ${isl?.kind ?? 'island'}`,
      page: ctx.page,
      group: ctx.group,
      isDeduction: true,
      confidence: room.confidence,
      ...(ctx.suggested ? { suggested: true } : {}),
    });
  });
  return { room: main, deductions };
}

export function wallToMeasurement(w: WallProposal, ctx: ConvertCtx): Measurement {
  const { scale } = ctx;
  const value = scale.pixelsPerUnit > 0 ? w.length / scale.pixelsPerUnit : 0;
  const th = scale.pixelsPerUnit > 0 ? w.thickness / scale.pixelsPerUnit : 0;
  return {
    id: ctx.newId(),
    type: 'distance',
    points: [{ x: w.x1, y: w.y1 }, { x: w.x2, y: w.y2 }],
    value,
    unit: scale.unitLabel,
    label: ctx.format(value, scale.unitLabel),
    annotation: ctx.annotation,
    page: ctx.page,
    group: ctx.group,
    confidence: w.confidence,
    notes: `t=${formatFixedDigits(th, 3)} ${scale.unitLabel}${w.hatch ? `; ${w.hatch.pattern}/${w.hatch.material}` : ''}`,
    ...(ctx.suggested ? { suggested: true } : {}),
  };
}

/** Feature flag: off by default until the corpus bar is cleared on real sheets. */
export function isOneClickEnabled(): boolean {
  try {
    if (typeof localStorage !== 'undefined' && localStorage.getItem('oe_takeoff_oneclick') === '1') return true;
  } catch {
    /* storage blocked */
  }
  const env = (import.meta as { env?: Record<string, string | undefined> }).env;
  return env?.VITE_TAKEOFF_ONECLICK === '1';
}
