// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { fmtList } from './formatters';
import { formatCurrency } from './money';

export interface CurrencySum {
  currency: string;
  /** Decimal as a string, in `currency`. */
  amount: string | number;
}

/** Each currency's sum written on its own, for a project with no currency to add them in. */
export function fmtSumsByCurrency(sums: readonly CurrencySum[]): string {
  return fmtList(sums.map((s) => formatCurrency(s.amount, s.currency)));
}
