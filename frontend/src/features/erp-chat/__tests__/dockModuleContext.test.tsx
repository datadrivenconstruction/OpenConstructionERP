// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// The one global dock is module-aware: a page that registers its module shows
// in the header with its own starter questions; a page that binds a document
// gets that document's conversation (citations, proposals, per-entity history)
// inside the dock instead of a second chat panel.
//
// Run:  npx vitest run src/features/erp-chat/__tests__/dockModuleContext.test.tsx

import { describe, it, expect, beforeAll, beforeEach, afterEach, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

vi.mock('../full-page/right/renderers', () => ({ RENDERER_REGISTRY: {} }));
vi.mock('../api', () => ({
  fetchChatSessions: () => Promise.resolve({ items: [], total: 0 }),
  fetchSessionMessages: () => Promise.resolve([]),
}));
vi.mock('@/features/ai/api', () => ({
  aiApi: { getSettings: () => Promise.resolve({ ai_ready: true }) },
}));
vi.mock('@/features/ai-estimator/useAiReadiness', () => ({ hasLlmKey: () => true }));
const api = vi.hoisted(() => ({ apiGet: vi.fn(), apiPost: vi.fn() }));
vi.mock('@/shared/lib/api', async (orig) => ({ ...(await orig<object>()), apiGet: api.apiGet, apiPost: api.apiPost }));

type PanelModule = typeof import('../FloatingChatPanel');
type StoreModule = typeof import('../useFloatingChat');
type ContextModule = typeof import('../chatPageContext');

let FloatingChatPanel: PanelModule['FloatingChatPanel'];
let store: StoreModule;
let pageCtx: ContextModule;

function sse(frames: string[]): Response {
  const body = new ReadableStream<Uint8Array>({
    start(controller) {
      const enc = new TextEncoder();
      for (const f of frames) controller.enqueue(enc.encode(f));
      controller.close();
    },
  });
  return new Response(body, { status: 200, headers: { 'content-type': 'text/event-stream' } });
}

beforeAll(async () => {
  window.matchMedia = ((query: string) => ({
    matches: false,
    media: query,
    onchange: null,
    addEventListener: () => {},
    removeEventListener: () => {},
    addListener: () => {},
    removeListener: () => {},
    dispatchEvent: () => false,
  })) as unknown as typeof window.matchMedia;
  ({ FloatingChatPanel } = await import('../FloatingChatPanel'));
  store = await import('../useFloatingChat');
  pageCtx = await import('../chatPageContext');
  // The lazy document conversation: loading it here keeps a cold transform out of the tests.
  await import('../DocumentChat/DocumentChatPanel');
  const { useAuthStore } = await import('@/stores/useAuthStore');
  useAuthStore.setState({ isAuthenticated: true, accessToken: 'test-token' });
}, 300_000);

beforeEach(() => {
  Object.defineProperty(window, 'innerWidth', { configurable: true, writable: true, value: 1600 });
  store.useFloatingChatStore.setState({ isOpen: true, activeSessionId: null, pendingPrompt: null });
  pageCtx.useChatPageContextStore.setState({ context: null, owner: null });
  api.apiGet.mockImplementation((url: string) =>
    Promise.resolve(url.startsWith('/v1/erp_chat/usage') ? null : { items: [], total: 0 }),
  );
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

async function mount(path = '/') {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const view = render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <FloatingChatPanel />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 150));
  });
  return view;
}

function register(ctx: import('../chatPageContext').ChatPageContext) {
  act(() => pageCtx.useChatPageContextStore.getState().set(Symbol('page'), ctx));
}

describe('a page without a registered module', () => {
  it('keeps the editable title and the generic conversation', async () => {
    await mount();
    expect(screen.queryByTestId('floating-chat-module-label')).toBeNull();
    expect(screen.getByTestId('floating-chat-input')).toBeTruthy();
    expect(screen.queryByTestId('document-chat-panel')).toBeNull();
  });
});

