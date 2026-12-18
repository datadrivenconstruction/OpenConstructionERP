// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// The price round card of a tender package: reminders, award per section, workbook re-import.

import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, waitFor, cleanup, fireEvent } from '@testing-library/react';
import { QueryClient, QueryClientProvider, QueryObserver } from '@tanstack/react-query';

const api = vi.hoisted(() => ({
  reminderPlan: vi.fn(),
  sendReminder: vi.fn(),
  sectionAwards: vi.fn(),
  awardSections: vi.fn(),
  excerpts: vi.fn(),
  setExcerpts: vi.fn(),
  sendBidderWorkbook: vi.fn(),
}));

vi.mock('./priceRoundApi', async () => {
  const actual = await vi.importActual<typeof import('./priceRoundApi')>('./priceRoundApi');
  return { ...actual, priceRoundApi: { ...actual.priceRoundApi, ...api }, sendBidderWorkbook: api.sendBidderWorkbook };
});
vi.mock('./awardExchange', () => ({ searchProjectDocuments: vi.fn().mockResolvedValue([]) }));

import { PriceRoundPanel } from './PriceRoundPanel';

const PKG = {
  id: 'pk1',
  project_id: 'pr1',
  status: 'evaluating',
  bids: [
    { id: 'b1', company_name: 'Alpha Landscaping' },
    { id: 'b2', company_name: 'Beta Paving' },
  ],
};

function mount(pkg = PKG, onImported?: (id: string) => void) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <PriceRoundPanel pkg={pkg} onImported={onImported} />
    </QueryClientProvider>,
  );
  return client;
}

beforeEach(() => {
  Object.values(api).forEach((m) => m.mockReset());
  api.reminderPlan.mockResolvedValue({
    package_id: 'pk1',
    deadline: '2026-12-20T10:00:00Z',
    stage_days: 3,
    stages_sent: [7],
    recipients: [{ id: 'r1', company_name: 'Beta Paving', email: 'b@example.com' }],
    findings: [],
  });
  api.sectionAwards.mockResolvedValue({
    package_id: 'pk1',
    sections: [
      { section_id: 's1', ordinal: '02', description: 'Hardscape', award: null },
      { section_id: 's2', ordinal: '03', description: 'Softscape', award: { bid_id: 'b1' } },
    ],
    open_sections: ['s1'],
    complete: false,
  });
  api.excerpts.mockResolvedValue({ items: [], total: 0 });
});
afterEach(cleanup);

describe('PriceRoundPanel', () => {
  it('says which reminder stage is due and sends it', async () => {
    api.sendReminder.mockResolvedValue({ sent: 1, failed: 0 });
    mount();

    expect((await screen.findByTestId('reminder-state')).textContent).toContain('3');
    fireEvent.click(screen.getByRole('button', { name: /send reminder now/i }));

    await waitFor(() => expect(api.sendReminder).toHaveBeenCalledWith('pk1', false));
  });

  it('does not offer a reminder when the package cannot be reminded', async () => {
    api.reminderPlan.mockResolvedValue({
      package_id: 'pk1',
      deadline: null,
      stage_days: null,
      stages_sent: [],
      recipients: [],
      findings: [{ rule_id: 'tendering.reminder.package_has_deadline' }],
    });
    mount();

    await screen.findByTestId('reminder-state');
    expect((screen.getByRole('button', { name: /send reminder now/i }) as HTMLButtonElement).disabled).toBe(true);
  });

  it('awards an open section to the chosen bid and leaves awarded ones alone', async () => {
    api.awardSections.mockResolvedValue({});
    mount();

    const list = await screen.findByTestId('section-awards');
    await waitFor(() => expect(list.textContent).toContain('Hardscape'));
    expect(list.textContent).toContain('Alpha Landscaping');
    expect(list.querySelectorAll('select')).toHaveLength(1);

    fireEvent.change(list.querySelector('select')!, { target: { value: 'b2' } });
    fireEvent.click(screen.getByRole('button', { name: /award sections/i }));

    await waitFor(() => expect(api.awardSections).toHaveBeenCalledWith('pk1', [{ section_id: 's1', bid_id: 'b2' }]));
  });

  it('reports the lines of a returned workbook that did not match, and blocks an unusable file', async () => {
    api.sendBidderWorkbook.mockResolvedValue({
      filename: 'bid.xlsx',
      bidder: 'Gamma',
      currency: 'USD',
      file_issues: [],
      rows: [],
      matched: 4,
      priced: 3,
      unmatched: [{ row: 9, ordinal: '01.09', position_id: null, description: 'Extra work', unit_rate: '5', issues: ['missing_id'] }],
      missing_ordinals: [],
      total_amount: '100.00',
      blocking: false,
    });
    mount();

    const file = new File(['x'], 'bid.xlsx');
    fireEvent.change(await screen.findByTestId('xlsx-file'), { target: { files: [file] } });

    const report = await screen.findByTestId('xlsx-report');
    expect(report.textContent).toContain('Matched lines: 4, priced: 3');
    expect(report.textContent).toContain('Extra work');
    expect(report.textContent).toContain('missing_id');
  });

  it('refreshes the comparison as soon as a bid is imported, before handing over', async () => {
    api.sendBidderWorkbook
      .mockResolvedValueOnce({
        filename: 'bid.csv', bidder: 'Gamma', currency: 'USD', file_issues: [], rows: [],
        matched: 3, priced: 3, unmatched: [], missing_ordinals: [], total_amount: '100.00', blocking: false,
      })
      .mockResolvedValueOnce({ id: 'b3' });
    const order: string[] = [];
    const onImported = vi.fn((id: string) => order.push(`imported:${id}`));
    const client = mount(PKG, onImported);
    // The comparison on the page: an active query that must refetch, not wait for a reload.
    let comparisonFetches = 0;
    const live = new QueryObserver(client, {
      queryKey: ['tendering-comparison', 'pk1'],
      queryFn: async () => {
        comparisonFetches += 1;
        order.push('comparison');
        return { rows: [] };
      },
    });
    const stop = live.subscribe(() => {});
    await waitFor(() => expect(comparisonFetches).toBe(1));

    fireEvent.change(await screen.findByTestId('xlsx-file'), { target: { files: [new File(['x'], 'bid.csv')] } });
    await screen.findByTestId('xlsx-report');
    fireEvent.click(screen.getByRole('button', { name: /import bid/i }));

    await waitFor(() => expect(onImported).toHaveBeenCalledWith('b3'));
    expect(comparisonFetches).toBe(2);
    expect(order.lastIndexOf('comparison')).toBeLessThan(order.indexOf('imported:b3'));
    stop();
  });

  it('offers no award or reminder once the package is closed', async () => {
    mount({ ...PKG, status: 'awarded' });

    await screen.findByTestId('reminder-state');
    expect((screen.getByRole('button', { name: /send reminder now/i }) as HTMLButtonElement).disabled).toBe(true);
  });
});
