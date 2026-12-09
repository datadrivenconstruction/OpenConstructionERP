// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { apiGet, apiPost, apiPut } from '@/shared/lib/api';
import type { ApplyResult, ScheduleAnalysis, ScheduleState } from './types';

const enc = encodeURIComponent;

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
  get: (docId: string) => apiGet<ScheduleState>(`/v1/takeoff/documents/${enc(docId)}/schedules/`),
  analyze: (docId: string) => apiPost<ScheduleAnalysis>(`/v1/takeoff/documents/${enc(docId)}/schedules/analyze/`),
  override: (docId: string, body: OverrideBody) =>
    apiPut<ScheduleAnalysis, OverrideBody>(`/v1/takeoff/documents/${enc(docId)}/schedules/overrides/`, body),
  apply: (docId: string, body: ApplyBody) => apiPost<ApplyResult>(`/v1/takeoff/documents/${enc(docId)}/schedules/apply/`, body),
};
