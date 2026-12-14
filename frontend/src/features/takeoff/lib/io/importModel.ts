// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Types and pure helpers behind the import wizard. No React, no network: the
 * wizard component only wires these to state, so every decision here is
 * unit-testable.
 */

export const ROLES = [
  'condition',
  'quantity',
  'length',
  'area',
  'volume',
  'count',
  'perimeter',
  'depth',
  'unit',
  'type',
  'label',
  'page',
  'document',
  'floor',
  'room',
  'deduction',
  'ignore',
] as const;
export type Role = (typeof ROLES)[number];

export type DecimalStyle = 'auto' | 'dot' | 'comma';

export interface ImportMapping {
  sheet: string | null;
  header_row: number;
  /** Column index (as a string key, JSON object) to role. */
  columns: Record<string, string>;
  decimal_style: DecimalStyle;
  default_units: Record<string, string>;
  skip_totals: boolean;
  fill_down: boolean;
  negative_as_deduction: boolean;
  default_page: number;
}

export interface PreviewColumn {
  index: number;
  header: string;
  role: string;
  confidence: number;
  samples: string[];
  unit_hint: string | null;
}

export interface PreviewIssue {
  code: string;
  detail: string;
}

export interface PreviewRow {
  row_no: number;
  status: 'ok' | 'warning' | 'skipped' | 'error';
  issues: PreviewIssue[];
  dimension: string | null;
  type: string | null;
  value: string | null;
  unit: string | null;
  source_text: string;
  source_unit: string | null;
  unit_assumed: boolean;
  condition: string;
  label: string;
  page: number | null;
  floor: string;
  room: string;
  is_deduction: boolean;
}

export interface BoqSuggestion {
  position_id: string;
  boq_id: string;
  ordinal: string;
  description: string;
  unit: string | null;
  score: number;
}

export interface PreviewCondition {
  name: string;
  rows: number;
  dimension: string;
  totals: Record<string, string>;
  group_match: string | null;
  boq_suggestions: BoqSuggestion[];
}

export interface ImportPreview {
  file: { name: string; size: number; sha256: string };
  sheets: { name: string; rows: number; hidden: boolean }[];
  sheet: string;
  mapping: ImportMapping;
  mapping_suggested: boolean;
  columns: PreviewColumn[];
  header_preview: string[][];
  decimal: { column: number; style: string; certain: boolean }[];
  stats: {
    rows: number;
    importable: number;
    skipped: number;
    error: number;
    warning?: number;
    [k: string]: unknown;
  };
  rows: PreviewRow[];
  rows_truncated: boolean;
  conditions: PreviewCondition[];
  existing_groups: { name: string; color: string | null }[];
  duplicate_of: { batch_id: string; created_at: string; rows: number } | null;
  over_limit: boolean;
  digest: string;
}

/** What the user decided for one condition name in the file. */
export interface ConditionChoice {
  group: string | null;
  color: string | null;
  boq_position_id: string | null;
}

/** Roles a column of numbers can carry; at most one column per role is meaningful. */
export const QUANTITY_ROLES: readonly string[] = ['quantity', 'length', 'area', 'volume', 'count'];

/** Roles that may legitimately repeat across columns (e.g. several "length" columns are ambiguous, these are not). */
const SINGLE_ROLES = new Set(['condition', 'unit', 'type', 'page', 'document', 'floor', 'room', 'label', 'deduction']);

/** Role to a short i18n key suffix and an English fallback. */
export const ROLE_LABELS: Record<string, string> = {
  condition: 'Condition',
  quantity: 'Quantity',
  length: 'Length',
  area: 'Area',
  volume: 'Volume',
  count: 'Count',
  perimeter: 'Perimeter',
  depth: 'Depth',
  unit: 'Unit',
  type: 'Type',
  label: 'Label',
  page: 'Sheet / page',
  document: 'Drawing',
  floor: 'Floor',
  room: 'Room',
  deduction: 'Deduction flag',
  ignore: 'Ignore',
};

