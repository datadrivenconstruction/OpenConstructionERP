// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
// Agent rules: typed client for /api/v1/agent-rules/*.
import { apiDelete, apiGet, apiPatch, apiPost } from '@/shared/lib/api';

export type FieldType = 'text' | 'number' | 'date' | 'bool';
export type TriggerType = 'manual' | 'schedule' | 'event';

export interface FieldDef { key: string; label: string; type: FieldType }
export interface SourceDef {
  key: string;
  label: string;
  entity_type: string;
  read_permission: string;
  fields: FieldDef[];
  events: string[];
}
export interface OperatorDef { op: string; types: FieldType[]; needs_value: boolean }
export interface ActionDef { tool: string; label: string; fields: string[]; required: string[]; sources: string[] }

export interface Condition { field: string; op: string; value?: unknown }
export interface RuleAction { tool: string; args: Record<string, string | number | boolean> }
export interface Definition {
  trigger: { type: TriggerType; cron?: string | null; event?: string | null };
  source: string;
  match: 'all' | 'any';
  conditions: Condition[];
  actions: RuleAction[];
}
export interface Template { key: string; name: string; description: string; icon: string; definition: Definition }
export interface Catalog {
  sources: SourceDef[];
  operators: OperatorDef[];
  actions: ActionDef[];
  trigger_types: TriggerType[];
  match_modes: ('all' | 'any')[];
  templates: Template[];
}

export interface Rule {
  id: string;
  project_id: string;
  name: string;
  description: string;
  template_key: string | null;
  enabled: boolean;
  version: number;
  definition: Definition;
  trigger_type: TriggerType;
  trigger_event: string | null;
  next_run_at: string | null;
  last_run_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface ConditionTrace { field: string; op: string; expected: unknown; seen: unknown; held: boolean }
export interface RunProposal {
  tool: string;
  args: Record<string, unknown>;
  outcome: 'proposed' | 'would_propose' | 'already_proposed' | 'invalid';
  action_id?: string | null;
  title?: string;
  summary?: string | null;
  status?: string;
  error?: { code: string; message: string; field_errors?: Record<string, { message?: string }> };
}
export interface RunResult {
  entity_id: string;
  label: string | null;
  link: string | null;
  conditions: ConditionTrace[];
  /** The record's field values, for previews. */
  values?: Record<string, unknown>;
  proposals: RunProposal[];
}
export interface Run {
  id: string;
  rule_id: string;
  version: number;
  mode: 'live' | 'dry_run';
  trigger: string;
  status: 'ok' | 'refused' | 'failed' | 'rolled_back';
  window_days: number | null;
  scanned: number;
  matched: number;
  proposed: number;
  skipped: number;
  results: RunResult[];
  error: { code: string; message: string; params?: Record<string, unknown> } | null;
  created_at: string;
  finished_at: string | null;
  actions: { id: string; status: string; title: string; summary: string | null; action_type: string }[];
}
export interface Version { version: number; name: string; definition: Definition; note: string; created_at: string }
export interface RollbackReport {
  rejected: { action_id: string }[];
  reverted: { action_id: string }[];
  unchanged: { action_id: string; status: string }[];
  failed: { action_id: string; code: string; message: string }[];
}

export interface ListPage<T> { items: T[]; total: number; offset: number; limit: number }


export const agentRulesApi = {
  catalog: () => apiGet<Catalog>(`/v1/agent-rules/catalog`),
  list: (projectId: string) =>
    apiGet<ListPage<Rule>>(`/v1/agent-rules/?project_id=${encodeURIComponent(projectId)}&limit=200`).then((p) => p.items),
  create: (body: { project_id: string; name: string; description?: string; template_key?: string; definition?: Definition }) =>
    apiPost<Rule>(`/v1/agent-rules/`, body),
  update: (id: string, body: { name?: string; description?: string; definition?: Definition; note?: string }) =>
    apiPatch<Rule>(`/v1/agent-rules/${id}`, body),
  setEnabled: (id: string, enabled: boolean) => apiPost<Rule>(`/v1/agent-rules/${id}/enabled`, { enabled }),
  remove: (id: string) => apiDelete(`/v1/agent-rules/${id}`),
  versions: (id: string) => apiGet<ListPage<Version>>(`/v1/agent-rules/${id}/versions`).then((p) => p.items),
  restore: (id: string, version: number) => apiPost<Rule>(`/v1/agent-rules/${id}/versions/${version}/restore`, {}),
  run: (id: string, body: { dry_run: boolean; window_days?: number }) => apiPost<Run>(`/v1/agent-rules/${id}/run`, body),
  runs: (id: string) => apiGet<ListPage<Run>>(`/v1/agent-rules/${id}/runs`).then((p) => p.items),
  run_detail: (id: string, runId: string) => apiGet<Run>(`/v1/agent-rules/${id}/runs/${runId}`),
  rollback: (id: string, runId: string) => apiPost<RollbackReport>(`/v1/agent-rules/${id}/runs/${runId}/rollback`, {}),
};
