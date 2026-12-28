// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// The RFQ editor must let the user change the header, the scope lines and the
// contacts the RFQ goes to. Lines are editable on a draft only; invitees stay
// editable after the RFQ is out.

import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, waitFor, within, cleanup, fireEvent } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';

const mocks = vi.hoisted(() => ({
  fetchRFQs: vi.fn(),
  updateRFQ: vi.fn(),
  addScopeLine: vi.fn(),
  updateScopeLine: vi.fn(),
  deleteScopeLine: vi.fn(),
  fetchContacts: vi.fn(),
}));

vi.mock('../api', async () => {
  const actual = await vi.importActual<typeof import('../api')>('../api');
  return {
    ...actual,
    fetchRFQs: (...a: unknown[]) => mocks.fetchRFQs(...a),
    updateRFQ: (...a: unknown[]) => mocks.updateRFQ(...a),
    addScopeLine: (...a: unknown[]) => mocks.addScopeLine(...a),
    updateScopeLine: (...a: unknown[]) => mocks.updateScopeLine(...a),
    deleteScopeLine: (...a: unknown[]) => mocks.deleteScopeLine(...a),
  };
});

vi.mock('@/features/contacts/api', () => ({
  fetchContacts: (...a: unknown[]) => mocks.fetchContacts(...a),
}));

vi.mock('@/shared/hooks/useActiveProjectId', () => ({
  useActiveProjectId: () => 'proj-1',
}));

vi.mock('@/features/costmodel/api', () => ({
  costModelApi: {
    getSpineLines: () => Promise.resolve([{ id: 'cl-1', code: 'K-1', description: 'Ducts', status: 'active' }]),
  },
}));

import { useAuthStore } from '@/stores/useAuthStore';
import { RFQBiddingPage } from '../RFQBiddingPage';
import type { RFQ, ScopeLine } from '../api';

function line(n: number): ScopeLine {
  return {
    id: `l${n}`,
    rfq_id: 'a',
    line_no: n,
    code: null,
    description: `Ductwork ${n}`,
    unit: 'm2',
    quantity: '10',
    is_optional: false,
    cost_line_id: null,
    notes: null,
    created_at: '2026-11-01T00:00:00Z',
    updated_at: '2026-11-01T00:00:00Z',
  };
}

function rfq(status: RFQ['status']): RFQ {
  return {
    id: 'a',
    project_id: 'proj-1',
    rfq_number: 'RFQ-1',
    title: 'Concrete a',
    description: null,
    scope_of_work: null,
    submission_deadline: null,
    currency_code: 'EUR',
    status,
    issued_to_contacts: ['c-1'],
    evaluation_method: 'lowest_price',
    technical_weight: '0',
    require_full_scope: true,
    lines: [line(1)],
    bids: [],
    created_at: '2026-11-01T00:00:00Z',
    updated_at: '2026-11-01T00:00:00Z',
  };
}

const CONTACTS = [
  { id: 'c-1', contact_type: 'supplier', company_name: 'Alpha Supply', first_name: 'Ann', last_name: 'Lee', primary_email: 'ann@alpha.test' },
  { id: 'c-2', contact_type: 'subcontractor', company_name: 'Beta Subcontract' },
  { id: 'c-3', contact_type: 'client', company_name: 'Gamma Client' },
];

function serve(status: RFQ['status']) {
  const items = [rfq(status)];
  mocks.fetchRFQs.mockResolvedValue({ items, total: 1, offset: 0, limit: 50 });
}

beforeEach(() => {
  mocks.updateRFQ.mockResolvedValue(rfq('draft'));
  mocks.addScopeLine.mockResolvedValue(line(2));
  mocks.updateScopeLine.mockResolvedValue(line(1));
  mocks.deleteScopeLine.mockResolvedValue(undefined);
  mocks.fetchContacts.mockImplementation((f?: { contact_type?: string }) =>
    Promise.resolve({
      items: CONTACTS.filter((c) => !f?.contact_type || c.contact_type === f.contact_type),
      total: CONTACTS.length,
    }),
  );
  useAuthStore.setState({ userRole: 'editor' });
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

async function openEditor() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } });
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <RFQBiddingPage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  await screen.findByText('Concrete a');
  fireEvent.click(screen.getByRole('button', { name: 'Edit RFQ' }));
  await screen.findByTestId('rfq-lines');
}

