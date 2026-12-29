// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * The markup rows of the grid footer: every active non-tax line with its amount
 * and the running total after it, up to the NET TOTAL row.
 *
 * Same cascade as the Markup panel (`MarkupPanel.tsx`) and the server: a fixed
 * line adds its amount, a banded line charges its rate card tranche by tranche,
 * an escalation line applies the factor the server resolved, and a percentage
 * line takes its share of direct cost or of the running total.
 */
import { toNum } from '@/shared/lib/money';
import type { Markup } from './api';
import { bandedAmount } from './MarkupPanel';
import { levyAdjusted } from './markupLevy';
import { isFinalPrice, roundMoney } from './finalPrice';
import { needsWholeBill, wholeBillAmounts, type MarkupScope } from './scopedMarkups';

export type FooterMarkup = Markup & { amount: number; runningTotal: number };

export function footerMarkupTotals(markups: Markup[], directCost: number, scope?: MarkupScope): FooterMarkup[] {
  // A section-scoped line prices only its own section and a charge on the final price needs the whole
  // bill, so both are priced as on the server.
  if (needsWholeBill(markups, scope)) {
    const amounts = wholeBillAmounts(markups, directCost, scope);
    // The final price holds every line, those kept out of later bases included.
    const countsAll = markups.some(isFinalPrice);
    let total = directCost;
    return markups
      .filter((m) => m.is_active !== false && m.category !== 'tax')
      .map((m) => {
        const amount = amounts.get(m.id) ?? 0;
        if (countsAll || (m.metadata ?? {}).not_compounded !== true) total += amount;
        return { ...m, amount, runningTotal: total };
      });
  }
  let running = directCost;
  return markups
    .filter((m) => m.is_active !== false && m.category !== 'tax')
    .map((m) => {
      const cumulative = m.apply_to === 'cumulative' || m.apply_to === 'subtotal';
      const base = cumulative ? running : directCost;
      let amount = 0;
      if (m.markup_type === 'fixed') {
        amount = toNum(m.fixed_amount);
      } else if (m.markup_type === 'banded') {
        amount = bandedAmount(base, m.metadata);
      } else if (m.markup_type === 'escalation') {
        const factor = toNum(m.escalation_factor ?? 0);
        amount = factor > 0 ? base * (factor - 1) : 0;
      } else {
        amount = base * (m.percentage / 100);
      }
      const levy = levyAdjusted(m.metadata, base, amount);
      amount = roundMoney(levy.amount, scope?.moneyStep);
      if (levy.compounds) running += amount;
      return { ...m, amount, runningTotal: running };
    });
}

/** Footer label: a percentage line shows its rate; fixed, banded and escalation lines have none. */
export function footerMarkupLabel(
  m: Pick<Markup, 'name' | 'markup_type' | 'percentage'>,
  formatNumber: (n: number) => string,
): string {
  return m.markup_type === 'percentage' ? `${m.name} ${formatNumber(m.percentage)}%` : m.name;
}

/**
 * Label of a tax row. A single percentage tax keeps the localised "VAT" wording, several are told
 * apart by name. The rate is never rounded to two decimals: 9.975% is a real rate.
 */
export function footerTaxLabel(
  tax: Pick<Markup, 'name' | 'markup_type' | 'percentage'>,
  isOnlyTax: boolean,
  vatWord: string,
  locale?: string,
): string {
  const named = isOnlyTax && tax.markup_type === 'percentage' ? { ...tax, name: vatWord } : tax;
  return footerMarkupLabel(named, (n) => n.toLocaleString(locale, { maximumFractionDigits: 4 }));
}

/**
 * One footer row per active tax line, priced in the same cascade as the server: the whole stack runs
 * in order, and a tax is not charged again on cost whose price already contains it.
 */
export function footerTaxTotals(
  markups: Markup[],
  directCost: number,
  taxInclusiveCost = 0,
  scope?: MarkupScope,
): Array<Markup & { amount: number }> {
  const taxes = markups.filter((m) => m.is_active !== false && m.category === 'tax');
  if (needsWholeBill(markups, scope)) {
    const amounts = wholeBillAmounts(markups, directCost, scope, taxInclusiveCost);
    return taxes.map((m) => ({ ...m, amount: amounts.get(m.id) ?? 0 }));
  }
  const amounts = new Map<string, number>();
  let running = directCost;
  for (const m of markups) {
    if (m.is_active === false) continue;
    let base = m.apply_to === 'cumulative' || m.apply_to === 'subtotal' ? running : directCost;
    if (m.category === 'tax') base -= taxInclusiveCost;
    let amount = 0;
    if (m.markup_type === 'fixed') amount = toNum(m.fixed_amount);
    else if (m.markup_type === 'banded') amount = bandedAmount(base, m.metadata);
    else if (m.markup_type === 'escalation') {
      const factor = toNum(m.escalation_factor ?? 0);
      amount = factor > 0 ? base * (factor - 1) : 0;
    } else amount = base * (m.percentage / 100);
    const levy = levyAdjusted(m.metadata, base, amount);
    amount = roundMoney(levy.amount, scope?.moneyStep);
    if (levy.compounds) running += amount;
    amounts.set(m.id, amount);
  }
  return taxes.map((m) => ({ ...m, amount: amounts.get(m.id) ?? 0 }));
}
