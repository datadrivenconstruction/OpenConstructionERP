import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { isChunkLoadError, isLeavingPage, recoverFromStaleChunk } from '../chunkRecovery';

describe('chunkRecovery', () => {
  const reload = vi.fn();
  const unregister = vi.fn().mockResolvedValue(true);
  const del = vi.fn().mockResolvedValue(true);

  beforeEach(() => {
    sessionStorage.clear();
    reload.mockClear();
    unregister.mockClear();
    del.mockClear();
    vi.stubGlobal('location', { ...window.location, reload });
    Object.defineProperty(navigator, 'serviceWorker', {
      configurable: true,
      value: { getRegistrations: () => Promise.resolve([{ unregister }]) },
    });
    vi.stubGlobal('caches', { keys: () => Promise.resolve(['precache']), delete: del });
  });
  afterEach(() => vi.unstubAllGlobals());

  it('recognises the stale chunk messages', () => {
    expect(isChunkLoadError('Failed to fetch dynamically imported module: /assets/ProgressPage-ab12.js')).toBe(true);
    expect(isChunkLoadError('Importing a module script failed.')).toBe(true);
    expect(isChunkLoadError('Loading chunk 12 failed')).toBe(true);
    expect(isChunkLoadError('Cannot read properties of undefined')).toBe(false);
  });

  it('drops worker and caches, then reloads once', async () => {
    expect(recoverFromStaleChunk(1_000_000)).toBe(true);
    await vi.waitFor(() => expect(reload).toHaveBeenCalledTimes(1));
    expect(unregister).toHaveBeenCalled();
    expect(del).toHaveBeenCalledWith('precache');
  });

  it('does not loop inside the guard window but allows a later one', () => {
    expect(recoverFromStaleChunk(1_000_000)).toBe(true);
    expect(recoverFromStaleChunk(1_005_000)).toBe(false);
    expect(recoverFromStaleChunk(1_011_000)).toBe(true);
  });

  describe('while the page is being left', () => {
    beforeEach(() => void vi.useFakeTimers());
    afterEach(() => {
      vi.clearAllTimers();
      window.dispatchEvent(new Event('pageshow'));
      vi.useRealTimers();
    });

    it.each(['beforeunload', 'pagehide'])('drops nothing and does not reload after %s', async (event) => {
      window.dispatchEvent(new Event(event));
      expect(isLeavingPage()).toBe(true);
      expect(recoverFromStaleChunk()).toBe(false);
      await vi.advanceTimersByTimeAsync(9_000);
      expect(unregister).not.toHaveBeenCalled();
      expect(del).not.toHaveBeenCalled();
      expect(reload).not.toHaveBeenCalled();
      expect(sessionStorage.length).toBe(0);
      await vi.advanceTimersByTimeAsync(2_000);
    });

    it('recovers once when the person stayed on the page', async () => {
      window.dispatchEvent(new Event('beforeunload'));
      recoverFromStaleChunk();
      recoverFromStaleChunk();
      await vi.advanceTimersByTimeAsync(30_000);
      expect(del).toHaveBeenCalledWith('precache');
      expect(reload).toHaveBeenCalledTimes(1);
    });

    it('works as usual again when the page comes back', () => {
      window.dispatchEvent(new Event('pagehide'));
      window.dispatchEvent(new Event('pageshow'));
      expect(isLeavingPage()).toBe(false);
      expect(recoverFromStaleChunk()).toBe(true);
    });
  });

  it('stays quiet when storage throws', () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('blocked');
    });
    expect(recoverFromStaleChunk()).toBe(false);
    vi.restoreAllMocks();
  });
});
