// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

vi.mock('./api', () => ({ certifyClaim: vi.fn() }));

import { ApiError } from '@/shared/lib/api';
import * as api from './api';
import { useCertifyClaim } from './useCertifyClaim';

const certifyClaim = vi.mocked(api.certifyClaim);
const onCertified = vi.fn();
const onError = vi.fn();
const onReject = vi.fn();

function openValuation(choices: string[]) {
  return new ApiError(422, 'Unprocessable', {
    detail: {
      error: 'certified_valuation_open',
      message: 'No certified quantity is recorded for: A-01.',
      findings: [{ code: 'not_recorded', message: 'No certified quantity is recorded for: A-01.', line_ids: ['l1'] }],
      choices,
    },
  });
}

function Harness() {
  const { certify, dialog } = useCertifyClaim({ claimId: 'c1', onCertified, onError, onReject });
  return (
    <>
      <button onClick={certify}>go</button>
      {dialog}
    </>
  );
}

function start() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <Harness />
    </QueryClientProvider>,
  );
  fireEvent.click(screen.getByText('go'));
}

describe('useCertifyClaim', () => {
  beforeEach(() => vi.clearAllMocks());

  it('asks nothing when the quantities are recorded', async () => {
    certifyClaim.mockResolvedValue({} as never);
    start();
    await waitFor(() => expect(onCertified).toHaveBeenCalledTimes(1));
    expect(certifyClaim).toHaveBeenCalledWith('c1', undefined);
    expect(screen.queryByTestId('certify-basis-dialog')).toBeNull();
  });

  it('certifies the submitted quantities in one click', async () => {
    certifyClaim.mockRejectedValueOnce(openValuation(['submitted_quantities', 'amount']));
    certifyClaim.mockResolvedValueOnce({} as never);
    start();
    expect(await screen.findByText(/No certified quantity is recorded for: A-01/)).toBeTruthy();
    expect(onError).not.toHaveBeenCalled();
    fireEvent.click(screen.getByText('Certify the submitted quantities'));
    await waitFor(() => expect(onCertified).toHaveBeenCalledTimes(1));
    expect(certifyClaim).toHaveBeenLastCalledWith('c1', 'submitted_quantities');
    expect(screen.queryByTestId('certify-basis-dialog')).toBeNull();
  });

  it('offers only what would settle it', async () => {
    certifyClaim.mockRejectedValue(openValuation(['amount']));
    start();
    fireEvent.click(await screen.findByText('Certify by amount only'));
    expect(screen.queryByText('Certify the submitted quantities')).toBeNull();
    await waitFor(() => expect(certifyClaim).toHaveBeenLastCalledWith('c1', 'amount'));
  });

  it('offers to reject when a recorded quantity contradicts the bill', async () => {
    certifyClaim.mockRejectedValue(openValuation([]));
    start();
    fireEvent.click(await screen.findByText('Reject'));
    expect(onReject).toHaveBeenCalledTimes(1);
  });

  it('passes any other refusal on', async () => {
    const refusal = new ApiError(422, 'Unprocessable', { detail: { error: 'hakedis_not_ready' } });
    certifyClaim.mockRejectedValue(refusal);
    start();
    await waitFor(() => expect(onError).toHaveBeenCalledWith(refusal));
    expect(screen.queryByTestId('certify-basis-dialog')).toBeNull();
  });
});
