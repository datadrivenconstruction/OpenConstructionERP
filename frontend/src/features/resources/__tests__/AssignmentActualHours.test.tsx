// @ts-nocheck
import { describe, it, expect, vi } from 'vitest';

vi.mock('@/shared/lib/api', () => ({
  apiGet: vi.fn(async (path: string) => ({
    assignment_id: 'a1',
    field_time_h: '14.5',
    override_h: null,
    actual_h: '14.5',
    source: 'field_time',
    path,
  })),
  apiPost: vi.fn(),
  apiPatch: vi.fn(async (_p: string, body: unknown) => ({ id: 'a1', ...(body as object) })),
  apiDelete: vi.fn(),
}));

import { getAssignmentActualHours, updateAssignment } from '../api';
import { apiGet, apiPatch } from '@/shared/lib/api';

describe('assignment actual hours', () => {
  it('reads actual hours and their source from the dedicated endpoint', async () => {
    const out = await getAssignmentActualHours('a1');
    expect(apiGet).toHaveBeenCalledWith('/v1/resources/assignments/a1/actual-hours');
    expect(out.source).toBe('field_time');
  });

  it('sends a null override to fall back to Field Time hours', async () => {
    await updateAssignment('a1', { actual_override_h: null });
    expect(apiPatch).toHaveBeenCalledWith('/v1/resources/assignments/a1', { actual_override_h: null });
  });
});
