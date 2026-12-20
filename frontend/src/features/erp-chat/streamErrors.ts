// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// Shared error and idle handling for the chat's SSE stream: the dock and the
// full page both read the same endpoint and must fail the same, readable way.
import i18next from 'i18next';
import { activeLanguageTag, extractErrorMessageFromBody } from '@/shared/lib/api';

/**
 * The server sends a keepalive comment every 15 s while the model works, so a
 * stream silent for this long is dead (proxy dropped it, server stalled).
 */
export const CHAT_STREAM_IDLE_MS = 90_000;

export class ChatStreamIdleError extends Error {
  constructor() {
    super('chat stream idle');
    this.name = 'ChatStreamIdleError';
  }
}

/** `i18next.t` with its default text when the catalogue is not ready (it then returns nothing useful). */
function tr(key: string, opts: { defaultValue: string } & Record<string, unknown>): string {
  const out = i18next.t(key, opts);
  if (typeof out === 'string' && out.length > 0 && out !== key) return out;
  return opts.defaultValue.replace(/\{\{(\w+)\}\}/g, (_m, n: string) => String(opts[n] ?? ''));
}

/** Accept-Language for the raw stream fetch, so the server writes its errors in the UI language. */
export function chatLanguageHeaders(): Record<string, string> {
  const tag = activeLanguageTag();
  return tag ? { 'Accept-Language': tag } : {};
}

/** One read that rejects with {@link ChatStreamIdleError} when nothing arrives in `idleMs`. */
export async function readWithIdleTimeout<T>(
  reader: ReadableStreamDefaultReader<T>,
  idleMs: number = CHAT_STREAM_IDLE_MS,
): Promise<ReadableStreamReadResult<T>> {
  let timer: ReturnType<typeof setTimeout> | undefined;
  const idle = new Promise<never>((_, reject) => {
    timer = setTimeout(() => {
      void reader.cancel().catch(() => undefined);
      reject(new ChatStreamIdleError());
    }, idleMs);
  });
  try {
    return await Promise.race([reader.read(), idle]);
  } finally {
    clearTimeout(timer);
  }
}

/** The message for a non-2xx stream response: the server's own (translated) text when it sent one. */
export function chatHttpErrorMessage(status: number, bodyText: string): string {
  let body: unknown = bodyText;
  try {
    body = JSON.parse(bodyText);
  } catch {
    // Plain-text body.
  }
  const fromServer = extractErrorMessageFromBody(body);
  if (fromServer) return fromServer;
  return tr('chat.stream_error.http', {
    status,
    defaultValue: 'The AI service answered with an error ({{status}}). Try again.',
  });
}

/** The message for a stream that failed after it started (or never connected). */
export function chatStreamFailureMessage(err: unknown): string {
  if (err instanceof ChatStreamIdleError) {
    return tr('chat.stream_error.idle', {
      defaultValue: 'The AI stopped responding. Your question is kept: try again.',
    });
  }
  return tr('chat.stream_error.connection', {
    defaultValue: 'Could not reach the AI service. Check your connection and try again.',
  });
}

export function chatBadFormatMessage(): string {
  return tr('chat.stream_error.bad_format', {
    defaultValue: 'The AI service sent an unexpected response. Try again.',
  });
}

/** An `error` event inside the stream that carried no message of its own. */
export function chatServerErrorMessage(): string {
  return tr('chat.stream_error.server', {
    defaultValue: 'The AI service could not answer. Try again.',
  });
}
