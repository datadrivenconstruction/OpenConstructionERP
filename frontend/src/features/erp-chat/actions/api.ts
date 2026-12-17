// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * REST client for the assistant's proposed changes.
 *
 * Every call goes through the shared API client, so auth, the silent token
 * refresh, the demonstration's read-only refusal and error normalisation work
 * exactly as they do for the rest of the app. A refused request throws
 * `ApiError`; `actionErrors.ts` reads its code and field messages.
 *
 * Responses are normalised on the way in (`normalizeChatAction`), so a
 * component can rely on every array and flag being present.
 */
import { apiGet, apiPatch, apiPost } from '@/shared/lib/api';
import {
  isChatAction,
  normalizeActionList,
  normalizeChatAction,
  type ChatAction,
  type ChatActionBatchError,
  type ChatActionBatchResponse,
  type ChatActionListFilters,
  type ChatActionListResponse,
} from './types';


/**
 * Query string for a list request. Keys without a value are left out
 * entirely: `project_id=` or `status=null` would be a filter on "nothing".
 */
export function buildActionListQuery(filters: ChatActionListFilters): string {
  const params = new URLSearchParams();
  const status = Array.isArray(filters.status) ? filters.status.join(',') : (filters.status as string | undefined);
  const entries: [string, string | number | undefined][] = [
    ['project_id', filters.project_id],
    ['status', status],
    ['session_id', filters.session_id],
    ['batch_id', filters.batch_id],
    ['source', filters.source],
    ['limit', filters.limit],
    ['offset', filters.offset],
  ];
  for (const [key, value] of entries) {
    if (value === undefined || value === null || value === '') continue;
    params.set(key, String(value));
  }
  const qs = params.toString();
  return qs ? `?${qs}` : '';
}

/** Proposals visible to the caller, newest first, with per-status counts. */
export async function listChatActions(filters: ChatActionListFilters = {}): Promise<ChatActionListResponse> {
  const raw = await apiGet<unknown>(`/v1/erp_chat/actions/${buildActionListQuery(filters)}`);
  return normalizeActionList(raw);
}

/** One proposal as the server sees it now. */
export async function getChatAction(id: string): Promise<ChatAction> {
  return normalizeChatAction(await apiGet<ChatAction>(`/v1/erp_chat/actions/${encodeURIComponent(id)}/`));
}

/**
 * Change values of a proposal before it is applied. Send only the keys the
 * person changed; the server re-validates and rebuilds the preview.
 */
export async function patchChatAction(id: string, payload: Record<string, unknown>): Promise<ChatAction> {
  return normalizeChatAction(await apiPatch<ChatAction>(`/v1/erp_chat/actions/${encodeURIComponent(id)}/`, { payload }));
}

/**
 * Write the change. Returns the action in status `applied`, or in status
 * `failed` (still HTTP 200) when the domain write itself failed.
 */
const applyInFlight = new Map<string, Promise<ChatAction>>();

export function applyChatAction(id: string): Promise<ChatAction> {
  // A second click while the first apply is on the wire joins it instead of
  // sending a second request.
  const pending = applyInFlight.get(id);
  if (pending) return pending;
  const request = apiPost<ChatAction>(`/v1/erp_chat/actions/${encodeURIComponent(id)}/apply/`)
    .then(normalizeChatAction)
    .finally(() => applyInFlight.delete(id));
  applyInFlight.set(id, request);
  return request;
}

/** Decline a proposal. Nothing is written to the project. */
export async function rejectChatAction(id: string, note?: string): Promise<ChatAction> {
  const body = note && note.trim() ? { note: note.trim() } : {};
  return normalizeChatAction(await apiPost<ChatAction>(`/v1/erp_chat/actions/${encodeURIComponent(id)}/reject/`, body));
}

/**
 * Apply several proposals; each one succeeds or fails on its own. `items` holds
 * every visible action in its new state, `errors` the ids that were refused
 * (a locked bill, a changed record) with the reason.
 */
export async function applyChatActionsBatch(ids: string[]): Promise<ChatActionBatchResponse> {
  const raw = await apiPost<unknown>(`/v1/erp_chat/actions/apply-batch/`, { ids });
  return normalizeBatchResponse(raw);
}

/** Decline several proposals with one shared optional note; same response shape as apply-batch. */
export async function rejectChatActionsBatch(ids: string[], note?: string): Promise<ChatActionBatchResponse> {
  const trimmed = note?.trim();
  const raw = await apiPost<unknown>(`/v1/erp_chat/actions/reject-batch/`, trimmed ? { ids, note: trimmed } : { ids });
  return normalizeBatchResponse(raw);
}

function normalizeBatchResponse(rawIn: unknown): ChatActionBatchResponse {
  const raw = (rawIn ?? {}) as { items?: unknown[]; errors?: unknown[] };
  const items = Array.isArray(raw.items) ? raw.items.filter(isChatAction).map((a) => normalizeChatAction(a)) : [];
  const errors: ChatActionBatchError[] = [];
  for (const e of Array.isArray(raw.errors) ? raw.errors : []) {
    if (typeof e !== 'object' || e === null) continue;
    const r = e as Record<string, unknown>;
    if (typeof r.id !== 'string') continue;
    errors.push({
      id: r.id,
      status_code: typeof r.status_code === 'number' ? r.status_code : 400,
      code: typeof r.code === 'string' ? r.code : 'domain_error',
      message: typeof r.message === 'string' ? r.message : '',
      message_key: typeof r.message_key === 'string' ? r.message_key : null,
    });
  }
  return { items, errors };
}

/** Undo an applied change, when the record is unchanged since. */
export async function revertChatAction(id: string, note?: string): Promise<ChatAction> {
  const body = note && note.trim() ? { note: note.trim() } : {};
  return normalizeChatAction(await apiPost<ChatAction>(`/v1/erp_chat/actions/${encodeURIComponent(id)}/revert/`, body));
}
