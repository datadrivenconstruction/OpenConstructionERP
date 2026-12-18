// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Which sections a bill offers to a "put it in this section" picker, which
 * lines a position can be placed after, and the section last used per bill.
 * One memory for every picker: a section chosen in a drawing is preselected
 * when an assembly is applied to the same bill.
 */

export interface BillRow {
  id: string;
  ordinal?: string | null;
  description?: string | null;
  unit?: string | null;
  quantity?: number | string | null;
  unit_rate?: number | string | null;
  parent_id?: string | null;
  sort_order?: number | null;
}

export interface BillRowOption {
  id: string;
  /** "01.02 Walls". */
  label: string;
  /** Nesting level, 0 = top. */
  depth: number;
}

/** The server's `_is_section` rule: a header unit AND no quantity AND no rate. */
export function isSectionHeader(p: BillRow): boolean {
  const unit = (p.unit ?? '').trim().toLowerCase();
  return (unit === '' || unit === 'section') && !Number(p.quantity) && !Number(p.unit_rate);
}

const byBillOrder = (a: BillRow, b: BillRow): number =>
  (a.sort_order ?? 0) - (b.sort_order ?? 0) ||
  (a.ordinal ?? '').localeCompare(b.ordinal ?? '', undefined, { numeric: true });

const labelOf = (p: BillRow): string => [p.ordinal, (p.description ?? '').trim()].filter(Boolean).join(' ');

/** Section headers in tree order, each under its parent. */
export function sectionOptions(positions: readonly BillRow[]): BillRowOption[] {
  const sections = positions.filter(isSectionHeader).sort(byBillOrder);
  const ids = new Set(sections.map((s) => s.id));
  const children = new Map<string, BillRow[]>();
  for (const s of sections) {
    const parent = s.parent_id && ids.has(s.parent_id) ? s.parent_id : '';
    children.set(parent, [...(children.get(parent) ?? []), s]);
  }
  const out: BillRowOption[] = [];
  const walk = (parent: string, depth: number) => {
    for (const s of children.get(parent) ?? []) {
      out.push({ id: s.id, label: labelOf(s), depth });
      walk(s.id, depth + 1);
    }
  };
  walk('', 0);
  return out;
}

/** Lines directly inside a section ('' = top level) that a new position can follow. */
export function anchorOptions(positions: readonly BillRow[], sectionId: string): BillRowOption[] {
  return positions
    .filter((p) => (p.parent_id ?? '') === sectionId && !isSectionHeader(p))
    .sort(byBillOrder)
    .map((p) => ({ id: p.id, label: labelOf(p), depth: 0 }));
}

const key = (boqId: string) => `oe:boq:last-section:${boqId}`;

export function rememberSection(boqId: string, sectionId: string): void {
  if (!boqId) return;
  try {
    if (sectionId) localStorage.setItem(key(boqId), sectionId);
    else localStorage.removeItem(key(boqId));
  } catch {
    /* storage full or blocked: the choice simply is not remembered */
  }
}

/** The section last used for this bill while it still exists in it, else ''. */
export function rememberedSection(boqId: string, positions: readonly BillRow[]): string {
  if (!boqId) return '';
  try {
    const id = localStorage.getItem(key(boqId)) ?? '';
    return id && positions.some((p) => p.id === id && isSectionHeader(p)) ? id : '';
  } catch {
    return '';
  }
}
