// DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// Issues register API: the server-side union behind the Issue Hub, its saved
// views, export, guest links and the public guest routes.

import { apiDelete, apiGet, apiPatch, apiPost } from '@/shared/lib/api';
import type { IssuePriority, IssueSource, IssueStatusBucket, IssueSortKey } from './issueSources';

export interface IssueStaleness {
  raised_label: string | null;
  current_label: string | null;
  current_document_id: string | null;
  is_stale: boolean;
}

export interface IssueRegisterRow {
  id: string;
  raw_id: string;
  source: IssueSource;
  title: string;
  reference: string | null;
  status: IssueStatusBucket;
  raw_status: string;
  priority: IssuePriority;
  assignee: string | null;
  assignee_name: string | null;
  company: string | null;
  raised_by: string | null;
  raised_by_name: string | null;
  due_date: string | null;
  created_at: string | null;
  closed_at: string | null;
  is_overdue: boolean;
  document_id: string | null;
  file_version_id: string | null;
  location: string | null;
  deep_link: string;
  staleness: IssueStaleness | null;
  guest_responses: number;
}

export interface IssueCounts {
  total: number;
  by_source: Partial<Record<IssueSource, number>>;
  by_status: Partial<Record<IssueStatusBucket, number>>;
  by_priority: Partial<Record<IssuePriority, number>>;
  overdue: number;
  due_this_week: number;
  assigned_to_me: number;
  issued_by_me: number;
  unassigned: number;
  stale: number | null;
}

export interface RegisterSourceState {
  source: IssueSource;
  status: 'ok' | 'error' | 'disabled';
  count: number;
  truncated: boolean;
}

export interface IssueListResponse {
  items: IssueRegisterRow[];
  total: number;
  offset: number;
  limit: number;
  counts: IssueCounts;
  sources: RegisterSourceState[];
  week_start: string;
  week_end: string;
  as_of: string;
}

/** Every register filter. Saved views and guest links store this shape. */
export interface IssueFilters {
  sources?: IssueSource[];
  statuses?: IssueStatusBucket[];
  priorities?: IssuePriority[];
  assignee?: string;
  company?: string;
  assigned_to_me?: boolean;
  issued_by_me?: boolean;
  my_team?: boolean;
  overdue?: boolean;
  due_this_week?: boolean;
  document_id?: string;
  file_version_id?: string;
  location?: string;
  q?: string;
  stale_only?: boolean;
}

/** Query string for `GET /v1/issues/`; empty and false values are left out. */
export function filtersToQuery(
  projectId: string,
  f: IssueFilters,
  extra: { sort?: IssueSortKey; offset?: number; limit?: number } = {},
): string {
  const p = new URLSearchParams({ project_id: projectId });
  for (const s of f.sources ?? []) p.append('source', s);
  for (const s of f.statuses ?? []) p.append('status', s);
  for (const s of f.priorities ?? []) p.append('priority', s);
  const flags = ['assigned_to_me', 'issued_by_me', 'my_team', 'overdue', 'due_this_week', 'stale_only'] as const;
  for (const k of flags) if (f[k]) p.set(k, 'true');
  const texts = ['assignee', 'company', 'document_id', 'file_version_id', 'location', 'q'] as const;
  for (const k of texts) {
    const v = f[k]?.trim();
    if (v) p.set(k, v);
  }
  if (extra.sort) p.set('sort', extra.sort);
  if (extra.offset) p.set('offset', String(extra.offset));
  if (extra.limit) p.set('limit', String(extra.limit));
  return p.toString();
}

export function fetchIssueRegister(
  projectId: string,
  filters: IssueFilters,
  opts: { sort?: IssueSortKey; offset?: number; limit?: number } = {},
): Promise<IssueListResponse> {
  return apiGet<IssueListResponse>(`/v1/issues/?${filtersToQuery(projectId, filters, opts)}`);
}

export interface SourceKpi {
  open: number;
  overdue: number;
  closed: number;
  avg_days_to_close: number | null;
}

export interface IssueKpis extends SourceKpi {
  by_source: Record<string, SourceKpi>;
  by_company: Record<string, SourceKpi>;
  as_of: string;
}

export const fetchIssueKpis = (projectId: string) =>
  apiGet<IssueKpis>(`/v1/issues/kpis/?project_id=${encodeURIComponent(projectId)}`);

/* --- saved views ---------------------------------------------------------- */

export interface SavedView {
  id: string;
  project_id: string;
  owner_id: string;
  name: string;
  filters: IssueFilters;
  sort: IssueSortKey;
  is_shared: boolean;
  is_mine: boolean;
}

