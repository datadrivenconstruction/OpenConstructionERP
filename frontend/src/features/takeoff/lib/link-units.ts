// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * One unit rule for a measured quantity written into an existing bill
 * position: PDF link, DWG link, DWG group link. The server twin is
 * `backend/app/modules/boq/link_quantity.py`, which answers 422 where this
 * returns `blocked`.
 *
 * - Same dimension: restated in the position's unit, so its unit rate holds.
 * - Another dimension, a lump sum or an unknown unit: blocked.
 * - A line without a unit takes the measured unit.
 */
import { convertBetween, dimensionOfUnit } from '@/shared/lib/unitConversion';

export type LinkBlockReason = 'dimension' | 'lump_sum' | 'unknown_unit';

export type LinkDecision =
  | { ok: true; quantity: number; unit: string; adoptsUnit: boolean }
  | { ok: false; reason: LinkBlockReason; measuredUnit: string; positionUnit: string };

const LUMP_SUM_UNITS = new Set(['lsum', 'ls', 'lump', 'lumpsum', 'job', 'psch', 'pausch', 'pauschal']);

const isLumpSum = (unit: string): boolean => LUMP_SUM_UNITS.has(unit.toLowerCase().replace(/[. -]/g, ''));

const round4 = (v: number): number => Math.round(v * 1e4) / 1e4;

export function resolveLinkQuantity(
  value: number,
  measuredUnit: string | null | undefined,
  positionUnit: string | null | undefined,
): LinkDecision {
  const measured = (measuredUnit ?? '').trim();
  const target = (positionUnit ?? '').trim();
  const blocked = (reason: LinkBlockReason): LinkDecision => ({
    ok: false,
    reason,
    measuredUnit: measured,
    positionUnit: target,
  });
  if (!target) return measured ? { ok: true, quantity: value, unit: measured, adoptsUnit: true } : blocked('unknown_unit');
  if (isLumpSum(target)) return blocked('lump_sum');
  const from = dimensionOfUnit(measured);
  const to = dimensionOfUnit(target);
  if (from && to && from !== to) return blocked('dimension');
  const converted = measured ? convertBetween(value, measured, target) : null;
  if (converted === null) return blocked('unknown_unit');
  return { ok: true, quantity: converted === value ? value : round4(converted), unit: target, adoptsUnit: false };
}

/** What the confirm dialog shows when the position counts in another unit than the reader measured in. */
export interface LinkConversion {
  from: string;
  to: string;
}

const fmt = (n: number): string => String(round4(n));

/**
 * "586 sq ft" -> "54.4412 m2", or null when the shown unit and the position's
 * unit are the same one under two spellings (m / lm, sq ft / ft2).
 */
export function linkConversion(
  shown: { value: number; unit: string },
  linked: { quantity: number; unit: string },
): LinkConversion | null {
  const factor = convertBetween(1, shown.unit, linked.unit);
  if (factor === null || Math.abs(factor - 1) < 1e-9) return null;
  return { from: `${fmt(shown.value)} ${shown.unit}`, to: `${fmt(linked.quantity)} ${linked.unit}` };
}
