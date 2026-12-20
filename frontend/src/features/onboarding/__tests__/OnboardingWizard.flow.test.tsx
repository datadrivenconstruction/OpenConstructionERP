// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// The whole wizard, from the first screen to the app, the way a new user walks
// it. Each step has tests of its own; these hold the joins between them, which
// is where the wizard has broken before: what Back returns to, what a skip
// leaves behind, and above all what Finish tells the server and where it lands.
//
// The server is a small fake behind the api module: the onboarding record the
// POST writes is what the GETs read back, so a test can follow a choice from
// the card that made it to the request that saved it and the route the user
// ends on. Anything else the steps ask the server for fails the way an
// unreachable endpoint fails, which every step already has to survive.
//
// The sidebar a finished user lands on is covered in
// StepFinish.workspace.test.tsx; it is not mounted again here.

import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, within, fireEvent, cleanup, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';

const api = vi.hoisted(() => ({
  apiGet: vi.fn(),
  apiPost: vi.fn(),
  apiPatch: vi.fn(),
  apiDelete: vi.fn(),
}));

vi.mock('@/shared/lib/api', async () => {
  const actual = await vi.importActual<typeof import('@/shared/lib/api')>('@/shared/lib/api');
  return { ...actual, ...api };
});

// The welcome step switches the UI language as it mounts and the English
// escape hatch switches it again. The switch is asserted, not performed.
const changeLanguage = vi.hoisted(() => vi.fn(() => Promise.resolve()));
vi.mock('@/app/i18n', async () => {
  const actual = await vi.importActual<typeof import('@/app/i18n')>('@/app/i18n');
  return { ...actual, changeLanguage };
});

// The data step asks for the semantic model status and the cost-base
// catalogue. Neither is under test; both are stubbed off the wire.
const { embeddingModelStatus, installEmbeddingModel } = vi.hoisted(() => ({
  embeddingModelStatus: vi.fn(),
  installEmbeddingModel: vi.fn(),
}));
vi.mock('@/features/ai-estimator/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/features/ai-estimator/api')>();
  return {
    ...actual,
    aiEstimatorApi: { ...actual.aiEstimatorApi, embeddingModelStatus, installEmbeddingModel },
  };
});
vi.mock('@/features/costs/baseCatalog', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/features/costs/baseCatalog')>();
  return { ...actual, useBaseCatalog: () => ({ data: undefined }) };
});

import { OnboardingWizard, packDbStateFor } from '../OnboardingWizard';
import { ALL_MODULES, CORE_MODULE_KEYS } from '../modules';
import { meOnboardingQueryKey } from '@/app/layout/meOnboardingQuery';
import { useAuthStore } from '@/stores/useAuthStore';
import { useViewModeStore } from '@/stores/useViewModeStore';
import { useToastStore } from '@/stores/useToastStore';

interface Preset {
  key: string;
  label: string;
  description: string;
  icon: string;
  tags: string[];
  enabled_modules: string[];
  module_count: number;
}

function preset(key: string, label: string, enabled: string[]): Preset {
  return {
    key,
    label,
    description: `${label} description.`,
    icon: 'Building2',
    tags: [],
    enabled_modules: enabled,
    module_count: enabled.length,
  };
}

// The general contractor's real module set, core keys it re-lists included,
// so the counts below meet the same double listing the live catalogue has.
const GC_MODULES = [
  'boq', 'costs', 'assemblies', 'catalog', 'validation', 'takeoff', 'dwg_takeoff', 'schedule',
  'tasks', 'costmodel', 'finance', 'funding', 'procurement', 'changeorders', 'contracts',
  'variations', 'equipment', 'resources', 'daily_diary', 'subcontractors', 'payroll',
  'field_diary', 'meetings', 'rfi', 'submittals', 'transmittals', 'documents', 'cde', 'markups',
  'inspections', 'ncr', 'safety', 'punchlist', 'risk', 'qms', 'moc', 'fieldreports', 'reporting',
  'project_controls', 'bi_dashboards', 'bim_hub', 'cad',
];

