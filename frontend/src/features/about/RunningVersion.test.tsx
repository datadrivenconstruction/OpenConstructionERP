// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

const api = vi.hoisted(() => ({ apiGet: vi.fn() }));
vi.mock('@/shared/lib/api', async () => {
  const actual = await vi.importActual<typeof import('@/shared/lib/api')>('@/shared/lib/api');
  return { ...actual, ...api };
});
vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, opts?: Record<string, string>) =>
      (opts?.defaultValue ?? key).replace(/\{\{(\w+)\}\}/g, (_m, n: string) => opts?.[n] ?? ''),
    i18n: { language: 'en' },
  }),
  initReactI18next: { type: '3rdParty', init: () => {} },
}));

import { RunningVersion } from './RunningVersion';

function mount() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <RunningVersion />
    </QueryClientProvider>,
  );
}

describe('RunningVersion', () => {
  beforeEach(() => {
    api.apiGet.mockReset();
  });

  it('names both versions when the server is older than the install', async () => {
    api.apiGet.mockResolvedValue({
      running_version: '20.6.2',
      installed_version: '20.7.0',
      restart_required: true,
    });
    mount();
    const note = await screen.findByTestId('restart-required');
    expect(note.textContent).toContain('v20.6.2');
    expect(note.textContent).toContain('v20.7.0');
  });

  it('adds nothing when the versions match', async () => {
    api.apiGet.mockResolvedValue({
      running_version: '20.7.0',
      installed_version: '20.7.0',
      restart_required: false,
    });
    mount();
    await waitFor(() => expect(api.apiGet).toHaveBeenCalled());
    expect(screen.queryByTestId('restart-required')).toBeNull();
  });
});
