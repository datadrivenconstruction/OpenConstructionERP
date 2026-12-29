// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { currencyFractionDigits } from '@/shared/lib/money';

/** Smallest unit of a currency as decimal text, e.g. "0.01". */
export function moneyStepOf(currency: string | undefined | null): string {
  const digits = currencyFractionDigits(currency);
  return digits ? `0.${'0'.repeat(digits - 1)}1` : '1';
}
