// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Client for the takeoff import / export endpoints (`/v1/takeoff/import/*`,
 * `/v1/takeoff/export/*`). Uploads are multipart, downloads are blobs, so the
 * JSON helpers in `shared/lib/api` do not fit; both go through `fetchWithAuth`
 * to inherit token refresh and the digit-system header.
 */

import { API_BASE, extractErrorMessageFromBody, fetchWithAuth, triggerDownload } from '@/shared/lib/api';
import type { ImportMapping, ImportPreview, ConditionChoice } from './importModel';


/** Error with the machine code the server sent (`import_file:bad_xlsx`, `import_changed`, ...). */
export class IoError extends Error {
  readonly code: string;
  readonly status: number;
  constructor(code: string, status: number) {
    super(code);
    this.name = 'IoError';
    this.code = code;
    this.status = status;
  }
}

async function failure(res: Response): Promise<IoError> {
  let detail = '';
  try {
    detail = extractErrorMessageFromBody(await res.json()) ?? '';
  } catch {
    /* not JSON */
  }
  return new IoError(detail || `http_${res.status}`, res.status);
}

function importForm(projectId: string, file: File, mapping: ImportMapping | null): FormData {
  const form = new FormData();
  form.set('project_id', projectId);
  form.set('mapping', mapping ? JSON.stringify(mapping) : '');
  form.set('file', file, file.name);
  return form;
}

export async function previewImport(
  projectId: string,
  file: File,
  mapping: ImportMapping | null,
  signal?: AbortSignal,
): Promise<ImportPreview> {
  const res = await fetchWithAuth(`${API_BASE}/v1/takeoff/import/preview/`, {
    method: 'POST',
    body: importForm(projectId, file, mapping),
    signal,
  });
  if (!res.ok) throw await failure(res);
  return (await res.json()) as ImportPreview;
}

export interface CommitResult {
  batch_id: string;
  created: number;
  skipped: number;
  errors: number;
  totals: Record<string, string>;
  linked: number;
}

export async function commitImport(args: {
  projectId: string;
  file: File;
  mapping: ImportMapping;
  conditions: Record<string, ConditionChoice>;
  digest: string;
  documentId?: string | null;
  allowDuplicate?: boolean;
  /** Lets the caller poll {@link importProgress} while a large import is written. */
  jobId?: string;
}): Promise<CommitResult> {
  const form = importForm(args.projectId, args.file, args.mapping);
  form.set('conditions', JSON.stringify(args.conditions));
  form.set('digest', args.digest);
  form.set('document_id', args.documentId ?? '');
  form.set('allow_duplicate', args.allowDuplicate ? 'true' : 'false');
  form.set('job_id', args.jobId ?? '');
  const res = await fetchWithAuth(`${API_BASE}/v1/takeoff/import/commit/`, { method: 'POST', body: form });
  if (!res.ok) throw await failure(res);
  return (await res.json()) as CommitResult;
}

export interface ImportProgress {
  done: number;
  total: number;
  state: 'running' | 'done' | 'unknown';
}

export async function importProgress(jobId: string): Promise<ImportProgress> {
  const res = await fetchWithAuth(`${API_BASE}/v1/takeoff/import/progress/${encodeURIComponent(jobId)}/`);
  if (!res.ok) throw await failure(res);
  return (await res.json()) as ImportProgress;
}

export async function undoImport(
  projectId: string,
  batchId: string,
): Promise<{ batch_id: string; removed: number; was_linked: number }> {
  const res = await fetchWithAuth(
    `${API_BASE}/v1/takeoff/import/batches/${encodeURIComponent(batchId)}/?project_id=${encodeURIComponent(projectId)}`,
    { method: 'DELETE' },
  );
  if (!res.ok) throw await failure(res);
  return res.json();
}

/* ── export ─────────────────────────────────────────────────────────── */

export type ExportFormat = 'xlsx' | 'dxf' | 'pdf';

export interface ExportScopeBody {
  project_id: string;
  document_ids?: string[] | null;
  groups?: string[] | null;
  pages?: number[] | null;
}

export interface Preflight {
  total: number;
  drawable: number;
  measured_outside: number;
  uncalibrated: number;
  annotations: number;
  deductions: number;
  groups: { name: string; color: string | null; rows: number }[];
  documents: { id: string; name: string; rows: number; pages: number[]; pdf: boolean }[];
}

export async function exportPreflight(scope: ExportScopeBody, signal?: AbortSignal): Promise<Preflight> {
  const res = await fetchWithAuth(`${API_BASE}/v1/takeoff/export/preflight/`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(scope),
    signal,
  });
  if (!res.ok) throw await failure(res);
  return (await res.json()) as Preflight;
}

export interface ExportOutcome {
  filename: string;
  bytes: number;
  report: Record<string, unknown>;
}

function filenameOf(disposition: string | null, fallback: string): string {
  const star = disposition?.match(/filename\*=UTF-8''([^;]+)/i);
  if (star?.[1]) {
    try {
      return decodeURIComponent(star[1].replace(/^"|"$/g, ''));
    } catch {
      /* fall through to the plain form */
    }
  }
  const plain = disposition?.match(/filename="?([^";]+)"?/i);
  return plain?.[1] ?? fallback;
}

export async function runExport(
  format: ExportFormat,
  body: ExportScopeBody & Record<string, unknown>,
): Promise<ExportOutcome> {
  const res = await fetchWithAuth(`${API_BASE}/v1/takeoff/export/${format}/`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
  if (!res.ok) throw await failure(res);
  const blob = await res.blob();
  const filename = filenameOf(res.headers.get('Content-Disposition'), `takeoff.${format}`);
  let report: Record<string, unknown> = {};
  try {
    report = JSON.parse(res.headers.get('X-Export-Report') ?? '{}');
  } catch {
    /* an oversized header is truncated server-side; the file is still good */
  }
  triggerDownload(blob, filename);
  return { filename, bytes: blob.size, report };
}
