import type { QueryClient } from '@tanstack/react-query';

interface SessionSnapshot {
  isAuthenticated: boolean;
  userId: string | null;
}

interface SessionStore {
  subscribe: (listener: (state: SessionSnapshot, prev: SessionSnapshot) => void) => () => void;
}

/**
 * Drop every cached query when the user signs out or another user takes over
 * the tab. Sign-out stays inside the SPA, so without this the next person to
 * sign in reads the previous user's projects until each query goes stale.
 */
export function clearQueryCacheOnSignOut(client: QueryClient, store: SessionStore): () => void {
  return store.subscribe((state, prev) => {
    const signedOut = prev.isAuthenticated && !state.isAuthenticated;
    const switched = prev.userId !== null && state.userId !== null && prev.userId !== state.userId;
    if (signedOut || switched) client.clear();
  });
}
