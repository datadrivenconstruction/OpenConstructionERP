// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// The add-entry form on a site diary: every control has a name a screen
// reader announces, including the linked-record picker that appears for an
// incident or inspection summary.

import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';

vi.mock('@/shared/lib/api', async () => {
  const actual = await vi.importActual<typeof import('@/shared/lib/api')>('@/shared/lib/api');
  return { ...actual, apiGet: vi.fn(), apiPost: vi.fn() };
});

import { apiGet } from '@/shared/lib/api';
import { EntriesTimeline } from './DailyDiaryPage';

const mockGet = vi.mocked(apiGet);

beforeEach(() => {
  mockGet.mockReset();
  mockGet.mockResolvedValue({ items: [], total: 0, offset: 0, limit: 50 });
});

function renderForm() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <EntriesTimeline projectId="p1" diaryId="d1" sealed={false} />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('diary entry form labels', () => {
  it('names the type, title and description controls', () => {
    renderForm();
    expect(screen.getByRole('combobox', { name: 'Entry type' })).toBeInTheDocument();
    expect(screen.getByRole('textbox', { name: 'Title' })).toBeInTheDocument();
    expect(screen.getByRole('textbox', { name: 'Description (optional)' })).toBeInTheDocument();
  });

  it('names the linked-record picker by its visible label', async () => {
    const user = userEvent.setup();
    renderForm();
    await user.selectOptions(screen.getByRole('combobox', { name: 'Entry type' }), 'incident_summary');
    expect(
      screen.getByRole('combobox', { name: 'Link a safety incident (optional)' }),
    ).toBeInTheDocument();
  });
});
