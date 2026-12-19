// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { apiGet, apiPost, type Page } from '@/shared/lib/api';
import { isDecimalString, subtractDecimalStrings, sumDecimalStrings } from '@/shared/lib/exactDecimal';

/** The slice of an invoice that settling it needs (InvoiceResponse on the wire). */
export interface SettleableInvoice {
  id: string;
  amount_total?: string | number | null;
  amount?: string | number | null;
  retention_amount?: string | number | null;
  currency_code?: string | null;
}

interface PaymentRow {
  amount: string;
  withholding_amount?: string | null;
  is_refund?: boolean;
}

function dec(value: unknown): string {
  const text = typeof value === 'number' ? String(value) : typeof value === 'string' ? value.trim() : '';
  return isDecimalString(text) ? text : '0';
}

function isNegative(value: string): boolean {
  return value.startsWith('-') && /[1-9]/.test(value);
}

function sub(left: string, right: string): string {
  return subtractDecimalStrings(left, right) ?? '0';
}

function minDec(a: string, b: string): string {
  return isNegative(sub(a, b)) ? a : b;
}

function atLeastZero(value: string): string {
  return isNegative(value) ? '0' : value;
}

/**
 * What is still to be settled on an invoice, split into cash and retainage.
 *
 * A payment row carries the cash paid and the retainage withheld beside it,
 * and both reduce what is still owed. The retainage still to hold back is the
 * invoice's own retention less what earlier payments already withheld, and it
 * never exceeds what is left. Worked in exact decimal strings: rounding to
 * cents here overpaid a three-decimal currency and paid a yen its fractions.
 */
export function remainingSettlement(
  invoice: SettleableInvoice,
  payments: PaymentRow[],
): { gross: string; cash: string; withheld: string } {
  const total = dec(invoice.amount_total ?? invoice.amount);
  const settled: string[] = [];
  const refunded: string[] = [];
  const withheldBefore: string[] = [];
  for (const p of payments) {
    if (p.is_refund) {
      refunded.push(dec(p.amount), dec(p.withholding_amount));
    } else {
      settled.push(dec(p.amount), dec(p.withholding_amount));
      withheldBefore.push(dec(p.withholding_amount));
    }
  }
  const net = sub(sumDecimalStrings(settled) ?? '0', sumDecimalStrings(refunded) ?? '0');
  const gross = atLeastZero(sub(total, net));
  const retentionLeft = atLeastZero(sub(dec(invoice.retention_amount), sumDecimalStrings(withheldBefore) ?? '0'));
  const withheld = minDec(gross, retentionLeft);
  return { gross, cash: sub(gross, withheld), withheld };
}

/**
 * Mark an invoice paid the way the ledger needs it: record the payment for
 * what is still open, then move the status.
 *
 * `/pay/` alone only changes the status. No payment row was written, so the
 * payments list, the cash flow and the statements stayed at zero for every
 * invoice closed with the row button. The payment goes through
 * `record-payment` (which holds back retainage), keyed on the invoice so a
 * second click, or a retry after `/pay/` failed, returns the payment already
 * made instead of paying twice. An invoice already settled in full by earlier
 * payments records nothing more.
 */
export async function settleAndMarkPaid(invoice: SettleableInvoice, paymentDate: string): Promise<void> {
  // Every earlier payment, not the first page of them: a short read would
  // leave part of the invoice looking open and pay it a second time.
  const payments: PaymentRow[] = [];
  for (;;) {
    const page = await apiGet<Page<PaymentRow>>(
      `/v1/finance/payments/?invoice_id=${encodeURIComponent(invoice.id)}&limit=100&offset=${payments.length}`,
    );
    const rows = page?.items ?? [];
    payments.push(...rows);
    if (rows.length === 0 || payments.length >= (page?.total ?? 0)) break;
  }
  const { gross, cash, withheld } = remainingSettlement(invoice, payments);
  if (isNegative(sub('0', gross))) {
    await apiPost(`/v1/finance/invoices/${encodeURIComponent(invoice.id)}/record-payment/`, {
      payment_date: paymentDate,
      amount: cash,
      withholding_amount: withheld,
      currency_code: invoice.currency_code || '',
      idempotency_key: `markpaid:${invoice.id}`,
    });
  }
  await apiPost(`/v1/finance/${encodeURIComponent(invoice.id)}/pay/`);
}
