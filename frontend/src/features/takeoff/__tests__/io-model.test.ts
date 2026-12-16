import { describe, expect, it } from 'vitest';
import {
  CONDITION_PALETTE,
  formatBytes,
  formatQuantity,
  initialChoices,
  isSupportedImportFile,
  mappingProblems,
  statusCounts,
  withColumnRole,
  type ImportMapping,
  type PreviewCondition,
} from '../lib/io/importModel';
import { buildExportBody, formatCaveats, type ExportOptions } from '../lib/io/exportModel';
import type { Preflight } from '../lib/io/ioApi';

const mapping = (columns: Record<string, string>): ImportMapping => ({
  sheet: null,
  header_row: 1,
  columns,
  decimal_style: 'auto',
  default_units: { length: 'm', area: 'm2', volume: 'm3', count: 'pcs' },
  skip_totals: true,
  fill_down: true,
  negative_as_deduction: false,
  default_page: 1,
});

describe('mappingProblems', () => {
  it('accepts a condition plus a quantity column', () => {
    expect(mappingProblems(mapping({ '0': 'condition', '1': 'area' }))).toEqual([]);
  });
  it('asks for a quantity and a condition', () => {
    expect(mappingProblems(mapping({}))).toEqual(['no_quantity_column', 'no_condition_column']);
    expect(mappingProblems(mapping({ '0': 'label', '1': 'quantity' }))).toEqual([]);
  });
  it('flags two columns with a single-use role', () => {
    expect(mappingProblems(mapping({ '0': 'condition', '1': 'condition', '2': 'length' }))).toEqual(['duplicate_condition']);
  });
  it('ignores columns set to ignore', () => {
    expect(mappingProblems(mapping({ '0': 'condition', '1': 'ignore', '2': 'count' }))).toEqual([]);
  });
});

describe('withColumnRole', () => {
  it('sets and clears without mutating the input', () => {
    const m = mapping({ '0': 'condition' });
    const set = withColumnRole(m, 1, 'area');
    expect(set.columns).toEqual({ '0': 'condition', '1': 'area' });
    expect(m.columns).toEqual({ '0': 'condition' });
    expect(withColumnRole(set, 0, 'ignore').columns).toEqual({ '1': 'area' });
  });
});

describe('initialChoices', () => {
  const cond = (name: string, score?: number, match: string | null = null): PreviewCondition => ({
    name,
    rows: 1,
    dimension: 'area',
    totals: {},
    group_match: match,
    boq_suggestions: score === undefined ? [] : [{ position_id: `p-${name}`, boq_id: 'b', ordinal: '1', description: '', unit: 'm2', score }],
  });
  it('links only strong BOQ matches and reuses an existing group', () => {
    const c = initialChoices([cond('Slab', 0.8, 'Slabs'), cond('Wall', 0.4), cond('Door')], CONDITION_PALETTE);
    expect(c['Slab']).toMatchObject({ group: 'Slabs', boq_position_id: 'p-Slab' });
    expect(c['Wall']).toMatchObject({ group: 'Wall', boq_position_id: null });
    expect(c['Door']!.boq_position_id).toBeNull();
  });
  it('cycles the palette past its length', () => {
    const many = Array.from({ length: CONDITION_PALETTE.length + 2 }, (_, i) => cond(`c${i}`));
    const c = initialChoices(many, CONDITION_PALETTE);
    expect(c[`c${CONDITION_PALETTE.length}`]!.color).toBe(CONDITION_PALETTE[0]);
  });
});

describe('small formatters', () => {
  it('accepts by extension only', () => {
    expect(isSupportedImportFile('Report.XLSX')).toBe(true);
    expect(isSupportedImportFile('a.tsv')).toBe(true);
    expect(isSupportedImportFile('a.xls')).toBe(false);
    expect(isSupportedImportFile('a.pdf')).toBe(false);
  });
  it('formats sizes and quantities', () => {
    expect(formatBytes(512)).toBe('512 B');
    expect(formatBytes(2048)).toBe('2.0 KB');
    expect(formatQuantity('12.5', 'm2')).toContain('m²');
    expect(formatQuantity(null, 'm')).toBe('');
  });
  it('counts statuses', () => {
    const rows = [{ status: 'ok' }, { status: 'ok' }, { status: 'error' }] as never;
    expect(statusCounts(rows)).toEqual({ ok: 2, warning: 0, skipped: 0, error: 1 });
  });
});

const opts: ExportOptions = {
  dxfUnit: 'ft', dxfUncalibrated: 'paper', hatch: false, labels: true, frames: false, legend: true, summaryPage: false, onlyMarkedPages: true,
};
const pre = (over: Partial<Preflight> = {}): Preflight => ({
  total: 10, drawable: 6, measured_outside: 4, uncalibrated: 2, annotations: 0, deductions: 0, groups: [], documents: [], ...over,
});

describe('buildExportBody', () => {
  it('maps dxf options to the wire names', () => {
    expect(buildExportBody('dxf', 'p', new Set(['d1']), null, opts)).toEqual({
      project_id: 'p', document_ids: ['d1'], groups: null, unit: 'ft', uncalibrated: 'paper', hatch: false, labels: true, sheet_frames: false,
    });
  });
  it('maps pdf options and leaves xlsx as bare scope', () => {
    expect(buildExportBody('pdf', 'p', null, new Set(['A']), opts)).toMatchObject({ groups: ['A'], summary_page: false, only_marked_pages: true });
    expect(buildExportBody('xlsx', 'p', null, null, opts)).toEqual({ project_id: 'p', document_ids: null, groups: null });
  });
});

describe('formatCaveats', () => {
  it('xlsx carries everything', () => {
    expect(formatCaveats('xlsx', pre(), false)).toEqual([]);
  });
  it('dxf warns about rows without geometry and uncalibrated sheets', () => {
    expect(formatCaveats('dxf', pre(), false)).toEqual([
      { code: 'no_geometry', count: 4 },
      { code: 'uncalibrated', count: 2 },
    ]);
  });
  it('pdf also names drawings whose source file is gone', () => {
    const p = pre({ total: 5, drawable: 5, uncalibrated: 0, documents: [{ id: 'a', name: 'A', rows: 3, pages: [1], pdf: false }, { id: 'b', name: 'B', rows: 2, pages: [1], pdf: true }] });
    expect(formatCaveats('pdf', p, false)).toEqual([{ code: 'no_source_pdf', count: 1 }]);
  });
});
