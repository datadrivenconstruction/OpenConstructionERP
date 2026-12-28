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

vi.mock('./approvedChangesApi', () => ({ approvedChangesApi: { list: vi.fn(), markHandled: vi.fn(), assign: vi.fn(), link: vi.fn() } }));

import { approvedChangesApi } from './approvedChangesApi';
import { ApprovedChangesCard } from './ApprovedChangesCard';

const change = (over = {}) => ({
  kind: 'change_order',
  id: 'co-1',
  contract_id: null,
  scope: { added: 0, removed: 0, changed: 0 },
  also: [],
  schedule_id: null,
  schedule_name: '',
  code: 'CO-001',
  title: 'Extra basement',
  days: 12,
  approved_at: '2026-11-02T10:00:00',
  handling: null,
  ...over,
});
const answer = (over = {}) => ({ working: true, working_schedules: 1, awaiting: [], elsewhere: [], handled: [], ...over });
const eot = (over = {}) =>
  change({ kind: 'contract_eot', id: 'eot-1', contract_id: 'c-1', code: 'EOT-1', title: 'Late access', ...over });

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
  vi.mocked(approvedChangesApi.assign).mockReset();
  vi.mocked(approvedChangesApi.link).mockReset();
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
    await waitFor(() => expect(approvedChangesApi.markHandled).toHaveBeenCalledWith('s1', [expect.objectContaining({ kind: 'change_order', id: 'co-1' })], 'Pour 2'));
    await waitFor(() => expect(screen.queryByText('Approved changes awaiting planning')).toBeNull());
    expect(screen.getByText(/Pour 2/)).toBeTruthy();
  });

  it('does not let a reader mark a change', async () => {
    vi.mocked(approvedChangesApi.list).mockResolvedValue(answer({ awaiting: [change()] }));
    renderCard(false);
    fireEvent.click(await screen.findByRole('button', { name: /Mark as handled/ }));
    expect(screen.queryByLabelText('Note (optional)')).toBeNull();
  });

  it('says what a change of scope without extra days changes', async () => {
    vi.mocked(approvedChangesApi.list).mockResolvedValue(
      answer({ awaiting: [change({ days: 0, scope: { added: 2, removed: 1, changed: 0 } })] }),
    );
    renderCard();
    expect(await screen.findByText('Added: 2 · Removed: 1')).toBeTruthy();
    expect(screen.getByText('0')).toBeTruthy();
  });

  it('links an extension to its contract and says when no figure was recorded', async () => {
    vi.mocked(approvedChangesApi.list).mockResolvedValue(answer({ awaiting: [eot({ days: null })] }));
    renderCard();
    const link = await screen.findByRole('link', { name: 'EOT-1 Late access' });
    expect(link.getAttribute('href')).toBe('/contracts?highlight=c-1');
    expect(screen.getByText('Not recorded')).toBeTruthy();
    expect(screen.queryByRole('button', { name: 'Link' })).toBeNull();
  });

  it('lets the planner link two records of one extension and take it back', async () => {
    const also = [{ kind: 'change_order', id: 'co-1', code: 'CO-001', title: 'Extra basement', days: 12, linked: true }];
    vi.mocked(approvedChangesApi.list)
      .mockResolvedValueOnce(answer({ awaiting: [change(), eot()] }))
      .mockResolvedValue(answer({ awaiting: [eot({ also })] }));
    vi.mocked(approvedChangesApi.link).mockResolvedValue(answer());
    renderCard();
    fireEvent.click((await screen.findAllByRole('button', { name: 'Link' }))[0]);
    const select = screen.getByLabelText(/Same extension as/);
    fireEvent.change(select, { target: { value: 'contract_eot:eot-1' } });
    fireEvent.submit(select.closest('form'));
    await waitFor(() =>
      expect(approvedChangesApi.link).toHaveBeenCalledWith(
        's1',
        expect.objectContaining({ id: 'co-1' }),
        expect.objectContaining({ id: 'eot-1' }),
      ),
    );
    fireEvent.click(await screen.findByRole('button', { name: 'Unlink' }));
    await waitFor(() =>
      expect(approvedChangesApi.link).toHaveBeenLastCalledWith('s1', expect.objectContaining({ id: 'co-1' }), null),
    );
  });

  it('offers a schedule only when there are several, and brings a change over from another', async () => {
    vi.mocked(approvedChangesApi.list).mockResolvedValue(
      answer({ working_schedules: 2, elsewhere: [change({ schedule_id: 's2', schedule_name: 'Fit-out' })] }),
    );
    vi.mocked(approvedChangesApi.assign).mockResolvedValue(answer());
    renderCard();
    expect(await screen.findByText('Fit-out')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Belongs to this schedule' }));
    await waitFor(() =>
      expect(approvedChangesApi.assign).toHaveBeenCalledWith('s1', expect.objectContaining({ id: 'co-1' }), true),
    );
  });

  it('renders nothing when there is nothing to plan', async () => {
    vi.mocked(approvedChangesApi.list).mockResolvedValue(answer({ working: false }));
    renderCard();
    await waitFor(() => expect(approvedChangesApi.list).toHaveBeenCalled());
    expect(screen.queryByTestId('approved-changes')).toBeNull();
  });
});
