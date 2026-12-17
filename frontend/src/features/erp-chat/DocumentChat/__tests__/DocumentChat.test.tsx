// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// Document chat: the context a message carries, citations that highlight, the proposal
// shapes the viewer draws, the same header, prompts and shortcut on every kind of document.
//
// Run:  npx vitest run src/features/erp-chat/DocumentChat --reporter=dot

import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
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

import { DocumentChatBody, DocumentChatPanel } from '../DocumentChatPanel';
import { useChatPageContextStore } from '../../chatPageContext';
import { useFloatingChatStore } from '../../useFloatingChat';
import { suggestedPrompts } from '../suggestedPrompts';
import { buildDocumentClientContext } from '../useDocumentChatContext';
import { fetchSessionMessages } from '../../api';
import { citationsOf, historyOf, messagesFromPersisted, previewShapesOf, sseFrames } from '../useDocumentChat';
import { useDocumentChatStore } from '../useDocumentChatStore';
import { makeAction } from '../../actions/__tests__/fixtures';
import type { DocumentRef } from '../types';

const PDF: DocumentRef = {
  kind: 'pdf',
  id: 'doc-1',
  version: '2',
  page: 2,
  selection: ['s1'],
  calibration: { scale: 0.5, unit: 'ft', calibrated: true },
  title: 'Yard plan',
};

function frame(event: string, data: unknown): string {
  return `event: ${event}\ndata: ${JSON.stringify(data)}\n\n`;
}

function sseResponse(frames: string[]): Response {
  const body = new ReadableStream<Uint8Array>({
    start(controller) {
      const enc = new TextEncoder();
      for (const f of frames) controller.enqueue(enc.encode(f));
      controller.close();
    },
  });
  return new Response(body, { status: 200, headers: { 'content-type': 'text/event-stream' } });
}

function setViewport(small: boolean) {
  window.matchMedia = ((query: string) => ({
    matches: small && query.includes('max-width'),
    media: query,
    onchange: null,
    addEventListener: () => {},
    removeEventListener: () => {},
    addListener: () => {},
    removeListener: () => {},
    dispatchEvent: () => false,
  })) as unknown as typeof window.matchMedia;
}

function mount(props: Partial<React.ComponentProps<typeof DocumentChatBody>> = {}) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <DocumentChatBody document={PDF} {...props} />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  localStorage.clear();
  setViewport(false);
  useDocumentChatStore.setState({ highlight: null, previewShapes: [] });
  api.apiGet.mockImplementation((url: string) => {
    if (url.startsWith('/v1/erp_chat/usage')) {
      return Promise.resolve({ tokens_24h: 1200, token_budget: 500000, within_budget: true, provider: 'anthropic', model: 'claude-x' });
    }
    return Promise.resolve({ items: [], total: 0 });
  });
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe('what a message carries', () => {
  it('sends the document with its page, selection and calibration', () => {
    const ctx = buildDocumentClientContext(PDF, { route: '/takeoff', projectId: 'p-1', actions: ['boq.new'] });
    expect(ctx.document).toEqual({
      kind: 'pdf',
      id: 'doc-1',
      version: '2',
      page: 2,
      selection: ['s1'],
      calibration: { scale: 0.5, unit: 'ft', calibrated: true },
    });
    expect(ctx.project_id).toBe('p-1');
  });

  it('leaves out what the document does not have and caps the selection', () => {
    const ctx = buildDocumentClientContext(
      { kind: 'bim', id: 'm', selection: Array.from({ length: 80 }, (_, i) => String(i)) },
      { route: '/bim', projectId: null, actions: [] },
    );
    expect(ctx.document.page).toBeUndefined();
    expect(ctx.document.version).toBeUndefined();
    expect(ctx.document.selection).toHaveLength(50);
  });
});

