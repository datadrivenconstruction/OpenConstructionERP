import { describe, expect, it } from 'vitest';

import { canMoveStatus, statusOptionsFor, withTaskStatus } from '../statusTransitions';

describe('task status moves', () => {
  it('lets a draft go to open, in progress and completed from the menu and the board', () => {
    expect(statusOptionsFor('draft')).toEqual(['draft', 'open', 'in_progress', 'completed']);
    expect(canMoveStatus('draft', 'open')).toBe(true);
    expect(canMoveStatus('draft', 'in_progress')).toBe(true);
    expect(canMoveStatus('draft', 'completed')).toBe(true);
  });

  it('still refuses work in progress going back to draft', () => {
    expect(canMoveStatus('in_progress', 'draft')).toBe(false);
    expect(canMoveStatus('completed', 'draft')).toBe(false);
  });

  it('never blocks a move that touches a custom status', () => {
    expect(canMoveStatus('draft', 'waiting_for_client')).toBe(true);
    expect(statusOptionsFor('waiting_for_client')).toEqual(['draft', 'open', 'in_progress', 'completed']);
  });
});

describe('withTaskStatus', () => {
  const a = { id: 'a', status: 'draft' };
  const b = { id: 'b', status: 'open' };

  it('patches the paged board cache, the shape that used to throw', () => {
    const page = { items: [a, b], total: 2 };
    const next = withTaskStatus(page, 'a', 'open');
    expect(next).toEqual({ items: [{ id: 'a', status: 'open' }, b], total: 2 });
    expect(page.items[0]?.status).toBe('draft');
  });

  it('patches a bare list', () => {
    expect(withTaskStatus([a, b], 'b', 'in_progress')).toEqual([a, { id: 'b', status: 'in_progress' }]);
  });

  it('returns the same value when the task is not cached there', () => {
    const page = { items: [b], total: 1 };
    expect(withTaskStatus(page, 'a', 'open')).toBe(page);
    expect(withTaskStatus(undefined, 'a', 'open')).toBeUndefined();
  });
});
