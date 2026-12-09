// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MaterialsPanel } from '../materials/MaterialsPanel';
import { TakeoffMaterialsMount } from '../materials/TakeoffMaterialsMount';

const api = vi.hoisted(() => ({ listPresets: vi.fn(), orderQuantities: vi.fn(), planRolls: vi.fn(), planSheets: vi.fn() }));
vi.mock('../materials/materialsApi', async (orig) => ({ ...(await orig<object>()), ...api }));
const boq = vi.hoisted(() => ({ list: vi.fn() }));
vi.mock('@/features/boq/api', () => ({ boqApi: boq }));
const asm = vi.hoisted(() => ({ create: vi.fn(), addComponent: vi.fn(), applyToBoq: vi.fn() }));
vi.mock('@/features/assemblies/api', () => ({ assembliesApi: asm }));
vi.mock('@/shared/ui/WideModal', () => ({ WideModal: ({ open, children, title }: { open: boolean; children: React.ReactNode; title: string }) => (open ? <div role="dialog" aria-label={title}>{children}</div> : null) }));

const assembly = {
  code: 'TKM-1', name: 'Plaster', unit: 'set', category: 'takeoff',
  parameters: [{ name: 'base', kind: 'input', value: '100', unit: 'm2', description: '' }],
  components: [{ description: 'Plaster', unit: 'kg', quantity: 1200, factor: 1, unit_cost: '0', resource_type: 'material', quantity_formula: 'ceil(base * 12)', sort_order: 0, metadata: {} }],
  metadata: {},
};
const orderResult = {
  base_qty: '100', base_unit: 'm2', assembly,
  lines: [{ key: 'plaster', label: 'Plaster', base_qty: '100', gross_need: '1200', need_unit: 'kg', packs: 48, pack_unit: 'bag 25 kg', purchased_qty: '1200', surplus_qty: '0', formula: 'ceil(base * 12)', trace: '100 x 12', warnings: [] }],
};

const wrap = (ui: React.ReactElement) => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { mutations: { retry: false }, queries: { retry: false } } })}>{ui}</QueryClientProvider>);

beforeEach(() => {
  for (const f of Object.values({ ...api, ...boq, ...asm })) f.mockReset();
  api.listPresets.mockResolvedValue({ presets: [{ key: 'plaster', label: 'Plaster', basis: 'area', unit: 'm2' }, { key: 'skirting', label: 'Skirting', basis: 'length', unit: 'm' }] });
  boq.list.mockResolvedValue([{ id: 'b1', name: 'Main bill' }]);
});

