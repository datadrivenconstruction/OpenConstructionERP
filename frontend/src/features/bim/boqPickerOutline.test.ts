import { describe, it, expect } from 'vitest';
import type { Position } from '../boq/api';
import { buildBoqOutline, filterBoqOutline, hasPickable } from './boqPickerOutline';

const pos = (id: string, ordinal: string, description: string, unit: string, parent_id: string | null = null) =>
  ({ id, ordinal, description, unit, parent_id, quantity: 1 }) as unknown as Position;

const flat = [
  pos('c1', '01', 'Structure', ''),
  pos('a', '01.010', 'Concrete C25/30', 'm3'),
  pos('b', '01.020', 'Formwork', 'm2'),
  pos('c2', '02', 'Finishes', '-'),
  pos('c', '02.010', 'Concrete floor', 'm2'),
];

const tree = [
  pos('c1', '01', 'Structure', '', null),
  pos('s1', '01.1', 'Slabs', 'pcs', 'c1'), // has children -> header despite unit
  pos('a', '01.1.1', 'Concrete C25/30', 'm3', 's1'),
  pos('b', '01.2', 'Formwork', 'm2', 'c1'),
  pos('c2', '02', 'Finishes', '', null),
  pos('c', '02.1', 'Concrete floor', 'm2', 'c2'),
];

describe('buildBoqOutline', () => {
  it('flat import: a position belongs to the last header above it', () => {
    const rows = buildBoqOutline(flat);
    expect(rows.map((r) => [r.position.id, r.kind, r.depth])).toEqual([
      ['c1', 'header', 0],
      ['a', 'position', 1],
      ['b', 'position', 1],
      ['c2', 'header', 0],
      ['c', 'position', 1],
    ]);
    expect(rows[1]!.ancestors).toEqual(['c1']);
  });

  it('tree: nests chapters and sub-chapters in reading order', () => {
    const rows = buildBoqOutline(tree);
    expect(rows.map((r) => [r.position.id, r.kind, r.depth])).toEqual([
      ['c1', 'header', 0],
      ['s1', 'header', 1],
      ['a', 'position', 2],
      ['b', 'position', 1],
      ['c2', 'header', 0],
      ['c', 'position', 1],
    ]);
    expect(rows[2]!.ancestors).toEqual(['c1', 's1']);
  });

  it('a position before any header is not indented', () => {
    const rows = buildBoqOutline([pos('x', '1', 'Loose', 'm')]);
    expect(rows[0]).toMatchObject({ kind: 'position', depth: 0, ancestors: [] });
  });

  it('survives a parent cycle', () => {
    const rows = buildBoqOutline([pos('a', '1', 'A', 'm', 'b'), pos('b', '2', 'B', 'm', 'a')]);
    expect(rows.length).toBeLessThanOrEqual(2);
  });
});

describe('filterBoqOutline', () => {
  it('returns everything for an empty query', () => {
    const rows = buildBoqOutline(tree);
    expect(filterBoqOutline(rows, '  ')).toBe(rows);
  });

  it('a matching position keeps its chapters above it', () => {
    const rows = filterBoqOutline(buildBoqOutline(tree), 'c25');
    expect(rows.map((r) => r.position.id)).toEqual(['c1', 's1', 'a']);
  });

  it('a matching chapter brings its positions along', () => {
    const rows = filterBoqOutline(buildBoqOutline(flat), 'finishes');
    expect(rows.map((r) => r.position.id)).toEqual(['c2', 'c']);
  });

  it('repeated descriptions stay under their own chapter', () => {
    const rows = filterBoqOutline(buildBoqOutline(flat), 'concrete');
    expect(rows.map((r) => r.position.id)).toEqual(['c1', 'a', 'c2', 'c']);
  });

  it('hasPickable is false when only headers remain', () => {
    expect(hasPickable(filterBoqOutline(buildBoqOutline(flat), 'zzz'))).toBe(false);
    expect(hasPickable(buildBoqOutline(flat))).toBe(true);
  });
});
