// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { API_BASE, apiGet, downloadWithAuth } from '@/shared/lib/api';

export interface PortfolioBucket {
  index: number;
  start: string;
  end: string;
  label: string;
}

export interface PortfolioCellProject {
  project_id: string | null;
  project_name: string | null;
  /** The caller cannot open this project. */
  masked: boolean;
  /** The project is not active. */
  inactive: boolean;
  allocation_percent: number;
}

export interface PortfolioCell {
  bucket_index: number;
  allocation_percent: number;
  over_allocated: boolean;
  cross_project: boolean;
  projects: PortfolioCellProject[];
}

export interface PortfolioResourceRow {
  resource_id: string;
  code: string;
  name: string;
  resource_type: string;
  is_floating: boolean;
  peak_allocation_percent: number;
  has_conflict: boolean;
  is_free: boolean;
  cells: PortfolioCell[];
}

export interface PortfolioCapacityResponse {
  start: string;
  end: string;
  bucket: string;
  buckets: PortfolioBucket[];
  resources: PortfolioResourceRow[];
  total_resources: number;
  floating_resources: number;
  conflict_resources: number;
  free_resources: number;
}

// ── Portfolio resource leveling ───────────────────────────────────────────

export interface LevelingBooking {
  assignment_id: string;
  project_id: string | null;
  project_name: string | null;
  masked: boolean;
  inactive: boolean;
  allocation_percent: number;
  status: string;
  start_at: string;
  end_at: string;
}

export interface LevelingSuggestion {
  action: 'shift' | 'spread' | string;
  bucket_index: number;
  target_assignment_id: string;
  target_project_id: string | null;
  target_project_name: string;
  overflow_percent: number;
  suggested_allocation_percent: number;
  rationale: string;
}

export interface LevelingCell {
  bucket_index: number;
  allocation_percent: number;
  capacity_percent: number | null;
  over_allocated: boolean;
  capacity_unknown: boolean;
  cross_project: boolean;
  bookings: LevelingBooking[];
}

export interface LevelingResourceRow {
  resource_id: string;
  code: string;
  name: string;
  resource_type: string;
  is_floating: boolean;
  capacity_percent: number | null;
  capacity_unknown: boolean;
  peak_allocation_percent: number;
  overload_bucket_count: number;
  has_overload: boolean;
  cells: LevelingCell[];
  suggestions: LevelingSuggestion[];
}

export interface PortfolioLevelingResponse {
  start: string;
  end: string;
  bucket: string;
  project_id: string | null;
  buckets: PortfolioBucket[];
  resources: LevelingResourceRow[];
  total_resources: number;
  overloaded_resources: number;
  capacity_unknown_resources: number;
  total_suggestions: number;
}

export const portfolioApi = {
  /** Org-wide resource utilization heatmap across every project. */
  getCapacity: (params: { start: string; end: string; bucket: 'week' | 'month' }) =>
    apiGet<PortfolioCapacityResponse>(
      `/v1/resources/portfolio/capacity?start=${encodeURIComponent(params.start)}&end=${encodeURIComponent(params.end)}&bucket=${params.bucket}`,
    ),

  /** The same period as an Excel workbook, every resource included. */
  downloadCapacityExcel: (params: { start: string; end: string; bucket: 'week' | 'month'; locale: string }) =>
    downloadWithAuth(
      `${API_BASE}/v1/resources/portfolio/capacity/export?start=${encodeURIComponent(params.start)}&end=${encodeURIComponent(params.end)}&bucket=${params.bucket}&format=xlsx&locale=${encodeURIComponent(params.locale)}`,
      'capacity.xlsx',
    ),

  /**
   * Read-only portfolio resource-leveling grid: per resource x period
   * allocation totals with overload flags (against the resource's declared
   * capacity) and leveling suggestions. Nothing is moved server-side.
   */
  getLeveling: (params: {
    start: string;
    end: string;
    bucket: 'week' | 'month';
    projectId?: string;
  }) =>
    apiGet<PortfolioLevelingResponse>(
      `/v1/resources/portfolio/leveling?start=${encodeURIComponent(params.start)}&end=${encodeURIComponent(params.end)}&bucket=${params.bucket}${
        params.projectId ? `&project_id=${encodeURIComponent(params.projectId)}` : ''
      }`,
    ),
};

export interface WorkforceContributor {
  kind: 'activity' | 'staffing';
  id: string;
  name: string;
  project_id: string | null;
  project_name: string;
  /** Set when the reader may not open the project: no name, only the load. */
  masked?: boolean;
  fte: string;
  start: string;
  end: string;
}

export interface WorkforceCell {
  week_index: number;
  demand_fte: string;
  available_fte: string;
  gap_fte: string;
  status: 'short' | 'tight' | 'balanced' | 'surplus' | 'idle';
  contributors: WorkforceContributor[];
  more_contributors: number;
}

export interface WorkforceTradeRow {
  trade: string;
  label: string;
  unassigned: boolean;
  available_resources: number;
  peak_demand_fte: string;
  peak_shortfall_fte: string;
  short_weeks: number;
  cells: WorkforceCell[];
}

export interface WorkforceFinding {
  rule_id: string;
  severity: string;
  message: string;
  suggestion: string | null;
  element_ref: string | null;
}

export interface WorkforceDemandResponse {
  start: string;
  end: string;
  weeks: { index: number; start: string; end: string; label: string }[];
  hours_per_fte_week: string;
  trades: WorkforceTradeRow[];
  short_trades: number;
  capacity_unknown: number;
  findings: WorkforceFinding[];
}

/** Labour demand by trade per week across every project, against availability. */
export const getWorkforceDemand = (params: { start: string; weeks: number }) =>
  apiGet<WorkforceDemandResponse>(
    `/v1/resources/portfolio/workforce-demand?start=${encodeURIComponent(params.start)}&weeks=${params.weeks}`,
  );
