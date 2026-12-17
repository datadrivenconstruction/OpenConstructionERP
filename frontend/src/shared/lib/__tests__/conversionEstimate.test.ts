import { beforeEach, describe, expect, it } from 'vitest';
import { estimateConversionSeconds, readConversionHistory, recordConversion } from '../conversionStages';

describe('conversion estimate', () => {
  beforeEach(() => localStorage.clear());

  it('has no estimate without history (never a made-up rate)', () => {
    expect(estimateConversionSeconds(10_000_000, [])).toBeNull();
  });

  it('scales the median seconds-per-byte of earlier conversions', () => {
    const history = [
      { bytes: 10_000_000, seconds: 300 },
      { bytes: 5_000_000, seconds: 150 },
      { bytes: 1_000_000, seconds: 300 },
    ];
    expect(estimateConversionSeconds(20_000_000, history)).toBe(600);
  });

  it('records finished conversions and keeps the last 20', () => {
    for (let i = 1; i <= 25; i++) recordConversion(1000 * i, i);
    const h = readConversionHistory();
    expect(h).toHaveLength(20);
    expect(h[19]).toEqual({ bytes: 25_000, seconds: 25 });
  });
});
