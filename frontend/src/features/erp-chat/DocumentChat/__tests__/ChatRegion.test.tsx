// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// Chat area selection: the store, the chip, the one-turn region on a message.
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
import { decimatePolygon, outlineOf, pointInPolygon, polygonArea, useChatRegionStore } from '../useChatRegionStore';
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

  it('sends the region with the message and clears it afterwards', async () => {
    useChatRegionStore.getState().setRegion(REGION, 'Page 2');
    const fetchMock = vi.fn().mockImplementation(async () => sse());
    vi.stubGlobal('fetch', fetchMock);
    mount();
    fireEvent.change(screen.getByLabelText('Message'), { target: { value: 'What is here?' } });
    fireEvent.keyDown(screen.getByLabelText('Message'), { key: 'Enter' });
    await waitFor(() => expect(fetchMock).toHaveBeenCalled());
    const body = JSON.parse((fetchMock.mock.calls[0]![1] as RequestInit).body as string);
    expect(body.client_context.region).toEqual(REGION);
    expect(useChatRegionStore.getState().region).toBeNull();
    expect(screen.queryByTestId('chat-region-chip')).toBeNull();
  });

  it('arms the screen selection from the button when the page has no host', () => {
    mount();
    fireEvent.click(screen.getByTestId('chat-region-select'));
    expect(useChatRegionStore.getState().armed).toBe('rect');
  });
});