const PRESETS: Preset[] = [
  preset('general_contractor', 'General Contractor', GC_MODULES),
  preset('subcontractor', 'Subcontractor / Trade Contractor', ['boq', 'costs', 'catalog', 'payroll']),
  preset('scheduler_planner', 'Planner / Scheduler', ['schedule', 'schedule_advanced', 'eac']),
  preset('full_enterprise', 'Full Enterprise', ['boq']),
];

const USER_ID = 'user-1';
const NON_CORE = ALL_MODULES.filter((m) => !m.core).map((m) => m.key);

/** The count every screen should print for a set of picked modules. */
const activeCount = (keys: string[]) => new Set([...keys, ...CORE_MODULE_KEYS]).size;

function Location() {
  return <span data-testid="location">{useLocation().pathname}</span>;
}

function renderWizard() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/onboarding']}>
        <Routes>
          <Route path="/onboarding" element={<OnboardingWizard />} />
          <Route path="*" element={<Location />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return client;
}

const heading = (name: string) => screen.findByRole('heading', { name });
const click = (name: string | RegExp) => fireEvent.click(screen.getByRole('button', { name }));
const stepLabel = () => screen.getByText(/^Step \d of 7$/).textContent;

/** The module step's switch for one module, found through the search box and
 *  then by the switch's own name. Found by visible text instead, the finance
 *  module collided with the finance group header, which the search also opens
 *  and which the test locale names the same. */
function moduleSwitch(key: string): HTMLElement {
  const search = screen.getByRole('searchbox', { name: 'Search modules' });
  fireEvent.change(search, { target: { value: key } });
  return screen.getByRole('switch', { name: key });
}

/** Welcome -> start choice -> the profile step, catalogue loaded. */
async function toProfileStep() {
  await heading('Welcome to OpenConstructionERP');
  click(/Get started/);
  await heading('How would you like to start?');
  click(/Choose your profile/);
  await heading('What does your company do?');
  await screen.findByTestId('profile-card-general_contractor');
}

/** Module step -> look step -> data step -> summary, taking both skips. */
async function fromModulesToSummary() {
  click('Continue');
  await heading('How your platform will look');
  click('Skip');
  await heading('Data setup');
  click('Continue');
  await heading("You're all set");
}

async function startWorking() {
  click(/Start working/);
  await waitFor(() => expect(screen.getByTestId('location').textContent).toBe('/'));
}

const posts = (path: string) => api.apiPost.mock.calls.filter(([p]) => p === path);
const onboardingPost = () => {
  const calls = posts('/v1/users/me/onboarding/');
  expect(calls).toHaveLength(1);
  return calls[0]![1] as { company_type: string | null; enabled_modules: string[] } & Record<string, unknown>;
};

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
  api.apiGet.mockReset();
  api.apiPost.mockReset();
  changeLanguage.mockClear();
  embeddingModelStatus.mockReset();
  embeddingModelStatus.mockRejectedValue(new Error('not in this test'));
  installEmbeddingModel.mockReset();
  installEmbeddingModel.mockResolvedValue({});

  let record: Record<string, unknown> = { completed: false, company_type: null };
  let prefs: Record<string, boolean> = {};
  api.apiGet.mockImplementation((path: string) => {
    if (path === '/v1/users/onboarding-presets/') return Promise.resolve(PRESETS);
    if (path === '/v1/users/me/onboarding/') return Promise.resolve(record);
    if (path === '/v1/users/me/module-preferences/') return Promise.resolve({ modules: prefs });
    return Promise.reject(new Error(`no fake for GET ${path}`));
  });
  api.apiPost.mockImplementation((path: string, body: Record<string, unknown> | undefined) => {
    if (path === '/v1/users/me/onboarding/') {
      record = {
        completed: body!.completed,
        company_type: body!.company_type,
        company_size: null,
        enabled_modules: body!.enabled_modules,
      };
      prefs = Object.fromEntries((body!.enabled_modules as string[]).map((k) => [k, true]));
      return Promise.resolve(record);
    }
    if (path === '/v1/users/me/onboarding/complete/') {
      record = { ...record, completed: true };
      return Promise.resolve(record);
    }
    return Promise.resolve({});
  });

  useAuthStore.setState({ isAuthenticated: true, userRole: 'editor', userId: USER_ID });
  useViewModeStore.getState().setMode('advanced');
});

