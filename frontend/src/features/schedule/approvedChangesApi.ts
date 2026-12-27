// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
// Client for the approved change orders a planner still has to work into the schedule.

import { apiGet, apiPost } from '@/shared/lib/api';

export interface ApprovedChange {
  change_order_id: string;
  code: string;
  title: string;
  days: number;
  approved_at: string | null;
  handling: { by: string; by_name: string; at: string; note: string | null } | null;
}

export interface ApprovedChanges {
  /** False on a baseline, what-if, completed, frozen or archived schedule. */
  working: boolean;
  /** How many schedules of the project show this same list. */
  working_schedules: number;
  awaiting: ApprovedChange[];
  handled: ApprovedChange[];
}

export const approvedChangesApi = {
  list: (scheduleId: string) => apiGet<ApprovedChanges>(`/v1/schedule/schedules/${encodeURIComponent(scheduleId)}/approved-changes`),
  markHandled: (scheduleId: string, changeOrderIds: string[], note?: string) =>
    apiPost<ApprovedChanges>(`/v1/schedule/schedules/${encodeURIComponent(scheduleId)}/approved-changes/handled`, {
      change_order_ids: changeOrderIds,
      note: note || null,
    }),
};
