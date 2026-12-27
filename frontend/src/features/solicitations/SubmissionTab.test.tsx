import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest';
import { render, screen, cleanup, fireEvent, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { SubmissionTab } from './SubmissionTab';
import { solicitationsApi, type HistoryEvent, type Requirement, type Solicitation } from './api';
import { useAuthStore } from '@/stores/useAuthStore';

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, second?: string | (Record<string, unknown> & { defaultValue?: string })) =>
      typeof second === 'string'
        ? second
        : (second?.defaultValue ?? key).replace(/{{(\w+)}}/g, (_, name: string) => String(second?.[name])),
  }),
}));

const row: Solicitation = {
  id: 's1',
  title: 'School',
  owner_name: 'City',
  currency: 'EUR',
  status: 'estimating',
  bid_due_date: '2027-01-21',
  bid_validity_until: null,
  estimating_approved_at: null,
  bid_decision: 'bid',
  bid_decision_reason: '',
};

const item = (over: Partial<Requirement>): Requirement => ({
  id: 'r1',
  title: 'Signed bid form',
  kind: 'signature',
  mandatory: true,
  due_at: '2027-01-21T12:00:00Z',
  due_timezone: 'UTC',
  responsible: 'Anna',
  file_ref: '',
  status: 'open',
  reason: '',
  prepared_by_name: '',
  checked_by_name: '',
  overdue: false,
  self_checked: false,
  ...over,
});

const event = (over: Partial<HistoryEvent>): HistoryEvent => ({
  kind: 'bid_decision',
  subject: '',
  from_value: 'pending',
  to_value: 'bid',
  reason: 'good fit',
  user_name: 'Anna',
  recorded_at: '2026-12-27T10:00:00Z',
  decided_on: null,
  before_history: false,
  ...over,
});

const page = <T,>(items: T[]) => ({ items, total: items.length, offset: 0, limit: 200 });
const summary = { mandatory_total: 7, mandatory_checked: 5, mandatory_left: 2, mandatory_overdue: 0 };

function renderTab() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <SubmissionTab row={row} />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  useAuthStore.setState({ userRole: 'manager' });
  vi.spyOn(solicitationsApi, 'checklist').mockResolvedValue({
    ...page([item({}), item({ id: 'r2', title: 'Tax certificate', status: 'checked', checked_by_name: 'Boris', self_checked: true })]),
    summary,
  });
  vi.spyOn(solicitationsApi, 'history').mockResolvedValue(
    page([event({ before_history: true, recorded_at: null, decided_on: '2026-11-03', from_value: '' }), event({ from_value: 'bid', to_value: 'no_bid', reason: 'no crew' })]),
  );
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  useAuthStore.setState({ userRole: null });
});

describe('SubmissionTab', () => {
  it('says how many mandatory items are left and who checked an item alone', async () => {
    renderTab();
    expect((await screen.findByTestId('checklist-progress')).textContent).toBe('5 of 7 mandatory items checked, 2 left');
    const table = screen.getByTestId('checklist');
    expect(table.textContent).toContain('Boris');
    expect(table.textContent).toContain('Prepared and checked by the same person');
  });

  it('says that the checklist could not be loaded instead of calling it empty', async () => {
    vi.spyOn(solicitationsApi, 'checklist').mockRejectedValue(new Error('down'));
    renderTab();
    expect(await screen.findByText('Unable to load this section. Please try again.')).toBeTruthy();
    expect(screen.queryByText('No checklist items yet')).toBeNull();
  });

  it('asks for a reason before an item is marked as not applicable', async () => {
    const update = vi.spyOn(solicitationsApi, 'updateRequirement').mockResolvedValue(item({}));
    renderTab();
    fireEvent.change(await screen.findByLabelText('Status: Signed bid form'), { target: { value: 'not_applicable' } });
    expect(update).not.toHaveBeenCalled();
    const save = screen.getByTestId('checklist').querySelector('button:disabled') as HTMLButtonElement;
    expect(save.textContent).toContain('Save');
    fireEvent.change(screen.getByLabelText('Reason'), { target: { value: 'lump-sum bid' } });
    fireEvent.click(save);
    await waitFor(() => expect(update).toHaveBeenCalledWith('r1', { status: 'not_applicable', reason: 'lump-sum bid' }));
  });

  it('sends a deadline as an instant with the zone it was given in, and leaves an untouched one alone', async () => {
    const add = vi.spyOn(solicitationsApi, 'addRequirement').mockResolvedValue(item({}));
    const update = vi.spyOn(solicitationsApi, 'updateRequirement').mockResolvedValue(item({}));
    renderTab();
    await screen.findByTestId('checklist');
    const form = screen.getByTestId('checklist-form');
    fireEvent.change(form.querySelector('input')!, { target: { value: 'Bid bond' } });
    fireEvent.change(form.querySelector('input[type="datetime-local"]')!, { target: { value: '2027-01-21T13:00' } });
    fireEvent.click(screen.getByRole('button', { name: 'Add item' }));
    await waitFor(() => expect(add).toHaveBeenCalled());
    expect(add.mock.calls[0]![1]).toMatchObject({
      title: 'Bid bond',
      due_at: new Date('2027-01-21T13:00').toISOString(),
      due_timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
    });
    fireEvent.click(screen.getAllByRole('button', { name: 'Edit' })[0]!);
    fireEvent.submit(form);
    await waitFor(() => expect(update).toHaveBeenCalled());
    expect(update.mock.calls[0]![1]).not.toHaveProperty('due_at');
  });

  it('marks what was decided before the history was kept', async () => {
    renderTab();
    const rows = (await screen.findByTestId('solicitation-history')).querySelectorAll('li');
    expect(rows[0]!.textContent).toContain('Recorded before history was kept');
    expect(rows[1]!.textContent).toContain('no crew');
    expect(rows[1]!.textContent).not.toContain('Recorded before history was kept');
  });
});
