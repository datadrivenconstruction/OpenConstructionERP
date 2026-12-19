// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Read a typed real-world length into metres, for calibration and depth fields.
 *
 * Accepts `15'`, `15 ft`, `15'-6"`, `15' 6 1/2"`, `186 in`, `186"`, `4.72 m`,
 * `3600 mm`, `12 cm`, and a bare number in the field's own unit. Conversions use
 * the exact definitions 1 ft = 0.3048 m and 1 in = 0.0254 m.
 */

import { type CalibrationUnit, UNIT_TO_METERS } from './scale-helpers';

const FT = UNIT_TO_METERS.ft;
const IN = UNIT_TO_METERS.in;

const NUM = String.raw`\d+(?:[.,]\d+)?`;
const FRACTION = String.raw`(?:\s+\d+\/\d+)?`;

function num(raw: string): number {
  return Number(raw.replace(',', '.'));
}

function fractionInches(whole: string, frac: string | undefined): number {
  let v = num(whole);
  if (frac) {
    const [a, b] = frac.trim().split('/').map(Number);
    if (b) v += (a ?? 0) / b;
  }
  return v;
}

/**
 * @param raw What the user typed.
 * @param fallbackUnit Unit applied to a bare number.
 * @returns Length in metres, or `null` when the text is not a positive length.
 */
export function parseLengthInput(raw: string, fallbackUnit: CalibrationUnit = 'm'): number | null {
  const s = raw
    .trim()
    .replace(/[′’‘]/g, "'")
    .replace(/[″“”]/g, '"')
    .replace(/\s+/g, ' ');
  if (!s) return null;

  // Feet and inches: 15'  15'-6"  15' 6 1/2"  15'6
  let m = new RegExp(`^(${NUM})\\s*'\\s*-?\\s*(?:(${NUM})(${FRACTION})\\s*"?)?$`).exec(s);
  if (m) {
    const feet = num(m[1]!);
    const inches = m[2] ? fractionInches(m[2], m[3]) : 0;
    const metres = feet * FT + inches * IN;
    return metres > 0 ? metres : null;
  }

  // Feet then inches in words: 5 ft 6 in, 5 ft 6 1/2 in
  m = new RegExp(`^(${NUM})\\s*(?:ft|feet|foot)\\s*-?\\s*(${NUM})(${FRACTION})\\s*(?:"|in|inch|inches)?$`, 'i').exec(s);
  if (m) {
    const metres = num(m[1]!) * FT + fractionInches(m[2]!, m[3]) * IN;
    return metres > 0 ? metres : null;
  }

  // Fraction-only inches: 3/4"  1/2 in
  m = /^(\d+)\/(\d+)\s*(?:"|in|inch|inches)$/i.exec(s);
  if (m && Number(m[2]) > 0) return (Number(m[1]) / Number(m[2])) * IN || null;

  // Whole millimetres with a comma thousands group: 1,250 mm
  m = /^(\d{1,3}(?:,\d{3})+)\s*mm$/i.exec(s);
  if (m) return Number(m[1]!.replace(/,/g, '')) * 0.001;

  // Inches only: 186"  186 in  6 1/2"
  m = new RegExp(`^(${NUM})(${FRACTION})\\s*(?:"|in|inch|inches)$`, 'i').exec(s);
  if (m) {
    const metres = fractionInches(m[1]!, m[2]) * IN;
    return metres > 0 ? metres : null;
  }

  // Number with a unit word.
  m = new RegExp(`^(${NUM})\\s*(mm|cm|m|ft|feet|foot)$`, 'i').exec(s);
  if (m) {
    const v = num(m[1]!);
    const unit = m[2]!.toLowerCase();
    const factor = unit === 'mm' ? 0.001 : unit === 'cm' ? 0.01 : unit === 'm' ? 1 : FT;
    return v * factor > 0 ? v * factor : null;
  }

  // Bare number in the field's own unit.
  m = new RegExp(`^(${NUM})$`).exec(s);
  if (m) {
    const v = num(m[1]!) * UNIT_TO_METERS[fallbackUnit];
    return v > 0 ? v : null;
  }
  return null;
}
