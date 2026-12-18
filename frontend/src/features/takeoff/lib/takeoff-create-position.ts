// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Form logic for "Create new position" in the takeoff link-to-bill picker:
 * the default section, the unit the
 * position is stated in and the quantity preview the estimator confirms.
 *
 * The server creates the position and computes its quantity
 * (`POST /v1/takeoff/measurements/{id}/create-boq-position/`); the preview
 * here uses the same fold (`effectiveQuantity` / `effectiveUnit`) so what the
 * picker shows is what lands in the bill.
 *
 * Pure and React-free so it unit-tests on its own.
 */

import type { MeasurementSystem } from '@/stores/usePreferencesStore';
import { rememberedSection, sectionOptions, type BillRow } from '@/features/boq/sectionChoice';
import { convertUnit } from '@/shared/lib/unitConversion';
import type { Measurement } from './takeoff-types';
import { effectiveUnit, reportedMagnitude } from './takeoff-quantity';

/**
 * Default section for a new position: the one last used for this bill, else its
 * last section, the place the BOQ editor's "Add position" puts a line when
 * nothing is selected. Empty string (top level) when the bill has no sections.
 */
export function defaultSectionId(positions: readonly BillRow[], boqId = ''): string {
  return rememberedSection(boqId, positions) || (sectionOptions(positions).at(-1)?.id ?? '');
}

/** Canonical metric unit code of a reported quantity (`m²` -> `m2`). */
export function canonicalReportedUnit(m: Measurement): string {
  const unit = effectiveUnit(m) || '';
  return unit.replace('²', '2').replace('³', '3');
}

/**
 * Unit the new position is stated in: the canonical metric unit, or its
 * imperial counterpart (`m2` -> `ft2`) for a reader working in imperial, so
 * an imperial bill is priced per square foot. Units with no imperial
 * counterpart (pcs) stay as they are.
 */
export function positionUnitFor(m: Measurement, system: MeasurementSystem): string {
  const metric = canonicalReportedUnit(m);
  if (system !== 'imperial' || !metric) return metric;
  const special = IMPERIAL_BILL_UNITS[metric];
  if (special) return special.unit;
  return convertUnit(0, metric, 'imperial').unit || metric;
}

/** Imperial bill units that differ from the plain conversion: volumes are bought
 *  by the cubic yard, pieces are counted "each". */
const IMPERIAL_BILL_UNITS: Record<string, { unit: string; factor: number }> = {
  m3: { unit: 'yd3', factor: 1 / 0.764554857984 },
  pcs: { unit: 'ea', factor: 1 },
};

/** Quantity preview in the position's unit, rounded to 4 decimals like the bill. */
export function positionQuantityFor(m: Measurement, system: MeasurementSystem): number {
  const metric = reportedMagnitude(m);
  const unit = canonicalReportedUnit(m);
  const special = IMPERIAL_BILL_UNITS[unit];
  const value =
    system !== 'imperial'
      ? metric
      : special
        ? metric * special.factor
        : convertUnit(metric, unit, 'imperial').value;
  return Math.round(value * 1e4) / 1e4;
}
