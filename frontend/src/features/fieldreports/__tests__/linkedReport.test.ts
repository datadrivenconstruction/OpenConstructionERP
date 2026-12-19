import { describe, it, expect, vi } from 'vitest';
import { openLinkedReport } from '../linkedReport';
import type { FieldReport } from '../api';

describe('openLinkedReport', () => {
  it('reports a missing report instead of failing silently', async () => {
    const onFound = vi.fn();
    const onMissing = vi.fn();
    await openLinkedReport(() => Promise.reject(new Error('404')), 'x', { onFound, onMissing, isAlive: () => true });
    expect(onMissing).toHaveBeenCalledTimes(1);
    expect(onFound).not.toHaveBeenCalled();
  });

  it('opens a report that exists', async () => {
    const onFound = vi.fn();
    const onMissing = vi.fn();
    const report = { id: 'x' } as FieldReport;
    await openLinkedReport(() => Promise.resolve(report), 'x', { onFound, onMissing, isAlive: () => true });
    expect(onFound).toHaveBeenCalledWith(report);
    expect(onMissing).not.toHaveBeenCalled();
  });

  it('stays quiet once the page has moved on', async () => {
    const onMissing = vi.fn();
    await openLinkedReport(() => Promise.reject(new Error('404')), 'x', { onFound: vi.fn(), onMissing, isAlive: () => false });
    expect(onMissing).not.toHaveBeenCalled();
  });
});
