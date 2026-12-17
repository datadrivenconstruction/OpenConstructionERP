import { fromDisplayQuantity, toDisplayQuantity } from '@/shared/lib/unitConversion';

export type LinkMeasureKind = 'length' | 'area' | 'radius';

/** A measured quantity as the link dialog shows it and as the BOQ stores it. */
export interface LinkQuantity {
  /** Shown value, rounded once, in the display unit (sq ft for imperial). */
  value: number;
  /** Display unit label. */
  unit: string;
  /** Metric-canonical value written to the BOQ; it converts back to exactly `value`. */
  stored: number;
  /** Metric-canonical unit written to the BOQ. */
  storedUnit: string;
  kind: LinkMeasureKind;
}

/**
 * One rounding rule for a quantity linked to the BOQ: round in the unit the
 * reader sees, then derive the stored metric value from that rounded number.
 * Rounding the metric value first and converting afterwards made the BOQ show
 * 55,164.019 sq ft for a dialog that read 5,124.91 m² (55,164.013 sq ft).
 */
export function linkQuantity(
  metricValue: number,
  metricUnit: string,
  kind: LinkMeasureKind,
  system: 'metric' | 'imperial',
): LinkQuantity {
  const shown = toDisplayQuantity(metricValue, metricUnit, system);
  const value = Math.round(shown.value * 100) / 100;
  const back = fromDisplayQuantity(value, metricUnit, system);
  const stored = system === 'imperial' ? Number(back.toPrecision(12)) : value;
  return { value, unit: shown.unit, stored, storedUnit: metricUnit, kind };
}

const IMPERIAL_DRAWING_UNITS = new Set(['in', 'inch', 'inches', 'ft', 'foot', 'feet', 'yd', 'yards', 'mi', 'miles', 'us_survey_feet']);

/**
 * Unit system for quantities linked to the BOQ: the project's own system when
 * it has one, else imperial for a drawing authored in inches or feet, else the
 * reader's display preference.
 */
export function linkUnitSystem(
  projectSystem: 'metric' | 'imperial' | null,
  drawingUnits: string | null | undefined,
  preference: 'metric' | 'imperial',
): 'metric' | 'imperial' {
  if (projectSystem) return projectSystem;
  if (drawingUnits && IMPERIAL_DRAWING_UNITS.has(drawingUnits.trim().toLowerCase())) return 'imperial';
  return preference;
}
