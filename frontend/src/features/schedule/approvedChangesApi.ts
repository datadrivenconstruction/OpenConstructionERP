// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
// Client for the approved changes and extensions of time a planner still has to work into the schedule.

import { apiGet, apiPost } from '@/shared/lib/api';

export type ChangeKind = 'change_order' | 'variation_order' | 'contract_eot' | 'variation_eot';

/** One approved change, named by its register and id. */
export interface ChangeRef {
  kind: ChangeKind;
  id: string;
}

export interface ApprovedChange extends ChangeRef {
  contract_id: string | null;
  code: string;
  title: string;
  /** 0 for a change of scope without extra time, null when no figure was recorded. */
  days: number | null;
  approved_at: string | null;
  scope: { added: number; removed: number; changed: number };
  /** Other records of the same extension; their days are not counted. */
  also: (ChangeRef & { code: string; title: string; days: number | null; linked: boolean })[];
  schedule_id: string | null;
  schedule_name: string;
  handling: { by: string; by_name: string; at: string; note: string | null } | null;
}

export interface ApprovedChanges {
  /** False on a baseline, what-if, completed, frozen or archived schedule. */
  working: boolean;
  /** How many schedules of the project a change can belong to. */
  working_schedules: number;
  awaiting: ApprovedChange[];
  /** Given to another working schedule of the project. */
  elsewhere: ApprovedChange[];
  handled: ApprovedChange[];
}

const ref = ({ kind, id }: ChangeRef): ChangeRef => ({ kind, id });

export const approvedChangesApi = {
  list: (scheduleId: string) => apiGet<ApprovedChanges>(`/v1/schedule/schedules/${encodeURIComponent(scheduleId)}/approved-changes`),
  markHandled: (scheduleId: string, changes: ChangeRef[], note?: string) =>
    apiPost<ApprovedChanges>(`/v1/schedule/schedules/${encodeURIComponent(scheduleId)}/approved-changes/handled`, { changes: changes.map(ref), note: note || null }),
  assign: (scheduleId: string, change: ChangeRef, assigned: boolean) =>
    apiPost<ApprovedChanges>(`/v1/schedule/schedules/${encodeURIComponent(scheduleId)}/approved-changes/assign`, { change: ref(change), assigned }),
  link: (scheduleId: string, change: ChangeRef, sameAs: ChangeRef | null) =>
    apiPost<ApprovedChanges>(`/v1/schedule/schedules/${encodeURIComponent(scheduleId)}/approved-changes/link`, { change: ref(change), same_as: sameAs && ref(sameAs) }),
};
