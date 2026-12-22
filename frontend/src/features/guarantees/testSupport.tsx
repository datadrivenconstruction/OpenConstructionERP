// DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** Fixtures shared by the guarantees page tests (not shipped: only test files import it). */
import type { Guarantee } from './api';

export function i18nMock(vi: { fn: () => unknown }) {
  type Opts = Record<string, unknown>;
  const fill = (template: string, opts?: Opts): string =>
    opts
      ? template.replace(/\{\{(\w+)\}\}/g, (_m, name: string) => (opts[name] === undefined ? `{{${name}}}` : String(opts[name])))
      : template;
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
}

export function makeGuarantee(over: Partial<Guarantee> = {}): Guarantee {
  return {
    id: 'g-1',
    project_id: 'p-1',
    reference: 'PB-0001',
    guarantee_type: 'performance_bond',
    direction: 'given',
    status: 'issued',
    issuer_bank: 'Emirates NBD',
    bank_reference: null,
    beneficiary: 'Client LLC',
    applicant: 'Contractor LLC',
    amount: '1000000.00',
    original_amount: '1000000.00',
    currency: 'AED',
    percent_of_contract: '10',
    contract_value: '10000000.00',
    issue_date: '2026-01-01',
    expiry_date: '2027-01-01',
    auto_extend: false,
    extension_months: null,
    claim_period_days: 28,
    defects_period_months: 12,
    advance_amount: null,
    advance_recovered: '0',
    advance_recovery_pct: null,
    replaces_cash_retention: false,
    commission_rate_pct: null,
    form_code: null,
    contract_id: null,
    contract_security_id: null,
    subcontractor_id: null,
    tender_id: null,
    bid_id: null,
    facility_id: null,
    notes: null,
    metadata: {},
    documents: [],
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    days_to_expiry: 200,
    alert_band: null,
    outstanding_advance: null,
    ...over,
  };
}
