// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { ApiError, apiDelete, apiGet, apiPost } from '@/shared/lib/api';

/** Finite-capacity levelling: preview, saved scenarios, apply, undo. */

export interface LevelingRunRequest {
  start: string; // YYYY-MM-DD
  end: string;
  project_id?: string | null;
  max_delay_days: number;
  /** Project ids in the order they get a contested resource; omitted = all equal. */
  project_priority?: string[];
}

export interface LevelingProject {
  id: string;
  name: string;
  /** 0 = goes first; null when the planner has not ranked the projects. */
  rank: number | null;
}

export interface LevelingMove {
  task_id: string;
  kind: 'activity' | 'assignment';
  label: string;
  project_id: string | null;
  project_name: string | null;
  assignment_ids: string[];
  old_start: string;
  old_end: string;
  new_start: string;
  new_end: string;
  delay_days: number;
  reason: 'capacity' | 'predecessor' | null;
}

export interface LevelingUnresolved {
  task_id: string;
  label: string;
  project_name: string | null;
  reason: 'cycle' | 'exceeds_capacity' | 'no_slot_in_horizon' | 'fixed_task_overload';
  resource_id: string | null;
  resource_name: string | null;
  day: string | null;
}

export interface LevelingLoadBucket {
  start: string;
  before: number;
  after: number;
  capacity: number | null;
}

export interface LevelingResourceLoad {
  resource_id: string;
  name: string;
  code: string;
  capacity_known: boolean;
  overload_days_before: number;
  overload_days_after: number;
  peak_before: number;
  peak_after: number;
  buckets: LevelingLoadBucket[];
}

export interface LevelingFinding {
  rule_id: string;
  severity: string;
  message: string;
  element_ref: string | null;
}

export interface LevelingPreview {
  base_hash: string;
  params: Record<string, unknown>;
  summary: {
    tasks: number;
    movable_tasks: number;
    moved_tasks: number;
    total_delay_days: number;
    max_delay_days: number;
    unresolved: number;
    resources: number;
    overload_days_before: number;
    overload_days_after: number;
    cycles: number;
    fixed_tasks: number;
  };
  moves: LevelingMove[];
  unresolved: LevelingUnresolved[];
  resources: LevelingResourceLoad[];
  affected_project_ids: string[];
  projects?: LevelingProject[];
  findings: LevelingFinding[];
  can_apply: boolean;
}

export type LevelingScenarioStatus = 'preview' | 'applied' | 'undone';

export interface LevelingScenarioSummary {
  id: string;
  name: string;
  status: LevelingScenarioStatus;
  params: Record<string, unknown>;
  base_hash: string;
  created_by: string | null;
  created_at: string;
  applied_by: string | null;
  applied_at: string | null;
  undone_by: string | null;
  undone_at: string | null;
}

export interface LevelingScenarioDetail extends LevelingScenarioSummary {
  stale: boolean;
  can_apply: boolean;
  preview: LevelingPreview;
  changed_rows: number;
}

export const levelingRunApi = {
  preview: (body: LevelingRunRequest) =>
    apiPost<LevelingPreview, LevelingRunRequest>(`/v1/resources/portfolio/leveling/preview`, body),
  listScenarios: () =>
    apiGet<{ items: LevelingScenarioSummary[]; total: number }>(`/v1/resources/portfolio/leveling/scenarios`).then(
      (p) => p.items,
    ),
  getScenario: (id: string) =>
    apiGet<LevelingScenarioDetail>(`/v1/resources/portfolio/leveling/scenarios/${encodeURIComponent(id)}`),
  createScenario: (body: LevelingRunRequest & { name: string }) =>
    apiPost<LevelingScenarioDetail, LevelingRunRequest & { name: string }>(`/v1/resources/portfolio/leveling/scenarios`, body),
  applyScenario: (id: string) =>
    apiPost<LevelingScenarioDetail>(`/v1/resources/portfolio/leveling/scenarios/${encodeURIComponent(id)}/apply`, {}),
  undoScenario: (id: string) =>
    apiPost<LevelingScenarioDetail>(`/v1/resources/portfolio/leveling/scenarios/${encodeURIComponent(id)}/undo`, {}),
  deleteScenario: (id: string) => apiDelete(`/v1/resources/portfolio/leveling/scenarios/${encodeURIComponent(id)}`),
};

/** Stable refusal code from a levelling route (`stale`, `changed_since_apply`, `forbidden`...), if any. */
export function levelingErrorCode(err: unknown): string | null {
  if (!(err instanceof ApiError)) return null;
  const body = err.body as { detail?: { code?: unknown } } | null;
  const code = body?.detail?.code;
  return typeof code === 'string' ? code : null;
}
