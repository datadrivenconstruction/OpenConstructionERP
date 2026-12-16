// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Mapping a pointer to page coordinates. The overlay rect is always read at
 * event time; a click additionally reuses the page point captured at its own
 * press, because a banner, hint or toast mounted by the press can move the
 * sheet before the browser fires `click`, and the late rect would then place
 * the point off by the layout shift.
 */

export interface PagePoint {
  x: number;
  y: number;
}

export interface ClientRectLike {
  left: number;
  top: number;
}

/** Where a primary press landed, in client and page coordinates. */
export interface PressAnchor {
  clientX: number;
  clientY: number;
  point: PagePoint;
}

/** A press and its click this far apart (CSS px) are a different gesture. */
export const PRESS_CLICK_TOLERANCE_PX = 4;

export function pagePointFromClient(
  e: { clientX: number; clientY: number },
  rect: ClientRectLike,
  zoom: number,
): PagePoint {
  const z = zoom || 1;
  return { x: (e.clientX - rect.left) / z, y: (e.clientY - rect.top) / z };
}

/** The page point a click places: the press point when the click is the
 *  release of that press, otherwise the point under the click now. */
export function clickPagePoint(
  press: PressAnchor | null,
  e: { clientX: number; clientY: number },
  rect: ClientRectLike,
  zoom: number,
): PagePoint {
  if (
    press &&
    Math.hypot(e.clientX - press.clientX, e.clientY - press.clientY) <= PRESS_CLICK_TOLERANCE_PX
  ) {
    return { ...press.point };
  }
  return pagePointFromClient(e, rect, zoom);
}
