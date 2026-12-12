import { describe, it, expect } from 'vitest';
import { accommodationsToCsv, toCsvCell } from './accommodationExport';
import type { Accommodation } from './api';

const row = (over: Partial<Accommodation>): Accommodation => ({
  id: '1', project_id: 'p', name: 'Camp A', kind: 'worker_camp', address: null, geo_lat: null,
  geo_lon: null, bim_model_id: null, property_dev_block_id: null, capacity_total: 40, notes: null,
  created_by: null, created_at: '2026-01-01', updated_at: '2026-01-01', metadata: {}, ...over,
});

describe('accommodationsToCsv', () => {
  it('emits a header and one line per property', () => {
    const lines = accommodationsToCsv([row({}), row({ name: 'B' })]).split('\r\n');
    expect(lines).toHaveLength(3);
    expect(lines[0]!.startsWith('name,kind,address,capacity_total')).toBe(true);
    expect(lines[1]!.startsWith('Camp A,worker_camp,,40')).toBe(true);
  });
  it('quotes separators and defuses formulas', () => {
    expect(toCsvCell('a,"b"')).toBe('"a,""b"""');
    expect(toCsvCell('=1+1')).toBe(`'=1+1`);
  });
});
