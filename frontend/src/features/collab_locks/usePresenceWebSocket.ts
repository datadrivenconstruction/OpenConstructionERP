// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * usePresenceWebSocket — live roster + lock-event stream for one entity.
 *
 * Connects to /api/v1/collaboration_locks/presence/?entity_type=...&entity_id=...
 * and sends the JWT as the first frame (`shared/lib/socketAuth`), never in
 * the URL, where every access log would write it down.
 *
 * The hook is purely *observational* — it does not acquire or
 * release locks.  Pair it with useEntityLock for the holder; use
 * this hook alone in list views that want to show "3 people viewing".
 */

import { useEffect, useRef, useState } from 'react';

import { useAuthStore } from '@/stores/useAuthStore';
import { authFrame, socketUrl } from '@/shared/lib/socketAuth';

export interface PresenceUser {
  user_id: string;
  user_name: string;
}

export type PresenceStatus =
  | 'idle'
  | 'connecting'
  | 'open'
  | 'closed'
  | 'error';

export interface PresenceEvent {
  event:
    | 'presence_snapshot'
    | 'presence_join'
    | 'presence_leave'
    | 'lock_acquired'
    | 'lock_heartbeat'
    | 'lock_released'
    | 'lock_expired'
    | 'entity_changed'
    | 'pong';
  users?: PresenceUser[];
  lock?: {
    id: string;
    entity_type: string;
    entity_id: string;
    user_id: string;
    user_name: string;
    expires_at: string;
    remaining_seconds: number;
  } | null;
  lock_id?: string;
  user_id?: string;
  user_name?: string;
  expires_at?: string;
  ts?: string;
  /** `entity_changed` frames (live sync, see useLiveSync). */
  entity?: 'position' | 'measurement' | 'link' | 'page_scales';
  op?: 'created' | 'updated' | 'deleted' | 'bulk';
  id?: string | null;
  ids?: string[] | null;
  position_id?: string | null;
  boq_id?: string | null;
  document_id?: string | null;
  version?: number | null;
}

export interface UsePresenceWebSocketOptions {
  /** Called for every frame the server sends, including `entity_changed`. */
  onFrame?: (frame: PresenceEvent) => void;
  /** Called after a dropped socket is open again: events in the gap were missed. */
  onReconnect?: () => void;
}

/** Delay before reconnect attempt `n` (0-based): 1s doubling to a 30s cap. */
export function reconnectDelayMs(attempt: number): number {
  return Math.min(30_000, 1_000 * 2 ** Math.max(0, attempt));
}

/** Closes that retrying cannot fix (policy refusal: no auth, no access). */
const FATAL_CLOSE_CODES = new Set([1008]);

export interface UsePresenceWebSocketResult {
  status: PresenceStatus;
  users: PresenceUser[];
  lastEvent: PresenceEvent | null;
}

/** Connect a live presence channel for the given entity. */
export function usePresenceWebSocket(
  entityType: string,
  entityId: string | null,
  enabled: boolean = true,
  options?: UsePresenceWebSocketOptions,
): UsePresenceWebSocketResult {
  const [status, setStatus] = useState<PresenceStatus>('idle');
  const [users, setUsers] = useState<PresenceUser[]>([]);
  const [lastEvent, setLastEvent] = useState<PresenceEvent | null>(null);
  const wsRef = useRef<WebSocket | null>(null);
  const optionsRef = useRef(options);
  optionsRef.current = options;

  useEffect(() => {
    if (!enabled || entityId === null) {
      setStatus('idle');
      setUsers([]);
      return;
    }
    const token = useAuthStore.getState().accessToken;
    if (!token) {
      setStatus('closed');
      return;
    }

    const url = socketUrl(
      `/api/v1/collaboration_locks/presence/` +
        `?entity_type=${encodeURIComponent(entityType)}` +
        `&entity_id=${encodeURIComponent(entityId)}`,
    );

    let closed = false;
    let attempt = 0;
    let everOpened = false;
    let timer: ReturnType<typeof setTimeout> | null = null;

    const connect = () => {
      if (closed) return;
      setStatus('connecting');
      let ws: WebSocket;
      try {
        ws = new WebSocket(url);
      } catch {
        setStatus('error');
        schedule();
        return;
      }
      wsRef.current = ws;

      ws.onopen = () => {
        if (closed) return;
        // Read the token again: a reconnect after a refresh must not replay a stale one.
        ws.send(authFrame(useAuthStore.getState().accessToken ?? token));
        attempt = 0;
        setStatus('open');
        if (everOpened) optionsRef.current?.onReconnect?.();
        everOpened = true;
      };

      ws.onmessage = (msg: MessageEvent<string>) => {
        let parsed: PresenceEvent;
        try {
          parsed = JSON.parse(msg.data) as PresenceEvent;
        } catch {
          return;
        }
        if (parsed.event !== 'entity_changed') setLastEvent(parsed);
        optionsRef.current?.onFrame?.(parsed);

        switch (parsed.event) {
          case 'presence_snapshot':
            setUsers(parsed.users ?? []);
            break;
          case 'presence_join':
            if (parsed.user_id && parsed.user_name) {
              const joiner: PresenceUser = {
                user_id: parsed.user_id,
                user_name: parsed.user_name,
              };
              setUsers((prev) =>
                prev.some((u) => u.user_id === joiner.user_id)
                  ? prev
                  : [...prev, joiner],
              );
            }
            break;
          case 'presence_leave':
            if (parsed.user_id) {
              setUsers((prev) => prev.filter((u) => u.user_id !== parsed.user_id));
            }
            break;
          default:
            // lock_* events — caller can react via lastEvent
            break;
        }
      };

      ws.onerror = () => {
        if (closed) return;
        setStatus('error');
      };

      ws.onclose = (ev: CloseEvent) => {
        if (closed) return;
        setStatus('closed');
        if (!FATAL_CLOSE_CODES.has(ev?.code)) schedule();
      };
    };

    const schedule = () => {
      if (closed || timer !== null) return;
      const delay = reconnectDelayMs(attempt++);
      timer = setTimeout(() => {
        timer = null;
        connect();
      }, delay);
    };

    connect();

    return () => {
      closed = true;
      if (timer !== null) clearTimeout(timer);
      try {
        wsRef.current?.close();
      } catch {
        // ignore
      }
      wsRef.current = null;
    };
  }, [enabled, entityType, entityId]);

  return { status, users, lastEvent };
}
