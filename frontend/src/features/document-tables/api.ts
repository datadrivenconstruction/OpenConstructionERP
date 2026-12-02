// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * API client for the document tables round trip
 * (`/api/v1/document-tables/`): extract, export, diff, new version, push.
 */

import { apiGet, apiPost, fetchWithAuth, extractErrorMessageFromBody, API_BASE } from '@/shared/lib/api';

export type ColumnKind = 'text' | 'number' | 'unit';

export interface TableColumn {
  key: string;
  header: string;
  kind: ColumnKind;
  decimal_mark?: string | null;
}

export interface TableRow {
  id: string;
  cells: string[];
}

export interface ExtractedTable {
  index: number;
  page?: number | null;
  sheet?: string | null;
  title: string;
  columns: TableColumn[];
  rows: TableRow[];
  warnings: string[];
}

export interface TableSet {
  id: string;
  project_id: string;
  source_kind: 'document' | 'bim_model';
  source_id: string;
  source_name: string;
  source_format: string;
  source_version: number | null;
  status: 'extracted' | 'exported';
  tables: ExtractedTable[];
  selected: number[];
  current_tables: ExtractedTable[];
  info: Record<string, unknown>;
  schedule_document_id: string | null;
  schedule_version: number;
  created_at: string;
}

export interface TableSetSummary {
  id: string;
  source_id: string;
  source_name: string;
  status: string;
  table_count: number;
  schedule_document_id: string | null;
  schedule_version: number;
  created_at: string;
}

export interface CellChange {
  column: string;
  old: string;
  new: string;
}

export interface TableDiff {
  index: number;
  title: string;
  columns_added: string[];
  columns_removed: string[];
  rows_added: { cells: Record<string, string> }[];
  rows_removed: { id: string; cells: Record<string, string> }[];
  rows_changed: { id: string; changes: CellChange[] }[];
  unchanged: number;
  matched_by: string;
  warnings: string[];
}

export interface ValidationSummary {
  status?: string;
  errors?: { rule_id: string; message: string; element_ref?: string }[];
  warnings?: { rule_id: string; message: string; element_ref?: string }[];
}

export interface DiffResult {
  set_id: string;
  base_version: number;
  tables: TableDiff[];
  totals: Record<string, number>;
  empty: boolean;
  validation: ValidationSummary;
}

export type PushTarget = 'boq' | 'requirements' | 'procurement';

export interface MappingTemplate {
  id: string;
  name: string;
  target: PushTarget;
  column_map: Record<string, string>;
}

export interface PushResult {
  target: PushTarget;
  target_id: string | null;
  created: number;
  skipped: { row_id: string; reason: string; fields?: string[]; detail?: string }[];
  template_id: string | null;
}

const BASE = '/v1/document-tables';

async function postFile<T>(path: string, file: File, extra?: Record<string, string>): Promise<T> {
  const form = new FormData();
  form.append('file', file);
  for (const [k, v] of Object.entries(extra ?? {})) form.append(k, v);
  const res = await fetchWithAuth(`${API_BASE}${path}`, { method: 'POST', body: form });
  const body: unknown = await res.json().catch(() => null);
  if (!res.ok) {
    throw new Error(extractErrorMessageFromBody(body) ?? res.statusText);
  }
  return body as T;
}

export const documentTablesApi = {
  listSets: (projectId: string, sourceId: string) =>
    apiGet<{ items: TableSetSummary[] }>(
      `${BASE}/sets/?project_id=${encodeURIComponent(projectId)}&source_id=${encodeURIComponent(sourceId)}`,
    ).then((r) => r.items),
  getSet: (id: string) => apiGet<TableSet>(`${BASE}/sets/${id}`),
  extract: (documentId: string) => apiPost<TableSet>(`${BASE}/documents/${documentId}/extract/`, {}),
  bimSchedule: (projectId: string, modelId: string) =>
    apiPost<TableSet>(`${BASE}/bim-schedules/`, { project_id: projectId, model_id: modelId }),
  exportSet: (id: string, tableIndices: number[]) =>
    apiPost<{ set: TableSet; schedule_document_id: string; schedule_version: number; file_name: string }>(
      `${BASE}/sets/${id}/export/`,
      { table_indices: tableIndices },
    ),
  diff: (id: string, file: File) => postFile<DiffResult>(`${BASE}/sets/${id}/diff/`, file),
  createVersion: (id: string, file: File, notes?: string) =>
    postFile<{ set: TableSet; schedule_version: number; totals: Record<string, number> }>(
      `${BASE}/sets/${id}/versions/`,
      file,
      notes ? { notes } : undefined,
    ),
  listMappings: (projectId: string, target: string) =>
    apiGet<{ items: MappingTemplate[] }>(
      `${BASE}/mappings/?project_id=${encodeURIComponent(projectId)}&target=${encodeURIComponent(target)}`,
    ).then((r) => r.items),
  push: (
    id: string,
    body: {
      table_index: number;
      target: PushTarget;
      target_id?: string | null;
      column_map: Record<string, string>;
      template_id?: string | null;
      save_template_as?: string | null;
    },
  ) => apiPost<PushResult>(`${BASE}/sets/${id}/push/`, body),
};
