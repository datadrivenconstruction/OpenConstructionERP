// DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// <SupplierCatalogsPage /> states: an empty register invites the first vendor, a failed request is
// reported with a retry instead of reading as "No vendors yet", and vendors of different countries
// show side by side with their own currency.

import { describe, it, expect, vi, afterEach } from 'vitest';
import { render, screen, fireEvent, cleanup } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';

/* ── i18n ──────────────────────────────────────────────────────────────────
   The page calls `t(key, { defaultValue })` throughout, and the shared chrome
   it renders inside reaches the real i18n singleton. Replacing the module
   here renders every defaultValue verbatim, which is what lets the assertions
   below quote English prose. Interpolation is filled the way i18next fills
   it, because the delete dialog puts the record's name in `{{name}}`. */
vi.mock('react-i18next', () => {
  type Opts = Record<string, unknown>;
  const fill = (template: string, opts?: Opts): string => {
    if (!opts) return template;
    return template.replace(/\{\{(\w+)\}\}/g, (_match, name: string) =>
      opts[name] === undefined ? `{{${name}}}` : String(opts[name]),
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

const { addToast } = vi.hoisted(() => ({ addToast: vi.fn() }));

vi.mock('@/stores/useToastStore', () => ({
  useToastStore: (selector?: (s: { addToast: typeof addToast }) => unknown) => {
    const state = { addToast };
    return selector ? selector(state) : state;
  },
}));

/* Spread the real module: the page imports types and helpers from it as well
   as the calls stubbed here, and a hand-written export list that forgets one
   fails at runtime rather than as a type error. */
vi.mock('./api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('./api')>();
  return {
    ...actual,
    listVendors: vi.fn(),
    listCatalogItems: vi.fn(),
    listWarehouses: vi.fn(),
    listWarehouseBalances: vi.fn(),
    comparePrices: vi.fn(),
    createVendor: vi.fn(),
    createCatalogItem: vi.fn(),
    createWarehouse: vi.fn(),
    updateVendor: vi.fn(),
    updateCatalogItem: vi.fn(),
    updateWarehouse: vi.fn(),
    deleteVendor: vi.fn(),
    deleteCatalogItem: vi.fn(),
    deleteWarehouse: vi.fn(),
    suspendVendor: vi.fn(),
    blacklistVendor: vi.fn(),
    rateVendor: vi.fn(),
  };
});

import { ApiError } from '@/shared/lib/api';
import { listVendors, type Vendor } from './api';
import { SupplierCatalogsPage } from './SupplierCatalogsPage';

/* ── Fixtures ──────────────────────────────────────────────────────────── */

function makeVendor(over: Partial<Vendor> = {}): Vendor {
  return {
    id: 'vendor-1',
    code: 'ACME-01',
    name: 'Acme Building Supplies',
    legal_name: null,
    tax_id: null,
    contact_id: null,
    status: 'active',
    currency: 'EUR',
    payment_terms_days: 30,
    rating: 4,
    country_code: 'DE',
    region: null,
    categories_json: [],
    preferred_for_json: [],
    contacts_json: [],
    notes: null,
    created_at: '2026-07-01T00:00:00Z',
    updated_at: '2026-07-01T00:00:00Z',
    ...over,
  } as Vendor;
}

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/supplier-catalogs']}>
        <SupplierCatalogsPage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe('SupplierCatalogsPage states', () => {
  it('invites the first vendor when there are none', async () => {
    vi.mocked(listVendors).mockResolvedValue({ items: [], total: 0, offset: 0, limit: 200 });
    renderPage();
    expect(await screen.findByText('No vendors yet')).toBeInTheDocument();
  });

  it('reports a failed load with a retry and does not claim the register is empty', async () => {
    vi.mocked(listVendors)
      .mockRejectedValueOnce(new ApiError(500, 'Server Error', { detail: 'database is down' }))
      .mockResolvedValue({ items: [makeVendor()], total: 1, offset: 0, limit: 200 });
    renderPage();
    expect(await screen.findByText('Could not load data')).toBeInTheDocument();
    expect(screen.queryByText('No vendors yet')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByText('Acme Building Supplies')).toBeInTheDocument();
  });

  it('lists vendors from different countries with their own trading currency', async () => {
    vi.mocked(listVendors).mockResolvedValue({
      items: [
        makeVendor({ id: 'v1', code: 'DE-01', name: 'Stahl GmbH', currency: 'EUR', country_code: 'DE' }),
        makeVendor({ id: 'v2', code: 'JP-01', name: 'Tokyo Steel', currency: 'JPY', country_code: 'JP' }),
        makeVendor({ id: 'v3', code: 'AE-01', name: 'Gulf Cement', currency: 'AED', country_code: 'AE' }),
      ],
      total: 3,
      offset: 0,
      limit: 200,
    });
    renderPage();
    expect(await screen.findByText('Tokyo Steel')).toBeInTheDocument();
    for (const code of ['EUR', 'JPY', 'AED']) expect(document.body.textContent).toContain(code);
  });
});
