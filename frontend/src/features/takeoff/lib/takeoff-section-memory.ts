/**
 * Remembers, per BOQ, the section a takeoff last put a new position into, so
 * the next "Create new position" starts there. No remembered section (or one
 * that no longer exists) means the end of the bill, i.e. no section.
 *
 * Pure helpers take the storage so they unit-test without a browser.
 */

import { sectionOptions, type PositionLike } from './takeoff-create-position';

const KEY_PREFIX = 'oe:takeoff:last-section:';

type MemoryStore = Pick<Storage, 'getItem' | 'setItem' | 'removeItem'>;

function defaultStore(): MemoryStore | null {
  try {
    return typeof localStorage === 'undefined' ? null : localStorage;
  } catch {
    return null;
  }
}

export function rememberSection(boqId: string, sectionId: string, store: MemoryStore | null = defaultStore()): void {
  if (!boqId || !store) return;
  try {
    if (sectionId) store.setItem(KEY_PREFIX + boqId, sectionId);
    else store.removeItem(KEY_PREFIX + boqId);
  } catch {
    /* storage full or blocked: the default just falls back to the end of the bill */
  }
}

/** Section to preselect: the remembered one while it still exists in the bill, else '' (end of BOQ). */
export function rememberedSectionId(
  boqId: string,
  positions: readonly PositionLike[],
  store: MemoryStore | null = defaultStore(),
): string {
  if (!boqId || !store) return '';
  let id: string | null = null;
  try {
    id = store.getItem(KEY_PREFIX + boqId);
  } catch {
    return '';
  }
  return id && sectionOptions(positions).some((s) => s.id === id) ? id : '';
}
