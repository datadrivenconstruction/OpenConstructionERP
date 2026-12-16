// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** Client for the AI takeoff pipeline: profiles, runs, review. */
import { apiDelete, apiGet, apiPatch, apiPost, apiPut } from '@/shared/lib/api';
import { isModuleLoaded } from '@/shared/lib/moduleProbe';

export type AiGeometry = 'area' | 'length' | 'count';

export interface AiProfileClass {
  key: string;
  label: string;
  geometry: AiGeometry;
  unit: string;
  default_depth_m: number | null;
  synonyms: string[];
  colour_hint: string | null;
}

export interface AiProfile {
  key: string;
  name: string;
  trade: string;
  prompt: string;
  legend_hints: string[];
  min_confidence: number;
  enabled: boolean;
  version: number;
  classes: AiProfileClass[];
  origin?: 'builtin' | 'pack' | 'custom';
}

export interface AiQuality {
  class: 'good' | 'poor';
  reasons: string[];
  signals: Record<string, number | boolean>;
}

/** What the pipeline dropped before storing proposals, and why. */
export interface AiRunFilter {
  total: number;
  kept: number;
  dropped: Record<string, number>;
  unit_system?: 'metric' | 'imperial';
}

export interface AiRun {
  id: string;
  status: string;
  project_id: string;
  document_id: string;
  page: number;
  profile_key: string | null;
  pipeline: 'vector' | 'raster' | 'none' | null;
  quality: AiQuality | null;
  stages: { name: string; status: string; count?: number }[];
  legend: { label: string; keynote: string | null; class_key: string | null; shape: string }[];
  notes: string[];
  unsure_count: number;
  filter?: AiRunFilter | null;
  provider: string | null;
  model_used: string | null;
  provider_source: 'user' | 'tenant' | null;
  total_tokens: number;
  cost_usd_estimate: number;
  duration_ms: number;
  proposal_count: number;
  accepted_count: number;
  failure_reason: string | null;
}

export interface AiCandidate {
  id: string;
  type: 'area' | 'distance' | 'count';
  page: number;
  points: { x: number; y: number }[];
  value: number | null;
  unit: string;
  count: number | null;
  annotation: string | null;
  group_name: string;
  confidence: number | null;
  review_status: 'proposed' | 'confirmed' | 'rejected';
  class_key: string | null;
  legend_label: string | null;
  match: string | null;
  stage: string | null;
  reason: string | null;
  unsure: boolean;
  unsure_reasons: string[];
  depth_m: number | null;
  volume_m3: number | null;
}

export interface AiMeta {
  ai: { configured: boolean; provider: string | null; model: string | null; source: 'user' | 'tenant' | null };
  rolling_spend_usd: number;
  vector_only_works_without_ai: boolean;
}

export interface DecisionBody {
  measurement_ids?: string[] | null;
  min_confidence?: number | null;
  acknowledge_unsure?: boolean;
}

export const aiTakeoffApi = {
  meta: async (): Promise<AiMeta | null> => {
    if (!(await isModuleLoaded('oe_takeoff'))) return null;
    return apiGet<AiMeta>(`/v1/takeoff/ai-takeoff/meta/`);
  },
  profiles: () => apiGet<{ profiles: AiProfile[]; geometries: AiGeometry[] }>(`/v1/takeoff/ai-takeoff/profiles/`),
  saveProfile: (p: AiProfile) => apiPut<AiProfile, AiProfile>(`/v1/takeoff/ai-takeoff/profiles/${encodeURIComponent(p.key)}`, p),
  deleteProfile: (key: string) => apiDelete<{ removed: boolean }>(`/v1/takeoff/ai-takeoff/profiles/${encodeURIComponent(key)}`),
  exportProfiles: () => apiGet<unknown>(`/v1/takeoff/ai-takeoff/profiles/export/`),
  importProfiles: (doc: unknown) =>
    apiPost<{ imported: string[]; rejected: Record<string, string[]> }>(`/v1/takeoff/ai-takeoff/profiles/import/`, doc),
  start: (body: {
    project_id: string;
    document_id: string;
    page: number;
    profile_key: string;
    scale_pixels_per_unit?: number | null;
  }) => apiPost<AiRun>(`/v1/takeoff/ai-takeoff/runs/`, body),
  run: (id: string) => apiGet<AiRun>(`/v1/takeoff/ai-takeoff/runs/${encodeURIComponent(id)}`),
  candidates: (id: string) =>
    apiGet<{ candidates: AiCandidate[] }>(`/v1/takeoff/ai-takeoff/runs/${encodeURIComponent(id)}/candidates/`),
  accept: (id: string, body: DecisionBody) =>
    apiPost<{ confirmed: number; skipped: number; unsure_skipped: number; blocked: number; measurement_ids: string[] }>(
      `/v1/takeoff/ai-takeoff/runs/${encodeURIComponent(id)}/accept`,
      body,
    ),
  reject: (id: string, body: DecisionBody) =>
    apiPost<{ rejected: number }>(`/v1/takeoff/ai-takeoff/runs/${encodeURIComponent(id)}/reject`, body),
  undo: (id: string) => apiPost<{ undone: number; kept_linked: number }>(`/v1/takeoff/ai-takeoff/runs/${encodeURIComponent(id)}/undo`, {}),
  editCandidate: (runId: string, id: string, body: { class_key?: string | null; annotation?: string | null }) =>
    apiPatch<{ id: string; class_key: string | null; unsure: boolean }>(
      `/v1/takeoff/ai-takeoff/runs/${encodeURIComponent(runId)}/candidates/${encodeURIComponent(id)}`,
      body,
    ),
};

export interface TenantAiSettings {
  provider: string;
  model: string;
  azure_endpoint: string;
  azure_api_version: string;
  cost_cap_usd: number | null;
  api_key_set: boolean;
  configured: boolean;
  providers: string[];
}

export const tenantAiApi = {
  get: () => apiGet<TenantAiSettings>('/v1/ai/tenant-settings/'),
  save: (body: {
    provider: string;
    model: string;
    api_key?: string | null;
    azure_endpoint: string;
    azure_api_version: string;
    cost_cap_usd: number | null;
  }) => apiPut<TenantAiSettings, typeof body>('/v1/ai/tenant-settings/', body),
  test: () => apiPost<{ ok: boolean; latency_ms: number; error: string | null }>('/v1/ai/tenant-settings/test/', {}),
};
