// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import type { AssignmentEffort } from './api';

type Hours = number | string | null | undefined;

/** Hours in whole hundredths, the precision they are stored with; null when blank or not a number. */
function hundredths(value: Hours): number | null {
  if (value === null || value === undefined || String(value).trim() === '') return null;
  const n = Number(value);
  return Number.isFinite(n) ? Math.round(n * 100) : null;
}

/**
 * Preview of the server's effort summary while the form is edited. Blank
 * remaining hours give no forecast; only completed work counts them as 0.
 */
export function previewEffort(input: {
  status: string;
  planned: Hours;
  actual: Hours;
  remaining: Hours;
}): AssignmentEffort {
  const planned = hundredths(input.planned);
  const actual = hundredths(input.actual) ?? 0;
  const entered = hundredths(input.remaining);
  const remaining = entered === null && input.status === 'completed' ? 0 : entered;
  const forecast = remaining === null ? null : actual + remaining;
  const difference = forecast === null || planned === null ? null : forecast - planned;
  const warnings: string[] = [];
  if (input.status === 'in_progress' && planned !== null && entered === null) warnings.push('effort_remaining_missing');
  if (input.status !== 'cancelled' && planned !== null && (forecast ?? actual) > planned) warnings.push('effort_over_plan');
  if (input.status === 'completed' && entered !== null && entered > 0) warnings.push('effort_left_on_completed');
  return {
    actual_h: actual / 100,
    remaining_h: remaining === null ? null : remaining / 100,
    forecast_h: forecast === null ? null : forecast / 100,
    difference_h: difference === null ? null : difference / 100,
    difference_pct: difference === null || !planned ? null : Math.round((difference / planned) * 1000) / 10,
    warnings,
  };
}
