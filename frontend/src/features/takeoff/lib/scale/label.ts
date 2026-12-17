// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** Display label for a suggested scale: imperial sheets use the notation the applied scale shows. */
import { formatScaleRatio, presetScale } from '../../../../modules/pdf-takeoff/data/scale-helpers';
import type { ScaleChoice } from './decide';

// 1/4"=1'-0", 1"=20', 3/32 in = 1 ft
const IMPERIAL_NOTE = /\d\s*(?:"|''|in\b|inch)\s*=\s*\d+(?:\s*['-]|\s*(?:ft|feet)\b)/i;

export function isImperialChoice(c: Pick<ScaleChoice, 'evidence'>, system: 'metric' | 'imperial' = 'metric'): boolean {
  return system === 'imperial' || c.evidence.some((e) => IMPERIAL_NOTE.test(e));
}

export interface ScaleChoiceLabel {
  primary: string;
  /** "1:48" shown small next to imperial notation; null for metric. */
  ratio: string | null;
}

export function scaleChoiceLabel(c: ScaleChoice, system: 'metric' | 'imperial' = 'metric'): ScaleChoiceLabel {
  if (!isImperialChoice(c, system)) return { primary: c.label, ratio: null };
  const primary = formatScaleRatio(presetScale(c.ratio), 'imperial');
  return primary === '\u2014' ? { primary: c.label, ratio: null } : { primary, ratio: c.label };
}
