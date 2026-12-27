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

function reductionRefusal(message = 'Below the submitted one on: A-01.') {
  const figures = { submitted: '1000', certified: '600', difference: '-400' };
  return new ApiError(422, 'Unprocessable', {
    detail: {
      error: 'certified_valuation_open',
      findings: [{ code: 'reduction_reason_required', message }],
      choices: [],
      reduction: {
        basis: 'submitted_quantities',
        currency: 'EUR',
        lines: [{ line_id: 'l1', label: 'A-01', unit: 'm3', submitted_qty: '10', certified_qty: '6', ...figures }],
        totals: { gross_amount: figures, retention_amount: figures, net_due: figures },
      },
    },
  });
}

describe('useCertifyClaim', () => {
  beforeEach(() => vi.clearAllMocks());

  it('asks nothing when the quantities are recorded', async () => {
    certifyClaim.mockResolvedValue({} as never);
    start();
    await waitFor(() => expect(onCertified).toHaveBeenCalledTimes(1));
    expect(certifyClaim).toHaveBeenCalledWith('c1', undefined, undefined);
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
    expect(certifyClaim).toHaveBeenLastCalledWith('c1', 'submitted_quantities', undefined);
    expect(screen.queryByTestId('certify-basis-dialog')).toBeNull();
  });

  it('offers only what would settle it', async () => {
    certifyClaim.mockRejectedValue(openValuation(['amount']));
    start();
    fireEvent.click(await screen.findByText('Certify by amount only'));
    expect(screen.queryByText('Certify the submitted quantities')).toBeNull();
    await waitFor(() => expect(certifyClaim).toHaveBeenLastCalledWith('c1', 'amount', undefined));
  });

  it('offers to reject when a recorded quantity contradicts the bill', async () => {
    certifyClaim.mockRejectedValue(openValuation([]));
    start();
    fireEvent.click(await screen.findByText('Reject'));
    expect(onReject).toHaveBeenCalledTimes(1);
  });

  it('shows submitted, certified and difference, and asks why before it certifies less', async () => {
    certifyClaim.mockRejectedValueOnce(reductionRefusal());
    certifyClaim.mockResolvedValueOnce({} as never);
    start();
    const table = await screen.findByTestId('certify-reduction-table');
    expect(table.textContent).toContain('10 m3');
    expect(table.textContent).toContain('6 m3');
    expect(table.textContent).toContain('400');
    expect(screen.queryByText('Reject')).toBeNull();
    const confirm = screen.getByRole('button', { name: 'Certify the reduced amount' });
    expect(confirm).toHaveProperty('disabled', true);
    fireEvent.change(screen.getByLabelText('Reason for the reduction'), { target: { value: ' Rework on axis B ' } });
    fireEvent.click(confirm);
    await waitFor(() => expect(onCertified).toHaveBeenCalledTimes(1));
    expect(certifyClaim).toHaveBeenLastCalledWith('c1', 'submitted_quantities', 'Rework on axis B');
  });

  it.each([
    {
      name: 'another error',
      failure: new ApiError(500, 'Server error', { detail: 'down' }),
      answered: () => expect(onError).toHaveBeenCalledTimes(1),
    },
    {
      name: 'a repeated refusal',
      failure: reductionRefusal('Still below.'),
      answered: () => expect(screen.queryByText('Still below.')).not.toBeNull(),
    },
  ])('keeps the dialog and the typed reason after $name', async ({ failure, answered }) => {
    certifyClaim.mockRejectedValueOnce(reductionRefusal());
    certifyClaim.mockRejectedValueOnce(failure);
    certifyClaim.mockResolvedValueOnce({} as never);
    start();
    fireEvent.change(await screen.findByLabelText('Reason for the reduction'), { target: { value: 'Rework' } });
    fireEvent.click(screen.getByRole('button', { name: 'Certify the reduced amount' }));
    await waitFor(answered);
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Certify the reduced amount' })).toHaveProperty('disabled', false),
    );
    expect(screen.getByLabelText('Reason for the reduction')).toHaveProperty('value', 'Rework');
    fireEvent.click(screen.getByRole('button', { name: 'Certify the reduced amount' }));
    await waitFor(() => expect(onCertified).toHaveBeenCalledTimes(1));
    expect(certifyClaim).toHaveBeenLastCalledWith('c1', 'submitted_quantities', 'Rework');
  });

  it('starts with an empty reason after the dialog was closed', async () => {
    certifyClaim.mockRejectedValue(reductionRefusal());
    start();
    fireEvent.change(await screen.findByLabelText('Reason for the reduction'), { target: { value: 'Rework' } });
    fireEvent.keyDown(document, { key: 'Escape' });
    await waitFor(() => expect(screen.queryByTestId('certify-basis-dialog')).toBeNull());
    fireEvent.click(screen.getByText('go'));
    expect(await screen.findByLabelText('Reason for the reduction')).toHaveProperty('value', '');
  });

  it('passes any other refusal on', async () => {
    const refusal = new ApiError(422, 'Unprocessable', { detail: { error: 'hakedis_not_ready' } });
    certifyClaim.mockRejectedValue(refusal);
    start();
    await waitFor(() => expect(onError).toHaveBeenCalledWith(refusal));
    expect(screen.queryByTestId('certify-basis-dialog')).toBeNull();
  });
});
