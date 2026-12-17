/** Section choice of the "Apply to BOQ" dialog: which sections a BOQ offers and which one is remembered. */

export interface SectionOption {
  id: string;
  label: string;
}

interface SectionRow {
  id: string;
  ordinal?: string | null;
  description?: string | null;
  unit?: string | null;
  quantity?: number | string | null;
  unit_rate?: number | string | null;
  parent_id?: string | null;
  sort_order?: number | null;
}

const KEY_PREFIX = 'oe_assembly_apply_section:';

/** Section headers of a BOQ in grid order, labelled with ordinal and name (nested ones indented by depth). */
export function sectionOptions(positions: readonly SectionRow[]): SectionOption[] {
  const byId = new Map(positions.map((p) => [p.id, p]));
  const isSec = (p: SectionRow) => {
    const unit = (p.unit ?? '').trim().toLowerCase();
    return (unit === '' || unit === 'section') && !Number(p.quantity) && !Number(p.unit_rate);
  };
  const depth = (p: SectionRow): number => {
    let d = 0;
    let cur = p.parent_id ? byId.get(p.parent_id) : undefined;
    while (cur && d < 20) {
      d += 1;
      cur = cur.parent_id ? byId.get(cur.parent_id) : undefined;
    }
    return d;
  };
  return positions
    .filter(isSec)
    .slice()
    .sort((a, b) => (a.sort_order ?? 0) - (b.sort_order ?? 0))
    .map((p) => ({
      id: p.id,
      label: `${'\u00A0\u00A0'.repeat(depth(p))}${[p.ordinal, p.description].filter(Boolean).join(' ')}`.trimEnd(),
    }));
}

export function rememberedSection(boqId: string): string {
  try {
    return localStorage.getItem(KEY_PREFIX + boqId) ?? '';
  } catch {
    return '';
  }
}

export function rememberSection(boqId: string, sectionId: string): void {
  try {
    if (sectionId) localStorage.setItem(KEY_PREFIX + boqId, sectionId);
    else localStorage.removeItem(KEY_PREFIX + boqId);
  } catch {
    /* storage unavailable: the choice is simply not remembered */
  }
}

/** The section last used for this BOQ when it still exists, else '' (end of the BOQ, no section). */
export function defaultSectionId(boqId: string, options: readonly SectionOption[]): string {
  const saved = rememberedSection(boqId);
  return saved && options.some((o) => o.id === saved) ? saved : '';
}
