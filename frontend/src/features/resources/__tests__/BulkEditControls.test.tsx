import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';

vi.mock('react-i18next', () => ({
  initReactI18next: { type: '3rdParty', init: () => {} },
  useTranslation: () => ({
    t: (_k: string, o?: { defaultValue?: string }) => o?.defaultValue ?? _k,
  }),
}));

const apiPost = vi.fn(async () => ({ updated: [], failed: [] }));
vi.mock('@/shared/lib/api', () => ({
  apiPost: (...a: unknown[]) => apiPost(...(a as [])),
  apiGet: vi.fn(),
  apiPatch: vi.fn(),
  apiDelete: vi.fn(),
}));

import { BulkEditControls, buildBulkEdit } from '../BulkEditControls';
import { bulkUpdateAssignments } from '../api';

describe('buildBulkEdit', () => {
  it('returns null when no field is set', () => {
    expect(buildBulkEdit(['a'], '', '', '')).toBeNull();
    expect(buildBulkEdit(['a'], '', '', '0')).toBeNull();
  });

  it('carries only the fields that were set, in either direction of a shift', () => {
    expect(buildBulkEdit(['a', 'b'], '2', '', '')).toEqual({ ids: ['a', 'b'], priority: 2 });
    expect(buildBulkEdit(['a'], '', 'cancelled', '-3')).toEqual({
      ids: ['a'],
      status: 'cancelled',
      shift_days: -3,
    });
  });
});

describe('BulkEditControls', () => {
  beforeEach(() => apiPost.mockClear());

  it('keeps Apply disabled until a field is chosen, then sends the payload', () => {
    const onApply = vi.fn();
    render(<BulkEditControls ids={['x1', 'x2']} pending={false} onApply={onApply} />);
    const apply = screen.getByTestId('assign-bulk-apply') as HTMLButtonElement;
    expect(apply.disabled).toBe(true);
    fireEvent.change(screen.getByTestId('assign-bulk-shift'), { target: { value: '7' } });
    fireEvent.change(screen.getByTestId('assign-bulk-priority'), { target: { value: '1' } });
    expect(apply.disabled).toBe(false);
    fireEvent.click(apply);
    expect(onApply).toHaveBeenCalledWith({ ids: ['x1', 'x2'], priority: 1, shift_days: 7 });
  });
});

describe('bulkUpdateAssignments', () => {
  it('posts to the bulk-update route', async () => {
    await bulkUpdateAssignments({ ids: ['a'], status: 'completed' });
    expect(apiPost).toHaveBeenCalledWith('/v1/resources/assignments/bulk-update', {
      ids: ['a'],
      status: 'completed',
    });
  });
});
