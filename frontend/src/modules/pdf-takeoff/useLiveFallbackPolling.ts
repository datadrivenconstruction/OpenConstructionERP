// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Polling fallback for the live channel: while the socket is not open, refetch
 * every `intervalMs`, but only while the tab is visible, and once at once when
 * the tab becomes visible again.
 */

import { useEffect, useRef } from 'react';

import type { PresenceStatus } from '@/features/collab_locks/usePresenceWebSocket';

export const LIVE_FALLBACK_POLL_MS = 10_000;

/** True when the live channel is down for a document that should be live. */
export function needsFallbackPolling(enabled: boolean, status: PresenceStatus): boolean {
  return enabled && status !== 'open' && status !== 'idle';
}

export function useLiveFallbackPolling(
  active: boolean,
  refresh: () => void,
  intervalMs: number = LIVE_FALLBACK_POLL_MS,
): void {
  const refreshRef = useRef(refresh);
  refreshRef.current = refresh;

  useEffect(() => {
    if (!active) return;
    const visible = () => typeof document === 'undefined' || document.visibilityState !== 'hidden';
    const timer = setInterval(() => {
      if (visible()) refreshRef.current();
    }, intervalMs);
    const onVisibility = () => {
      if (visible()) refreshRef.current();
    };
    document.addEventListener('visibilitychange', onVisibility);
    return () => {
      clearInterval(timer);
      document.removeEventListener('visibilitychange', onVisibility);
    };
  }, [active, intervalMs]);
}
