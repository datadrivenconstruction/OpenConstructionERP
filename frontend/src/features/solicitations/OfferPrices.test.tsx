// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { useAuthStore } from '@/stores/useAuthStore';
import { solicitationsApi, type Offer, type OfferLine, type Solicitation, type SolicitationDoc } from './api';
import { Documents } from './Documents';
import { OfferPrices } from './OfferPrices';

const row = { id: 's1', title: 'Bridge', currency: 'USD' } as Solicitation;
const offer: Offer = { id: 'o1', proponent_name: 'First Co', currency: 'USD', amount: null, published_rank: null, status: 'submitted' };
const doc = (id: string, offer_id: string | null, title: string): SolicitationDoc => ({
  id, offer_id, title, kind: 'offer', file_ref: '', published_on: null, file_name: `${title}.pdf`, file_size: 5,
});
const line: OfferLine = {
  id: 'l1', lot_code: '', item_code: '1.1', description: 'Trench', unit: 'm3', quantity: '10.0000', unit_price: '12.5000',
  amount: null, currency: 'USD', price_kind: 'submitted', source_record_id: 'd1', source_page: 4, verification: 'verified',
};
const page = <T,>(items: T[]) => ({ items, total: items.length, offset: 0, limit: 5000 });

function show(node: React.ReactNode) {
  render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>{node}</QueryClientProvider>);
}

beforeEach(() => {
  useAuthStore.setState({ userRole: 'manager' });
  vi.spyOn(solicitationsApi, 'offerLines').mockResolvedValue(page([line]));
  vi.spyOn(solicitationsApi, 'documents').mockResolvedValue(
    page([doc('d0', null, 'Tab'), doc('d1', 'o1', 'Schedule'), doc('d2', 'o2', 'Rival')]),
  );
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  useAuthStore.setState({ userRole: null });
});

describe('OfferPrices', () => {
  it('shows the source, page and check of a line, and an unknown amount as unknown', async () => {
    show(<OfferPrices row={row} offer={offer} />);
    const shown = await screen.findByTestId('price-line-l1');
    await within(shown).findByText('Schedule');
    expect(shown).toHaveTextContent('Page 4');
    expect(shown).toHaveTextContent('Verified');
    expect(within(shown).getByText('Unknown')).toBeInTheDocument();
    expect(shown.textContent).not.toMatch(/\$0/);
    // Another bidder's document is no source for this offer.
    expect(screen.queryByRole('option', { name: 'Rival' })).not.toBeInTheDocument();
  });

  it('sends only what was changed, and an emptied price as null', async () => {
    const update = vi.spyOn(solicitationsApi, 'updateOfferLine').mockResolvedValue(line);
    show(<OfferPrices row={row} offer={offer} />);
    fireEvent.click(await screen.findByRole('button', { name: 'Edit' }));
    fireEvent.change(screen.getByLabelText('Unit price'), { target: { value: '' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(update).toHaveBeenCalledWith('l1', { unit_price: null }));
  });

  it('shows what a price sheet holds before anything is stored', async () => {
    const file = new File(['x'], 'prices.xlsx');
    const send = vi.spyOn(solicitationsApi, 'importOfferLines').mockResolvedValue({
      lines: [{ ...line, unit_price: null }],
      notes: [{ code: 'not_a_number', row: 5, sheet: '', column: 'unit_price', text: 'n/a' }],
      existing: 1,
    });
    show(<OfferPrices row={row} offer={offer} />);
    fireEvent.change(screen.getByLabelText('Import price sheet', { selector: 'input' }), { target: { files: [file] } });
    const preview = await screen.findByTestId('price-sheet-preview');
    expect(send).toHaveBeenCalledWith('o1', file, false);
    expect(preview).toHaveTextContent('Row 5: "n/a" is not a number');
    fireEvent.click(within(preview).getByRole('button', { name: 'Import' }));
    await waitFor(() => expect(send).toHaveBeenLastCalledWith('o1', file, true));
    await waitFor(() => expect(screen.queryByTestId('price-sheet-preview')).not.toBeInTheDocument());
  });
});

describe('Documents', () => {
  it('lists and uploads for one offer, and keeps the files of the others out', async () => {
    const upload = vi.spyOn(solicitationsApi, 'uploadDocument').mockResolvedValue(doc('d9', 'o1', 'New'));
    show(<Documents row={row} offerId="o1" />);
    expect(await screen.findByRole('button', { name: 'Schedule' })).toBeInTheDocument();
    expect(screen.queryByText('Tab')).not.toBeInTheDocument();
    expect(screen.queryByText('Rival')).not.toBeInTheDocument();
    const file = new File(['x'], 'offer.pdf');
    fireEvent.change(screen.getByLabelText('Attach file', { selector: 'input' }), { target: { files: [file] } });
    await waitFor(() => expect(upload).toHaveBeenCalledWith('s1', file, 'offer', 'o1'));
  });

  it('closes uploading and deleting to a viewer', async () => {
    useAuthStore.setState({ userRole: 'viewer' });
    show(<Documents row={row} />);
    expect(await screen.findByRole('button', { name: 'Tab' })).toBeEnabled();
    expect(screen.getByRole('button', { name: 'Attach file' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Delete' })).toBeDisabled();
  });
});
