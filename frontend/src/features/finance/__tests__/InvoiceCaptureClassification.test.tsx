// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Inbox review: supplier from Contacts with tax ID prefill and create-contact fallback,
 * category, cost line suggestions, one-click default chart. Attachments and category
 * select on their own.
 *
 * Run:  npx vitest run src/features/finance/__tests__/InvoiceCaptureClassification.test.tsx --maxWorkers=1
 */

import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

const api = vi.hoisted(() => ({ apiGet: vi.fn(), apiPost: vi.fn(), apiPatch: vi.fn() }));

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, opts?: Record<string, unknown>) => {
      let s = String(opts?.defaultValue ?? key);
      for (const [k, v] of Object.entries(opts ?? {})) s = s.replace(`{{${k}}}`, String(v));
      return s;
    },
    i18n: { language: 'en' },
  }),
  initReactI18next: { type: '3rdParty', init: () => {} },
}));
vi.mock('@/shared/lib/api', () => ({
  apiGet: api.apiGet,
  apiPost: api.apiPost,
  apiPatch: api.apiPatch,
  apiPut: vi.fn(),
  API_BASE: '/api',
  getAuthToken: () => '',
  extractErrorMessageFromBody: () => null,
  downloadWithAuth: vi.fn(),
}));
vi.mock('../InvoiceInboxOrderLink', () => ({
  InvoiceInboxOrderLink: () => null,
  hasOrderMismatch: () => false,
}));

import { InvoiceInboxTab } from '../InvoiceInboxTab';
import { InvoiceCategorySelect, InvoiceDocuments, INVOICE_CATEGORIES } from '../InvoiceClassification';

function capture(over: Record<string, unknown> = {}) {
  return {
    id: 'c1',
    project_id: 'p1',
    status: 'captured',
    doc_kind: 'invoice',
    original_filename: 'a.pdf',
    has_document: false,
    supplier_name: 'Lone Star Steel',
    supplier_tax_id: null,
    supplier_contact_id: null,
    category: null,
    posted_invoice_id: null,
    po_reference: null,
    purchase_order_id: null,
    invoice_number: 'INV-77',
    invoice_date: '2026-10-01',
    due_date: null,
    currency_code: 'USD',
    amount_net: '1000.00',
    amount_tax: '82.50',
    amount_gross: '1082.50',
    line_items: [],
    extraction_engine: 'manual',
    field_confidence: {},
    booking_expense_account: null,
    booking_tax_account: null,
    booking_payable_account: null,
    booking_cost_code: null,
    approver_id: null,
    approved_at: null,
    rejected_reason: null,
    queried_note: null,
    posted_at: null,
    posted_transaction_ref: null,
    archive_hash: null,
    retention_until: null,
    created_at: '2026-10-01T00:00:00Z',
    updated_at: '2026-10-01T00:00:00Z',
    validation: [],
    booking_proposal: null,
    ...over,
  };
}

function mount(over: Record<string, unknown> = {}) {
  const row = capture(over);
  api.apiGet.mockImplementation(async (url: string) => {
    if (url.includes('/audit')) return { items: [], total: 0 };
    if (url.includes('/gaap/accounts')) return { items: [], total: 0 };
    if (url.includes('/spine/lines/')) return [{ id: 'l1', code: '03.10', description: 'Concrete works' }];
    if (url.includes('/finance/inbox/c1')) return row;
    return { items: [row], total: 1 };
  });
  api.apiPost.mockResolvedValue({});
  api.apiPatch.mockResolvedValue(row);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <InvoiceInboxTab projectId="p1" />
    </QueryClientProvider>,
  );
}

async function openReview() {
  fireEvent.click(await screen.findByRole('button', { name: 'Review' }));
  await screen.findByText('Invoice fields');
}