/** Problems with a mapping that stop an import before the server is asked. */
export function mappingProblems(mapping: ImportMapping): string[] {
  const roles = Object.values(mapping.columns).filter((r) => r !== 'ignore');
  const problems: string[] = [];
  if (!roles.some((r) => QUANTITY_ROLES.includes(r))) problems.push('no_quantity_column');
  if (!roles.includes('condition') && !roles.includes('label')) problems.push('no_condition_column');
  for (const role of SINGLE_ROLES) {
    if (roles.filter((r) => r === role).length > 1) problems.push(`duplicate_${role}`);
  }
  return problems;
}

/** Returns a new mapping with column `index` assigned `role`; `ignore` removes it. */
export function withColumnRole(mapping: ImportMapping, index: number, role: string): ImportMapping {
  const columns = { ...mapping.columns };
  if (role === 'ignore') delete columns[String(index)];
  else columns[String(index)] = role;
  return { ...mapping, columns };
}

/** Initial per-condition decisions from the server's suggestions: group = matched or the name itself. */
export function initialChoices(
  conditions: PreviewCondition[],
  palette: readonly string[],
): Record<string, ConditionChoice> {
  const out: Record<string, ConditionChoice> = {};
  conditions.forEach((c, i) => {
    out[c.name] = {
      group: c.group_match ?? (c.name || null),
      color: palette[i % palette.length] ?? null,
      // A BOQ link is only prefilled when the match is strong; weak guesses stay a suggestion.
      boq_position_id: c.boq_suggestions[0] && c.boq_suggestions[0].score >= 0.6 ? c.boq_suggestions[0].position_id : null,
    };
  });
  return out;
}

export const CONDITION_PALETTE = [
  '#2563eb', '#16a34a', '#ea580c', '#9333ea', '#0891b2', '#db2777', '#ca8a04', '#4f46e5', '#059669', '#dc2626',
] as const;

export function issueSeverity(code: string): 'info' | 'warning' | 'error' {
  switch (code) {
    case 'no_quantity':
    case 'no_condition':
    case 'zero_quantity':
      return 'error';
    case 'unit_assumed':
    case 'total_row':
    case 'deduction_ignored':
      return 'info';
    default:
      return 'warning';
  }
}

export const ISSUE_TEXT: Record<string, string> = {
  bad_page: 'The sheet number is not a whole number, so the default sheet was used.',
  count_fraction: 'A count with a fraction was rounded.',
  deduction_ignored: 'Marked as a deduction but no negative sign was found.',
  negative_value: 'Negative quantity.',
  no_condition: 'No condition or label on this row.',
  no_quantity: 'No readable quantity.',
  total_row: 'Looks like a total row, skipped.',
  type_unit_mismatch: 'The unit does not match the measurement type.',
  unit_assumed: 'No unit in the file, the default for this kind of quantity was assumed.',
  unit_dim_mismatch: 'The unit is of a different kind than the column.',
  unit_missing: 'No unit.',
  zero_quantity: 'Zero quantity.',
};

export function formatBytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(n < 10240 ? 1 : 0)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
}

/** Files the importer reads, matched on extension: the browser's MIME for CSV is unreliable. */
export function isSupportedImportFile(name: string): boolean {
  return /\.(csv|tsv|txt|xlsx|xlsm)$/i.test(name);
}

/** `1234.5` and `m2` to a short human line, `12.4 m²`. */
export function formatQuantity(value: string | number | null | undefined, unit: string | null | undefined): string {
  if (value === null || value === undefined || value === '') return '';
  const n = typeof value === 'number' ? value : Number(value);
  const text = Number.isFinite(n)
    ? new Intl.NumberFormat(undefined, { maximumFractionDigits: 3 }).format(n)
    : String(value);
  return unit ? `${text} ${prettyUnit(unit)}` : text;
}

export function prettyUnit(unit: string): string {
  return unit.replace('m2', 'm²').replace('m3', 'm³').replace('pcs', 'pcs');
}

/** Counts of rows by status in the preview sample, used for the review header. */
export function statusCounts(rows: PreviewRow[]): Record<PreviewRow['status'], number> {
  const out = { ok: 0, warning: 0, skipped: 0, error: 0 };
  for (const r of rows) out[r.status] += 1;
  return out;
}

/** The unit the server stores a dimension in (metric canonical). */
export function defaultUnitOf(dim: string): string {
  return ({ length: 'm', area: 'm2', volume: 'm3', count: 'pcs' } as Record<string, string>)[dim] ?? '';
}