afterEach(() => cleanup());

/** The Finish summary's profile row: the saved profile and its module count. */
const summaryProfile = () =>
  screen.getByTestId('setup-summary-profile').querySelector('.truncate')?.textContent ?? '';

describe('the onboarding wizard, first screen to the app', () => {
  it('walks every step as a general contractor and saves exactly what was picked', async () => {
    const client = renderWizard();

    await heading('Welcome to OpenConstructionERP');
    expect(stepLabel()).toBe('Step 1 of 7');
    click(/Get started/);
    await heading('How would you like to start?');
    expect(stepLabel()).toBe('Step 2 of 7');
    click(/Choose your profile/);
    await heading('What does your company do?');
    expect(stepLabel()).toBe('Step 3 of 7');

    const card = await screen.findByTestId('profile-card-general_contractor');
    // One count for the profile everywhere it is printed: the card, the module
    // step and the summary. The preset re-lists three core modules, which
    // used to be counted twice on the last two.
    const expected = activeCount(GC_MODULES);
    expect(within(card).getByText(`${expected} modules`)).toBeTruthy();
    fireEvent.click(card);
    click('Continue');

    await heading('Review your modules');
    expect(stepLabel()).toBe('Step 4 of 7');
    expect(screen.getByText(new RegExp(`^${expected} / ${ALL_MODULES.length}`))).toBeTruthy();
    expect(moduleSwitch('contracts').getAttribute('aria-checked')).toBe('true');
    expect(moduleSwitch('crm').getAttribute('aria-checked')).toBe('false');

    click('Continue');
    await heading('How your platform will look');
    expect(stepLabel()).toBe('Step 5 of 7');
    click('Skip');
    await heading('Data setup');
    expect(stepLabel()).toBe('Step 6 of 7');
    click('Continue');

    await heading("You're all set");
    expect(stepLabel()).toBe('Step 7 of 7');
    expect(summaryProfile()).toBe(`General Contractor · ${expected} modules`);
    // Nothing is saved before the last click.
    expect(posts('/v1/users/me/onboarding/')).toHaveLength(0);

    await startWorking();

    const body = onboardingPost();
    expect(body.company_type).toBe('general_contractor');
    expect([...body.enabled_modules].sort()).toEqual([...GC_MODULES].sort());
    expect(body.completed).toBe(true);
    // No team size is asked for, so none is sent, and the stored one stays.
    expect('company_size' in body).toBe(false);
    expect('interface_mode' in body).toBe(false);

    // What the app is left with: the menu reads its profile from this cache
    // entry and its switches from the module-preferences read-back, the
    // dashboard reads `completed` from the same entry, and the Modules page
    // opens on the stored profile.
    expect(client.getQueryData(meOnboardingQueryKey(USER_ID))).toMatchObject({
      completed: true,
      company_type: 'general_contractor',
    });
    expect(api.apiGet.mock.calls.some(([p]) => p === '/v1/users/me/module-preferences/')).toBe(true);
    expect(localStorage.getItem('oe_company_type')).toBe('general_contractor');
    expect(localStorage.getItem('oe_onboarding_completed')).toBe('true');
    expect(posts('/v1/users/me/onboarding/complete/')).toHaveLength(1);
    // The user picked Advanced before running the wizard, and Start Working
    // no longer forces Simple over that choice.
    expect(useViewModeStore.getState().mode).toBe('advanced');
  }, 30_000);

  it('moves keyboard focus to the new step heading on every step change, not on first paint', async () => {
    renderWizard();
    const welcome = await heading('Welcome to OpenConstructionERP');
    expect(document.activeElement).not.toBe(welcome);
    click(/Get started/);
    const start = await heading('How would you like to start?');
    await waitFor(() => expect(document.activeElement).toBe(start));
    click('Back');
    const again = await heading('Welcome to OpenConstructionERP');
    await waitFor(() => expect(document.activeElement).toBe(again));
  });

  it('goes back one step at a time from the summary to the welcome screen, keeping the pick', async () => {
    renderWizard();
    await toProfileStep();
    fireEvent.click(screen.getByTestId('profile-card-subcontractor'));
    click('Continue');
    await heading('Review your modules');
    await fromModulesToSummary();

    click('Back');
    await heading('Data setup');
    click('Back');
    await heading('How your platform will look');
    click('Back');
    await heading('Review your modules');
    expect(moduleSwitch('payroll').getAttribute('aria-checked')).toBe('true');
    click('Back');
    await heading('What does your company do?');
    expect(screen.getByTestId('profile-card-subcontractor').getAttribute('aria-pressed')).toBe('true');
    click('Back');
    await heading('How would you like to start?');
    click('Back');
    await heading('Welcome to OpenConstructionERP');

    // And forward again to the end, where the pick made at the start is saved.
    click(/Get started/);
    await heading('How would you like to start?');
    // The wizard remembers that profiles were chosen over packages.
    click(/Choose your profile/);
    await heading('What does your company do?');
    expect(screen.getByTestId('profile-card-subcontractor').getAttribute('aria-pressed')).toBe('true');
    click('Continue');
    await heading('Review your modules');
    await fromModulesToSummary();
    await startWorking();
    expect(onboardingPost().company_type).toBe('subcontractor');
  }, 30_000);

  it('saves a job profile picked from the folded group as that profile', async () => {
    renderWizard();
    await toProfileStep();
    click(/Or pick by your role/);
    fireEvent.click(screen.getByTestId('profile-card-scheduler_planner'));
    click('Continue');
    await heading('Review your modules');
    await fromModulesToSummary();
    expect(summaryProfile()).toContain('Planner / Scheduler');
    await startWorking();

    const body = onboardingPost();
    expect(body.company_type).toBe('scheduler_planner');
    expect([...body.enabled_modules].sort()).toEqual(['eac', 'schedule', 'schedule_advanced']);
  });
});