describe('suggested prompts', () => {
  it('are the four to six prompts of the module the kind of document belongs to', () => {
    const kinds = ['pdf', 'dwg', 'bim', 'boq', 'document', 'bid_package', 'change_order'] as const;
    for (const kind of kinds) {
      const prompts = suggestedPrompts(kind);
      expect(prompts.length).toBeGreaterThanOrEqual(4);
      expect(prompts.length).toBeLessThanOrEqual(6);
    }
    expect(suggestedPrompts('pdf')[0]!.key).not.toBe(suggestedPrompts('bim')[0]!.key);
  });
});

describe('reading what the server sends', () => {
  it('keeps only well formed citations', () => {
    const found = citationsOf({
      data: { citations: [{ kind: 'page', ref: 'pdf:1', page: 3, quote: 'x' }, { kind: 'nope', ref: 'a' }, 'text', { kind: 'cell' }] },
    });
    expect(found).toHaveLength(1);
    expect(found[0]!.page).toBe(3);
  });

  it('turns the shapes of a waiting proposal into shapes to draw, and ignores a decided one', () => {
    const waiting = makeAction({
      id: 'a1',
      preview_kind: 'shapes',
      shapes: [{ id: 's0', type: 'area', page: 2, points: [{ x: 0, y: 0 }], value: 12.5, unit: 'm2', confidence: 0.8, excluded: false }],
    });
    const done = makeAction({ id: 'a2', status: 'applied', preview_kind: 'shapes', shapes: [{ id: 's9', page: 2 }] });
    const shapes = previewShapesOf([waiting, done]);
    expect(shapes).toHaveLength(1);
    expect(shapes[0]).toMatchObject({ id: 's0', page: 2, value: 12.5, actionId: 'a1' });
  });

  it('rebuilds a stored chat with its citations and proposals', () => {
    const rows = [
      { id: 'u1', role: 'user', content: 'What depth?', created_at: '2026-12-14T10:00:00Z' },
      {
        id: 'a1',
        role: 'assistant',
        content: '150 mm [1]',
        created_at: '2026-12-14T10:00:05Z',
        tool_results: [
          { tool: 'ask_documents', result: { renderer: 'document_answer', data: { citations: [{ kind: 'page', ref: 'spec:1', page: 7, quote: 'base rock 150 mm' }] } } },
        ],
      },
    ];
    const messages = messagesFromPersisted(rows);
    expect(messages.map((m) => m.role)).toEqual(['user', 'assistant']);
    expect(messages[1]!.citations[0]!.page).toBe(7);
  });

  it('splits an event stream into frames', async () => {
    const body = sseResponse([frame('text', { content: 'a' }), 'event: done\nda', 'ta: {"x":1}\n\n']).body!;
    const seen: string[] = [];
    for await (const f of sseFrames(body)) seen.push(f.event);
    expect(seen).toEqual(['text', 'done']);
  });
});

describe('the document chat in the dock', () => {
  it('shows the model and usage above the conversation', async () => {
    mount();
    expect(screen.getByTestId('document-chat-panel')).toBeTruthy();
    await waitFor(() => expect(screen.getByTestId('doc-chat-usage').textContent).toContain('1,200'));
    expect(screen.getByText(/claude-x/)).toBeTruthy();
  });

  it('sends the context, shows the answer, and a click on its citation highlights the source', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      sseResponse([
        frame('session_id', { session_id: 's-1' }),
        frame('citations', { citations: [{ kind: 'page', ref: 'spec:1', page: 7, quote: 'base rock 150 mm', title: 'Spec' }] }),
        frame('text', { content: 'The base rock is 150 mm deep [1].' }),
        frame('done', { message_id: 'm-1', tokens_24h: 1500, token_budget: 500000, provider: 'anthropic', model: 'claude-x' }),
      ]),
    );
    vi.stubGlobal('fetch', fetchMock);
    const onCitationClick = vi.fn();
    mount({ onCitationClick });

    fireEvent.change(screen.getByLabelText('Message'), { target: { value: 'What depth is the base rock?' } });
    fireEvent.keyDown(screen.getByLabelText('Message'), { key: 'Enter' });

    await waitFor(() => expect(screen.getByText(/150 mm deep/)).toBeTruthy());
    const body = JSON.parse((fetchMock.mock.calls[0]![1] as RequestInit).body as string);
    expect(body.message).toBe('What depth is the base rock?');
    expect(body.client_context.document).toMatchObject({ kind: 'pdf', id: 'doc-1', page: 2, version: '2', selection: ['s1'] });

    const chip = await screen.findByRole('button', { name: /Spec p\. 7/ });
    fireEvent.click(chip);
    expect(onCitationClick).toHaveBeenCalledWith(expect.objectContaining({ page: 7 }));
    expect(useDocumentChatStore.getState().highlight?.page).toBe(7);
    await waitFor(() => expect(screen.getByTestId('doc-chat-usage').textContent).toContain('1,500'));
    vi.unstubAllGlobals();
  });

  it('offers the prompts of its kind and sends one on click', async () => {
    const fetchMock = vi.fn().mockResolvedValue(sseResponse([frame('done', {})]));
    vi.stubGlobal('fetch', fetchMock);
    mount({ document: { kind: 'dwg', id: 'd-1' } });
    fireEvent.click(screen.getByRole('button', { name: 'Count all blocks by name' }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalled());
    expect(JSON.parse((fetchMock.mock.calls[0]![1] as RequestInit).body as string).message).toBe('Count all blocks by name');
    vi.unstubAllGlobals();
  });
});

