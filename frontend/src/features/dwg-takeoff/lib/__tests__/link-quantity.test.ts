import { describe, expect, it } from 'vitest';
import { linkQuantity } from '../link-quantity';
import { toDisplayQuantity } from '@/shared/lib/unitConversion';

describe('linkQuantity', () => {
  // A closed survey polyline of 5,124.9094 m2, drawn in inches.
  const AREA_M2 = 5124.909371;

  it('shows sq ft for imperial and stores a value the BOQ shows identically', () => {
    const q = linkQuantity(AREA_M2, 'm2', 'area', 'imperial');
    expect(q.unit).toBe('sq ft');
    expect(q.value).toBe(55164.01);
    expect(q.storedUnit).toBe('m2');
    const inBoq = toDisplayQuantity(q.stored, 'm2', 'imperial').value;
    expect(Math.round(inBoq * 10000) / 10000).toBe(q.value);
  });

  it('keeps metric values rounded once and stored as shown', () => {
    const q = linkQuantity(AREA_M2, 'm2', 'area', 'metric');
    expect(q.value).toBe(5124.91);
    expect(q.stored).toBe(5124.91);
    expect(q.unit).toBe('m²');
  });

  it('converts lengths to feet', () => {
    const q = linkQuantity(10, 'm', 'length', 'imperial');
    expect(q.unit).toBe('ft');
    expect(q.value).toBe(32.81);
    expect(Math.round(toDisplayQuantity(q.stored, 'm', 'imperial').value * 10000) / 10000).toBe(32.81);
  });
});
