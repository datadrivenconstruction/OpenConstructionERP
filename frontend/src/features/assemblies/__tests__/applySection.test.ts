import { beforeEach, describe, expect, it } from 'vitest';
import { defaultSectionId, rememberSection, sectionOptions } from '../applySection';

const rows = [
  { id: 's2', ordinal: '02', description: 'Roof', unit: 'section', quantity: 0, unit_rate: 0, sort_order: 5 },
  { id: 's1', ordinal: '01', description: 'Walls', unit: '', quantity: '0', unit_rate: '0', sort_order: 0 },
  { id: 's11', ordinal: '01.1', description: 'Inner', unit: 'section', quantity: 0, unit_rate: 0, parent_id: 's1', sort_order: 1 },
  { id: 'p1', ordinal: '10', description: 'Concrete', unit: 'm3', quantity: 2, unit_rate: 5, parent_id: 's1', sort_order: 2 },
];

describe('sectionOptions', () => {
  it('keeps only section headers in grid order and indents nested ones', () => {
    const o = sectionOptions(rows);
    expect(o.map((x) => x.id)).toEqual(['s1', 's11', 's2']);
    expect(o[1]!.label.startsWith('\u00A0')).toBe(true);
  });
});

describe('defaultSectionId', () => {
  beforeEach(() => localStorage.clear());

  it('is empty (end of BOQ) when nothing was used', () => {
    expect(defaultSectionId('b1', sectionOptions(rows))).toBe('');
  });

  it('returns the section last used for that BOQ only', () => {
    rememberSection('b1', 's2');
    expect(defaultSectionId('b1', sectionOptions(rows))).toBe('s2');
    expect(defaultSectionId('b2', sectionOptions(rows))).toBe('');
  });

  it('ignores a remembered section that no longer exists', () => {
    rememberSection('b1', 'gone');
    expect(defaultSectionId('b1', sectionOptions(rows))).toBe('');
  });

  it('clears the memory when the end of the BOQ is chosen', () => {
    rememberSection('b1', 's2');
    rememberSection('b1', '');
    expect(defaultSectionId('b1', sectionOptions(rows))).toBe('');
  });
});
