// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** Client of the price round routes: reminders, award per section, workbook re-import, drawing excerpts. */

import { API_BASE, apiGet, apiPost, apiPut, extractErrorMessageFromBody, fetchWithAuth } from '@/shared/lib/api';


export interface ReminderPlan {
  package_id: string;
  deadline: string | null;
  stage_days: number | null;
  stages_sent: number[];
  recipients: { id: string; company_name: string; email: string }[];
  findings: { rule_id: string }[];
}

export interface ReminderResult extends ReminderPlan {
  sent: number;
  failed: number;
}

export interface SectionAwardRow {
  section_id: string;
  ordinal: string;
  description: string;
  award: { bid_id: string; company_name?: string } | null;
}

export interface SectionAwardStatus {
  package_id: string;
  sections: SectionAwardRow[];
  open_sections: string[];
  complete: boolean;
}

export interface XlsxRowCheck {
  row: number;
  ordinal: string;
  position_id: string | null;
  description: string;
  unit_rate: string | null;
  issues: string[];
}

export interface XlsxImportPreview {
  filename: string;
  bidder: string;
  currency: string;
  file_issues: string[];
  rows: XlsxRowCheck[];
  matched: number;
  priced: number;
  unmatched: XlsxRowCheck[];
  missing_ordinals: string[];
  total_amount: string;
  blocking: boolean;
  /** The bid of the same bidder this import replaces, when they already have one. */
  replaces_bid_id?: string | null;
  replaces_submitted_at?: string | null;
}

export interface PackageExcerpt {
  document_id: string;
  page: number | null;
  label: string;
  position_ids: string[];
}

export const priceRoundApi = {
  reminderPlan: (packageId: string) => apiGet<ReminderPlan>(`/v1/bid-management/tenders/main-contract/packages/${packageId}/reminders/`),
  sendReminder: (packageId: string, force = false) =>
    apiPost<ReminderResult>(`/v1/bid-management/tenders/main-contract/packages/${packageId}/reminders/send/${force ? '?force=true' : ''}`, {}),
  sectionAwards: (packageId: string) => apiGet<SectionAwardStatus>(`/v1/bid-management/tenders/main-contract/packages/${packageId}/section-awards/`),
  awardSections: (packageId: string, awards: { section_id: string; bid_id: string }[]) =>
    apiPost<unknown>(`/v1/bid-management/tenders/main-contract/packages/${packageId}/section-awards/`, { awards }),
  excerpts: (packageId: string) =>
    apiGet<{ items: PackageExcerpt[]; total: number }>(`/v1/bid-management/tenders/main-contract/packages/${packageId}/excerpts/`),
  setExcerpts: (packageId: string, items: PackageExcerpt[]) =>
    apiPut<{ items: PackageExcerpt[]; total: number }>(`/v1/bid-management/tenders/main-contract/packages/${packageId}/excerpts/`, { items }),
  createFromPositions: (body: {
    project_id: string;
    boq_id: string;
    package_name: string;
    position_ids: string[];
    excerpts?: PackageExcerpt[];
  }) => apiPost<{ id: string; name: string }>(`/v1/bid-management/tenders/main-contract/packages/from-boq/`, body),
};

/** Check a returned workbook (`company` omitted) or add it as a bid (`company` given). */
export async function sendBidderWorkbook<T extends XlsxImportPreview | { id: string }>(
  packageId: string,
  file: File,
  company?: { name: string; email?: string },
): Promise<T> {
  const body = new FormData();
  body.append('file', file);
  if (company) {
    body.append('company_name', company.name);
    body.append('contact_email', company.email ?? '');
  }
  const url = `${API_BASE}/v1/bid-management/tenders/main-contract/packages/${packageId}/bids/import-xlsx/${company ? '' : 'preview/'}`;
  const response = await fetchWithAuth(url, { method: 'POST', body });
  const payload = await response.json().catch(() => null);
  if (!response.ok) throw new Error(extractErrorMessageFromBody(payload) ?? `HTTP ${response.status}`);
  return payload as T;
}
