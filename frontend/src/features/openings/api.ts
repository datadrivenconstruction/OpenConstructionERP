// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Opening / penetration requests: API calls and small pure helpers the
 * register, the detail drawer, the clash panel and the issues hub share.
 */

import { API_BASE, apiGet, apiPatch, apiPost, apiPut, downloadWithAuth } from '@/shared/lib/api';
import { downloadRegister, type DocumentFormat } from '@/shared/lib/documentExport';

export type OpeningStatus =
  | 'draft'
  | 'submitted'
  | 'under_review'
  | 'approved'
  | 'approved_with_changes'
  | 'rejected'
  | 'built'
  | 'verified'
  | 'withdrawn'
  | 'resolved';

export const OPENING_STATUSES: OpeningStatus[] = [
  'draft',
  'submitted',
  'under_review',
  'approved',
  'approved_with_changes',
  'rejected',
  'built',
  'verified',
  'withdrawn',
  'resolved',
];

export type PenetratingSystem =
  | 'duct'
  | 'pipe'
  | 'cable_tray'
  | 'conduit'
  | 'busbar'
  | 'sprinkler'
  | 'drainage'
  | 'gas'
  | 'other';

export const PENETRATING_SYSTEMS: PenetratingSystem[] = [
  'duct',
  'pipe',
  'cable_tray',
  'conduit',
  'busbar',
  'sprinkler',
  'drainage',
  'gas',
  'other',
];

export interface OpeningHistoryEntry {
  rev: number;
  ts: string;
  actor: string | null;
  action: string;
  from_status: string | null;
  to_status: string | null;
  changes: Record<string, [unknown, unknown]>;
  note: string | null;
}

export interface OpeningFinding {
  rule_id?: string;
  severity?: string;
  message?: string;
  suggestion?: string;
}

export interface Opening {
  id: string;
  project_id: string;
  number: string;
  title: string;
  description: string;
  status: OpeningStatus;
  requesting_discipline: string;
  host_discipline: string;
  host_model_id: string | null;
  host_element_id: string | null;
  host_stable_id: string | null;
  host_element_name: string | null;
  host_element_type: string | null;
  host_thickness_mm: string | null;
  host_fire_rating: string | null;
  penetrating_model_id: string | null;
  penetrating_stable_id: string | null;
  penetrating_element_name: string | null;
  penetrating_system: PenetratingSystem;
  shape: 'rect' | 'round';
  width_mm: string | null;
  height_mm: string | null;
  diameter_mm: string | null;
  clearance_mm: string | null;
  fire_rating_required: string | null;
  seal_system: string | null;
  sleeve_required: boolean;
  firestop_required: boolean;
  level: string | null;
  elevation_m: string | null;
  x: number | null;
  y: number | null;
  z: number | null;
  document_id: string | null;
  page: number | null;
  sheet_x: number | null;
  sheet_y: number | null;
  source_kind: 'manual' | 'clash' | 'bcf' | 'markup';
  source_id: string | null;
  clash_issue_id: string | null;
  clash_resolved_at: string | null;
  reviewer_id: string | null;
  due_date: string | null;
  submitted_at: string | null;
  decided_at: string | null;
  decision_note: string | null;
  built_at: string | null;
  verified_at: string | null;
  inspection_id: string | null;
  punch_item_id: string | null;
  revision: number;
  history: OpeningHistoryEntry[];
  created_by: string | null;
  created_at: string;
  updated_at: string;
  allowed_transitions: OpeningStatus[];
  validation_warnings: OpeningFinding[];
}

export interface OpeningList {
  items: Opening[];
  total: number;
  offset: number;
  limit: number;
}

export interface OpeningStats {
  total: number;
  open: number;
  awaiting_decision: number;
  overdue: number;
  approved: number;
  rejected: number;
  built: number;
  verified: number;
  avg_approval_days: number | null;
  by_status: Record<string, number>;
  by_level: Record<string, number>;
}

export interface PresetEntry {
  code: string;
  label: string;
}

export interface OpeningSettings {
  project_id: string;
  number_prefix: string;
  preset: string | null;
  review_days: number;
  effective: {
    code: string;
    name: string;
    fire_standard: string;
    rating_format: string;
    classes: PresetEntry[];
    seal_standards: PresetEntry[];
    status: string;
    overridden: boolean;
  };
  presets: { code: string; name: string }[];
}

export type OpeningInput = Partial<
  Pick<
    Opening,
    | 'title'
    | 'description'
    | 'requesting_discipline'
    | 'host_discipline'
    | 'host_stable_id'
    | 'host_element_name'
    | 'host_thickness_mm'
    | 'host_fire_rating'
    | 'penetrating_system'
    | 'shape'
    | 'width_mm'
    | 'height_mm'
    | 'diameter_mm'
    | 'clearance_mm'
    | 'fire_rating_required'
    | 'seal_system'
    | 'sleeve_required'
    | 'firestop_required'
    | 'level'
    | 'reviewer_id'
    | 'due_date'
  >
> & { note?: string };

const BASE = '/v1/openings';

export interface ListFilters {
  status?: OpeningStatus[];
  level?: string;
  q?: string;
  source_kind?: string;
  source_id?: string;
  limit?: number;
  offset?: number;
}

