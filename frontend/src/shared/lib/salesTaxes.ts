// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Named sales taxes on a document, twin of `backend/app/core/tax_components.py`.
 * Each tax is charged on the pre-tax amount and rounded on its own, half up, in
 * exact BigInt arithmetic; the rates are never added up to compute money.
 */

import { fmtPercent } from './formatters';

export interface SalesTax {
  code: string;
  label: string;
  /** Percent as a decimal string, up to four decimals. */
  rate: string;
}

const RATE = /^\d{1,3}([.,]\d{1,4})?$/;

/** A typed rate in wire form ("9,975" -> "9.975"), null when it is not a rate from 0 to 100. */
export function wireRate(text: string): string | null {
  const value = text.trim();
  if (!RATE.test(value)) return null;
  const rate = value.replace(',', '.');
  return Number(rate) <= 100 ? rate : null;
}

/** Whether the list can be saved: real rates, and a name of its own for each of several taxes. */
export function taxesComplete(taxes: SalesTax[]): boolean {
  if (taxes.length === 0 || taxes.some((tax) => wireRate(tax.rate) === null)) return false;
  if (taxes.length === 1) return true;
  const names = taxes.map((tax) => tax.label.trim().toLowerCase());
  return names.every(Boolean) && new Set(names).size === names.length;
}

function scaled(text: string): { units: bigint; places: number } {
  const [whole = '0', frac = ''] = text.replace(',', '.').split('.');
  return { units: BigInt(`${whole || '0'}${frac}`), places: frac.length };
}

/** `rate` percent of a non-negative decimal `net`, rounded half up to `places` decimals. */
export function taxAmount(net: string, rate: string, places: number): string {
  const wire = wireRate(rate);
  if (wire === null || !/^\d+(\.\d+)?$/.test(net)) return places > 0 ? `0.${'0'.repeat(places)}` : '0';
  const base = scaled(net);
  const pct = scaled(wire);
  const divisor = 10n ** BigInt(base.places + pct.places + 2);
  const rounded = (2n * base.units * pct.units * 10n ** BigInt(places) + divisor) / (2n * divisor);
  const digits = rounded.toString().padStart(places + 1, '0');
  return places > 0 ? `${digits.slice(0, -places)}.${digits.slice(-places)}` : digits;
}

/** "QST 9.975%" with every decimal of the rate, in the reader's number format. */
export function taxText(tax: SalesTax): string {
  const rate = wireRate(tax.rate);
  if (rate === null) return `${tax.label} ${tax.rate}%`.trim();
  const decimals = (rate.split('.')[1] ?? '').replace(/0+$/, '').length;
  return `${tax.label} ${fmtPercent(rate, decimals)}`.trim();
}

/** "GST 5% + QST 9.975%". */
export function taxesText(taxes: SalesTax[]): string {
  return taxes.map(taxText).join(' + ');
}
