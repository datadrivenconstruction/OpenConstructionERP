// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { useState } from 'react';
import { act, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ApiError } from '@/shared/lib/api';
import { takeoffApi, type MeasurementCreate, type MeasurementResponse } from '@/features/takeoff/api';
// The 10 s poll would read the empty list below back over the shapes.
vi.mock('../useLiveFallbackPolling', async (original) => ({
  ...(await original<typeof import('../useLiveFallbackPolling')>()),
  useLiveFallbackPolling: () => undefined,
}));

import { createKeepingShapes } from '../refusedLinks';
import { useMeasurementPersistence } from '../useMeasurementPersistence';
import { emptyPageScales } from '../data/page-scales';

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
      if (rows.some((r) => r.linked_boq_position_id === 'gone')) throw new ApiError(404, 'Not Found', { detail: 'BOQ position not found' });
      return stored(rows);
    });
    const result = await createKeepingShapes([row('a', null), row('b', 'ok'), row('c', 'gone')]);
    expect(result.created.map((r) => r.id)).toEqual(['srv-a', 'srv-b', 'srv-c']);
    expect(result.created.map((r) => r.linked_boq_position_id)).toEqual([null, 'ok', null]);
    expect([...result.dropped]).toEqual(['c']);
    expect(result.reason).toBe('BOQ position not found');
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

describe('autosave of a shape whose link is refused', () => {
  const shape = {
    id: 'm1',
    type: 'distance' as const,
    points: [
      { x: 0, y: 0 },
      { x: 100, y: 0 },
    ],
    value: 1,
    unit: 'm',
    label: '',
    annotation: '',
    page: 1,
    group: 'General',
  };
  const link = { linkedPositionId: 'gone', linkedBoqId: 'b1', linkedPositionOrdinal: '01.10' };
  const refuse = (linked: unknown) => {
    if (linked) throw new ApiError(404, 'Not Found', { detail: 'BOQ position not found' });
  };
  const answer = (id: string) => ({ id, version: 2, measurement_value: 1, metadata: { frontend_id: 'm1' } }) as unknown as MeasurementResponse;
  const bulk = vi.spyOn(takeoffApi, 'bulkCreate');
  const update = vi.spyOn(takeoffApi, 'update');

  async function open(initial: object) {
    vi.useFakeTimers();
    localStorage.clear();
    vi.spyOn(takeoffApi, 'list').mockResolvedValue([]);
    vi.spyOn(takeoffApi, 'getDocument').mockResolvedValue(null as never);
    bulk.mockReset().mockImplementation(async (rows) => {
      rows.forEach((r) => refuse(r.linked_boq_position_id));
      return [answer('srv-1')];
    });
    update.mockReset().mockImplementation(async (_id, body) => {
      refuse(body.linked_boq_position_id);
      return answer('srv-1');
    });
    const onLinkRefused = vi.fn();
    const hook = renderHook(() => {
      const [rows, setRows] = useState<Record<string, unknown>[]>([]);
      const [scales, setScales] = useState(emptyPageScales());
      useMeasurementPersistence({
        fileName: 'a.pdf',
        documentId: 'doc-1',
        projectId: 'proj-1',
        measurements: rows as never,
        setMeasurements: setRows as never,
        pageScales: scales,
        setPageScales: setScales as never,
        scale: { pixelsPerUnit: 100, unitLabel: 'm' },
        onLinkRefused,
      });
      return { rows, setRows };
    });
    const pass = async () => {
      for (let i = 0; i < 12; i += 1) await act(async () => vi.advanceTimersByTimeAsync(1000));
    };
    // The document loads first, then the shape is drawn.
    await act(async () => vi.advanceTimersByTimeAsync(50));
    act(() => hook.result.current.setRows([{ ...shape, ...initial }]));
    return { hook, onLinkRefused, pass };
  }

  afterEach(() => {
    vi.useRealTimers();
  });

  it('stores a new shape, clears its link on screen and says why once', async () => {
    const { hook, onLinkRefused, pass } = await open(link);
    await pass();
    expect(hook.result.current.rows[0]).toMatchObject({ id: 'm1', serverId: 'srv-1' });
    expect(hook.result.current.rows[0]!.linkedPositionId).toBeUndefined();
    expect(onLinkRefused.mock.calls).toEqual([['BOQ position not found']]);
    const calls = bulk.mock.calls.length;
    await pass();
    expect(bulk).toHaveBeenCalledTimes(calls);
    expect(update).not.toHaveBeenCalled();
  });

  it('keeps an edit of a stored shape and clears the refused link', async () => {
    const { hook, onLinkRefused, pass } = await open({ serverId: 'srv-1' });
    await act(async () => vi.advanceTimersByTimeAsync(10));
    act(() => hook.result.current.setRows([{ ...shape, serverId: 'srv-1', ...link, annotation: 'Kerb' }]));
    await pass();
    expect(hook.result.current.rows[0]).toMatchObject({ annotation: 'Kerb', version: 2 });
    expect(hook.result.current.rows[0]!.linkedPositionId).toBeUndefined();
    expect(update.mock.calls.map(([, body]) => body.linked_boq_position_id)).toEqual(['gone', null]);
    expect(onLinkRefused.mock.calls).toEqual([['BOQ position not found']]);
  });
});
