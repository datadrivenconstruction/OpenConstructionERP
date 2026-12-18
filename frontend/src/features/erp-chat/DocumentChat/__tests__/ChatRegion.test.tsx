// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// Chat area selection: the store, the chip, the region that stays on
// every message until it is removed, and its outline on the drawing.
//
// Run:  npx vitest run src/features/erp-chat/DocumentChat/__tests__/ChatRegion.test.tsx --reporter=dot

import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

const api = vi.hoisted(() => ({ apiGet: vi.fn(), apiPost: vi.fn() }));
vi.mock('@/shared/lib/api', async (orig) => ({ ...(await orig<object>()), apiGet: api.apiGet, apiPost: api.apiPost }));
vi.mock('../../api', () => ({ fetchSessionMessages: vi.fn().mockResolvedValue([]) }));
vi.mock('../../actions/api', () => ({
  listChatActions: vi.fn(),
  getChatAction: vi.fn(),
  patchChatAction: vi.fn(),
  applyChatAction: vi.fn(),
  rejectChatAction: vi.fn(),
  applyChatActionsBatch: vi.fn(),
  revertChatAction: vi.fn(),
}));

import { DocumentChatBody } from '../DocumentChatPanel';
import { RegionSelectOverlay, isRealDrag } from '../RegionSelectOverlay';
import { drawRegionOutline, regionOutlineOn, storedRegionLabel } from '../regionOutline';
import { decimatePolygon, outlineOf, pointInPolygon, polygonArea, useChatRegionStore, useRegionScope } from '../useChatRegionStore';
import type { ChatRegion, DocumentRef } from '../types';

const PDF: DocumentRef = { kind: 'pdf', id: 'doc-1', page: 2, title: 'Yard plan' };
const REGION: ChatRegion = { kind: 'pdf', doc_id: 'doc-1', page: 2, space: 'pdf_pt', bbox: [10, 20, 110, 220] };

function sse(): Response {
  const body = new ReadableStream<Uint8Array>({
    start(c) {
      c.enqueue(new TextEncoder().encode('event: done\ndata: {}\n\n'));
      c.close();
    },
  });
  return new Response(body, { status: 200, headers: { 'content-type': 'text/event-stream' } });
}

function mount() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <DocumentChatBody document={PDF} />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  api.apiGet.mockResolvedValue({ sessions: [] });
  useChatRegionStore.getState().clear();
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe('region store', () => {
  it('arms, cancels, keeps a region and clears it', () => {
    const s = useChatRegionStore.getState();
    s.arm('lasso');
    expect(useChatRegionStore.getState().armed).toBe('lasso');
    s.cancel();
    expect(useChatRegionStore.getState().armed).toBeNull();
    s.arm('rect');
    s.setRegion(REGION, 'Page 2');
    expect(useChatRegionStore.getState()).toMatchObject({ armed: null, chip: 'Page 2', region: REGION });
    useChatRegionStore.getState().clear();
    expect(useChatRegionStore.getState()).toMatchObject({ region: null, chip: null, armed: null });
  });

  it('thins a long outline to at most 200 points and keeps its ends', () => {
    const pts = Array.from({ length: 1000 }, (_, i) => ({ x: i, y: i * 2 }));
    const out = decimatePolygon(pts);
    expect(out).toHaveLength(200);
    expect(out[0]).toEqual(pts[0]);
    expect(out[199]).toEqual(pts[999]);
    expect(decimatePolygon(pts.slice(0, 5))).toHaveLength(5);
  });

  it('computes area, containment and the rectangle outline', () => {
    const box = outlineOf([{ x: 30, y: 40 }, { x: 10, y: 10 }], 'rect');
    expect(polygonArea(box)).toBe(600);
    expect(pointInPolygon({ x: 20, y: 20 }, box)).toBe(true);
    expect(pointInPolygon({ x: 5, y: 20 }, box)).toBe(false);
  });
});

describe('region overlay', () => {
  it('ignores a tiny drag and reports a real one', () => {
    expect(isRealDrag([{ x: 0, y: 0 }, { x: 2, y: 2 }])).toBe(false);
    expect(isRealDrag([{ x: 0, y: 0 }, { x: 40, y: 30 }])).toBe(true);
  });

  it('cancels on Escape', () => {
    const onCancel = vi.fn();
    render(<RegionSelectOverlay mode="rect" onDone={vi.fn()} onCancel={onCancel} />);
    fireEvent.keyDown(window, { key: 'Escape' });
    expect(onCancel).toHaveBeenCalled();
  });
});

