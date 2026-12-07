// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** Client for /v1/takeoff/materials/*: order quantities, roll and sheet layouts, sheet stitching. */

import { apiPost } from '@/shared/lib/api';

export type Pt = [number, number];
export type LengthUnit = 'm' | 'mm' | 'cm' | 'ft' | 'in';

export interface RollStrip {
  strip: number;
  rect: Pt[];
  area: number;
  parts: number;
}
export interface RollPlan {
  net_area: number;
  direction_deg: number;
  offset: number;
  strip_count: number;
  rolls: number;
  roll_area: number;
  waste_pct: number;
  seam_length: number;
  cut_length_total: number;
  sliver_strips: number;
  packing_exact: boolean;
  strips: RollStrip[];
  seams: { a: Pt; b: Pt }[];
  cut_list: { roll: number; strip: number; part: number; start: number; length: number }[];
  offcuts: number[];
  polygon: Pt[];
  trace: string;
}

export interface SheetPlan {
  net_area: number;
  angle_deg: number;
  whole_units: number;
  cut_pieces_count: number;
  units: number;
  units_with_reserve: number;
  boxes: number;
  sliver_cuts: number;
  waste_pct: number;
  cut_list: { width: number; height: number; count: number; source: 'new' | 'offcut' }[];
  cut_pieces: { width: number; height: number; source: 'new' | 'offcut'; polygon: Pt[] }[];
  grid: { width: number; height: number; gap: number; pattern: string; stagger: number; angle_deg: number; origin_layout: Pt };
  polygon: Pt[];
  holes: Pt[][];
  trace: string;
}

export type SeamStatus = 'verified' | 'unverified' | 'failed';
export interface SeamCheck {
  a: string;
  b: string;
  status: SeamStatus;
  reason: string;
  message: string;
  placed_by: 'geometry' | 'manual' | 'nominal';
  matches: number;
  coverage: number;
  rms_m: number;
  seam: Pt[];
  pairs: { a: Pt; b: Pt; gap_m: number }[];
  unmatched: { sheet: string; at: Pt }[];
}

const base = '/v1/takeoff/materials';

export const planRolls = (body: Record<string, unknown>) => apiPost<RollPlan>(`${base}/rolls/plan/`, body);
export const planSheets = (body: Record<string, unknown>) => apiPost<SheetPlan>(`${base}/sheets/plan/`, body);
export const stitchSheets = (body: Record<string, unknown>) =>
  apiPost<{ verified: boolean; checks: SeamCheck[]; unplaced: string[] }>(`${base}/stitch/`, body);
