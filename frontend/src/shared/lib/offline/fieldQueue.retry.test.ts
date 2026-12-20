import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { createFieldSender, getFieldQueue, resetFieldQueueForTests } from './fieldQueue';
import type { QueuedOp } from './mutationQueue';

const op: QueuedOp = {
  seq: 1,
  clientOpId: 'c1',
  method: 'POST',
  path: '/v1/field-diary/capture/punch/',
  kind: 'k',
  queuedAt: 1,
  retries: 0,
  owner: { userId: 'user-a' },
};

afterEach(() => {
  vi.unstubAllGlobals();
  resetFieldQueueForTests();
  sessionStorage.clear();
});

describe('field sender keeps captures the server could not take yet', () => {
  it.each([401, 408, 429])('treats %i as a retry, not a permanent refusal', async (status) => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response('{}', { status })));
    const out = await createFieldSender(() => ({}))(op);
    expect(out.kind).toBe('retry');
  });

  it('still rejects a validation error', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response('{"detail":"bad"}', { status: 422 })));
    const out = await createFieldSender(() => ({}))(op);
    expect(out.kind).toBe('rejected');
  });
});

describe('field queue in poor signal', () => {
  beforeEach(() => {
    vi.stubGlobal('indexedDB', undefined);
    sessionStorage.setItem('oe_field_session_user', 'user-a');
    sessionStorage.setItem('oe_field_session_token', 'tok');
  });

  it('never drops its own capture however many drains fail', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => { throw new TypeError('Failed to fetch'); }));
    const q = getFieldQueue(() => ({}));
    await q.enqueue({ method: 'POST', path: '/v1/field-diary/capture/punch/', body: { title: 'Seal' }, kind: 'punch' });
    for (let i = 0; i < 20; i += 1) await q.drain();
    expect(await q.pendingCount()).toBe(1);
  });
});
