export interface PopoverPlacement {
  top: number;
  left: number;
  maxHeight: number;
}

const GAP = 4;
const MARGIN = 8;

/** Opens under the anchor if the real height fits, above it if that fits,
 *  else as low as the window allows; the content scrolls past `maxHeight`. */
export function placePopover(
  anchor: { top: number; bottom: number; left: number },
  height: number,
  viewport: { width: number; height: number },
  width: number,
): PopoverPlacement {
  const maxHeight = Math.max(80, viewport.height - 2 * MARGIN);
  const h = Math.min(height, maxHeight);
  const left = Math.max(MARGIN, Math.min(anchor.left, viewport.width - width - MARGIN));
  let top: number;
  if (anchor.bottom + GAP + h <= viewport.height - MARGIN) top = anchor.bottom + GAP;
  else if (anchor.top - GAP - h >= MARGIN) top = anchor.top - GAP - h;
  else top = Math.max(MARGIN, viewport.height - MARGIN - h);
  return { top, left, maxHeight };
}
