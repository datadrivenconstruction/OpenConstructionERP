import { describe, expect, it } from 'vitest';
import { nextPositionOrdinal } from '../nextOrdinal';

const rows = [
  { id: 's5', ordinal: '05', parent_id: null },
  { id: 's52', ordinal: '05.02', parent_id: 's5' },
  { id: 'a', ordinal: '05.02.10', parent_id: 's52' },
  { id: 'b', ordinal: '05.02.20', parent_id: 's52' },
  { id: 's6', ordinal: '06', parent_id: null },
];

describe('nextPositionOrdinal', () => {
  it('continues a nested section', () => {
    expect(nextPositionOrdinal(rows, 's52')).toBe('05.02.30');
    expect(nextPositionOrdinal(rows, 's5')).toBe('05.12');
  });

  it('starts an empty section at .10', () => {
    expect(nextPositionOrdinal(rows, 's6')).toBe('06.10');
  });

  it('uses the four-digit scheme without a section', () => {
    expect(nextPositionOrdinal(rows, '')).toBe('0010');
    expect(nextPositionOrdinal([...rows, { id: 'x', ordinal: '0010' }], '')).toBe('0020');
  });

  it('never repeats a number used elsewhere in the bill', () => {
    expect(nextPositionOrdinal([...rows, { id: 'x', ordinal: '06.10', parent_id: 's5' }], 's6')).toBe('06.10.1');
  });
});
