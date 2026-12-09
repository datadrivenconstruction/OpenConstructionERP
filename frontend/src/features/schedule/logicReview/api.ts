// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** Model-derived logic check: findings where the model's physical order and the schedule disagree. */
import { apiGet, apiPost, apiPut } from '@/shared/lib/api';

export type LogicFindingKind = 'sequence_conflict' | 'missing_logic' | 'inverted_logic';
export type LogicRule = 'supports' | 'penetrates' | 'hosts' | 'substrate';

export interface LogicFinding {
  key: string;
  kind: LogicFindingKind;
  rule: LogicRule;
  room: string;
  room_id: string;
  predecessor_activity_id: string;
  successor_activity_id: string;
  predecessor_activity_name: string;
  successor_activity_name: string;
  predecessor_finish: string | null;
  successor_start: string | null;
  days_early: number;
  confidence: number;
  element_pairs: number;
  examples: [string, string][];
}

export interface LogicRoom {
  room: string;
  room_id: string;
  conflicts: number;
  missing: number;
}

export interface ReviewedRoom {
  room: string;
  reviewed_by: string | null;
  reviewed_by_name: string | null;
  reviewed_at: string;
}

export interface LogicCheckResult {
  schedule_id: string;
  model_version_id: string;
  findings: LogicFinding[];
  total_findings: number;
  truncated: boolean;
  skipped_elements: number;
  rooms: LogicRoom[];
  elements: number;
  linked_elements: number;
  elapsed_ms: number;
  model_pass_cached: boolean;
  skipped_elements: number;
  reviewed: ReviewedRoom[];
}

export function fetchLogicCheck(scheduleId: string, modelId: string): Promise<LogicCheckResult> {
  const qs = new URLSearchParams({ model_version_id: modelId });
  return apiGet<LogicCheckResult>(`/v2/schedules/${scheduleId}/logic-check?${qs}`);
}

export function proposeLogicLink(
  scheduleId: string,
  finding: Pick<LogicFinding, 'predecessor_activity_id' | 'successor_activity_id'>,
  rationale: string,
): Promise<{ action_id: string; status: string }> {
  return apiPost(`/v2/schedules/${scheduleId}/logic-check/propose`, {
    predecessor_activity_id: finding.predecessor_activity_id,
    successor_activity_id: finding.successor_activity_id,
    rationale,
  });
}

/** Mark a room reviewed (or clear the mark) for the whole project team. */
export function setRoomReviewed(
  scheduleId: string,
  modelId: string,
  room: { room: string; room_id: string },
  reviewed: boolean,
): Promise<ReviewedRoom[]> {
  return apiPut(`/v2/schedules/${scheduleId}/logic-check/reviewed`, {
    model_version_id: modelId,
    room: room.room,
    room_id: room.room_id,
    reviewed,
  });
}
