// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Run:  npx vitest run src/features/tendering/AwardFollowUpPanel.test.tsx --reporter=dot
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

import { AwardFollowUpPanel } from './AwardFollowUpPanel';

const api = vi.hoisted(() => ({
  getRejections: vi.fn(),
  sendRejections: vi.fn(),
  fileAwardDocuments: vi.fn(),
  createBudgetFromAward: vi.fn(),
  addToast: vi.fn(),
}));

vi.mock('react-i18next', () => ({
  initReactI18next: { type: '3rdParty', init: () => undefined },
  useTranslation: () => ({
    t: (_key: string, opts?: { defaultValue?: string; [k: string]: unknown }) => {
      let text = opts?.defaultValue ?? _key;
      for (const [k, v] of Object.entries(opts ?? {})) text = text.replace(`{{${k}}}`, String(v));
      return text;
    },
    i18n: { language: 'en' },
  }),
}));
vi.mock('./api', () => ({
  getRejections: api.getRejections,
  sendRejections: api.sendRejections,
  fileAwardDocuments: api.fileAwardDocuments,
  createBudgetFromAward: api.createBudgetFromAward,
}));
vi.mock('@/shared/lib/api', () => ({ getErrorMessage: (e: Error) => e.message }));
vi.mock('@/stores/useToastStore', () => ({
  useToastStore: (sel: (s: { addToast: unknown }) => unknown) => sel({ addToast: api.addToast }),
}));

function mount() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <AwardFollowUpPanel packageId="pkg-1" />
    </QueryClientProvider>,
  );
}

describe('AwardFollowUpPanel budget action', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.getRejections.mockResolvedValue({ awarded: true, rows: [], issuing_entity: null });
  });

  it('creates the budget from the award and reports what changed', async () => {
    api.createBudgetFromAward.mockResolvedValue({
      created: 2,
      updated: 1,
      skipped_existing_budget: [],
      unmapped_lines: [],
    });
    mount();
    fireEvent.click(await screen.findByTestId('create-budget-from-award'));
    await waitFor(() => expect(api.createBudgetFromAward).toHaveBeenCalledWith('pkg-1'));
    await waitFor(() =>
      expect(api.addToast).toHaveBeenCalledWith({
        type: 'success',
        title: 'Budget from award: 2 created, 1 updated, 0 already budgeted',
      }),
    );
  });

  it('shows the server reason when no cost code maps', async () => {
    api.createBudgetFromAward.mockRejectedValue(new Error('No awarded line maps to a cost code'));
    mount();
    fireEvent.click(await screen.findByTestId('create-budget-from-award'));
    await waitFor(() => expect(api.addToast).toHaveBeenCalled());
    expect(api.addToast).toHaveBeenCalledWith(expect.objectContaining({ type: 'error' }));
  });
});
