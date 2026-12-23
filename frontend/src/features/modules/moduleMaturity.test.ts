import { describe, expect, it } from 'vitest';
import { declaredMaturity, filterByMaturity, tallyMaturity } from './moduleMaturity';

const mods = [
  { name: 'a', maturity: 'stable' },
  { name: 'b', maturity: 'beta' },
  { name: 'c', maturity: 'experimental' },
  { name: 'd' },
];

describe('module maturity', () => {
  it('reads a missing or unknown value as undeclared', () => {
    expect(declaredMaturity({})).toBeNull();
    expect(declaredMaturity({ maturity: 'gold' })).toBeNull();
    expect(declaredMaturity({ maturity: 'beta' })).toBe('beta');
  });
  it('hides nothing by default and narrows only on request', () => {
    expect(filterByMaturity(mods, 'all')).toHaveLength(4);
    expect(filterByMaturity(mods, 'experimental').map((m) => m.name)).toEqual(['c']);
    expect(filterByMaturity(mods, 'stable').map((m) => m.name)).toEqual(['a']);
  });
  it('counts every level', () => {
    expect(tallyMaturity(mods)).toEqual({ all: 4, stable: 1, beta: 1, experimental: 1 });
  });
});
