import { describe, expect, it } from 'vitest';
import type { Measurement } from '../lib/takeoff-types';
import {
  activeQuantityBasis,
  effectiveQuantity,
  effectiveUnit,
  measurementVolume,
  reportingType,
} from '../lib/takeoff-quantity';
import { convertQuantity } from '../lib/takeoff-display-units';
import { parseLengthInput } from '@/modules/pdf-takeoff/data/length-input';

function area(extra: Partial<Measurement> = {}): Measurement {
  return {
    id: 'a',
    type: 'area',
    points: [],
    value: 34.838, // 375 sf in m²
    unit: 'm²',
    label: '',
    annotation: '',
    page: 1,
    group: 'General',
    ...extra,
  };
}

describe('area with depth reports a volume', () => {
  it('375 sf at 8 in is about 9.26 cu yd', () => {
    const depth = parseLengthInput('8"', 'ft')!;
    const vol = measurementVolume(area({ depth }))!;
    const yd = convertQuantity(vol, 'm³', 'imperial');
    expect(yd.unit).toBe('yd³');
    expect(yd.value).toBeCloseTo(375 * (8 / 12) / 27, 2);
  });

  it('depth spellings agree', () => {
    expect(parseLengthInput('8 in', 'ft')).toBeCloseTo(parseLengthInput('0.6667 ft', 'ft')!, 4);
    expect(parseLengthInput('20 cm', 'm')).toBeCloseTo(0.2, 9);
  });

  it('volume basis sends gross volume with wastage', () => {
    const m = area({ value: 100, depth: 0.2, quantityBasis: 'volume', wastagePct: 10, slopeFactor: 1.2 });
    expect(activeQuantityBasis(m)).toBe('volume');
    expect(effectiveQuantity(m)).toBeCloseTo(22, 9);
    expect(effectiveUnit(m)).toBe('m³');
    expect(reportingType(m)).toBe('volume');
  });

  it('volume basis without depth stays area', () => {
    const m = area({ value: 100, quantityBasis: 'volume' });
    expect(activeQuantityBasis(m)).toBeNull();
    expect(effectiveQuantity(m)).toBe(100);
    expect(effectiveUnit(m)).toBe('m²');
  });

  it('perimeter basis uses the stored perimeter', () => {
    const m = area({ value: 100, perimeter: 40, quantityBasis: 'perimeter' });
    expect(effectiveQuantity(m)).toBe(40);
    expect(effectiveUnit(m)).toBe('m');
    expect(reportingType(m)).toBe('distance');
  });
});
