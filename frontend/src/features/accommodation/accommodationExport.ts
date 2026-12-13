import type { Accommodation } from './api';

export function toCsvCell(value: unknown): string {
  if (value == null) return '';
  let s = String(value);
  // A name or address starting with = + - @ would run as a formula in a spreadsheet.
  if (/^[=+\-@\t\r]/.test(s)) s = `'${s}`;
  return /[",\n\r;]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
}

const COLUMNS: (keyof Accommodation)[] = [
  'name',
  'kind',
  'address',
  'capacity_total',
  'geo_lat',
  'geo_lon',
  'property_dev_block_id',
  'project_id',
  'notes',
  'created_at',
];

/** CSV of the accommodation register: header row plus one row per property. */
export function accommodationsToCsv(rows: Accommodation[]): string {
  const lines = [COLUMNS.join(',')];
  for (const r of rows) lines.push(COLUMNS.map((c) => toCsvCell(r[c])).join(','));
  return lines.join('\r\n');
}
