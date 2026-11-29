// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { describe, it, expect } from 'vitest';
import {
  buildInheritLinkPayload,
  findBimAncestor,
  formulaVariables,
  linkWarning,
  parseImposedValue,
  previewWithOverrides,
  variableCoverage,
  warningsByPosition,
} from './ouvrage';
import type { QuantityLink } from '../../api';

// Issue #592 worked example: section 02 linked to three columns.
const COLUMNS = [
  { id: 'C1', label: 'C1', quantities: { volume_m3: 0.45, perimeter_m: 1.8 } },
  { id: 'C2', label: 'C2', quantities: { volume_m3: 0.45, perimeter_m: 1.8 }, properties: { height: 3 } },
  { id: 'C3', label: 'C3', quantities: { volume_m3: 0.6, perimeter_m: 2.0 }, properties: { Height: 3.5 } },
];

const POSITIONS = [
  { id: 'S', parent_id: null, cad_element_ids: ['e1', 'e2', 'e3'] },
  { id: 'SUB', parent_id: 'S', cad_element_ids: [] },
  { id: 'L1', parent_id: 'SUB' },
  { id: 'L2', parent_id: 'SUB' },
  { id: 'X', parent_id: null },
];

const link = (position_id: string, health: QuantityLink['health'], element_source: 'own' | 'inherit' = 'inherit') =>
  ({ position_id, health, element_source }) as unknown as QuantityLink;

describe('findBimAncestor', () => {
  it('skips a plain sub-section and finds the linked section', () => {
    expect(findBimAncestor(POSITIONS, 'L1')?.id).toBe('S');
  });
  it('returns null when nothing above is linked', () => {
    expect(findBimAncestor(POSITIONS, 'X')).toBeNull();
    expect(findBimAncestor(POSITIONS, 'S')).toBeNull();
  });
});

describe('formulaVariables', () => {
  it('lists variables once, without function names or exponents', () => {
    expect(formulaVariables('round(perimeter_m * height, 2) + 1e3 * height')).toEqual(['perimeter_m', 'height']);
  });
});

describe('previewWithOverrides', () => {
  it('leaves an element without the variable out, never as 0', () => {
    const p = previewWithOverrides('perimeter_m * height', 'sum', COLUMNS, {});
    expect(p.total).toBeCloseTo(12.4, 6);
    expect(p.skipped.map((s) => [s.id, s.missing])).toEqual([['C1', ['height']]]);
  });
  it('lets an imposed value win on every element, even over a differently spelled key', () => {
    const p = previewWithOverrides('perimeter_m * height', 'sum', COLUMNS, { height: '3' });
    expect(p.total).toBeCloseTo(16.8, 6);
    expect(p.skipped).toEqual([]);
  });
  it('prices rebar from an imposed ratio', () => {
    expect(previewWithOverrides('volume_m3 * ratio_ha', 'sum', COLUMNS, { ratio_ha: '120' }).total).toBeCloseTo(180, 6);
  });
});

describe('variableCoverage', () => {
  it('counts what the model answers and shows the imposed value', () => {
    expect(variableCoverage('perimeter_m * height', COLUMNS, { height: '3' })).toEqual([
      { name: 'perimeter_m', fromModel: 3, total: 3, imposed: null },
      { name: 'height', fromModel: 2, total: 3, imposed: '3' },
    ]);
  });
});

describe('parseImposedValue', () => {
  it('accepts a decimal comma and rejects text', () => {
    expect(parseImposedValue('2,5')).toBe('2.5');
    expect(parseImposedValue(' 120 ')).toBe('120');
    expect(parseImposedValue('abc')).toBeNull();
    expect(parseImposedValue('')).toBeNull();
  });
});

describe('warnings', () => {
  const missing = { kept: 2, left_out: 1, missing_variables: ['height'], ancestor_position_id: 'S', ancestor_has_elements: true, checked_at: null };
  const lost = { kept: 0, left_out: 0, missing_variables: [], ancestor_position_id: null, ancestor_has_elements: false, checked_at: null };
  const clean = { ...missing, left_out: 0, missing_variables: [] };

  it('names the left-out count and the missing variables', () => {
    expect(linkWarning(link('L1', missing))).toEqual({ kind: 'missing', leftOut: 1, total: 3, variables: ['height'] });
    expect(linkWarning(link('L1', lost))).toEqual({ kind: 'lost' });
    expect(linkWarning(link('L1', clean))).toBeNull();
    expect(linkWarning(link('L1', null))).toBeNull();
  });

  it('rolls a line warning up to every section above it', () => {
    const { lines, sections } = warningsByPosition(POSITIONS, [link('L1', missing), link('L2', clean)]);
    expect([...lines.keys()]).toEqual(['L1']);
    expect(sections.get('SUB')).toBe(1);
    expect(sections.get('S')).toBe(1);
    expect(sections.has('X')).toBe(false);
  });
});

describe('buildInheritLinkPayload', () => {
  it('sends no model or elements, and replace_own only when asked', () => {
    expect(buildInheritLinkPayload(' volume_m3 ', 'sum', {}, false)).toEqual({
      element_source: 'inherit',
      projection_mode: 'formula',
      formula: 'volume_m3',
      aggregation: 'sum',
      target_field: 'quantity',
      variable_overrides: {},
    });
    expect(buildInheritLinkPayload('volume_m3', 'sum', { h: '3' }, true).replace_own).toBe(true);
  });
});
