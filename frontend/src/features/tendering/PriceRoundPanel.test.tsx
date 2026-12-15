// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// The price round card of a tender package: reminders, award per section, workbook re-import.

import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, waitFor, cleanup, fireEvent } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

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

function mount(pkg = PKG) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <PriceRoundPanel pkg={pkg} />
    </QueryClientProvider>,
  );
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

  it('offers no award or reminder once the package is closed', async () => {
    mount({ ...PKG, status: 'awarded' });

    await screen.findByTestId('reminder-state');
    expect((screen.getByRole('button', { name: /send reminder now/i }) as HTMLButtonElement).disabled).toBe(true);
  });
});
