import { renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { needsFallbackPolling, useLiveFallbackPolling } from './useLiveFallbackPolling';

function setVisibility(state: DocumentVisibilityState): void {
  Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => state });
}

describe('needsFallbackPolling', () => {
  it('polls only while a syncable document has no open socket', () => {
    expect(needsFallbackPolling(true, 'closed')).toBe(true);
    expect(needsFallbackPolling(true, 'error')).toBe(true);
    expect(needsFallbackPolling(true, 'connecting')).toBe(true);
    expect(needsFallbackPolling(true, 'open')).toBe(false);
    expect(needsFallbackPolling(true, 'idle')).toBe(false);
    expect(needsFallbackPolling(false, 'closed')).toBe(false);
  });
});

describe('useLiveFallbackPolling', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    setVisibility('visible');
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it('refreshes every interval while the tab is visible', () => {
    const refresh = vi.fn();
    renderHook(() => useLiveFallbackPolling(true, refresh, 10_000));
    vi.advanceTimersByTime(30_000);
    expect(refresh).toHaveBeenCalledTimes(3);
  });

  it('skips hidden ticks and catches up when the tab returns', () => {
    const refresh = vi.fn();
    renderHook(() => useLiveFallbackPolling(true, refresh, 10_000));
    setVisibility('hidden');
    vi.advanceTimersByTime(30_000);
    expect(refresh).not.toHaveBeenCalled();
    setVisibility('visible');
    document.dispatchEvent(new Event('visibilitychange'));
    expect(refresh).toHaveBeenCalledTimes(1);
  });

  it('stops when the live channel is back', () => {
    const refresh = vi.fn();
    const { rerender } = renderHook(({ active }) => useLiveFallbackPolling(active, refresh, 10_000), {
      initialProps: { active: true },
    });
    rerender({ active: false });
    vi.advanceTimersByTime(30_000);
    expect(refresh).not.toHaveBeenCalled();
  });
});
