import type { TFunction } from 'i18next';
import { fmtList } from '@/shared/lib/formatters';

const SOURCE_EN: Record<string, string> = {
  web: 'Web',
  referral: 'Referral',
  event: 'Event',
  trade_show: 'Trade show / exhibition',
  cold_outreach: 'Cold outreach',
  inbound: 'Inbound',
};

// Codes and order match ACCOUNT_TYPES and MARKET_SEGMENTS in the CRM validators.
const ACCOUNT_TYPE_EN: Record<string, string> = {
  private_company: 'Private company',
  private_person: 'Private person',
  public_authority: 'Public authority',
  municipality: 'Municipality',
  public_utility: 'Public utility',
  housing_association: 'Housing association',
  nonprofit: 'Non-profit organisation',
  public_private_partnership: 'Public-private partnership',
  other: 'Other',
};
const MARKET_SEGMENT_EN: Record<string, string> = {
  residential: 'Residential',
  commercial: 'Commercial',
  education: 'Education',
  healthcare: 'Healthcare',
  national_government: 'National / federal government',
  local_government: 'Local government',
  manufacturing: 'Manufacturing',
  logistics: 'Logistics',
  retail: 'Retail',
  hospitality: 'Hospitality',
  data_centres: 'Data centres',
  renewable_energy: 'Renewable energy',
  conventional_energy: 'Conventional energy',
  water_wastewater: 'Water and wastewater',
  transport_infrastructure: 'Transport infrastructure',
  defence: 'Defence',
  agriculture: 'Agriculture',
  mixed_use: 'Mixed use',
  other: 'Other',
};
export const ACCOUNT_TYPES = Object.keys(ACCOUNT_TYPE_EN);
export const MARKET_SEGMENTS = Object.keys(MARKET_SEGMENT_EN);

export function accountTypeLabel(t: TFunction, code: string): string {
  return t(`crm.acct_type_${code}`, { defaultValue: ACCOUNT_TYPE_EN[code] ?? code.replace(/_/g, ' ') });
}

export function marketSegmentLabel(t: TFunction, code: string): string {
  return t(`crm.segment_${code}`, { defaultValue: MARKET_SEGMENT_EN[code] ?? code.replace(/_/g, ' ') });
}

const HOLDER_EN: Record<string, string> = {
  opportunity: 'Deals',
  lead: 'Leads',
  account: 'Sub-accounts',
  activity: 'Logged activities',
};

/** What keeps an account from being deleted, e.g. "Deals: 2, Leads: 1". */
export function holdersLabel(t: TFunction, holders: { kind: string; count: number }[]): string {
  return fmtList(
    holders.map((h) => `${t(`crm.holder_${h.kind}`, { defaultValue: HOLDER_EN[h.kind] ?? h.kind })}: ${h.count}`),
  );
}

/** Translated name of a lead / deal source; unknown codes show humanised. */
export function sourceLabel(t: TFunction, code: string): string {
  return t(`crm.src_${code}`, { defaultValue: SOURCE_EN[code] ?? code.replace(/_/g, ' ') });
}
