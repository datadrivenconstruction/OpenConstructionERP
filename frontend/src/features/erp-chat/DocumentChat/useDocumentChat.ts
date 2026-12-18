// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { useCallback, useEffect, useRef, useState } from 'react';
import type { TFunction } from 'i18next';
import { useTranslation } from 'react-i18next';
import { apiGet, apiPost } from '@/shared/lib/api';
import { useAuthStore } from '@/stores/useAuthStore';
import { uuid } from '@/shared/lib/browser';
import { fetchSessionMessages } from '../api';
import { persistedEntries, type PersistedChatMessage } from '../transcript';
import type { ToolCallInfo } from '../types';
import { useChatActionStore } from '../actions/useChatActions';
import { isChatAction, normalizeChatAction, type ChatAction } from '../actions/types';
import type { ChatUsage, Citation, DocChatMessage, DocumentRef, PreviewShape } from './types';
import { storedRegionLabel } from './regionOutline';
import { useChatRegionStore } from './useChatRegionStore';
import { useDocumentChatContext } from './useDocumentChatContext';
import { useDocumentChatStore } from './useDocumentChatStore';

export interface SessionRow {
  id: string;
  title?: string;
  message_count?: number | null;
  document_version: string | null;
  created_at?: string;
  updated_at: string;
}

/** Earlier conversations of this document version that hold at least one message, newest first. */
export function historyOf(rows: readonly SessionRow[] | null | undefined, version: string | null, activeId: string | null): SessionRow[] {
  // A failed or mocked sessions call can hand back a non-array: no history then, never a crash.
  if (!Array.isArray(rows)) return [];
  return rows
    .filter((s) => (s.document_version ?? null) === version && (s.message_count ?? 1) > 0 && s.id !== activeId)
    .sort((a, b) => Date.parse(b.updated_at) - Date.parse(a.updated_at));
}

const CITATION_KINDS = ['page', 'element', 'cell', 'layer', 'shape'];

/** Citations carried by a tool result (`data.citations`), checked for shape. */
export function citationsOf(result: ToolCallInfo['result'] | undefined): Citation[] {
  const data = result?.data as { citations?: unknown } | undefined;
  if (!data || !Array.isArray(data.citations)) return [];
  return data.citations.filter(
    (c): c is Citation =>
      typeof c === 'object' &&
      c !== null &&
      CITATION_KINDS.includes((c as Citation).kind) &&
      typeof (c as Citation).ref === 'string',
  );
}

/** The proposal a tool result carries, or null. */
export function actionOf(result: ToolCallInfo['result'] | undefined): ChatAction | null {
  if (result?.renderer !== 'action_proposal' || !isChatAction(result.data)) return null;
  return normalizeChatAction(result.data);
}

/** The shapes of every proposal still waiting, for the viewer to draw. */
export function previewShapesOf(actions: readonly ChatAction[]): PreviewShape[] {
  const out: PreviewShape[] = [];
  for (const action of actions) {
    if (action.status !== 'proposed' || action.preview_kind !== 'shapes') continue;
    for (const raw of action.shapes ?? []) {
      const points = Array.isArray(raw.points) ? (raw.points as PreviewShape['points']) : [];
      out.push({
        id: String(raw.id),
        type: String(raw.type ?? 'area'),
        page: Number(raw.page ?? 1),
        points,
        value: typeof raw.value === 'number' ? raw.value : null,
        unit: typeof raw.unit === 'string' ? raw.unit : undefined,
        confidence: typeof raw.confidence === 'number' ? raw.confidence : null,
        excluded: raw.excluded === true,
        label: typeof raw.label === 'string' ? raw.label : undefined,
        actionId: action.id,
        space: raw.space === 'dwg_world' ? 'dwg_world' : 'pdf_pt',
        documentId: typeof raw.document_id === 'string' ? raw.document_id : undefined,
      });
    }
  }
  return out;
}

/** The DWG objects a highlight_entities result lights up, or null. */
export function highlightOf(result: ToolCallInfo['result'] | undefined): { drawingId: string; ids: string[] } | null {
  if (result?.renderer !== 'dwg_highlight') return null;
  const data = result.data as { drawing_id?: unknown; entity_ids?: unknown } | undefined;
  if (!data || typeof data.drawing_id !== 'string' || !Array.isArray(data.entity_ids)) return null;
  return { drawingId: data.drawing_id, ids: data.entity_ids.filter((id): id is string => typeof id === 'string') };
}

