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

interface CompanyAccountList {
  items: CompanyAccount[];
  total: number;
}

export const companyAccountsApi = {
  list: async () => (await apiGet<CompanyAccountList>('/v1/costmodel/company-accounts/')).items,
  /** Archived accounts included. */
  listAll: async () =>
    (await apiGet<CompanyAccountList>('/v1/costmodel/company-accounts/?include_inactive=true')).items,
  create: (data: { code: string; title: string }) =>
    apiPost<CompanyAccount>('/v1/costmodel/company-accounts/', data),
  update: (id: string, data: { title?: string; is_active?: boolean }) =>
    apiPatch<CompanyAccount, { title?: string; is_active?: boolean }>(`/v1/costmodel/company-accounts/${id}`, data),
  compare: (id: string) => apiGet<CompanyAccountComparison>(`/v1/costmodel/company-accounts/${id}/compare/`),
  /** Take the account over into a project; an account with the same code is linked, not doubled. */
  useInProject: (projectId: string, id: string) =>
    apiPost<ControlAccount>(`/v1/costmodel/projects/${projectId}/spine/accounts/from-company/${id}/`, {}),
  createInProject: (projectId: string, data: { code: string; title: string }) =>
    apiPost<ControlAccount>(`/v1/costmodel/projects/${projectId}/spine/accounts/`, data),
};
