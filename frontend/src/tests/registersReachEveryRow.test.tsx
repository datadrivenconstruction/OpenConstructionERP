// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// A register of 340 records arrives 100 at a time. Each page here has to say
// so, hand over the rest on request, and send its search and filters to the
// server instead of applying them to the loaded rows.

import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, cleanup, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import type { ReactElement } from 'react';

const api = vi.hoisted(() => ({ apiGet: vi.fn(), apiPost: vi.fn(), apiPatch: vi.fn(), apiDelete: vi.fn() }));

vi.mock('@/shared/lib/api', async () => {
  const actual = await vi.importActual<typeof import('@/shared/lib/api')>('@/shared/lib/api');
  return { ...actual, ...api };
});

vi.mock('@/features/insights', () => ({
  InsightsPanel: () => null,
  InsightsToggleButton: () => null,
  useModuleInsights: () => ({ open: false, toggle: vi.fn(), setOpen: vi.fn(), custom: [] }),
}));

import { CorrespondencePage } from '@/features/correspondence/CorrespondencePage';
import { RFIPage } from '@/features/rfi/RFIPage';
import { TasksPage } from '@/features/tasks/TasksPage';
import { boqApi } from '@/features/boq/api';
import { fetchBoqList } from '@/shared/lib/boqList';
import { useProjectContextStore } from '@/stores/useProjectContextStore';

const TOTAL = 340;
const STAMP = '2026-10-02T08:00:00Z';

type Row = Record<string, unknown> & { id: string };

const letters: Row[] = Array.from({ length: TOTAL }, (_, i) => ({
  id: `c-${i}`,
  project_id: 'p-1',
  reference_number: `COR-${i}`,
  subject: `Letter no ${i}.`,
  direction: 'outgoing',
  correspondence_type: 'letter',
  from_contact_id: null,
  to_contact_ids: [],
  date_sent: '2026-10-02',
  date_received: null,
  status: 'open',
  created_at: STAMP,
  updated_at: STAMP,
}));

const requests: Row[] = Array.from({ length: TOTAL }, (_, i) => ({
  id: `r-${i}`,
  project_id: 'p-1',
  rfi_number: `RFI-${i}`,
  subject: `Request no ${i}.`,
  question: 'Which level?',
  status: 'open',
  priority: 'normal',
  request_type: 'RFI',
  raised_by: 'u-2',
  created_at: STAMP,
  updated_at: STAMP,
}));

// The newest 100 are all open: the 40 finished ones sit on the last page.
const tasks: Row[] = Array.from({ length: TOTAL }, (_, i) => ({
  id: `t-${i}`,
  project_id: 'p-1',
  title: `Job no ${i}.`,
  task_type: 'task',
  status: i < 300 ? 'open' : 'completed',
  priority: 'normal',
  checklist: [],
  metadata: {},
  created_at: STAMP,
  updated_at: STAMP,
}));

const asked: URLSearchParams[] = [];

/** The list route: search over everything, then one page of at most 100. */
function serve(rows: Row[], text: string, params: URLSearchParams) {
  asked.push(params);
  const search = params.get('search');
  const found = search ? rows.filter((row) => String(row[text]).includes(search)) : rows;
  const offset = Number(params.get('offset') ?? 0);
  const limit = Math.min(Number(params.get('limit') ?? 50), 100);
  const status_counts: Record<string, number> = {};
  for (const row of found) status_counts[String(row.status)] = (status_counts[String(row.status)] ?? 0) + 1;
  return { items: found.slice(offset, offset + limit), total: found.length, offset, limit, status_counts };
}

function show(page: ReactElement, route: string) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[route]}>{page}</MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  asked.length = 0;
  useProjectContextStore.setState({ activeProjectId: 'p-1', activeProjectName: 'Tower' });
  api.apiGet.mockImplementation(async (path: string) => {
    const [route, query] = path.split('?');
    const params = new URLSearchParams(query);
    if (route === '/v1/correspondence/') return serve(letters, 'subject', params);
    if (route === '/v1/rfi/') return serve(requests, 'subject', params);
    if (route === '/v1/tasks/') return serve(tasks, 'title', params);
    if (route === '/v1/rfi/stats/') {
      return { total: TOTAL, by_status: { open: TOTAL }, open: TOTAL, overdue: 0, avg_days_to_response: null, awaiting_me: 7 };
    }
    if (route?.startsWith('/v1/locations') || route?.startsWith('/v1/approval-routes')) return [];
    if (route === '/v1/projects/') return [{ id: 'p-1', name: 'Tower' }];
    return query ? { items: [], total: 0, offset: 0, limit: 100 } : [];
  });
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

