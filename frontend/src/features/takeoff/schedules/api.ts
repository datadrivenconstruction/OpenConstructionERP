// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { apiGet, apiPost, apiPut } from '@/shared/lib/api';
import type { ApplyResult, ScheduleAnalysis, ScheduleState } from './types';

const base = (docId: string) => `/v1/takeoff/documents/${encodeURIComponent(docId)}/schedules`;

export interface OverrideBody {
  schedule_id: string;
  kind?: string;
  columns?: Record<string, string>;
  units?: Record<string, string>;
  header_rows?: number[];
  reset?: boolean;
}

export interface ApplyBody {
  boq_id: string;
  parent_id?: string | null;
  items: { proposal_id: string; quantity?: number; description?: string }[];
}

export const scheduleApi = {
  get: (docId: string) => apiGet<ScheduleState>(`${base(docId)}/`),
  analyze: (docId: string) => apiPost<ScheduleAnalysis>(`${base(docId)}/analyze/`),
  override: (docId: string, body: OverrideBody) =>
    apiPut<ScheduleAnalysis, OverrideBody>(`${base(docId)}/overrides/`, body),
  apply: (docId: string, body: ApplyBody) => apiPost<ApplyResult>(`${base(docId)}/apply/`, body),
};
