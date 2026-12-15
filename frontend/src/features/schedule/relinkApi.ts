// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
// Client for the 4D relink endpoints: one-schedule autolink and the design-revision model carry.

import { apiPost } from '@/shared/lib/api';
import type { AutolinkResponse } from '@/shared/ui/BIMViewer/autolink4d';

/** Metadata `link_relink` written on a model after a re-upload or an accepted design revision. */
export interface LinkRelink {
  rematched: number;
  lost: number;
  /** Activities that lost a link (capped by the backend); absent on older models. */
  lost_activity_ids?: string[];
  lost_activity_count?: number;
}

/** `autolink_offer` of a schedule import response; null when the project has no model. */
export interface AutolinkOffer {
  model_version_id: string;
  activities: number;
  will_link: number;
  already_linked: number;
  no_rule: number;
  no_elements: number;
  elements: number;
}

export interface CarryScope {
  added: string[];
  removed: string[];
  changed: string[];
  added_count: number;
  removed_count: number;
  changed_count: number;
}

export interface CarryActivity {
  activity_id: string;
  activity_name: string;
  carried: number;
  removed_keys: string[];
  removed_count: number;
}

export interface CarryResponse {
  schedule_id: string;
  from_model_id: string;
  to_model_id: string;
  applied: boolean;
  scope: CarryScope;
  activities: CarryActivity[];
  carried_total: number;
  removed_total: number;
}

/** Reads `link_relink` out of free-form model metadata; null when absent or empty. */
export function readLinkRelink(metadata: unknown): LinkRelink | null {
  const raw = (metadata as Record<string, unknown> | null | undefined)?.link_relink as
    | Partial<LinkRelink>
    | undefined;
  if (!raw || typeof raw !== 'object') return null;
  const rematched = Number(raw.rematched ?? 0);
  const lost = Number(raw.lost ?? 0);
  if (!rematched && !lost) return null;
  const ids = Array.isArray(raw.lost_activity_ids) ? raw.lost_activity_ids.map(String) : undefined;
  return { rematched, lost, lost_activity_ids: ids, lost_activity_count: raw.lost_activity_count };
}

export const relinkApi = {
  previewAutolink: (scheduleId: string, modelId: string) =>
    apiPost<AutolinkResponse>(`/v2/schedules/${encodeURIComponent(scheduleId)}/autolink/preview`, { model_version_id: modelId }),
  applyAutolink: (scheduleId: string, modelId: string) =>
    apiPost<AutolinkResponse>(`/v2/schedules/${encodeURIComponent(scheduleId)}/autolink`, { model_version_id: modelId }),
  previewCarry: (scheduleId: string, fromModelId: string, toModelId: string) =>
    apiPost<CarryResponse>(`/v2/schedules/${encodeURIComponent(scheduleId)}/model-carry/preview`, {
      from_model_id: fromModelId,
      to_model_id: toModelId,
    }),
  applyCarry: (scheduleId: string, fromModelId: string, toModelId: string) =>
    apiPost<CarryResponse>(`/v2/schedules/${encodeURIComponent(scheduleId)}/model-carry`, {
      from_model_id: fromModelId,
      to_model_id: toModelId,
    }),
};
