// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** Width of the 3D viewer's properties / selection panel (issue #602). */

export const PANEL_STORAGE_KEY = 'oe_bim_properties_panel_width';
export const PANEL_DEFAULT_WIDTH = 400;
export const PANEL_MIN_WIDTH = 288;
export const PANEL_MAX_WIDTH = 800;
export const PANEL_KEY_STEP = 24;

/** Clamp to [288, 800] and to the room the viewer actually has. Junk becomes the default. */
export function clampPanelWidth(width: unknown, available: number = PANEL_MAX_WIDTH): number {
  const n = typeof width === 'number' && Number.isFinite(width) ? width : PANEL_DEFAULT_WIDTH;
  const cap = Math.max(PANEL_MIN_WIDTH, Math.min(PANEL_MAX_WIDTH, available));
  return Math.round(Math.min(Math.max(n, PANEL_MIN_WIDTH), cap));
}

/**
 * Width after dragging the inner edge by `dx` px. The panel hugs the end edge:
 * in LTR its inner edge is on the left, so a leftward drag (dx < 0) widens it;
 * in RTL it is mirrored.
 */
export function panelWidthAfterDrag(start: number, dx: number, rtl: boolean, available?: number): number {
  return clampPanelWidth(start + (rtl ? dx : -dx), available);
}

export function readPanelWidth(): number {
  try {
    const raw = localStorage.getItem(PANEL_STORAGE_KEY);
    if (raw === null) return PANEL_DEFAULT_WIDTH;
    const parsed = Number.parseFloat(raw);
    return clampPanelWidth(parsed);
  } catch {
    return PANEL_DEFAULT_WIDTH;
  }
}

export function writePanelWidth(width: number): void {
  try {
    localStorage.setItem(PANEL_STORAGE_KEY, String(width));
  } catch {
    // Storage unavailable: the width lasts for this session only.
  }
}
