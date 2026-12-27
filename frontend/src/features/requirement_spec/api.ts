// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// REST client for the requirement specification of a project: source profiles,
// sources and their review, engineering articles, targets, releases and
// verification records.
//
// Backend module: backend/app/modules/requirement_spec/router.py, mounted at
// /api/v1/requirement-spec/. Every route lives under /projects/{project_id}/.
// Each call writes its full path as a literal so the route check of the repo can
// compare it with the router. Errors arrive as `detail = {code, message, ...}`
// with the sentence already in the reader's language.

import { downloadRecordPdf } from '@/shared/lib/documentExport';
import { ApiError, apiDelete, apiGet, apiPatch, apiPost, fetchWithAuth, getErrorMessage } from '@/shared/lib/api';

export type SourceKind = 'document' | 'model' | 'import' | 'manual';
export type ElementScheme = 'element_key' | 'ifc' | 'any';
export type SourceStatus = 'registered' | 'extracted' | 'reviewed' | 'stale' | 'failed';
export type ArticleKind = 'material' | 'component' | 'assembly' | 'service';
export type SelectorKind = 'element_key' | 'ifc_class' | 'ifc_guid' | 'any';
export type LinkSource = 'manual' | 'extracted' | 'ai';
export type Outcome = 'pass' | 'fail' | 'waived' | 'pending';
export type ReleaseState = 'none' | 'current' | 'stale';

export const SOURCE_KINDS: SourceKind[] = ['document', 'model', 'import', 'manual'];
export const ELEMENT_SCHEMES: ElementScheme[] = ['element_key', 'ifc', 'any'];
export const ARTICLE_KINDS: ArticleKind[] = ['material', 'component', 'assembly', 'service'];
export const SELECTOR_KINDS: SelectorKind[] = ['any', 'element_key', 'ifc_class', 'ifc_guid'];
export const OUTCOMES: Outcome[] = ['pass', 'fail', 'waived', 'pending'];
export const VERIFICATION_METHODS = ['inspection', 'analysis', 'demonstration', 'test', 'document_review', 'model_check'] as const;
/** The requirement fields a profile can map a source column onto (resolver.SOURCE_FIELDS). */
export const SOURCE_FIELDS = [
  'entity',
  'attribute',
  'constraint_type',
  'constraint_value',
  'unit',
  'category',
  'priority',
  'verification_method',
  'originator',
  'rationale',
  'source_ref',
] as const;

export interface Finding {
  code: string;
  severity: 'error' | 'warning';
  ref: string;
}

export interface Profile {
  id: string;
  code: string;
  name: string;
  source_kind: SourceKind;
  element_scheme: ElementScheme;
  mapping: { columns?: Record<string, string>; defaults?: Record<string, string> };
  is_active: boolean;
}

export interface Source {
  id: string;
  profile_id: string;
  source_ref: string;
  source_hash: string;
  status: SourceStatus;
  requirement_set_id: string | null;
  requirement_count: number;
  extracted_at: string | null;
  reviewed_at: string | null;
  note: string;
}

export interface RejectedRow {
  /** 1-based position in the rows sent. */
  row: number;
  problems: RowProblem[];
}

export type RowProblem = 'entity_missing' | 'attribute_missing' | 'operator_unknown' | 'value_missing' | 'too_long';

export interface IngestResult {
  /** Null only on a dry run of a source that was never read. */
  state: Source | null;
  created: number;
  duplicates: number;
  skipped: number;
  rejected: RejectedRow[];
  orphaned: string[];
  unchanged: boolean;
  dry_run: boolean;
}

export interface XlsxSheet {
  sheet: string;
  sheets: string[];
  header_row: number;
  columns: string[];
  rows: Record<string, string>[];
  /** The sheet's own row number of each row, for pointing at a bad row. */
  row_numbers: number[];
  truncated: boolean;
  source_hash: string;
}

export type ResolutionState = 'ambiguous' | 'suggested' | 'missing' | 'not_applicable';

