// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * API helpers for Site Notices (/v1/site-notices/).
 *
 * A notice gathers remarks from the NCR, inspection, punch and supervision
 * registers, prints them with a country preset, and tracks the contractor's
 * reply and the verifier's close remark by remark.
 */

import {
  API_BASE,
  apiDelete,
  apiGet,
  apiPatch,
  apiPost,
  downloadWithAuth,
  extractErrorMessageFromBody,
  fetchWithAuth,
} from '@/shared/lib/api';

export type NoticeKind = 'site_instruction' | 'nonconformance_notice' | 'stop_work_order' | 'defect_notice';
export type NoticeStatus = 'draft' | 'issued' | 'responded' | 'escalated' | 'closed' | 'withdrawn';
export type RemarkSource = 'ncr' | 'inspection' | 'punch_item' | 'supervision_entry' | 'manual';
export type RemarkStatus = 'open' | 'responded' | 'verified';

export const NOTICE_KINDS: NoticeKind[] = [
  'site_instruction',
  'nonconformance_notice',
  'stop_work_order',
  'defect_notice',
];
export const NOTICE_STATUSES: NoticeStatus[] = ['draft', 'issued', 'responded', 'escalated', 'closed', 'withdrawn'];
export const PRESET_CODES = ['ISO', 'UK', 'DE', 'FR', 'US', 'RU', 'KZ', 'AE', 'CUSTOM'] as const;

export interface EvidencePhoto {
  document_id: string;
  filename?: string;
  caption?: string;
  sha256?: string;
  received_at?: string;
}

export interface Remark {
  id: string;
  notice_id: string;
  ordinal: number;
  source_type: RemarkSource;
  source_id: string | null;
  source_label: string;
  description: string;
  location: string;
  norm_ref: string;
  norm_clause_id: string | null;
  norm_source: 'free' | 'registry';
  required_action: string;
  due_date: string | null;
  status: RemarkStatus;
  response_text: string | null;
  responded_at: string | null;
  evidence: EvidencePhoto[];
  verified_at: string | null;
  verified_by: string | null;
  verifier_comment: string | null;
  rejection_count: number;
  is_overdue: boolean;
}

export interface Notice {
  id: string;
  project_id: string;
  notice_number: string | null;
  kind: NoticeKind;
  preset: string;
  language: string;
  status: NoticeStatus;
  subject: string;
  recipient_name: string;
  recipient_email: string | null;
  sender_name: string;
  require_photo_evidence: boolean;
  response_due_date: string | null;
  issued_at: string | null;
  document_id: string | null;
  docx_document_id: string | null;
  cde_container_id: string | null;
  transmittal_id: string | null;
  response_text: string | null;
  escalation_level: number;
  closed_at: string | null;
  created_at: string;
  updated_at: string;
  is_overdue: boolean;
  open_remarks: number;
  remarks: Remark[];
  validation_warnings?: { rule_id: string; message: string }[];
}

export interface Candidate {
  source_type: RemarkSource;
  source_id: string;
  source_label: string;
  description: string;
  location: string;
  norm_ref: string;
  required_action: string;
  due_date: string | null;
  in_notices: string[];
}

export interface RemarkInput {
  source_type: RemarkSource;
  source_id?: string | null;
  description?: string;
  location?: string;
  norm_ref?: string;
  norm_clause_id?: string | null;
  required_action?: string;
  due_date?: string | null;
}

export interface NoticeCreateBody {
  project_id: string;
  kind: NoticeKind;
  preset?: string | null;
  language?: string | null;
  subject: string;
  recipient_name: string;
  recipient_email?: string | null;
  require_photo_evidence?: boolean | null;
  remarks: RemarkInput[];
}

export interface IssueProblem {
  code: 'no_remarks' | 'no_recipient' | 'no_due_date' | 'missing_field';
  field?: string;
  remark?: number;
}

export interface NoticeStats {
  open: number;
  overdue: number;
  closed: number;
  avg_days_to_close: number | null;
  by_contractor: {
    contractor: string;
    open: number;
    overdue: number;
    closed: number;
    avg_days_to_close: number | null;
  }[];
}

export interface NormCitation {
  clause_id: string;
  reference: string;
  title: string;
  document_code: string;
}

const BASE = '/v1/site-notices';

export function listNotices(params: {
  project_id?: string;
  status?: string;
  kind?: string;
  source_type?: string;
  source_id?: string;
}): Promise<{ items: Notice[]; total: number }> {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v) q.set(k, v);
  return apiGet(`${BASE}/?${q.toString()}`);
}

export const getNotice = (id: string): Promise<Notice> => apiGet(`${BASE}/${id}`);

export const noticeStats = (projectId?: string): Promise<NoticeStats> =>
  apiGet(`${BASE}/stats${projectId ? `?project_id=${projectId}` : ''}`);

export async function listCandidates(projectId: string, sourceType: RemarkSource, ids?: string[]): Promise<Candidate[]> {
  const q = new URLSearchParams({ project_id: projectId, source_type: sourceType });
  if (ids && ids.length) q.set('ids', ids.join(','));
  const page = await apiGet<{ items: Candidate[] }>(`${BASE}/candidates?${q.toString()}`);
  return page.items;
}

export const createNotice = (body: NoticeCreateBody): Promise<Notice> => apiPost(`${BASE}/`, body);

export const updateNotice = (id: string, body: Partial<NoticeCreateBody>): Promise<Notice> =>
  apiPatch(`${BASE}/${id}`, body);

export const deleteNotice = (id: string): Promise<void> => apiDelete(`${BASE}/${id}`);

export type RemarkPatch = Partial<Pick<RemarkInput, 'description' | 'location' | 'norm_ref' | 'norm_clause_id' | 'required_action' | 'due_date'>>;

