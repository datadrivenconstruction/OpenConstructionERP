// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * The "bill differs from the drawing" proposal: a linked measurement changed
 * after its quantity went into the bill. Nothing is overwritten; the takeoff
 * shows both figures and a person confirms the update.
 */
import { describe, it, expect } from 'vitest';
import { linkedQuantityBlock, linkedQuantityDrift, type MeasurementLink } from '@/features/takeoff/lib/takeoff-linked-drift';
import type { Measurement } from '@/features/takeoff/lib/takeoff-types';

function mk(partial: Partial<Measurement>): Measurement {
  return {
    id: 'm1',
    type: 'distance',
    points: [],
    value: 12.5,
    unit: 'm',
    label: '',
    annotation: '',
    page: 1,
    group: 'Walls',
    linkedPositionId: 'p1',
    ...partial,
  };
}

const link = (measurement_id: string, quantity: string | null): MeasurementLink => ({
  position_id: 'p1',
  measurement_id,
  quantity,
  outcome: 'ok',
});

// 12.5 m x 2.8 m, one door 0.9 x 2.1 and three windows 1.2 x 1.5 = 27.71 m2.
const WALL = {
  wallHeight: 2.8,
  openings: [
    { width: 0.9, height: 2.1, count: 1 },
    { width: 1.2, height: 1.5, count: 3 },
  ],
};

