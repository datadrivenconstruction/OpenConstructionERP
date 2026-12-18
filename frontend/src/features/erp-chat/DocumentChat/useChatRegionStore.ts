// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { useEffect, useRef } from 'react';
import { create } from 'zustand';
import type { ChatRegion } from './types';

export type RegionMode = 'rect' | 'lasso';

export interface Point2 {
  x: number;
  y: number;
}

interface ChatRegionState {
  /**
   * The region every message is about until the person removes it, selects
   * another one, starts a new chat or leaves the document (`useRegionScope`).
   */
  region: ChatRegion | null;
  /** Short label of the region shown above the composer. */
  chip: string | null;
  /** The selection gesture waiting for the person to draw. */
  armed: RegionMode | null;
  arm: (mode: RegionMode) => void;
  cancel: () => void;
  setRegion: (region: ChatRegion, chip: string) => void;
  clear: () => void;
}

export const useChatRegionStore = create<ChatRegionState>((set) => ({
  region: null,
  chip: null,
  armed: null,
  arm: (mode) => set({ armed: mode }),
  cancel: () => set({ armed: null }),
  setRegion: (region, chip) => set({ region, chip, armed: null }),
  clear: () => set({ region: null, chip: null, armed: null }),
}));

/**
 * The selection API a viewer plugs in: pass this as `regionHost` to
 * `DocumentChatPanel`, render `RegionSelectOverlay` over the drawing while
 * `armed` is set, and turn the finished gesture into a `ChatRegion` in the
 * viewer's own coordinates with `setRegion(region, chip)`. A page without a
 * host gets the whole-window screen selection instead.
 */
export const storeRegionHost = {
  arm: (mode: RegionMode): void => useChatRegionStore.getState().arm(mode),
  cancel: (): void => useChatRegionStore.getState().cancel(),
};

/**
 * Drop the region (and an armed gesture) when what the chat stands next to
 * changes, so a question never carries an area of another drawing. `scope`
 * names the project, the page and the document; the first value drops nothing.
 */
export function useRegionScope(scope: string): void {
  const seen = useRef(scope);
  useEffect(() => {
    if (seen.current === scope) return;
    seen.current = scope;
    useChatRegionStore.getState().clear();
  }, [scope]);
}

/** Evenly thin a polygon to at most `max` points, keeping the first and the last. */
export function decimatePolygon<P extends Point2>(points: P[], max = 200): P[] {
  if (points.length <= max) return points;
  const out: P[] = [];
  const step = (points.length - 1) / (max - 1);
  for (let i = 0; i < max; i += 1) out.push(points[Math.round(i * step)]!);
  return out;
}

/** Bounding box [x0, y0, x1, y1] of a point list. */
export function bboxOf(points: Point2[]): [number, number, number, number] {
  let x0 = Infinity;
  let y0 = Infinity;
  let x1 = -Infinity;
  let y1 = -Infinity;
  for (const p of points) {
    if (p.x < x0) x0 = p.x;
    if (p.x > x1) x1 = p.x;
    if (p.y < y0) y0 = p.y;
    if (p.y > y1) y1 = p.y;
  }
  return [x0, y0, x1, y1];
}

/** Absolute area of a polygon (shoelace). */
export function polygonArea(points: Point2[]): number {
  let sum = 0;
  for (let i = 0; i < points.length; i += 1) {
    const a = points[i]!;
    const b = points[(i + 1) % points.length]!;
    sum += a.x * b.y - b.x * a.y;
  }
  return Math.abs(sum) / 2;
}

/** Ray-casting point-in-polygon test. */
export function pointInPolygon(p: Point2, poly: Point2[]): boolean {
  let inside = false;
  for (let i = 0, j = poly.length - 1; i < poly.length; j = i, i += 1) {
    const a = poly[i]!;
    const b = poly[j]!;
    if (a.y > p.y !== b.y > p.y && p.x < ((b.x - a.x) * (p.y - a.y)) / (b.y - a.y) + a.x) inside = !inside;
  }
  return inside;
}

/** The region as the closed outline of its drawn shape: polygon for a lasso, the box corners for a rectangle. */
export function outlineOf(points: Point2[], mode: RegionMode): Point2[] {
  if (mode === 'lasso') return points;
  const [x0, y0, x1, y1] = bboxOf(points);
  return [
    { x: x0, y: y0 },
    { x: x1, y: y0 },
    { x: x1, y: y1 },
    { x: x0, y: y1 },
  ];
}
