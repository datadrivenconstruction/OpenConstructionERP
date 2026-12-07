// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MaterialsPanel, cutWastePct, reusedPieces } from '../materials/MaterialsPanel';
import { LayoutPreview } from '../materials/LayoutPreview';
import { SeamPreview, outline, applyPose } from '../materials/SeamPreview';
import { StitchPanel, type StitchSheetSource } from '../materials/StitchPanel';
import type { RollPlan, StitchResult } from '../materials/materialsApi';
import server from './fixtures/materialsServer.json';

const api = vi.hoisted(() => ({ listPresets: vi.fn(), orderQuantities: vi.fn(), planRolls: vi.fn(), planSheets: vi.fn(), stitchSheets: vi.fn() }));
vi.mock('../materials/materialsApi', async (orig) => ({ ...(await orig<object>()), ...api }));
vi.mock('@/features/boq/api', () => ({ boqApi: { list: vi.fn().mockResolvedValue([]) } }));

const room = server.rolls_0 as unknown as RollPlan;
const wrap = (ui: React.ReactElement) => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })}>{ui}</QueryClientProvider>);
const region = { polygon: [[0, 0], [6.2, 0], [6.2, 4.1], [3, 4.1], [3, 2.5], [0, 2.5]] as [number, number][], lengthUnit: 'm' as const };

beforeEach(() => {
  for (const f of Object.values(api)) f.mockReset();
  api.listPresets.mockResolvedValue({ presets: [] });
});

describe('roll result', () => {
  it('lists every strip, 1-based, grouped by roll, with the leftover on each roll', async () => {
    api.planRolls.mockResolvedValue(room);
    wrap(<MaterialsPanel region={region} base={null} projectId="p" />);
    fireEvent.click(screen.getByTestId('materials-run'));
    await screen.findByTestId('cut-list');
    const strips = new Set(room.cut_list.map((c) => c.strip));
    expect(strips.size).toBe(room.strip_count);
    expect(screen.getAllByTestId('cut-row')).toHaveLength(room.cut_list.length);
    expect(screen.queryByText('0')).toBeNull();
    for (const r of new Set(room.cut_list.map((c) => c.roll))) expect(within(screen.getByTestId(`cut-roll-${r}`)).getByText(/left on the roll/)).toBeTruthy();
    expect(screen.queryAllByText('from leftover').length).toBe(reusedPieces(room.cut_list).size);
  });

  it('explains the direction instead of a bare angle and gives every card a hint line', async () => {
    api.planRolls.mockResolvedValue(room);
    wrap(<MaterialsPanel region={region} base={null} projectId="p" />);
    fireEvent.click(screen.getByTestId('materials-run'));
    await screen.findByTestId('roll-stats');
    expect(screen.getByText(/wide, along 0°/)).toBeTruthy();
    expect(screen.getByLabelText(/Roll direction/i)).toBeTruthy();
    expect(screen.getByTestId('stat-info').getAttribute('title')).toMatch(/net area/);
  });

  it('offers a one-click 90 degree rotation and shows the waste it would give', async () => {
    const slivered = { ...room, sliver_strips: 1 };
    const rotated = server.rolls_90 as unknown as RollPlan;
    api.planRolls.mockImplementation(async (b: { direction_deg: number | null }) => (b.direction_deg === 90 ? rotated : slivered));
    wrap(<MaterialsPanel region={region} base={null} projectId="p" />);
    fireEvent.click(screen.getByTestId('materials-run'));
    const callout = await screen.findByTestId('sliver-callout');
    const [from, to] = [cutWastePct(slivered, 1.83), cutWastePct(rotated, 1.83)];
    expect(from).not.toBeCloseTo(to, 1);
    await waitFor(() => expect(within(callout).getByTestId('sliver-delta').textContent).toContain(`${from.toFixed(1)} % to ${to.toFixed(1)} %`));
    expect(within(callout).getByTestId('sliver-delta').textContent).toContain(`${to - from > 0 ? '+' : '−'}${Math.abs(to - from).toFixed(1)}`);
    fireEvent.click(screen.getByTestId('rotate-90'));
    await waitFor(() => expect(api.planRolls.mock.calls.at(-1)![0].direction_deg).toBe(90));
    await waitFor(() => expect(screen.queryByTestId('sliver-callout')).toBeNull());
    expect((screen.getByLabelText(/Roll direction/i) as HTMLSelectElement).value).toBe('90');
  });

  it('sends the narrowest accepted strip so slivers can be detected at all', async () => {
    api.planRolls.mockResolvedValue(room);
    wrap(<MaterialsPanel region={region} base={null} projectId="p" />);
    fireEvent.change(screen.getByLabelText(/Narrowest strip/i), { target: { value: '0.5' } });
    fireEvent.click(screen.getByTestId('materials-run'));
    await screen.findByTestId('cut-list');
    expect(api.planRolls.mock.calls[0]![0].roll.min_strip_width).toBe(0.5);
  });
});

