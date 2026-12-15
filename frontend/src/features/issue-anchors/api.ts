// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Issue location anchors - API client.
 *
 * An anchor says where an issue is: a point (and optional region) on one page
 * of a sheet revision, and/or elements of a BIM model with the camera the issue
 * was raised from. The backend stores it on RFIs, NCRs, punch items,
 * inspections, tasks and BCF topics alike (`/api/v1/issue-anchors`).
 */

import { apiDelete, apiGet, apiPost, apiPut } from '@/shared/lib/api';

export type AnchorKind = 'rfi' | 'ncr' | 'punch' | 'inspection' | 'task' | 'bcf' | 'interface';

export interface Vec3 {
  x: number;
  y: number;
  z: number;
}

export interface SheetAnchor {
  document_id: string;
  file_version_id?: string | null;
  page: number;
  x: number;
  y: number;
  region?: number[][] | null;
  page_width?: number | null;
  page_height?: number | null;
  revision_code?: string | null;
}

export interface ModelAnchor {
  bim_model_id: string;
  element_stable_ids: string[];
  camera?: { position: Vec3; target: Vec3 } | null;
}

export interface LocationAnchor {
  sheet?: SheetAnchor | null;
  model?: ModelAnchor | null;
  markup_id?: string | null;
  origin?: 'sheet_click' | 'markup' | 'model_selection' | 'manual';
}

export interface AnchorProblem {
  code: string;
  message: string;
  severity: 'error' | 'warning';
}

export interface AnchorResolution {
  ok: boolean;
  problems: AnchorProblem[];
  document_exists: boolean | null;
  version_exists: boolean | null;
  current_document_id: string | null;
  current_revision_code: string | null;
  model_exists: boolean | null;
  missing_element_ids: string[];
  element_ids: string[];
  centre: Vec3 | null;
}

export type StatusBucket = 'open' | 'closed';

export interface AnchoredRecord {
  kind: AnchorKind;
  id: string;
  project_id: string;
  number: string | null;
  title: string;
  status: string | null;
  status_bucket: StatusBucket;
  anchor: LocationAnchor | null;
  resolution: AnchorResolution | null;
  record_link: string;
  sheet_link: string | null;
  model_link: string | null;
}

export interface ModelMarker {
  kind: AnchorKind;
  id: string;
  number: string | null;
  title: string;
  status: string | null;
  status_bucket: StatusBucket;
  centre: Vec3 | null;
  element_ids: string[];
  missing_element_ids: string[];
  camera: { position: Vec3; target: Vec3 } | null;
  record_link: string;
  sheet_link?: string | null;
}

export interface ModelMarkersResponse {
  bim_model_id: string;
  markers: ModelMarker[];
}

export interface AnchoredIssueCreate {
  kind: AnchorKind;
  title: string;
  description?: string;
  priority?: string | null;
  assigned_to?: string | null;
  due_date?: string | null;
  fields?: Record<string, unknown>;
  anchor: LocationAnchor;
}

export interface MarkupIssueCreate {
  kind: AnchorKind;
  title?: string | null;
  description?: string | null;
  priority?: string | null;
  fields?: Record<string, unknown>;
  sheet?: SheetAnchor | null;
}


export function createAnchoredIssue(projectId: string, body: AnchoredIssueCreate): Promise<AnchoredRecord> {
  return apiPost<AnchoredRecord, AnchoredIssueCreate>(`/v1/issue-anchors/projects/${projectId}/issues/`, body);
}

export function createIssueFromMarkup(markupId: string, body: MarkupIssueCreate): Promise<AnchoredRecord> {
  return apiPost<AnchoredRecord, MarkupIssueCreate>(`/v1/issue-anchors/markups/${markupId}/issues/`, body);
}

export function fetchRecordAnchor(kind: AnchorKind, id: string): Promise<AnchoredRecord> {
  return apiGet<AnchoredRecord>(`/v1/issue-anchors/records/${kind}/${encodeURIComponent(id)}`);
}

export function setRecordAnchor(kind: AnchorKind, id: string, anchor: LocationAnchor): Promise<AnchoredRecord> {
  return apiPut<AnchoredRecord, LocationAnchor>(`/v1/issue-anchors/records/${kind}/${encodeURIComponent(id)}`, anchor);
}

export function clearRecordAnchor(kind: AnchorKind, id: string): Promise<void> {
  return apiDelete(`/v1/issue-anchors/records/${kind}/${encodeURIComponent(id)}`);
}

export function fetchModelMarkers(
  modelId: string,
  opts: { kinds?: AnchorKind[]; state?: 'open' | 'closed' | 'all' } = {},
): Promise<ModelMarkersResponse> {
  const params = new URLSearchParams();
  if (opts.kinds?.length) params.set('kinds', opts.kinds.join(','));
  if (opts.state && opts.state !== 'all') params.set('state', opts.state);
  const qs = params.toString();
  return apiGet<ModelMarkersResponse>(`/v1/issue-anchors/models/${modelId}/markers${qs ? `?${qs}` : ''}`);
}

export interface RecordCandidate {
  kind: AnchorKind;
  id: string;
  number: string | null;
  title: string;
  status: string | null;
  status_bucket: StatusBucket;
  anchored: boolean;
}

/** Existing records of a project to pin (searched by title). */
export async function searchRecords(projectId: string, opts: { kinds?: AnchorKind[]; q?: string } = {}): Promise<RecordCandidate[]> {
  const params = new URLSearchParams();
  if (opts.kinds?.length) params.set('kinds', opts.kinds.join(','));
  if (opts.q?.trim()) params.set('q', opts.q.trim());
  const qs = params.toString();
  const page = await apiGet<{ items: RecordCandidate[] }>(`/v1/issue-anchors/projects/${projectId}/records${qs ? `?${qs}` : ''}`);
  return page.items;
}

/** Parse a `kind:id` pin reference from a deep link (`?pin=` / `?issue=`). */
export function parseIssueRef(raw: string | null | undefined): { kind: AnchorKind; id: string } | null {
  if (!raw) return null;
  const at = raw.indexOf(':');
  if (at <= 0) return null;
  const kind = raw.slice(0, at) as AnchorKind;
  const id = raw.slice(at + 1);
  if (!id || !ANCHOR_KINDS.includes(kind)) return null;
  return { kind, id };
}

export const ANCHOR_KINDS: AnchorKind[] = ['rfi', 'ncr', 'punch', 'inspection', 'task', 'bcf'];

/** Plan Room route that opens a sheet at an issue pin. */
export function sheetPinLink(kind: AnchorKind, id: string, sheet: { document_id: string; page?: number | null }): string {
  const params = new URLSearchParams({ doc: sheet.document_id, page: String(sheet.page ?? 1), pin: `${kind}:${id}` });
  return `/plan-room?${params.toString()}`;
}
