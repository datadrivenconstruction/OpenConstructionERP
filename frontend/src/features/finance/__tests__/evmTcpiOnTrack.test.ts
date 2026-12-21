import { describe, expect, it } from 'vitest';
import { indexOnTrack } from '../FinancePage';

describe('indexOnTrack', () => {
  it('reads a TCPI at or under 1 as on track', () => {
    expect(indexOnTrack(0.95, 'low')).toBe(true);
  });

  it('never reads an over-budget (negative) or unbounded TCPI as on track', () => {
    expect(indexOnTrack(-0.4, 'low')).toBe(false);
    expect(indexOnTrack(Infinity, 'low')).toBe(false);
  });

  it('keeps CPI and SPI good when high', () => {
    expect(indexOnTrack(1.02, 'high')).toBe(true);
    expect(indexOnTrack(0.9, 'high')).toBe(false);
  });
});