export interface ResolutionCandidate {
  target_id: string;
  article_id: string;
  article_code: string;
  article_title: string;
  selector_kind: SelectorKind;
  selector_ref: string;
  link_source: LinkSource;
  confidence: number | null;
}

export interface ResolutionItem {
  requirement: RequirementRef;
  state: ResolutionState;
  candidates: ResolutionCandidate[];
  note: string;
}

export interface ResolutionQueue {
  items: ResolutionItem[];
  counts: Record<ResolutionState | 'resolved', number>;
}

export type ResolutionAction = 'confirm' | 'not_applicable' | 'reopen';

export interface ArticleSummary {
  id: string;
  code: string;
  title: string;
  article_kind: ArticleKind;
  status: 'draft' | 'released';
  released_version: number;
}

export interface RequirementRef {
  id: string;
  entity: string;
  attribute: string;
  constraint_type: string;
  constraint_value: string;
  unit: string;
  category: string;
  priority: string;
  verification_method: string;
  source_ref: string;
}

export interface Target {
  id: string;
  requirement_id: string;
  selector_kind: SelectorKind;
  selector_ref: string;
  link_source: LinkSource;
  confidence: number | null;
  confirmed: boolean;
  requirement?: RequirementRef | null;
}

export interface SpecLine {
  requirement_id: string;
  entity: string;
  attribute: string;
  constraint_type: string;
  constraint_value: string;
  unit: string;
  category: string;
  priority: string;
  verification_method: string;
  source_ref: string;
  selector_kind: SelectorKind;
  selector_ref: string;
}

export interface Release {
  id: string;
  article_id: string;
  version_no: number;
  status: 'current' | 'superseded';
  snapshot_hash: string;
  line_count: number;
  brief_issue_id: string | null;
  released_at: string;
  note: string;
  snapshot?: { lines?: SpecLine[] };
}

export interface VerificationSummary {
  release_id: string | null;
  pass: number;
  fail: number;
  waived: number;
  pending: number;
  unverified: number;
  total: number;
}

/** A BOQ item as the specification sees it: never a rate, a quantity or a total. */
export interface BoqItem {
  position_id: string;
  ordinal: string;
  description: string;
  unit: string;
  boq_name: string;
}

export interface LinkedBoqItem extends BoqItem {
  link_source: string;
  /** False for a link AI proposed that nobody confirmed; it is not printed. */
  confirmed: boolean;
}

export interface Article extends ArticleSummary {
  description: string;
  attributes: Record<string, unknown>;
  spec_hash: string;
  release_state: ReleaseState;
  targets: Target[];
  lines: SpecLine[];
  /** Linked BOQ items per requirement id; a requirement without links has no entry. */
  boq_links?: Record<string, LinkedBoqItem[]>;
  findings: Finding[];
  source_findings: Finding[];
  releases: Release[];
  verification: VerificationSummary;
}

export interface Verification {
  id: string;
  article_id: string;
  release_id: string | null;
  requirement_id: string;
  method: string;
  outcome: Outcome;
  actual_value: string;
  evidence_ref: string;
  note: string;
  verified_at: string;
}

export interface ProfileCreate {
  code: string;
  name: string;
  source_kind: SourceKind;
  element_scheme: ElementScheme;
  mapping: { columns: Record<string, string> };
}

export interface IngestBody {
  profile_code: string;
  source_ref: string;
  source_hash: string;
  rows: Record<string, string>[];
  /** Replaces the profile's column map for this read: requirement field -> source column. */
  columns?: Record<string, string>;
  dry_run?: boolean;
}

export interface ArticleCreate {
  code: string;
  title: string;
  description: string;
  article_kind: ArticleKind;
}

export interface TargetCreate {
  requirement_id: string;
  selector_kind: SelectorKind;
  selector_ref: string;
}

export interface VerificationCreate {
  requirement_id: string;
  method: string;
  outcome: Outcome;
  actual_value: string;
  evidence_ref: string;
  note: string;
}

