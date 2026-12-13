// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * "Check a dimension": the user picks two points on a dimension whose real
 * length is printed on the sheet and types that length; this reports how far the
 * current scale is off, live.
 */
import { parseDimensionText } from './dimensions';

export type CheckVerdict = 'match' | 'close' | 'off';

export interface DimensionCheck {
  /** Length at the current scale, in `unit`. */
  measured: number;
  expected: number;
  /** Signed percent error of the measurement vs. the expected length. */
  errorPct: number;
  verdict: CheckVerdict;
  /** pixelsPerUnit that would make the picked span equal the expected length. */
  correctedPixelsPerUnit: number;
  /** correctedPixelsPerUnit / current, i.e. the factor the scale is off by. */
  factor: number;
}

export const MATCH_PCT = 0.5;
export const CLOSE_PCT = 2;

/**
 * @param pickedPixels distance between the two picked points (viewer units)
 * @param pixelsPerUnit the page's current calibration
 * @param expected the real length the user states, in the calibration unit
 */
export function checkDimension(pickedPixels: number, pixelsPerUnit: number, expected: number): DimensionCheck | null {
  if (!(pickedPixels > 0) || !(pixelsPerUnit > 0) || !(expected > 0)) return null;
  const measured = pickedPixels / pixelsPerUnit;
  const errorPct = ((measured - expected) / expected) * 100;
  const abs = Math.abs(errorPct);
  const corrected = pickedPixels / expected;
  return {
    measured,
    expected,
    errorPct,
    verdict: abs <= MATCH_PCT ? 'match' : abs <= CLOSE_PCT ? 'close' : 'off',
    correctedPixelsPerUnit: corrected,
    factor: corrected / pixelsPerUnit,
  };
}

const TO_M: Record<string, number> = { m: 1, cm: 0.01, mm: 0.001, ft: 0.3048, in: 0.0254 };

/**
 * Read a typed length ("3600", "3.6 m", `12'-6"`) as a value in `unitLabel`
 * (the calibration unit). Plain numbers are taken as already in that unit.
 */
export function parseExpectedLength(input: string, unitLabel: string): number | null {
  const s = input.trim();
  if (!s) return null;
  const plain = /^\d+(?:[.,]\d+)?$/.exec(s);
  if (plain) {
    const v = Number(s.replace(',', '.'));
    return v > 0 ? v : null;
  }
  const parsed = parseDimensionText(s);
  if (!parsed || parsed.basis === 'assumed_mm' || parsed.basis === 'assumed_m') return null;
  const toTarget = TO_M[unitLabel.toLowerCase()];
  if (!toTarget) return null;
  const meters = parsed.mm / 1000;
  return meters / toTarget;
}
