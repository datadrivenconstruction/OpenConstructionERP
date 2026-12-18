// DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// A line of a draft change order is edited where it is listed. It could be
// added and deleted but not corrected, so a wrong rate meant deleting the line
// and keying it again.

import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, cleanup, fireEvent, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';

const navigateSpy = vi.fn();

vi.mock('react-router-dom', async (importOriginal) => {
  const actual = await importOriginal<typeof import('react-router-dom')>();
  return {
    ...actual,
    useNavigate: () => navigateSpy,
    useParams: () => ({}),
    useSearchParams: () => [new URLSearchParams('?highlight=co-1'), vi.fn()],
  };
});

vi.mock('react-i18next', () => {
  type Opts = Record<string, unknown>;
  const fill = (template: string, opts?: Opts): string => {
    if (!opts) return template;
    const scope = (opts.replace as Opts | undefined) ?? opts;
    return template.replace(/\{\{(\w+)\}\}/g, (_match, name: string) =>
      scope[name] === undefined ? `{{${name}}}` : String(scope[name]),
    );
  };
  return {
    useTranslation: () => ({
      t: (key: string, second?: string | Opts, third?: Opts) => {
        if (typeof second === 'string') return fill(second, third);
        const dflt = second?.defaultValue;
        return fill(typeof dflt === 'string' ? dflt : key, second);
      },
      i18n: { language: 'en', changeLanguage: vi.fn() },
    }),
    Trans: ({ children }: { children?: unknown }) => children ?? null,
    initReactI18next: { type: '3rdParty', init: () => undefined },
    I18nextProvider: ({ children }: { children?: unknown }) => children ?? null,
  };
});

const apiGetMock = vi.fn();
const apiPatchMock = vi.fn();

vi.mock('@/shared/lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/shared/lib/api')>();
  return {
    ...actual,
    apiGet: (url: string, ...rest: unknown[]) => apiGetMock(url, ...rest),
    apiPost: vi.fn(() => Promise.resolve({})),
    apiPatch: (...args: unknown[]) => apiPatchMock(...args),
    apiDelete: vi.fn(() => Promise.resolve({})),
  };
});

vi.mock('./api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('./api')>();
  return {
    ...actual,
    getApprovals: vi.fn(() => Promise.resolve([])),
    advanceApproval: vi.fn(() => Promise.resolve({})),
    startApprovalChain: vi.fn(() => Promise.resolve([])),
    simulateImpact: vi.fn(() => Promise.resolve({})),
    publishScenario: vi.fn(() => Promise.resolve({})),
    aiDraftChangeOrder: vi.fn(() => Promise.resolve({})),
  };
});

vi.mock('@/features/contracts/api', () => ({
  listContracts: vi.fn(() => Promise.resolve([])),
}));

vi.mock('@/features/claims-evidence', () => ({
  ProvabilityGauge: () => null,
  EvidenceThreadPanel: () => null,
}));

vi.mock('@/features/insights', () => ({
  InsightsPanel: () => null,
  InsightsToggleButton: () => null,
  useModuleInsights: () => ({ open: false, toggle: vi.fn(), insights: [], kpis: [], series: [] }),
}));

vi.mock('./ImpactSimulator', () => ({ ImpactSimulator: () => null }));
vi.mock('./AIDraftModal', () => ({ AIDraftModal: () => null }));

vi.mock('@/stores/useProjectContextStore', () => {
  const state = { activeProjectId: 'proj-1' };
  return {
    useProjectContextStore: (selector?: (s: typeof state) => unknown) =>
      selector ? selector(state) : state,
  };
});

vi.mock('@/stores/useToastStore', () => {
  const state = { addToast: vi.fn(), toasts: [], removeToast: vi.fn() };
  return {
    useToastStore: (selector?: (s: typeof state) => unknown) =>
      selector ? selector(state) : state,
  };
});

const auth = { userRole: 'admin', accessToken: '' };

vi.mock('@/stores/useAuthStore', () => ({
  useAuthStore: (selector?: (s: typeof auth) => unknown) => (selector ? selector(auth) : auth),
}));

import { ChangeOrdersPage } from './ChangeOrdersPage';

const LINE = {
  id: 'it-1',
  change_order_id: 'co-1',
  description: 'Thicker slab',
  change_type: 'modified',
  original_quantity: '10.000000',
  new_quantity: '12.123456',
  original_rate: '100.00',
  new_rate: '100.00',
  cost_delta: '212.35',
  unit: 'm3',
  sort_order: 0,
  metadata: {},
  created_at: '2026-08-01T09:00:00Z',
  updated_at: '2026-08-01T10:00:00Z',
};

/** A change order with one line and no contract behind it. */
function order(status: string) {
  return {
    id: 'co-1',
    project_id: 'proj-1',
    code: 'CO-001',
    title: 'Revised ground floor slab',
    description: '',
    reason_category: 'design_change',
    status,
    submitted_by: null,
    approved_by: null,
    rejected_by: null,
    submitted_at: null,
    approved_at: null,
    rejected_at: null,
    cost_impact: '212.35',
    schedule_impact_days: 0,
    currency: 'USD',
    metadata: {},
    item_count: 1,
    created_at: '2026-08-01T09:00:00Z',
    updated_at: '2026-08-01T10:00:00Z',
    current_approval_step: 0,
    items: [LINE],
  };
}

function setTransport(record: ReturnType<typeof order>): void {
  apiGetMock.mockImplementation((url: string) => {
    // The list, read through fetchProjectList, not the project detail.
    if (url.startsWith('/v1/projects/?')) {
      return Promise.resolve([{ id: 'proj-1', name: 'Riverside', currency: 'EUR' }]);
    }
    if (url.startsWith('/v1/changeorders/co-1')) return Promise.resolve(record);
    return Promise.resolve([]);
  });
}

function renderDetail() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/changeorders?highlight=co-1']}>
        <ChangeOrdersPage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  apiGetMock.mockReset();
  apiPatchMock.mockReset();
  apiPatchMock.mockResolvedValue({});
});

afterEach(() => cleanup());

const editButton = () => screen.findByRole('button', { name: 'Edit item: Thicker slab' });

describe('editing a line of a change order', () => {
  it('opens with the line as it stands and sends only what changed', async () => {
    setTransport(order('draft'));
    renderDetail();
    fireEvent.click(await editButton());

    expect(screen.getByLabelText(/^Description/)).toHaveValue('Thicker slab');
    expect(screen.getByLabelText('New Qty')).toHaveValue(12.123456);
    fireEvent.change(screen.getByLabelText(/^Description/), { target: { value: 'Slab 300 mm' } });
    fireEvent.change(screen.getByLabelText('New Rate'), { target: { value: '110.5' } });
    fireEvent.change(screen.getByLabelText('Change Type'), { target: { value: 'added' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));

    await waitFor(() =>
      expect(apiPatchMock).toHaveBeenCalledWith('/v1/changeorders/co-1/items/it-1', {
        description: 'Slab 300 mm',
        change_type: 'added',
        new_rate: 110.5,
      }),
    );
  });

  it.each(['submitted', 'approved'])('is locked once the order is %s, with the reason', async (status) => {
    setTransport(order(status));
    renderDetail();
    expect(await screen.findByTestId('co-items-locked')).not.toBeEmptyDOMElement();
    expect(screen.queryByRole('button', { name: 'Edit item: Thicker slab' })).toBeNull();
  });
});