export const fetchSavedViews = (projectId: string) =>
  apiGet<SavedView[]>(`/v1/issues/views/?project_id=${encodeURIComponent(projectId)}`);

export const createSavedView = (body: {
  project_id: string;
  name: string;
  filters: IssueFilters;
  sort: IssueSortKey;
  is_shared: boolean;
}) => apiPost<SavedView>('/v1/issues/views/', body);

export const updateSavedView = (id: string, body: Partial<Omit<SavedView, 'id'>>) =>
  apiPatch<SavedView>(`/v1/issues/views/${id}/`, body);

export const deleteSavedView = (id: string) => apiDelete(`/v1/issues/views/${id}/`);

/* --- export --------------------------------------------------------------- */

export interface ExportResult {
  document_id: string;
  name: string;
  rows: number;
  download_url: string;
}

export const exportRegister = (body: {
  project_id: string;
  format: 'xlsx' | 'pdf';
  filters: IssueFilters;
  sort: IssueSortKey;
  view_id?: string;
}) => apiPost<ExportResult>('/v1/issues/export/', body);

/* --- guest links (team side) ---------------------------------------------- */

export type SharePermission = 'view' | 'comment' | 'respond';

export interface IssueShareLink {
  id: string;
  scope: string;
  permission: SharePermission;
  label: string | null;
  saved_view_id: string | null;
  has_password: boolean;
  expires_at: string | null;
  revoked: boolean;
  created_at: string;
  last_accessed_at: string | null;
  access_count: number;
  public_url: string;
}

export interface ShareLinkEvent {
  id: string;
  action: string;
  target_kind: string | null;
  target_id: string | null;
  guest_name: string | null;
  guest_email: string | null;
  created_at: string;
}

export const createIssueShare = (body: {
  project_id: string;
  view_id?: string;
  filters?: IssueFilters;
  permission: SharePermission;
  expires_in_days?: number;
  password?: string;
  label?: string;
}) => apiPost<IssueShareLink>('/v1/issues/share-links/', body);

export const fetchIssueShares = (projectId: string) =>
  apiGet<{ items: IssueShareLink[] }>(`/v1/issues/share-links/?project_id=${encodeURIComponent(projectId)}`).then(
    (r) => r.items,
  );

export const revokeIssueShare = (id: string) => apiDelete(`/v1/issues/share-links/${id}/`);

export const fetchIssueShareEvents = (id: string) =>
  apiGet<{ items: ShareLinkEvent[] }>(`/v1/issues/share-links/${id}/events/`).then((r) => r.items);

/* --- guest routes (public, no session) ------------------------------------ */

export interface GuestLinkInfo {
  scope: string;
  permission: SharePermission;
  label: string | null;
  requires_password: boolean;
  expired: boolean;
  project_name: string | null;
}

export interface GuestResponse {
  id: string;
  kind: 'comment' | 'response';
  guest_name: string;
  guest_company: string | null;
  body: string;
  created_at: string;
}

export interface GuestIssue {
  id: string;
  source: IssueSource;
  title: string;
  reference: string | null;
  status: IssueStatusBucket;
  priority: IssuePriority;
  due_date: string | null;
  is_overdue: boolean;
  location: string | null;
  staleness: IssueStaleness | null;
  responses: GuestResponse[];
}

export interface GuestIssueList {
  permission: SharePermission;
  label: string | null;
  items: GuestIssue[];
  total: number;
}

const enc = encodeURIComponent;

/** Guest calls use plain fetch: a 401 means "wrong password", never "log the session out". */
async function publicCall<T>(path: string, body?: unknown): Promise<T> {
  const res = await fetch(`/api${path}`, {
    method: body === undefined ? 'GET' : 'POST',
    headers: { Accept: 'application/json', ...(body === undefined ? {} : { 'Content-Type': 'application/json' }) },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (res.status === 401) throw new Error('UNAUTHORIZED');
  if (res.status === 403) throw new Error('FORBIDDEN');
  if (res.status === 404) throw new Error('NOT_FOUND');
  if (!res.ok) throw new Error(`HTTP_${res.status}`);
  return (await res.json()) as T;
}

export const fetchGuestLinkInfo = (token: string) =>
  publicCall<GuestLinkInfo>(`/v1/issues/public/${enc(token)}/`);

export const fetchGuestIssues = (token: string, password?: string) =>
  publicCall<GuestIssueList>(`/v1/issues/public/${enc(token)}/issues/`, { password: password || null });

export const postGuestResponse = (
  token: string,
  issueId: string,
  body: { password?: string; guest_name: string; guest_email: string; guest_company?: string; body: string },
) => publicCall<GuestResponse>(`/v1/issues/public/${enc(token)}/issues/${enc(issueId)}/responses/`, body);
