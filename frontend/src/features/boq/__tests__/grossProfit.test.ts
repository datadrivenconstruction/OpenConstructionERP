import { describe, expect, it } from 'vitest';
import { grossProfit, markupForTargetGp } from '../grossProfit';

describe('grossProfit', () => {
  it('reads 25% markup on cost 100 as a 20% gross profit', () => {
    const gp = grossProfit(100, 25);
    expect(gp.sell).toBe(125);
    expect(gp.margin).toBe(25);
    expect(gp.gpPercent).toBeCloseTo(20, 10);
    expect(gp.markupPercent).toBeCloseTo(25, 10);
  });

  it('has no percentage on an empty bill', () => {
    expect(grossProfit(0, 0).gpPercent).toBeNull();
    expect(grossProfit(0, 0).markupPercent).toBeNull();
  });
});

describe('markupForTargetGp', () => {
  it('needs 33.33% markup for a 25% gross profit', () => {
    expect(markupForTargetGp(25)).toBeCloseTo(33.3333, 3);
  });

  it('refuses a target of 100% or more', () => {
    expect(markupForTargetGp(100)).toBeNull();
    expect(markupForTargetGp(-1)).toBeNull();
  });
});
