/**
 * Review of photo suggestions: low-confidence items start rejected, an edited
 * text is sent as an edit, and confirming opens the new draft.
 */
import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import type { PhotoDraftProposal } from './api';
import { buildDecisions } from './api';
import { PhotoDraftDialog, initialState } from './PhotoDraftButton';

const proposal: PhotoDraftProposal = {
  batch: 'b1b1b1b1',
  project_id: 'p1',
  preset: 'ISO',
  kind: 'site_instruction',
  source: 'rules',
  provider: null,
  photo_ids: ['ph1'],
  walk_point_ids: [],
  items: [
    { id: 'd', field: 'description', value: { text: 'Crack in wall' }, confidence: 0.55, source: 'rules', status: 'pending' },
    {
      id: 'r',
      field: 'remark',
      value: { category: 'crack', description: 'Cracking observed', required_action: 'Repair', location: '' },
      confidence: 0.7,
      source: 'rules',
      status: 'pending',
    },
    {
      id: 'n',
      field: 'norm',
      value: { clause_id: 'c1', citation: 'BS 1 7.3', title: 'Crack control' },
      confidence: 0.3,
      source: 'registry',
      status: 'pending',
    },
  ],
};

const confirmMock = vi.fn().mockResolvedValue({ id: 'notice-1' });

vi.mock('./api', async (orig) => ({
  ...(await orig<typeof import('./api')>()),
  suggestFromPhotos: vi.fn(() => Promise.resolve(proposal)),
  confirmPhotoDraft: (...args: unknown[]) => confirmMock(...args),
}));

describe('photo draft review', () => {
  it('maps review state to decisions', () => {
    const state = initialState(proposal.items);
    expect(state.n!.action).toBe('reject');
    state.d = { action: 'accept', value: { text: 'Wide crack in wall' } };
    expect(buildDecisions(proposal.items, state)).toEqual([
      { suggestion_id: 'd', action: 'edit', value: { text: 'Wide crack in wall' } },
      { suggestion_id: 'r', action: 'accept' },
      { suggestion_id: 'n', action: 'reject' },
    ]);
  });

  it('shows confidence, lets the user edit, and confirms into the register', async () => {
    render(
      <QueryClientProvider client={new QueryClient()}>
        <MemoryRouter initialEntries={['/photos']}>
          <Routes>
            <Route
              path="/photos"
              element={<PhotoDraftDialog projectId="p1" photoIds={['ph1']} walkPointIds={[]} onClose={() => {}} />}
            />
            <Route path="/site-notices/:id" element={<div data-testid="register">register</div>} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    );
    const desc = await screen.findByTestId('photo-draft-item-d');
    expect(desc.textContent).toContain('55% sure');
    fireEvent.click(screen.getAllByRole('button', { name: 'Edit' })[0]!);
    fireEvent.change(screen.getByLabelText('text'), { target: { value: 'Wide crack' } });
    fireEvent.click(screen.getByTestId('photo-draft-confirm'));
    await waitFor(() => expect(confirmMock).toHaveBeenCalled());
    const body = confirmMock.mock.calls[0]![0] as { batch: string; decisions: unknown[] };
    expect(body.batch).toBe('b1b1b1b1');
    expect(body.decisions).toEqual([
      { suggestion_id: 'd', action: 'edit', value: { text: 'Wide crack' } },
      { suggestion_id: 'r', action: 'accept' },
      { suggestion_id: 'n', action: 'reject' },
    ]);
    expect(await screen.findByTestId('register')).toBeTruthy();
  });
});
