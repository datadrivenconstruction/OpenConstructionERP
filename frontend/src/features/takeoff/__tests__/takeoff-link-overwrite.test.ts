import { describe, expect, it } from 'vitest';
import { linkOverwriteChanges, linkQuantityFactor } from '../lib/takeoff-link-overwrite';

describe('linkOverwriteChanges', () => {
  it('lists quantity old -> new when an existing quantity is replaced', () => {
    expect(linkOverwriteChanges({ quantity: 120, unit: 'm2' }, { quantity: 586, unit: 'sq ft' })).toEqual([
      { field: 'quantity', from: '120 m2', to: '586 sq ft' },
      { field: 'unit', from: 'm2', to: 'sq ft' },
    ]);
  });

  it('needs no confirmation for an empty position', () => {
    expect(linkOverwriteChanges({ quantity: 0, unit: '' }, { quantity: 5, unit: 'm2' })).toEqual([]);
    expect(linkOverwriteChanges({ quantity: null }, { quantity: 5 })).toEqual([]);
    expect(linkOverwriteChanges({ quantity: '' }, { quantity: 5 })).toEqual([]);
  });

  it('needs no confirmation when values are equal', () => {
    expect(linkOverwriteChanges({ quantity: '12.50', unit: 'M2' }, { quantity: 12.5, unit: 'm2' })).toEqual([]);
  });

  it('keeps the position unit in the preview when the link writes none', () => {
    expect(linkOverwriteChanges({ quantity: 3, unit: 'm' }, { quantity: 4 })).toEqual([
      { field: 'quantity', from: '3 m', to: '4 m' },
    ]);
  });

  it('reports a changed unit rate', () => {
    expect(linkOverwriteChanges({ quantity: 1, unitRate: 10 }, { quantity: 1, unitRate: 12 })).toEqual([
      { field: 'unit_rate', from: '10', to: '12' },
    ]);
  });
});

describe('link overwrite on a line with a quantity factor', () => {
  it('derives the factor the server priced the line with', () => {
    expect(linkQuantityFactor({ quantity: '105', net_quantity: '100' })).toBeCloseTo(1.05);
    expect(linkQuantityFactor({ quantity: '105', net_quantity: null })).toBe(1);
  });

  it('compares and shows the priced quantity (measured x factor), as the grid does', () => {
    expect(
      linkOverwriteChanges({ quantity: 105, unit: 'm2', factor: 1.05 }, { quantity: 200, unit: 'm2' }),
    ).toEqual([{ field: 'quantity', from: '105 m2', to: '210 m2' }]);
  });

  it('needs no confirmation when the measurement already prices to the same quantity', () => {
    expect(linkOverwriteChanges({ quantity: 105, unit: 'm2', factor: 1.05 }, { quantity: 100, unit: 'm2' })).toEqual([]);
  });
});