export const addRemark = (id: string, body: RemarkInput): Promise<Notice> => apiPost(`${BASE}/${id}/remarks`, body);

export const updateRemark = (id: string, remarkId: string, body: RemarkPatch): Promise<Notice> =>
  apiPatch(`${BASE}/${id}/remarks/${remarkId}`, body);

export const deleteRemark = (id: string, remarkId: string): Promise<Notice> =>
  apiDelete<Notice>(`${BASE}/${id}/remarks/${remarkId}`);

export const issueProblems = (id: string): Promise<{ problems: IssueProblem[] }> =>
  apiGet(`${BASE}/${id}/problems`);

export const issueNotice = (id: string): Promise<Notice> => apiPost(`${BASE}/${id}/issue`, {});

export const withdrawNotice = (id: string, reason?: string): Promise<Notice> =>
  apiPost(`${BASE}/${id}/withdraw`, { reason: reason ?? null });

export const escalateNotice = (id: string, reason?: string): Promise<Notice> =>
  apiPost(`${BASE}/${id}/escalate`, { reason: reason ?? null });

export const respondNotice = (
  id: string,
  body: { response_text?: string | null; remarks: { remark_id: string; response_text: string }[] },
): Promise<Notice> => apiPost(`${BASE}/${id}/respond`, body);

export const verifyRemark = (
  id: string,
  remarkId: string,
  body: { accepted: boolean; comment?: string | null },
): Promise<Notice> => apiPost(`${BASE}/${id}/remarks/${remarkId}/verify`, body);

export async function uploadEvidence(id: string, remarkId: string, file: File, caption?: string): Promise<Notice> {
  const form = new FormData();
  form.append('file', file);
  if (caption) form.append('caption', caption);
  const res = await fetchWithAuth(`${API_BASE}${BASE}/${id}/remarks/${remarkId}/evidence`, {
    method: 'POST',
    body: form,
  });
  const body = await res.json().catch(() => null);
  if (!res.ok) throw new Error(extractErrorMessageFromBody(body) ?? `HTTP ${res.status}`);
  return body as Notice;
}

export function fileUrl(id: string, fmt: 'pdf' | 'docx'): string {
  return `${API_BASE}${BASE}/${id}/file.${fmt}`;
}

export function downloadNotice(notice: Pick<Notice, 'id' | 'kind' | 'notice_number'>, fmt: 'pdf' | 'docx') {
  return downloadWithAuth(fileUrl(notice.id, fmt), `${notice.kind}-${notice.notice_number ?? 'draft'}.${fmt}`);
}

export const searchNorms = (q: string, country?: string): Promise<{ available: boolean; items: NormCitation[] }> =>
  apiGet(`${BASE}/norms/search?q=${encodeURIComponent(q)}${country ? `&country=${country}` : ''}`);

/** First problem as a translatable key + default text, for the issue button tooltip. */
export function problemKey(p: IssueProblem): { key: string; def: string } {
  switch (p.code) {
    case 'no_remarks':
      return { key: 'site_notices.problem.no_remarks', def: 'Add at least one remark' };
    case 'no_recipient':
      return { key: 'site_notices.problem.no_recipient', def: 'Name the recipient' };
    case 'no_due_date':
      return { key: 'site_notices.problem.no_due_date', def: 'Every remark needs a due date' };
    default:
      return { key: 'site_notices.problem.missing_field', def: 'A remark misses a field the preset requires' };
  }
}

// ── Draft from photos ───────────────────────────────────────────────────

export type PhotoDraftField = 'description' | 'remark' | 'location' | 'norm';
export type PhotoDraftAction = 'accept' | 'edit' | 'reject';

export interface PhotoDraftSuggestion {
  id: string;
  field: PhotoDraftField;
  /** description/location: {text}; remark: {category, description, required_action, location}; norm: {clause_id, citation, title}. */
  value: Record<string, string | null>;
  confidence: number;
  source: 'ai' | 'rules' | 'metadata' | 'registry' | null;
  status: string;
}

export interface PhotoDraftProposal {
  batch: string;
  project_id: string;
  preset: string;
  kind: NoticeKind;
  source: 'ai' | 'rules';
  provider: string | null;
  photo_ids: string[];
  walk_point_ids: string[];
  items: PhotoDraftSuggestion[];
}

export interface PhotoDraftDecision {
  suggestion_id: string;
  action: PhotoDraftAction;
  value?: Record<string, string>;
}

export const suggestFromPhotos = (body: {
  project_id: string;
  photo_ids?: string[];
  walk_point_ids?: string[];
  kind?: NoticeKind;
  preset?: string | null;
}): Promise<PhotoDraftProposal> => apiPost(`${BASE}/photo-draft/suggest`, body);

export const confirmPhotoDraft = (body: {
  project_id: string;
  batch: string;
  decisions: PhotoDraftDecision[];
  kind?: NoticeKind;
  subject?: string;
  recipient_name?: string;
}): Promise<Notice> => apiPost(`${BASE}/photo-draft/confirm`, body);

/**
 * Decisions sent on confirm: an accepted item whose text was changed becomes an
 * edit; anything not accepted is rejected.
 */
export function buildDecisions(
  items: PhotoDraftSuggestion[],
  state: Record<string, { action: PhotoDraftAction; value: Record<string, string> }>,
): PhotoDraftDecision[] {
  return items.map((item) => {
    const s = state[item.id];
    if (!s || s.action === 'reject') return { suggestion_id: item.id, action: 'reject' };
    const changed = Object.entries(s.value).some(([k, v]) => (item.value[k] ?? '') !== v);
    return changed
      ? { suggestion_id: item.id, action: 'edit', value: s.value }
      : { suggestion_id: item.id, action: 'accept' };
  });
}
