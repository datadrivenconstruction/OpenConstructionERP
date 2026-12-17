import { afterEach, describe, expect, it, vi } from 'vitest';
import { useAuthStore } from '@/stores/useAuthStore';
import { uploadPunchPhoto } from '../api';

describe('uploadPunchPhoto', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('sends the token the auth store holds', async () => {
    useAuthStore.setState({ accessToken: 'session-token' } as never);
    const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify({ id: 'p1' }), { status: 201 }));
    vi.stubGlobal('fetch', fetchMock);

    await uploadPunchPhoto('p1', new File(['x'], 'a.jpg', { type: 'image/jpeg' }));

    const init = fetchMock.mock.calls[0]![1] as RequestInit;
    expect(new Headers(init.headers).get('Authorization')).toBe('Bearer session-token');
    expect(init.body).toBeInstanceOf(FormData);
  });
});
