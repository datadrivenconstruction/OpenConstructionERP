// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** Client for the rule-based 4D auto-link endpoints (`/v2/schedules/{id}/autolink`). */

import { apiGet, apiPost, type Page } from '@/shared/lib/api';

export type AutolinkStatus = 'matched' | 'already_linked' | 'no_rule' | 'no_elements';

export interface AutolinkActivity {
  activity_id: string;
  activity_name: string;
  status: AutolinkStatus;
  kinds: string[];
  levels: string[];
  matched_count: number;
}

export interface AutolinkResponse {
  schedule_id: string;
  model_version_id: string;
  applied: boolean;
  activities: AutolinkActivity[];
}

/** One schedule's matched activities, kept so the confirm step can send exactly what was previewed. */
export interface AutolinkPlan {
  /** Matched activities across every schedule of the project, in schedule order. */
  rows: AutolinkActivity[];
  /** Schedule id -> activity ids to apply there. */
  bySchedule: Record<string, string[]>;
  activitiesTotal: number;
  skipped: number;
  elements: number;
}

export function mergePreviews(responses: readonly AutolinkResponse[]): AutolinkPlan {
  const plan: AutolinkPlan = { rows: [], bySchedule: {}, activitiesTotal: 0, skipped: 0, elements: 0 };
  for (const r of responses) {
    for (const a of r.activities) {
      plan.activitiesTotal += 1;
      if (a.status === 'matched') {
        plan.rows.push(a);
        (plan.bySchedule[r.schedule_id] ??= []).push(a.activity_id);
        plan.elements += a.matched_count;
      } else if (a.status !== 'already_linked') {
        plan.skipped += 1;
      }
    }
  }
  return plan;
}

async function scheduleIds(projectId: string): Promise<string[]> {
  const page = await apiGet<Page<{ id: string }>>(
    `/v1/schedule/schedules/?project_id=${encodeURIComponent(projectId)}`,
  );
  return (page.items ?? []).map((s) => s.id);
}

export async function previewAutolink(projectId: string, modelId: string): Promise<AutolinkPlan> {
  const ids = await scheduleIds(projectId);
  const responses = await Promise.all(
    ids.map((id) =>
      apiPost<AutolinkResponse>(`/v2/schedules/${encodeURIComponent(id)}/autolink/preview`, {
        model_version_id: modelId,
      }),
    ),
  );
  return mergePreviews(responses);
}

export async function applyAutolink(modelId: string, plan: AutolinkPlan): Promise<void> {
  await Promise.all(
    Object.entries(plan.bySchedule).map(([id, activityIds]) =>
      apiPost<AutolinkResponse>(`/v2/schedules/${encodeURIComponent(id)}/autolink`, {
        model_version_id: modelId,
        activity_ids: activityIds,
      }),
    ),
  );
}