describe('the ways out of the wizard', () => {
  it('Skip setup in the header goes to the summary and saves the whole platform', async () => {
    renderWizard();
    await heading('Welcome to OpenConstructionERP');
    // Not offered on the first screen, where there is nothing to skip past.
    expect(screen.queryByRole('button', { name: 'Skip setup' })).toBeNull();
    click(/Get started/);
    await heading('How would you like to start?');
    click('Skip setup');

    await heading("You're all set");
    expect(screen.queryByRole('button', { name: 'Skip setup' })).toBeNull();
    await startWorking();

    const body = onboardingPost();
    expect(body.company_type).toBe('full_enterprise');
    expect(new Set(body.enabled_modules)).toEqual(new Set(NON_CORE));
    expect(localStorage.getItem('oe_company_type')).toBe('full_enterprise');
  });

  it('the English escape hatch leaves at once, marks the wizard done and saves no profile', async () => {
    renderWizard();
    await heading('Welcome to OpenConstructionERP');
    click('Skip setup - open in English');

    await waitFor(() => expect(screen.getByTestId('location').textContent).toBe('/dashboard'));
    expect(changeLanguage).toHaveBeenLastCalledWith('en');
    expect(localStorage.getItem('oe_lang_explicit')).toBe('1');
    expect(localStorage.getItem('oe_onboarding_completed')).toBe('true');
    expect(posts('/v1/users/me/onboarding/complete/')).toHaveLength(1);
    expect(posts('/v1/users/me/onboarding/')).toHaveLength(0);
  });

  it('the escape hatch marks the cached server flag done, so the dashboard does not send the reader back', async () => {
    const client = renderWizard();
    await heading('Welcome to OpenConstructionERP');
    // What the dashboard fetched before it sent the reader here.
    client.setQueryData(['me-onboarding', USER_ID], { completed: false, company_type: null });
    click('Skip setup - open in English');
    await waitFor(() => expect(screen.getByTestId('location').textContent).toBe('/dashboard'));
    expect(client.getQueryData(['me-onboarding', USER_ID])).toMatchObject({ completed: true });
  });

  it('Quick Start skips the profile and module steps, Back returns to the start', async () => {
    renderWizard();
    await heading('Welcome to OpenConstructionERP');
    click(/Get started/);
    await heading('How would you like to start?');
    click(/Quick start/);

    await heading('Data setup');
    expect(stepLabel()).toBe('Step 6 of 7');
    click('Back');
    await heading('How would you like to start?');

    click(/Quick start/);
    await heading('Data setup');
    click('Continue');
    await heading("You're all set");
    // The summary names the profile that is about to be saved, although none
    // was picked on the way here.
    expect(summaryProfile()).toContain('Full Enterprise');
    await startWorking();
    expect(onboardingPost().company_type).toBe('full_enterprise');
  });

  it('an account finished on another browser goes straight to the app', async () => {
    const base = api.apiGet.getMockImplementation()!;
    api.apiGet.mockImplementation((path: string) =>
      path === '/v1/users/me/onboarding/' ? Promise.resolve({ completed: true }) : base(path),
    );
    renderWizard();
    await waitFor(() => expect(screen.getByTestId('location').textContent).toBe('/'));
    expect(screen.queryByRole('heading', { name: 'Welcome to OpenConstructionERP' })).toBeNull();
    expect(localStorage.getItem('oe_onboarding_completed')).toBe('true');
  });

  it('a restart cleared on the server shows the wizard despite a stale local flag', async () => {
    localStorage.setItem('oe_onboarding_completed', 'true');
    renderWizard();
    await heading('Welcome to OpenConstructionERP');
    expect(localStorage.getItem('oe_onboarding_completed')).toBeNull();
  });

  it('a failed server read falls back to the local flag', async () => {
    const base = api.apiGet.getMockImplementation()!;
    api.apiGet.mockImplementation((path: string) =>
      path === '/v1/users/me/onboarding/' ? Promise.reject(new Error('offline')) : base(path),
    );
    localStorage.setItem('oe_onboarding_completed', 'true');
    renderWizard();
    await waitFor(() => expect(screen.getByTestId('location').textContent).toBe('/'));
    expect(screen.queryByRole('heading', { name: 'Welcome to OpenConstructionERP' })).toBeNull();
  });
});

