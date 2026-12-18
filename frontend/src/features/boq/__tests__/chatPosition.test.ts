// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** The chat about one BOQ position: its chip, and one Ctrl+Z step for what was accepted there. */
import { act, renderHook } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { makeAction } from '@/features/erp-chat/actions/__tests__/fixtures';
import { useChatActionStore } from '@/features/erp-chat/actions/useChatActions';
import type { Position } from '../api';
import { useChatPosition } from '../useChatPosition';

const WALL = {
  id: 'p1', boq_id: 'b1', ordinal: '03.012', description: 'Wall', unit: 'm3', quantity: 10, unit_rate: 200, total: 2000, metadata: {},
} as unknown as Position;

const action = (id: string, status: 'proposed' | 'applied', type = 'boq.update_position', boq = 'b1') =>
  makeAction({ id, status, action_type: type, payload: { boq_id: boq, position_id: 'p1' } });

function mount() {
  const pushUndo = vi.fn();
  const view = renderHook(({ rows }: { rows: Position[] }) => useChatPosition('b1', rows, pushUndo), {
    initialProps: { rows: [WALL] },
  });
  return { view, pushUndo };
}

beforeEach(() => useChatActionStore.getState().reset());

describe('useChatPosition', () => {
  it('names the chosen position and drops it on clear or when it leaves the bill', () => {
    const { view } = mount();
    expect(view.result.current.focus).toBeUndefined();
    act(() => view.result.current.select('p1'));
    expect(view.result.current.focus).toMatchObject({ id: 'p1', label: '03.012 Wall' });
    expect(view.result.current.focus?.prompts).toHaveLength(4);
    act(() => view.result.current.focus?.clear());
    expect(view.result.current.focus).toBeUndefined();
    act(() => view.result.current.select('p1'));
    view.rerender({ rows: [] });
    expect(view.result.current.focus).toBeUndefined();
  });

  it('records changes accepted together as one undo step with the old values', () => {
    const { view, pushUndo } = mount();
    const store = useChatActionStore.getState();
    act(() => store.upsertMany([action('a', 'proposed'), action('b', 'proposed', 'boq.add_resources')]));
    act(() => store.upsertMany([action('a', 'applied'), action('b', 'applied', 'boq.add_resources')], { force: true }));
    expect(pushUndo).not.toHaveBeenCalled(); // the grid still shows the old row
    const metadata = { resources: [{ name: 'Concrete' }] };
    view.rerender({ rows: [{ ...WALL, unit_rate: 215, metadata } as Position] });
    view.rerender({ rows: [{ ...WALL, unit_rate: 215, metadata, quantity: 11 } as Position] });
    expect(pushUndo).toHaveBeenCalledTimes(1);
    expect(pushUndo).toHaveBeenCalledWith('p1', { unit_rate: 200, metadata: {} }, { unit_rate: 215, metadata });
  });

  it('ignores history that loads as applied and changes to another bill', () => {
    const { view, pushUndo } = mount();
    const store = useChatActionStore.getState();
    act(() => store.upsertMany([action('old', 'applied'), action('x', 'proposed', 'boq.update_position', 'b2')]));
    act(() => store.upsert(action('x', 'applied', 'boq.update_position', 'b2'), { force: true }));
    view.rerender({ rows: [{ ...WALL, quantity: 12 } as Position] });
    expect(pushUndo).not.toHaveBeenCalled();
  });
});
