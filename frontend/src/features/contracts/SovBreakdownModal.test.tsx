// DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction

import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const api = vi.hoisted(() => ({ get: vi.fn(), preview: vi.fn(), apply: vi.fn(), suggest: vi.fn() }));

const shared = vi.hoisted(() => ({ apiGet: vi.fn() }));

vi.mock('@/shared/lib/api', async (original) => ({
  ...(await original<typeof import('@/shared/lib/api')>()),
  apiGet: shared.apiGet,
}));
vi.mock('./sovBreakdownApi', async (original) => ({
  ...(await original<typeof import('./sovBreakdownApi')>()),
  getBreakdownWithPositions: api.get,
  previewBreakdown: api.preview,
  applyBreakdown: api.apply,
  suggestBreakdown: api.suggest,
}));

import { SovBreakdownModal, addShares, mergeDraft } from './SovBreakdownModal';

const line = (id: string, code: string, extra = {}) => ({
  id,
  code,
  description: `Payment ${code}`,
  total_value: '500.0000',
  mapped_amount: '0',
  manual: false,
  changed: false,
  is_new: false,
  billed_on: [],
  adjusts: '',
  in_breakdown: false,
  sources: [],
  ...extra,
});
const breakdown = (extra = {}) => ({
  currency: 'EUR',
  bill_currency: 'EUR',
  can_edit: true,
  can_add_lines: false,
  contract_sum: '1000.0000',
  scheduled_total: '1000.0000',
  difference: '0.0000',
  lines: [line('a', 'A'), line('b', 'B')],
  findings: [],
  changed_lines: 0,
  can_apply: false,
  fingerprint: '',
  mapping_hash: 'opened',
  positions: ['1.1', '1.2'].map((ordinal) => ({
    id: `p${ordinal}`,
    boq_id: 'boq-1',
    ordinal,
    description: `Item ${ordinal}`,
    section: '',
    unit: 'm2',
    quantity: '1',
    total: '100.0000',
  })),
  ...extra,
});

function open() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <SovBreakdownModal contractId="c-1" projectId="proj-1" onClose={() => {}} />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  shared.apiGet.mockResolvedValue([{ id: 'boq-1', name: 'Bill' }]);
  api.get.mockResolvedValue(breakdown());
  api.preview.mockResolvedValue(
    breakdown({
      lines: [line('a', 'A', { changed: true }), line('b', 'B')],
      changed_lines: 1,
      can_apply: true,
      fingerprint: 'f'.repeat(64),
    }),
  );
  api.apply.mockResolvedValue(breakdown());
});

describe('shares', () => {
  it('gives the first line the whole position and asks for the share of a second', () => {
    const first = addShares([], 'a', ['p1']);
    expect(first).toEqual([{ line: 'a', boq_position_id: 'p1', basis: 'rest', value: null }]);
    expect(addShares(first, 'b', ['p1'])[1]).toMatchObject({ line: 'b', basis: 'percent' });
    expect(addShares(first, 'a', ['p1'])).toEqual(first);
  });

  it('lets an import replace the positions it names and nothing else', () => {
    const own = addShares([], 'a', ['p1', 'p2']);
    const draft = addShares([], 'b', ['p2']);
    expect(mergeDraft(own, draft).map((row) => [row.line, row.boq_position_id])).toEqual([
      ['a', 'p1'],
      ['b', 'p2'],
    ]);
  });
});

describe('SovBreakdownModal', () => {
  it('writes only what was checked, and asks for a new check after an edit', async () => {
    open();
    fireEvent.click(await screen.findByLabelText('1.1'));
    fireEvent.click(screen.getByLabelText('1.2'));
    fireEvent.change(screen.getByLabelText('Payment line'), { target: { value: 'a' } });
    fireEvent.click(screen.getByRole('button', { name: /Add ticked positions/ }));

    const apply = screen.getByRole('button', { name: 'Apply' });
    expect(apply).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: 'Check' }));
    await screen.findByTestId('breakdown-preview');
    expect(apply).toBeEnabled();

    fireEvent.click(screen.getByRole('button', { name: 'Remove 1.2' }));
    expect(apply).toBeDisabled();
    expect(screen.queryByTestId('breakdown-preview')).toBeNull();

    fireEvent.click(screen.getByRole('button', { name: 'Check' }));
    await screen.findByTestId('breakdown-preview');
    fireEvent.click(apply);
    await waitFor(() => expect(api.apply).toHaveBeenCalledTimes(1));
    const [, payload, fingerprint] = api.apply.mock.calls[0]!;
    expect(payload.rows).toEqual([{ line: 'a', boq_position_id: 'p1.1', basis: 'rest', value: null }]);
    expect(fingerprint).toBe('f'.repeat(64));
  });

  it('says it is loading, and sends the mapping it opened with', async () => {
    open();
    expect(screen.getByRole('status')).toHaveTextContent('Loading');
    await screen.findByLabelText('1.1');
    fireEvent.click(screen.getByRole('button', { name: 'Check' }));
    await waitFor(() => expect(api.preview).toHaveBeenCalledTimes(1));
    expect(api.preview.mock.calls[0]![1].mapping_hash).toBe('opened');
  });

  it('does not bring back a "not measured" tick a person removed', async () => {
    shared.apiGet.mockResolvedValue([
      { id: 'boq-1', name: 'Bill' },
      { id: 'boq-2', name: 'Extras' },
    ]);
    const lines = [line('a', 'A', { manual: true }), line('b', 'B')];
    api.get.mockImplementation(() => Promise.resolve(breakdown({ lines })));
    open();
    const [tick] = await screen.findAllByLabelText(/Not measured from the BOQ/);
    expect(tick).toBeChecked();
    fireEvent.click(tick!);
    fireEvent.change(screen.getByLabelText('BOQ'), { target: { value: 'boq-2' } });
    await waitFor(() => expect(api.get).toHaveBeenCalledTimes(2));
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(screen.getAllByLabelText(/Not measured from the BOQ/)[0]).not.toBeChecked();
  });

  it('offers new lines on a draft contract only', async () => {
    open();
    await screen.findByLabelText('1.1');
    expect(screen.queryByRole('button', { name: 'Add line' })).toBeNull();
  });
});
