import { describe, it, expect } from 'vitest';
import { QueryClient } from '@tanstack/react-query';
import { createStore } from 'zustand/vanilla';
import { clearQueryCacheOnSignOut } from './queryCacheSession';

function setup() {
  const client = new QueryClient();
  const store = createStore(() => ({ isAuthenticated: true, userId: 'user-a' as string | null }));
  clearQueryCacheOnSignOut(client, store);
  client.setQueryData(['projects'], ['A project of user a']);
  return { client, store };
}

describe('clearQueryCacheOnSignOut', () => {
  it('drops cached data when the user signs out', () => {
    const { client, store } = setup();
    store.setState({ isAuthenticated: false, userId: null });
    expect(client.getQueryData(['projects'])).toBeUndefined();
  });

  it('drops cached data when another user takes over the tab', () => {
    const { client, store } = setup();
    store.setState({ userId: 'user-b' });
    expect(client.getQueryData(['projects'])).toBeUndefined();
  });

  it('keeps the cache across a token refresh of the same user', () => {
    const { client, store } = setup();
    store.setState({ isAuthenticated: true, userId: 'user-a' });
    expect(client.getQueryData(['projects'])).toEqual(['A project of user a']);
  });
});
