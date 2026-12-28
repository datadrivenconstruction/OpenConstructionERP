// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// From the resource summary: any kind of resource goes out for prices, and a
// resource somebody already asks for links to that request.

import { describe, it, expect, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, useLocation } from 'react-router-dom';

const api = vi.hoisted(() => ({ fetchTargets: vi.fn(), saveWorkspace: vi.fn(), createRFQ: vi.fn(), fetchBoqResources: vi.fn(), createTenderFromBoq: vi.fn() }));
vi.mock('@/features/rfq-bidding/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/features/rfq-bidding/api')>()),
  createRFQ: api.createRFQ,
  fetchBoqResources: api.fetchBoqResources,
}));
vi.mock('@/features/rfq-bidding/workspace/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/features/rfq-bidding/workspace/api')>()),
  fetchTargets: api.fetchTargets,
  saveWorkspace: api.saveWorkspace,
}));
vi.mock('./api', () => ({ boqApi: { createTenderFromBoq: api.createTenderFromBoq } }));

import { ApiError } from '@/shared/lib/api';
import { useAuthStore } from '@/stores/useAuthStore';
import { ResourceRequestDialog, type RequestKind } from './ResourceRequestDialog';

function Where() {
  const { pathname, search } = useLocation();
  return <p data-testid="where">{pathname + search}</p>;
}

function open(kinds: RequestKind[] = ['rfq', 'tender_package']) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <ResourceRequestDialog projectId="p1" boqId="b1" currency="CHF" kinds={kinds} onClose={vi.fn()} />
        <Where />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return client;
}

const option = (key: string, category: string, used_in: unknown[] = []) => ({
  key, name: `Name ${key}`, code: null, category, unit: 'h', quantity: '5', position_count: 1, used_in,
});

beforeEach(() => {
  useAuthStore.setState({ userRole: 'editor' });
  api.fetchTargets.mockReset().mockResolvedValue([]);
  api.saveWorkspace.mockReset();
  api.createRFQ.mockReset().mockResolvedValue({ id: 'r1' });
  api.createTenderFromBoq.mockReset().mockResolvedValue({ id: 't1' });
  api.fetchBoqResources.mockReset().mockResolvedValue([
    option('sub', 'subcontractor'),
    option('mat', 'material', [{ kind: 'rfq', id: 'r0', title: 'RFQ-1 Steel', status: 'published' }]),
  ]);
});

async function pickSubcontract() {
  fireEvent.click((await screen.findByText('Name sub')).closest('label')!.querySelector('input')!);
  fireEvent.change(screen.getByLabelText(/Title/), { target: { value: 'Crew' } });
  return screen.getByRole('button', { name: 'Create' });
}

const pick = async (name: string) =>
  fireEvent.click((await screen.findByText(name)).closest('label')!.querySelector('input')!);

describe('adding to an existing request', () => {
  beforeEach(() => {
    api.fetchTargets.mockResolvedValue([
      { kind: 'rfq', id: 'r7', title: 'RFQ-7 Steel', status: 'draft', via_addendum: false },
      { kind: 'tender_package', id: 't7', title: 'Shell', status: 'issued', via_addendum: true },
    ]);
  });

  it('sends the resources to the chosen request, warns when they are out, and asks before a second request', async () => {
    api.saveWorkspace
      .mockRejectedValueOnce(new ApiError(409, 'Conflict', { detail: { code: 'requested_twice', items: [] } }))
      .mockResolvedValue({ created: [{ client_id: 'r7', kind: 'rfq', id: 'r7', title: 'RFQ-7 Steel', added: true }] });
    open();
    await pick('Name sub');
    expect(screen.queryByText(/Already requested elsewhere/)).not.toBeInTheDocument();
    await pick('Name mat');
    expect(screen.getByText(/Already requested elsewhere/)).toHaveTextContent('Name mat');
    fireEvent.change(await screen.findByLabelText('Add to an existing request'), { target: { value: 'r7' } });
    expect(screen.queryByLabelText(/Title/)).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Add' }));

    const accept = await screen.findByLabelText(/Request it anyway/);
    expect(screen.getByRole('button', { name: 'Add' })).toBeDisabled();
    fireEvent.click(accept);
    fireEvent.click(screen.getByRole('button', { name: 'Add' }));
    expect(await screen.findByText('Added to existing requests')).toBeInTheDocument();
    const [boq, drafts, accepted] = api.saveWorkspace.mock.calls[1]!;
    expect([boq, accepted]).toEqual(['b1', true]);
    expect(drafts).toEqual([
      {
        client_id: 'r7',
        kind: 'rfq',
        title: 'RFQ-7 Steel',
        target_id: 'r7',
        lines: [
          { resource_key: 'sub', portions: [] },
          { resource_key: 'mat', portions: [] },
        ],
      },
    ]);
    expect(api.createRFQ).not.toHaveBeenCalled();
  });

  it('says that an issued package takes them through an addendum', async () => {
    api.saveWorkspace.mockResolvedValue({
      created: [{ client_id: 't7', kind: 'tender_package', id: 't7', title: 'Shell', added: true, addendum_no: 2 }],
    });
    open();
    await pick('Name sub');
    fireEvent.click(screen.getByLabelText('Tender package'));
    fireEvent.change(await screen.findByLabelText('Add to an existing request'), { target: { value: 't7' } });
    expect(screen.getByText(/This package is issued/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Add' }));
    expect(await screen.findByText(/draft addendum 2/)).toBeInTheDocument();
  });
});

describe('ResourceRequestDialog', () => {
  it('raises an RFQ over a subcontract resource in the currency of the bill', async () => {
    open();
    fireEvent.click(await pickSubcontract());
    await waitFor(() => expect(screen.getByTestId('where').textContent).toBe('/rfq-bidding?rfq=r1'));
    expect(api.createRFQ).toHaveBeenCalledWith(
      expect.objectContaining({ project_id: 'p1', title: 'Crew', currency_code: 'CHF', boq_id: 'b1', boq_resource_keys: ['sub'] }),
    );
  });

  it('raises a tender package over the same pick', async () => {
    open();
    const create = await pickSubcontract();
    fireEvent.click(screen.getByLabelText('Tender package'));
    fireEvent.click(create);
    await waitFor(() => expect(screen.getByTestId('where').textContent).toBe('/tendering?package=t1'));
    expect(api.createTenderFromBoq).toHaveBeenCalledWith(
      expect.objectContaining({ section_ids: [], resource_keys: ['sub'], package_name: 'Crew' }),
    );
  });

  it('refreshes the package list, so the link finds the new package', async () => {
    const client = open(['tender_package']);
    client.setQueryData(['tendering-packages', 'p1'], []);
    fireEvent.click(await pickSubcontract());
    await waitFor(() => expect(screen.getByTestId('where').textContent).toBe('/tendering?package=t1'));
    expect(client.getQueryState(['tendering-packages', 'p1'])?.isInvalidated).toBe(true);
  });

  it('links a resource to the request that already asks for it', async () => {
    open();
    const link = await screen.findByRole('link', { name: /RFQ-1 Steel/ });
    expect(link.getAttribute('href')).toBe('/rfq-bidding?rfq=r0');
  });
});
