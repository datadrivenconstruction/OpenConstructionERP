/**
 * The BOQ section a position created from a drawing goes under.
 *
 * Remembered per BOQ, so a run of links lands in one section without picking
 * it every time; a remembered section that no longer exists falls back to
 * none (top level).
 */

const key = (boqId: string) => `dwg-link-section:${boqId}`;

export function rememberedSection(boqId: string): string {
  try {
    return localStorage.getItem(key(boqId)) ?? '';
  } catch {
    return '';
  }
}

export function rememberSection(boqId: string, sectionId: string): void {
  try {
    if (sectionId) localStorage.setItem(key(boqId), sectionId);
    else localStorage.removeItem(key(boqId));
  } catch {
    /* storage full or blocked: the choice simply is not remembered */
  }
}

/** The section to preselect: the remembered one while it still exists, else none. */
export function defaultSection(sections: readonly { id: string }[], remembered: string): string {
  return remembered && sections.some((s) => s.id === remembered) ? remembered : '';
}
