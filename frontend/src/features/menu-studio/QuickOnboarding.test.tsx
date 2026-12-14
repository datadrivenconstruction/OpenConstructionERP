// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// Quick setup main screen, its empty and error states, the entry gate and the
// admin banner. The server is mocked at the api boundary; the real wizard
// helpers that install a pack are replaced so no install starts.

import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, cleanup, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, Route, Routes } from 'react-router-dom';

const api = vi.hoisted(() => ({ apiGet: vi.fn(), apiPost: vi.fn(), apiPut: vi.fn(), apiPatch: vi.fn(), apiDelete: vi.fn() }));
vi.mock('@/shared/lib/api', async () => {
  const actual = await vi.importActual<typeof import('@/shared/lib/api')>('@/shared/lib/api');
  return { ...actual, ...api };
});
vi.mock('@/app/i18n', async () => {
  const actual = await vi.importActual<typeof import('@/app/i18n')>('@/app/i18n');
  return { ...actual, changeLanguage: vi.fn(() => Promise.resolve()) };
});
vi.mock('@/features/onboarding/OnboardingWizard', async () => {
  const actual = await vi.importActual<typeof import('@/features/onboarding/OnboardingWizard')>(
    '@/features/onboarding/OnboardingWizard',
  );
  return {
    ...actual,
    OnboardingWizard: () => <div data-testid="advanced-wizard" />,
    markOnboardingCompleted: vi.fn(() => Promise.resolve(null)),
    startBackgroundReadyPackInstall: vi.fn(),
  };
});

import { useAuthStore } from '@/stores/useAuthStore';
import { AdminMenuBanner } from './AdminMenuBanner';
import { OnboardingEntry } from './OnboardingEntry';
import { ONBOARDING_MODE_KEY, QuickOnboarding, loadQuickDraft } from './QuickOnboarding';
import { draftFromRoutes } from './menuDraft';

const PRESETS = [
  {
    key: 'general_contractor',
    label: 'General Contractor',
    description: 'd',
    icon: 'Building2',
    tags: [],
    enabled_modules: ['boq', 'costs'],
    module_count: 2,
  },
];

function wire(over: Record<string, unknown> = {}) {
  const routes: Record<string, unknown> = {
    '/v1/users/onboarding-presets/': PRESETS,
    '/v1/partner-pack/installed': { installed: [] },
    '/v1/menu-studio/company/': {
      version: null,
      published_at: null,
      payload: null,
      effective: null,
      personal: { density: null, role: null, seen_version: null },
      can_publish: true,
    },
    '/v1/menu-studio/pack/': { slug: null, country: null, menu_recommendations: [], menu_templates: [], menu_labels: {} },
    '/v1/users/me/onboarding/': { completed: false },
    ...over,
  };
  api.apiGet.mockImplementation((url: string) => {
    const key = Object.keys(routes).find((k) => url.startsWith(k) || url.includes(k));
    if (key === undefined) return Promise.resolve({ installed: [] });
    const v = routes[key];
    return v instanceof Error ? Promise.reject(v) : Promise.resolve(v);
  });
}

function mount(ui: React.ReactElement, path = '/onboarding') {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path="/onboarding" element={ui} />
          <Route path="*" element={<div data-testid="elsewhere" />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  localStorage.clear();
  api.apiGet.mockReset();
  api.apiPost.mockReset();
  useAuthStore.setState({ isAuthenticated: true, userRole: 'admin', userEmail: 'a@b.c' } as never);
  wire();
});
afterEach(cleanup);