describe('a module page without a bound document', () => {
  it('names the module in the header, offers its prompts and sends module and state', async () => {
    const fetchMock = vi.fn().mockResolvedValue(sse(['event: done\ndata: {}\n\n']));
    vi.stubGlobal('fetch', fetchMock);
    register({ module: 'tendering', title: 'Package 03 Facade', getState: () => ({ bidders: 4 }) });
    await mount('/tendering');
    expect(screen.getByTestId('floating-chat-module-label').textContent).toBe('Chat · Tendering: Package 03 Facade');
    const chip = screen.getByText('Compare the bids line by line');
    fireEvent.click(chip);
    await waitFor(() => expect(fetchMock).toHaveBeenCalled());
    const body = JSON.parse((fetchMock.mock.calls[0]![1] as RequestInit).body as string);
    expect(body.client_context).toMatchObject({ module: 'tendering', state: { bidders: 4 } });
  });
});

describe('a page that binds a document', () => {
  it('shows that document conversation in the dock with the module prompts, and no second history', { timeout: 180_000 }, async () => {
    register({ module: 'pdf_takeoff', title: 'A-101.pdf', document: { kind: 'pdf', id: 'doc-7', page: 3 } });
    await mount('/takeoff');
    expect(screen.getByTestId('floating-chat-module-label').textContent).toBe('Chat · PDF takeoff: A-101.pdf');
    // The document conversation is lazy-loaded; a cold transform takes a while.
    expect(await screen.findByTestId('document-chat-panel', {}, { timeout: 120_000 })).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Check the scale of this page' })).toBeTruthy();
    // The dock's own New / history buttons give way to the document's.
    expect(screen.queryByTestId('floating-chat-new')).toBeNull();
    expect(screen.getByTestId('document-chat-new')).toBeTruthy();
    expect(screen.queryByTestId('floating-chat-input')).toBeNull();
    // History is looked up for this document only.
    await waitFor(() =>
      expect(api.apiGet).toHaveBeenCalledWith(expect.stringContaining('document_kind=pdf&document_id=doc-7')),
    );
  });

  it('sends the document, the module and the live state with a message', { timeout: 180_000 }, async () => {
    const fetchMock = vi.fn().mockResolvedValue(sse(['event: done\ndata: {}\n\n']));
    vi.stubGlobal('fetch', fetchMock);
    register({
      module: 'dwg_takeoff',
      title: 'Level 1',
      document: { kind: 'dwg', id: 'dwg-1', selection: ['e1', 'e2'] },
      getState: () => ({ units: 'mm', layers_hidden: ['S-GRID'] }),
    });
    await mount('/dwg-takeoff');
    fireEvent.click(await screen.findByRole('button', { name: 'Which layers hold the most objects?' }, { timeout: 120_000 }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalled());
    const body = JSON.parse((fetchMock.mock.calls[0]![1] as RequestInit).body as string);
    expect(body.client_context.document).toMatchObject({ kind: 'dwg', id: 'dwg-1', selection: ['e1', 'e2'] });
    expect(body.client_context).toMatchObject({ module: 'dwg_takeoff', state: { units: 'mm', layers_hidden: ['S-GRID'] } });
  });
});

describe('selected area', () => {
  it('survives a page turn and goes with the document it belongs to', async () => {
    const { useChatRegionStore } = await import('../DocumentChat/useChatRegionStore');
    const open = (id: string, page: number) =>
      act(() => {
        pageCtx.useChatPageContextStore.setState({
          owner: Symbol('page'),
          context: { module: 'pdf_takeoff', document: { kind: 'pdf', id, page } },
        });
      });
    open('doc-1', 1);
    render(
      <QueryClientProvider client={new QueryClient()}>
        <MemoryRouter initialEntries={['/takeoff']}>
          <FloatingChatPanel />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    act(() =>
      useChatRegionStore
        .getState()
        .setRegion({ kind: 'pdf', doc_id: 'doc-1', page: 1, space: 'pdf_pt', bbox: [0, 0, 9, 9] }, 'Page 1'),
    );
    open('doc-1', 2);
    expect(useChatRegionStore.getState().chip).toBe('Page 1');
    open('doc-2', 1);
    expect(useChatRegionStore.getState().region).toBeNull();
  });
});
