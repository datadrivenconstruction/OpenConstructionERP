// DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { describe, expect, it, vi } from 'vitest';

const post = vi.fn();
vi.mock('@/shared/lib/api', async (orig) => ({ ...(await orig<object>()), apiPost: (...a: unknown[]) => post(...a) }));

describe('applyChatAction', () => {
  it('a double click sends one request and both callers get its answer', async () => {
    let resolve: (v: unknown) => void = () => {};
    post.mockReturnValueOnce(new Promise((r) => { resolve = r; }));
    const { applyChatAction } = await import('./api');
    const a = applyChatAction('a1');
    const b = applyChatAction('a1');
    resolve({ id: 'a1', status: 'applied' });
    const [ra, rb] = await Promise.all([a, b]);
    expect(post).toHaveBeenCalledTimes(1);
    expect(ra.status).toBe('applied');
    expect(rb).toBe(ra);
  });
});
