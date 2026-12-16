// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';

vi.mock('../api', () => ({ documentAgentApi: { sources: vi.fn(), analyze: vi.fn(), ask: vi.fn() } }));

import { documentAgentApi, type Citation } from '../api';
import { renderWithClient } from '@/features/erp-chat/actions/__tests__/fixtures';
import { useProjectContextStore } from '@/stores/useProjectContextStore';
import { DocumentAgentPage } from '../DocumentAgentPage';
import { citationHref, clauseSummary, locatorText } from '../lib';

const api = vi.mocked(documentAgentApi);
const SOURCE = { source_kind: 'document' as const, source_id: 'd1', title: 'Main contract', revision: 'B', link: '/plan-room?doc=d1&page=1' };
const LD: Citation = { source_kind: 'document', source_id: 'd1', kind: 'paragraph', page: 2, paragraph: 3, clause: '8.7', label: 'p. 2, ¶ 3', quote: 'liquidated damages of 1 % of the Contract Price per day of delay.' };
const CELL: Citation = { source_kind: 'document', source_id: 'd1', kind: 'cell', page: 2, table: 1, row: 3, col: 3, column: 'Rate', label: '', quote: 'EUR 210.00' };

beforeEach(() => {
  vi.clearAllMocks();
  useProjectContextStore.setState({ activeProjectId: 'p1' } as never);
  api.sources.mockResolvedValue({ items: [{ kind: 'document', id: 'd1', title: 'Main contract', category: 'contract', revision: 'B' }] });
  api.analyze.mockResolvedValue({
    source: SOURCE, status: 'ok', units: 40, pages: 3, dropped: 0, not_found: ['termination_convenience'],
    clauses: [{ category: 'liquidated_damages', values: { rate_percent: 1, per: 'day', cap_percent: null }, citations: [LD], label: '' }],
    flags: [{ code: 'ld_uncapped', severity: 'high', category: 'liquidated_damages', message: 'No cap on liquidated damages is stated in this clause.', citations: [LD] }],
  });
});

const mount = () => renderWithClient(<MemoryRouter><DocumentAgentPage /></MemoryRouter>);

describe('document agent helpers', () => {
  it('formats locators and deep links', () => {
    expect(locatorText(LD)).toBe('p. 2 ¶ 3 · cl. 8.7');
    expect(locatorText(CELL)).toBe('p. 2 table 1 r3 c3 (Rate)');
    expect(locatorText({ ...LD, page: undefined, field: 'response', clause: undefined, paragraph: 1 })).toBe('response ¶ 1');
    expect(citationHref(LD, SOURCE.link)).toBe('/plan-room?doc=d1&page=2');
    expect(clauseSummary({ category: 'liquidated_damages', values: { rate_percent: 1, per: 'day', cap_percent: null }, citations: [], label: '' })).toBe('1 % per day, no cap stated');
  });
});

describe('DocumentAgentPage', () => {
  it('opens the first contract and shows flags and clauses with their page and paragraph', async () => {
    mount();
    expect(await screen.findByText('No cap on liquidated damages is stated in this clause.')).toBeInTheDocument();
    await waitFor(() => expect(api.analyze).toHaveBeenCalledWith({ project_id: 'p1', kind: 'document', source_id: 'd1' }));
    const links = screen.getAllByRole('link', { name: 'p. 2 ¶ 3 · cl. 8.7' });
    expect(links[0]).toHaveAttribute('href', '/plan-room?doc=d1&page=2');
    expect(screen.getByText('1 % per day, no cap stated')).toBeInTheDocument();
    expect(screen.getByText(/Termination for convenience/)).toBeInTheDocument();
  });

  it('shows a refusal instead of an uncited answer', async () => {
    api.ask.mockResolvedValue({ source: SOURCE, question: 'roof colour?', status: 'refused', reason: 'not_in_document', mode: 'none', confidence: 0.1, claims: [], dropped: [] });
    mount();
    await screen.findByText('Key clauses');
    fireEvent.change(screen.getByPlaceholderText(/retention released/), { target: { value: 'roof colour?' } });
    fireEvent.click(screen.getByRole('button', { name: 'Ask' }));
    expect(await screen.findByText('No cited answer')).toBeInTheDocument();
    expect(screen.getByText(/Nothing is shown rather than a guess/)).toBeInTheDocument();
  });

  it('renders each answered sentence with its quote and locator', async () => {
    api.ask.mockResolvedValue({ source: SOURCE, question: 'rate?', status: 'answered', mode: 'extractive', confidence: 0.9, dropped: [], claims: [{ text: 'Reinforced concrete is EUR 210.00.', citations: [CELL] }] });
    mount();
    await screen.findByText('Key clauses');
    fireEvent.change(screen.getByPlaceholderText(/retention released/), { target: { value: 'concrete rate?' } });
    fireEvent.click(screen.getByRole('button', { name: 'Ask' }));
    expect(await screen.findByText('Reinforced concrete is EUR 210.00.')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'p. 2 table 1 r3 c3 (Rate)' })).toBeInTheDocument();
  });
});