export const reqSpecKeys = {
  all: (projectId: string) => ['requirement-spec', projectId] as const,
  profiles: (projectId: string) => ['requirement-spec', projectId, 'profiles'] as const,
  sources: (projectId: string) => ['requirement-spec', projectId, 'sources'] as const,
  articles: (projectId: string) => ['requirement-spec', projectId, 'articles'] as const,
  article: (projectId: string, articleId: string) => ['requirement-spec', projectId, 'article', articleId] as const,
  verifications: (projectId: string, articleId: string) =>
    ['requirement-spec', projectId, 'verifications', articleId] as const,
  release: (projectId: string, releaseId: string) => ['requirement-spec', projectId, 'release', releaseId] as const,
  boqItems: (projectId: string, q: string) => ['requirement-spec', projectId, 'boq-items', q] as const,
  resolution: (projectId: string) => ['requirement-spec', projectId, 'resolution'] as const,
};

/* ── Profiles and sources ────────────────────────────────────────────── */

export function listProfiles(projectId: string): Promise<{ items: Profile[] }> {
  return apiGet<{ items: Profile[] }>(`/v1/requirement-spec/projects/${projectId}/profiles`);
}

export function createProfile(projectId: string, body: ProfileCreate): Promise<Profile> {
  return apiPost<Profile, ProfileCreate>(`/v1/requirement-spec/projects/${projectId}/profiles`, body);
}

export function setProfileActive(projectId: string, profileId: string, isActive: boolean): Promise<Profile> {
  return apiPatch<Profile, { is_active: boolean }>(
    `/v1/requirement-spec/projects/${projectId}/profiles/${profileId}`,
    { is_active: isActive },
  );
}

export function listSources(projectId: string): Promise<{ items: Source[]; findings: Finding[] }> {
  return apiGet<{ items: Source[]; findings: Finding[] }>(`/v1/requirement-spec/projects/${projectId}/sources`);
}

export function ingestSource(projectId: string, body: IngestBody): Promise<IngestResult> {
  return apiPost<IngestResult, IngestBody>(`/v1/requirement-spec/projects/${projectId}/sources/ingest`, body);
}

/** Read one sheet of an .xlsx into rows for the preview; the server stores nothing. */
export async function parseXlsx(projectId: string, file: File, profileCode: string, sheet?: string): Promise<XlsxSheet> {
  const form = new FormData();
  form.append('file', file);
  form.append('profile_code', profileCode);
  if (sheet) form.append('sheet', sheet);
  const res = await fetchWithAuth(`/api/v1/requirement-spec/projects/${projectId}/sources/parse-xlsx`, { method: 'POST', body: form });
  const body: unknown = await res.json().catch(() => null);
  if (!res.ok) throw new ApiError(res.status, res.statusText, body);
  return body as XlsxSheet;
}

export function checkSource(
  projectId: string,
  body: { profile_code: string; source_ref: string; source_hash: string },
): Promise<Source> {
  return apiPost<Source, typeof body>(`/v1/requirement-spec/projects/${projectId}/sources/check`, body);
}

export function reviewSource(projectId: string, sourceId: string): Promise<Source> {
  return apiPost<Source>(`/v1/requirement-spec/projects/${projectId}/sources/${sourceId}/review`);
}

/* ── Articles and targets ────────────────────────────────────────────── */

export function listArticles(projectId: string): Promise<{ items: ArticleSummary[]; total: number }> {
  return apiGet<{ items: ArticleSummary[]; total: number }>(`/v1/requirement-spec/projects/${projectId}/articles`);
}

export function createArticle(projectId: string, body: ArticleCreate): Promise<Article> {
  return apiPost<Article, ArticleCreate>(`/v1/requirement-spec/projects/${projectId}/articles`, body);
}

export function getArticle(projectId: string, articleId: string): Promise<Article> {
  return apiGet<Article>(`/v1/requirement-spec/projects/${projectId}/articles/${articleId}`);
}

export function linkTarget(projectId: string, articleId: string, body: TargetCreate): Promise<Target> {
  return apiPost<Target, TargetCreate>(
    `/v1/requirement-spec/projects/${projectId}/articles/${articleId}/targets`,
    body,
  );
}

