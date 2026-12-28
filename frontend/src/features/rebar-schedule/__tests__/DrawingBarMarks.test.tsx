/**
 * Bar marks read from a drawing: the suggestions list and Use filling the schedule form.
 * Fixtures follow BarMarkSuggestionsResponse in backend/app/modules/rebar_schedule/schemas.py
 * (Decimal columns arrive as strings). Only the HTTP layer and the drawing list are mocked.
 */

import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, opts?: { defaultValue?: string }) => opts?.defaultValue ?? key,
    i18n: { language: 'en' },
  }),
  initReactI18next: { type: '3rdParty', init: () => undefined },
}));

const apiMocks = vi.hoisted(() => ({ apiGet: vi.fn(), apiPost: vi.fn(), apiDelete: vi.fn(), downloadWithAuth: vi.fn() }));
vi.mock('@/shared/lib/api', async () => {
  const actual = await vi.importActual<Record<string, unknown>>('@/shared/lib/api');
  return { ...actual, ...apiMocks };
});
const dwgMocks = vi.hoisted(() => ({ fetchDrawings: vi.fn() }));
vi.mock('@/features/dwg-takeoff/api', () => dwgMocks);

import { BarBendingSchedulePanel } from '../BarBendingSchedulePanel';

const PROJECT_ID = '11111111-1111-4111-8111-111111111111';
const DRAWING_ID = '33333333-3333-4333-8333-333333333333';

const SUGGESTION = {
  text: '5 Ø12 L=3400',
  bar_mark: '03',
  bar_type: 'Ø',
  diameter_mm: '12',
  count: 5,
  spacing_mm: null,
  length_mm: '3400',
  unit_weight_kg_m: '0.8889',
  total_length_m: '17.000',
  weight_kg: '15.111',
  confidence: 0.85,
  assumptions: [],
  occurrences: 2,
  layer: 'S-REINF',
  position: [1, 2],
};

function setup(items: unknown[]) {
  dwgMocks.fetchDrawings.mockResolvedValue([
    { id: DRAWING_ID, project_id: PROJECT_ID, name: 'Slab S1', filename: 's1.dwg', status: 'ready' },
  ]);
  apiMocks.apiGet.mockImplementation(async (url: string) => {
    if (url.includes('/shape-codes/'))
      return [
        { standard: 'BS8666', code: '00', description: 'Straight', dimensions: ['A'], formula: 'A' },
        { standard: 'IS2502', code: 'A', description: 'Straight', dimensions: ['A'], formula: 'A' },
      ];
    if (url.includes('/bbs/from-drawing/')) return { drawing_id: DRAWING_ID, texts_read: 7, items };
    if (url.includes('/bbs/validation/')) return { status: 'passed', results: [] };
    if (url.includes('/bbs/')) return { items: [], totals_by_diameter: [], total_weight_kg: '0' };
    throw new Error(`unexpected GET ${url}`);
  });
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <BarBendingSchedulePanel projectId={PROJECT_ID} />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

async function readMarks() {
  const select = await screen.findByRole('combobox', { name: 'Drawing' });
  await screen.findByRole('option', { name: 'Slab S1' });
  fireEvent.change(select, { target: { value: DRAWING_ID } });
  fireEvent.click(screen.getByRole('button', { name: 'Read bar marks' }));
}

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe('DrawingBarMarks', () => {
  it('lists suggestions with confidence and fills the form on Use without saving', async () => {
    setup([SUGGESTION]);
    await readMarks();
    expect(await screen.findByText('5 Ø12 L=3400')).toBeTruthy();
    expect(apiMocks.apiGet).toHaveBeenCalledWith(`/v1/rebar-schedule/bbs/from-drawing/?drawing_id=${DRAWING_ID}`);
    expect(screen.getByText('15.111')).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: 'Use' }));
    expect((screen.getByRole('textbox', { name: 'Bar mark' }) as HTMLInputElement).value).toBe('03');
    expect((screen.getByRole('spinbutton', { name: 'Bars each' }) as HTMLInputElement).value).toBe('5');
    expect((screen.getByRole('combobox', { name: 'Shape code' }) as HTMLSelectElement).value).toBe('00');
    expect((screen.getByRole('spinbutton', { name: 'A (mm)' }) as HTMLInputElement).value).toBe('3400');
    expect(apiMocks.apiPost).not.toHaveBeenCalled();
  });

  it('keeps a diameter outside the metric list selectable', async () => {
    setup([{ ...SUGGESTION, text: '4 #5 @ 12"', diameter_mm: '15.9', length_mm: null, bar_mark: null }]);
    await readMarks();
    fireEvent.click(await screen.findByRole('button', { name: 'Use' }));
    expect((screen.getByRole('combobox', { name: 'Dia (mm)' }) as HTMLSelectElement).value).toBe('15.9');
  });

  it('says so when the drawing has no callouts', async () => {
    setup([]);
    await readMarks();
    await waitFor(() => expect(screen.getByText('No bar callouts found in the drawing text.')).toBeTruthy());
  });
});