/** Rebuild messages from a stored session (same rows the full-page chat reads). */
export function messagesFromPersisted(rows: unknown[], t?: TFunction): DocChatMessage[] {
  const out: DocChatMessage[] = [];
  for (const raw of rows as PersistedChatMessage[]) {
    if (raw.role !== 'user' && raw.role !== 'assistant') continue;
    const results = persistedEntries(raw.tool_results);
    const calls: ToolCallInfo[] = results.map((r, i) => ({
      id: `${raw.id}-${i}`,
      name: typeof r.tool === 'string' ? r.tool : 'tool',
      status: 'done',
      result: r.result as ToolCallInfo['result'],
      startedAt: 0,
    }));
    out.push({
      id: raw.id,
      role: raw.role,
      content: raw.content ?? '',
      toolCalls: calls,
      citations: calls.flatMap((c) => citationsOf(c.result)),
      actions: calls.map((c) => actionOf(c.result)).filter((a): a is ChatAction => a !== null),
      regionLabel: t && raw.role === 'user' ? storedRegionLabel(raw, t) : undefined,
      ts: Date.parse(raw.created_at) || 0,
    });
  }
  return out;
}

export const SCALE_ACTION = 'takeoff.set_page_scale';

/** The page scales a scale action leaves on its document: the new ones when applied, the old ones when undone. */
export function pageScalesAfter(
  action: ChatAction,
): { documentId: string; pageScales: Record<string, unknown> } | null {
  if (action.action_type !== SCALE_ACTION) return null;
  const documentId = action.payload.document_id;
  if (typeof documentId !== 'string') return null;
  const key = action.status === 'applied' ? 'page_scales' : action.status === 'reverted' ? 'previous_page_scales' : null;
  if (!key) return null;
  const found = action.payload[key];
  const pageScales =
    found && typeof found === 'object'
      ? (found as Record<string, unknown>)
      : key === 'previous_page_scales'
        ? { defaultScale: { pixelsPerUnit: 100, unitLabel: 'm' }, byPage: {} }
        : null;
  return pageScales ? { documentId, pageScales } : null;
}

/** The message of a JSON error body (`{"detail": ...}`), so the bubble never shows raw JSON. */
export function readableError(body: string): string {
  const text = body.trim();
  if (!text.startsWith('{') && !text.startsWith('[')) return text;
  try {
    const parsed = JSON.parse(text) as { detail?: unknown; message?: unknown };
    const detail = parsed?.detail ?? parsed?.message;
    if (typeof detail === 'string') return detail;
    if (detail && typeof detail === 'object' && typeof (detail as { message?: unknown }).message === 'string') {
      return (detail as { message: string }).message;
    }
    if (Array.isArray(detail) && typeof detail[0]?.msg === 'string') return String(detail[0].msg);
  } catch {
    /* not JSON after all */
  }
  return '';
}

/** The SSE frames of a response body as `{event, data}`; blank lines end a frame. */
export async function* sseFrames(
  body: ReadableStream<Uint8Array>,
): AsyncGenerator<{ event: string; data: Record<string, unknown> }> {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  let event = '';
  for (;;) {
    const { done, value } = await reader.read();
    if (done) return;
    buffer += decoder.decode(value, { stream: true });
    const lines = buffer.split('\n');
    buffer = lines.pop() ?? '';
    for (const raw of lines) {
      const line = raw.replace(/\r$/, '');
      if (line.trim() === '') {
        event = '';
      } else if (line.startsWith('event:')) {
        event = line.slice(6).trim();
      } else if (line.startsWith('data:')) {
        const json = line.slice(5).trim();
        if (!json || json === '[DONE]') continue;
        try {
          yield { event, data: JSON.parse(json) as Record<string, unknown> };
        } catch {
          /* a frame that is not JSON is skipped, like in the other chats */
        }
      }
    }
  }
}

/**
 * One chat bound to one document version: history is found again by
 * (kind, id, version), every message carries the document context, and the
 * answer's citations, proposals and usage are kept next to the text.
 */
