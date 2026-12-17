import { describe, expect, it } from 'vitest';
import { itemsAreEditable, itemsLockedReason } from './itemsGate';

describe('change order line item gate', () => {
  it('lets a draft take lines whether or not it names a contract', () => {
    expect(itemsAreEditable('draft')).toBe(true);
    expect(itemsLockedReason('draft')).toBeNull();
  });

  it('locks a submitted order with the under-review reason', () => {
    expect(itemsAreEditable('submitted')).toBe(false);
    expect(itemsLockedReason('submitted')).toBe('under_review');
  });

  it('locks decided orders', () => {
    for (const s of ['approved', 'rejected', 'executed']) {
      expect(itemsAreEditable(s)).toBe(false);
      expect(itemsLockedReason(s)).toBe('closed');
    }
  });
});