describe('module choices the user makes by hand survive Finish', () => {
  it('Configure individually saves the modules left on, with no profile', async () => {
    // Left over from an earlier run on this browser.
    localStorage.setItem('oe_company_type', 'general_contractor');
    renderWizard();
    await toProfileStep();
    click('Configure individually');
    await heading('Review your modules');
    // Nothing was picked, so everything starts on.
    expect(screen.getByText(new RegExp(`^${ALL_MODULES.length} / ${ALL_MODULES.length}`))).toBeTruthy();

    const finance = moduleSwitch('finance');
    fireEvent.click(finance);
    expect(finance.getAttribute('aria-checked')).toBe('false');

    await fromModulesToSummary();
    // No profile to name on the summary.
    expect(screen.queryByText('Full Enterprise')).toBeNull();
    await startWorking();

    const body = onboardingPost();
    // Not full_enterprise: the server pins that one to every module, and the
    // switch turned off above would come back on.
    expect(body.company_type).toBeNull();
    expect(body.enabled_modules).not.toContain('finance');
    expect(body.enabled_modules).toContain('boq');
    expect(localStorage.getItem('oe_company_type')).toBeNull();
  });

  it('Full Enterprise with a module switched off is saved as the modules chosen', async () => {
    renderWizard();
    await toProfileStep();
    fireEvent.click(screen.getByTestId('profile-card-full_enterprise'));
    click('Continue');
    await heading('Review your modules');
    fireEvent.click(moduleSwitch('crm'));

    await fromModulesToSummary();
    await startWorking();

    const body = onboardingPost();
    expect(body.company_type).toBeNull();
    expect(body.enabled_modules).not.toContain('crm');
    expect(body.enabled_modules).toContain('finance');
  });

  it('a picked profile keeps its name when the user trims its modules', async () => {
    renderWizard();
    await toProfileStep();
    fireEvent.click(screen.getByTestId('profile-card-general_contractor'));
    click('Continue');
    await heading('Review your modules');
    fireEvent.click(moduleSwitch('payroll'));

    await fromModulesToSummary();
    expect(summaryProfile()).toContain(`${activeCount(GC_MODULES) - 1} modules`);
    await startWorking();

    const body = onboardingPost();
    expect(body.company_type).toBe('general_contractor');
    expect(body.enabled_modules).not.toContain('payroll');
  });
});