describe('offcut reuse tag', () => {
  const cut = (roll: number, strip: number, start: number) => ({ roll, strip, part: 1, start, length: 2 });
  it('does not tag consecutive cuts from the same roll', () => {
    expect(reusedPieces([cut(1, 1, 0), cut(1, 2, 2), cut(1, 3, 4)]).size).toBe(0);
  });
  it('tags a piece that fills an earlier roll while a lower strip went to a later roll', () => {
    const list = [cut(1, 1, 0), cut(1, 4, 2), cut(2, 2, 0), cut(2, 3, 2)];
    expect([...reusedPieces(list)].map((c) => c.strip)).toEqual([4]);
  });
  it('shows no tag in the list for a layout of consecutive cuts', async () => {
    api.planRolls.mockResolvedValue({ ...room, cut_list: [cut(1, 1, 0), cut(1, 2, 2), cut(1, 3, 4)] });
    wrap(<MaterialsPanel region={region} base={null} projectId="p" />);
    fireEvent.click(screen.getByTestId('materials-run'));
    await screen.findByTestId('cut-list');
    expect(screen.queryByText('from leftover')).toBeNull();
  });
});

describe('roll layout drawing', () => {
  it('labels seams with their lengths, strips with roll numbers and the narrow strip with its width', () => {
    render(<LayoutPreview kind="rolls" plan={room} label="x" />);
    expect(screen.getAllByTestId('roll-strip')).toHaveLength(room.strip_count);
    const labels = screen.getAllByTestId('roll-seam-label').map((n) => n.textContent);
    expect(labels).toHaveLength(room.seams.length);
    expect(labels.every((l) => /^\d+(\.\d+)? m$/.test(l ?? ''))).toBe(true);
    expect(screen.getAllByTestId('roll-strip-label').map((n) => n.textContent)).toContain('R1/3 · S1');
    expect(screen.getAllByTestId('roll-narrow-width').length).toBeGreaterThan(0); // 6.2 m room, 1.83 m rolls: last strip is narrow
  });
});

describe('seam preview geometry (real server output)', () => {
  const res = server.stitch.result as unknown as StitchResult;
  const sheets = server.stitch.sheets.map((s) => ({ ...s, segments: [] }));
  const check = res.checks[0]!;

  it('puts the sheets edge to edge on the seam and every marker on the seam line', () => {
    const sx = (check.seam as [number, number][])[0]![0];
    const [oa, ob] = [outline(sheets[0]!, res.poses.A!), outline(sheets[1]!, res.poses.B!)];
    expect(Math.max(...oa.map((p) => p[0]))).toBeCloseTo(sx, 6);
    expect(Math.min(...ob.map((p) => p[0]))).toBeCloseTo(sx, 6);
    expect(check.pairs.length).toBeGreaterThan(0);
    for (const p of check.pairs) {
      expect(p.a[0]).toBeCloseTo(sx, 6);
      expect(p.b[0]).toBeCloseTo(sx, 6);
    }
    expect(applyPose(res.poses.B!, [0, 0])[0]).toBeCloseTo(sx, 6);
  });

  it('draws one marker per matched pair', () => {
    render(<SeamPreview sheets={sheets} poses={res.poses} check={check} label="seam" />);
    expect(screen.getAllByTestId('seam-pair')).toHaveLength(check.pairs.length);
  });
});

describe('stitch next step', () => {
  const res = server.stitch.result as unknown as StitchResult;
  const src = (id: string): StitchSheetSource => ({ id, label: `Level ${id}`, width: 50, height: 60, scale: 1, loadSegments: async () => [] });

  it('offers the candidate shifts as chips; picking one re-checks with that shift', async () => {
    api.stitchSheets.mockResolvedValue(res);
    wrap(<StitchPanel sheets={[src('A'), src('B')]} projectId="p" />);
    fireEvent.click(screen.getByLabelText('Level A'));
    fireEvent.click(screen.getByLabelText('Level B'));
    fireEvent.click(screen.getByTestId('stitch-run'));
    await screen.findByTestId('seam-next');
    const chips = screen.getAllByTestId('seam-candidate');
    expect(chips.length).toBe(res.checks[0]!.candidates!.length);
    expect(screen.getAllByText('Level A → Level B').length).toBeGreaterThan(0);
    fireEvent.click(chips[2]!);
    await waitFor(() => expect(api.stitchSheets).toHaveBeenCalledTimes(2));
    expect(api.stitchSheets.mock.calls[1]![0].joins[0].manual_along_m).toBe(res.checks[0]!.candidates![2]!.along_m);
  });
});
