/** Revision timeline, linework analysis, sheet diff and delta ledger (read-only), plus geometry-aware carry-over. */
import { apiGet, apiPost } from '@/shared/lib/api';

export type ChangeStatus = 'unchanged' | 'affected' | 'moved' | 'removed';
export type ChangeAction = 'keep' | 'move' | 'remeasure' | 'remove';

export interface TimelineVersion {
  id: string;
  filename: string | null;
  created_at: string | null;
  pages: number | null;
  sha256: string | null;
  revision: string | null;
  /** Document this is a byte-identical copy of; such a file gets no version number. */
  duplicate_of: string | null;
  version: number | null;
  previous_id: string | null;
}

export interface TimelineSeries {
  key: string;
  title: string;
  versions: TimelineVersion[];
  latest_id: string | null;
  version_count: number;
}

export interface TimelineResponse {
  series: TimelineSeries[];
  documents: number;
}

export interface MeasurementChange {
  measurement_id: string;
  status: ChangeStatus;
  basis: 'linework' | 'none' | 'sheet';
  action: ChangeAction;
  reason: string;
  confidence: number;
  lost_ratio?: number;
  shift?: [number, number] | null;
  points_after: { x: number; y: number }[];
  regions?: number[][];
  page_old: number;
  page_new?: number | null;
  type?: string;
  group_name?: string;
  label?: string | null;
  unit?: string | null;
}

export interface SheetState {
  old: number;
  new: number | null;
  score: number;
  method: string;
  state: 'missing' | 'no_vector' | 'identical' | 'changed';
  removed_pieces?: number;
  added_pieces?: number;
  removed_length?: number;
  added_length?: number;
  truncated?: boolean;
  transform?: { scale: number; dx: number; dy: number; votes: number };
}

export interface AnalyzeResponse {
  revision_link: string;
  pages: SheetState[];
  changes: MeasurementChange[];
  summary: Record<ChangeStatus | 'unverifiable', number>;
  vector_available: boolean;
}

export type Piece = [number, number, number, number];

export interface PageDiffResponse {
  old: number;
  new: number | null;
  state: 'missing' | 'no_vector' | 'identical' | 'changed';
  transform?: { scale: number; dx: number; dy: number; votes: number };
  diagonal?: number;
  diff?: {
    removed: Piece[];
    added: Piece[];
    removed_count: number;
    added_count: number;
    tolerance: number;
    truncated: boolean;
  };
}

export interface LedgerCondition {
  group_name: string;
  unit: string;
  old_quantity: string;
  new_quantity: string;
  delta_quantity: string;
  added: number;
  removed: number;
  modified: number;
  unchanged: number;
  cost_impact: string | null;
  cost_currency: string | null;
  unpriced_rows: number;
}

export interface LedgerPosition {
  position_id: string;
  ordinal: string | null;
  description: string | null;
  unit: string | null;
  old_quantity: string;
  new_quantity: string;
  delta_quantity: string;
  unit_rate: string | null;
  cost_impact: string | null;
  cost_currency: string | null;
  mixed_units: boolean;
  changed_measurements: number;
  carried_pending: number;
}

export interface LedgerResponse {
  conditions: LedgerCondition[];
  positions: LedgerPosition[];
  totals: { currency: string | null; cost_impact: string }[];
  unpriced_positions: number;
  changed_rows: number;
  truncated: boolean;
}

export interface PairBody {
  projectId: string;
  fromId: string;
  toId: string;
  pageMap?: Record<number, number>;
}

const pair = (b: PairBody) => ({
  project_id: b.projectId,
  from_document_id: b.fromId,
  to_document_id: b.toId,
  align: 'auto' as const,
  ...(b.pageMap ? { page_map: b.pageMap } : {}),
});

export const revisionsApi = {
  timeline: (projectId: string) =>
    apiGet<TimelineResponse>(`/v1/takeoff/revisions/timeline/?project_id=${encodeURIComponent(projectId)}`),
  analyze: (b: PairBody) => apiPost<AnalyzeResponse>('/v1/takeoff/revisions/analyze/', pair(b)),
  pageDiff: (b: PairBody, oldPage: number) =>
    apiPost<PageDiffResponse>('/v1/takeoff/revisions/page-diff/', { ...pair(b), old_page: oldPage }),
  ledger: (b: PairBody) =>
    apiGet<LedgerResponse>(
      `/v1/takeoff/revisions/ledger/?project_id=${encodeURIComponent(b.projectId)}&from_document_id=${encodeURIComponent(b.fromId)}&to_document_id=${encodeURIComponent(b.toId)}`,
    ),
  /** Carry confirmed measurements onto the new revision; affected and moved ones come back as review items. */
  carryWithChecks: (b: PairBody) =>
    apiPost<{ carried: number; remeasure_ids: string[]; already_carried: number }>(
      '/v1/takeoff/measurements/carry-over/',
      { ...pair(b), use_geometry: true },
    ),
};
