/**
 * Placement of toolbar popovers. A wrapped toolbar puts a trigger anywhere in
 * the viewer, so a menu anchored to the trigger can spill under a sidebar or
 * past the viewer's clipping edge. Panels are positioned `fixed`, kept inside
 * the viewer card horizontally and inside the window vertically.
 */
export interface Box {
  left: number;
  top: number;
  right: number;
  bottom: number;
}

export interface PopoverPlacement {
  left: number;
  top: number;
  maxHeight: number;
}

const MARGIN = 8;

export function placeToolbarPopover(
  trigger: Box,
  panel: { width: number; height: number },
  bounds: Box,
  viewportHeight: number,
  gap = 4,
): PopoverPlacement {
  const minLeft = bounds.left + MARGIN;
  const maxLeft = bounds.right - MARGIN - panel.width;
  // Prefer right-aligned to the trigger (the toolbar menus open leftwards), then clamp.
  let left = trigger.right - panel.width;
  if (left < minLeft) left = trigger.left;
  left = Math.min(left, maxLeft);
  left = Math.max(left, minLeft);

  const below = viewportHeight - (trigger.bottom + gap) - MARGIN;
  const above = trigger.top - gap - MARGIN;
  if (panel.height > below && above > below) {
    const maxHeight = Math.max(0, above);
    return { left, top: Math.max(MARGIN, trigger.top - gap - Math.min(panel.height, maxHeight)), maxHeight };
  }
  return { left, top: trigger.bottom + gap, maxHeight: Math.max(0, below) };
}
