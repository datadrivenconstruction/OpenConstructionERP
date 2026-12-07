// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Outline of a bill for the "Link to existing" picker (issue #602).
 *
 * Pure functions, no React. Chapters and sub-chapters come out as `header`
 * rows (context only, never linkable); cost-bearing rows come out as
 * `position` rows, indented under their chapter.
 */
import type { Position } from '../boq/api';

export type OutlineRow = {
  kind: 'header' | 'position';
  position: Position;
  depth: number;
  /** Ids of the header rows above this row, outermost first. */
  ancestors: string[];
};

type Row = Pick<Position, 'id' | 'parent_id' | 'ordinal' | 'description' | 'unit'>;

function hasNoUnit(p: Pick<Position, 'unit'>): boolean {
  const unit = (p.unit ?? '').trim();
  return unit === '' || unit === '—' || unit === '-';
}

/** The bill in reading order, headers included. Input order is preserved. */
export function buildBoqOutline(positions: Position[]): OutlineRow[] {
  const byId = new Map(positions.map((p) => [p.id, p]));
  const children = new Map<string, Position[]>();
  const roots: Position[] = [];
  for (const p of positions) {
    if (p.parent_id && byId.has(p.parent_id) && p.parent_id !== p.id) {
      const list = children.get(p.parent_id) ?? [];
      list.push(p);
      children.set(p.parent_id, list);
    } else {
      roots.push(p);
    }
  }
  const isHeader = (p: Position) => hasNoUnit(p) || children.has(p.id);
  const rows: OutlineRow[] = [];

  if (children.size === 0) {
    // Flat import: a position belongs to the last header above it.
    let current: Position | null = null;
    for (const p of positions) {
      if (isHeader(p)) {
        current = p;
        rows.push({ kind: 'header', position: p, depth: 0, ancestors: [] });
      } else {
        rows.push({
          kind: 'position',
          position: p,
          depth: current ? 1 : 0,
          ancestors: current ? [current.id] : [],
        });
      }
    }
    return rows;
  }

  const seen = new Set<string>();
  const walk = (p: Position, depth: number, ancestors: string[]) => {
    if (seen.has(p.id)) return; // cycle guard
    seen.add(p.id);
    if (isHeader(p)) {
      rows.push({ kind: 'header', position: p, depth, ancestors });
      for (const c of children.get(p.id) ?? []) walk(c, depth + 1, [...ancestors, p.id]);
    } else {
      rows.push({ kind: 'position', position: p, depth, ancestors });
    }
  };
  for (const r of roots) walk(r, 0, []);
  return rows;
}

function matches(p: Row, q: string): boolean {
  return p.description.toLowerCase().includes(q) || p.ordinal.toLowerCase().includes(q);
}

/**
 * Search over the outline. A matching position keeps its chapters above it;
 * a matching chapter brings everything under it along. Empty query = all rows.
 */
export function filterBoqOutline(rows: OutlineRow[], search: string): OutlineRow[] {
  const q = search.trim().toLowerCase();
  if (!q) return rows;
  const hit = new Set<string>();
  const keepHeaders = new Set<string>();
  for (const r of rows) {
    if (matches(r.position, q)) {
      hit.add(r.position.id);
      for (const a of r.ancestors) keepHeaders.add(a);
    }
  }
  return rows.filter(
    (r) =>
      hit.has(r.position.id) ||
      keepHeaders.has(r.position.id) ||
      r.ancestors.some((a) => hit.has(a)),
  );
}

/** Whether the filtered outline holds at least one linkable position. */
export function hasPickable(rows: OutlineRow[]): boolean {
  return rows.some((r) => r.kind === 'position');
}
