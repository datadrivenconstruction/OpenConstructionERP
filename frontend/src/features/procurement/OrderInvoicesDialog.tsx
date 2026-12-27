// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { useTranslation } from 'react-i18next';
import { useQuery } from '@tanstack/react-query';
import { apiGet, getErrorMessage } from '@/shared/lib/api';
import { Badge } from '@/shared/ui/Badge';
import { DateDisplay } from '@/shared/ui/DateDisplay';
import { MoneyDisplay } from '@/shared/ui/MoneyDisplay';
import { WideModal } from '@/shared/ui/WideModal';

interface OrderInvoice {
  id: string;
  invoice_number: string;
  invoice_date: string | null;
  status: string;
  currency_code: string;
  net: string;
  tax: string;
  gross: string;
  is_credit_note: boolean;
  counted: boolean;
  not_counted_reason: 'draft' | 'cancelled' | 'other_currency' | null;
  override_reason: string | null;
}

export interface OrderInvoices {
  po_id: string;
  currency_code: string;
  ordered_net: string;
  approved_changes_net: string;
  revised_net: string;
  invoiced_net: string;
  remaining_net: string;
  over_by_net: string;
  other_currencies: { currency_code: string; net: string; count: number }[];
  items: OrderInvoice[];
}

/** The supplier invoices booked against one order: invoiced total, what is left, and what is not counted. */
export function OrderInvoicesDialog({
  poId,
  poNumber,
  onClose,
}: {
  poId: string;
  poNumber: string;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const { data, error, isLoading } = useQuery({
    queryKey: ['procurement-order-invoices', poId],
    queryFn: () => apiGet<OrderInvoices>(`/v1/procurement/${poId}/invoices/`),
  });

  const notCounted: Record<string, string> = {
    draft: t('procurement.po_invoice_draft', { defaultValue: 'Draft, not counted yet' }),
    cancelled: t('procurement.po_invoice_cancelled', { defaultValue: 'Cancelled, not counted' }),
    other_currency: t('procurement.po_invoice_other_currency', { defaultValue: 'Other currency, not added' }),
  };
  const over = data ? !/^-?0*(\.0*)?$/.test(data.over_by_net) : false;

  return (
    <WideModal
      open
      size="lg"
      onClose={onClose}
      title={t('procurement.po_invoices_title', { defaultValue: 'Invoices on order {{number}}', number: poNumber })}
    >
      {isLoading && <p className="text-sm text-content-tertiary">{t('common.loading', { defaultValue: 'Loading...' })}</p>}
      {!!error && (
        <p role="alert" className="text-sm text-semantic-error">
          {getErrorMessage(error)}
        </p>
      )}
      {data && (
        <div className="space-y-4">
          <dl className="grid grid-cols-2 gap-3 text-sm sm:grid-cols-4" data-testid="order-invoices-totals">
            {(
              [
                ['ordered_net', t('procurement.po_ordered_label', { defaultValue: 'Ordered' })],
                ['approved_changes_net', t('finance.commitment_approved_changes', { defaultValue: 'Approved changes' })],
                ['invoiced_net', t('finance.po_link_invoiced', { defaultValue: 'Invoiced to date' })],
                ['remaining_net', t('procurement.po_remaining_label', { defaultValue: 'Remaining' })],
              ] as const
            ).map(([field, label]) => (
              <div key={field} data-testid={`order-${field}`}>
                <dt className="text-xs text-content-tertiary">{label}</dt>
                <dd
                  className={`font-medium tabular-nums ${
                    over && field === 'remaining_net' ? 'text-semantic-error' : 'text-content-primary'
                  }`}
                >
                  <MoneyDisplay amount={data[field]} currency={data.currency_code} />
                </dd>
              </div>
            ))}
          </dl>
          <p className="text-xs text-content-tertiary">{t('finance.basis_net', { defaultValue: 'Net of VAT' })}</p>
          {over && (
            <p role="alert" className="text-sm text-semantic-error" data-testid="order-over">
              {t('procurement.po_invoiced_over', { defaultValue: 'Invoiced above the order value' })}{' '}
              <MoneyDisplay amount={data.over_by_net} currency={data.currency_code} />
            </p>
          )}
          {data.other_currencies.map((c) => (
            <p key={c.currency_code} className="text-xs text-content-secondary" data-testid="order-other-currency">
              {t('procurement.po_invoices_foreign', {
                defaultValue: 'Not added to the total, invoiced in {{currency}}:',
                currency: c.currency_code,
              })}{' '}
              <MoneyDisplay amount={c.net} currency={c.currency_code} />
            </p>
          ))}
          {data.items.length === 0 ? (
            <p className="text-sm text-content-tertiary">
              {t('procurement.po_invoices_none', { defaultValue: 'No invoices are booked against this order yet.' })}
            </p>
          ) : (
            <div className="overflow-x-auto">
              <table className="oe-table oe-table-compact w-full text-sm">
                <thead>
                  <tr>
                    <th className="text-left">{t('finance.invoice_number', { defaultValue: 'Invoice #' })}</th>
                    <th className="text-left">{t('common.date', { defaultValue: 'Date' })}</th>
                    <th className="text-left">{t('common.status', { defaultValue: 'Status' })}</th>
                    <th className="text-right">{t('procurement.po_invoice_net', { defaultValue: 'Net' })}</th>
                    <th className="text-right">{t('procurement.po_invoice_tax', { defaultValue: 'Tax' })}</th>
                    <th className="text-right">{t('procurement.po_invoice_gross', { defaultValue: 'Gross' })}</th>
                  </tr>
                </thead>
                <tbody>
                  {data.items.map((inv) => (
                    <tr key={inv.id} className={inv.counted ? undefined : 'text-content-tertiary'}>
                      <td>
                        <span>{inv.invoice_number}</span>
                        {inv.is_credit_note && (
                          <Badge variant="neutral" size="sm" className="ml-2">
                            {t('procurement.po_credit_note', { defaultValue: 'Credit note' })}
                          </Badge>
                        )}
                        {inv.override_reason && (
                          <span className="block text-xs text-content-secondary">
                            {t('procurement.po_invoice_override', {
                              defaultValue: 'Approved above the order: {{reason}}',
                              reason: inv.override_reason,
                            })}
                          </span>
                        )}
                      </td>
                      <td>
                        <DateDisplay value={inv.invoice_date} format="numeric" />
                      </td>
                      <td>
                        {t(`finance.status_${inv.status}`, { defaultValue: inv.status })}
                        {inv.not_counted_reason && (
                          <span className="block text-xs">{notCounted[inv.not_counted_reason]}</span>
                        )}
                      </td>
                      {(['net', 'tax', 'gross'] as const).map((field) => (
                        <td key={field} className="text-right tabular-nums">
                          <MoneyDisplay amount={inv[field]} currency={inv.currency_code} />
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}
    </WideModal>
  );
}
