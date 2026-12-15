// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * useLiveSync - one subscription per document or BOQ that delivers remote
 * changes (measurements, BOQ positions, links) and the presence roster.
 *
 * It rides the presence socket (`usePresenceWebSocket`), so it shares its auth,
 * project scoping and reconnect backoff. Remote changes are applied to the
 * query cache by invalidating the keys the caller names; a change is held back
 * while the caller reports local unsaved work (`isDirty`) and applied once the
 * work is done, so a remote edit never overwrites what the user is typing.
 */

import { useCallback, useContext, useEffect, useMemo, useRef } from 'react';
import { QueryClientContext, type QueryKey } from '@tanstack/react-query';

import {
  usePresenceWebSocket,
  type PresenceEvent,
  type PresenceStatus,
  type PresenceUser,
} from './usePresenceWebSocket';

export type LiveChange = Pick<
  PresenceEvent,
  'entity' | 'op' | 'id' | 'ids' | 'position_id' | 'boq_id' | 'document_id' | 'version'
>;

export interface UseLiveSyncOptions {
  entityType: 'boq' | 'document' | 'takeoff_document';
  entityId: string | null;
  enabled?: boolean;
  /** Query keys to refresh for a change. Omit to only receive `onChange`. */
  queryKeys?: (change: LiveChange) => QueryKey[];
  /** True while local unsaved work could be overwritten by a refetch. */
  isDirty?: () => boolean;
  /** Version the cache already holds for the changed row; an equal or newer one skips the refetch. */
  knownVersion?: (change: LiveChange) => number | undefined;
  /** Called when a change is applied (not held back). */
  onChange?: (change: LiveChange) => void;
  /** Called after reconnect: anything may have changed in the gap. */
  onResync?: () => void;
}

export interface UseLiveSyncResult {
  status: PresenceStatus;
  users: PresenceUser[];
}

/** How often held-back changes are retried while the user is still editing. */
export const LIVE_SYNC_RETRY_MS = 800;
/** Changes of one burst are coalesced into a single refetch. */
export const LIVE_SYNC_DEBOUNCE_MS = 150;

export function useLiveSync(opts: UseLiveSyncOptions): UseLiveSyncResult {
  // Context read, not useQueryClient(): hosts rendered without a provider (isolated tests) just skip the cache step.
  const qc = useContext(QueryClientContext);
  const optsRef = useRef(opts);
  optsRef.current = opts;
  const pending = useRef<LiveChange[]>([]);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);

  const drain = useCallback(() => {
    timer.current = null;
    const o = optsRef.current;
    if (pending.current.length === 0) return;
    if (o.isDirty?.()) {
      timer.current = setTimeout(drain, LIVE_SYNC_RETRY_MS);
      return;
    }
    const batch = pending.current;
    pending.current = [];
    const keys = new Map<string, QueryKey>();
    for (const change of batch) {
      for (const key of o.queryKeys?.(change) ?? []) keys.set(JSON.stringify(key), key);
      o.onChange?.(change);
    }
    for (const key of keys.values()) void qc?.invalidateQueries({ queryKey: key });
  }, [qc]);

  const schedule = useCallback(() => {
    if (timer.current === null) timer.current = setTimeout(drain, LIVE_SYNC_DEBOUNCE_MS);
  }, [drain]);

  const onFrame = useCallback(
    (frame: PresenceEvent) => {
      if (frame.event !== 'entity_changed' || !frame.entity || !frame.op) return;
      const change: LiveChange = {
        entity: frame.entity,
        op: frame.op,
        id: frame.id ?? null,
        ids: frame.ids ?? null,
        position_id: frame.position_id ?? null,
        boq_id: frame.boq_id ?? null,
        document_id: frame.document_id ?? null,
        version: frame.version ?? null,
      };
      const known = change.version != null ? optsRef.current.knownVersion?.(change) : undefined;
      if (known !== undefined && change.version != null && known >= change.version) return;
      pending.current.push(change);
      schedule();
    },
    [schedule],
  );

  const onReconnect = useCallback(() => {
    const o = optsRef.current;
    o.onResync?.();
    for (const key of o.queryKeys?.({ entity: 'position', op: 'bulk' }) ?? []) {
      void qc?.invalidateQueries({ queryKey: key });
    }
  }, [qc]);

  useEffect(
    () => () => {
      if (timer.current !== null) clearTimeout(timer.current);
    },
    [],
  );

  const callbacks = useMemo(() => ({ onFrame, onReconnect }), [onFrame, onReconnect]);
  const { status, users } = usePresenceWebSocket(
    opts.entityType,
    opts.entityId,
    opts.enabled ?? true,
    callbacks,
  );
  return { status, users };
}
