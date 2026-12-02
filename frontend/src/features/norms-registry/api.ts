// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * API helpers for the building codes and norms registry, backed by
 * /api/v1/norms-registry/ (backend/app/modules/norms_registry/router.py).
 */

import { apiDelete, apiGet, apiPatch, apiPost, apiPut, fetchWithAuth } from '@/shared/lib/api';

const BASE = '/v1/norms-registry';

export type DocumentStatus = 'current' | 'superseded' | 'withdrawn';
export type LicenceMode = 'full_text' | 'summary' | 'reference';

export interface NormDocument {
  id: string;
  country: string;
  jurisdiction: string;
  issuing_body: string;
  code: string;
  title: string;
  edition: string;
  effective_from: string | null;
  effective_to: string | null;
  status: DocumentStatus;
  superseded_by_id: string | null;
  language: string;
  licence_mode: LicenceMode;
  licence_note: string;
  source_url: string;
  disciplines: string[];
  preset_key: string | null;
  verification: string;
  is_shared: boolean;
  clause_count: number;
}

export interface ClauseNode {
  id: string;
  parent_id: string | null;
  number: string;
  title: string;
  depth: number;
  discipline: string;
  has_text: boolean;
}

export interface Clause {
  id: string;
  document_id: string;
  parent_id: string | null;
  number: string;
  title: string;
  text: string | null;
  summary: string | null;
  discipline: string;
  tags: string[];
  citation: string;
  deep_link: string;
  document_code: string;
  document_title: string;
  document_status: DocumentStatus;
  country: string;
}

export interface SearchHit {
  clause_id: string;
  document_id: string;
  number: string;
  title: string;
  highlight: string;
  rank: number;
  citation: string;
  deep_link: string;
  document_code: string;
  document_title: string;
  document_status: DocumentStatus;
  country: string;
  discipline: string;
  match: 'number' | 'number_child' | 'number_similar' | 'text';
}

export interface SearchResponse {
  query: string;
  items: SearchHit[];
  total: number;
  trigram: boolean;
}

export interface SearchParams {
  q: string;
  country?: string;
  discipline?: string;
  current_only?: boolean;
  project_id?: string;
  k?: number;
}

export interface Selection {
  id?: string;
  kind: 'country' | 'document';
  country: string;
  jurisdiction: string;
  document_id: string | null;
  mode: 'include' | 'exclude';
}

export interface Applicability {
  project_id: string;
  project_country: string | null;
  selections: Selection[];
  documents: NormDocument[];
  suggested_countries: string[];
}

export interface Finding {
  rule_id: string;
  severity: string;
  message: string;
  suggestion: string | null;
  element_ref: string | null;
}

export interface ValidationReport {
  project_id: string;
  status: 'passed' | 'warnings' | 'errors';
  findings: Finding[];
}

export interface ClauseLink {
  id: string;
  clause_id: string;
  target_kind: string;
  target_id: string;
  project_id: string | null;
  relation: string;
  note: string;
  clause: Clause;
}

export interface Preset {
  key: string;
  label: string;
  countries: string[];
  document_count: number;
  clause_count: number;
  licence_note: string;
  installed: boolean;
}

export interface ImportResult {
  documents_created: number;
  documents_skipped: number;
  clauses_created: number;
  document_ids: string[];
}

export interface DraftClause {
  number: string;
  title: string;
  text: string;
  confidence: number;
  page: number;
  parent_number: string | null;
  reasons: string[];
}

export interface DocumentMeta {
  country: string;
  code: string;
  title: string;
  edition: string;
  language: string;
  licence_mode: LicenceMode;
  issuing_body?: string;
  status?: DocumentStatus;
}

export interface ImportDraft {
  id: string;
  source_filename: string;
  payload: { document: DocumentMeta; clauses: DraftClause[]; page_count: number };
  confidence: number;
  engine: string;
  status: 'pending' | 'accepted' | 'rejected';
  applied_record_id: string | null;
  created_at: string | null;
}

export interface Stats {
  documents: number;
  clauses: number;
  countries: number;
  superseded: number;
  links: number;
  pending_drafts: number;
}

