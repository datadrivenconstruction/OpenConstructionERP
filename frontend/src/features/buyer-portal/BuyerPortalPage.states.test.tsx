import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';

vi.mock('react-router-dom', async () => {
  const actual = await vi.importActual<typeof import('react-router-dom')>('react-router-dom');
  return { ...actual, useNavigate: () => vi.fn(), useParams: () => ({ token: 'tok' }) };
});

vi.mock('./api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('./api')>();
  return { ...actual, fetchPortalOverview: vi.fn(), contactPortalAgent: vi.fn() };
});

import { fetchPortalOverview, contactPortalAgent } from './api';
import type { PortalOverviewResponse } from './api';
import { BuyerPortalPage } from './BuyerPortalPage';

const overview: PortalOverviewResponse = {
  buyer_id: 'b1',
  buyer_full_name: 'A Buyer',
  buyer_email: 'b@example.com',
  buyer_language: '',
  development_name: 'Riverside',
  reservation: null,
  sales_contract: null,
  payment_schedule_total: '100',
  payment_schedule_paid: '0',
  payment_schedule_outstanding: '100',
  payment_schedule_currency: 'EUR',
  instalments: [
    {
      id: 'i1', sequence: 1, milestone_label: 'Signing', due_date: '2026-06-30', amount: '100',
      amount_paid: '0', amount_outstanding: '100', status: 'due', paid_at: null, currency: 'EUR',
    },
  ],
  documents: [],
  kyc_requests: [],
};

function renderPage() {
  return render(
    <MemoryRouter>
      <BuyerPortalPage />
    </MemoryRouter>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(fetchPortalOverview).mockResolvedValue(overview);
});

describe('BuyerPortalPage states', () => {
  it('shows an error when sending a message fails', async () => {
    vi.mocked(contactPortalAgent).mockRejectedValue(new Error('boom'));
    renderPage();
    fireEvent.change(await screen.findByTestId('contact-message'), { target: { value: 'Hello' } });
    fireEvent.click(screen.getByTestId('contact-submit'));
    expect(await screen.findByTestId('contact-error')).toBeTruthy();
    expect(screen.queryByTestId('contact-sent')).toBeNull();
  });

  it('opens instalment details from the keyboard', async () => {
    renderPage();
    await screen.findByTestId('payments-section');
    const row = document.querySelector('tbody tr') as HTMLElement;
    expect(row.getAttribute('tabindex')).toBe('0');
    fireEvent.keyDown(row, { key: 'Enter' });
    await waitFor(() => expect(screen.getByTestId('instalment-detail-drawer')).toBeTruthy());
  });

  it('renders no beta banner', async () => {
    renderPage();
    await screen.findByTestId('payments-section');
    expect(document.querySelector('[data-testid="beta-banner-buyer-portal"]')).toBeNull();
  });
});
