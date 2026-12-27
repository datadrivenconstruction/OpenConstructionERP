/**
 * The member page: figures come from the backend and are shown as they are, a finding is
 * worded from its details, and a member that is not set up only offers its bars.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, opts?: Record<string, unknown>) =>
      String(opts?.defaultValue ?? key).replace(/\{\{(\w+)\}\}/g, (_, name: string) => String(opts?.[name])),
    i18n: { language: 'en' },
  }),
  initReactI18next: { type: '3rdParty', init: () => undefined },
}));

const apiMocks = vi.hoisted(() => ({ apiGet: vi.fn(), apiPost: vi.fn(), apiPatch: vi.fn(), apiDelete: vi.fn() }));
vi.mock('@/shared/lib/api', async () => {
  const actual = await vi.importActual<Record<string, unknown>>('@/shared/lib/api');
  return { ...actual, ...apiMocks };
});

import { useAuthStore } from '@/stores/useAuthStore';
import { MemberPage } from '../MemberPage';

const PROJECT = '11111111-1111-4111-8111-111111111111';

const bar = (id: string, mark: string, extra: object) => ({
  id,
  project_id: PROJECT,
  member: 'C1',
  bar_mark: mark,
  shape_standard: 'BS8666',
  members_count: 4,
  lap_length_mm: null,
  steel_grade: null,
  ...extra,
});
const BARS = [
  bar('b1', '01', { shape_code: '00', diameter_mm: 20, bars_per_member: 8, cut_length_mm: '3900.0', weight_kg: '308.144' }),
  bar('b2', '02', { shape_code: '51', diameter_mm: 10, bars_per_member: 20, cut_length_mm: '1380.0', weight_kg: '68.150' }),
];
const EMPTY = {
  name: 'C1',
  member: null,
  bars: [],
  candidates: BARS,
  cutting_list: [],
  totals_by_diameter: [],
  total_weight_kg: '0',
  layout: null,
  tie_checks: [],
  drawing: null,
  inspections: [],
  findings: [],
};
const zone = (length_mm: string, spacing_mm: string, spaces: number) => ({
  length_mm,
  spacing_mm,
  spaces,
  even: true,
  actual_spacing_mm: spacing_mm,
});
const SET_UP = {
  ...EMPTY,
  member: {
    id: 'm1',
    project_id: PROJECT,
    name: 'C1',
    sheet_id: 's1',
    width_mm: '400.0',
    depth_mm: '400.0',
    length_mm: '3000.0',
    cover_mm: '40.0',
    tie_zones: [],
    ties: [{ bar_mark: '02', per_set: 1 }],
    lap_note: null,
    inspection_ids: [],
  },
  bars: BARS,
  candidates: [],
  total_weight_kg: '376.294',
  layout: {
    zones: [zone('600', '100', 6), zone('1800', '200', 9), zone('600', '100', 6)],
    tie_count: 22,
    total_length_mm: '3000',
  },
  tie_checks: [{ bar_mark: '02', per_set: 1, expected: 22, scheduled: 20, difference: -2 }],
  drawing: {
    state: 'changed',
    number: 'S-101',
    revision: 'A',
    title: 'Columns',
    document_id: 'd1',
    current_revision: 'B',
    current_sheet_id: 's2',
  },
  findings: [
    {
      rule_id: 'rebar_member.tie_count_matches_zones',
      severity: 'warning',
      message: 'raw',
      details: { bar_mark: '02', expected: 22, scheduled: 20 },
    },
  ],
};

function open(page: unknown, query = 'name=C1') {
  apiMocks.apiGet.mockImplementation(async (url: string) =>
    url.includes('/members/options/') ? { sheets: [], inspections: [] } : page,
  );
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[`/projects/${PROJECT}/rebar-schedule/member?${query}`]}>
        <Routes>
          <Route path="/projects/:projectId/rebar-schedule/member" element={<MemberPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => useAuthStore.setState({ userRole: 'editor' }));
afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe('MemberPage', () => {
  it('sends only the bars a person left ticked when the member is set up', async () => {
    apiMocks.apiPost.mockResolvedValue(SET_UP);
    open(EMPTY);
    fireEvent.click(await screen.findByLabelText('01'));
    fireEvent.click(screen.getByTestId('member-set-up'));
    fireEvent.change(await screen.findByLabelText('Length (mm) 1'), { target: { value: '3000' } });
    fireEvent.change(screen.getByLabelText('Spacing (mm) 1'), { target: { value: '150' } });
    fireEvent.click(screen.getByTestId('member-save'));
    await waitFor(() => expect(apiMocks.apiPost).toHaveBeenCalled());
    expect(apiMocks.apiPost.mock.calls[0]?.[1]).toMatchObject({
      project_id: PROJECT,
      name: 'C1',
      entry_ids: ['b2'],
      tie_zones: [{ length_mm: '3000', spacing_mm: '150' }],
    });
  });

  it('shows the missing ties and the replaced drawing, and takes the new revision on request', async () => {
    apiMocks.apiPatch.mockResolvedValue(SET_UP);
    open(SET_UP, 'id=m1');
    const findings = await screen.findByTestId('member-findings');
    expect(within(findings).getByText('Tie 02: the zones need 22 per member, the schedule has 20.')).toBeTruthy();
    expect(screen.getByText('400 x 400')).toBeTruthy();
    expect(screen.getByText('376.294 kg')).toBeTruthy();
    fireEvent.click(screen.getByText('Checked, use revision B'));
    await waitFor(() =>
      expect(apiMocks.apiPatch).toHaveBeenCalledWith('/v1/rebar-schedule/members/m1', { sheet_id: 's2' }),
    );
  });

  it('offers no editing to a viewer', async () => {
    useAuthStore.setState({ userRole: 'viewer' });
    open(EMPTY);
    await screen.findByLabelText('01');
    expect(screen.queryByTestId('member-set-up')).toBeNull();
  });
});
