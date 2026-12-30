import { describe, expect, it } from 'vitest';

import { fmtSumsByCurrency } from '../sumsByCurrency';

describe('fmtSumsByCurrency', () => {
  it('writes every currency on its own and adds none of them', () => {
    const text = fmtSumsByCurrency([
      { currency: 'CHF', amount: '2' },
      { currency: 'USD', amount: '15' },
    ]);
    expect(text).toContain('CHF');
    expect(text).toMatch(/2\b/);
    expect(text).toMatch(/15\b/);
    expect(text).not.toMatch(/17\b/);
  });

  it('writes nothing when there is nothing to separate', () => {
    expect(fmtSumsByCurrency([])).toBe('');
  });
});
