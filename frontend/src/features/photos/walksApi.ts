// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
// Site walk API: dated routes of 360 capture points on a sheet, served by /api/v1/photos/walks/.

import { apiDelete, apiGet, apiPatch, apiPost, fetchWithAuth } from '@/shared/lib/api';
import type { DeviceCapture } from '@/shared/lib/photoEvidence';
import type { PanoramaView } from '@/shared/ui/panorama/panorama360';
import { deviceJson, type ArchivePhoto, type TargetKind } from './api';

export type WalkStatus = 'planned' | 'in_progress' | 'completed';
export type IssueKind = 'punch' | 'ncr' | 'rfi';
export const ISSUE_KINDS: readonly IssueKind[] = ['punch', 'ncr', 'rfi'];
export const FEED_KINDS = ['diary', 'progress_entry'] as const satisfies readonly TargetKind[];

export interface WalkHotspot {
  role: 'previous' | 'next';
  point_id: string;
  station: string;
  bearing_deg: number;
  yaw_deg: number;
}

export interface WalkIssueRef {
  /** ``site_notice`` when a draft instruction was raised from this point. */
  kind: IssueKind | 'site_notice';
  id: string;
  yaw_deg?: number;
  pitch_deg?: number;
  bearing_deg?: number | null;
  created_at?: string;
}

export interface WalkPoint {
  id: string;
  walk_id: string;
  seq: number;
  station: string;
  x: number;
  y: number;
  heading_deg: number | null;
  captured_at: string | null;
  photo_id: string | null;
  photo: ArchivePhoto | null;
  note: string | null;
  zone: string | null;
  wbs_ref: string | null;
  bim_storey: string | null;
  plan_pin_id: string | null;
  issues: WalkIssueRef[];
  hotspots: WalkHotspot[];
}

export interface SiteWalk {
  id: string;
  project_id: string;
  title: string;
  route_key: string;
  walk_date: string;
  status: WalkStatus;
  document_id: string | null;
  page: number;
  plan_level: string | null;
  bim_storey: string | null;
  zone: string | null;
  wbs_ref: string | null;
  notes: string | null;
  walked_by: string | null;
  completed_at: string | null;
  created_at: string | null;
  point_count: number;
  captured_count: number;
  issue_count: number;
  repeat_count: number;
  points: WalkPoint[];
}

export interface WalkCreate {
  project_id: string;
  title: string;
  walk_date: string;
  document_id?: string | null;
  page?: number;
  plan_level?: string | null;
  zone?: string | null;
  wbs_ref?: string | null;
  bim_storey?: string | null;
}

export interface PointHistory {
  station: string;
  route_key: string;
  items: { walk_id: string; walk_title: string; walk_date: string; point: WalkPoint }[];
}

export interface WalkKpis {
  walks_per_week: number;
  walks_in_period: number;
  weeks: number;
  by_week: Record<string, number>;
  issues_raised: number;
  points_captured: number;
}

export interface WalkFinding {
  rule_id: string;
  severity: string;
  message: string;
  element_ref: string | null;
  suggestion: string | null;
}

export const walksKeys = {
  list: (projectId: string) => ['photo-archive', 'walks', projectId] as const,
  kpis: (projectId: string) => ['photo-archive', 'walks', projectId, 'kpis'] as const,
  walk: (id: string) => ['photo-archive', 'walk', id] as const,
  validation: (id: string) => ['photo-archive', 'walk', id, 'validation'] as const,
  history: (walkId: string, pointId: string) => ['photo-archive', 'walk', walkId, 'history', pointId] as const,
};

const W = '/v1/photos/walks';

export const listWalks = async (projectId: string, routeKey?: string) => {
  const q = new URLSearchParams({ project_id: projectId, limit: '500' });
  if (routeKey) q.set('route_key', routeKey);
  return (await apiGet<{ items: SiteWalk[]; total: number }>(`${W}/?${q.toString()}`)).items;
};
export const fetchWalkKpis = (projectId: string) =>
  apiGet<WalkKpis>(`${W}/kpis/?project_id=${encodeURIComponent(projectId)}`);
