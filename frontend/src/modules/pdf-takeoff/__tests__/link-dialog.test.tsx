// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { useProjectContextStore } from '@/stores/useProjectContextStore';
import { useToastStore } from '@/stores/useToastStore';
import { stubApi, type ApiCall } from '@/test/stubApi';

vi.mock('@/shared/lib/pdfjs', async (original) => {
  const page = {
    rotate: 0,
    view: [0, 0, 600, 400],
    getViewport: () => ({ width: 600, height: 400, scale: 1, rotation: 0, transform: [1, 0, 0, 1, 0, 0] }),
    render: () => ({ promise: Promise.resolve(), cancel: () => undefined }),
    getTextContent: () => Promise.resolve({ items: [], styles: {} }),
    getOperatorList: () => Promise.resolve({ fnArray: [], argsArray: [] }),
    cleanup: () => undefined,
  };
  return {
    ...(await original<typeof import('@/shared/lib/pdfjs')>()),
    openPdf: () => ({ promise: Promise.resolve({ numPages: 1, getPage: () => Promise.resolve(page) }) }),
    closePdf: () => undefined,
  };
});

import TakeoffViewerModule from '../TakeoffViewerModule';

const DOC = '11111111-1111-4111-8111-111111111111';
// 50 m2 drawn with 10 % wastage reports 55 m2.
const area = {
  id: 'm1',
  project_id: 'p1',
  document_id: DOC,
  page: 1,
  type: 'area',
  group_name: 'General',
  group_color: null,
  annotation: 'Slab',
  points: [
    { x: 0, y: 0 },
    { x: 100, y: 0 },
    { x: 100, y: 50 },
    { x: 0, y: 50 },
  ],
  measurement_value: 50,
  measurement_unit: 'm2',
  depth: null,
  volume: null,
  perimeter: 30,
  count_value: null,
  scale_pixels_per_unit: 10,
  scale_source: 'calibrated',
  version: 1,
  linked_boq_position_id: null,
  metadata: { wastage_pct: 10 },
  created_by: 'u1',
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
  source: 'manual',
  review_status: 'confirmed',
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

const ADD_POSITION = '/v1/boq/boqs/b1/positions/';

describe('PDF takeoff to the bill', () => {
  let writes: ApiCall[];
  let routes: Parameters<typeof stubApi>[0];
  const bill = () => writes.filter((w) => w.path.startsWith('/v1/boq/') || w.path.includes('link-to-boq'));

  beforeEach(() => {
    // jsdom has no canvas: every drawing call is a no-op.
    const context = new Proxy({}, { get: (_t, key) => (key === 'measureText' ? () => ({ width: 0 }) : () => undefined), set: () => true });
    vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(context as never);
    vi.stubGlobal(
      'ResizeObserver',
      class {
        observe() {}
        unobserve() {}
        disconnect() {}
      },
    );
    localStorage.clear();
    useProjectContextStore.setState({ activeProjectId: 'p1', activeBOQId: 'b1' });
    routes = {
      'GET /v1/boq/boqs/b1/measurement-links/': { items: [], total: 0, offset: 0, limit: 1000 },
      'GET /v1/projects/': [{ id: 'p1', name: 'Project' }],
      [`GET /v1/takeoff/documents/${DOC}`]: { id: DOC, project_id: 'p1', filename: 'plan.pdf', status: 'ready' },
      'GET /v1/takeoff/measurements/': [area],
      'PATCH /v1/takeoff/measurements/m1': { ...area, version: 2 },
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
      'POST /v1/takeoff/measurements/m1/link-to-boq/': { ...area, version: 3, linked_boq_position_id: 'a1' },
      [`POST ${ADD_POSITION}`]: ({ body }: ApiCall) => ({ id: `new-${body.ordinal}`, ...body }),
    };
    writes = stubApi(routes);
  });

  function open(documentId?: string) {
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter>
          <TakeoffViewerModule initialPdfUrl="/plan.pdf" initialPdfName="plan.pdf" initialDocumentId={documentId} />
        </MemoryRouter>
      </QueryClientProvider>,
    );
  }

  async function openLinkDialog() {
    open(DOC);
    const buttons = await screen.findAllByRole('button', { name: 'Link to BOQ' }, { timeout: 20_000 });
    fireEvent.click(buttons[0]!);
    await screen.findByRole('button', { name: /Row 01\.10/ });
  }

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it('shows the conversion, then sends the adjustments and the link before the bill changes', async () => {
    await openLinkDialog();
    fireEvent.click(screen.getByRole('button', { name: /Row 01\.10/ }));
    expect((await screen.findByTestId('link-unit-conversion')).textContent).toContain('592.0145 ft2');
    expect(bill()).toEqual([]);
    fireEvent.click(screen.getByTestId('confirm-dialog-confirm'));
    await waitFor(() => expect(bill()).toHaveLength(2));
    const [link, patch] = bill();
    expect(link!.body).toMatchObject({ boq_position_id: 'a1', push_quantity: true });
    expect(patch!.path).toBe('/v1/boq/positions/a1');
    // The server wrote the quantity with the link; the bill only gets the source.
    expect(patch!.body).not.toHaveProperty('quantity');
    expect(patch!.body).not.toHaveProperty('unit');
    const flushed = writes.findIndex((w) => w.path === '/v1/takeoff/measurements/m1');
    expect(writes[flushed]!.body.metadata).toMatchObject({ wastage_pct: 10, slope_factor: null });
    expect(flushed).toBeLessThan(writes.indexOf(link!));
  });

  it('adds the shapes already linked to the position, and refuses a sum that is not complete', async () => {
    const other = { position_id: 'a1', measurement_id: 'm9', quantity: '100', outcome: 'ok' };
    routes['GET /v1/boq/boqs/b1/measurement-links/'] = { items: [other], total: 1, offset: 0, limit: 1000 };
    await openLinkDialog();
    fireEvent.click(screen.getByRole('button', { name: /Row 01\.10/ }));
    const dialog = await screen.findByTestId('link-unit-conversion');
    expect(dialog.textContent).toContain('592.0145 ft2');
    expect(document.body.textContent).toContain('692.0145');
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));

    routes['GET /v1/boq/boqs/b1/measurement-links/'] = { items: [{ ...other, quantity: null, outcome: 'skipped_no_value' }], total: 1, offset: 0, limit: 1000 };
    await waitFor(() => expect(screen.queryByTestId('link-unit-conversion')).toBeNull());
    fireEvent.click(await screen.findByRole('button', { name: /Row 01\.10/ }));
    await waitFor(() =>
      expect(useToastStore.getState().toasts.map((x) => x.message)).toContain('The linked measurement has no quantity yet'),
    );
    expect(bill()).toEqual([]);
  });

  it('blocks a position of another dimension and offers a new one in the chosen section', async () => {
    await openLinkDialog();
    fireEvent.click(screen.getByRole('button', { name: /Row 01\.20/ }));
    expect((await screen.findByTestId('link-unit-blocked')).textContent).toContain('01.20');
    expect(bill()).toEqual([]);

    fireEvent.click(screen.getByTestId('confirm-dialog-confirm'));
    const section = await screen.findByTestId('link-create-section');
    fireEvent.focus(section);
    fireEvent.change(section, { target: { value: '01.30' } });
    fireEvent.keyDown(section, { key: 'Enter' });
    fireEvent.click(screen.getByTestId('link-create-submit'));
    await waitFor(() => expect(writes.some((w) => w.body.parent_id === 's2')).toBe(true));
    expect(writes.find((w) => w.body.parent_id === 's2')!.body).toMatchObject({ boq_id: 'b1', unit: 'm2' });
  });
  it('numbers the rows of an unsynced drawing like lines added in the editor', async () => {
    const local = { type: 'area', points: area.points, value: 50, unit: 'm2', page: 1, group: 'General' };
    localStorage.setItem(
      'oe_takeoff_local__plan.pdf',
      JSON.stringify({
        measurements: [
          { ...local, id: 'x1', label: '50 m2', annotation: 'Slab A' },
          { ...local, id: 'x2', label: '50 m2', annotation: 'Slab B' },
        ],
        scale: { pixelsPerUnit: 10, unitLabel: 'm' },
        savedAt: 1,
      }),
    );
    open();
    fireEvent.click(await screen.findByTestId('takeoff-export-boq-button', {}, { timeout: 20_000 }));
    const option = await screen.findByRole('option', { name: 'Bill' });
    fireEvent.change(option.closest('select')!, { target: { value: 'b1' } });
    fireEvent.click(screen.getByRole('button', { name: /Export 2 positions/ }));
    await waitFor(() => expect(writes.filter((w) => w.path === ADD_POSITION)).toHaveLength(2));
    expect(writes.filter((w) => w.path === ADD_POSITION).map((w) => w.body.ordinal)).toEqual(['0010', '0020']);
  });
});