describe('MaterialsPanel flow: measurement -> order quantities -> bill', () => {
  it('orders from the measured area, then adds the assembly to the bill with the measured value', async () => {
    api.orderQuantities.mockResolvedValue(orderResult);
    asm.create.mockResolvedValue({ id: 'asm1' });
    asm.applyToBoq.mockResolvedValue({ position_id: 'pos1' });
    wrap(<MaterialsPanel region={null} base={{ qty: 100, unit: 'm2', basis: 'area' }} projectId="p1" />);
    await screen.findByRole('option', { name: 'Plaster' });
    expect(screen.queryByRole('option', { name: 'Skirting' })).toBeNull(); // wrong basis filtered out
    fireEvent.click(screen.getByTestId('materials-run'));
    await screen.findByTestId('order-lines');
    expect(api.orderQuantities).toHaveBeenCalledWith(expect.objectContaining({ base_qty: 100, base_unit: 'm2', preset: 'plaster', project_id: 'p1' }));
    await waitFor(() => expect((screen.getByTestId('bill-add') as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(screen.getByTestId('bill-add'));
    await waitFor(() => expect(asm.applyToBoq).toHaveBeenCalled());
    expect(asm.create).toHaveBeenCalledWith(expect.objectContaining({ unit: 'set', project_id: 'p1' }));
    expect(asm.addComponent).toHaveBeenCalledWith('asm1', expect.objectContaining({ quantity_formula: 'ceil(base * 12)', unit_cost: 0 }));
    expect(asm.applyToBoq).toHaveBeenCalledWith('asm1', 'b1', 1, { base: 100 });
    expect((await screen.findByTestId('bill-added')).textContent).toMatch(/Added/);
    expect(screen.queryByTestId('bill-add')).toBeNull();
  });

  it('shows a bill error and keeps the button usable', async () => {
    api.orderQuantities.mockResolvedValue(orderResult);
    asm.create.mockRejectedValue(new Error('denied'));
    wrap(<MaterialsPanel region={null} base={{ qty: 100, unit: 'm2', basis: 'area' }} projectId="p1" />);
    await screen.findByRole('option', { name: 'Plaster' });
    fireEvent.click(screen.getByTestId('materials-run'));
    await waitFor(() => expect((screen.getByTestId('bill-add') as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(screen.getByTestId('bill-add'));
    expect((await screen.findByTestId('bill-error')).textContent).toBe('denied');
    expect((screen.getByTestId('bill-add') as HTMLButtonElement).disabled).toBe(false);
  });

  it('says there is no bill when the project has none', async () => {
    api.orderQuantities.mockResolvedValue(orderResult);
    boq.list.mockResolvedValue([]);
    wrap(<MaterialsPanel region={null} base={{ qty: 100, unit: 'm2', basis: 'area' }} projectId="p1" />);
    await screen.findByRole('option', { name: 'Plaster' });
    fireEvent.click(screen.getByTestId('materials-run'));
    expect(await screen.findByTestId('bill-none')).toBeTruthy();
  });

  it('shows the server error and no result when the order fails', async () => {
    api.orderQuantities.mockRejectedValue(new Error('bad input'));
    wrap(<MaterialsPanel region={null} base={{ qty: 100, unit: 'm2', basis: 'area' }} projectId="p1" />);
    await screen.findByRole('option', { name: 'Plaster' });
    fireEvent.click(screen.getByTestId('materials-run'));
    expect((await screen.findByTestId('materials-error')).textContent).toBe('bad input');
    expect(screen.queryByTestId('order-lines')).toBeNull();
  });

  it('roll and tile tabs need a calibrated area region', async () => {
    wrap(<MaterialsPanel region={null} base={{ qty: 100, unit: 'm2', basis: 'area' }} projectId="p1" />);
    fireEvent.click(screen.getByTestId('materials-tab-rolls'));
    expect(screen.getByTestId('materials-empty')).toBeTruthy();
    expect((screen.getByTestId('materials-run') as HTMLButtonElement).disabled).toBe(true);
  });

  it('plans rolls over the real-world polygon and rejects non-numeric widths', async () => {
    api.planRolls.mockResolvedValue({ net_area: 24, direction_deg: 0, offset: 0, strip_count: 3, rolls: 1, roll_area: 45, waste_pct: 4.5, seam_length: 8, cut_length_total: 12, sliver_strips: 0, packing_exact: true, strips: [], seams: [], cut_list: [], offcuts: [], polygon: [[0, 0], [6, 0], [6, 4], [0, 4]], trace: 'three strips', assembly });
    const region = { polygon: [[0, 0], [6, 0], [6, 4], [0, 4]] as [number, number][], lengthUnit: 'm' as const };
    wrap(<MaterialsPanel region={region} base={null} projectId="p1" />);
    fireEvent.change(screen.getByLabelText(/roll width/i), { target: { value: 'x' } });
    expect((screen.getByTestId('materials-run') as HTMLButtonElement).disabled).toBe(true);
    fireEvent.change(screen.getByLabelText(/roll width/i), { target: { value: '2' } });
    fireEvent.click(screen.getByTestId('materials-run'));
    await waitFor(() => expect(api.planRolls).toHaveBeenCalled());
    expect(api.planRolls.mock.calls[0]![0]).toEqual(expect.objectContaining({ length_unit: 'm', polygon: region.polygon, roll: expect.objectContaining({ width: 2 }) }));
  });
});

describe('TakeoffMaterialsMount', () => {
  const scale = { pixelsPerUnit: 100, unitLabel: 'm' };
  const area = { type: 'area', value: 24, unit: 'm2', points: [{ x: 0, y: 0 }, { x: 600, y: 0 }, { x: 600, y: 400 }, { x: 0, y: 400 }] };

  it('offers order quantities only for a measurement with a usable quantity', () => {
    const { rerender } = wrap(<TakeoffMaterialsMount measurement={null} scale={scale} scaleForPageNo={() => scale} pdfDoc={null} />);
    expect(screen.queryByTestId('open-materials')).toBeNull();
    expect(screen.queryByTestId('open-stitch')).toBeNull();
    rerender(<QueryClientProvider client={new QueryClient()}><TakeoffMaterialsMount measurement={{ type: 'count', value: 3, unit: 'pcs', points: [] }} scale={scale} scaleForPageNo={() => scale} pdfDoc={null} /></QueryClientProvider>);
    expect(screen.queryByTestId('open-materials')).toBeNull();
  });

  it('opens the panel with the polygon in metres from the sheet scale', async () => {
    api.planRolls.mockResolvedValue({ net_area: 24, direction_deg: 0, offset: 0, strip_count: 3, rolls: 1, roll_area: 45, waste_pct: 4.5, seam_length: 8, cut_length_total: 12, sliver_strips: 0, packing_exact: true, strips: [], seams: [], cut_list: [], offcuts: [], polygon: [[0, 0], [6, 0], [6, 4], [0, 4]], trace: 'three strips', assembly });
    wrap(<TakeoffMaterialsMount measurement={area} scale={scale} scaleForPageNo={() => scale} pdfDoc={null} projectId="p1" />);
    fireEvent.click(screen.getByTestId('open-materials'));
    expect(await screen.findByRole('dialog')).toBeTruthy();
    fireEvent.click(screen.getByTestId('materials-tab-rolls'));
    fireEvent.click(screen.getByTestId('materials-run'));
    await waitFor(() => expect(api.planRolls).toHaveBeenCalled());
    expect(api.planRolls.mock.calls[0]![0].polygon).toEqual([[0, 0], [6, 0], [6, 4], [0, 4]]);
  });

  it('offers joining only for multi-sheet documents', () => {
    const doc = { numPages: 3, getPage: vi.fn().mockResolvedValue({ getViewport: () => ({ width: 100, height: 100 }) }) };
    wrap(<TakeoffMaterialsMount measurement={null} scale={scale} scaleForPageNo={() => scale} pdfDoc={doc} />);
    expect(screen.getByTestId('open-stitch')).toBeTruthy();
  });
});
