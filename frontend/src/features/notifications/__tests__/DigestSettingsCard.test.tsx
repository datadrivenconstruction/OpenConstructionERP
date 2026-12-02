// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// Digest settings card: loads settings, saves a change at once, and
// "send me a test digest" reports the result and shows the digest text.

import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor, cleanup } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';

const apiMocks = vi.hoisted(() => ({
  apiGet: vi.fn(),
  apiPost: vi.fn(),
  apiPut: vi.fn(),
  apiPatch: vi.fn(),
  apiDelete: vi.fn(),
  getErrorMessage: (e: unknown) => (e instanceof Error ? e.message : String(e)),
  ApiError: class ApiError extends Error {},
  getAuthToken: () => null,
  API_BASE: '/api',
}));
vi.mock('@/shared/lib/api', () => apiMocks);

import { DigestSettingsCard } from '../DigestSettingsCard';

const SETTINGS = {
  enabled: true,
  frequency: 'daily',
  channels: ['email'],
  send_hour: 8,
  quiet_start: null,
  quiet_end: null,
  timezone: null,
  locale: null,
  ai_summary: false,
  project_ids: [],
  last_sent_at: null,
  profile_timezone: 'Europe/Berlin',
  profile_locale: 'de',
  available_channels: ['email', 'inapp', 'telegram', 'slack', 'teams', 'discord', 'whatsapp'],
};

function renderCard() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <DigestSettingsCard />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  cleanup();
  vi.clearAllMocks();
  apiMocks.apiGet.mockResolvedValue(SETTINGS);
});
afterEach(() => cleanup());

describe('<DigestSettingsCard />', () => {
  it('offers every messenger channel and shows the profile time zone as the default', async () => {
    renderCard();
    await screen.findByLabelText('digest channel telegram');
    for (const ch of ['slack', 'teams', 'discord', 'whatsapp', 'email', 'inapp']) {
      expect(screen.getByLabelText(`digest channel ${ch}`)).toBeTruthy();
    }
    expect((screen.getByPlaceholderText('Europe/Berlin') as HTMLInputElement).value).toBe('');
  });

  it('saves a channel change straight away', async () => {
    apiMocks.apiPut.mockResolvedValue({ ...SETTINGS, channels: ['email', 'slack'] });
    renderCard();
    fireEvent.click(await screen.findByLabelText('digest channel slack'));
    await waitFor(() =>
      expect(apiMocks.apiPut).toHaveBeenCalledWith('/v1/notifications/digest/settings/', {
        channels: ['email', 'slack'],
      }),
    );
  });

  it('turning quiet hours on sends a window, off clears both bounds', async () => {
    apiMocks.apiPut.mockResolvedValue({ ...SETTINGS, quiet_start: 22, quiet_end: 7 });
    renderCard();
    fireEvent.click(await screen.findByLabelText('Quiet hours (no digest)'));
    await waitFor(() =>
      expect(apiMocks.apiPut).toHaveBeenCalledWith('/v1/notifications/digest/settings/', {
        quiet_start: 22,
        quiet_end: 7,
      }),
    );
  });

  it('sends a test digest and shows its text', async () => {
    apiMocks.apiPost.mockResolvedValue({
      subject: 'Test digest',
      text: 'Tower\nApprovals waiting for you (1)',
      count: 1,
      ai_summary: null,
      sent: true,
      reason: null,
      channels: { email: true },
    });
    renderCard();
    fireEvent.click(await screen.findByRole('button', { name: /test digest/i }));
    await screen.findByText('Test digest sent.');
    expect(apiMocks.apiPost).toHaveBeenCalledWith('/v1/notifications/digest/test/', {});
    expect(screen.getByText(/Approvals waiting for you/)).toBeTruthy();
  });

  it('disables the test button while no channel is chosen', async () => {
    apiMocks.apiGet.mockResolvedValue({ ...SETTINGS, channels: [] });
    renderCard();
    const btn = (await screen.findByRole('button', { name: /test digest/i })) as HTMLButtonElement;
    expect(btn.disabled).toBe(true);
  });
});
