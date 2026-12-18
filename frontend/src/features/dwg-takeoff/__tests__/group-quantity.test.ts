import { describe, expect, it } from 'vitest';
import { groupBookingQuantity } from '../lib/group-quantity';

describe('groupBookingQuantity', () => {
  it('books area, else length, else the count', () => {
    expect(groupBookingQuantity({ area: 12, length: 5 }, 3)).toEqual({ quantity: 12, unit: 'm2' });
    expect(groupBookingQuantity({ area: 0, length: 5 }, 3)).toEqual({ quantity: 5, unit: 'm' });
    expect(groupBookingQuantity({ area: 0, length: 0 }, 3)).toEqual({ quantity: 3, unit: 'pcs' });
  });
});
