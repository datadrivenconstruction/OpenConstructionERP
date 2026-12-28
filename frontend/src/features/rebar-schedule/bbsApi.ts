// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * API helpers for the typed bar bending schedule (/v1/rebar-schedule/bbs and /shape-codes).
 * Dimensions and weights arrive and leave as decimal strings.
 */
import { API_BASE, apiDelete, apiGet, apiPatch, apiPost, downloadWithAuth } from '@/shared/lib/api';

export type ShapeStandard = 'BS8666' | 'IS2502';
export type DimKey = 'dim_a' | 'dim_b' | 'dim_c' | 'dim_d' | 'dim_e';

export interface ShapeCode {
  standard: ShapeStandard;
  code: string;
  description: string;
  dimensions: string[];
  formula: string;
  /** The published table the formula was read in. */
  source: string;
}

export interface BbsEntry {
  id: string;
  project_id: string;
  member: string;
  member_id?: string | null;
  bar_mark: string;
  diameter_mm: number;
  shape_standard: ShapeStandard;
  shape_code: string;
  dim_a: string | null;
  dim_b: string | null;
  dim_c: string | null;
  dim_d: string | null;
  dim_e: string | null;
  members_count: number;
  bars_per_member: number;
  steel_grade: string | null;
  lap_length_mm: string | null;
  boq_position_id: string | null;
  notes: string | null;
  cut_length_mm: string;
  unit_weight_kg_m: string;
  total_length_m: string;
  weight_kg: string;
}

export interface BbsInput {
  project_id: string;
  member: string;
  bar_mark: string;
  diameter_mm: number;
  shape_standard: ShapeStandard;
  shape_code: string;
  dim_a?: string;
  dim_b?: string;
  dim_c?: string;
  dim_d?: string;
  dim_e?: string;
  members_count: number;
  bars_per_member: number;
  steel_grade?: string;
  lap_length_mm?: string;
  boq_position_id?: string;
  notes?: string;
}

export interface BbsDiameterTotal {
  diameter_mm: number;
  bar_count: number;
  total_length_m: string;
  weight_kg: string;
}

export interface BbsSchedule {
  items: BbsEntry[];
  totals_by_diameter: BbsDiameterTotal[];
  total_weight_kg: string;
}

export interface BbsFinding {
  rule_id: string;
  severity: string;
  passed: boolean;
  message: string;
  element_ref: string | null;
}

export const BBS_DIAMETERS = [6, 8, 10, 12, 16, 20, 25, 32, 40];

export const fetchShapeCodes = () => apiGet<ShapeCode[]>(`/v1/rebar-schedule/shape-codes/`);
export const fetchBbs = (projectId: string) => apiGet<BbsSchedule>(`/v1/rebar-schedule/bbs/?project_id=${projectId}`);
export const createBbsEntry = (body: BbsInput) => apiPost<BbsEntry>(`/v1/rebar-schedule/bbs/`, body);
export const deleteBbsEntry = (id: string) => apiDelete(`/v1/rebar-schedule/bbs/${id}`);
export const fetchBbsValidation = (projectId: string, lapMultiple = 50, tolerancePct = 5) =>
  apiGet<{ status: string; results: BbsFinding[] }>(
    `/v1/rebar-schedule/bbs/validation/?project_id=${projectId}&lap_multiple=${lapMultiple}&tolerance_pct=${tolerancePct}`,
  );
export const downloadBbsCsv = (projectId: string) =>
  downloadWithAuth(`${API_BASE}/v1/rebar-schedule/bbs/export.csv?project_id=${projectId}`, 'bar-bending-schedule.csv');

/** A bar-mark callout read from a drawing's text; the estimator confirms it before it is added. */
export interface BarMarkSuggestion {
  text: string;
  bar_mark: string | null;
  bar_type: string;
  diameter_mm: string;
  count: number | null;
  spacing_mm: string | null;
  length_mm: string | null;
  unit_weight_kg_m: string;
  total_length_m: string | null;
  weight_kg: string | null;
  confidence: number;
  assumptions: string[];
  occurrences: number;
  layer: string | null;
  position: number[] | null;
}

