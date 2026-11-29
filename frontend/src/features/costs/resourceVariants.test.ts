// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { describe, expect, it } from 'vitest';
import type { CostVariant, VariantStats } from './api';
import { summarizeResourceVariants, visibleVariantWindow } from './resourceVariants';

const v = (index: number, label: string, price: number): CostVariant => ({ index, label, price, price_per_unit: null });
const stats = (over: Partial<VariantStats> = {}): VariantStats => ({
  min: 80, max: 120, mean: 100, median: 95, unit: 'm3', group: '', count: 3, ...over,
});

describe('summarizeResourceVariants', () => {
  it('returns null below two variants', () => {
    expect(summarizeResourceVariants({}, 10)).toBeNull();
    expect(summarizeResourceVariants({ available_variants: [v(0, 'A', 10)] }, 10)).toBeNull();
  });

  it('sorts by price and marks the variant the unit rate carries', () => {
    const s = summarizeResourceVariants(
      { available_variants: [v(0, 'C30', 120), v(1, 'C20', 80), v(2, 'C25', 95)], available_variant_stats: stats() },
      95,
    )!;
    expect(s.sorted.map((x) => x.label)).toEqual(['C20', 'C25', 'C30']);
    expect(s.rateVariantIndex).toBe(1);
    expect(s.rateInsertIndex).toBeNull();
    expect([s.min, s.max, s.mean, s.median, s.count]).toEqual([80, 120, 100, 95, 3]);
  });

  // Worked example from the USA_USD catalogue: rolled strip, own rate 1229.07
  // between the variants 1083.58 and 1354.81, matching none of them.
  it('places an own rate that matches no variant between its neighbours', () => {
    const s = summarizeResourceVariants(
      { available_variants: [v(0, 'B', 1354.81), v(1, 'A', 1083.58), v(2, 'C', 1797.15)] },
      1229.07,
    )!;
    expect(s.rateVariantIndex).toBeNull();
    expect(s.rateInsertIndex).toBe(1);
    expect(s.median).toBe(1354.81);
    expect(s.mean).toBeCloseTo(1411.85, 2);
  });

  it('falls back to the variant prices when stats are missing and coerces string prices', () => {
    const raw = [{ index: 0, label: 'X', price: '12.5' }, { index: 1, label: 'Y', price: '7' }] as unknown as CostVariant[];
    const s = summarizeResourceVariants({ available_variants: raw }, 0)!;
    expect([s.min, s.max, s.median]).toEqual([7, 12.5, 9.75]);
    expect(s.rateVariantIndex).toBeNull();
    expect(s.rateInsertIndex).toBeNull();
    expect(s.commonStart).toBe('');
  });

  it('clamps a long list to a window around the own rate', () => {
    const many = Array.from({ length: 20 }, (_, i) => v(i, `V${i}`, 10 + i));
    expect(visibleVariantWindow(summarizeResourceVariants({ available_variants: many }, 25.5)!, 8)).toEqual([12, 20]);
    expect(visibleVariantWindow(summarizeResourceVariants({ available_variants: many }, 11)!, 8)).toEqual([0, 8]);
    expect(visibleVariantWindow(summarizeResourceVariants({ available_variants: many.slice(0, 5) }, 11)!, 8)).toEqual([0, 5]);
  });
});

describe('variant price scale', () => {
  // US base: the list sits 0.703 away from its own statistics, so the backend
  // rescales it and records the factor; the summary carries it for the note.
  it('passes a positive scale through and drops a missing one', () => {
    const variants = [v(0, 'A', 7.03), v(1, 'B', 14.06), v(2, 'C', 28.12)];
    const scaled = summarizeResourceVariants(
      { available_variants: variants, available_variant_stats: stats({ scale: 0.703 }) },
      14.06,
    )!;
    expect(scaled.scale).toBe(0.703);
    const plain = summarizeResourceVariants({ available_variants: variants, available_variant_stats: stats() }, 14.06)!;
    expect(plain.scale).toBeNull();
  });
});
