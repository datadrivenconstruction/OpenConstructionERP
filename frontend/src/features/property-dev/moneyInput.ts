import { parseMoneyInput, stripCurrencySigns, toDecimalPayloadString } from '@/shared/lib/parseDecimal';

/**
 * The typed amount as a dot-decimal string for the API, or `null` when it is
 * not a number at or above `min` (strictly above when `exclusive`). Never
 * round-trips through a float, so the cent the user typed is the cent sent.
 */
export function moneyPayload(raw: string, min: number, exclusive: boolean): string | null {
  const value = parseMoneyInput(raw);
  if (value === null || (exclusive ? value <= min : value < min)) return null;
  return toDecimalPayloadString(stripCurrencySigns(raw));
}