// Every partner-pack install route requires the admin role on the server. The
// start step offered the Ready-made Pack card to every role, so an editor who
// picked it got a 403, a "Could not finish" toast and a trip back to step 2.
describe('the ready-made pack is offered to those who can install it', () => {
  const askedForPacks = () =>
    api.apiGet.mock.calls.some(([path]) => path === '/v1/partner-pack/installed');

  it('an editor sees no Ready-made Pack card and no pack installer', async () => {
    renderWizard();
    await heading('Welcome to OpenConstructionERP');
    click(/Get started/);
    await heading('How would you like to start?');
    expect(screen.getByRole('button', { name: /Quick start/ })).toBeTruthy();
    expect(screen.queryByRole('button', { name: /Ready-made pack/ })).toBeNull();

    click(/Quick start/);
    await heading('Data setup');
    expect(askedForPacks()).toBe(false);
    // The server keeps cost bases and samples for admins: no picker, a note instead.
    expect(screen.getByText(/^Ask your administrator to install regional data/)).toBeTruthy();
    expect(screen.queryByRole('button', { name: /Skip - set up later/ })).toBeNull();
  });

  it('an admin sees the Ready-made Pack card and the pack installer', async () => {
    useAuthStore.setState({ userRole: 'admin' });
    renderWizard();
    await heading('Welcome to OpenConstructionERP');
    click(/Get started/);
    await heading('How would you like to start?');
    expect(screen.getByRole('button', { name: /Ready-made pack/ })).toBeTruthy();

    click(/Quick start/);
    await heading('Data setup');
    await waitFor(() => expect(askedForPacks()).toBe(true));
    expect(screen.queryByText(/^Ask your administrator to install regional data/)).toBeNull();
    expect(screen.getByRole('button', { name: /Skip - set up later/ })).toBeTruthy();
  });
});

// The wizard renders outside the app layout, which sets the tab title
// everywhere else, so the tab used to keep the previous page's title.
describe('the browser tab on the wizard', () => {
  it('names the wizard, not the page before it', async () => {
    document.title = 'Dashboard | OpenConstructionERP';
    renderWizard();
    await heading('Welcome to OpenConstructionERP');
    expect(document.title).toBe('Getting started | OpenConstructionERP');
  });
});

