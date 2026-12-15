// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// POLineBilling - an order's lines as a schedule of values: what each line is
// worth, how much supplier invoices have billed against it so far, and what
// is left. Figures are net of VAT, in the order's currency.

import { useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { apiGet } from '@/shared/lib/api';
import { MoneyDisplay } from '@/shared/ui/MoneyDisplay';

export interface POLineBillingRow {
  po_line_id: string;
  description: string;
  scheduled: string;
  previously_invoiced: string;
  previously_paid: string;
  percent_complete: string | null;
  balance_to_complete: string;
}

export function fetchPOLineBilling(poId: string): Promise<{ po_id: string; lines: POLineBillingRow[] }> {
  return apiGet(`/v1/finance/purchase-orders/${encodeURIComponent(poId)}/line-billing/`);
}

/** A line billed past its scheduled value reads as over-billed. */
export function isOverBilled(row: Pick<POLineBillingRow, 'balance_to_complete'>): boolean {
  return Number(row.balance_to_complete) < -0.005;
}

export function POLineBilling({ poId, currency }: { poId: string; currency?: string }) {
  const { t } = useTranslation();
  const { data } = useQuery({
    queryKey: ['procurement-po-line-billing', poId],
    queryFn: () => fetchPOLineBilling(poId),
    staleTime: 15_000,
  });
  const rows = Array.isArray(data?.lines) ? data.lines : [];
  if (rows.length === 0 || rows.every((r) => Number(r.previously_invoiced) === 0)) return null;

  return (
    <section
      aria-label={t('procurement.line_billing_title', { defaultValue: 'Billed to date by line' })}
      className="mt-4 rounded-lg border border-border-light bg-surface-secondary/40 p-3 text-sm"
      data-testid="po-line-billing"
    >
      <h4 className="mb-2 text-xs font-semibold uppercase tracking-wider text-content-tertiary">
        {t('procurement.line_billing_title', { defaultValue: 'Billed to date by line' })}
      </h4>
      <table className="oe-table oe-table-compact w-full">
        <thead>
          <tr>
            <th>{t('procurement.line_billing_line', { defaultValue: 'Line' })}</th>
            <th className="text-right">{t('procurement.line_billing_scheduled', { defaultValue: 'Scheduled' })}</th>
            <th className="text-right">{t('procurement.line_billing_billed', { defaultValue: 'Billed to date' })}</th>
            <th className="text-right">{t('procurement.line_billing_percent', { defaultValue: '% billed' })}</th>
            <th className="text-right">{t('procurement.line_billing_balance', { defaultValue: 'Balance' })}</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.po_line_id} data-testid="po-line-billing-row">
              <td>{r.description}</td>
              <td className="text-right tabular-nums">
                <MoneyDisplay amount={r.scheduled} currency={currency} />
              </td>
              <td className="text-right tabular-nums">
                <MoneyDisplay amount={r.previously_invoiced} currency={currency} />
              </td>
              <td className="text-right tabular-nums">{r.percent_complete ?? '-'}</td>
              <td
                className={`text-right tabular-nums ${isOverBilled(r) ? 'font-medium text-semantic-warning' : ''}`}
                data-over={isOverBilled(r) ? 'true' : 'false'}
              >
                <MoneyDisplay amount={r.balance_to_complete} currency={currency} />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}
