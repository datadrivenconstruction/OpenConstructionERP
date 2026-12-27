// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// From the resource summary: any kind of resource goes out for prices, and a
// resource somebody already asks for links to that request.

import { describe, it, expect, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, useLocation } from 'react-router-dom';

const api = vi.hoisted(() => ({ createRFQ: vi.fn(), fetchBoqResources: vi.fn(), createTenderFromBoq: vi.fn() }));
vi.mock('@/features/rfq-bidding/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/features/rfq-bidding/api')>()),
  createRFQ: api.createRFQ,
  fetchBoqResources: api.fetchBoqResources,
}));
vi.mock('./api', () => ({ boqApi: { createTenderFromBoq: api.createTenderFromBoq } }));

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
