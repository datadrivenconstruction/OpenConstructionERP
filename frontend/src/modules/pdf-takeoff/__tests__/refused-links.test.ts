// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { ApiError } from '@/shared/lib/api';
import { takeoffApi, type MeasurementCreate, type MeasurementResponse } from '@/features/takeoff/api';
import { createKeepingShapes } from '../refusedLinks';

const row = (id: string, link: string | null) =>
  ({ project_id: 'p', type: 'area', linked_boq_position_id: link, metadata: { frontend_id: id } }) as unknown as MeasurementCreate;
const stored = (rows: MeasurementCreate[]) =>
  rows.map((r) => ({ id: `srv-${String(r.metadata?.frontend_id)}`, ...r })) as unknown as MeasurementResponse[];

describe('createKeepingShapes', () => {
  const bulk = vi.spyOn(takeoffApi, 'bulkCreate');
  beforeEach(() => {
    bulk.mockReset();
  });

  it('stores every shape once and drops only the refused link', async () => {
    bulk.mockImplementation(async (rows) => {
      if (rows.some((r) => r.linked_boq_position_id === 'gone')) throw new ApiError(404, 'Not Found', { detail: 'x' });
      return stored(rows);
    });
    const result = await createKeepingShapes([row('a', null), row('b', 'ok'), row('c', 'gone')]);
    expect(result.created.map((r) => r.id)).toEqual(['srv-a', 'srv-b', 'srv-c']);
    expect(result.created.map((r) => r.linked_boq_position_id)).toEqual([null, 'ok', null]);
    expect([...result.dropped]).toEqual(['c']);
    expect(result.complete).toBe(true);
  });

  it('returns what was stored when the connection drops half way', async () => {
    let calls = 0;
    bulk.mockImplementation(async (rows) => {
      calls += 1;
      if (calls === 1) throw new ApiError(422, 'Unprocessable', { detail: 'x' });
      if (calls === 3) throw new Error('offline');
      return stored(rows);
    });
    const result = await createKeepingShapes([row('a', null), row('b', 'p1')]);
    expect(result.created.map((r) => r.id)).toEqual(['srv-a']);
    expect(result.complete).toBe(false);
  });

  it('leaves any other failure to the caller', async () => {
    bulk.mockRejectedValue(new ApiError(500, 'Error', {}));
    await expect(createKeepingShapes([row('a', 'p1')])).rejects.toThrow();
    expect(bulk).toHaveBeenCalledTimes(1);
  });
});
