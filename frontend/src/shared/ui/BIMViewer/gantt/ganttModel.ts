// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * ganttModel — pure layout / selection maths for the 4D Gantt strip.
 * No React, no DOM: everything the strip needs to decide is testable here.
 */

import {
  parseDate,
  resolveActivityStatus,
  type FourDActivity,
  type FourDStatus,
} from '../4dStatus';

export type GanttStatus = Exclude<FourDStatus, 'unlinked'>;

export interface GanttRow {
  id: string;
  name: string;
  startMs: number;
  endMs: number;
  status: GanttStatus;
  /** Which dates the activity really has (mirrors resolveActivityStatus). */
  hasStart: boolean;
  hasEnd: boolean;
}

export interface TimeWindow {
  fromMs: number;
  toMs: number;
}

const DAY = 86_400_000;
/** The narrowest window the zoom will produce. */
export const MIN_WINDOW_MS = 2 * DAY;

/** Dated activities sorted by start (then end, then id), each with its
 *  status at `currentMs`.  Activities without a usable window are dropped. */
export function buildGanttRows(
  activities: readonly FourDActivity[],
  currentMs: number,
): GanttRow[] {
  const rows: GanttRow[] = [];
  for (const a of activities) {
    const s = parseDate(a.start_date);
    const e = parseDate(a.end_date);
    if (s == null && e == null) continue;
    const startMs = s ?? (e as number);
    const endMs = Math.max(startMs, e ?? startMs);
    rows.push({
      id: a.id,
      name: a.name,
      startMs,
      endMs,
      status: resolveActivityStatus(a, currentMs),
      hasStart: s != null,
      hasEnd: e != null,
    });
  }
  rows.sort(
    (x, y) =>
      x.startMs - y.startMs || x.endMs - y.endMs || (x.id < y.id ? -1 : x.id > y.id ? 1 : 0),
  );
  return rows;
}

/** Re-resolve statuses for a new cursor without re-sorting. */
export function withStatusAt(rows: readonly GanttRow[], currentMs: number): GanttRow[] {
  return rows.map((r) => {
    const status: GanttStatus =
      r.hasStart && currentMs < r.startMs
        ? 'not_started'
        : r.hasEnd && currentMs > r.endMs
          ? 'completed'
          : 'in_progress';
    return status === r.status ? r : { ...r, status };
  });
}

/** Half-open index range [first, last) of rows to mount for a scroll
 *  viewport, with `overscan` extra rows on each side. */
export function visibleRowRange(
  total: number,
  scrollTop: number,
  viewportH: number,
  rowH: number,
  overscan = 4,
): { first: number; last: number } {
  if (total <= 0 || rowH <= 0) return { first: 0, last: 0 };
  const first = Math.max(0, Math.floor(scrollTop / rowH) - overscan);
  const last = Math.min(total, Math.ceil((scrollTop + Math.max(viewportH, 0)) / rowH) + overscan);
  return { first: Math.min(first, last), last };
}

export function fitWindow(startMs: number, endMs: number): TimeWindow {
  return { fromMs: startMs, toMs: Math.max(endMs, startMs + MIN_WINDOW_MS) };
}

/** Zoom by `factor` (<1 zooms in) keeping the instant at `anchorFrac`
 *  (0..1 across the window) fixed; result is clamped inside the bounds. */
export function zoomWindow(
  win: TimeWindow,
  factor: number,
  anchorFrac: number,
  bounds: TimeWindow,
): TimeWindow {
  const full = bounds.toMs - bounds.fromMs;
  const span = Math.min(full, Math.max(MIN_WINDOW_MS, (win.toMs - win.fromMs) * factor));
  const a = Math.max(0, Math.min(1, anchorFrac));
  const anchorMs = win.fromMs + a * (win.toMs - win.fromMs);
  return clampWindow({ fromMs: anchorMs - a * span, toMs: anchorMs + (1 - a) * span }, bounds);
}

export function panWindow(win: TimeWindow, deltaMs: number, bounds: TimeWindow): TimeWindow {
  return clampWindow({ fromMs: win.fromMs + deltaMs, toMs: win.toMs + deltaMs }, bounds);
}

export function clampWindow(win: TimeWindow, bounds: TimeWindow): TimeWindow {
  const span = Math.min(win.toMs - win.fromMs, bounds.toMs - bounds.fromMs);
  const from = Math.max(bounds.fromMs, Math.min(bounds.toMs - span, win.fromMs));
  return { fromMs: from, toMs: from + span };
}

/** Window that shows the whole bar of `row` plus 10% padding (never wider
 *  than the bounds). */
export function windowAround(row: Pick<GanttRow, 'startMs' | 'endMs'>, bounds: TimeWindow): TimeWindow {
  const span = Math.max(MIN_WINDOW_MS, (row.endMs - row.startMs) * 1.2);
  const mid = (row.startMs + row.endMs) / 2;
  return clampWindow({ fromMs: mid - span / 2, toMs: mid + span / 2 }, bounds);
}

export function msToFrac(ms: number, win: TimeWindow): number {
  const span = win.toMs - win.fromMs;
  return span > 0 ? (ms - win.fromMs) / span : 0;
}

export function fracToMs(frac: number, win: TimeWindow): number {
  return win.fromMs + frac * (win.toMs - win.fromMs);
}

/** Bar geometry as fractions of the window, clipped to [0,1]; null when
 *  the bar lies fully outside.  A minimum visible width keeps one-day
 *  bars clickable. */
export function barSpan(
  row: Pick<GanttRow, 'startMs' | 'endMs'>,
  win: TimeWindow,
  minFrac = 0.004,
): { start: number; size: number } | null {
  const s = msToFrac(row.startMs, win);
  const e = msToFrac(row.endMs + DAY, win); // end date is inclusive
  if (e < 0 || s > 1) return null;
  const cs = Math.max(0, s);
  const ce = Math.min(1, e);
  return { start: cs, size: Math.max(minFrac, ce - cs) };
}

/** activityId -> element ids, from the element -> activities index. */
export function invertElementLinks(
  elementToActivities: ReadonlyMap<string, readonly string[]>,
): Map<string, string[]> {
  const out = new Map<string, string[]>();
  for (const [elementId, acts] of elementToActivities) {
    for (const aid of acts) {
      const list = out.get(aid);
      if (list) list.push(elementId);
      else out.set(aid, [elementId]);
    }
  }
  return out;
}

/** Activities touching any selected element. */
export function activitiesForElements(
  elementIds: readonly string[],
  elementToActivities: ReadonlyMap<string, readonly string[]>,
): Set<string> {
  const out = new Set<string>();
  for (const id of elementIds) {
    const acts = elementToActivities.get(id);
    if (acts) for (const a of acts) out.add(a);
  }
  return out;
}

/** Index of the first highlighted row, or -1. */
export function firstHighlightedIndex(
  rows: readonly GanttRow[],
  highlighted: ReadonlySet<string>,
): number {
  if (highlighted.size === 0) return -1;
  return rows.findIndex((r) => highlighted.has(r.id));
}

/** Date to jump to when a bar is activated: its start, where its
 *  elements are in progress. */
export function jumpDateFor(row: Pick<GanttRow, 'startMs'>): number {
  return row.startMs;
}
