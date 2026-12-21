// The order form previews line amounts and tax at the currency's minor unit,
// the way the server rounds them, not at two decimals for every currency.

import { describe, it, expect } from 'vitest';

import { currencyFractionDigits } from '@/shared/lib/money';
import { roundToCurrency } from './ProcurementPage';

describe('roundToCurrency', () => {
  it('rounds yen tax to whole yen, half up', () => {
    expect(roundToCurrency((1005 * 10) / 100, currencyFractionDigits('JPY'))).toBe(101);
  });

  it('keeps a Kuwaiti dinar fils', () => {
    expect(roundToCurrency((10.01 * 5) / 100, currencyFractionDigits('KWD'))).toBe(0.501);
  });

  it('rounds a euro line to the cent', () => {
    expect(roundToCurrency(3 * 1.333, currencyFractionDigits('EUR'))).toBe(4);
    expect(roundToCurrency(1.005, 2)).toBe(1.01);
  });
});