describe('composer', () => {
  it('shows the chip and the cross removes the region', () => {
    useChatRegionStore.getState().setRegion(REGION, 'Page 2 · 12 m² · 3 items');
    mount();
    expect(screen.getByTestId('chat-region-chip').textContent).toContain('Page 2');
    fireEvent.click(screen.getByRole('button', { name: 'Remove the selected area' }));
    expect(screen.queryByTestId('chat-region-chip')).toBeNull();
    expect(useChatRegionStore.getState().region).toBeNull();
  });

  const ask = (text: string) => {
    fireEvent.change(screen.getByLabelText('Message'), { target: { value: text } });
    fireEvent.keyDown(screen.getByLabelText('Message'), { key: 'Enter' });
  };
  const sentRegion = (fetchMock: ReturnType<typeof vi.fn>, call: number) =>
    JSON.parse((fetchMock.mock.calls[call]![1] as RequestInit).body as string).client_context.region;

  it('sends the region with every message, also after a failed one, until it is removed', async () => {
    const shot: ChatRegion = { kind: 'screen', space: 'css_px', bbox: [0, 0, 9, 9], snapshot_png: 'AAAA' };
    useChatRegionStore.getState().setRegion(shot, 'Screen area');
    const fetchMock = vi
      .fn()
      .mockImplementationOnce(async () => new Response('busy', { status: 503 }))
      .mockImplementation(async () => sse());
    vi.stubGlobal('fetch', fetchMock);
    mount();
    ask('first');
    await screen.findByText('busy');
    expect(screen.getByTestId('chat-region-chip').textContent).toContain('Screen area');
    ask('second');
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
    expect(sentRegion(fetchMock, 0)).toEqual(shot);
    expect(sentRegion(fetchMock, 1)).toEqual(shot);
    await waitFor(() => expect(screen.getByTestId('chat-region-select')).not.toBeDisabled());

    fireEvent.click(screen.getByRole('button', { name: 'Remove the selected area' }));
    ask('third');
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(3));
    expect(sentRegion(fetchMock, 2)).toBeUndefined();
    // The two questions that used the area say so; the third does not.
    expect(screen.getAllByTestId('chat-sent-region').map((e) => e.textContent)).toEqual(['Screen area', 'Screen area']);
  });

  it('a new chat clears the region', async () => {
    useChatRegionStore.getState().setRegion(REGION, 'Page 2');
    vi.stubGlobal('fetch', vi.fn().mockImplementation(async () => sse()));
    api.apiPost.mockResolvedValue({ id: 's2' });
    mount();
    ask('first');
    await waitFor(() => expect(screen.getByTestId('document-chat-new')).not.toBeDisabled());
    expect(useChatRegionStore.getState().region).toEqual(REGION);
    fireEvent.click(screen.getByTestId('document-chat-new'));
    await waitFor(() => expect(useChatRegionStore.getState().region).toBeNull());
  });

  it('arms the screen selection from the button when the page has no host', () => {
    mount();
    fireEvent.click(screen.getByTestId('chat-region-select'));
    expect(useChatRegionStore.getState().armed).toBe('rect');
  });
});

describe('region scope', () => {
  function Scope({ scope }: { scope: string }) {
    useRegionScope(scope);
    return null;
  }
  it('keeps the region on mount and re-render, drops it when the scope changes', () => {
    useChatRegionStore.getState().setRegion(REGION, 'Page 2');
    const view = render(<Scope scope="a" />);
    view.rerender(<Scope scope="a" />);
    expect(useChatRegionStore.getState().region).toEqual(REGION);
    view.rerender(<Scope scope="b" />);
    expect(useChatRegionStore.getState().region).toBeNull();
  });
});

describe('region outline', () => {
  it('is drawn only on its own document and page', () => {
    const on = { kind: 'pdf', docId: 'doc-1', page: 2 } as const;
    expect(regionOutlineOn(REGION, on)).toEqual([
      { x: 10, y: 20 },
      { x: 110, y: 20 },
      { x: 110, y: 220 },
      { x: 10, y: 220 },
    ]);
    expect(regionOutlineOn(REGION, { ...on, page: 3 })).toBeNull();
    expect(regionOutlineOn(REGION, { ...on, docId: 'doc-2' })).toBeNull();
    expect(regionOutlineOn(REGION, { kind: 'dwg', docId: 'doc-1' })).toBeNull();
    expect(regionOutlineOn(null, on)).toBeNull();
    const polygon = [{ x: 1, y: 1 }, { x: 5, y: 1 }, { x: 3, y: 4 }];
    expect(regionOutlineOn({ ...REGION, polygon }, on)).toBe(polygon);
  });

  it('maps document points through the viewer and dashes the line', () => {
    const ctx = {
      save: vi.fn(), restore: vi.fn(), setLineDash: vi.fn(), beginPath: vi.fn(), closePath: vi.fn(),
      moveTo: vi.fn(), lineTo: vi.fn(), fill: vi.fn(), stroke: vi.fn(),
    };
    const pts = [{ x: 1, y: 1 }, { x: 5, y: 1 }, { x: 3, y: 4 }];
    const draw = (outline: typeof pts | null) =>
      drawRegionOutline(ctx as unknown as CanvasRenderingContext2D, outline, { toScreen: (p) => ({ x: p.x * 2, y: p.y * 2 }), dpr: 1 });
    draw(null);
    expect(ctx.stroke).not.toHaveBeenCalled();
    draw(pts);
    expect(ctx.moveTo).toHaveBeenCalledWith(2, 2);
    expect(ctx.lineTo.mock.calls).toEqual([[10, 2], [6, 8]]);
    expect(ctx.setLineDash).toHaveBeenCalledWith([6, 4]);
  });
});

describe('a reloaded question', () => {
  it('names the stored area and nothing for a row without one', () => {
    const t = ((_k: string, o: Record<string, unknown>) =>
      String(o.defaultValue).replace(/{{(\w+)}}/g, (_m, n: string) => String(o[n]))) as never;
    const label = (region: unknown) => storedRegionLabel({ renderer: 'chat_region', renderer_data: { region } }, t);
    expect(label({ kind: 'pdf', page: 4 })).toBe('Page 4');
    expect(label({ kind: 'bim', element_count: 7 })).toBe('Elements: 7');
    expect(label({ kind: 'screen', bbox: [10, 10, 110, 60] })).toBe('Screen area · 100×50');
    expect(label({ kind: 'dwg' })).toBe('Area');
    expect(storedRegionLabel({ renderer: null }, t)).toBeUndefined();
  });
});
