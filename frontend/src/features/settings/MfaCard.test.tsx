// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// Every factor change asks for the password, and for an existing factor when
// the account has one. The i18n mock returns the defaultValue.

import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

vi.mock('@/shared/lib/api', async () => {
  const actual = await vi.importActual<typeof import('@/shared/lib/api')>('@/shared/lib/api');
  return { ...actual, apiGet: vi.fn(), apiPost: vi.fn(), apiPut: vi.fn() };
});
vi.mock('@/features/auth/passkey', () => ({
  passkeysSupported: () => true,
  createPasskey: vi.fn(async () => ({ id: 'new' })),
  getPasskey: vi.fn(async () => ({ id: 'old' })),
}));

import * as api from '@/shared/lib/api';
import { createPasskey, getPasskey } from '@/features/auth/passkey';
import { MfaCard } from './MfaCard';

const apiGet = vi.mocked(api.apiGet);
const apiPost = vi.mocked(api.apiPost);
const ME = '/v1/users/me/mfa';

function show(factors: { totp_enabled: boolean; passkeys: number }) {
  apiGet.mockImplementation(async (path: string) => {
    if (path !== `${ME}/passkeys/`) return { ...factors, recovery_codes_left: 10, required: false, locked: false };
    const items = Array.from({ length: factors.passkeys }, (_, i) => ({
      id: `k${i}`,
      name: `Key ${i}`,
      created_at: '2026-12-01T00:00:00Z',
      last_used_at: null,
    }));
    return { items, total: items.length };
  });
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MfaCard />
    </QueryClientProvider>,
  );
}

const click = async (name: string) => userEvent.click(await screen.findByRole('button', { name }));
const form = () => within(screen.getByTestId('step-up'));

describe('MfaCard', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    apiPost.mockImplementation(async (path: string) =>
      path.endsWith('options/') ? { options: {}, state: `state:${path}` } : { recovery_codes: [], secret: 'S', otpauth_uri: 'otpauth://x' },
    );
  });

  it('adds the first passkey with the password alone, creating it on a click of its own', async () => {
    show({ totp_enabled: false, passkeys: 0 });
    await click('Add a passkey');
    expect(form().queryByLabelText('Code')).toBeNull();
    await userEvent.type(form().getByLabelText('Current password'), 'pw');
    await click('Continue');
    expect(apiPost).toHaveBeenCalledWith(`${ME}/passkeys/options/`, { password: 'pw' });
    expect(createPasskey).not.toHaveBeenCalled();
    await click('Create the passkey');
    await waitFor(() =>
      expect(apiPost).toHaveBeenCalledWith(`${ME}/passkeys/`, {
        state: `state:${ME}/passkeys/options/`,
        credential: { id: 'new' },
        name: '',
      }),
    );
  });

  it('asks for a code before another factor is added', async () => {
    show({ totp_enabled: true, passkeys: 0 });
    await click('Add a passkey');
    await userEvent.type(form().getByLabelText('Current password'), 'pw');
    expect(form().getByRole('button', { name: 'Continue' })).toBeDisabled();
    await userEvent.type(form().getByLabelText('Code'), 'abcde-fghjk');
    await click('Continue');
    expect(apiPost).toHaveBeenCalledWith(`${ME}/passkeys/options/`, { password: 'pw', code: 'abcde-fghjk' });
  });

  it('removes a passkey after confirming with a passkey', async () => {
    show({ totp_enabled: false, passkeys: 1 });
    await click('Remove');
    await userEvent.type(form().getByLabelText('Current password'), 'pw');
    expect(form().getByRole('button', { name: 'Remove' })).toBeDisabled();
    await click('Use a passkey');
    expect(getPasskey).toHaveBeenCalledTimes(1);
    await waitFor(() =>
      expect(apiPost).toHaveBeenCalledWith(`${ME}/passkeys/k0/delete/`, {
        password: 'pw',
        passkey: { state: `state:${ME}/step-up/options/`, credential: { id: 'old' } },
      }),
    );
  });

  it('renews recovery codes of a passkey-only account with the passkey, not a code', async () => {
    show({ totp_enabled: false, passkeys: 1 });
    await click('New recovery codes');
    expect(form().queryByLabelText('Code')).toBeNull();
    await userEvent.type(form().getByLabelText('Current password'), 'pw');
    await click('Use a passkey');
    await waitFor(() => expect(apiPost).toHaveBeenCalledWith(`${ME}/recovery-codes/`, expect.objectContaining({ password: 'pw' })));
  });
});
