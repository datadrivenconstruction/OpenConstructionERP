// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Notifications API client — preferences + event-type catalogue
 * (Wave 3 / T9).
 *
 * The legacy list / mark-read / delete endpoints stay where they are
 * (inlined in NotificationsPage.tsx) so this file is additive only.
 */

import { apiGet, apiPost, apiPut } from '@/shared/lib/api';

export type NotificationChannel =
  | 'email'
  | 'inapp'
  | 'webhook'
  | 'telegram'
  | 'slack'
  | 'teams'
  | 'discord'
  | 'whatsapp'
  | 'none';
export type NotificationDigest = 'realtime' | 'hourly' | 'daily';

export interface NotificationPreference {
  id: string;
  user_id: string;
  event_type: string;
  channel: NotificationChannel;
  enabled: boolean;
  digest: NotificationDigest;
  created_at: string;
  updated_at: string;
}

export interface NotificationPreferenceRequest {
  event_type: string;
  channel: NotificationChannel;
  enabled: boolean;
  digest: NotificationDigest;
}

export interface NotificationEventType {
  event_type: string;
  module: string;
  description: string;
}

/**
 * Fetch every notification preference row for the current user.
 *
 * Endpoint: ``GET /v1/notifications/preferences/``
 */
export async function getPreferences(): Promise<NotificationPreference[]> {
  return apiGet<NotificationPreference[]>('/v1/notifications/preferences/');
}

/**
 * Upsert a single (event_type, channel) preference for the current user.
 *
 * Endpoint: ``POST /v1/notifications/preferences/``
 */
export async function setPreference(
  body: NotificationPreferenceRequest,
): Promise<NotificationPreference> {
  return apiPost<NotificationPreference, NotificationPreferenceRequest>(
    '/v1/notifications/preferences/',
    body,
  );
}

/**
 * Fetch the catalogue of known event types the platform may emit.
 *
 * Endpoint: ``GET /v1/notifications/event-types/``
 */
export async function getEventTypes(): Promise<NotificationEventType[]> {
  return apiGet<NotificationEventType[]>('/v1/notifications/event-types/');
}

// ── Grouped event digest ─────────────────────────────────────────────────

export type DigestChannel =
  | 'email'
  | 'inapp'
  | 'telegram'
  | 'slack'
  | 'teams'
  | 'discord'
  | 'whatsapp';
export type DigestFrequency = 'hourly' | 'daily';

export interface DigestSettings {
  enabled: boolean;
  frequency: DigestFrequency;
  channels: DigestChannel[];
  send_hour: number;
  quiet_start: number | null;
  quiet_end: number | null;
  timezone: string | null;
  locale: string | null;
  ai_summary: boolean;
  project_ids: string[];
  last_sent_at: string | null;
  profile_timezone: string | null;
  profile_locale: string | null;
  available_channels: DigestChannel[];
}

export type DigestSettingsPatch = Partial<
  Pick<
    DigestSettings,
    | 'enabled'
    | 'frequency'
    | 'channels'
    | 'send_hour'
    | 'quiet_start'
    | 'quiet_end'
    | 'timezone'
    | 'locale'
    | 'ai_summary'
  >
>;

export interface DigestPreview {
  subject: string;
  text: string;
  count: number;
  ai_summary: string | null;
  sent: boolean | null;
  reason: string | null;
  channels: Record<string, boolean>;
}

export interface ProjectDigestConnector {
  id: string;
  type: string;
  name: string;
}

export interface ProjectDigest {
  project_id: string;
  enabled: boolean;
  frequency: DigestFrequency;
  send_hour: number;
  quiet_start: number | null;
  quiet_end: number | null;
  timezone: string;
  locale: string;
  ai_summary: boolean;
  integration_ids: string[];
  last_sent_at: string | null;
  connectors: ProjectDigestConnector[];
}

export type ProjectDigestPatch = Partial<
  Pick<
    ProjectDigest,
    | 'enabled'
    | 'frequency'
    | 'send_hour'
    | 'quiet_start'
    | 'quiet_end'
    | 'timezone'
    | 'locale'
    | 'ai_summary'
    | 'integration_ids'
  >
>;

/** ``GET /v1/notifications/digest/settings/`` */
export function getDigestSettings(): Promise<DigestSettings> {
  return apiGet<DigestSettings>('/v1/notifications/digest/settings/');
}

/** ``PUT /v1/notifications/digest/settings/`` - omitted fields keep their value. */
export function saveDigestSettings(body: DigestSettingsPatch): Promise<DigestSettings> {
  return apiPut<DigestSettings, DigestSettingsPatch>('/v1/notifications/digest/settings/', body);
}

/** The digest as it would read now; nothing is sent. */
export function previewDigest(): Promise<DigestPreview> {
  return apiGet<DigestPreview>('/v1/notifications/digest/preview/');
}

/** Send the caller a test digest on the channels of their settings. */
export function sendTestDigest(): Promise<DigestPreview> {
  return apiPost<DigestPreview, Record<string, never>>('/v1/notifications/digest/test/', {});
}

export function getProjectDigest(projectId: string): Promise<ProjectDigest> {
  return apiGet<ProjectDigest>(`/v1/notifications/digest/projects/${projectId}/`);
}

export function saveProjectDigest(
  projectId: string,
  body: ProjectDigestPatch,
): Promise<ProjectDigest> {
  return apiPut<ProjectDigest, ProjectDigestPatch>(
    `/v1/notifications/digest/projects/${projectId}/`,
    body,
  );
}

export function sendTestProjectDigest(projectId: string): Promise<DigestPreview> {
  return apiPost<DigestPreview, Record<string, never>>(
    `/v1/notifications/digest/projects/${projectId}/test/`,
    {},
  );
}
