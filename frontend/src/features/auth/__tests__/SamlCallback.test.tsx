// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { SamlCallback } from '../SamlCallback';
import { useAuthStore } from '@/stores/useAuthStore';
import { formatGroupMap, parseGroupMap } from '@/features/settings/SamlPanel';

function renderAt(entry: string) {
  return render(
    <MemoryRouter initialEntries={[entry]}>
      <Routes>
        <Route path="/auth/saml/callback" element={<SamlCallback />} />
        <Route path="/" element={<div>HOME</div>} />
        <Route path="/projects" element={<div>PROJECTS</div>} />
      </Routes>
    </MemoryRouter>,
  );
}

afterEach(() => vi.restoreAllMocks());

describe('SamlCallback', () => {
  it('swaps the one-time code for tokens and follows a safe redirect', async () => {
    const setTokens = vi.fn();
    useAuthStore.setState({ setTokens } as never);
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response(JSON.stringify({ access_token: 'a', refresh_token: 'r', redirect_to: '/projects' }), { status: 200 }),
    );
    renderAt('/auth/saml/callback?code=abc');
    await screen.findByText('PROJECTS');
    expect(fetchMock).toHaveBeenCalledWith('/api/v1/saml/exchange/', expect.objectContaining({ method: 'POST', body: '{"code":"abc"}' }));
    expect(setTokens).toHaveBeenCalledWith('a', 'r', expect.anything());
  });

  it('never follows an off-site redirect', async () => {
    useAuthStore.setState({ setTokens: vi.fn() } as never);
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response(JSON.stringify({ access_token: 'a', refresh_token: 'r', redirect_to: '//evil.example/x' }), { status: 200 }),
    );
    renderAt('/auth/saml/callback?code=abc');
    await screen.findByText('HOME');
  });

  it('shows the server refusal without calling the exchange', async () => {
    const fetchMock = vi.spyOn(globalThis, 'fetch');
    renderAt('/auth/saml/callback?error=replay');
    await waitFor(() => expect(screen.getByTestId('saml-callback-error')).toBeInTheDocument());
    expect(fetchMock).not.toHaveBeenCalled();
  });
});

describe('SAML group map text', () => {
  it('round-trips and drops unknown roles', () => {
    const map = parseGroupMap('Estimators=editor\nLeads = Manager\nOdd=superuser\nnoequals\n=viewer');
    expect(map).toEqual({ Estimators: 'editor', Leads: 'manager' });
    expect(parseGroupMap(formatGroupMap(map))).toEqual(map);
  });
});