// The Data Setup "Load Database" button used to send the import as a direct
// request and abort it after five minutes, so a large region read "Connection
// error" while the load carried on and finished on the server. It now starts
// the onboarding job and follows it, and says how the job ended.
describe('loading a cost base by hand on the data step', () => {
  it('runs the load as a job and reports how it ended', async () => {
    useAuthStore.setState({ userRole: 'admin' });
    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockRejectedValue(new Error('aborted'));
    const cwicr = {
      id: 'job-cwicr',
      kind: 'onboarding.load_cwicr',
      arg: 'ENG_TORONTO',
      pct: 0,
      message: null,
      error: null,
      failed_items: 0,
    };
    const fallbackPost = api.apiPost.getMockImplementation()!;
    api.apiPost.mockImplementation((path: string, body: unknown) =>
      path === '/v1/onboarding/provision'
        ? Promise.resolve({ jobs: [{ ...cwicr, state: 'pending', outcome: null }] })
        : fallbackPost(path, body),
    );
    const fallbackGet = api.apiGet.getMockImplementation()!;
    api.apiGet.mockImplementation((path: string) =>
      path === '/v1/onboarding/jobs/'
        ? Promise.resolve({
            jobs: [{ ...cwicr, state: 'success', outcome: 'completed', pct: 100, imported: 55719, total: 55719 }],
          })
        : fallbackGet(path),
    );
    useToastStore.setState({ toasts: [] });

    try {
      renderWizard();
      await heading('Welcome to OpenConstructionERP');
      click(/Get started/);
      await heading('How would you like to start?');
      click(/Quick start/);
      await heading('Data setup');
      // Named after the base it loads, here the one the UI language suggests.
      click(/^Load (?!Database)/);

      await waitFor(
        () => expect(useToastStore.getState().toasts.some((t) => / loaded$/.test(t.title))).toBe(true),
        { timeout: 5_000 },
      );
      expect(posts('/v1/onboarding/provision')).toHaveLength(1);
      expect(fetchSpy.mock.calls.some(([url]) => String(url).includes('load-cwicr'))).toBe(false);
      const toast = useToastStore.getState().toasts.find((t) => / loaded$/.test(t.title))!;
      expect(toast.type).toBe('success');
      expect(toast.message).toBe('Cost items available: 55,719');
      expect(useToastStore.getState().toasts.some((t) => /connection error/i.test(t.title))).toBe(false);
    } finally {
      fetchSpy.mockRestore();
    }
  });
});

// The country pack's one-click install used to load the cost base first and
// only then install the example project, so on a large region the demo waited
// for the whole import. The load now runs beside it and reports its own end.
describe('installing a country pack on the data step', () => {
  it('installs the example project while the cost base is still loading', async () => {
    useAuthStore.setState({ userRole: 'admin' });
    const cwicr = {
      id: 'job-cwicr',
      kind: 'onboarding.load_cwicr',
      arg: 'X',
      pct: 15,
      message: null,
      error: null,
      failed_items: 0,
    };
    let loadFinished = false;
    const fallbackPost = api.apiPost.getMockImplementation()!;
    api.apiPost.mockImplementation((path: string, body: unknown) =>
      path === '/v1/onboarding/provision'
        ? Promise.resolve({ jobs: [{ ...cwicr, state: 'pending', outcome: null }] })
        : fallbackPost(path, body),
    );
    const fallbackGet = api.apiGet.getMockImplementation()!;
    api.apiGet.mockImplementation((path: string) =>
      path === '/v1/onboarding/jobs/'
        ? Promise.resolve({
            jobs: [
              loadFinished
                ? { ...cwicr, state: 'success', outcome: 'completed', pct: 100, imported: 100, total: 100 }
                : { ...cwicr, state: 'started', outcome: null },
            ],
          })
        : fallbackGet(path),
    );
    useToastStore.setState({ toasts: [] });

    renderWizard();
    await heading('Welcome to OpenConstructionERP');
    click(/Get started/);
    await heading('How would you like to start?');
    click(/Quick start/);
    await heading('Data setup');
    click(/^Install .* pack$/);

    const demoPosts = () => api.apiPost.mock.calls.filter(([p]) => String(p).startsWith('/demo/install/'));
    await waitFor(() => expect(demoPosts()).toHaveLength(1), { timeout: 5_000 });
    // The load is still running when the demo goes in.
    expect(loadFinished).toBe(false);
    expect(useToastStore.getState().toasts.some((t) => / loaded$/.test(t.title))).toBe(false);

    loadFinished = true;
    await waitFor(
      () => expect(useToastStore.getState().toasts.some((t) => / loaded$/.test(t.title))).toBe(true),
      { timeout: 5_000 },
    );
  });

  it('shows a load it lost track of as still loading, not as failed', () => {
    expect(packDbStateFor('unconfirmed')).toBe('pending');
    expect(packDbStateFor('failed')).toBe('error');
    expect(packDbStateFor('partial')).toBe('done');
    expect(packDbStateFor('completed')).toBe('done');
  });
});

