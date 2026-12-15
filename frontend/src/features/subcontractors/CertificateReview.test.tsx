// A certificate is awaiting review until a permitted member verifies it; others only see the state.

import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

import { useAuthStore } from '@/stores/useAuthStore';

vi.mock('@/stores/useToastStore', () => ({
  useToastStore: (sel: (s: { addToast: () => void }) => unknown) => sel({ addToast: vi.fn() }),
}));

vi.mock('./api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('./api')>();
  return { ...actual, verifyCertificate: vi.fn().mockResolvedValue({}), unverifyCertificate: vi.fn() };
});

import { CertificateReview } from './CertificateReview';
import * as api from './api';

const cert = {
  id: 'c-1',
  cert_type: 'insurance',
  status: 'valid',
  review_status: 'awaiting_review',
  valid_until: '2027-06-01',
  metadata: { source_document_id: 'd-1' },
} as unknown as api.Certificate;

function wrap(shown: api.Certificate = cert) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <CertificateReview cert={shown} label="Insurance" />
    </QueryClientProvider>,
  );
}

describe('CertificateReview', () => {
  beforeEach(() => vi.clearAllMocks());

  it('lets a manager verify an awaiting certificate', async () => {
    useAuthStore.setState({ userRole: 'manager' });
    wrap();
    expect(screen.getByTestId('certificate-review-status').textContent).toBe('Awaiting review');
    fireEvent.click(screen.getByText('Mark as verified'));
    await waitFor(() => expect(api.verifyCertificate).toHaveBeenCalledWith('c-1'));
  });

  it('shows an editor the verify action disabled, with the reason', () => {
    useAuthStore.setState({ userRole: 'editor' });
    wrap();
    const btn = screen.getByText('Mark as verified').closest('button')!;
    expect(btn).toBeDisabled();
    expect(btn).toHaveAttribute('title', 'Only a manager or administrator can do this.');
  });

  it('follows the shared role aliases: an owner can verify', () => {
    useAuthStore.setState({ userRole: 'owner' });
    wrap();
    expect(screen.getByText('Mark as verified').closest('button')).toBeEnabled();
  });

  it('opens the file a bidder sent through its tender link', () => {
    useAuthStore.setState({ userRole: 'manager' });
    wrap({ ...cert, metadata: { source: 'bid_portal', bid_file_id: 'f-1' } } as api.Certificate);
    expect(screen.getByText('Open file')).toBeTruthy();
  });
});
