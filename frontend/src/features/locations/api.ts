// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * API client for project locations (/api/v1/locations) and progress by zone
 * (/api/v1/progress/zones). Shapes mirror the backend Pydantic models.
 */

import { apiDelete, apiGet, apiPatch, apiPost, apiPut } from '@/shared/lib/api';

const LOC = '/v1/locations';
const ZONES = '/v1/progress/zones';
const q = encodeURIComponent;

export type LocationKind = 'site' | 'building' | 'level' | 'zone' | 'room' | 'grid_area';
export const LOCATION_KINDS: LocationKind[] = ['site', 'building', 'level', 'zone', 'room', 'grid_area'];

/** A point on a sheet, both coordinates normalised to [0, 1]. */
export type Point = [number, number];

export interface ProjectLocation {
  id: string;
  project_id: string;
  parent_id: string | null;
  kind: LocationKind;
  code: string;
  name: string;
  description: string;
  sort_order: number;
  sheet_document_id: string | null;
  sheet_page: number | null;
  polygon: Point[] | null;
  bim_storey: string | null;
  bim_group_id: string | null;
  bim_element_ids: string[];
  takt_location_id: string | null;
  area_sqm: string | null;
  path: string;
}

export type LocationInput = Partial<
  Pick<
    ProjectLocation,
    | 'parent_id' | 'kind' | 'code' | 'name' | 'description' | 'sheet_document_id' | 'sheet_page'
    | 'polygon' | 'bim_storey' | 'bim_group_id' | 'bim_element_ids' | 'area_sqm'
  >
>;

export interface LocationSettings {
  project_id: string;
  preset: string;
  require_progress_evidence: boolean;
  auto_writeback: boolean;
}

export interface LocationPreset {
  code: string;
  label: string;
  basis: string;
  status: string;
  require_progress_evidence: boolean;
}

export interface ImportResult {
  created: ProjectLocation[];
  existing: number;
}

export const listLocations = (projectId: string) =>
  apiGet<ProjectLocation[]>(`${LOC}/?project_id=${q(projectId)}`);
/** Deepest location whose zone outline contains a normalised (0..1) point of a sheet; null when none does. */
export const getLocationAtPoint = (projectId: string, documentId: string, page: number, x: number, y: number) =>
  apiGet<{ location: ProjectLocation | null; matches: ProjectLocation[] }>(
    `${LOC}/at-point?project_id=${q(projectId)}&document_id=${q(documentId)}&page=${page}&x=${x}&y=${y}`,
  );
export const createLocation = (projectId: string, data: LocationInput) =>
  apiPost<ProjectLocation>(`${LOC}/`, { ...data, project_id: projectId });
export const updateLocation = (id: string, data: LocationInput) =>
  apiPatch<ProjectLocation>(`${LOC}/${q(id)}`, data);
export const deleteLocation = (id: string) => apiDelete(`${LOC}/${q(id)}`);
export const listPresets = () => apiGet<LocationPreset[]>(`${LOC}/presets`);
export const getLocationSettings = (projectId: string) =>
  apiGet<LocationSettings>(`${LOC}/settings?project_id=${q(projectId)}`);
export const updateLocationSettings = (projectId: string, data: Partial<LocationSettings>) =>
  apiPut<LocationSettings>(`${LOC}/settings?project_id=${q(projectId)}`, data);
export const importBimStoreys = (projectId: string, modelId: string, parentId?: string | null) =>
  apiPost<ImportResult>(`${LOC}/import/bim-storeys`, {
    project_id: projectId,
    model_id: modelId,
    parent_id: parentId ?? null,
  });
export const importTakt = (projectId: string, taktScheduleId: string, parentId?: string | null) =>
  apiPost<ImportResult>(`${LOC}/import/takt`, {
    project_id: projectId,
    takt_schedule_id: taktScheduleId,
    parent_id: parentId ?? null,
  });

/* ── Progress by zone ─────────────────────────────────────────────────── */

export type ZoneStatus = 'not_started' | 'in_progress' | 'done' | 'inspected' | 'issues';
export const ZONE_STATUSES: ZoneStatus[] = ['not_started', 'in_progress', 'done', 'inspected', 'issues'];

/** Actual vs planned of one location; polygon and path come from the location list. */
export interface ZoneSummaryRow {
  location_id: string;
  parent_id: string | null;
  code: string;
  name: string;
  kind: LocationKind;
  depth: number;
  is_leaf: boolean;
  actual_pct: number | null;
  planned_pct: number | null;
  behind_plan: boolean;
  quantity_done: string | null;
  readings: number;
  readings_without_evidence: number;
  last_recorded_at: string | null;
  open_issues: number;
  inspected: boolean;
  status: ZoneStatus;
  has_data: boolean;
}

export interface ZoneSummary {
  as_of: string | null;
  period: string | null;
  zones: ZoneSummaryRow[];
}

export interface ZoneMark {
  project_id: string;
  period_label: string;
  percent_complete: number;
  boq_position_id?: string | null;
  activity_id?: string | null;
  work_package?: string | null;
  quantity_done?: string | null;
  notes?: string | null;
  location_ids?: string[];
  element_ids?: string[];
  photo_ids?: string[];
}

export interface ZoneMarkResult {
  entries: { id: string; location_id: string | null }[];
  rolled_up_positions: number;
  unmapped_elements: number;
  validation_warnings: { rule_id?: string; message?: string }[];
}

/** One status group of the timeline: a dated percent series plus inspection and issue spans. */
export interface TimelineGroup {
  location_id: string | null;
  series: [string, number][];
  inspected_at: string | null;
  issues: [string, string | null][];
}

export interface ZoneTimeline {
  groups: TimelineGroup[];
  elements: Record<string, number>;
}

export interface ZonePlanPoint {
  id: string;
  project_id: string;
  location_id: string;
  period_label: string;
  planned_pct: number;
}

export const getZoneSummary = (projectId: string, period?: string | null) =>
  apiGet<ZoneSummary>(
    `${ZONES}/summary?project_id=${q(projectId)}${period ? `&period=${q(period)}` : ''}`,
  );
export const markZoneProgress = (data: ZoneMark) => apiPost<ZoneMarkResult>(`${ZONES}/mark`, data);
export const getZoneTimeline = (projectId: string, modelId: string) =>
  apiGet<ZoneTimeline>(`${ZONES}/timeline?project_id=${q(projectId)}&model_id=${q(modelId)}`);
export const writebackZoneStatus = (projectId: string, modelId: string) =>
  apiPost<{ written: number; cleared: number }>(
    `${ZONES}/writeback?project_id=${q(projectId)}&model_id=${q(modelId)}`,
    {},
  );
export const listZonePlan = (projectId: string) =>
  apiGet<ZonePlanPoint[]>(`${ZONES}/plan?project_id=${q(projectId)}`);
export const upsertZonePlan = (data: Omit<ZonePlanPoint, 'id'>) =>
  apiPost<ZonePlanPoint>(`${ZONES}/plan`, data);
