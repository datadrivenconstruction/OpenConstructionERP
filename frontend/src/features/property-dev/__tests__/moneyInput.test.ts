import { describe, expect, it } from 'vitest';
import { moneyPayload } from '../moneyInput';

describe('moneyPayload', () => {
  it('sends the typed amount as a string, not a float', () => {
    expect(moneyPayload('12345678901234.57', 0, true)).toBe('12345678901234.57');
    expect(moneyPayload('0.10', 0, true)).toBe('0.10');
  });

  it('accepts a decimal comma and a currency sign', () => {
    expect(moneyPayload('48,60 €', 0, true)).toBe('48.60');
  });

  it('refuses what is not a positive amount when one is required', () => {
    expect(moneyPayload('0', 0, true)).toBeNull();
    expect(moneyPayload('-5', 0, true)).toBeNull();
    expect(moneyPayload('abc', 0, true)).toBeNull();
  });

  it('admits zero when the bound is inclusive', () => {
    expect(moneyPayload('0', 0, false)).toBe('0');
  });
});
