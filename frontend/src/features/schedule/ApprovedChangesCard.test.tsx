// @ts-nocheck
/**
 * Approved changes on the working schedule: each one names its days and links
 * to the change order, stays until marked as handled, and the card is absent
 * when there is nothing to plan.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';

vi.mock('./approvedChangesApi', () => ({ approvedChangesApi: { list: vi.fn(), markHandled: vi.fn() } }));

import { approvedChangesApi } from './approvedChangesApi';
import { ApprovedChangesCard } from './ApprovedChangesCard';

const change = (over = {}) => ({
  change_order_id: 'co-1',
  code: 'CO-001',
  title: 'Extra basement',
  days: 12,
  approved_at: '2026-11-02T10:00:00',
  handling: null,
  ...over,
});
const answer = (over = {}) => ({ working: true, working_schedules: 1, awaiting: [], handled: [], ...over });

function renderCard(canEdit = true) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <ApprovedChangesCard scheduleId="s1" canEdit={canEdit} />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.mocked(approvedChangesApi.list).mockReset();
  vi.mocked(approvedChangesApi.markHandled).mockReset();
});

describe('ApprovedChangesCard', () => {
  it('lists a change with its days and a link to the change order', async () => {
    vi.mocked(approvedChangesApi.list).mockResolvedValue(answer({ awaiting: [change()] }));
    renderCard();
    const link = await screen.findByRole('link', { name: /CO-001 Extra basement/ });
    expect(link.getAttribute('href')).toBe('/changeorders?highlight=co-1');
    expect(screen.getByText('+12')).toBeTruthy();
  });

  it('marks a change as handled with the note and reloads the list', async () => {
    vi.mocked(approvedChangesApi.list)
      .mockResolvedValueOnce(answer({ awaiting: [change()] }))
      .mockResolvedValue(
        answer({ handled: [change({ handling: { by: 'u', by_name: 'Planner', at: '2026-11-03T08:00:00Z', note: 'Pour 2' } })] }),
      );
    vi.mocked(approvedChangesApi.markHandled).mockResolvedValue(answer());
    renderCard();
    fireEvent.click(await screen.findByRole('button', { name: 'Mark as handled' }));
    fireEvent.change(screen.getByLabelText('Note (optional)'), { target: { value: ' Pour 2 ' } });
    fireEvent.submit(screen.getByLabelText('Note (optional)').closest('form'));
    await waitFor(() => expect(approvedChangesApi.markHandled).toHaveBeenCalledWith('s1', ['co-1'], 'Pour 2'));
    await waitFor(() => expect(screen.queryByText('Approved changes awaiting planning')).toBeNull());
    expect(screen.getByText(/Pour 2/)).toBeTruthy();
  });

  it('does not let a reader mark a change', async () => {
    vi.mocked(approvedChangesApi.list).mockResolvedValue(answer({ awaiting: [change()] }));
    renderCard(false);
    fireEvent.click(await screen.findByRole('button', { name: /Mark as handled/ }));
    expect(screen.queryByLabelText('Note (optional)')).toBeNull();
  });

  it('renders nothing when there is nothing to plan', async () => {
    vi.mocked(approvedChangesApi.list).mockResolvedValue(answer({ working: false }));
    renderCard();
    await waitFor(() => expect(approvedChangesApi.list).toHaveBeenCalled());
    expect(screen.queryByTestId('approved-changes')).toBeNull();
  });
});
