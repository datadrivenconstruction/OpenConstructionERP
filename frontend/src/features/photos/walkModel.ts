// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
// Pure helpers for site walks: timeline grouping, sheet clicks, hotspots, compare state.

import type { SiteWalk, WalkHotspot, WalkPoint } from './walksApi';

/** Monday of the ISO week of an ISO date (``YYYY-MM-DD``), as ``YYYY-MM-DD``. */
export function weekOf(isoDate: string): string {
  const d = new Date(`${isoDate.slice(0, 10)}T00:00:00Z`);
  if (Number.isNaN(d.getTime())) return isoDate;
  const shift = (d.getUTCDay() + 6) % 7;
  d.setUTCDate(d.getUTCDate() - shift);
  return d.toISOString().slice(0, 10);
}

/** Walks grouped by week, newest week first, newest walk first inside a week. */
export function groupWalksByWeek(walks: SiteWalk[]): { week: string; walks: SiteWalk[] }[] {
  const groups = new Map<string, SiteWalk[]>();
  const sorted = [...walks].sort((a, b) => b.walk_date.localeCompare(a.walk_date) || a.title.localeCompare(b.title));
  for (const w of sorted) {
    const key = weekOf(w.walk_date);
    const list = groups.get(key);
    if (list) list.push(w);
    else groups.set(key, [w]);
  }
  return [...groups.entries()].map(([week, list]) => ({ week, walks: list }));
}

/** A click on the sheet as fractions of its box, clamped to ``0..1``. */
export function sheetFraction(
  rect: { left: number; top: number; width: number; height: number },
  clientX: number,
  clientY: number,
): { x: number; y: number } | null {
  if (rect.width <= 0 || rect.height <= 0) return null;
  const clamp = (v: number) => Math.min(1, Math.max(0, v));
  return { x: clamp((clientX - rect.left) / rect.width), y: clamp((clientY - rect.top) / rect.height) };
}

/** SVG path through the points in walk order, in sheet fractions scaled to ``w`` x ``h``. */
export function routePath(points: Pick<WalkPoint, 'x' | 'y'>[], w = 1000, h = 1000): string {
  return points.map((p, i) => `${i === 0 ? 'M' : 'L'}${Math.round(p.x * w * 10) / 10},${Math.round(p.y * h * 10) / 10}`).join(' ');
}

/** Neighbour hotspots as the shared viewer draws them. */
export function viewerHotspots(
  hotspots: WalkHotspot[],
  label: (h: WalkHotspot) => string,
  onSelect: (pointId: string) => void,
) {
  return hotspots.map((h) => ({
    id: `${h.role}-${h.point_id}`,
    yaw: h.yaw_deg,
    pitch: -8,
    label: label(h),
    onSelect: () => onSelect(h.point_id),
  }));
}

/** The two captures a comparison starts with: the oldest and the newest that have a photo. */
export function defaultComparePair<T extends { walk_id: string; point: Pick<WalkPoint, 'photo'> }>(
  items: T[],
): [string, string] | null {
  const captured = items.filter((i) => i.point.photo);
  if (captured.length < 2) return null;
  return [captured[0]!.walk_id, captured[captured.length - 1]!.walk_id];
}

/** Next point id after ``currentId`` in walk order, wrapping to the first. */
export function nextPointId(points: Pick<WalkPoint, 'id'>[], currentId: string | null): string | null {
  if (points.length === 0) return null;
  const i = points.findIndex((p) => p.id === currentId);
  return points[(i + 1) % points.length]!.id;
}

/** Today as ``YYYY-MM-DD`` in local time. */
export function todayIso(now: Date = new Date()): string {
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
}
