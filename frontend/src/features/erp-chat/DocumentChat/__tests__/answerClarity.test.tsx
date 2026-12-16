// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// While an answer streams the person sees one readable step, never tool output, ids or
// numbered sources; a scale set from the chat is a proposal card and reaches the viewer on apply.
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

import { DocumentChatPanel } from '../DocumentChatPanel';
import { workingStep } from '../chatSteps';
import { pageScalesAfter, readableError } from '../useDocumentChat';
import { useDocumentChatStore } from '../useDocumentChatStore';
import { useChatActionStore } from '../../actions/useChatActions';
import { makeAction } from '../../actions/__tests__/fixtures';
import type { ToolCallInfo } from '../../types';

const t = (_key: string, o: { defaultValue: string; page?: number }) =>
  o.defaultValue.replace('{{page}}', String(o.page ?? ''));

function call(name: string, status: ToolCallInfo['status'], input?: Record<string, unknown>): ToolCallInfo {
  return { id: name, name, status, input, startedAt: 0 };
}

function frame(event: string, data: unknown): string {
  return `event: ${event}\ndata: ${JSON.stringify(data)}\n\n`;
}

const SCALE_PAYLOAD = {
  document_id: 'doc-1',
  page: 2,
  ratio: 96,
  page_scales: { defaultScale: { pixelsPerUnit: 100, unitLabel: 'm' }, byPage: { '2': { pixelsPerUnit: 29.53, unitLabel: 'm' } } },
  previous_page_scales: null,
};

function scaleAction(status: 'proposed' | 'applied' | 'reverted' = 'proposed') {
  return makeAction({
    id: 'scale-1',
    action_type: 'takeoff.set_page_scale',
    status,
    title: 'Set drawing scale',
    title_key: 'erp_chat.action.type.takeoff.set_page_scale',
    summary: null,
    subtitle: 'site-plan.pdf',
    confidence: 0.9,
    rationale: 'The user gave the scale.',
    payload: SCALE_PAYLOAD,
    fields: [
      { key: 'page', label_key: 'erp_chat.action.field.page', label: 'Page', kind: 'number', value: 2, before: null, editable: false, required: false },
      { key: 'scale', label_key: 'erp_chat.action.field.scale', label: 'Scale', kind: 'text', value: '1/8" = 1\'-0" (1:96)', before: null, editable: false, required: false },
    ],
  });
}

function mount() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <DocumentChatPanel document={{ kind: 'pdf', id: 'doc-1', page: 2, title: 'Site plan' }}>
          <div />
        </DocumentChatPanel>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  localStorage.clear();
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
  useDocumentChatStore.setState({ highlight: null, previewShapes: [], pageScalesUpdate: null });
  api.apiGet.mockImplementation((url: string) =>
    url.startsWith('/v1/erp_chat/usage')
      ? Promise.resolve({ tokens_24h: 1200, token_budget: 500000, within_budget: true, provider: 'anthropic', model: 'm' })
      : Promise.resolve({ items: [], total: 0 }),
  );
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('the working step', () => {
  it('names what is happening in plain words', () => {
    expect(workingStep([call('ask_documents', 'running', { page: 2 })], false, t)).toBe('Reading page 2...');
    expect(workingStep([call('propose_takeoff_shapes', 'running', { page: 2 })], false, t)).toBe('Measuring on the drawing...');
    expect(workingStep([call('propose_page_scale', 'running')], false, t)).toBe('Reading the scale...');
    expect(workingStep([call('ask_documents', 'done')], false, t)).toBe('Writing the answer...');
    expect(workingStep([], false, t)).toBe('Thinking...');
    expect(workingStep([call('ask_documents', 'done')], true, t)).toBeNull();
  });

  it('turns a JSON error body into its message', () => {
    expect(readableError('{"detail":"Daily token budget reached"}')).toBe('Daily token budget reached');
    expect(readableError('{"detail":[{"msg":"field required"}]}')).toBe('field required');
    expect(readableError('{"x":1}')).toBe('');
    expect(readableError('Bad gateway')).toBe('Bad gateway');
  });
});

