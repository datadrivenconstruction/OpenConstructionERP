// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// Cost accounts the company keeps once for all projects.
import { apiGet, apiPatch, apiPost } from '@/shared/lib/api';
import type { ControlAccount } from './api';

export interface CompanyAccount {
  id: string;
  code: string;
  title: string;
  is_active: boolean;
}

/** Decimal strings in the project's own currency. */
export interface CompanyAccountProject {
  project_id: string;
  project_name: string;
  currency: string;
  mixed_currency: boolean;
  cost_lines: number;
  estimate: string;
  budget: string;
  committed: string;
  actual: string;
}

export interface CompanyAccountComparison {
  account: CompanyAccount;
  projects: CompanyAccountProject[];
  truncated: boolean;
}

const BASE = '/v1/costmodel/company-accounts/';

export const companyAccountsApi = {
  list: () => apiGet<CompanyAccount[]>(BASE),
  create: (data: { code: string; title: string }) => apiPost<CompanyAccount>(BASE, data),
  update: (id: string, data: { title?: string; is_active?: boolean }) =>
    apiPatch<CompanyAccount, { title?: string; is_active?: boolean }>(`${BASE}${id}`, data),
  compare: (id: string) => apiGet<CompanyAccountComparison>(`${BASE}${id}/compare/`),
  /** Take the account over into a project; an account with the same code is linked, not doubled. */
  useInProject: (projectId: string, id: string) =>
    apiPost<ControlAccount>(`/v1/costmodel/projects/${projectId}/spine/accounts/from-company/${id}/`, {}),
  createInProject: (projectId: string, data: { code: string; title: string }) =>
    apiPost<ControlAccount>(`/v1/costmodel/projects/${projectId}/spine/accounts/`, data),
};
