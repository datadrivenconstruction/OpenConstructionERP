// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
// Client for the contractual completion date of a contract.

import { apiGet, apiPost, apiPut } from '@/shared/lib/api';
import { fetchAllPages } from '@/shared/lib/apiHelpers';

export interface CompletionExtension {
  kind: string;
  id: string;
  code: string;
  title: string;
  /** null: granted without a recorded figure. */
  days: number | null;
  decided_at: string | null;
  also: string[];
  may_repeat: string[];
  /** True when a person counted it on this contract. */
  assigned: boolean;
}

export interface CompletionForecast {
  schedule_id: string;
  name: string;
  finish: string;
  difference_days: number | null;
}

export interface ContractCompletion {
  contract_id: string;
  completion_date: string | null;
  source: string | null;
  day_basis: 'calendar' | 'working';
  calendar_id: string | null;
  calendar_missing: boolean;
  calendars: { id: string; name: string }[];
  extensions: CompletionExtension[];
  /** Extensions that name no contract; shown, not counted. */
  unassigned: CompletionExtension[];
  granted_days: number | null;
  revised_date: string | null;
  stated_date: string | null;
  stated_source: string | null;
  forecasts: CompletionForecast[];
}

export interface ContractCompletionLine {
  contract_id: string;
  code: string;
  title: string;
  completion_date: string;
  granted_days: number | null;
  revised_date: string | null;
  forecasts: CompletionForecast[];
}

export interface CompletionUpdate {
  completion_date: string | null;
  source?: string | null;
  day_basis?: 'calendar' | 'working';
  calendar_id?: string | null;
}

export const signedDays = (days: number) => (days > 0 ? `+${days}` : String(days));

export const completionApi = {
  get: (contractId: string) => apiGet<ContractCompletion>(`/v1/contracts/contracts/${encodeURIComponent(contractId)}/completion`),
  save: (contractId: string, data: CompletionUpdate) => apiPut<ContractCompletion>(`/v1/contracts/contracts/${encodeURIComponent(contractId)}/completion`, data),
  count: (contractId: string, { kind, id }: { kind: string; id: string }, counted: boolean) =>
    apiPost<ContractCompletion>(`/v1/contracts/contracts/${encodeURIComponent(contractId)}/completion/extensions`, { kind, id, counted }),
  /** Every contract of the project that states a date, read page by page. */
  forProject: async (projectId: string) =>
    (
      await fetchAllPages<ContractCompletionLine>((offset, limit) =>
        apiGet<{ items: ContractCompletionLine[]; total: number }>(
          `/v1/contracts/completion-dates?project_id=${encodeURIComponent(projectId)}&offset=${offset}&limit=${limit}`,
        ),
      )
    ).items,
};
