// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { useProjectContextStore } from '@/stores/useProjectContextStore';
import { useToastStore } from '@/stores/useToastStore';
import { stubApi, type ApiCall } from '@/test/stubApi';

vi.mock('../components/DxfViewer', () => ({
  DxfViewer: ({ onSelectEntity }: { onSelectEntity: (id: string) => void }) => (
    <button type="button" data-testid="pick-entity" onClick={() => onSelectEntity('e1')} />
  ),
}));

import { DwgTakeoffPage } from '../DwgTakeoffPage';

const drawing = {
  id: 'd1',
  project_id: 'p1',
  name: 'Plan',
  filename: 'plan.dxf',
  file_format: 'dxf',
  status: 'ready',
  units: 'm',
  latest_version: { id: 'v1', units: 'm', layers: [], status: 'ready' },
};
// 10 m x 5 m = 50 m2
const slab = {
  id: 'e1',
  type: 'LWPOLYLINE',
  layer: 'SLAB',
  color: '#fff',
  closed: true,
  vertices: [
    { x: 0, y: 0 },
    { x: 10, y: 0 },
    { x: 10, y: 5 },
    { x: 0, y: 5 },
  ],
};
const row = (id: string, ordinal: string, unit: string, parent_id: string | null = null) => ({
  id,
  boq_id: 'b1',
  ordinal,
  description: `Row ${ordinal}`,
  unit,
  quantity: unit === 'section' ? 0 : 5,
  unit_rate: unit === 'section' ? 0 : 10,
  total: 0,
  parent_id,
  metadata: {},
});

describe('DWG link dialog', () => {
  let writes: ApiCall[];
  let routes: Parameters<typeof stubApi>[0];
  // The price suggestion the panel asks for saves nothing.
  const saved = () => writes.filter((w) => !w.path.startsWith('/v1/match/'));

  beforeEach(async () => {
    localStorage.clear();
    useProjectContextStore.setState({ activeProjectId: 'p1', activeBOQId: 'b1' });
    routes = {
      'GET /v1/boq/boqs/b1/measurement-links/': { items: [], total: 0, offset: 0, limit: 1000 },
      'GET /v1/projects/': [{ id: 'p1', name: 'Project' }],
      'GET /v1/projects/p1': { id: 'p1', name: 'Project', metadata: {} },
      'GET /v1/dwg_takeoff/drawings/': [drawing],
      'GET /v1/dwg_takeoff/drawings/d1': drawing,
      'GET /v1/dwg_takeoff/drawings/d1/entities/': [slab],
      'GET /v1/boq/boqs/': [{ id: 'b1', name: 'Bill' }],
      'GET /v1/boq/boqs/b1': {
        id: 'b1',
        name: 'Bill',
        positions: [
          row('s1', '01', 'section'),
          row('a1', '01.10', 'ft2', 's1'),
          row('l1', '01.20', 'm', 's1'),
          row('s2', '01.30', 'section', 's1'),
        ],
      },
      'POST /v1/dwg_takeoff/annotations/': { id: 'n1' },
      'POST /v1/boq/boqs/b1/positions/': { ...row('new', '01.30.10', 'm2', 's2') },
    };
    writes = stubApi(routes);
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter initialEntries={['/dwg-takeoff?drawingId=d1']}>
          <DwgTakeoffPage />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    await screen.findByTestId('pick-entity', {}, { timeout: 20_000 });
    await waitFor(() => {
      fireEvent.click(screen.getByTestId('pick-entity'));
      expect(screen.getByTestId('dwg-attach-boq')).toBeTruthy();
    });
    fireEvent.click(screen.getByTestId('dwg-attach-boq'));
    await screen.findByRole('button', { name: /Row 01\.10/ });
  }, 60_000);

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it('shows the conversion and writes the quantity in the unit of the position', async () => {
    fireEvent.click(screen.getByRole('button', { name: /Row 01\.10/ }));
    const conversion = await screen.findByTestId('link-unit-conversion');
    expect(conversion.textContent).toContain('538.195 ft2');
    expect(saved()).toEqual([]);
    fireEvent.click(screen.getByTestId('confirm-dialog-confirm'));
    await waitFor(() => expect(writes.some((w) => w.method === 'PATCH')).toBe(true));
    const link = writes.find((w) => w.path.includes('link-boq'))!;
    expect(link.body).toMatchObject({ position_id: 'a1', push_quantity: true });
    const patch = writes.find((w) => w.method === 'PATCH')!;
    expect(patch.path).toBe('/v1/boq/positions/a1');
    // The server wrote the quantity with the link; the bill only gets the source.
    expect(patch.body).not.toHaveProperty('quantity');
    expect(patch.body).not.toHaveProperty('unit');
  });

  it('shows the sum with what is already linked, and refuses one that is not complete', async () => {
    const other = { position_id: 'a1', measurement_id: 'm9', quantity: null, outcome: 'skipped_no_value' };
    routes['GET /v1/boq/boqs/b1/measurement-links/'] = { items: [other], total: 1, offset: 0, limit: 1000 };
    fireEvent.click(screen.getByRole('button', { name: /Row 01\.10/ }));
    await waitFor(() =>
      expect(useToastStore.getState().toasts.at(-1)?.message).toBe('The linked measurement has no quantity yet'),
    );
    expect(saved()).toEqual([]);

    routes['GET /v1/boq/boqs/b1/measurement-links/'] = { items: [{ ...other, quantity: '100', outcome: 'ok' }], total: 1, offset: 0, limit: 1000 };
    await waitFor(() => {
      fireEvent.click(screen.getByRole('button', { name: /Row 01\.10/ }));
      expect(screen.getByTestId('link-unit-conversion').textContent).toContain('538.195 ft2');
    });
    expect(document.body.textContent).toContain('638.195');
  });

  it('blocks a position of another dimension and offers a new one in the chosen section', async () => {
    fireEvent.click(screen.getByRole('button', { name: /Row 01\.20/ }));
    expect((await screen.findByTestId('link-unit-blocked')).textContent).toContain('01.20');
    expect(saved()).toEqual([]);

    fireEvent.click(screen.getByTestId('confirm-dialog-confirm'));
    const section = await screen.findByTestId('dwg-link-section');
    fireEvent.focus(section);
    fireEvent.change(section, { target: { value: '01.30' } });
    fireEvent.keyDown(section, { key: 'Enter' });
    fireEvent.click(screen.getByRole('button', { name: 'Create position & link' }));
    await waitFor(() => expect(writes.some((w) => w.path === '/v1/boq/boqs/b1/positions/')).toBe(true));
    const created = writes.find((w) => w.path === '/v1/boq/boqs/b1/positions/')!;
    expect(created.body).toMatchObject({ parent_id: 's2', ordinal: '01.30.10', unit: 'm2', quantity: 50 });
  });
});
