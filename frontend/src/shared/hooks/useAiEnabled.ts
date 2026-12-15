// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * useAiEnabled - one shared read of the server's global AI switch
 * (GET /v1/ai/transparency/). Returns true while unknown or on any error, so a
 * failed lookup never hides a feature; only an explicit "off" does.
 * Deliberately independent of React Query so it works in any tree.
 */
import { useEffect, useState } from 'react';
import { apiGet } from '@/shared/lib/api';
import { useAuthStore } from '@/stores/useAuthStore';

let cached: boolean | null = null;
let inflight: Promise<boolean> | null = null;

function load(): Promise<boolean> {
  inflight ??= apiGet<{ enabled?: boolean }>('/v1/ai/transparency/')
    .then((r) => {
      cached = r?.enabled !== false;
      return cached;
    })
    .catch(() => true)
    .finally(() => {
      inflight = null;
    });
  return inflight;
}

/** Test hook: forget the cached answer. */
export function resetAiEnabledCache(): void {
  cached = null;
  inflight = null;
}

export function useAiEnabled(): boolean {
  const signedIn = useAuthStore((s) => s.isAuthenticated || !!s.accessToken);
  const [enabled, setEnabled] = useState<boolean>(cached ?? true);
  useEffect(() => {
    if (!signedIn) return;
    let live = true;
    void load().then((v) => {
      if (live) setEnabled(v);
    });
    return () => {
      live = false;
    };
  }, [signedIn]);
  return enabled;
}