const LOAD_MORE = /load more/i;

describe('the correspondence log', () => {
  it('says how much is shown and reads on to the last letter', async () => {
    show(<CorrespondencePage />, '/correspondence');
    await screen.findByText('Letter no 0.');
    expect(screen.queryByText('Letter no 339.')).toBeNull();
    for (const shown of [100, 200, 300]) {
      await screen.findByText(new RegExp(`${shown} of ${TOTAL}`));
      fireEvent.click(await screen.findByRole('button', { name: LOAD_MORE }));
    }
    await screen.findByText('Letter no 339.');
    expect(screen.queryByRole('button', { name: LOAD_MORE })).toBeNull();
  }, 60_000);

  it('finds a letter that was never loaded', async () => {
    show(<CorrespondencePage />, '/correspondence');
    await screen.findByText('Letter no 0.');
    fireEvent.change(screen.getByLabelText(/search correspondence/i), { target: { value: 'no 339.' } });
    await screen.findByText(/339\./);
    expect(asked[asked.length - 1]!.get('search')).toBe('no 339.');
  }, 60_000);
});

describe('the request register', () => {
  it('reads on past the first hundred', async () => {
    show(<RFIPage />, '/rfi');
    await screen.findAllByText('Request no 0.');
    await screen.findByText(new RegExp(`100 of ${TOTAL}`));
    fireEvent.click(screen.getByRole('button', { name: LOAD_MORE }));
    await screen.findAllByText('Request no 150.');
  }, 60_000);

  it('asks the server for the quick view and shows its count', async () => {
    show(<RFIPage />, '/rfi');
    await screen.findAllByText('Request no 0.');
    const chip = await screen.findByRole('button', { name: /court.*7|awaiting.*7/i });
    fireEvent.click(chip);
    await waitFor(() => expect(asked.some((params) => params.get('view') === 'awaiting')).toBe(true));
  }, 60_000);
});

describe('the task board', () => {
  it('counts each column on the server and fills a column whose cards sit on a later page', async () => {
    show(<TasksPage />, '/tasks');
    await screen.findByText('Job no 0.');
    expect(screen.queryByText('Job no 339.')).toBeNull();
    const note = await screen.findByText(/\b0 of 40\b/);
    fireEvent.click(within(note.parentElement!).getByRole('button', { name: LOAD_MORE }));
    await screen.findByText('Job no 339.', undefined, { timeout: 20_000 });
  }, 60_000);

  it('searches every task', async () => {
    show(<TasksPage />, '/tasks');
    await screen.findByText('Job no 0.');
    fireEvent.change(screen.getByPlaceholderText(/search/i), { target: { value: 'no 339.' } });
    await screen.findByText(/339\./);
  }, 60_000);
});

describe('the bills of a project', () => {
  const bills = Array.from({ length: 130 }, (_, i) => ({ id: `b-${i}`, name: `Bill ${i}` }));

  it('are read to the last one', async () => {
    api.apiGet.mockImplementation(async (path: string) => {
      const params = new URLSearchParams(path.split('?')[1]);
      const offset = Number(params.get('offset') ?? 0);
      return bills.slice(offset, offset + Number(params.get('limit') ?? 50));
    });
    expect(await fetchBoqList('p-1')).toHaveLength(130);
  });

  it('are read to the last one for several projects at once', async () => {
    api.apiPost.mockImplementation(async (path: string, body: { project_ids: string[] }) => {
      const params = new URLSearchParams(path.split('?')[1]);
      const offset = Number(params.get('offset') ?? 0);
      const all: Record<string, unknown[]> = { big: bills, small: bills.slice(0, 2) };
      return Object.fromEntries(
        body.project_ids.map((id) => [id, all[id]!.slice(offset, offset + Number(params.get('limit') ?? 50))]),
      );
    });
    const read = await boqApi.listForProjects(['big', 'small']);
    expect(read.big).toHaveLength(130);
    expect(read.small).toHaveLength(2);
    expect(api.apiPost).toHaveBeenCalledTimes(2);
  });
});
