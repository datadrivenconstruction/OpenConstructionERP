/**
 * The e-invoice facts an outgoing invoice carries beyond its lines: what kind
 * of invoice it is (BT-3), the performance period (BG-14) and, on a final
 * invoice, the earlier invoices it deducts (BG-3 / BT-113). They live under
 * metadata.einvoice, which is where the e-invoice engine reads them.
 */

export type EInvoiceKind = 'invoice' | 'partial' | 'final' | 'credit';

/** BT-3 code per kind. A normal invoice stores no code: the engine defaults to 380. */
export const KIND_CODE: Record<Exclude<EInvoiceKind, 'invoice'>, string> = {
  partial: '875',
  final: '877',
  credit: '381',
};

const PARTIAL_CODES = new Set(['875', '326']);
// 877 is the final construction invoice; 876 (partial final) was written before and still reads as final.
const FINAL_CODES = new Set(['877', '876']);

export interface EInvoiceKindForm {
  einvoice_kind: EInvoiceKind;
  period_start: string;
  period_end: string;
  /** Numbers of the earlier invoices to deduct; null while untouched, meaning all candidates. */
  preceding_numbers: string[] | null;
}

export const EMPTY_KIND_FORM: EInvoiceKindForm = {
  einvoice_kind: 'invoice',
  period_start: '',
  period_end: '',
  preceding_numbers: null,
};

/** An earlier invoice that a final invoice may deduct. */
export interface EarlierInvoice {
  number: string;
  date: string;
  /** Gross amount as the server sent it, a decimal string. */
  gross: string;
}

interface EarlierSource {
  id: string;
  invoice_number?: string | null;
  invoice_date?: string | null;
  issue_date?: string | null;
  amount_total?: string | null;
  contact_id?: string | null;
  status?: string | null;
  metadata?: Record<string, unknown> | null;
}

function block(metadata: Record<string, unknown> | null | undefined): Record<string, unknown> {
  const e = metadata && typeof metadata === 'object' ? metadata.einvoice : undefined;
  return e && typeof e === 'object' ? (e as Record<string, unknown>) : {};
}

function text(value: unknown): string {
  return typeof value === 'string' ? value : '';
}

export function kindFromCode(code: string): EInvoiceKind {
  if (code === '381') return 'credit';
  if (FINAL_CODES.has(code)) return 'final';
  if (PARTIAL_CODES.has(code)) return 'partial';
  return 'invoice';
}

export function readKindForm(metadata: Record<string, unknown> | null | undefined): EInvoiceKindForm {
  const e = block(metadata);
  const prev = Array.isArray(e.preceding_invoices) ? (e.preceding_invoices as Record<string, unknown>[]) : [];
  const numbers = prev.filter((p) => text(p?.deducted_amount)).map((p) => text(p.number)).filter(Boolean);
  return {
    einvoice_kind: kindFromCode(text(e.type_code)),
    period_start: text(e.period_start),
    period_end: text(e.period_end),
    preceding_numbers: numbers.length > 0 ? numbers : null,
  };
}

/**
 * Earlier invoices of the same customer on the same project that a final
 * invoice can deduct: not the invoice itself, not a credit note, not another
 * final invoice, not cancelled.
 */
export function earlierInvoices(
  all: readonly EarlierSource[],
  selfId: string | null,
  contactId: string,
): EarlierInvoice[] {
  if (!contactId) return [];
  return all
    .filter((inv) => inv.id !== selfId && inv.contact_id === contactId)
    .filter((inv) => !['cancelled', 'rejected', 'void'].includes(inv.status ?? ''))
    .filter((inv) => {
      const kind = kindFromCode(text(block(inv.metadata).type_code));
      return kind === 'invoice' || kind === 'partial';
    })
    .filter((inv) => text(inv.invoice_number))
    .map((inv) => ({
      number: text(inv.invoice_number),
      date: (inv.invoice_date ?? inv.issue_date ?? '').split('T')[0] ?? '',
      gross: inv.amount_total ?? '0',
    }))
    .sort((a, b) => a.date.localeCompare(b.date) || a.number.localeCompare(b.number));
}

/** The candidates actually deducted: the untouched default is all of them. */
export function selectedEarlier(form: EInvoiceKindForm, candidates: readonly EarlierInvoice[]): EarlierInvoice[] {
  if (form.preceding_numbers === null) return [...candidates];
  const wanted = new Set(form.preceding_numbers);
  return candidates.filter((c) => wanted.has(c.number));
}

/** Merge the form into a copy of the stored metadata; every key not edited here survives. */
export function metadataWithKind(
  base: Record<string, unknown>,
  form: EInvoiceKindForm,
  candidates: readonly EarlierInvoice[],
  issued = false,
): Record<string, unknown> {
  const meta: Record<string, unknown> = { ...base };
  const e: Record<string, unknown> = { ...block(base) };
  delete e.type_code;
  delete e.period_start;
  delete e.period_end;
  delete e.preceding_invoices;
  if (form.einvoice_kind !== 'invoice') {
    // An issued invoice keeps the code it went out with (876, 326) while its kind is unchanged.
    const stored = text(block(base).type_code);
    e.type_code = issued && kindFromCode(stored) === form.einvoice_kind ? stored : KIND_CODE[form.einvoice_kind];
  }
  if (form.period_start) e.period_start = form.period_start;
  if (form.period_end) e.period_end = form.period_end;
  if (form.einvoice_kind === 'final') {
    const chosen = selectedEarlier(form, candidates);
    if (chosen.length > 0) {
      e.preceding_invoices = chosen.map((c) => ({
        number: c.number,
        ...(c.date ? { date: c.date } : {}),
        deducted_amount: c.gross,
      }));
    }
  }
  if (Object.keys(e).length > 0) meta.einvoice = e;
  else delete meta.einvoice;
  return meta;
}
