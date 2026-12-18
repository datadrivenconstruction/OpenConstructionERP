// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { useToastStore } from '@/stores/useToastStore';
import { stubApi } from '@/test/stubApi';

vi.mock('../MatchSuggestionsPanel', () => ({
  MatchSuggestionsPanel: ({ onAccept }: { onAccept: (c: unknown) => void }) => (
    <button onClick={() => onAccept({ code: '03.30', description: 'Wall' })}>accept</button>
  ),
}));

import { ElementCostMatchPanel } from '../ElementCostMatchPanel';

describe('ElementCostMatchPanel', () => {
  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it('keeps the match and shows why the measurement could not be linked', async () => {
    stubApi({
      'GET /v1/boq/boqs/': [{ id: 'b1', name: 'Bill' }],
      'POST /v1/match/accept': { position_id: 'p9', position_ordinal: '01.30' },
    });
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <ElementCostMatchPanel
          source="pdf"
          projectId="pr1"
          elementKey="m1"
          rawElementData={{}}
          envelope={{ category: 'wall', description: 'Wall' }}
          onApplied={() => Promise.reject(new Error('Position 01.30 is measured in pcs'))}
        />
      </QueryClientProvider>,
    );
    await screen.findByRole('option', { name: 'Bill' });
    fireEvent.click(screen.getByRole('button', { name: 'accept' }));
    await waitFor(() => expect(useToastStore.getState().toasts).toHaveLength(2));
    expect(useToastStore.getState().toasts).toMatchObject([
      { type: 'error', title: 'Link failed', message: 'Position 01.30 is measured in pcs' },
      { type: 'success' },
    ]);
  });
});