describe('on an installation whose pack names a company profile', () => {
  /** The pack `GET /v1/partner-pack/current` reports, over the small server. */
  function packNames(profile: string | null): void {
    const base = api.apiGet.getMockImplementation()!;
    api.apiGet.mockImplementation((path: string) =>
      path === '/v1/partner-pack/current'
        ? Promise.resolve({ active: true, manifest: { default_company_profile: profile } })
        : base(path),
    );
  }

  it('sends a user who is not an admin straight on, with the server record completed and no profile saved', async () => {
    packNames('mep_contractor');
    const client = renderWizard();

    await waitFor(() => expect(screen.getByTestId('location').textContent).toBe('/'));
    expect(posts('/v1/users/me/onboarding/')).toHaveLength(0);
    expect(posts('/v1/users/me/onboarding/complete/').length).toBeGreaterThan(0);
    // What the dashboard reads before it would send the user back here.
    expect(client.getQueryData(meOnboardingQueryKey(USER_ID))).toMatchObject({
      completed: true,
      company_type: null,
    });
    expect(localStorage.getItem('oe_onboarding_completed')).toBe('true');
    expect(localStorage.getItem('oe_company_type')).toBeNull();
  });

  it('keeps the wizard for the admin, who is the one setting the company up', async () => {
    packNames('mep_contractor');
    useAuthStore.setState({ userRole: 'admin' });
    renderWizard();

    await heading('Welcome to OpenConstructionERP');
    await waitFor(() =>
      expect(api.apiGet.mock.calls.some(([path]) => path === '/v1/partner-pack/current')).toBe(true),
    );
    await Promise.resolve();
    expect(screen.queryByTestId('location')).toBeNull();
    expect(posts('/v1/users/me/onboarding/complete/')).toHaveLength(0);
  });

  it('keeps the wizard for everybody when the pack names no profile', async () => {
    packNames(null);
    renderWizard();

    await heading('Welcome to OpenConstructionERP');
    await waitFor(() =>
      expect(api.apiGet.mock.calls.some(([path]) => path === '/v1/partner-pack/current')).toBe(true),
    );
    await Promise.resolve();
    expect(screen.queryByTestId('location')).toBeNull();
    expect(posts('/v1/users/me/onboarding/complete/')).toHaveLength(0);
  });
});

describe('a reload in the middle of the wizard', () => {
  it('returns to the same step with the same profile, and finishing forgets it', async () => {
    renderWizard();
    await toProfileStep();
    fireEvent.click(screen.getByTestId('profile-card-general_contractor'));
    click('Continue');
    await screen.findByRole('searchbox', { name: 'Search modules' });
    const before = stepLabel();
    cleanup();

    renderWizard();
    await screen.findByRole('searchbox', { name: 'Search modules' });
    expect(stepLabel()).toBe(before);
    expect(moduleSwitch('payroll').getAttribute('aria-checked')).toBe('true');
    expect(moduleSwitch('eac').getAttribute('aria-checked')).toBe('false');
    await fromModulesToSummary();
    await startWorking();
    expect(sessionStorage.getItem('oe_onboarding_progress')).toBeNull();
  });
});