describe('linkedQuantityDrift', () => {
  it('proposes the net wall area when the bill still holds the old figure', () => {
    const m = mk(WALL);
    const drift = linkedQuantityDrift(m, [{ id: 'p1', quantity: '35.0000', unit: 'm2' }], [m], []);
    expect(drift).not.toBeNull();
    expect(drift!.billQuantity).toBe(35);
    expect(drift!.measuredQuantity).toBeCloseTo(27.71, 4);
    expect(drift!.unit).toBe('m2');
  });

  it('is silent when the bill agrees to its 4 decimals', () => {
    const m = mk(WALL);
    expect(linkedQuantityDrift(m, [{ id: 'p1', quantity: 27.71, unit: 'm2' }], [m], [])).toBeNull();
    expect(linkedQuantityDrift(m, [{ id: 'p1', quantity: '27.71004', unit: 'm2' }], [m], [])).toBeNull();
  });

  it('is silent right after an imperial link, one unit of the last place apart', () => {
    // 34.5232 m2 lawn; the server wrote 371.6043 ft2, the client float says 371.6042..371.6044.
    const m = mk({ type: 'area', value: 34.5232, unit: 'm\u00B2' });
    expect(linkedQuantityDrift(m, [{ id: 'p1', quantity: '371.6043', unit: 'ft2' }], [m], [])).toBeNull();
    expect(linkedQuantityDrift(m, [{ id: 'p1', quantity: '371.6044', unit: 'ft2' }], [m], [])).toBeNull();
    expect(linkedQuantityDrift(m, [{ id: 'p1', quantity: '371.6100', unit: 'ft2' }], [m], [])).not.toBeNull();
  });

  it('restates the measured figure in the position unit', () => {
    const m = mk({ value: 10, wallHeight: 2.5 }); // 25 m2 = 269.0975 ft2
    const drift = linkedQuantityDrift(m, [{ id: 'p1', quantity: 200, unit: 'ft2' }], [m], []);
    expect(drift!.measuredQuantity).toBeCloseTo(269.0975, 3);
    expect(drift!.unit).toBe('ft2');
    expect(linkedQuantityDrift(m, [{ id: 'p1', quantity: 269.0975, unit: 'ft2' }], [m], [])).toBeNull();
  });

  it('proposes nothing it cannot state: other dimension, missing position, bad quantity', () => {
    const m = mk(WALL);
    expect(linkedQuantityDrift(m, [{ id: 'p1', quantity: 3, unit: 'pcs' }], [m], [])).toBeNull();
    expect(linkedQuantityDrift(m, [{ id: 'p2', quantity: 3, unit: 'm2' }], [m], [])).toBeNull();
    expect(linkedQuantityDrift(m, [{ id: 'p1', quantity: 'n/a', unit: 'm2' }], [m], [])).toBeNull();
  });

  it('compares the sum of every shape linked to the position, other drawings included', () => {
    const a = mk({ id: 'a', serverId: 'srv-a', value: 4 });
    const b = mk({ id: 'b', value: 6 });
    const unlinkedHere = mk({ id: 'c', serverId: 'srv-c', value: 50, linkedPositionId: undefined });
    const links = [link('srv-a', '3'), link('srv-elsewhere', '10'), link('srv-c', '50')];
    const drift = linkedQuantityDrift(a, [{ id: 'p1', quantity: 13, unit: 'm' }], [a, b, unlinkedHere], links);
    expect(drift!.measuredQuantity).toBe(20);
    expect(linkedQuantityDrift(b, [{ id: 'p1', quantity: 20, unit: 'm' }], [a, b, unlinkedHere], links)).toBeNull();
  });

  it('never proposes a partial sum and says what blocks it', () => {
    const m = mk({ serverId: 'srv-a' });
    const position = [{ id: 'p1', quantity: 1, unit: 'm' }];
    const elsewhere = [link('srv-a', '12.5'), { ...link('srv-x', null), outcome: 'skipped_no_value' }];
    expect(linkedQuantityDrift(m, position, [m], elsewhere)).toBeNull();
    expect(linkedQuantityBlock(m, position, [m], elsewhere)).toEqual({ outcome: 'skipped_no_value', unit: 'm' });
    const area = mk({ id: 'x', type: 'area', value: 4, unit: 'm2' });
    expect(linkedQuantityBlock(m, position, [m, area], [link('srv-a', '12.5')])?.outcome).toBe('skipped_unit');
    expect(linkedQuantityBlock(m, position, [m], [link('srv-a', '12.5')])).toBeNull();
  });

  it('leaves out a synced shape the server does not count, such as an unconfirmed carried copy', () => {
    const m = mk({ id: 'a', serverId: 'srv-a' });
    const copy = mk({ id: 'b', serverId: 'srv-b' });
    const links = [link('srv-a', '12.5')];
    expect(linkedQuantityDrift(m, [{ id: 'p1', quantity: 12.5, unit: 'm' }], [m, copy], links)).toBeNull();
    expect(linkedQuantityDrift(copy, [{ id: 'p1', quantity: 1, unit: 'm' }], [m, copy], links)).toBeNull();
  });

  it('ignores unlinked rows, deductions and unaccepted suggestions', () => {
    const pos = [{ id: 'p1', quantity: 1, unit: 'm' }];
    for (const m of [mk({ linkedPositionId: undefined }), mk({ isDeduction: true }), mk({ suggested: true })]) {
      expect(linkedQuantityDrift(m, pos, [m], [])).toBeNull();
    }
  });

  it('a plain run with no factor compares its drawn length', () => {
    const m = mk({ value: 14.2 });
    const drift = linkedQuantityDrift(m, [{ id: 'p1', quantity: 12.5, unit: 'm' }], [m], []);
    expect(drift!.measuredQuantity).toBeCloseTo(14.2, 4);
    expect(drift!.unit).toBe('m');
  });
  it('compares the priced quantity on a line with a quantity factor', () => {
    const m = mk({ type: 'area', value: 100, unit: 'm2' });
    const line = { id: 'p1', unit: 'm2', net_quantity: '100', quantity_factor: '1.1' };
    expect(linkedQuantityDrift(m, [{ ...line, quantity: '110' }], [m], [])).toBeNull();
    expect(linkedQuantityDrift(m, [{ ...line, quantity: '100' }], [m], [])!.measuredQuantity).toBe(110);
  });
});
