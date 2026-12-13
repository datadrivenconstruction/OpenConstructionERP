import { describe, expect, it } from 'vitest';
import { fromApiFormat } from '../useMeasurementPersistence';
import { measurementLabel } from '@/features/takeoff/lib/takeoff-display-units';
import { recomputeMeasurement } from '../data/hit-test';
import type { MeasurementResponse } from '@/features/takeoff/api';

const FT = 0.3048;
// 30 x 30 px square at 1 px/m -> 900 m2 base area, metric-canonical storage.
const points = [
  { x: 0, y: 0 },
  { x: 30, y: 0 },
  { x: 30, y: 30 },
  { x: 0, y: 30 },
];
const scale = { pixelsPerUnit: 1, unitLabel: 'm' };

function row(depth: number): MeasurementResponse {
  // Server contract: measurement_value = base area, volume = area x depth.
  return {
    id: 's1', project_id: 'p', document_id: 'd', page: 1, type: 'volume',
    group_name: 'General', group_color: null, annotation: null, points,
    measurement_value: 900, measurement_unit: 'm3', depth, volume: 900 * depth,
    perimeter: null, count_value: null, scale_pixels_per_unit: 1,
    linked_boq_position_id: null, metadata: {},
    created_by: 'u', created_at: '', updated_at: '',
  } as MeasurementResponse;
}

describe('volume depth after reload', () => {
  it('1.2 ft depth: V = A x 1.2 ft and label shows 1\'-2 3/8"', () => {
    const m = fromApiFormat(row(1.2 * FT));
    expect(m.value).toBeCloseTo(900 * 1.2 * FT, 6);
    expect(m.area).toBe(900);
    const label = measurementLabel(m, scale, 'imperial');
    expect(label).toContain(`D: 1'-2 3/8"`);
    const ftA = 900 / FT ** 2;
    expect(m.value / FT ** 3).toBeCloseTo(ftA * 1.2, 3);
  });

  it('metric project and metre-stored rows display unchanged', () => {
    const m = fromApiFormat(row(0.5));
    expect(m.value).toBeCloseTo(450, 9);
    expect(measurementLabel(m, scale, 'metric')).toMatch(/^V = 450.*m³.*A: 900.*m².*D: 0[.,]5/);
  });

  it('recalibration keeps the typed depth', () => {
    const m = fromApiFormat(row(1.2 * FT));
    const p = recomputeMeasurement(m, m.points, { pixelsPerUnit: 2, unitLabel: 'm' });
    expect(p.depth).toBeCloseTo(1.2 * FT, 9);
    expect(p.value).toBeCloseTo(225 * 1.2 * FT, 6);
  });
});
