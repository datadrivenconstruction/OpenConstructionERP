// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Plan / Actual / Variance colouring of BIM elements from the per-activity
 * plan-actual payload. Pure: no React, no three.js.
 */

export type PlanActualMode = 'off' | 'plan' | 'actual' | 'variance';
export type VarianceState = 'not_started' | 'on_track' | 'late' | 'ahead';

export interface PlanActualActivity {
  id: string;
  name: string;
  wbs_code: string;
  planned_pct: number;
  actual_pct: number;
  variance_pct: number;
  state: VarianceState;
  critical: boolean;
  total_float: number | null;
  element_ids: string[];
}

export interface PlanActualData {
  schedule_id: string;
  as_of_date: string;
  has_cpm: boolean;
  activities: PlanActualActivity[];
}

/** Same hues as the rest of the viewer: warning amber, info blue, danger red. */
export const PLAN_ACTUAL_HEX = {
  pending: '#9ca3af',
  inProgress: '#f59e0b',
  done: '#10b981',
  late: '#f59e0b',
  ahead: '#3b82f6',
  onTrack: '#9ca3af',
  critical: '#ef4444',
} as const;

type Bucket = 'pending' | 'inProgress' | 'done';

const bucketOf = (pct: number): Bucket => (pct >= 100 ? 'done' : pct > 0 ? 'inProgress' : 'pending');
// An element touched by several activities shows the most active one, like the 4D snapshot.
const BUCKET_RANK: Record<Bucket, number> = { done: 0, pending: 1, inProgress: 2 };
const STATE_RANK: Record<VarianceState, number> = { not_started: 0, on_track: 1, ahead: 2, late: 3 };

/**
 * Hex colour per element id. Elements that get no entry stay faded in the viewer.
 * `critical` paints the incomplete critical-path elements red whatever the mode.
 */
export function colorsFor(
  activities: readonly PlanActualActivity[],
  mode: PlanActualMode,
  critical: boolean,
): Record<string, string> {
  if (mode === 'off' && !critical) return {};
  const best = new Map<string, { rank: number; hex: string | null }>();
  const redIds = new Set<string>();
  for (const a of activities) {
    let rank = 0;
    let hex: string | null = null;
    if (mode === 'plan' || mode === 'actual') {
      const b = bucketOf(mode === 'plan' ? a.planned_pct : a.actual_pct);
      rank = BUCKET_RANK[b];
      hex = PLAN_ACTUAL_HEX[b];
    } else if (mode === 'variance' && a.state !== 'not_started') {
      rank = STATE_RANK[a.state];
      hex = a.state === 'late' ? PLAN_ACTUAL_HEX.late : a.state === 'ahead' ? PLAN_ACTUAL_HEX.ahead : PLAN_ACTUAL_HEX.onTrack;
    }
    for (const id of a.element_ids) {
      if (critical && a.critical && a.actual_pct < 100) redIds.add(id);
      const cur = best.get(id);
      if (hex && (!cur || rank > cur.rank)) best.set(id, { rank, hex });
    }
  }
  const out: Record<string, string> = {};
  for (const [id, v] of best) if (v.hex) out[id] = v.hex;
  for (const id of redIds) out[id] = PLAN_ACTUAL_HEX.critical;
  return out;
}

export function countByState(activities: readonly PlanActualActivity[]): Record<VarianceState, number> {
  const out: Record<VarianceState, number> = { not_started: 0, on_track: 0, late: 0, ahead: 0 };
  for (const a of activities) out[a.state] += 1;
  return out;
}

/** ISO day (UTC) of a scrubber position. */
export const isoDay = (ms: number): string => new Date(ms).toISOString().slice(0, 10);
