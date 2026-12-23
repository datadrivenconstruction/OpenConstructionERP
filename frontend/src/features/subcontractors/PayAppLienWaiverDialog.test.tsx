// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// <PayAppLienWaiverDialog>: the blocked-release banner, the notice that the form is the user's
// own, and the upload of that form with type, amount, date and pay application.

import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

vi.mock('./api', () => ({
  getPaymentReleaseCheck: vi.fn(),
  listPayAppLienWaivers: vi.fn(),
}));
vi.mock('@/stores/useToastStore', () => ({
  useToastStore: (sel: (s: { addToast: () => void }) => unknown) => sel({ addToast: () => undefined }),
}));

import * as api from './api';
import type { PaymentApplication } from './api';
import { PayAppLienWaiverDialog } from './PayAppLienWaiverDialog';

const payment = {
  id: 'pa-1',
  agreement_id: 'ag-1',
  application_number: 'PA-1',
  period_end: '2026-04-30',
  net_amount: '1800.00',
  currency: 'USD',
  status: 'foreman_approved',
} as PaymentApplication;

function open(over: Partial<PaymentApplication> = {}) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <PayAppLienWaiverDialog payment={{ ...payment, ...over }} onClose={() => undefined} />
    </QueryClientProvider>,
  );
}

function check(blocked: boolean) {
  vi.mocked(api.getPaymentReleaseCheck).mockResolvedValue({
    payment_application_id: 'pa-1',
    subcontractor_id: 's-1',
    waiver_required: blocked,
    blocked,
    reasons: blocked ? ['missing_waiver'] : [],
  });
}

describe('PayAppLienWaiverDialog', () => {
  beforeEach(() => {
    vi.mocked(api.listPayAppLienWaivers).mockResolvedValue([]);
  });
  afterEach(() => vi.unstubAllGlobals());

  it('shows the blocked banner and says the form is the user\'s own', async () => {
    check(true);
    open();
    await waitFor(() => expect(screen.getByTestId('lien-waiver-blocked')).toBeTruthy());
    expect(screen.getByTestId('lien-waiver-blocked').textContent).toContain('No lien waiver is on file.');
    expect(screen.getByTestId('lien-waiver-own-form')).toBeTruthy();
    expect(screen.queryByTestId('lien-waiver-form')).toBeNull();
    expect(screen.queryByTestId('lien-waiver-neutral')).toBeNull();
    expect(document.body.textContent).not.toMatch(/statut/i);
  });

  it('claims no held release on an application already paid', async () => {
    check(true);
    open({ status: 'paid' });
    await waitFor(() => expect(api.getPaymentReleaseCheck).toHaveBeenCalled());
    await screen.findByText('None filed yet.');
    expect(screen.queryByTestId('lien-waiver-blocked')).toBeNull();
    expect(screen.getByTestId('lien-waiver-file').getAttribute('accept')).toBe(
      '.pdf,.png,.jpg,.jpeg,.gif,.webp,.zip,.docx,.xlsx,.doc,.xls,.xml',
    );
  });

  it('uploads the user form with type, amount, date and pay application', async () => {
    check(false);
    const fetchMock = vi.fn().mockResolvedValue({ ok: true });
    vi.stubGlobal('fetch', fetchMock);
    open();
    await waitFor(() => expect(screen.getByTestId('lien-waiver-clear')).toBeTruthy());
    fireEvent.change(screen.getByTestId('lien-waiver-type'), { target: { value: 'unconditional_final' } });
    fireEvent.change(screen.getByTestId('lien-waiver-file'), {
      target: { files: [new File(['%PDF'], 'my-form.pdf', { type: 'application/pdf' })] },
    });
    fireEvent.click(screen.getByTestId('lien-waiver-upload'));
    await waitFor(() => expect(fetchMock).toHaveBeenCalled());
    const [url, init] = fetchMock.mock.calls[0] as [string, { body: FormData }];
    expect(url).toContain('/v1/subcontractors/subcontractors/s-1/lien-waivers/upload');
    expect(init.body.get('waiver_type')).toBe('unconditional_final');
    expect(init.body.get('amount')).toBe('1800.00');
    expect(init.body.get('through_date')).toBe('2026-04-30');
    expect(init.body.get('payment_application_id')).toBe('pa-1');
    expect((init.body.get('file') as File).name).toBe('my-form.pdf');
  });
});
