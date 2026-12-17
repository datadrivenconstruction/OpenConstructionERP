import { describe, expect, it, vi } from 'vitest';
import { renderHook, waitFor } from '@testing-library/react';

vi.mock('../../lib/vector/sheet', () => ({
  loadVectorSheet: (pg: { n: number }) => Promise.resolve({ count: 1, page: pg.n }),
}));

import { useVectorSheet } from '../useVectorSnap';

describe('useVectorSheet', () => {
  it('never returns the previous page sheet for a new page', async () => {
    let releasePage2: (v: unknown) => void = () => {};
    const doc = {
      getPage: (n: number) =>
        n === 2 ? new Promise((r) => { releasePage2 = () => r({ n }); }) : Promise.resolve({ n }),
    };
    const { result, rerender } = renderHook(({ page }) => useVectorSheet(doc as never, page, true), {
      initialProps: { page: 1 },
    });
    await waitFor(() => expect(result.current.status).toBe('ready'));
    expect((result.current.sheet as unknown as { page: number }).page).toBe(1);
    rerender({ page: 2 });
    // First render after the switch: the page-1 sheet must not leak through as settled.
    expect(result.current.sheet).toBeNull();
    expect(result.current.status).toBe('loading');
    releasePage2(null);
    await waitFor(() => expect(result.current.status).toBe('ready'));
    expect((result.current.sheet as unknown as { page: number }).page).toBe(2);
  });
});
