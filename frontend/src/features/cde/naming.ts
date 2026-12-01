// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// Document naming masks: the API behind /v1/cde/naming and the reading of a
// blocked upload's 422 so an upload dialog can offer the suggested name.

import { apiDelete, apiGet, apiPost, apiPut } from '@/shared/lib/api';

export type NamingMode = 'off' | 'warn' | 'block';
export type NamingFileKind = 'document' | 'sheet' | 'photo' | 'container';

export interface NamingCodeEntry {
  code: string;
  labels?: Record<string, string>;
}

export interface NamingField {
  code: string;
  pattern?: string | null;
  code_list?: NamingCodeEntry[] | null;
  pad?: number | null;
  joiner?: string | null;
  required?: boolean;
  default?: string | null;
  length_min?: number | null;
  length_max?: number | null;
  labels?: Record<string, string>;
}

export interface NamingScheme {
  separator: string;
  case: string;
  max_length?: number | null;
  allowed_chars?: string | null;
  forbid_metadata?: boolean;
  applies_to: NamingFileKind[];
  fields: NamingField[];
}

export interface NamingPreset {
  id: string;
  standard: string;
  countries: string[];
  review_status: string;
  source_title?: string;
  source_url?: string;
  labels: Record<string, string>;
  scheme: NamingScheme;
}

export interface NamingRules {
  mode: NamingMode;
  active: boolean;
  preset_id: string;
  source: 'project' | 'folder' | 'none' | string;
  mode_source: string;
  folder_id: string | null;
  scheme: NamingScheme | null;
  mask: string | null;
}

export interface NamingSettings extends NamingRules {
  configured: boolean;
  suggested_preset_id: string;
  folder_overrides: { folder_id: string; mode: NamingMode | null; preset_id: string; has_scheme: boolean }[];
}

export interface NamingFolderRow {
  folder_id: string;
  parent_id: string | null;
  code: string;
  name: string;
  name_key: string | null;
  override: { mode: NamingMode | null; preset_id: string; has_scheme: boolean } | null;
  effective: NamingRules;
}

export interface NamingPart {
  code: string;
  value: string;
  required: boolean;
  ok: boolean;
  issue: string | null;
  expected: string | null;
}

export interface NamingViolation {
  code: string;
  field: string | null;
  value?: string | null;
  expected?: string | null;
}

export interface NamingCheck {
  valid: boolean;
  configured: boolean;
  filename: string;
  parts: NamingPart[];
  violations: NamingViolation[];
  suggestion?: string | null;
  mask?: string | null;
  mode?: string;
  source?: string;
}

const q = (projectId: string) => `project_id=${encodeURIComponent(projectId)}`;

export const fetchNamingPresets = () => apiGet<{ items: NamingPreset[] }>('/v1/cde/naming/presets/');

export const fetchNamingSettings = (projectId: string) =>
  apiGet<NamingSettings>(`/v1/cde/naming/?${q(projectId)}`);

export const saveNamingSettings = (
  projectId: string,
  body: { mode: NamingMode; preset_id: string; scheme?: NamingScheme | null },
) => apiPut<NamingSettings>(`/v1/cde/naming/?${q(projectId)}`, body);

export const fetchNamingFolders = (projectId: string) =>
  apiGet<{ items: NamingFolderRow[] }>(`/v1/cde/naming/folders/?${q(projectId)}`);

export const saveFolderNaming = (
  projectId: string,
  folderId: string,
  body: { mode?: NamingMode | null; preset_id?: string | null; scheme?: NamingScheme | null },
) => apiPut<NamingRules>(`/v1/cde/naming/folders/${folderId}?${q(projectId)}`, body);

export const deleteFolderNaming = (projectId: string, folderId: string) =>
  apiDelete(`/v1/cde/naming/folders/${folderId}?${q(projectId)}`);

export const testNamingName = (
  projectId: string,
  body: { name: string; folder_id?: string | null; scheme?: NamingScheme | null; file_kind?: NamingFileKind },
) => apiPost<NamingCheck>(`/v1/cde/naming/test/?${q(projectId)}`, body);

/** What a blocked upload tells the user: the refused name, the fields at fault and a fix. */
export interface NamingRefusal {
  filename: string;
  message: string;
  suggestion: string | null;
  violations: NamingViolation[];
  parts: NamingPart[];
}

/** Read the 422 detail of a blocked name; null for any other error body. */
export function namingRefusalFrom(body: unknown): NamingRefusal | null {
  if (!body || typeof body !== 'object') return null;
  const detail = (body as { detail?: unknown }).detail;
  if (!detail || typeof detail !== 'object' || Array.isArray(detail)) return null;
  const d = detail as Record<string, unknown>;
  if (d.code !== 'naming_mask_invalid') return null;
  return {
    filename: typeof d.filename === 'string' ? d.filename : '',
    message: typeof d.message === 'string' ? d.message : '',
    suggestion: typeof d.suggestion === 'string' && d.suggestion ? d.suggestion : null,
    violations: Array.isArray(d.violations) ? (d.violations as NamingViolation[]) : [],
    parts: Array.isArray(d.parts) ? (d.parts as NamingPart[]) : [],
  };
}

/** Thrown by raw-fetch uploads when the naming mask refuses the file name. */
export class NamingRefusalError extends Error {
  constructor(public readonly refusal: NamingRefusal) {
    super(refusal.message || refusal.filename);
    this.name = 'NamingRefusalError';
  }
}

/** The fields at fault, de-duplicated, for a one-line summary. */
export function failingFields(refusal: Pick<NamingRefusal, 'violations'>): string[] {
  return Array.from(new Set(refusal.violations.map((v) => v.field).filter((f): f is string => !!f)));
}

/** The same bytes under another name, for a one-click retry with the suggestion. */
export function renamedFile(file: File, name: string): File {
  return new File([file], name, { type: file.type, lastModified: file.lastModified });
}
