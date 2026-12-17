// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { confidenceBand, type ConfidenceBand } from '@/features/takeoff/lib/confidenceBand';
import type { PreviewShape } from './types';

/**
 * Proposals the chat made and nobody accepted yet, drawn over the drawing as
 * dashed "ghosts" in the colour of their confidence band. Pure canvas code:
 * the viewer passes its own point-to-screen mapping, so the same drawing works
 * on a PDF page (points x zoom x dpr) and a DWG sheet (world to screen).
 */

export const GHOST_COLORS: Record<ConfidenceBand, string> = {
  high: '#16a34a',
  medium: '#d97706',
  low: '#dc2626',
  unknown: '#6b7280',
};

export interface GhostDrawOptions {
  /** Document point to canvas pixels. */
  toScreen: (p: { x: number; y: number }) => { x: number; y: number };
  /** Device pixel ratio the canvas is drawn at (1 for a CSS-pixel canvas). */
  dpr: number;
  /** `actionId:shapeId` of the shape picked in the chat or on the canvas. */
  focusedKey?: string | null;
}

export function ghostKey(shape: Pick<PreviewShape, 'actionId' | 'id'>): string {
  return `${shape.actionId}:${shape.id}`;
}

export function drawGhostShapes(ctx: CanvasRenderingContext2D, shapes: readonly PreviewShape[], opts: GhostDrawOptions): void {
  if (shapes.length === 0) return;
  const { toScreen, dpr, focusedKey } = opts;
  ctx.save();
  for (const shape of shapes) {
    const pts = shape.points.map(toScreen);
    if (pts.length === 0) continue;
    const color = GHOST_COLORS[confidenceBand(shape.confidence)];
    const focused = focusedKey === ghostKey(shape);
    ctx.globalAlpha = shape.excluded ? 0.25 : 0.9;
    ctx.strokeStyle = color;
    ctx.fillStyle = color;
    ctx.lineWidth = (focused ? 3.5 : 2) * dpr;
    ctx.setLineDash(shape.excluded ? [2 * dpr, 4 * dpr] : [7 * dpr, 4 * dpr]);
    if (shape.type === 'count') {
      for (const p of pts) {
        ctx.beginPath();
        ctx.arc(p.x, p.y, (focused ? 8 : 6) * dpr, 0, Math.PI * 2);
        ctx.stroke();
      }
    } else {
      ctx.beginPath();
      ctx.moveTo(pts[0]!.x, pts[0]!.y);
      for (const p of pts.slice(1)) ctx.lineTo(p.x, p.y);
      if (shape.type === 'area') {
        ctx.closePath();
        ctx.globalAlpha = shape.excluded ? 0.04 : focused ? 0.22 : 0.12;
        ctx.fill();
        ctx.globalAlpha = shape.excluded ? 0.25 : 0.9;
      }
      ctx.stroke();
    }
  }
  ctx.restore();
}

function distToSegment(p: { x: number; y: number }, a: { x: number; y: number }, b: { x: number; y: number }): number {
  const dx = b.x - a.x;
  const dy = b.y - a.y;
  const len2 = dx * dx + dy * dy;
  const t = len2 > 0 ? Math.max(0, Math.min(1, ((p.x - a.x) * dx + (p.y - a.y) * dy) / len2)) : 0;
  return Math.hypot(p.x - (a.x + t * dx), p.y - (a.y + t * dy));
}

export function pointInPolygon(p: { x: number; y: number }, poly: readonly { x: number; y: number }[]): boolean {
  let inside = false;
  for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) {
    const a = poly[i]!;
    const b = poly[j]!;
    if (a.y > p.y !== b.y > p.y && p.x < ((b.x - a.x) * (p.y - a.y)) / (b.y - a.y) + a.x) inside = !inside;
  }
  return inside;
}

/** The ghost under a document point (tolerance in document units), topmost first; null when none. */
export function hitGhostShape(
  shapes: readonly PreviewShape[],
  p: { x: number; y: number },
  tolerance: number,
): PreviewShape | null {
  for (let s = shapes.length - 1; s >= 0; s--) {
    const shape = shapes[s]!;
    const pts = shape.points;
    if (shape.type === 'count') {
      if (pts.some((q) => Math.hypot(q.x - p.x, q.y - p.y) <= tolerance * 1.5)) return shape;
      continue;
    }
    if (shape.type === 'area' && pts.length >= 3 && pointInPolygon(p, pts)) return shape;
    for (let i = 1; i < pts.length; i++) {
      if (distToSegment(p, pts[i - 1]!, pts[i]!) <= tolerance) return shape;
    }
  }
  return null;
}
