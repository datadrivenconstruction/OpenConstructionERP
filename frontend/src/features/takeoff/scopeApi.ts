// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// REST client of the scope list: what the takeoff must cover, who does it, and
// what is still open. State and quantity come from the server, which reads them
// from the measurements; nothing here can set them.

import { apiDelete, apiGet, apiPatch, apiPost } from '@/shared/lib/api';

export type ScopeResponsibility = 'own' | 'subcontract' | 'others' | 'excluded' | 'unresolved';
export type ScopeStatus = 'pending' | 'measured' | 'reviewed' | 'unresolved' | 'excluded';

export interface ScopeBoqOption {
  position_id: string;
  ordinal: string;
  description: string;
}

export interface ScopeItemInput {
  trade: string;
  zone: string;
  title: string;
  unit: string;
  responsibility: ScopeResponsibility;
  reason: string;
  package_id: string | null;
  measurement_group: string;
  boq_position_id: string | null;
}

export interface ScopeItem extends ScopeItemInput {
  id: string;
  status: ScopeStatus;
  /** Sum less openings, a decimal string; null while nothing is measured or units disagree. */
  quantity: string | null;
  measurement_count: number;
  foreign_units: string[];
  boq_lines: (ScopeBoqOption & { priced: boolean })[];
}

export interface ScopeFinding {
  rule: string;
  severity: 'error' | 'warning';
  code: 'pending' | 'unresolved' | 'unit_mismatch' | 'priced_but_by_others' | 'priced_but_excluded';
  item_id: string;
  params: Record<string, string>;
}

export interface ScopeList {
  items: ScopeItem[];
  progress: { total: number; in_scope: number; done: number; percent: number } & Record<ScopeStatus, number>;
  findings: ScopeFinding[];
  groups: string[];
  packages: { id: string; code: string; title: string }[];
  basis: 'none' | 'draft' | 'final';
}

export const scopeKeys = {
  list: (projectId: string) => ['takeoff-scope', projectId] as const,
  boqLines: (projectId: string, q: string) => ['takeoff-scope', projectId, 'boq-lines', q] as const,
};

export function fetchScope(projectId: string): Promise<ScopeList> {
  return apiGet<ScopeList>(`/v1/takeoff/scope/?project_id=${projectId}`);
}

export function searchScopeBoqLines(projectId: string, q: string): Promise<{ items: ScopeBoqOption[]; truncated: boolean }> {
  return apiGet<{ items: ScopeBoqOption[]; truncated: boolean }>(`/v1/takeoff/scope/boq-lines/?project_id=${projectId}&q=${encodeURIComponent(q)}`);
}

export function createScopeItem(projectId: string, body: ScopeItemInput): Promise<ScopeList> {
  return apiPost<ScopeList>(`/v1/takeoff/scope/`, { project_id: projectId, ...body });
}

export function updateScopeItem(itemId: string, body: ScopeItemInput): Promise<ScopeList> {
  return apiPatch<ScopeList>(`/v1/takeoff/scope/${itemId}/`, body);
}

export function deleteScopeItem(itemId: string): Promise<void> {
  return apiDelete(`/v1/takeoff/scope/${itemId}/`);
}

export function copyScopeExclusions(projectId: string): Promise<{ copied: number }> {
  return apiPost<{ copied: number }>(`/v1/takeoff/scope/copy-exclusions/?project_id=${projectId}`, {});
}