export function useDocumentChat(doc: DocumentRef) {
  const { t, i18n } = useTranslation();
  // Read when a history arrives; a language change must not reload the conversation.
  const tRef = useRef(t);
  tRef.current = t;
  const getContext = useDocumentChatContext(doc);
  const [messages, setMessages] = useState<DocChatMessage[]>([]);
  const [isStreaming, setStreaming] = useState(false);
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [usage, setUsage] = useState<ChatUsage | null>(null);
  const [sessions, setSessions] = useState<SessionRow[]>([]);
  const abortRef = useRef<AbortController | null>(null);
  const setPreviewShapes = useDocumentChatStore((s) => s.setPreviewShapes);
  const version = doc.version ? String(doc.version) : null;

  const refreshUsage = useCallback(async () => {
    try {
      setUsage(await apiGet<ChatUsage>('/v1/erp_chat/usage/'));
    } catch {
      /* the header simply shows no usage */
    }
  }, []);

  const refreshSessions = useCallback(async () => {
    try {
      const qs = new URLSearchParams({ document_kind: doc.kind, document_id: doc.id });
      const page = await apiGet<{ items: SessionRow[] }>(`/v1/erp_chat/sessions/?${qs.toString()}`);
      setSessions(page.items);
      return page.items;
    } catch {
      return [];
    }
  }, [doc.kind, doc.id]);

  // History of this document version, and the usage line.
  useEffect(() => {
    let cancelled = false;
    setMessages([]);
    setSessionId(null);
    (async () => {
      try {
        const items = await refreshSessions();
        const match = items.find((s) => (s.document_version ?? null) === version);
        if (!match || cancelled) return;
        const rows = await fetchSessionMessages(match.id);
        if (cancelled) return;
        const restored = messagesFromPersisted(rows, tRef.current);
        useChatActionStore.getState().upsertMany(restored.flatMap((m) => m.actions));
        setSessionId(match.id);
        setMessages(restored);
      } catch {
        /* an empty conversation is the honest fallback */
      }
    })();
    void refreshUsage();
    return () => {
      cancelled = true;
    };
  }, [doc.kind, doc.id, version, refreshUsage, refreshSessions]);

  // The viewer draws the shapes of proposals that wait for an accept.
  const byId = useChatActionStore((s) => s.byId);
  useEffect(() => {
    const live = messages.flatMap((m) => m.actions).map((a) => byId[a.id] ?? a);
    setPreviewShapes(previewShapesOf(live));
    return () => setPreviewShapes([]);
  }, [messages, byId, setPreviewShapes]);

  // A scale set from the chat reaches the viewer the moment it is applied or undone.
  const seenStatus = useRef(new Map<string, string>());
  useEffect(() => {
    const live = messages.flatMap((m) => m.actions).map((a) => byId[a.id] ?? a);
    for (const action of live) {
      if (action.action_type !== SCALE_ACTION) continue;
      const before = seenStatus.current.get(action.id);
      seenStatus.current.set(action.id, action.status);
      if (before === undefined || before === action.status) continue;
      const update = pageScalesAfter(action);
      if (update) useDocumentChatStore.getState().publishPageScales(update.documentId, update.pageScales);
    }
  }, [messages, byId]);

  const send = useCallback(
    async (text: string) => {
      const trimmed = text.trim();
      if (!trimmed || isStreaming) return;
      const aiId = uuid();
      // The selected area stays for the following messages too.
      const { region, chip } = useChatRegionStore.getState();
      setMessages((prev) => [
        ...prev,
        { id: uuid(), role: 'user', content: trimmed, toolCalls: [], citations: [], actions: [], regionLabel: (region && chip) || undefined, ts: Date.now() },
        { id: aiId, role: 'assistant', content: '', toolCalls: [], citations: [], actions: [], ts: Date.now() },
      ]);
      setStreaming(true);
      const patch = (fn: (m: DocChatMessage) => DocChatMessage) =>
        setMessages((prev) => prev.map((m) => (m.id === aiId ? fn(m) : m)));
      const controller = new AbortController();
      abortRef.current = controller;
      const token = useAuthStore.getState().accessToken;
      const ctx = getContext();
      try {
        const response = await fetch('/api/v1/erp_chat/stream/', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', ...(token ? { Authorization: `Bearer ${token}` } : {}) },
          body: JSON.stringify({
            message: trimmed,
            session_id: sessionId,
            project_id: ctx.project_id,
            locale: i18n.language,
            client_context: region ? { ...ctx, region } : ctx,
          }),
          signal: controller.signal,
        });
        const isStream = (response.headers.get('content-type') ?? '').includes('text/event-stream');
        if (!response.ok || !isStream || !response.body) {
          const detail = response.ok ? '' : await response.text().catch(() => '');
          patch((m) => ({ ...m, error: readableError(detail) || `HTTP ${response.status}` }));
          return;
        }
        for await (const { event, data } of sseFrames(response.body)) {
          if (event === 'session_id' && typeof data.session_id === 'string') {
            setSessionId(data.session_id);
          } else if (event === 'text' && typeof data.content === 'string') {
            const chunk = data.content;
            patch((m) => ({ ...m, content: m.content + chunk }));
          } else if (event === 'tool_start') {
            const call: ToolCallInfo = {
              id: uuid(),
              name: String(data.tool ?? 'tool'),
              status: 'running',
              input: data.args as Record<string, unknown> | undefined,
              startedAt: Date.now(),
            };
            patch((m) => ({ ...m, toolCalls: [...m.toolCalls, call] }));
          } else if (event === 'tool_result') {
            const result = data.result as ToolCallInfo['result'];
            const action = actionOf(result);
            if (action) useChatActionStore.getState().upsert(action);
            const lit = highlightOf(result);
            if (lit) useDocumentChatStore.getState().setHighlightEntities(lit);
            patch((m) => {
              const index = [...m.toolCalls].reverse().findIndex((c) => c.status === 'running');
              const at = index === -1 ? -1 : m.toolCalls.length - 1 - index;
              return {
                ...m,
                toolCalls: m.toolCalls.map((c, i) =>
                  i === at ? { ...c, status: result?.renderer === 'error' ? 'error' : 'done', result } : c,
                ),
                actions: action ? [...m.actions, action] : m.actions,
              };
            });
          } else if (event === 'citations' && Array.isArray(data.citations)) {
            const found = citationsOf({ data: { citations: data.citations } });
            patch((m) => ({ ...m, citations: [...m.citations, ...found] }));
          } else if (event === 'error') {
            patch((m) => ({ ...m, error: String(data.message ?? 'error') }));
          } else if (event === 'done') {
            if (typeof data.tokens_24h === 'number' && typeof data.token_budget === 'number') {
              setUsage((u) => ({
                tokens_24h: data.tokens_24h as number,
                token_budget: data.token_budget as number,
                within_budget: (data.tokens_24h as number) < (data.token_budget as number),
                provider: typeof data.provider === 'string' ? data.provider : (u?.provider ?? null),
                model: typeof data.model === 'string' ? data.model : (u?.model ?? null),
              }));
            }
            if (typeof data.message_id === 'string') {
              const realId = data.message_id;
              setMessages((prev) => prev.map((m) => (m.id === aiId ? { ...m, id: realId } : m)));
            }
          }
        }
      } catch (err) {
        if ((err as { name?: string }).name !== 'AbortError') {
          patch((m) => ({ ...m, error: String((err as Error)?.message ?? err) }));
        }
      } finally {
        setStreaming(false);
        abortRef.current = null;
        void refreshSessions();
      }
    },
    [getContext, i18n.language, isStreaming, sessionId, refreshSessions],
  );

  const stop = useCallback(() => abortRef.current?.abort(), []);

  const undoBatch = useCallback(async (batchId: string) => {
    const res = await apiPost<{ items: unknown[]; errors: { id: string; message: string }[] }>(
      '/v1/erp_chat/actions/revert-batch/',
      { batch_id: batchId },
    );
    const items = res.items.filter(isChatAction).map((a) => normalizeChatAction(a));
    useChatActionStore.getState().upsertMany(items, { force: true });
    return { reverted: items.length, refused: res.errors };
  }, []);

  /** Start an empty conversation about the same document; the previous one stays in the history. */
  const newChat = useCallback(async () => {
    if (isStreaming || messages.length === 0) return;
    useChatRegionStore.getState().clear();
    try {
      const created = await apiPost<SessionRow>('/v1/erp_chat/sessions/', {
        project_id: getContext().project_id ?? null,
        document_kind: doc.kind,
        document_id: doc.id,
        document_version: version,
      });
      setSessionId(created.id);
    } catch {
      setSessionId(null);
    }
    setMessages([]);
    void refreshSessions();
  }, [doc.id, doc.kind, getContext, isStreaming, messages.length, refreshSessions, version]);

  /** Reopen an earlier conversation of this document. */
  const openSession = useCallback(
    async (id: string) => {
      if (isStreaming || id === sessionId) return;
      const restored = messagesFromPersisted(await fetchSessionMessages(id), tRef.current);
      useChatActionStore.getState().upsertMany(restored.flatMap((m) => m.actions));
      setSessionId(id);
      setMessages(restored);
    },
    [isStreaming, sessionId],
  );

  const exportChat = useCallback(async () => {
    if (!sessionId) return;
    const data = await apiGet<unknown>(`/v1/erp_chat/sessions/${sessionId}/export/`);
    const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' }));
    const link = document.createElement('a');
    link.href = url;
    link.download = `chat-${doc.kind}-${doc.id}.json`;
    link.click();
    URL.revokeObjectURL(url);
  }, [doc.id, doc.kind, sessionId]);

  return { messages, isStreaming, sessionId, usage, sessions, version, send, stop, undoBatch, exportChat, newChat, openSession };
}
