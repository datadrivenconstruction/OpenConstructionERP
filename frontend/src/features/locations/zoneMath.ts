// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** Pure helpers for progress by zone: status at a date, status colours, and sheet geometry. */

import type { Point, TimelineGroup, ZoneStatus, ZoneTimeline } from './api';

/** Status colours shared by the plan view, the 3D view and their legends. */
export const ZONE_STATUS_HEX: Record<ZoneStatus, string> = {
  not_started: '#9ca3af',
  in_progress: '#f59e0b',
  done: '#22c55e',
  inspected: '#2563eb',
  issues: '#ef4444',
};

/** Planned-vs-actual colours of the plan view. */
export const PLAN_HEX = { on_plan: '#22c55e', behind: '#ef4444', no_plan: '#9ca3af' } as const;

/** Selection outline and drawing-tool stroke on the plan. */
export const SELECT_HEX = { selected: '#111827', tool: '#2563eb' } as const;

/** Same rules as the server: open issues win, then inspected-and-complete, done, started. */
export function statusFor(pct: number | null, issues: boolean, inspected: boolean): ZoneStatus {
  if (issues) return 'issues';
  if (pct != null && pct >= 100) return inspected ? 'inspected' : 'done';
  if (pct != null && pct > 0) return 'in_progress';
  return 'not_started';
}

/** Latest percent of a dated series at ``ms``; null before the first reading. */
export function pctAt(series: [string, number][], ms: number): number | null {
  let pct: number | null = null;
  for (const [iso, value] of series) {
    if (Date.parse(iso) > ms) break;
    pct = value;
  }
  return pct;
}

export function groupStatusAt(group: TimelineGroup, ms: number): ZoneStatus {
  const pct = pctAt(group.series, ms);
  const issues = group.issues.some(
    ([from, to]) => Date.parse(from) <= ms && (to == null || ms < Date.parse(to)),
  );
  const inspected = group.inspected_at != null && Date.parse(group.inspected_at) <= ms;
  return statusFor(pct, issues, inspected);
}

/** Hex colour per element id at ``ms``; each group is resolved once. */
export function elementColoursAt(timeline: ZoneTimeline, ms: number): Record<string, string> {
  const byGroup = timeline.groups.map((g) => ZONE_STATUS_HEX[groupStatusAt(g, ms)]);
  const out: Record<string, string> = {};
  for (const [id, idx] of Object.entries(timeline.elements)) {
    const colour = byGroup[idx];
    if (colour) out[id] = colour;
  }
  return out;
}

/** First and last dated event of the timeline, for the scrubber range. */
export function timelineRange(timeline: ZoneTimeline): [number, number] | null {
  let lo = Infinity;
  let hi = -Infinity;
  const see = (iso: string | null) => {
    if (!iso) return;
    const t = Date.parse(iso);
    if (Number.isFinite(t)) {
      lo = Math.min(lo, t);
      hi = Math.max(hi, t);
    }
  };
  for (const g of timeline.groups) {
    g.series.forEach(([iso]) => see(iso));
    see(g.inspected_at);
    g.issues.forEach(([a, b]) => {
      see(a);
      see(b);
    });
  }
  return Number.isFinite(lo) ? [lo, Math.max(hi, lo + 1)] : null;
}

/** Ray-casting point-in-polygon test in normalised sheet coordinates. */
export function pointInPolygon([x, y]: Point, polygon: Point[]): boolean {
  let inside = false;
  for (let i = 0, j = polygon.length - 1; i < polygon.length; j = i++) {
    const [xi, yi] = polygon[i]!;
    const [xj, yj] = polygon[j]!;
    if (yi > y !== yj > y && x < ((xj - xi) * (y - yi)) / (yj - yi) + xi) inside = !inside;
  }
  return inside;
}

export function centroid(polygon: Point[]): Point {
  const n = polygon.length || 1;
  const sx = polygon.reduce((a, p) => a + p[0], 0);
  const sy = polygon.reduce((a, p) => a + p[1], 0);
  return [sx / n, sy / n];
}

/** Zones whose outline centre lies inside a lasso drawn over the plan. */
export function zonesInLasso(
  lasso: Point[],
  zones: { id: string; polygon: Point[] | null }[],
): string[] {
  if (lasso.length < 3) return [];
  return zones
    .filter((z) => z.polygon && z.polygon.length >= 3 && pointInPolygon(centroid(z.polygon), lasso))
    .map((z) => z.id);
}

/** Current month as ``YYYY-MM``: the same period axis as the rest of the progress page. */
export function monthLabel(date = new Date()): string {
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}`;
}
