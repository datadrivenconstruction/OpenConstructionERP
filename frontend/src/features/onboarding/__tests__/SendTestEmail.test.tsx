import { describe, it, expect, vi, afterEach } from 'vitest';
import { render, screen, cleanup, fireEvent, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

const post = vi.hoisted(() => vi.fn());
const toast = vi.hoisted(() => vi.fn());

vi.mock('@/shared/lib/api', async () => {
  const actual = await vi.importActual<typeof import('@/shared/lib/api')>('@/shared/lib/api');
  return { ...actual, apiPost: (url: string, body: unknown) => post(url, body) };
});
vi.mock('@/stores/useToastStore', () => ({
  useToastStore: (sel: (s: { addToast: typeof toast }) => unknown) => sel({ addToast: toast }),
}));

import { SendTestEmail } from '../SendTestEmail';

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

function mount() {
  const client = new QueryClient({ defaultOptions: { mutations: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <SendTestEmail />
    </QueryClientProvider>,
  );
}

describe('first-run test e-mail', () => {
  it('posts to the send-test endpoint and shows the transport reason on failure', async () => {
    post.mockResolvedValue({ success: false, message: 'SMTP host unreachable' });
    mount();
    fireEvent.click(screen.getByRole('button'));
    await waitFor(() => expect(post).toHaveBeenCalledWith('/v1/integrations/email/send-test/', {}));
    await waitFor(() =>
      expect(toast).toHaveBeenCalledWith(
        expect.objectContaining({ type: 'error', message: 'SMTP host unreachable' }),
      ),
    );
  });
});
