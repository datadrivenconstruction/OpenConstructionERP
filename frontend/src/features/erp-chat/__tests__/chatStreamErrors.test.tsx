// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// How the full-page chat fails:
// - a refused request shows the server's own message (already in the reader's
//   language), never "Error: 500 - {json}";
// - a stream that goes silent past the idle limit ends with a clear message
//   instead of a spinner that never stops, and keeps the question for a retry;
// - the failed answer offers "Try again", which resends the same question.
//
// Run:  npx vitest run src/features/erp-chat/__tests__/chatStreamErrors.test.tsx

import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { act, cleanup, fireEvent, render, renderHook, screen, waitFor } from '@testing-library/react';

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, opts?: Record<string, unknown>) =>
      typeof opts?.defaultValue === 'string'
        ? opts.defaultValue.replace(/\{\{(\w+)\}\}/g, (_m: string, n: string) => String(opts[n] ?? ''))
        : key,
    i18n: { language: 'de', changeLanguage: vi.fn() },
  }),
  Trans: ({ children }: { children: unknown }) => children,
  initReactI18next: { type: '3rdParty', init: () => {} },
}));

const chatApi = vi.hoisted(() => ({
  fetchChatSessions: vi.fn(),
  fetchSessionMessages: vi.fn(),
  deleteChatSession: vi.fn(),
  submitFeedback: vi.fn(),
}));
vi.mock('../api', () => chatApi);
vi.mock('../full-page/right/renderers', () => ({ RENDERER_REGISTRY: {} }));
vi.mock('@/features/ai/api', () => ({
  aiApi: { getSettings: () => Promise.resolve({ ai_ready: true }) },
}));
vi.mock('@/features/ai-estimator/useAiReadiness', () => ({ hasLlmKey: () => true }));

import { useChatFullPage } from '../full-page/useChatFullPage';
import MessageBubble from '../full-page/left/MessageBubble';
import { useAuthStore } from '@/stores/useAuthStore';

async function mountHook() {
  const view = renderHook(() => useChatFullPage());
  await waitFor(() => expect(view.result.current.aiConfigured).toBe(true));
  await waitFor(() => expect(view.result.current.sessionsLoading).toBe(false));
  return view;
}

beforeEach(() => {
  chatApi.fetchChatSessions.mockResolvedValue({ items: [], total: 0 });
  useAuthStore.setState({ accessToken: 'token' } as never);
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.clearAllMocks();
});

describe('full-page chat failures', () => {
  it("shows the server's message for a refused request and keeps the question", async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => ({
        ok: false,
        status: 503,
        headers: new Headers({ 'content-type': 'application/json' }),
        text: async () => JSON.stringify({ detail: 'Der KI-Dienst ist gerade überlastet.' }),
      })),
    );
    const view = await mountHook();
    act(() => view.result.current.sendMessage('Wie viel Beton?'));
    await waitFor(() => expect(view.result.current.isStreaming).toBe(false));

    const answer = view.result.current.messages.at(-1)!;
    expect(answer.errorText).toBe('Der KI-Dienst ist gerade überlastet.');
    expect(answer.lastUserPrompt).toBe('Wie viel Beton?');
    expect(answer.content).not.toMatch(/Error:/);
  });

  it('ends a silent stream after the idle limit instead of spinning forever', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const reader = {
      read: () => new Promise<never>(() => undefined),
      cancel: vi.fn(async () => undefined),
    };
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => ({
        ok: true,
        status: 200,
        headers: new Headers({ 'content-type': 'text/event-stream' }),
        body: { getReader: () => reader },
        text: async () => '',
      })),
    );
    const view = await mountHook();
    act(() => view.result.current.sendMessage('Kosten Bodenplatte?'));
    await waitFor(() => expect(view.result.current.isStreaming).toBe(true));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(91_000);
    });
    await waitFor(() => expect(view.result.current.isStreaming).toBe(false));

    const answer = view.result.current.messages.at(-1)!;
    expect(answer.errorText).toMatch(/stopped responding/);
    expect(answer.lastUserPrompt).toBe('Kosten Bodenplatte?');
  });

  it('offers a retry that resends the same question', () => {
    const onRetry = vi.fn();
    render(
      <MessageBubble
        message={{
          id: 'a1',
          role: 'assistant',
          content: '',
          ts: new Date(),
          errorText: 'The AI stopped responding. Your question is kept: try again.',
          lastUserPrompt: 'Kosten Bodenplatte?',
        }}
        onRetry={onRetry}
      />,
    );
    expect(screen.getByRole('alert').textContent).toMatch(/stopped responding/);
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(onRetry).toHaveBeenCalledWith('Kosten Bodenplatte?');
  });
});