export function listQuery(projectId: string, f: ListFilters = {}): string {
  const q = new URLSearchParams({ project_id: projectId });
  for (const s of f.status ?? []) q.append('status', s);
  if (f.level) q.set('level', f.level);
  if (f.q?.trim()) q.set('q', f.q.trim());
  if (f.source_kind) q.set('source_kind', f.source_kind);
  if (f.source_id) q.set('source_id', f.source_id);
  q.set('limit', String(f.limit ?? 200));
  if (f.offset) q.set('offset', String(f.offset));
  return q.toString();
}

export const openingsApi = {
  list: (projectId: string, f?: ListFilters) => apiGet<OpeningList>(`${BASE}/?${listQuery(projectId, f)}`),
  get: (id: string) => apiGet<Opening>(`${BASE}/${id}`),
  stats: (projectId: string) => apiGet<OpeningStats>(`${BASE}/stats/?project_id=${projectId}`),
  create: (projectId: string, body: OpeningInput & { title: string }) =>
    apiPost<Opening>(`${BASE}/`, { ...body, project_id: projectId }),
  update: (id: string, body: OpeningInput) => apiPatch<Opening>(`${BASE}/${id}`, body),
  transition: (id: string, to_status: OpeningStatus, note?: string) =>
    apiPost<Opening>(`${BASE}/${id}/transition/`, { to_status, note: note || null }),
  handoff: (id: string, target: 'inspection' | 'punch') => apiPost<Opening>(`${BASE}/${id}/handoff/`, { target }),
  fromClash: (resultId: string, hostSide?: 'a' | 'b') =>
    apiPost<Opening>(`${BASE}/from-clash/`, { result_id: resultId, host_side: hostSide ?? null }),
  fromBcf: (topicId: string) => apiPost<Opening>(`${BASE}/from-bcf/`, { topic_id: topicId }),
  fromMarkup: (markupId: string) => apiPost<Opening>(`${BASE}/from-markup/`, { markup_id: markupId }),
  settings: (projectId: string) => apiGet<OpeningSettings>(`${BASE}/settings/?project_id=${projectId}`),
  saveSettings: (projectId: string, body: Partial<Omit<OpeningSettings, 'effective' | 'presets'>> & {
    fire_rating_classes?: PresetEntry[];
    seal_systems?: PresetEntry[];
    reset_overrides?: boolean;
  }) => apiPut<OpeningSettings>(`${BASE}/settings/?project_id=${projectId}`, body),
  fileRegister: (projectId: string, locale: string) =>
    apiPost<{ document_id: string; name: string; count: number }>(
      `${BASE}/export/register/file/?project_id=${projectId}&locale=${encodeURIComponent(locale)}`,
      {},
    ),
  downloadRegister: (projectId: string, format: DocumentFormat, locale: string) =>
    downloadRegister(`${BASE}/export/register/`, projectId, format, locale, 'opening_register'),
  downloadBcf: (projectId: string) =>
    downloadWithAuth(`${API_BASE}${BASE}/export/bcf/?project_id=${projectId}`, `openings_${projectId}.bcfzip`),
};

/* --- Pure helpers -------------------------------------------------------- */

const OPEN: ReadonlySet<OpeningStatus> = new Set(['draft', 'submitted', 'under_review', 'rejected']);

export function isOpenOpening(status: OpeningStatus): boolean {
  return OPEN.has(status);
}

function num(v: string | null): string {
  if (v == null || v === '') return '?';
  const n = Number(v);
  return Number.isFinite(n) ? String(n) : v;
}

/** "400 x 300 mm (+25)" or "Ø110 mm"; clearance only when set. */
export function sizeLabel(o: Pick<Opening, 'shape' | 'width_mm' | 'height_mm' | 'diameter_mm' | 'clearance_mm'>): string {
  const core = o.shape === 'round' ? `Ø${num(o.diameter_mm)}` : `${num(o.width_mm)} x ${num(o.height_mm)}`;
  const clearance = o.clearance_mm && Number(o.clearance_mm) > 0 ? ` (+${num(o.clearance_mm)})` : '';
  return `${core} mm${clearance}`;
}

export type Tone = 'neutral' | 'blue' | 'success' | 'warning' | 'error';

export function statusTone(status: OpeningStatus): Tone {
  switch (status) {
    case 'approved':
    case 'built':
    case 'verified':
      return 'success';
    case 'approved_with_changes':
    case 'under_review':
    case 'submitted':
      return 'warning';
    case 'rejected':
      return 'error';
    case 'draft':
      return 'blue';
    default:
      return 'neutral';
  }
}

/** Overdue only while the host discipline still owes a decision. */
export function isOverdueOpening(o: Pick<Opening, 'status' | 'due_date'>, now: Date = new Date()): boolean {
  if (!o.due_date || (o.status !== 'submitted' && o.status !== 'under_review')) return false;
  const today = now.toISOString().slice(0, 10);
  return o.due_date.slice(0, 10) < today;
}

/** Group approved openings by level, then host element, in register order. */
export function groupRegister(rows: Opening[]): { level: string; hosts: { host: string; items: Opening[] }[] }[] {
  const levels = new Map<string, Map<string, Opening[]>>();
  for (const r of rows) {
    const level = r.level || '';
    const host = r.host_element_name || r.host_stable_id || '';
    if (!levels.has(level)) levels.set(level, new Map());
    const hosts = levels.get(level)!;
    if (!hosts.has(host)) hosts.set(host, []);
    hosts.get(host)!.push(r);
  }
  return [...levels.entries()].map(([level, hosts]) => ({
    level,
    hosts: [...hosts.entries()].map(([host, items]) => ({ host, items })),
  }));
}