export function confirmTarget(projectId: string, targetId: string): Promise<Target> {
  return apiPost<Target>(`/v1/requirement-spec/projects/${projectId}/targets/${targetId}/confirm`);
}

export function removeTarget(projectId: string, targetId: string): Promise<void> {
  return apiDelete(`/v1/requirement-spec/projects/${projectId}/targets/${targetId}`);
}

/* ── BOQ items of a requirement ───────────────────────────────────────── */

export function searchBoqItems(projectId: string, q: string): Promise<{ items: BoqItem[]; truncated: boolean }> {
  return apiGet<{ items: BoqItem[]; truncated: boolean }>(
    `/v1/requirement-spec/projects/${projectId}/boq-items?q=${encodeURIComponent(q)}`,
  );
}

export function linkBoqItem(projectId: string, articleId: string, body: { requirement_id: string; position_id: string }): Promise<Article> {
  return apiPost<Article, typeof body>(`/v1/requirement-spec/projects/${projectId}/articles/${articleId}/boq-links`, body);
}

export function unlinkBoqItem(projectId: string, articleId: string, requirementId: string, positionId: string): Promise<void> {
  return apiDelete(`/v1/requirement-spec/projects/${projectId}/articles/${articleId}/boq-links/${requirementId}/${positionId}`);
}

/* ── Element resolution ──────────────────────────────────────────────── */

export function getResolution(projectId: string): Promise<ResolutionQueue> {
  return apiGet<ResolutionQueue>(`/v1/requirement-spec/projects/${projectId}/resolution`);
}

export function resolveRequirement(
  projectId: string,
  requirementId: string,
  body: { action: ResolutionAction; target_ids?: string[]; note?: string },
): Promise<{ requirement_id: string; state: ResolutionState | 'resolved' }> {
  return apiPost<{ requirement_id: string; state: ResolutionState | 'resolved' }, typeof body>(
    `/v1/requirement-spec/projects/${projectId}/requirements/${requirementId}/resolution`,
    body,
  );
}

/* ── Releases and verification ───────────────────────────────────────── */

export function releaseArticle(projectId: string, articleId: string, note: string): Promise<Release> {
  return apiPost<Release, { note: string }>(
    `/v1/requirement-spec/projects/${projectId}/articles/${articleId}/release`,
    { note },
  );
}

export function getRelease(projectId: string, releaseId: string): Promise<Release> {
  return apiGet<Release>(`/v1/requirement-spec/projects/${projectId}/releases/${releaseId}`);
}

/** The printable sheet of one release: its frozen lines, no prices. */
export function downloadReleaseSheet(projectId: string, release: Release, articleCode: string, locale: string): Promise<void> {
  return downloadRecordPdf(
    `/v1/requirement-spec/projects/${projectId}/releases/${release.id}/sheet.pdf`,
    locale,
    `specification-${articleCode}-v${release.version_no}`,
  );
}

export function listVerifications(projectId: string, articleId: string): Promise<{ items: Verification[] }> {
  return apiGet<{ items: Verification[] }>(
    `/v1/requirement-spec/projects/${projectId}/articles/${articleId}/verifications`,
  );
}

export function recordVerification(projectId: string, articleId: string, body: VerificationCreate): Promise<Verification> {
  return apiPost<Verification, VerificationCreate>(
    `/v1/requirement-spec/projects/${projectId}/articles/${articleId}/verifications`,
    body,
  );
}

/* ── Errors ──────────────────────────────────────────────────────────── */

/** The sentence the server wrote for a refusal (already translated), else the generic message. */
export function refusalText(err: unknown): string {
  if (err instanceof ApiError) {
    const body = err.body as { detail?: unknown } | null;
    const detail = body && typeof body === 'object' ? body.detail : null;
    if (detail && typeof detail === 'object' && !Array.isArray(detail)) {
      const message = (detail as { message?: unknown }).message;
      if (typeof message === 'string' && message.trim()) return message;
    }
  }
  return getErrorMessage(err);
}
