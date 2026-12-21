// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// <PayAppLienWaiverDialog>: the blocked-release banner, the state form for a US state that
// prescribes one, the neutral request elsewhere, and the filed list.

import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

vi.mock('./api', () => ({
  getPaymentReleaseCheck: vi.fn(),
  getLienWaiverRequest: vi.fn(),
  listPayAppLienWaivers: vi.fn(),
}));
vi.mock('@/stores/useToastStore', () => ({
  useToastStore: (sel: (s: { addToast: () => void }) => unknown) => sel({ addToast: () => undefined }),
}));

import * as api from './api';
import type { LienWaiverRequest, PaymentApplication } from './api';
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

function req(over: Partial<LienWaiverRequest>): LienWaiverRequest {
  return {
    subcontractor_id: 's-1',
    waiver_type: 'conditional_partial',
    conditional: true,
    final: false,
    state: null,
    mandate: 'none',
    statute_reference: null,
    form_section: null,
    wording: null,
    fields: {},
    warnings: [],
    ...over,
  };
}

function open() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <PayAppLienWaiverDialog payment={payment} onClose={() => undefined} />
    </QueryClientProvider>,
  );
}

describe('PayAppLienWaiverDialog', () => {
  beforeEach(() => {
    vi.mocked(api.listPayAppLienWaivers).mockResolvedValue([]);
  });

  it('shows the blocked banner with the reason and the state form for California', async () => {
    vi.mocked(api.getPaymentReleaseCheck).mockResolvedValue({
      payment_application_id: 'pa-1',
      waiver_required: true,
      blocked: true,
      reasons: ['missing_waiver'],
    });
    vi.mocked(api.getLienWaiverRequest).mockResolvedValue(
      req({ state: 'CA', mandate: 'statutory_form', statute_reference: 'Cal. Civ. Code 8120-8138', form_section: '8132', warnings: ['statutory_wording_not_loaded'] }),
    );
    open();
    await waitFor(() => expect(screen.getByTestId('lien-waiver-blocked')).toBeTruthy());
    expect(screen.getByTestId('lien-waiver-blocked').textContent).toContain('No lien waiver is on file.');
    await waitFor(() => expect(screen.getByTestId('lien-waiver-form').textContent).toContain('8132'));
  });

  it('offers the neutral request and no banner outside a state that prescribes a form', async () => {
    vi.mocked(api.getPaymentReleaseCheck).mockResolvedValue({
      payment_application_id: 'pa-1',
      waiver_required: false,
      blocked: false,
      reasons: [],
    });
    vi.mocked(api.getLienWaiverRequest).mockResolvedValue(req({ state: null }));
    open();
    await waitFor(() => expect(screen.getByTestId('lien-waiver-neutral')).toBeTruthy());
    expect(screen.queryByTestId('lien-waiver-blocked')).toBeNull();
    await waitFor(() => expect(screen.getByTestId('lien-waiver-clear')).toBeTruthy());
  });
});
