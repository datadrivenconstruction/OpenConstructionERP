// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { StitchPanel, type StitchSheetSource } from '../materials/StitchPanel';
import type { SeamCheck, StitchResult } from '../materials/materialsApi';

const stitch = vi.fn();
vi.mock('../materials/materialsApi', async (orig) => ({ ...(await orig<object>()), stitchSheets: (b: unknown) => stitch(b) }));

const sheet = (id: string, segs: { x1: number; y1: number; x2: number; y2: number }[] | null): StitchSheetSource => ({
  id,
  label: `Sheet ${id}`,
  width: 1000,
  height: 800,
  scale: 0.01,
  loadSegments: async () => segs,
});

const check = (status: SeamCheck['status'], extra: Partial<SeamCheck> = {}): SeamCheck => ({
  a: 'a', b: 'b', status, reason: status === 'verified' ? 'ok' : 'no_features', message: 'm', placed_by: status === 'verified' ? 'geometry' : 'nominal',
  matches: 4, coverage: 0.9, rms_m: 0.002, seam: [[10, 0], [10, 8]], pairs: [{ a: [10, 1], b: [10, 1], gap_m: 0 }], unmatched: [{ sheet: 'a', at: [10, 5] }], ...extra,
});
const result = (checks: SeamCheck[], verified: boolean, unplaced: string[] = []): StitchResult => ({
  verified, unplaced, checks,
  poses: { a: { scale: 0.01, theta_deg: 0, tx: 0, ty: 0 }, b: { scale: 0.01, theta_deg: 0, tx: 10, ty: 0 } },
} as unknown as StitchResult);

const mount = (sheets: StitchSheetSource[]) =>
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { mutations: { retry: false } } })}>
      <StitchPanel sheets={sheets} projectId="p1" />
    </QueryClientProvider>,
  );
const pick = (...labels: string[]) => labels.forEach((l) => fireEvent.click(screen.getByLabelText(l)));

beforeEach(() => {
  stitch.mockReset();
});

describe('StitchPanel', () => {
  it('shows the empty state when there are no sheets and blocks running', () => {
    mount([]);
    expect(screen.getByTestId('stitch-no-sheets')).toBeTruthy();
    expect((screen.getByTestId('stitch-run') as HTMLButtonElement).disabled).toBe(true);
  });

  it('needs two picked sheets, then sends them in pick order with trimmed linework and the chosen seam sides', async () => {
    stitch.mockResolvedValue(result([check('verified')], true));
    const far = { x1: 500, y1: 0, x2: 500, y2: 800 };
    const near = { x1: 990, y1: 0, x2: 990, y2: 800 };
    mount([sheet('a', [far, near]), sheet('b', [far])]);
    pick('Sheet b', 'Sheet a');
    expect((screen.getByTestId('stitch-run') as HTMLButtonElement).disabled).toBe(false);
    fireEvent.click(screen.getByTestId('stitch-run'));
    await waitFor(() => expect(stitch).toHaveBeenCalledTimes(1));
    const body = stitch.mock.calls[0]![0];
    expect(body.joins).toEqual([expect.objectContaining({ a: 'b', b: 'a', a_side: 'right', b_side: 'left', mode: 'abut', manual_along_m: null })]);
    const a = body.sheets.find((s: { id: string }) => s.id === 'a');
    expect(a.segments).toEqual([]); // left side of a: neither the mid line nor the right-edge line is near the left edge
    const b = body.sheets.find((s: { id: string }) => s.id === 'b');
    expect(b.segments).toEqual([]);
  });

  it('shows a verified seam with its preview and no manual controls', async () => {
    stitch.mockResolvedValue(result([check('verified')], true));
    mount([sheet('a', []), sheet('b', [])]);
    pick('Sheet a', 'Sheet b');
    fireEvent.click(screen.getByTestId('stitch-run'));
    expect((await screen.findByTestId('seam-0')).getAttribute('data-status')).toBe('verified');
    expect(screen.getByTestId('stitch-summary').textContent).toMatch(/verified/i);
    expect(screen.getByTestId('seam-preview')).toBeTruthy();
    expect(screen.getAllByTestId('seam-pair')).toHaveLength(1);
    expect(screen.queryByTestId('seam-manual')).toBeNull();
  });

  it('never presents an unverified or failed seam as ok and lists sheets that were not joined', async () => {
    stitch.mockResolvedValue(result([check('unverified'), check('failed', { a: 'b', b: 'c', reason: 'geometry_mismatch' })], false, ['d']));
    mount([sheet('a', []), sheet('b', []), sheet('c', [])]);
    pick('Sheet a', 'Sheet b', 'Sheet c');
    fireEvent.click(screen.getByTestId('stitch-run'));
    await screen.findByTestId('seam-1');
    expect(screen.getByTestId('seam-0').getAttribute('data-status')).toBe('unverified');
    expect(screen.getByTestId('seam-1').getAttribute('data-status')).toBe('failed');
    expect(screen.getByTestId('stitch-summary').textContent).toMatch(/not every seam/i);
    expect(screen.getByTestId('stitch-unplaced').textContent).toContain('d');
    expect(screen.getAllByTestId('seam-manual')).toHaveLength(2);
    expect(screen.getAllByTestId('seam-unmatched')).toHaveLength(2);
  });

  it('re-runs with the manual shift for that seam only', async () => {
    stitch.mockResolvedValueOnce(result([check('unverified')], false)).mockResolvedValueOnce(result([check('verified', { placed_by: 'manual' })], true));
    mount([sheet('a', []), sheet('b', [])]);
    pick('Sheet a', 'Sheet b');
    fireEvent.click(screen.getByTestId('stitch-run'));
    await screen.findByTestId('seam-manual');
    fireEvent.change(screen.getByLabelText(/shift along the seam/i), { target: { value: '0.25' } });
    fireEvent.click(screen.getByTestId('seam-manual-run'));
    await waitFor(() => expect(stitch).toHaveBeenCalledTimes(2));
    expect(stitch.mock.calls[1]![0].joins[0].manual_along_m).toBe(0.25);
    expect(await screen.findByText(/placed by hand/i)).toBeTruthy();
  });

  it('refuses a non-numeric manual shift', async () => {
    stitch.mockResolvedValue(result([check('unverified')], false));
    mount([sheet('a', []), sheet('b', [])]);
    pick('Sheet a', 'Sheet b');
    fireEvent.click(screen.getByTestId('stitch-run'));
    await screen.findByTestId('seam-manual');
    fireEvent.change(screen.getByLabelText(/shift along the seam/i), { target: { value: 'abc' } });
    expect((screen.getByTestId('seam-manual-run') as HTMLButtonElement).disabled).toBe(true);
  });

  it('sends the overlap only in overlap mode and surfaces server errors', async () => {
    stitch.mockImplementation(async () => { throw new Error('boom'); });
    mount([sheet('a', []), sheet('b', [])]);
    pick('Sheet a', 'Sheet b');
    fireEvent.click(screen.getByLabelText(/overlap at the match line/i));
    fireEvent.change(screen.getByLabelText(/overlap by/i), { target: { value: '0.5' } });
    fireEvent.click(screen.getByTestId('stitch-run'));
    const el = await screen.findByTestId('stitch-error');
    expect(el.textContent).toBe('boom');
    expect(stitch.mock.calls[0]![0].joins[0]).toEqual(expect.objectContaining({ mode: 'overlap', overlap_m: 0.5 }));
  });
});
