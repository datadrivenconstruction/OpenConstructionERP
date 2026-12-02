// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// Issuing minutes files the PDF in the project CDE. These calls preview where it
// goes, list the revisions and start a corrected one.

import { apiGet, apiPost, apiPut } from '@/shared/lib/api';
import type { Minutes } from './api';

export interface MinutesIssueOptions {
  /** Overrides the project folder template for this issue, e.g. "Meetings/Weekly". */
  folder?: string;
  locale?: string;
  change_summary?: string;
  distribute?: boolean;
  create_transmittal?: boolean;
}

export interface MinutesFolderPreview {
  folder: string;
  folder_template: string;
  file_name: string;
  container_code: string;
  next_revision: number;
  existing_container: boolean;
  suitability_code: string;
  cde_state: string;
  naming_violations: Array<{ code?: string; field?: string; value?: string }>;
  recipients: number;
  problems: string[];
}

export interface MinutesRevision {
  id: string;
  meeting_id: string;
  revision_number: number;
  status: 'draft' | 'issued' | 'superseded';
  is_current: boolean;
  change_summary: string | null;
  issued_at: string | null;
  issued_by: string | null;
  document_id: string | null;
  cde_container_id: string | null;
  cde_revision_id: string | null;
  storage_folder: string | null;
  cde_revision_code: string | null;
}

export interface MinutesSettings {
  folder_template: string;
  distribute_on_issue: boolean;
  create_transmittal: boolean;
}

export interface MeetingSeriesSummary {
  series_id: string;
  title: string;
  meeting_type: string;
  recurrence_rule: string | null;
  meetings: number;
  last_meeting_id: string | null;
  last_meeting_date: string | null;
  next_meeting_date: string | null;
  open_actions: number;
  overdue_actions: number;
  folder: string;
}

export async function issueMinutesWithOptions(
  meetingId: string,
  options: MinutesIssueOptions,
): Promise<Minutes> {
  return apiPost<Minutes, MinutesIssueOptions>(`/v1/meetings/${meetingId}/minutes/issue/`, options);
}

export async function fetchMinutesIssuePreview(
  meetingId: string,
  folder?: string,
): Promise<MinutesFolderPreview> {
  const qs = folder ? `?folder=${encodeURIComponent(folder)}` : '';
  return apiGet<MinutesFolderPreview>(`/v1/meetings/${meetingId}/minutes/issue-preview/${qs}`);
}

export async function fetchMinutesRevisions(meetingId: string): Promise<MinutesRevision[]> {
  const page = await apiGet<{ items: MinutesRevision[] }>(`/v1/meetings/${meetingId}/minutes/revisions/`);
  return page.items;
}

export async function reviseMinutes(meetingId: string, changeSummary?: string): Promise<Minutes> {
  const qs = changeSummary ? `?change_summary=${encodeURIComponent(changeSummary)}` : '';
  return apiPost<Minutes>(`/v1/meetings/${meetingId}/minutes/revise/${qs}`);
}

export async function fetchMinutesSettings(projectId: string): Promise<MinutesSettings> {
  return apiGet<MinutesSettings>(`/v1/meetings/minutes-settings/?project_id=${projectId}`);
}

export async function saveMinutesSettings(
  projectId: string,
  data: MinutesSettings,
): Promise<MinutesSettings> {
  return apiPut<MinutesSettings, MinutesSettings>(
    `/v1/meetings/minutes-settings/?project_id=${projectId}`,
    data,
  );
}

export async function fetchMeetingSeries(projectId: string): Promise<MeetingSeriesSummary[]> {
  const page = await apiGet<{ items: MeetingSeriesSummary[] }>(`/v1/meetings/series/?project_id=${projectId}`);
  return page.items;
}

/** Where the stored minutes document lives in the CDE. */
export function cdeContainerLink(containerId: string): string {
  return `/cde?container=${encodeURIComponent(containerId)}`;
}

export function documentDownloadUrl(documentId: string): string {
  return `/api/v1/documents/${documentId}/download/`;
}
