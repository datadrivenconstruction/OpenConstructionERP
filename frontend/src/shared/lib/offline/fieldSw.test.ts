import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it, vi } from 'vitest';

describe('field-sw.js clear message', () => {
  it('drops the data cache on oe-field-clear', async () => {
    const handlers: Record<string, (e: unknown) => void> = {};
    const del = vi.fn().mockResolvedValue(true);
    const selfStub = { addEventListener: (t: string, h: (e: unknown) => void) => (handlers[t] = h), clients: {} };
    const src = readFileSync(resolve(__dirname, '../../../../public/field-sw.js'), 'utf8');
    new Function('self', 'caches', src)(selfStub, {
      keys: async () => ['oe-field-data-v1', 'oe-field-shell-v1'],
      delete: del,
    });
    let pending: Promise<unknown> = Promise.resolve();
    handlers.message!({ data: { type: 'oe-field-clear' }, waitUntil: (p: Promise<unknown>) => (pending = p) });
    await pending;
    expect(del).toHaveBeenCalledWith('oe-field-data-v1');
    expect(del).not.toHaveBeenCalledWith('oe-field-shell-v1');
  });
});

describe('field-sw.js offline shell', () => {
  it('refreshes the cached shell from every online navigation', async () => {
    const handlers: Record<string, (e: unknown) => void> = {};
    const put = vi.fn().mockResolvedValue(undefined);
    const selfStub = { addEventListener: (t: string, h: (e: unknown) => void) => (handlers[t] = h), clients: {} };
    const src = readFileSync(resolve(__dirname, '../../../../public/field-sw.js'), 'utf8');
    const page = new Response('<html></html>', { status: 200, headers: { 'content-type': 'text/html' } });
    new Function('self', 'caches', 'fetch', src)(
      selfStub,
      { open: async () => ({ put, match: async () => undefined }) },
      async () => page,
    );
    const waits: Promise<unknown>[] = [];
    let responded: Promise<Response> | undefined;
    handlers.fetch!({
      request: { method: 'GET', url: 'https://site.test/field/today', mode: 'navigate' },
      respondWith: (p: Promise<Response>) => (responded = p),
      waitUntil: (p: Promise<unknown>) => waits.push(p),
    });
    expect(await responded).toBe(page);
    await Promise.all(waits);
    expect(put).toHaveBeenCalledWith('/index.html', expect.any(Response));
  });
});
