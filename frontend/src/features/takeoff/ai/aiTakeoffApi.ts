// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** Client for the AI takeoff pipeline: profiles, runs, review. */
import { apiDelete, apiGet, apiPatch, apiPost, apiPut } from '@/shared/lib/api';
import { fetchBoqList } from '@/shared/lib/boqList';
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
  hatch_patterns?: string[];
  symbol?: string;
  boq_section?: string;
}

export type AiExtract = 'area' | 'length' | 'count' | 'volume';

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
  model?: string;
  temperature?: number | null;
  extract?: AiExtract[];
  unit_system?: '' | 'metric' | 'imperial';
  deductions?: boolean;
  min_area_m2?: number;
  default_boq_group?: string;
  layer_keywords?: string[];
  ignore_patterns?: string[];
  discipline?: string;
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
  overrides?: Record<string, unknown>;
  scale_source?: 'manual' | 'printed' | null;
}

export interface AiReview {
  quantity: number | null;
  unit: string;
  drawing_label: string | null;
  label_diff_pct: number | null;
  label_flag: boolean;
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
  review?: AiReview | null;
  provenance?: { profile_key: string; overrides: Record<string, unknown> } | null;
  boq_section?: string | null;
  linked_boq_position_id?: string | null;
}

export interface RunBatchBody {
  project_id: string;
  document_id: string;
  profile_key?: string | null;
  page_scope?: 'all' | 'selected' | 'current' | null;
  current_page: number;
  pages?: number[] | null;
  page_scales?: Record<string, number>;
  use_printed_scale?: boolean | null;
  region?: number[] | null;
  overrides?: Record<string, unknown> | null;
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
  startBatch: (body: RunBatchBody) => apiPost<{ runs: AiRun[] }, RunBatchBody>(`/v1/takeoff/ai-takeoff/runs/batch/`, body),
  sendToBoq: (id: string, body: { boq_id: string; parent_id?: string | null }) =>
    apiPost<{ created: { measurement_id: string; position_id: string; quantity: number; unit: string }[]; skipped: { measurement_id: string; reason: string }[] }>(
      `/v1/takeoff/ai-takeoff/runs/${encodeURIComponent(id)}/send-to-boq`,
      body,
    ),
  boqs: (projectId: string) => fetchBoqList<{ id: string; name: string }>(projectId),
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

export type ChatActionLevel = 'read_only' | 'measure' | 'measure_and_boq' | 'all';
export type PageScope = 'all' | 'selected' | 'current';

export interface AssistantSettings {
  document_chat: { model: string; temperature: number; instructions: string; allowed_actions: ChatActionLevel };
  ai_takeoff: {
    model: string;
    temperature: number;
    min_confidence: number;
    instructions: string;
    default_profile_key: string;
    label_tolerance_pct: number;
    require_calibration: boolean;
    use_printed_scale: boolean;
    page_scope: PageScope;
  };
}

export interface AssistantSettingsView extends AssistantSettings {
  can_undo: boolean;
  updated_by: string;
  action_levels: ChatActionLevel[];
  page_scopes: PageScope[];
}

export const assistantApi = {
  get: () => apiGet<AssistantSettingsView>('/v1/ai/assistant-settings/'),
  save: (body: AssistantSettings) => apiPut<AssistantSettingsView, AssistantSettings>('/v1/ai/assistant-settings/', body),
  undo: () => apiPost<AssistantSettingsView>('/v1/ai/assistant-settings/undo/', {}),
};