export const fetchWalk = (id: string) => apiGet<SiteWalk>(`${W}/${id}/`);
export const createWalk = (body: WalkCreate) => apiPost<SiteWalk>(`${W}/`, body);
export const patchWalk = (id: string, body: Partial<WalkCreate> & { status?: WalkStatus; notes?: string | null }) =>
  apiPatch<SiteWalk>(`${W}/${id}/`, body);
export const deleteWalk = (id: string) => apiDelete(`${W}/${id}/`);
export const completeWalk = (id: string) => apiPost<SiteWalk>(`${W}/${id}/complete/`);
export const repeatWalk = (id: string, walk_date: string) => apiPost<SiteWalk>(`${W}/${id}/repeat/`, { walk_date });
export const fetchWalkValidation = (id: string) =>
  apiGet<{ status: string; score: number | null; findings: WalkFinding[] }>(`${W}/${id}/validation/`);

export const addPoint = (walkId: string, body: { x: number; y: number; heading_deg?: number | null }) =>
  apiPost<WalkPoint>(`${W}/${walkId}/points/`, body);
export const patchPoint = (walkId: string, pointId: string, body: Partial<Pick<WalkPoint, 'x' | 'y' | 'heading_deg' | 'note' | 'zone' | 'wbs_ref' | 'bim_storey'>>) =>
  apiPatch<WalkPoint>(`${W}/${walkId}/points/${pointId}/`, body);
export const deletePoint = (walkId: string, pointId: string) => apiDelete(`${W}/${walkId}/points/${pointId}/`);
export const reorderPoints = (walkId: string, pointIds: string[]) =>
  apiPost<WalkPoint[]>(`${W}/${walkId}/points/reorder/`, { point_ids: pointIds });
export const fetchPointHistory = (walkId: string, pointId: string) =>
  apiGet<PointHistory>(`${W}/${walkId}/points/${pointId}/history/`);
export const raiseIssue = (
  walkId: string,
  pointId: string,
  kind: IssueKind,
  body: { title: string; description?: string; view: PanoramaView },
) =>
  apiPost<{ kind: IssueKind; id: string; point: WalkPoint }>(`${W}/${walkId}/points/${pointId}/issues/${kind}/`, {
    title: body.title,
    description: body.description ?? '',
    view: { yaw_deg: body.view.yaw, pitch_deg: body.view.pitch, fov_deg: body.view.fov ?? null },
  });
export const pinPoint = (walkId: string, pointId: string, view: PanoramaView) =>
  apiPost<{ id: string }>(`${W}/${walkId}/points/${pointId}/pin/`, { view: { yaw_deg: view.yaw, pitch_deg: view.pitch } });
export const feedWalk = (walkId: string, target_kind: TargetKind, target_id: string) =>
  apiPost<{ linked: number }>(`${W}/${walkId}/links/`, { target_kind, target_id });

/** Upload the panorama of a point (phone camera or a 360 camera export). */
export async function capturePoint(
  walkId: string,
  pointId: string,
  file: File,
  opts: { headingDeg?: number | null; device?: DeviceCapture | null } = {},
): Promise<WalkPoint> {
  const form = new FormData();
  form.append('file', file);
  if (opts.headingDeg != null && Number.isFinite(opts.headingDeg)) form.append('heading_deg', String(opts.headingDeg));
  const device = deviceJson(opts.device);
  if (device) form.append('device', device);
  const res = await fetchWithAuth(`/api${W}/${walkId}/points/${pointId}/capture/`, { method: 'POST', body: form });
  if (!res.ok) {
    let detail = '';
    try {
      const body = (await res.json()) as { detail?: unknown };
      detail = typeof body.detail === 'string' ? body.detail : '';
    } catch {
      /* body is not JSON */
    }
    throw new Error(detail || `HTTP ${res.status}`);
  }
  return (await res.json()) as WalkPoint;
}
