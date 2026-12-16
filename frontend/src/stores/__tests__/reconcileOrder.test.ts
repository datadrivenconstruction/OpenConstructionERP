import { describe, it, expect } from 'vitest';
import { reconcileOrder } from '../useDashboardLayoutStore';

describe('reconcileOrder', () => {
  it('never returns the same widget id twice', () => {
    const out = reconcileOrder(['a', 'b', 'a', 'c', 'b'], ['a', 'b', 'c', 'd']);
    expect(out.filter((id) => id === 'a')).toHaveLength(1);
    expect(new Set(out).size).toBe(out.length);
    expect(out).toContain('d');
  });
});
