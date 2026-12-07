// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** Client for /v1/takeoff/materials/*: order quantities, roll and sheet layouts, sheet stitching. */

import { apiGet, apiPost } from '@/shared/lib/api';

export type Pt = [number, number];
export type LengthUnit = 'm' | 'mm' | 'cm' | 'ft' | 'in';

export interface RollStrip {
  strip: number;
  v1: number;
  v2: number;
  lo: number;
  hi: number;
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
  waste_area?: number;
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
  candidates?: { along_m: number; matches: number }[];
}

export interface OrderLine {
  key: string;
  label: string;
  base_qty: string;
  gross_need: string;
  need_unit: string;
  packs: number;
  pack_unit: string;
  purchased_qty: string;
  surplus_qty: string;
  formula: string;
  trace: string;
  warnings: string[];
}
export interface AssemblyPayload {
  code: string;
  name: string;
  unit: string;
  category: string;
  parameters: { name: string; kind: 'input' | 'constant'; value: string; unit: string; description: string }[];
  components: {
    description: string;
    unit: string;
    quantity: number;
    factor: number;
    unit_cost: string;
    resource_type: 'material';
    quantity_formula: string;
    sort_order: number;
    metadata: Record<string, unknown>;
  }[];
  metadata: Record<string, unknown>;
}
export interface OrderResult {
  lines: OrderLine[];
  base_qty: string;
  base_unit: string;
  assembly?: AssemblyPayload;
}
export interface PresetInfo {
  key: string;
  label: string;
  basis: 'area' | 'length';
  unit: string;
}
export type WithAssembly<T> = T & { assembly?: AssemblyPayload };

export interface StitchSheetIn {
  id: string;
  width: number;
  height: number;
  scale: number;
  segments: { x1: number; y1: number; x2: number; y2: number }[];
}
export interface StitchJoinIn {
  a: string;
  a_side: Side;
  b: string;
  b_side: Side;
  mode: 'abut' | 'overlap';
  overlap_m?: number;
  manual_along_m?: number | null;
  tol_m?: number;
}
export type Side = 'left' | 'right' | 'top' | 'bottom';
export interface StitchResult {
  verified: boolean;
  checks: SeamCheck[];
  unplaced: string[];
  poses: Record<string, { scale: number; theta_deg: number; tx: number; ty: number }>;
  closure_errors: { a: string; b: string; error_m: number; ok: boolean }[];
}

export const listPresets = () => apiGet<{ presets: PresetInfo[] }>('/v1/takeoff/materials/presets/');
export const orderQuantities = (body: Record<string, unknown>) => apiPost<OrderResult>('/v1/takeoff/materials/order/', body);

export const planRolls = (body: Record<string, unknown>) => apiPost<WithAssembly<RollPlan>>('/v1/takeoff/materials/rolls/plan/', body);
export const planSheets = (body: Record<string, unknown>) => apiPost<WithAssembly<SheetPlan>>('/v1/takeoff/materials/sheets/plan/', body);
export const stitchSheets = (body: Record<string, unknown>) => apiPost<StitchResult>('/v1/takeoff/materials/stitch/', body);
