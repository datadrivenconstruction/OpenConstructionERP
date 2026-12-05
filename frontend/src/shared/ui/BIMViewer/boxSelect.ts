// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Screen-space maths for box (rectangle) selection in the 3D viewer
 * (issue #602). Pure: no three.js, no DOM.
 *
 * CAD convention: dragging left to right is a "window" (only elements fully
 * inside the rectangle), right to left is a "crossing" (every element the
 * rectangle touches).
 */

export interface Rect {
  minX: number;
  minY: number;
  maxX: number;
  maxY: number;
}
export interface Pt {
  x: number;
  y: number;
}
export type BoxSelectMode = 'window' | 'crossing';

/** A drag shorter than this (px, either axis) is a click, not a box. */
export const BOX_DRAG_THRESHOLD = 5;
/** Above this many selected elements the per-element outline is skipped. */
export const BOX_OUTLINE_LIMIT = 300;

/** The rectangle spanned by the drag and its mode. */
export function dragRect(start: Pt, end: Pt): { rect: Rect; mode: BoxSelectMode } {
  return {
    rect: {
      minX: Math.min(start.x, end.x),
      minY: Math.min(start.y, end.y),
      maxX: Math.max(start.x, end.x),
      maxY: Math.max(start.y, end.y),
    },
    mode: end.x >= start.x ? 'window' : 'crossing',
  };
}

export function isBoxDrag(start: Pt, end: Pt): boolean {
  return Math.abs(end.x - start.x) > BOX_DRAG_THRESHOLD || Math.abs(end.y - start.y) > BOX_DRAG_THRESHOLD;
}

export interface BoxStartInput {
  button: number;
  shiftKey: boolean;
  ctrlKey: boolean;
  metaKey: boolean;
  boxSelectActive: boolean;
}

/** Shift/Ctrl+drag always box-selects; a plain left-drag does only with the toggle on. */
export function boxDragStarts(e: BoxStartInput): boolean {
  if (e.button !== 0) return false;
  return e.shiftKey || e.ctrlKey || e.metaKey || e.boxSelectActive;
}

/** Shift/Ctrl+drag adds to the selection; a plain box (toggle on) replaces it. */
export function boxDragIsAdditive(e: Pick<BoxStartInput, 'shiftKey' | 'ctrlKey' | 'metaKey'>): boolean {
  return e.shiftKey || e.ctrlKey || e.metaKey;
}

export function rectContains(outer: Rect, inner: Rect): boolean {
  return (
    inner.minX >= outer.minX && inner.maxX <= outer.maxX && inner.minY >= outer.minY && inner.maxY <= outer.maxY
  );
}

export function rectsIntersect(a: Rect, b: Rect): boolean {
  return a.minX <= b.maxX && a.maxX >= b.minX && a.minY <= b.maxY && a.maxY >= b.minY;
}

export interface Projected {
  x: number;
  y: number;
  /** False when the point is behind the camera or outside the depth range. */
  inFront: boolean;
}

/**
 * Screen rectangle of a set of projected corners. Returns `null` when every
 * corner is behind the camera. A box that is only partly behind the camera
 * has no reliable rectangle, so it becomes `partial` (spans `viewport`).
 */
export function screenRectOf(
  corners: Projected[],
  viewport: Rect,
): { rect: Rect; partial: boolean } | null {
  const front = corners.filter((c) => c.inFront);
  if (front.length === 0) return null;
  if (front.length < corners.length) return { rect: viewport, partial: true };
  let minX = Infinity;
  let minY = Infinity;
  let maxX = -Infinity;
  let maxY = -Infinity;
  for (const c of front) {
    if (c.x < minX) minX = c.x;
    if (c.y < minY) minY = c.y;
    if (c.x > maxX) maxX = c.x;
    if (c.y > maxY) maxY = c.y;
  }
  return { rect: { minX, minY, maxX, maxY }, partial: false };
}

export interface BoxCandidate {
  id: string;
  /** Null when the element cannot be projected (behind the camera, no geometry). */
  screen: { rect: Rect; partial: boolean } | null;
}

/** Ids of the candidates that satisfy the window / crossing rule against `box`. */
export function pickInBox(candidates: BoxCandidate[], box: Rect, mode: BoxSelectMode): string[] {
  const out: string[] = [];
  for (const c of candidates) {
    if (!c.screen) continue;
    if (mode === 'window') {
      if (!c.screen.partial && rectContains(box, c.screen.rect)) out.push(c.id);
    } else if (c.screen.partial || rectsIntersect(box, c.screen.rect)) {
      out.push(c.id);
    }
  }
  return out;
}

/** Whether to draw a per-element outline for a selection of this size. */
export function shouldOutlineSelection(count: number): boolean {
  return count <= BOX_OUTLINE_LIMIT;
}
