// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
export interface AnchoredMenuPlacement {
  top: number;
  left?: number;
  right?: number;
  /** Space left under the trigger; the menu scrolls inside it instead of running off-screen. */
  maxHeight: number;
}

const GAP = 6;
const MARGIN = 8;
const MIN_HEIGHT = 160;

export function anchoredMenuPlacement(
  rect: { bottom: number; left: number; right: number },
  viewport: { width: number; height: number },
  align: 'left' | 'right',
  menuWidth = 0,
): AnchoredMenuPlacement {
  const below = rect.bottom + GAP;
  const maxHeight = Math.max(MIN_HEIGHT, viewport.height - below - MARGIN);
  // Never start lower than the viewport can show the scrolling menu in.
  const top = Math.max(MARGIN, Math.min(below, viewport.height - MARGIN - maxHeight));
  if (align === 'right') {
    return { top, right: Math.max(MARGIN, viewport.width - rect.right), maxHeight };
  }
  const maxLeft = Math.max(MARGIN, viewport.width - menuWidth - MARGIN);
  return { top, left: Math.min(Math.max(MARGIN, rect.left), maxLeft), maxHeight };
}
