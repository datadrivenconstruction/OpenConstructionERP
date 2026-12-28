// DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction

import { render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import i18next from 'i18next';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const mocks = vi.hoisted(() => ({ get: vi.fn(), allowed: vi.fn() }));

vi.mock('./sovBreakdownApi', async (original) => ({
  ...(await original<typeof import('./sovBreakdownApi')>()),
  getBreakdown: mocks.get,
}));
vi.mock('@/shared/lib/permissionGates', async (original) => ({
  ...(await original<typeof import('@/shared/lib/permissionGates')>()),
  useHasPermission: mocks.allowed,
}));

import { ApiError } from '@/shared/lib/api';
import { ClaimLineSources } from './ClaimLineSources';
import { SovBreakdownPanel } from './SovBreakdownPanel';
import type { ContractLine } from './api';
import { breakdownErrorText } from './sovBreakdownText';

const data = {
  currency: 'EUR',
  can_edit: true,
  contract_sum: '1',
  scheduled_total: '1',
  lines: [],
  findings: [],
};

function open() {
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <SovBreakdownPanel contractId="c-1" projectId="p-1" />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  mocks.get.mockResolvedValue(data);
  mocks.allowed.mockReturnValue(true);
});

describe('SovBreakdownPanel', () => {
  it('says it is loading, then offers the mapping', async () => {
    open();
    expect(screen.getByRole('status')).toHaveTextContent('Loading');
    expect(await screen.findByRole('button', { name: 'Map lines to the BOQ' })).toBeInTheDocument();
    expect(mocks.allowed).toHaveBeenCalledWith('contracts.update');
  });

  it('shows no totals or warnings until a line is mapped', async () => {
    mocks.get.mockResolvedValue({ ...data, lines: [{ sources: [] }], findings: [{ code: 'x' }] });
    open();
    expect(await screen.findByTestId('breakdown-panel')).not.toHaveTextContent('Contract sum to date');
  });

  it('is not there for a reader of a contract that does not use it', async () => {
    mocks.allowed.mockReturnValue(false);
    open();
    await waitFor(() => expect(screen.queryByRole('status')).toBeNull());
    expect(screen.queryByTestId('breakdown-panel')).toBeNull();
  });

  it('shows a mapped contract to a reader, without the button', async () => {
    mocks.allowed.mockReturnValue(false);
    mocks.get.mockResolvedValue({ ...data, lines: [{ sources: [{}] }] });
    open();
    expect(await screen.findByTestId('breakdown-panel')).toHaveTextContent('Contract sum to date');
    expect(screen.queryByRole('button', { name: 'Map lines to the BOQ' })).toBeNull();
  });
});

describe('breakdownErrorText', () => {
  it.each([
    'breakdown_preview_stale',
    'breakdown_mapping_moved',
    'breakdown_blocked',
    'breakdown_boq_not_found',
    'breakdown_file_unreadable',
    'line_in_payment_breakdown',
    'position_on_another_line',
    'claim_sources_moved',
    'claim_line_position_missing',
    'contract_closed',
    'contract_lines_frozen',
  ])('has its own words for %s', (error) => {
    const params = { ordinal: '1.2', line: 'A', ordinals: '1.1' };
    const text = breakdownErrorText(i18next.t, new ApiError(409, 'Conflict', { detail: { error, message: 'RAW', params } }));
    expect(text).not.toContain('RAW');
    expect(text).not.toContain('{{');
    expect(text.length).toBeGreaterThan(10);
  });
});

describe('ClaimLineSources', () => {
  it('names the readings a claim line was billed from, and nothing for a claim without any', () => {
    const source = { boq_position_id: 'p', ordinal: '1.2', amount: '150.0000', percent: '40.0000' };
    const contractLines = [{ id: 'l-1', code: 'A' } as ContractLine];
    const { rerender, container } = render(
      <ClaimLineSources
        metadata={{ line_sources: { 'l-1': { percent: '64.0000', sources: [source] } } }}
        contractLines={contractLines}
      />,
    );
    expect(screen.getByTestId('claim-line-sources')).toHaveTextContent(/A 64.*1\.2 150 · 40/);
    rerender(<ClaimLineSources metadata={{}} contractLines={contractLines} />);
    expect(container).toBeEmptyDOMElement();
  });
});