describe('while the answer streams', () => {
  it('shows a step, not tool output or numbered sources, then the answer with its sources', async () => {
    let push: (s: string) => void = () => {};
    let close: () => void = () => {};
    const body = new ReadableStream<Uint8Array>({
      start(controller) {
        const enc = new TextEncoder();
        push = (s) => controller.enqueue(enc.encode(s));
        close = () => controller.close();
      },
    });
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(body, { headers: { 'content-type': 'text/event-stream' } })));
    mount();
    fireEvent.change(screen.getByLabelText('Message'), { target: { value: 'How much sod area is on sheet 2?' } });
    fireEvent.keyDown(screen.getByLabelText('Message'), { key: 'Enter' });

    await act(async () => {
      push(frame('tool_start', { tool: 'ask_documents', args: { document_id: 'a1b2c3', page: 2, query: 'sod' } }));
      push(
        frame('tool_result', {
          tool: 'ask_documents',
          result: { renderer: 'passages', data: { passages: [{ text: 'SOD 12450 SF', bbox: [10, 20, 30, 40] }] } },
        }),
      );
      push(frame('citations', { citations: [{ kind: 'page', ref: 'doc:2', page: 2, quote: 'SOD 12,450 SF' }] }));
      push(frame('tool_start', { tool: 'takeoff_explain_quantity', args: { page: 2 } }));
    });
    const step = await screen.findByTestId('doc-chat-step');
    expect(step.textContent).toBe('Checking the quantity...');
    const panel = screen.getByTestId('document-chat-panel').textContent ?? '';
    expect(panel).not.toMatch(/[{}[\]]|a1b2c3|bbox|ask_documents/);
    expect(screen.queryByRole('button', { name: /p\. 2/ })).toBeNull();

    await act(async () => {
      push(frame('tool_result', { tool: 'takeoff_explain_quantity', result: { renderer: 'table', data: {} } }));
      push(frame('text', { content: 'Sod on sheet 2 is **12,450 SF** [1].' }));
      push(frame('done', { message_id: 'm-1' }));
      close();
    });
    await waitFor(() => expect(screen.queryByTestId('doc-chat-step')).toBeNull());
    expect(screen.getByText(/12,450 SF/)).toBeTruthy();
    expect(screen.getByRole('button', { name: /p\. 2/ })).toBeTruthy();
  });
});

describe('a scale from the chat', () => {
  it('is a proposal card with the scale, the page and Apply', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(
        new Response(
          [
            frame('tool_start', { tool: 'propose_page_scale', args: { scale_text: '1/8 inch = 1 foot' } }),
            frame('tool_result', { tool: 'propose_page_scale', result: { renderer: 'action_proposal', data: scaleAction() } }),
            frame('text', { content: 'I prepared the scale **1/8" = 1\'-0"** for page 2. Apply it on the card.' }),
            frame('done', {}),
          ].join(''),
          { headers: { 'content-type': 'text/event-stream' } },
        ),
      ),
    );
    mount();
    fireEvent.change(screen.getByLabelText('Message'), { target: { value: 'scale is 1/8 inch = 1 foot' } });
    fireEvent.keyDown(screen.getByLabelText('Message'), { key: 'Enter' });
    await waitFor(() => expect(screen.getAllByText(/Set drawing scale/).length).toBeGreaterThan(0));
    expect(screen.getAllByText(/1:96/).length).toBeGreaterThan(0);
    expect(screen.getByRole('button', { name: /Apply/ })).toBeTruthy();
  });

  it('hands the applied scales to the viewer, and the previous ones on undo', () => {
    expect(pageScalesAfter(scaleAction('proposed'))).toBeNull();
    expect(pageScalesAfter(scaleAction('applied'))).toEqual({ documentId: 'doc-1', pageScales: SCALE_PAYLOAD.page_scales });
    expect(pageScalesAfter(scaleAction('reverted'))?.pageScales).toEqual({
      defaultScale: { pixelsPerUnit: 100, unitLabel: 'm' },
      byPage: {},
    });
    expect(useChatActionStore.getState().byId).toBeDefined();
  });
});