describe('inbox review classification', () => {
  beforeEach(() => {
    api.apiGet.mockReset();
    api.apiPost.mockReset();
    api.apiPatch.mockReset();
  });

  it('fills the open form with what the AI read', async () => {
    mount({ po_reference: null });
    await openReview();
    expect(screen.queryByDisplayValue('PO-4711')).toBeNull();
    api.apiPost.mockResolvedValue(capture({ po_reference: 'PO-4711' }));
    fireEvent.click(screen.getByRole('button', { name: 'AI fill blanks' }));
    expect(await screen.findByDisplayValue('PO-4711')).toBeTruthy();
    expect(screen.getByDisplayValue('INV-77')).toBeTruthy();
  });

  it('offers to create a contact for a free-text supplier and links the new one', async () => {
    mount({ supplier_tax_id: '75-1234567' });
    await openReview();
    fireEvent.click(await screen.findByRole('button', { name: 'Create contact' }));
    await waitFor(() =>
      expect(api.apiPost).toHaveBeenCalledWith('/v1/contacts/', {
        contact_type: 'supplier',
        company_name: 'Lone Star Steel',
        vat_number: '75-1234567',
      }),
    );
  });

  it('saves the chosen category with the draft', async () => {
    mount();
    await openReview();
    fireEvent.change(screen.getByTestId('invoice-category-select'), { target: { value: 'equipment' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() =>
      expect(api.apiPatch).toHaveBeenCalledWith(
        '/v1/finance/inbox/c1',
        expect.objectContaining({ category: 'equipment', supplier_contact_id: null }),
      ),
    );
  });

  it('suggests the project cost lines for the cost code', async () => {
    mount();
    await openReview();
    await waitFor(() => expect(document.querySelector('#inbox-cost-lines option[value="03.10"]')).not.toBeNull());
  });

  it('seeds the default chart in one click when none exists', async () => {
    mount();
    await openReview();
    fireEvent.click(await screen.findByTestId('inbox-seed-chart'));
    await waitFor(() =>
      expect(api.apiPost).toHaveBeenCalledWith('/v1/finance/gaap/accounts/seed-defaults?project_id=p1'),
    );
  });

  it('shows each booking rationale line through its translation key', async () => {
    mount({
      booking_proposal: {
        expense_account: null,
        tax_account: null,
        payable_account: null,
        cost_code: null,
        confidence: 0.5,
        rationale: ['Credit to 2000 Accounts Payable.'],
        rationale_keys: [{ key: 'finance.inbox.why_credit', params: { account: '2000 Accounts Payable' } }],
      },
    });
    await openReview();
    expect(await screen.findByText('Credit to 2000 Accounts Payable.')).toBeTruthy();
  });

  it('tells an approved capture that its invoice is in the list', async () => {
    mount({ status: 'approved', posted_invoice_id: 'inv-1' });
    await openReview();
    expect(await screen.findByTestId('inbox-invoice-created')).toBeTruthy();
  });
});

describe('invoice category and documents', () => {
  it('lists the four neutral categories plus the empty entry', () => {
    render(<InvoiceCategorySelect value="" onChange={() => undefined} />);
    const values = Array.from(screen.getByTestId('invoice-category-select').querySelectorAll('option')).map(
      (o) => (o as HTMLOptionElement).value,
    );
    expect(values).toEqual(['', ...INVOICE_CATEGORIES]);
  });

  it('shows attached documents by name and detaches one', async () => {
    api.apiGet.mockImplementation(async (url: string) => ({ id: url.split('/').pop(), name: `scan-${url.split('/').pop()}.pdf` }));
    const onChange = vi.fn();
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <InvoiceDocuments projectId="p1" value={['d1', 'd2']} onChange={onChange} />
      </QueryClientProvider>,
    );
    expect(await screen.findByText('scan-d1.pdf')).toBeTruthy();
    fireEvent.click(screen.getAllByRole('button', { name: 'Detach document' })[0]!);
    expect(onChange).toHaveBeenCalledWith(['d2']);
  });
});