describe('what a viewer reports', () => {
  it('fills the page, selection and scale the host did not pass, and the host wins when both are set', async () => {
    const { renderHook } = await import('@testing-library/react');
    const { useDocumentChatContext } = await import('../useDocumentChatContext');
    useDocumentChatStore.setState({ viewer: { page: 5, selection: ['m1'], calibration: { scale: 0.25, unit: 'm', calibrated: true } } });
    const { result } = renderHook(() => useDocumentChatContext({ kind: 'pdf', id: 'd-9', page: 2 }));
    const doc = result.current().document;
    expect(doc.page).toBe(2);
    expect(doc.selection).toEqual(['m1']);
    expect(doc.calibration).toMatchObject({ unit: 'm', calibrated: true });
    useDocumentChatStore.setState({ viewer: {} });
  });
});

describe('chat history and new chat', () => {
  const row = (id: string, over: Record<string, unknown> = {}) => ({
    id,
    title: `Question ${id}`,
    message_count: 2,
    document_version: '2',
    updated_at: '2026-12-10T10:00:00Z',
    ...over,
  });
  const stored = (id: string, text: string) => [
    { id: `${id}-u`, role: 'user', content: text, created_at: '2026-12-10T10:00:00Z', tool_results: null },
    { id: `${id}-a`, role: 'assistant', content: `Answer to ${text}`, created_at: '2026-12-10T10:00:01Z', tool_results: null },
  ];

  function serve(items: unknown[]) {
    api.apiGet.mockImplementation((url: string) =>
      Promise.resolve(url.startsWith('/v1/erp_chat/usage') ? null : { items, total: items.length }),
    );
  }

  it('lists other conversations of this version, newest first, without empty ones or the open one', () => {
    const rows = [
      row('old', { updated_at: '2026-12-01T10:00:00Z' }),
      row('new', { updated_at: '2026-12-09T10:00:00Z' }),
      row('empty', { message_count: 0 }),
      row('other-version', { document_version: '1' }),
      row('open'),
    ];
    expect(historyOf(rows, '2', 'open').map((r) => r.id)).toEqual(['new', 'old']);
  });

  it('opens an earlier conversation from the history menu', async () => {
    serve([row('s-new', { updated_at: '2026-12-10T10:00:00Z' }), row('s-old', { title: 'Old depth question', updated_at: '2026-12-01T10:00:00Z' })]);
    vi.mocked(fetchSessionMessages).mockImplementation(async (id: string) => stored(id, id === 's-old' ? 'old depth' : 'latest') as never);
    mount();
    await screen.findByText('Answer to latest');
    fireEvent.click(screen.getByTestId('document-chat-history'));
    expect(screen.getByText('Old depth question')).toBeTruthy();
    expect(screen.getByText(/Messages: 2/)).toBeTruthy();
    fireEvent.click(screen.getByText('Old depth question'));
    await screen.findByText('Answer to old depth');
    expect(screen.queryByText('Answer to latest')).toBeNull();
  });

  it('starts an empty conversation on New chat and keeps the previous one in the history', async () => {
    serve([row('s-1', { title: 'Latest question' })]);
    vi.mocked(fetchSessionMessages).mockImplementation(async (id: string) => stored(id, 'latest') as never);
    api.apiPost.mockResolvedValue(row('s-fresh', { message_count: 0 }));
    mount();
    await screen.findByText('Answer to latest');
    fireEvent.click(screen.getByTestId('document-chat-new'));
    await waitFor(() => expect(screen.queryByText('Answer to latest')).toBeNull());
    expect(api.apiPost).toHaveBeenCalledWith(
      '/v1/erp_chat/sessions/',
      expect.objectContaining({ document_kind: 'pdf', document_id: 'doc-1', document_version: '2' }),
    );
    fireEvent.click(screen.getByTestId('document-chat-history'));
    expect(await screen.findByText('Latest question')).toBeTruthy();
    expect((screen.getByTestId('document-chat-new') as HTMLButtonElement).disabled).toBe(true);
  });
});

