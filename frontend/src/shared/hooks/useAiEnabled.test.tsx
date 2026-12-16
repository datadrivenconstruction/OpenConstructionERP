import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';

import { useAiEnabled, resetAiEnabledCache } from './useAiEnabled';
import { AIDisclaimerBanner } from '@/shared/ui/AIDisclaimerBanner';

const api = vi.hoisted(() => ({ apiGet: vi.fn() }));
vi.mock('@/shared/lib/api', () => ({ apiGet: api.apiGet }));
vi.mock('@/stores/useAuthStore', () => ({
  useAuthStore: (sel: (s: { isAuthenticated: boolean; accessToken: string }) => unknown) =>
    sel({ isAuthenticated: true, accessToken: 't' }),
}));

function Probe() {
  return <span data-testid="state">{useAiEnabled() ? 'on' : 'off'}</span>;
}

describe('useAiEnabled', () => {
  beforeEach(() => {
    resetAiEnabledCache();
    api.apiGet.mockReset();
  });

  it('is on until the server says otherwise', async () => {
    api.apiGet.mockResolvedValue({ enabled: true });
    render(<Probe />);
    expect(screen.getByTestId('state')).toHaveTextContent('on');
    await waitFor(() => expect(api.apiGet).toHaveBeenCalledWith('/v1/ai/transparency/'));
    expect(screen.getByTestId('state')).toHaveTextContent('on');
  });

  it('turns off when the administrator switched AI off', async () => {
    api.apiGet.mockResolvedValue({ enabled: false });
    render(<Probe />);
    await waitFor(() => expect(screen.getByTestId('state')).toHaveTextContent('off'));
  });

  it('stays on when the lookup fails, so a fault never hides a feature', async () => {
    api.apiGet.mockRejectedValue(new Error('boom'));
    render(<Probe />);
    await waitFor(() => expect(api.apiGet).toHaveBeenCalled());
    expect(screen.getByTestId('state')).toHaveTextContent('on');
  });

  it('replaces the AI disclaimer with the switched-off note', async () => {
    api.apiGet.mockResolvedValue({ enabled: false });
    render(<AIDisclaimerBanner />);
    expect(await screen.findByTestId('ai-off-notice')).toHaveTextContent('switched off');
  });
});