describe('RFQ editor', () => {
  it('lists vendor contacts, leaves out clients, and saves the picked invitees', async () => {
    serve('draft');
    await openEditor();
    await screen.findByText('Beta Subcontract');
    expect(screen.getByText('Alpha Supply')).toBeTruthy();
    expect(screen.queryByText('Gamma Client')).toBeNull();

    const beta = screen.getByText('Beta Subcontract').closest('label')!.querySelector('input')!;
    fireEvent.click(beta);
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));

    await waitFor(() =>
      expect(mocks.updateRFQ).toHaveBeenCalledWith(
        'a',
        expect.objectContaining({ issued_to_contacts: ['c-1', 'c-2'] }),
      ),
    );
  });

  it('filters the picker by contact type through the contacts query', async () => {
    serve('draft');
    await openEditor();
    fireEvent.change(screen.getByLabelText('Contact type'), { target: { value: 'subcontractor' } });
    await waitFor(() =>
      expect(mocks.fetchContacts).toHaveBeenCalledWith(expect.objectContaining({ contact_type: 'subcontractor' })),
    );
  });

  it('adds, changes and deletes scope lines on a draft', async () => {
    serve('draft');
    await openEditor();

    fireEvent.change(screen.getByLabelText('New line description'), { target: { value: 'AHU' } });
    fireEvent.change(screen.getByLabelText('New line unit'), { target: { value: 'pcs' } });
    fireEvent.change(screen.getByLabelText('New line quantity'), { target: { value: '3' } });
    fireEvent.click(screen.getByRole('button', { name: 'Add line' }));
    await waitFor(() =>
      expect(mocks.addScopeLine).toHaveBeenCalledWith('a', { description: 'AHU', unit: 'pcs', quantity: '3' }),
    );

    const row = screen.getByTestId('rfq-line-row');
    fireEvent.change(within(row).getByLabelText('Description'), { target: { value: 'Ductwork, level 1' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save line' }));
    await waitFor(() =>
      expect(mocks.updateScopeLine).toHaveBeenCalledWith('a', 'l1', {
        description: 'Ductwork, level 1',
        unit: 'm2',
        quantity: '10',
      }),
    );

    fireEvent.click(screen.getByRole('button', { name: 'Delete line' }));
    await waitFor(() => expect(mocks.deleteScopeLine).toHaveBeenCalledWith('a', 'l1'));
  });

  it('Save keeps unsaved line edits, and leaving a row stores nothing', async () => {
    serve('draft');
    await openEditor();
    const row = within(screen.getByTestId('rfq-line-row'));
    const code = row.getByLabelText('Code');
    fireEvent.change(code, { target: { value: 'D-10' } });
    fireEvent.click(row.getByLabelText('Optional'));
    fireEvent.blur(code, { relatedTarget: screen.getByRole('button', { name: 'Save' }) });
    expect(mocks.updateScopeLine).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(mocks.updateRFQ).toHaveBeenCalled());
    expect(mocks.updateScopeLine).toHaveBeenCalledTimes(1);
    expect(mocks.updateScopeLine).toHaveBeenCalledWith('a', 'l1', {
      description: 'Ductwork 1',
      unit: 'm2',
      quantity: '10',
      code: 'D-10',
      is_optional: true,
    });
  });

  it('keeps what is typed while a line is being saved and read again', async () => {
    serve('draft');
    let answer: (saved: ScopeLine) => void = () => undefined;
    mocks.updateScopeLine.mockImplementationOnce(() => new Promise((resolve) => { answer = resolve; }));
    await openEditor();
    fireEvent.change(screen.getByLabelText('Quantity'), { target: { value: '12' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save line' }));
    await waitFor(() => expect(mocks.updateScopeLine).toHaveBeenCalledTimes(1));
    fireEvent.change(screen.getByLabelText('Unit'), { target: { value: 'm3' } });

    const saved = { ...line(1), quantity: '12.0000', updated_at: '2026-11-02T00:00:00Z' };
    const reads = mocks.fetchRFQs.mock.calls.length;
    mocks.fetchRFQs.mockResolvedValue({ items: [{ ...rfq('draft'), lines: [saved] }], total: 1, offset: 0, limit: 50 });
    answer(saved);
    await waitFor(() => expect(mocks.fetchRFQs.mock.calls.length).toBeGreaterThan(reads));
    await waitFor(() => expect(screen.getByLabelText('Quantity')).toHaveValue('12.0000'));
    expect(screen.getByLabelText('Unit')).toHaveValue('m3');

    mocks.updateScopeLine.mockResolvedValue({ ...saved, unit: 'm3' });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(mocks.updateRFQ).toHaveBeenCalled());
    expect(mocks.updateScopeLine).toHaveBeenLastCalledWith('a', 'l1', {
      description: 'Ductwork 1',
      unit: 'm3',
      quantity: '12.0000',
    });
  });

  it('shows a line that somebody else changed, and does not save it back', async () => {
    serve('draft');
    await openEditor();
    const theirs = { ...line(1), quantity: '99', updated_at: '2026-11-03T00:00:00Z' };
    mocks.fetchRFQs.mockResolvedValue({ items: [{ ...rfq('draft'), lines: [theirs] }], total: 1, offset: 0, limit: 50 });
    fireEvent.change(screen.getByLabelText('New line description'), { target: { value: 'AHU' } });
    fireEvent.change(screen.getByLabelText('New line unit'), { target: { value: 'pcs' } });
    fireEvent.click(screen.getByRole('button', { name: 'Add line' }));
    await waitFor(() => expect(screen.getByLabelText('Quantity')).toHaveValue('99'));
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(mocks.updateRFQ).toHaveBeenCalled());
    expect(mocks.updateScopeLine).not.toHaveBeenCalled();
  });

  it('shows the lines read-only once the RFQ is out, invitees still editable', async () => {
    serve('published');
    await openEditor();
    expect(screen.queryByRole('button', { name: 'Add line' })).toBeNull();
    expect(screen.queryByTestId('rfq-line-row')).toBeNull();
    expect(screen.getByText('Ductwork 1')).toBeTruthy();
    await screen.findByText('Beta Subcontract');
  });

  it('names the person and mailbox behind a company', async () => {
    serve('draft');
    await openEditor();
    expect(await screen.findByText('Ann Lee · ann@alpha.test')).toBeTruthy();
  });

  it('saves scope, currency and ranking of a draft', async () => {
    serve('draft');
    await openEditor();
    fireEvent.change(screen.getByLabelText('Scope of work'), { target: { value: 'Supply and fit' } });
    fireEvent.change(screen.getByLabelText('Currency'), { target: { value: 'chf' } });
    fireEvent.change(screen.getByLabelText('Ranking'), { target: { value: 'best_value' } });
    fireEvent.change(screen.getByLabelText('Technical weight, %'), { target: { value: '30' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() =>
      expect(mocks.updateRFQ).toHaveBeenCalledWith(
        'a',
        expect.objectContaining({
          scope_of_work: 'Supply and fit',
          currency_code: 'CHF',
          evaluation_method: 'best_value',
          technical_weight: '30',
        }),
      ),
    );
  });

  it('does not send the frozen fields once the RFQ is out', async () => {
    serve('published');
    await openEditor();
    expect(screen.queryByLabelText('Scope of work')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(mocks.updateRFQ).toHaveBeenCalled());
    expect(mocks.updateRFQ.mock.calls[0]![1]).not.toHaveProperty('currency_code');
  });

  it('saves changed and newly typed lines together with the header', async () => {
    serve('draft');
    await openEditor();
    fireEvent.change(screen.getByLabelText('Quantity'), { target: { value: '12' } });
    fireEvent.change(screen.getByLabelText('New line description'), { target: { value: 'AHU' } });
    fireEvent.change(screen.getByLabelText('New line unit'), { target: { value: 'pcs' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(mocks.updateRFQ).toHaveBeenCalled());
    expect(mocks.updateScopeLine).toHaveBeenCalledWith('a', 'l1', {
      description: 'Ductwork 1',
      unit: 'm2',
      quantity: '12',
    });
    expect(mocks.addScopeLine).toHaveBeenCalledWith('a', { description: 'AHU', unit: 'pcs', quantity: '1' });
  });

  it('stays open with the typed line when the server refuses it', async () => {
    serve('draft');
    mocks.updateScopeLine.mockRejectedValue(new Error('refused'));
    await openEditor();
    fireEvent.change(screen.getByLabelText('Quantity'), { target: { value: 'x' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(screen.getByRole('button', { name: 'Save' })).toBeEnabled());
    expect(mocks.updateScopeLine).toHaveBeenCalled();
    expect(mocks.updateRFQ).not.toHaveBeenCalled();
    expect(screen.getByLabelText('Quantity')).toHaveValue('x');
  });
});
