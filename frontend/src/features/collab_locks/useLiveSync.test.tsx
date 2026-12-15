import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, renderHook } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import type { ReactNode } from 'react';

import { useAuthStore } from '@/stores/useAuthStore';
import { reconnectDelayMs } from './usePresenceWebSocket';
import { useLiveSync } from './useLiveSync';

class FakeSocket {
  static instances: FakeSocket[] = [];
  sent: string[] = [];
  onopen: (() => void) | null = null;
  onmessage: ((m: MessageEvent<string>) => void) | null = null;
  onerror: (() => void) | null = null;
  onclose: ((e: { code: number }) => void) | null = null;
  constructor(public url: string) {
    FakeSocket.instances.push(this);
  }
  send(d: string) {
    this.sent.push(d);
  }
  close() {}
  push(frame: object) {
    this.onmessage?.({ data: JSON.stringify(frame) } as MessageEvent<string>);
  }
}

let qc: QueryClient;
const wrapper = ({ children }: { children: ReactNode }) => (
  <QueryClientProvider client={qc}>{children}</QueryClientProvider>
);
const change = { event: 'entity_changed', entity: 'position', op: 'updated', id: 'p1', version: 3 };

beforeEach(() => {
  vi.useFakeTimers();
  FakeSocket.instances = [];
  vi.stubGlobal('WebSocket', FakeSocket);
  useAuthStore.setState({ accessToken: 'tok' });
  qc = new QueryClient();
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe('useLiveSync', () => {
  it('backs off exponentially up to 30s', () => {
    expect([0, 1, 2, 5, 9].map(reconnectDelayMs)).toEqual([1000, 2000, 4000, 30000, 30000]);
  });

  it('shows the roster and refreshes the cache on a remote change', () => {
    const spy = vi.spyOn(qc, 'invalidateQueries');
    const { result } = renderHook(
      () => useLiveSync({ entityType: 'boq', entityId: 'b1', queryKeys: () => [['boq', 'b1']] }),
      { wrapper },
    );
    const ws = FakeSocket.instances[0]!;
    act(() => ws.onopen?.());
    expect(JSON.parse(ws.sent[0]!)).toEqual({ type: 'auth', token: 'tok' });
    act(() => ws.push({ event: 'presence_snapshot', users: [{ user_id: 'u1', user_name: 'Ann' }] }));
    expect(result.current.users).toHaveLength(1);
    act(() => ws.push(change));
    act(() => void vi.advanceTimersByTime(200));
    expect(spy).toHaveBeenCalledWith({ queryKey: ['boq', 'b1'] });
  });

  it('holds a change back while the user has unsaved work, then applies it', () => {
    const spy = vi.spyOn(qc, 'invalidateQueries');
    let dirty = true;
    renderHook(
      () => useLiveSync({ entityType: 'boq', entityId: 'b1', queryKeys: () => [['boq', 'b1']], isDirty: () => dirty }),
      { wrapper },
    );
    const ws = FakeSocket.instances[0]!;
    act(() => ws.onopen?.());
    act(() => ws.push(change));
    act(() => void vi.advanceTimersByTime(2000));
    expect(spy).not.toHaveBeenCalled();
    dirty = false;
    act(() => void vi.advanceTimersByTime(1000));
    expect(spy).toHaveBeenCalledTimes(1);
  });

  it('skips a change whose version the cache already holds', () => {
    const spy = vi.spyOn(qc, 'invalidateQueries');
    renderHook(
      () => useLiveSync({ entityType: 'boq', entityId: 'b1', queryKeys: () => [['boq', 'b1']], knownVersion: () => 3 }),
      { wrapper },
    );
    const ws = FakeSocket.instances[0]!;
    act(() => ws.onopen?.());
    act(() => ws.push(change));
    act(() => void vi.advanceTimersByTime(500));
    expect(spy).not.toHaveBeenCalled();
  });

  it('reconnects after a drop, re-sends auth and resyncs; a policy close is final', () => {
    const onResync = vi.fn();
    renderHook(() => useLiveSync({ entityType: 'boq', entityId: 'b1', onResync }), { wrapper });
    const first = FakeSocket.instances[0]!;
    act(() => first.onopen?.());
    act(() => first.onclose?.({ code: 1006 }));
    act(() => void vi.advanceTimersByTime(1000));
    expect(FakeSocket.instances).toHaveLength(2);
    const second = FakeSocket.instances[1]!;
    act(() => second.onopen?.());
    expect(second.sent).toHaveLength(1);
    expect(onResync).toHaveBeenCalledTimes(1);
    act(() => second.onclose?.({ code: 1008 }));
    act(() => void vi.advanceTimersByTime(60000));
    expect(FakeSocket.instances).toHaveLength(2);
  });
});
