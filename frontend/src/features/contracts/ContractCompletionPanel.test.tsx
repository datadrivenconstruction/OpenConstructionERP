// @ts-nocheck
/**
 * The contractual completion date: one optional line until somebody records it,
 * then the agreed date, each extension with its source, the revised date and the forecast.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';

vi.mock('./completionApi', async (original) => ({
  ...(await original()),
  completionApi: { get: vi.fn(), save: vi.fn(), count: vi.fn(), forProject: vi.fn() },
}));

import { ContractCompletionStrip } from '@/features/schedule/ContractCompletionStrip';
import { completionApi } from './completionApi';
import { ContractCompletionPanel } from './ContractCompletionPanel';

const completion = (over = {}) => ({
  contract_id: 'c1',
  completion_date: null,
  source: null,
  day_basis: 'calendar',
  calendar_id: null,
  calendar_missing: false,
  calendars: [{ id: 'cal', name: 'Site' }],
  extensions: [],
  unassigned: [],
  granted_days: null,
  revised_date: null,
  stated_date: null,
  stated_source: null,
  forecasts: [],
  ...over,
});
const extension = (over = {}) => ({
  kind: 'contract_eot',
  id: 'e1',
  code: 'EOT-1',
  title: 'Late access',
  days: 10,
  decided_at: '2026-02-10',
  also: [],
  may_repeat: [],
  assigned: false,
  ...over,
});
const recorded = { completion_date: '2026-06-30', granted_days: 10, revised_date: '2026-07-10' };

function show(node) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>{node}</MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => Object.values(completionApi).forEach((fn) => vi.mocked(fn).mockReset()));

describe('ContractCompletionPanel', () => {
  it('asks nothing of a contract without a date and records one with its source', async () => {
    vi.mocked(completionApi.get).mockResolvedValue(completion());
    vi.mocked(completionApi.save).mockResolvedValue(completion(recorded));
    show(<ContractCompletionPanel contractId="c1" />);
    fireEvent.click(await screen.findByRole('button', { name: 'Add' }));
    expect(screen.queryByText('Revised date')).toBeNull();
    fireEvent.change(screen.getByLabelText('Agreed date'), { target: { value: '2026-06-30' } });
    fireEvent.change(screen.getByLabelText('Source'), { target: { value: ' Clause 8.2 ' } });
    fireEvent.change(screen.getByLabelText('Extensions are counted in'), { target: { value: 'working' } });
    fireEvent.change(screen.getByLabelText('Work calendar'), { target: { value: 'cal' } });
    fireEvent.submit(screen.getByLabelText('Source').closest('form'));
    await waitFor(() =>
      expect(completionApi.save).toHaveBeenCalledWith('c1', {
        completion_date: '2026-06-30',
        source: 'Clause 8.2',
        day_basis: 'working',
        calendar_id: 'cal',
      }),
    );
  });

  it('shows the extensions, what may be the same one, and the forecast with its difference', async () => {
    vi.mocked(completionApi.get).mockResolvedValue(
      completion({
        ...recorded,
        extensions: [extension({ may_repeat: ['CO-1'] })],
        stated_date: '2026-07-14',
        stated_source: 'EOT-1',
        forecasts: [{ schedule_id: 's1', name: 'Programme', finish: '2026-07-18', difference_days: 8 }],
      }),
    );
    show(<ContractCompletionPanel contractId="c1" />);
    expect(await screen.findByText('EOT-1 Late access')).toBeTruthy();
    expect(screen.getByText(/Same number of days as CO-1/)).toBeTruthy();
    expect(screen.getByText(/Date stated in EOT-1/)).toBeTruthy();
    expect(screen.getByText('+8')).toBeTruthy();
  });

  it('counts an extension that names no contract only on request', async () => {
    vi.mocked(completionApi.get).mockResolvedValue(
      completion({ ...recorded, unassigned: [extension({ kind: 'change_order', id: 'co', code: 'CO-3' })] }),
    );
    vi.mocked(completionApi.count).mockResolvedValue(completion(recorded));
    show(<ContractCompletionPanel contractId="c1" />);
    fireEvent.click(await screen.findByRole('button', { name: 'Count on this contract' }));
    await waitFor(() =>
      expect(completionApi.count).toHaveBeenCalledWith('c1', expect.objectContaining({ id: 'co' }), true),
    );
  });

  it('says why there is no revised date', async () => {
    vi.mocked(completionApi.get).mockResolvedValue(
      completion({ completion_date: '2026-06-30', extensions: [extension({ days: null })] }),
    );
    show(<ContractCompletionPanel contractId="c1" />);
    expect(await screen.findByText(/granted without a number of days/)).toBeTruthy();
  });
});

describe('ContractCompletionStrip', () => {
  it('sets the finish of this schedule beside the revised date', async () => {
    vi.mocked(completionApi.forProject).mockResolvedValue([
      {
        contract_id: 'c1',
        code: 'C-1',
        title: 'Main works',
        ...recorded,
        forecasts: [
          { schedule_id: 's2', name: 'Other', finish: '2026-09-01', difference_days: 53 },
          { schedule_id: 's1', name: 'Programme', finish: '2026-07-07', difference_days: -3 },
        ],
      },
    ]);
    show(<ContractCompletionStrip projectId="p1" scheduleId="s1" />);
    expect(await screen.findByText('-3')).toBeTruthy();
    expect(screen.queryByText('+53')).toBeNull();
  });

  it('is absent when no contract states a date', async () => {
    vi.mocked(completionApi.forProject).mockResolvedValue([]);
    const { container } = show(<ContractCompletionStrip projectId="p1" scheduleId="s1" />);
    await waitFor(() => expect(completionApi.forProject).toHaveBeenCalled());
    expect(container.innerHTML).toBe('');
  });
});