function query(params: object): string {
  const qs = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== null && value !== '') qs.set(key, String(value));
  }
  const s = qs.toString();
  return s ? `?${s}` : '';
}

async function upload<T>(path: string, file: File, document?: DocumentMeta): Promise<T> {
  const form = new FormData();
  form.append('file', file);
  if (document) form.append('document', JSON.stringify(document));
  const res = await fetchWithAuth(`/api${path}`, { method: 'POST', body: form });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(typeof body?.detail === 'string' ? body.detail : 'upload_failed');
  return body as T;
}

export const normsApi = {
  stats: () => apiGet<Stats>(`${BASE}/stats`),
  presets: () => apiGet<Preset[]>(`${BASE}/presets`),
  installPreset: (key: string) => apiPost<ImportResult>(`${BASE}/presets/${encodeURIComponent(key)}/install`, {}),
  documents: (params: { country?: string; status?: string; q?: string } = {}) =>
    apiGet<{ items: NormDocument[]; total: number }>(`${BASE}/documents${query(params)}`),
  document: (id: string) => apiGet<NormDocument>(`${BASE}/documents/${id}`),
  updateDocument: (id: string, data: Partial<NormDocument>) =>
    apiPatch<NormDocument>(`${BASE}/documents/${id}`, data),
  clauses: (documentId: string) => apiGet<ClauseNode[]>(`${BASE}/documents/${documentId}/clauses`),
  clause: (id: string) => apiGet<Clause>(`${BASE}/clauses/${id}`),
  search: (params: SearchParams) => apiGet<SearchResponse>(`${BASE}/search${query(params)}`),
  importPackFile: (file: File, document?: DocumentMeta) =>
    upload<ImportResult>(`${BASE}/import/pack-file`, file, document),
  importFile: (file: File, document: DocumentMeta) =>
    upload<ImportDraft>(`${BASE}/import/file`, file, document),
  drafts: (status = 'pending') => apiGet<{ items: ImportDraft[] }>(`${BASE}/drafts${query({ status })}`).then((r) => r.items),
  reviewDraft: (id: string, decision: 'accepted' | 'rejected', document?: DocumentMeta & { clauses: object[] }) =>
    apiPost<ImportDraft>(`${BASE}/drafts/${id}/review`, { decision, document }),
  applicability: (projectId: string) => apiGet<Applicability>(`${BASE}/projects/${projectId}/applicability`),
  setApplicability: (projectId: string, selections: Selection[]) =>
    apiPut<Applicability>(`${BASE}/projects/${projectId}/applicability`, { selections }),
  validation: (projectId: string) => apiGet<ValidationReport>(`${BASE}/projects/${projectId}/validation`),
  links: (params: { target_kind?: string; target_id?: string; project_id?: string }) =>
    apiGet<{ items: ClauseLink[] }>(`${BASE}/links${query(params)}`).then((r) => r.items),
  createLink: (data: { clause_id: string; target_kind: string; target_id: string; project_id?: string | null }) =>
    apiPost<ClauseLink>(`${BASE}/links`, data),
  deleteLink: (id: string) => apiDelete(`${BASE}/links/${id}`),
};

export const MARK_START = '\u0002';
export const MARK_STOP = '\u0003';

/** Split a server highlight into plain and matched runs; never parsed as HTML. */
export function highlightParts(text: string): { text: string; mark: boolean }[] {
  const parts: { text: string; mark: boolean }[] = [];
  let rest = text || '';
  while (rest) {
    const start = rest.indexOf(MARK_START);
    if (start < 0) {
      parts.push({ text: rest, mark: false });
      break;
    }
    if (start > 0) parts.push({ text: rest.slice(0, start), mark: false });
    const stop = rest.indexOf(MARK_STOP, start + 1);
    const end = stop < 0 ? rest.length : stop;
    parts.push({ text: rest.slice(start + 1, end), mark: true });
    rest = stop < 0 ? '' : rest.slice(stop + 1);
  }
  return parts.filter((p) => p.text);
}

export function deepLinkTo(documentId: string, clauseId?: string): string {
  return `/norms-registry?document=${documentId}${clauseId ? `&clause=${clauseId}` : ''}`;
}
