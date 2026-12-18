// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Has the bill fallen behind the drawing? A position takes the sum of its
 * linked measurements. Once it was edited by hand, a later change of a
 * measurement (redrawn, an opening added) does not overwrite it, on purpose.
 * This compares the two so the takeoff can ASK ("bill 27.51 m2, measured
 * 68.40 m2, update the bill?") and a person decides.
 *
 * Pure and React-free so it unit-tests on its own.
 */

import { convertBetween } from '@/shared/lib/unitConversion';
import type { Measurement } from './takeoff-types';
import { linkQuantityFactor } from './takeoff-link-overwrite';
import { reportedMagnitude } from './takeoff-quantity';
import { canonicalReportedUnit } from './takeoff-create-position';

/** The fields of a bill position the comparison reads. */
export interface LinkedPositionLike {
  id: string;
  quantity: number | string | null | undefined;
  /** Set on a line in factor mode: `quantity` is then net x factor. */
  net_quantity?: string | null;
  quantity_factor?: string | null;
  unit?: string | null;
  metadata?: Record<string, unknown> | null;
}

export interface LinkedQuantityDrift<P extends LinkedPositionLike> {
  position: P;
  /** Quantity the bill holds now, in the position's unit. */
  billQuantity: number;
  /** What the bill would hold: the reported quantity in the position's unit, times its factor. */
  measuredQuantity: number;
  /** The position's unit, or the measurement's when the position has none. */
  unit: string;
}

const round4 = (v: number): number => Math.round(v * 1e4) / 1e4;

/** One measurement that feeds a bill line, as the server sees it (`GET .../measurement-links/`). */
export interface MeasurementLink {
  position_id: string;
  measurement_id: string;
  /** Net quantity in the unit of the line, or null when it cannot be summed. */
  quantity: string | null;
  /** `ok`, or the reason: skipped_no_value, skipped_unit. */
  outcome: string;
}

export type LinkedTotal = { ok: true; quantity: number; unit: string } | { ok: false; outcome: string };

/** The shapes of the open drawing that feed `positionId`; `links` knows which synced ones the server counts. */
function localShapes(
  positionId: string,
  measurements: readonly Measurement[],
  links: readonly MeasurementLink[],
): Measurement[] {
  const counted = new Set(links.filter((l) => l.position_id === positionId).map((l) => l.measurement_id));
  return measurements.filter(
    (m) =>
      m.linkedPositionId === positionId && !m.isDeduction && !m.suggested && (!m.serverId || counted.has(m.serverId)),
  );
}

/**
 * The net quantity every linked measurement gives a bill line: the shapes of
 * the open drawing with their live figures, the others as the server holds
 * them. The same rule as the server: one shape without a value or in another
 * dimension blocks the sum, a partial one is never returned. `without` leaves
 * out the measurement that is being linked right now.
 */
export function linkedTotal(
  position: Pick<LinkedPositionLike, 'id' | 'unit'>,
  measurements: readonly Measurement[],
  links: readonly MeasurementLink[],
  without?: string,
): LinkedTotal {
  const here = new Set(measurements.flatMap((m) => (m.serverId ? [m.serverId] : [])));
  let unit = (position.unit ?? '').trim();
  let quantity = 0;
  for (const m of localShapes(position.id, measurements, links)) {
    if (m.id === without) continue;
    const value = reportedMagnitude(m);
    const empty = value === 0 && links.some((l) => l.measurement_id === m.serverId && l.outcome === 'skipped_no_value');
    if (empty || !Number.isFinite(value)) return { ok: false, outcome: 'skipped_no_value' };
    const metric = canonicalReportedUnit(m);
    const part = unit ? convertBetween(value, metric, unit) : value;
    if (part === null || !Number.isFinite(part)) return { ok: false, outcome: 'skipped_unit' };
    unit = unit || metric;
    quantity += round4(part);
  }
  for (const link of links) {
    if (link.position_id !== position.id || here.has(link.measurement_id)) continue;
    if (link.quantity === null) return { ok: false, outcome: link.outcome };
    quantity += Number(link.quantity);
  }
  return { ok: true, quantity: round4(quantity), unit };
}

/**
 * The difference between a bill position and the sum of its linked
 * measurements, or `null` when there is nothing to propose: `m` does not feed
 * a position among `positions`, the sum is blocked, or the figures agree to
 * the bill's 4 decimals.
 */
export function linkedQuantityDrift<P extends LinkedPositionLike>(
  m: Measurement,
  positions: readonly P[],
  measurements: readonly Measurement[],
  links: readonly MeasurementLink[],
): LinkedQuantityDrift<P> | null {
  const position = positions.find((p) => p.id === m.linkedPositionId);
  if (!position || !localShapes(position.id, [m], links).length) return null;
  const billQuantity = Number(position.quantity);
  if (!Number.isFinite(billQuantity)) return null;
  const total = linkedTotal(position, measurements, links);
  if (!total.ok) return null;
  const measuredQuantity = round4(total.quantity * linkQuantityFactor(position));
  // Two rounding paths (server Decimal, client float) may land a unit of the
  // last place apart; that is the same quantity, not a drift.
  const tolerance = Math.max(0.0005, Math.abs(billQuantity) * 1e-6);
  if (Math.abs(measuredQuantity - round4(billQuantity)) <= tolerance) return null;
  return { position, billQuantity, measuredQuantity, unit: total.unit };
}

/** Why the line of `m` does not follow its measurements (a `skipped_*` outcome), or `null`. */
export function linkedQuantityBlock(
  m: Measurement,
  positions: readonly LinkedPositionLike[],
  measurements: readonly Measurement[],
  links: readonly MeasurementLink[],
): { outcome: string; unit: string } | null {
  const position = positions.find((p) => p.id === m.linkedPositionId);
  if (!position || !localShapes(position.id, [m], links).length) return null;
  const total = linkedTotal(position, measurements, links);
  return total.ok ? null : { outcome: total.outcome, unit: position.unit ?? '' };
}
