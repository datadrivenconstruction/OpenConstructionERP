// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
//
// Inline dialogs that are not built on a shared modal still need the three
// keyboard behaviours of one: focus moves in, Tab stays in, focus goes back.

import { useEffect, type RefObject } from 'react';

import { useFocusTrap } from './useFocusTrap';

const FIRST_FIELD = 'input:not([disabled]):not([type="hidden"]), select:not([disabled]), textarea:not([disabled])';
const FIRST_FOCUSABLE = 'button:not([disabled]), [href], [tabindex]:not([tabindex="-1"])';

/**
 * Traps Tab inside `ref` while `open`, moves focus to its first field (or first
 * control, or the container itself) on open, and restores focus on close.
 * Returns `isTopmost()`, for an Escape handler that must not close a dialog
 * sitting under another one.
 */
export function useDialogFocus(ref: RefObject<HTMLElement>, open: boolean): () => boolean {
  const isTopmost = useFocusTrap(ref, open);
  useEffect(() => {
    if (!open) return;
    const el = ref.current;
    if (!el || el.contains(document.activeElement)) return;
    const target =
      el.querySelector<HTMLElement>(FIRST_FIELD) ?? el.querySelector<HTMLElement>(FIRST_FOCUSABLE) ?? el;
    if (target === el && !el.hasAttribute('tabindex')) el.setAttribute('tabindex', '-1');
    target.focus();
  }, [open, ref]);
  return isTopmost;
}