describe('Quick setup', () => {
  it('opens on the choice between Quick and Advanced and moves on with one click', async () => {
    mount(<QuickOnboarding onAdvanced={() => {}} />);
    expect(await screen.findByRole('radiogroup')).toBeTruthy();
    expect(screen.getByTestId('quick-onboarding')).toBeTruthy();
    fireEvent.click(screen.getByTestId('quick-next'));
    await waitFor(() => expect(loadQuickDraft().step).toBe(1));
  });

  it('hands the answers to the Advanced wizard when the person switches', async () => {
    const onAdvanced = vi.fn();
    mount(<QuickOnboarding onAdvanced={onAdvanced} />);
    fireEvent.click(await screen.findByTestId('quick-to-advanced'));
    expect(onAdvanced).toHaveBeenCalledTimes(1);
    expect(localStorage.getItem(ONBOARDING_MODE_KEY)).toBe('advanced');
  });

  it('shows a retryable error and keeps the draft when saving fails', async () => {
    localStorage.setItem(
      'oe_quick_onboarding_v1',
      JSON.stringify({ step: 5, country: 'de', presets: ['general_contractor'], menu: draftFromRoutes(['/', '/projects', '/boq']) }),
    );
    api.apiPost.mockRejectedValue(new Error('server down'));
    mount(<QuickOnboarding onAdvanced={() => {}} />);
    fireEvent.click(await screen.findByTestId('quick-apply'));
    const alert = await screen.findByRole('alert');
    expect(alert.textContent).toContain('server down');
    expect(loadQuickDraft().step).toBe(5);
    expect(screen.getByTestId('quick-apply')).toBeTruthy();
  });

  it('publishes the menu for an admin and finishes onboarding on apply', async () => {
    localStorage.setItem(
      'oe_quick_onboarding_v1',
      JSON.stringify({ step: 5, country: 'de', presets: ['general_contractor'], menu: draftFromRoutes(['/', '/projects', '/boq']) }),
    );
    api.apiPost.mockImplementation((url: string) =>
      Promise.resolve(url.includes('onboarding') ? { completed: true } : { version: { version: 1 }, findings: [], diff: {} }),
    );
    mount(<QuickOnboarding onAdvanced={() => {}} />);
    fireEvent.click(await screen.findByTestId('quick-apply'));
    fireEvent.click(await screen.findByTestId('quick-open-app'));
    await waitFor(() => expect(screen.getByTestId('elsewhere')).toBeTruthy());
    const urls = api.apiPost.mock.calls.map((c) => c[0] as string);
    expect(urls.some((u) => u.includes('menu-studio/company/versions'))).toBe(true);
    expect(urls.some((u) => u.includes('me/onboarding'))).toBe(true);
    expect(loadQuickDraft().step).toBe(0);
  });

  it('does not publish for a person who may not, but still completes onboarding', async () => {
    useAuthStore.setState({ userRole: 'viewer' } as never);
    wire({
      '/v1/menu-studio/company/': {
        version: 3,
        published_at: null,
        payload: null,
        effective: null,
        personal: { density: null, role: null, seen_version: null },
        can_publish: false,
      },
    });
    localStorage.setItem(
      'oe_quick_onboarding_v1',
      JSON.stringify({ step: 5, country: 'de', presets: [], menu: draftFromRoutes(['/', '/projects']) }),
    );
    api.apiPost.mockResolvedValue({ completed: true });
    mount(<QuickOnboarding onAdvanced={() => {}} />);
    fireEvent.click(await screen.findByTestId('quick-apply'));
    expect(await screen.findByTestId('quick-summary')).toBeTruthy();
    expect(api.apiPost.mock.calls.some((c) => String(c[0]).includes('versions'))).toBe(false);
  });

  it('shows the summary screen with the menu size and no cost base when no pack is chosen', async () => {
    localStorage.setItem(
      'oe_quick_onboarding_v1',
      JSON.stringify({ step: 5, country: 'de', presets: [], menu: draftFromRoutes(['/', '/projects', '/boq']) }),
    );
    api.apiPost.mockResolvedValue({ completed: true });
    mount(<QuickOnboarding onAdvanced={() => {}} />);
    fireEvent.click(await screen.findByTestId('quick-apply'));
    expect((await screen.findByTestId('quick-summary-menu')).textContent).toContain('3');
    expect(screen.getByTestId('quick-summary-costs')).toBeTruthy();
    expect(screen.getByTestId('setup-summary')).toBeTruthy();
  });

  it('offers the chosen pack\'s cost regions, all on, and lets one be switched off', async () => {
    wire({
      '/v1/partner-pack/installed': {
        installed: [
          { slug: 'germany-de', type: 'country', partner_name: 'DE', cwicr_regions: ['DE_BERLIN', 'UK_GBP'], metadata: { country: 'DE' } },
        ],
      },
    });
    localStorage.setItem(
      'oe_quick_onboarding_v1',
      JSON.stringify({ step: 4, country: 'de', packSlug: 'germany-de', presets: ['general_contractor'] }),
    );
    mount(<QuickOnboarding onAdvanced={() => {}} />);
    const first = await screen.findByTestId('quick-cost-DE_BERLIN');
    expect(first.getAttribute('aria-checked')).toBe('true');
    fireEvent.click(screen.getByTestId('quick-cost-UK_GBP'));
    await waitFor(() => expect(loadQuickDraft().costRegions).toEqual(['DE_BERLIN']));
  });

  it('says plainly that nothing loads when no pack is chosen', async () => {
    localStorage.setItem('oe_quick_onboarding_v1', JSON.stringify({ step: 4, country: 'de', presets: [] }));
    mount(<QuickOnboarding onAdvanced={() => {}} />);
    expect(await screen.findByTestId('quick-costs-none')).toBeTruthy();
  });

  it('survives an empty profile list and a failing pack list', async () => {
    wire({ '/v1/users/onboarding-presets/': [], '/v1/partner-pack/installed': new Error('offline') });
    localStorage.setItem('oe_quick_onboarding_v1', JSON.stringify({ step: 2, country: 'de', presets: [] }));
    mount(<QuickOnboarding onAdvanced={() => {}} />);
    await screen.findByTestId('quick-onboarding');
    expect((screen.getByTestId('quick-next') as HTMLButtonElement).disabled).toBe(true);
  });

  it('reads a corrupt stored draft as an empty one', () => {
    localStorage.setItem('oe_quick_onboarding_v1', '{not json');
    expect(loadQuickDraft().step).toBe(0);
    localStorage.setItem('oe_quick_onboarding_v1', JSON.stringify({ step: 99 }));
    expect(loadQuickDraft().step).toBe(5);
    localStorage.setItem('oe_quick_onboarding_v1', JSON.stringify({ step: -3 }));
    expect(loadQuickDraft().step).toBe(0);
  });
});