describe('the page side: a thin wrapper of the global chat', () => {
  function mountPanel(props: Partial<React.ComponentProps<typeof DocumentChatPanel>> = {}) {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const ui = (p: Partial<React.ComponentProps<typeof DocumentChatPanel>>) => (
      <QueryClientProvider client={client}>
        <MemoryRouter>
          <DocumentChatPanel document={PDF} {...p}>
            <div data-testid="viewer">viewer</div>
          </DocumentChatPanel>
        </MemoryRouter>
      </QueryClientProvider>
    );
    const view = render(ui(props));
    return { ...view, rerenderWith: (p: Partial<React.ComponentProps<typeof DocumentChatPanel>>) => view.rerender(ui(p)) };
  }

  beforeEach(() => {
    useFloatingChatStore.setState({ isOpen: false });
    useChatPageContextStore.setState({ context: null, owner: null });
  });

  it('renders the page, no chat of its own, and registers the document as the chat context', () => {
    const { unmount } = mountPanel();
    expect(screen.getByTestId('viewer')).toBeTruthy();
    expect(screen.queryByTestId('document-chat-panel')).toBeNull();
    const ctx = useChatPageContextStore.getState().context;
    expect(ctx?.module).toBe('pdf_takeoff');
    expect(ctx?.title).toBe('Yard plan');
    expect(ctx?.document).toMatchObject({ kind: 'pdf', id: 'doc-1', page: 2 });
    unmount();
    expect(useChatPageContextStore.getState().context).toBeNull();
  });

  it('opens and closes the global dock from the page button, and reports a close from the dock', () => {
    const onOpenChange = vi.fn();
    const { rerenderWith } = mountPanel({ open: false, onOpenChange });
    expect(useFloatingChatStore.getState().isOpen).toBe(false);
    rerenderWith({ open: true, onOpenChange });
    expect(useFloatingChatStore.getState().isOpen).toBe(true);
    act(() => useFloatingChatStore.getState().close());
    expect(onOpenChange).toHaveBeenCalledWith(false);
  });

  it('never closes a dock the person opened elsewhere just by mounting with its button off', () => {
    useFloatingChatStore.setState({ isOpen: true });
    mountPanel({ open: false, onOpenChange: vi.fn() });
    expect(useFloatingChatStore.getState().isOpen).toBe(true);
  });

  it('passes the live state of the page with the module in every message', () => {
    mountPanel({ getState: () => ({ unit: 'm', measurements_on_page: 4 }) });
    const ctx = buildDocumentClientContext(PDF, { route: '/takeoff', projectId: null, actions: [] });
    expect(ctx.module).toBe('pdf_takeoff');
    const page = useChatPageContextStore.getState().context;
    expect(page?.getState?.()).toEqual({ unit: 'm', measurements_on_page: 4 });
  });
});
