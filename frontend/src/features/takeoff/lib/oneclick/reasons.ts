// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** i18n keys + English defaults for detector reason and failure codes. */

import type { FailReason, ReasonCode } from './types';

export const REASON_TEXT: Record<ReasonCode, string> = {
  walls_mode: 'Boundary follows the wall network',
  all_lines_mode: 'No wall network found, boundary follows all linework',
  closed_door: '{{count}} door opening(s) closed',
  closed_gap: '{{count}} gap(s) bridged ({{lengthM}} m in total)',
  bridged_share: '{{share}}% of the boundary is inferred, not drawn',
  column_subtracted: '{{count}} column(s) subtracted',
  island_ignored: '{{count}} small object(s) ignored',
  curved_wall: 'Includes a curved wall',
  hatch_ignored: '{{count}} hatch pattern(s) ignored',
  modes_agree: 'Two independent passes agree',
  modes_differ: 'Two independent passes differ by {{share}}%',
  small_room: 'Very small room',
  scale_estimated: 'Scale estimated from wall thickness, calibrate for exact units',
  clicked_wall: 'The click is on a wall',
  ignored_small_enclosure: 'A small enclosed shape at the click was skipped',
};

export const FAIL_TEXT: Record<FailReason, string> = {
  not_enclosed: 'Not enclosed: close the highlighted opening or draw it manually',
  outside_sheet_frame: 'This is outside the drawing, inside the sheet frame',
  too_small: 'Too small to be a room',
  no_linework: 'No vector linework here (scanned sheet?)',
  is_wall: 'This is a wall',
};

/** Params rendered for display: ratios become whole percentages, metres one decimal. */
export function reasonParams(p: Record<string, number> | undefined): Record<string, string | number> {
  const out: Record<string, string | number> = {};
  for (const [k, v] of Object.entries(p ?? {})) {
    if (k === 'share') out[k] = Math.round(v * 100);
    else if (k === 'ratio') out.share = Math.round((1 - v) * 100);
    else if (k === 'lengthM') out[k] = v.toFixed(1);
    else out[k] = v;
  }
  return out;
}
