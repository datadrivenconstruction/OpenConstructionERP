// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** REST client for the federation coordination workspace endpoints. */

import { apiGet, apiPatch, apiPost } from '@/shared/lib/api';
import type { FederationContext, FederationMemberUpdate } from './federationWorkspace';
import type { FederationDetail } from './useFederatedGeometryLoader';

const BASE = '/v1/bim-hub/federations';

export interface FederationVersionSummary {
  id: string;
  federation_id: string;
  version_number: number;
  label: string | null;
  note: string | null;
  created_by: string | null;
  created_at: string;
  member_count: number;
}

export interface FederationVersionDetail extends FederationVersionSummary {
  composition: { members?: Array<Record<string, unknown>> };
}

export type AlignmentFlag = 'no_bbox' | 'far_from_origin' | 'size_outlier' | 'detached';

export interface FederationAlignment {
  federation_id: string;
  state: 'aligned' | 'warning' | 'unknown';
  origin_offset: Record<string, unknown>;
  members: Array<{
    bim_model_id: string;
    model_name: string;
    discipline: string;
    offset_from_set_m: number | null;
    flags: AlignmentFlag[];
  }>;
}

export interface MemberPatch {
  visible?: boolean;
  opacity?: number;
  color_hint?: string;
  discipline?: string;
  pin_mode?: 'pinned' | 'latest';
}

export interface FederationClashRun {
  id: string;
  name: string;
  status: string;
  total_clashes: number;
  created_at: string;
  federation_id?: string | null;
}

export const federationWorkspaceApi = {
  detail: (id: string) => apiGet<FederationDetail>(`${BASE}/${id}`),
  context: (id: string) => apiGet<FederationContext>(`${BASE}/${id}/context`),
  updates: (id: string) =>
    apiGet<{ federation_id: string; updates: FederationMemberUpdate[] }>(`${BASE}/${id}/updates`),
  alignment: (id: string) => apiGet<FederationAlignment>(`${BASE}/${id}/alignment`),
  patchMember: (id: string, modelId: string, body: MemberPatch) =>
    apiPatch<unknown, MemberPatch>(`${BASE}/${id}/models/${modelId}`, body),
  switchMember: (id: string, modelId: string, targetModelId: string | null) =>
    apiPost<unknown, { target_model_id: string | null }>(
      `${BASE}/${id}/models/${modelId}/switch`,
      { target_model_id: targetModelId },
    ),
  versions: (id: string) => apiGet<{ items: FederationVersionSummary[] }>(`${BASE}/${id}/versions`).then((r) => r.items),
  version: (id: string, n: number) =>
    apiGet<FederationVersionDetail>(`${BASE}/${id}/versions/${n}`),
  saveVersion: (id: string, body: { label?: string; note?: string }) =>
    apiPost<FederationVersionSummary, typeof body>(`${BASE}/${id}/versions`, body),
  restoreVersion: (id: string, n: number) =>
    apiPost<unknown, Record<string, never>>(`${BASE}/${id}/versions/${n}/restore`, {}),
  clashRuns: (id: string) => apiGet<{ items: FederationClashRun[] }>(`${BASE}/${id}/clash-runs`).then((r) => r.items),
  runClash: (id: string, body: { name?: string; clash_type?: 'hard' | 'clearance' | 'both' }) =>
    apiPost<FederationClashRun, typeof body>(`${BASE}/${id}/clash-runs`, body),
};