export const fetchBarMarksFromDrawing = (drawingId: string) =>
  apiGet<{ drawing_id: string; texts_read: number; items: BarMarkSuggestion[] }>(
    `/v1/rebar-schedule/bbs/from-drawing/?drawing_id=${drawingId}`,
  );

// ── Member page ─────────────────────────────────────────────────────────────

export interface TieZone {
  length_mm: string;
  spacing_mm: string;
}

export interface TieMark {
  bar_mark: string;
  per_set: number;
}

export interface RebarMember {
  id: string;
  project_id: string;
  name: string;
  sheet_id: string | null;
  width_mm: string | null;
  depth_mm: string | null;
  length_mm: string | null;
  cover_mm: string | null;
  tie_zones: TieZone[];
  ties: TieMark[];
  lap_note: string | null;
  inspection_ids: string[];
}

export interface TieZoneLayout extends TieZone {
  spaces: number;
  /** False when the length is not a multiple of the spacing; `actual_spacing_mm` is what results. */
  even: boolean;
  actual_spacing_mm: string;
}

export interface MemberInspection {
  id: string;
  inspection_number: string;
  title: string;
  status: string;
  result: string | null;
  performed_at: string | null;
}

export interface MemberFinding {
  rule_id: string;
  severity: string;
  message: string;
  details: Record<string, string | number | boolean | null>;
}

export interface MemberPageData {
  name: string;
  /** Null until a person sets the member up; its bars are then only candidates. */
  member: RebarMember | null;
  bars: BbsEntry[];
  candidates: BbsEntry[];
  cutting_list: {
    diameter_mm: string;
    steel_grade: string | null;
    cut_length_mm: string;
    bar_marks: string[];
    pieces: number;
    total_length_m: string;
    weight_kg: string;
  }[];
  totals_by_diameter: BbsDiameterTotal[];
  total_weight_kg: string;
  layout: { zones: TieZoneLayout[]; tie_count: number; total_length_mm: string } | null;
  tie_checks: { bar_mark: string; per_set: number; expected: number; scheduled: number; difference: number }[];
  drawing: {
    state: 'current' | 'changed' | 'missing' | 'unlinked';
    number: string | null;
    revision: string | null;
    title: string | null;
    document_id: string | null;
    current_revision: string | null;
    current_sheet_id: string | null;
  } | null;
  inspections: MemberInspection[];
  findings: MemberFinding[];
}

export interface MemberInput {
  name: string;
  sheet_id: string | null;
  width_mm: string | null;
  depth_mm: string | null;
  length_mm: string | null;
  cover_mm: string | null;
  tie_zones: TieZone[];
  ties: TieMark[];
  lap_note: string | null;
  inspection_ids: string[];
}

export interface MemberOptions {
  sheets: { id: string; sheet_number: string | null; sheet_title: string | null; revision: string | null }[];
  inspections: MemberInspection[];
}

export const fetchMemberPage = (projectId: string, by: { id: string } | { name: string }) =>
  apiGet<MemberPageData>(
    `/v1/rebar-schedule/members/page/?project_id=${projectId}&${
      'id' in by ? `member_id=${encodeURIComponent(by.id)}` : `name=${encodeURIComponent(by.name)}`
    }`,
  );
export const fetchMemberOptions = (projectId: string) =>
  apiGet<MemberOptions>(`/v1/rebar-schedule/members/options/?project_id=${projectId}`);
export const createMember = (body: MemberInput & { project_id: string; entry_ids: string[] }) =>
  apiPost<MemberPageData>('/v1/rebar-schedule/members/', body);
export const updateMember = (id: string, body: Partial<MemberInput>) =>
  apiPatch<MemberPageData>(`/v1/rebar-schedule/members/${id}`, body);
export const deleteMember = (id: string) => apiDelete(`/v1/rebar-schedule/members/${id}`);
export const linkMemberBars = (id: string, entryIds: string[]) =>
  apiPost<MemberPageData>(`/v1/rebar-schedule/members/${id}/bars`, { entry_ids: entryIds });
export const unlinkMemberBar = (id: string, entryId: string) =>
  apiDelete<MemberPageData>(`/v1/rebar-schedule/members/${id}/bars/${entryId}`);