describe('onboarding entry', () => {
  it('leaves for the app when the company is already set up', async () => {
    wire({ '/v1/users/me/onboarding/': { completed: true } });
    mount(<OnboardingEntry />);
    await waitFor(() => expect(screen.getByTestId('elsewhere')).toBeTruthy());
  });

  it('shows Quick setup first for a new company and the Advanced wizard when chosen', async () => {
    mount(<OnboardingEntry />);
    expect(await screen.findByTestId('quick-onboarding')).toBeTruthy();
    fireEvent.click(screen.getByTestId('quick-to-advanced'));
    expect(await screen.findByTestId('advanced-wizard')).toBeTruthy();
    expect(screen.getByTestId('onboarding-switch-quick')).toBeTruthy();
  });
});

describe('admin banner', () => {
  it('is shown to an admin while the company has no menu and stays away once dismissed', async () => {
    mount(<AdminMenuBanner />);
    const status = await screen.findByRole('status');
    expect(status).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: /dismiss/i }));
    expect(screen.queryByRole('status')).toBeNull();
    cleanup();
    mount(<AdminMenuBanner />);
    await waitFor(() => expect(api.apiGet).toHaveBeenCalled());
    expect(screen.queryByRole('status')).toBeNull();
  });

  it('is hidden from a person who cannot publish and once a menu exists', async () => {
    wire({
      '/v1/menu-studio/company/': {
        version: null,
        payload: null,
        effective: null,
        personal: { density: null, role: null, seen_version: null },
        can_publish: false,
      },
    });
    mount(<AdminMenuBanner />);
    await waitFor(() => expect(api.apiGet).toHaveBeenCalled());
    expect(screen.queryByRole('status')).toBeNull();
  });
});
