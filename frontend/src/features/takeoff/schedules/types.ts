// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** Wire shapes of the schedule reader (`/v1/takeoff/documents/{id}/schedules/`). Boxes are points, top-left origin. */

export type Box = [number, number, number, number];

export interface Cite {
  page: number;
  box: Box;
  text: string;
  role?: string;
}

export type SheetKind = 'plan' | 'section' | 'elevation' | 'schedule' | 'detail' | 'title' | 'other' | string;

export interface Located {
  value: string;
  box: number[];
}

export interface SheetNode {
  page: number;
  width: number;
  height: number;
  kind: SheetKind;
  kind_confidence: number;
  number: Located | null;
  title: Located | null;
  revision: Located | null;
  scale: Located | null;
  date: Located | null;
  schedule_ids: string[];
  source: string;
  words: number;
}

export interface SheetLink {
  page: number;
  box: Box;
  text: string;
  kind: string;
  target_sheet: string;
  detail: string | null;
  target_page: number | null;
}

export interface ColumnInfo {
  index: number;
  header: string;
  role: string | null;
  confidence: number;
  unit: string | null;
  alternatives: { role: string; score: number }[];
  cite: Cite | null;
  source: 'header' | 'override' | 'position' | string;
}

export interface CellValue {
  column: number;
  role: string | null;
  text: string;
  cite: Cite;
  parsed?: Record<string, unknown>;
  merged_down?: boolean;
}

export interface ScheduleRow {
  index: number;
  values: CellValue[];
  group?: string;
  group_cite?: Cite;
}

export interface Schedule {
  id: string;
  page: number;
  kind: string;
  kind_confidence: number;
  kind_scores: Record<string, number>;
  title: string | null;
  title_cite: Cite | null;
  columns: ColumnInfo[];
  rows: ScheduleRow[];
  box: number[];
  ruled: boolean;
  angle: number;
  confidence: number;
  header_rows: number[];
}

export interface TagHit {
  mark: string;
  page: number;
  box: Box;
  text: string;
  confidence: number;
  enclosure: string | null;
  near_arc: boolean;
  counted: boolean;
}

export interface MarkCount {
  mark: string;
  counted: number;
  uncertain: number;
  hits: TagHit[];
}

export interface HardwareLine {
  set: string;
  item: string;
  finish: string | null;
  per_door: number;
  doors: number;
  total: number;
  marks: string[];
  cites: Cite[];
  missing?: boolean;
}

export interface Proposal {
  id: string;
  type: 'boq_position' | 'condition' | 'note' | string;
  status: string;
  source_kind: string;
  schedule_id?: string;
  mark?: string;
  description: string;
  unit?: string;
  quantity: number | null;
  quantity_source?: string;
  schedule_quantity?: number | null;
  plan_quantity?: number | null;
  attributes?: Record<string, unknown>;
  confidence: number;
  warnings: string[];
  citations: Cite[];
}

export interface ScheduleOverride {
  kind?: string;
  columns?: Record<string, string>;
  units?: Record<string, string>;
  header_rows?: number[];
}

export interface ScheduleAnalysis {
  status: 'ready';
  version: number;
  page_count: number;
  sheets: SheetNode[];
  schedules: Schedule[];
  links: SheetLink[];
  tags: Record<string, MarkCount>;
  hardware: { sets: Record<string, unknown>; lines: HardwareLine[] };
  proposals: Proposal[];
  stats: { seconds: number; words: number; schedules: number; tag_pages_skipped: number };
  /** Sheets whose tables could not all be read; absent on results saved before this was recorded. */
  unread_pages?: { page: number; reason: 'heavy' | 'time' }[];
  overrides: Record<string, ScheduleOverride>;
  applied: Record<string, string>;
}

export type ScheduleState = ScheduleAnalysis | { status: 'none' };

export interface ApplyResult {
  created: { proposal_id: string; position_id: string; ordinal: string }[];
  skipped: { proposal_id: string; reason: string }[];
}
