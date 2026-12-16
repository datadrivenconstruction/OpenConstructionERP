// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Pure helpers for the count-by-tag panel: page-range parsing, reconciliation
 * tones and the mapping from stored tag proposals to canvas suggestions.
 */
import type { ReconciliationRow, ReconciliationStatus, TagCountsResult } from '@/features/takeoff/api';

export type StatusTone = 'ok' | 'warn' | 'error' | 'muted';

export function statusTone(status: ReconciliationStatus): StatusTone {
  switch (status) {
    case 'match':
      return 'ok';
    case 'over':
    case 'under':
      return 'warn';
    case 'not_on_drawing':
    case 'not_in_schedule':
      return 'error';
    default:
      return 'muted';
  }
}

/** Rows whose drawing count disagrees with the schedule. */
export function mismatches(rows: ReconciliationRow[]): ReconciliationRow[] {
  return rows.filter((r) => r.status !== 'match');
}

/**
 * Parse "1, 3-5" into sorted unique page numbers within `1..pageCount`.
 * Returns null when the text is not a page list; an empty string means every page.
 */
export function parsePageList(text: string, pageCount: number): number[] | null {
  const out = new Set<number>();
  const trimmed = text.trim();
  if (!trimmed) return [];
  for (const part of trimmed.split(',')) {
    const m = /^\s*(\d+)\s*(?:-\s*(\d+)\s*)?$/.exec(part);
    if (!m) return null;
    const a = Number(m[1]);
    const b = m[2] ? Number(m[2]) : a;
    if (a < 1 || b < a || b > pageCount) return null;
    for (let p = a; p <= b; p += 1) out.add(p);
  }
  return [...out].sort((x, y) => x - y);
}

export interface TagSuggestion {
  serverId: string;
  page: number;
  tag: string;
  points: { x: number; y: number }[];
}

/**
 * One suggestion per stored proposal row. The backend stores one row per tag
 * and page, in page order, so the ids line up with the pages the tag occurs on.
 */
export function suggestionsFromTagCounts(result: TagCountsResult): TagSuggestion[] {
  const out: TagSuggestion[] = [];
  for (const entry of result.tags) {
    if (entry.measurement_ids.length === 0) continue;
    const pages = [...new Set(entry.positions.map((p) => p.page))].sort((a, b) => a - b);
    pages.forEach((page, i) => {
      const serverId = entry.measurement_ids[i];
      if (!serverId) return;
      out.push({
        serverId,
        page,
        tag: entry.tag,
        points: entry.positions.filter((p) => p.page === page).map((p) => ({ x: p.x, y: p.y })),
      });
    });
  }
  return out;
}
