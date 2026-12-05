// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Size of the resizable "Add to BOQ" dialog (issue #602). Pure helpers: the
 * dialog stays centred, so a drag of the corner grip grows it on both sides.
 */

export interface DialogSize {
  width: number;
  height: number;
}
export interface Viewport {
  width: number;
  height: number;
}

export const DIALOG_SIZE_STORAGE_KEY = 'oe_add_to_boq_dialog_size';
export const DIALOG_MIN_WIDTH = 480;
export const DIALOG_MIN_HEIGHT = 420;
/** Free space kept around the dialog (the backdrop padding). */
export const DIALOG_MARGIN = 32;
export const DIALOG_KEY_STEP = 32;

/** Clamp to [min, viewport - margin]; the screen wins on tiny viewports. */
export function clampDialogSize(size: DialogSize, viewport: Viewport): DialogSize {
  const maxW = Math.max(0, viewport.width - DIALOG_MARGIN);
  const maxH = Math.max(0, viewport.height - DIALOG_MARGIN);
  const w = Number.isFinite(size.width) ? size.width : DIALOG_MIN_WIDTH;
  const h = Number.isFinite(size.height) ? size.height : DIALOG_MIN_HEIGHT;
  return {
    width: Math.round(Math.min(Math.max(w, DIALOG_MIN_WIDTH), maxW)),
    height: Math.round(Math.min(Math.max(h, DIALOG_MIN_HEIGHT), maxH)),
  };
}

export function maximizedDialogSize(viewport: Viewport): DialogSize {
  return clampDialogSize(
    { width: viewport.width - DIALOG_MARGIN, height: viewport.height - DIALOG_MARGIN },
    viewport,
  );
}

export function isMaximized(size: DialogSize | null, viewport: Viewport): boolean {
  if (!size) return false;
  const max = maximizedDialogSize(viewport);
  return size.width >= max.width && size.height >= max.height;
}

/**
 * Size after the grip moved by (dx, dy) screen pixels from `start`. The
 * dialog is centred, so each pixel of pointer travel is two pixels of size.
 * In RTL the grip sits at the bottom-left, so a leftward drag grows it.
 */
export function resizeByDrag(
  start: DialogSize,
  dx: number,
  dy: number,
  rtl: boolean,
  viewport: Viewport,
): DialogSize {
  const sx = rtl ? -dx : dx;
  return clampDialogSize({ width: start.width + 2 * sx, height: start.height + 2 * dy }, viewport);
}

/** Size after an arrow key on the focused grip, or null for other keys. */
export function resizeByKey(
  key: string,
  start: DialogSize,
  rtl: boolean,
  viewport: Viewport,
): DialogSize | null {
  const grow = rtl ? 'ArrowLeft' : 'ArrowRight';
  const shrink = rtl ? 'ArrowRight' : 'ArrowLeft';
  let dx = 0;
  let dy = 0;
  if (key === grow) dx = DIALOG_KEY_STEP;
  else if (key === shrink) dx = -DIALOG_KEY_STEP;
  else if (key === 'ArrowDown') dy = DIALOG_KEY_STEP;
  else if (key === 'ArrowUp') dy = -DIALOG_KEY_STEP;
  else return null;
  return clampDialogSize({ width: start.width + dx, height: start.height + dy }, viewport);
}

/** The stored size, or null (= default size) when nothing usable is stored. */
export function readDialogSize(): DialogSize | null {
  try {
    const raw = localStorage.getItem(DIALOG_SIZE_STORAGE_KEY);
    if (raw === null) return null;
    const parsed = JSON.parse(raw) as Partial<DialogSize> | null;
    if (
      !parsed ||
      typeof parsed.width !== 'number' ||
      typeof parsed.height !== 'number' ||
      !Number.isFinite(parsed.width) ||
      !Number.isFinite(parsed.height)
    ) {
      return null;
    }
    return { width: parsed.width, height: parsed.height };
  } catch {
    return null;
  }
}

export function writeDialogSize(size: DialogSize | null): void {
  try {
    if (size === null) localStorage.removeItem(DIALOG_SIZE_STORAGE_KEY);
    else localStorage.setItem(DIALOG_SIZE_STORAGE_KEY, JSON.stringify(size));
  } catch {
    // Quota / privacy mode: the dialog simply opens at the default size.
  }
}
