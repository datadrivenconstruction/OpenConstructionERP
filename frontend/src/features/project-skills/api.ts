// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
// Project skills: typed client for /api/v1/project-skills/*.

import { apiDelete, apiGet, apiPatch, apiPost } from '@/shared/lib/api';

export const SKILL_KINDS = [
  'naming',
  'sheet_set',
  'status_codes',
  'approval_stages',
  'procedure',
  'house_style',
  'norms',
  'custom',
] as const;
export type SkillKind = (typeof SKILL_KINDS)[number];

export interface SkillExample {
  value: string;
  valid: boolean;
  note?: string;
}

export interface ProjectSkill {
  id: string;
  project_id: string;
  key: string;
  kind: SkillKind;
  title: string;
  rule: Record<string, unknown>;
  instructions: string;
  examples: SkillExample[];
  tags: string[];
  priority: number;
  is_active: boolean;
  version: number;
  source: string;
  updated_at: string | null;
}

export interface SkillVersion {
  id: string;
  version: number;
  snapshot: Record<string, unknown>;
  changed_by: string | null;
  change_note: string;
  created_at: string | null;
}

export interface SkillDraft {
  key: string;
  kind: SkillKind;
  title: string;
  rule: Record<string, unknown>;
  instructions: string;
  examples: SkillExample[];
  priority: number;
  is_active: boolean;
}

export interface TryResult {
  kind: string;
  ok?: boolean;
  configured?: boolean;
  complete?: boolean;
  violations?: { field: string; value: string; code: string; allowed?: string[]; pattern?: string }[];
  suggestion?: string;
  missing?: string[];
  allowed?: string[];
  norms?: { code: string; title?: string }[];
}

export interface Preset {
  key: string;
  name: string;
  skills: { key: string; title: string }[];
}


export const projectSkillsApi = {
  list: (projectId: string) =>
    apiGet<{ items: ProjectSkill[]; total: number; providers: string[] }>(
      `/v1/project-skills/?project_id=${encodeURIComponent(projectId)}`,
    ),
  presets: () => apiGet<{ items: Preset[] }>(`/v1/project-skills/presets`).then((r) => r.items),
  seed: (projectId: string, preset: string | null, overwrite = false) =>
    apiPost<{ preset: string; created: string[]; updated: string[]; skipped: string[] }>(`/v1/project-skills/seed`, {
      project_id: projectId,
      preset,
      overwrite,
    }),
  create: (projectId: string, draft: SkillDraft) =>
    apiPost<ProjectSkill>(`/v1/project-skills/`, { project_id: projectId, ...draft }),
  update: (id: string, draft: Partial<SkillDraft> & { change_note?: string }) =>
    apiPatch<ProjectSkill>(`/v1/project-skills/${id}`, draft),
  remove: (id: string) => apiDelete(`/v1/project-skills/${id}`),
  versions: (id: string) => apiGet<{ items: SkillVersion[] }>(`/v1/project-skills/${id}/versions`).then((r) => r.items),
  tryRule: (draft: Pick<SkillDraft, 'kind' | 'rule'>, sample: string, state?: string) =>
    apiPost<TryResult>(`/v1/project-skills/try`, { skill: draft, sample, state: state || null }),
  context: (projectId: string, q: string) =>
    apiGet<{ budget_tokens: number; estimated_tokens: number; context: string }>(
      `/v1/project-skills/context?project_id=${encodeURIComponent(projectId)}&q=${encodeURIComponent(q)}`,
    ),
};

/** Parse the rule editor's JSON; null when it is not a JSON object. */
export function parseRule(text: string): Record<string, unknown> | null {
  try {
    const v: unknown = JSON.parse(text || '{}');
    return v && typeof v === 'object' && !Array.isArray(v) ? (v as Record<string, unknown>) : null;
  } catch {
    return null;
  }
}

/** Rule as shown in the editor: internal fields (reference, template status) are kept but sorted last. */
export function ruleToText(rule: Record<string, unknown>): string {
  const entries = Object.entries(rule ?? {}).sort(([a], [b]) => Number(a.startsWith('_')) - Number(b.startsWith('_')));
  return JSON.stringify(Object.fromEntries(entries), null, 2);
}

/** Did the sample pass? Sheet sets answer with ``complete``, the other checks with ``ok``. */
export function tryPassed(r: TryResult): boolean {
  return r.complete ?? r.ok ?? true;
}
