import { describe, expect, it } from 'vitest';
import type { DiffResult, TableColumn } from './api';
import { BOQ_FIELDS, diffIsEmpty, guessMapping, isTableSource } from './mapping';

const col = (header: string, kind: TableColumn['kind'] = 'text'): TableColumn => ({ key: header, header, kind });

describe('isTableSource', () => {
  it('accepts pdf, xlsx and csv, rejects images', () => {
    expect(isTableSource('a.PDF', null)).toBe(true);
    expect(isTableSource('blob', 'application/pdf')).toBe(true);
    expect(isTableSource('sched.xlsx', 'application/octet-stream')).toBe(true);
    expect(isTableSource('list.csv', 'text/csv')).toBe(true);
    expect(isTableSource('photo.jpg', 'image/jpeg')).toBe(false);
  });
});

describe('guessMapping', () => {
  it('maps headers by name and the unit column by kind', () => {
    const cols = [col('Pos.'), col('Description'), col('ME', 'unit'), col('Menge', 'number'), col('EP', 'number')];
    expect(guessMapping(cols, BOQ_FIELDS)).toEqual({
      ordinal: 'Pos.',
      description: 'Description',
      unit: 'ME',
      quantity: 'Menge',
      unit_rate: 'EP',
    });
  });

  it('falls back to the first free number column for quantity', () => {
    const cols = [col('Item'), col('Width', 'number'), col('Height', 'number')];
    const map = guessMapping(cols, BOQ_FIELDS);
    expect(map.ordinal).toBe('Item');
    expect(map.quantity).toBe('Width');
    expect(map.unit).toBeUndefined();
  });
});

describe('diffIsEmpty', () => {
  const base: DiffResult = {
    set_id: 's',
    base_version: 1,
    tables: [],
    totals: { rows_added: 0, rows_removed: 0, rows_changed: 0 },
    empty: false,
    validation: {},
  };
  it('is empty when every total is zero', () => {
    expect(diffIsEmpty(base)).toBe(true);
    expect(diffIsEmpty({ ...base, totals: { rows_changed: 1 } })).toBe(false);
    expect(diffIsEmpty(null)).toBe(true);
  });
});
