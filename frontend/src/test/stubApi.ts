// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { vi } from 'vitest';

export interface ApiCall {
  method: string;
  path: string;
  body: Record<string, unknown>;
}

type Answer = unknown | ((call: ApiCall) => unknown);

/**
 * Answer every `fetch` of a page test from `routes`, keyed `"GET /v1/..."` and
 * matched on the path without `/api` and the query. Anything else reads as an
 * empty list. Returns the writes in the order they were sent.
 */
export function stubApi(routes: Record<string, Answer>): ApiCall[] {
  const writes: ApiCall[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(input instanceof Request ? input.url : String(input), 'http://localhost');
      const method = (init?.method ?? 'GET').toUpperCase();
      const path = url.pathname.replace(/^\/api/, '');
      const body = typeof init?.body === 'string' ? JSON.parse(init.body) : {};
      const call = { method, path, body };
      if (method !== 'GET') writes.push(call);
      const route = routes[`${method} ${path}`];
      const answer = typeof route === 'function' ? route(call) : route;
      return new Response(JSON.stringify(answer ?? []), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      });
    }),
  );
  return writes;
}
