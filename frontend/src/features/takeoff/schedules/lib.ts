// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** Pure helpers of the schedule reader: citations to viewer highlights, sheet graph, proposals, apply payloads. */

import type { TextMatch } from '../lib/takeoff-textsearch';
import type {
  ApplyBody,
} from './api';
import type {
  Box,
  Cite,
  MarkCount,
  Proposal,
  Schedule,
  ScheduleRow,
  SheetLink,
  SheetNode,
} from './types';

/** Column roles a person can assign, in the order the picker lists them. Mirrors the backend lexicon. */
export const COLUMN_ROLES = [
  'mark', 'type', 'name', 'width', 'height', 'size', 'thickness', 'material', 'finish', 'frame', 'leaf',
  'glazing', 'fire_rating', 'hardware_set', 'qty', 'level', 'room_no', 'room_name', 'floor_finish',
  'wall_finish', 'ceiling_finish', 'base_finish', 'area', 'remarks', 'swing', 'sill', 'head', 'location',
  'symbol', 'manufacturer', 'item', 'acoustic', 'u_value',
] as const;

export const SCHEDULE_KINDS = ['door', 'window', 'finish', 'room', 'hardware', 'legend', 'keynote', 'generic'] as const;

export const DIMENSION_ROLES = new Set(['width', 'height', 'size', 'thickness', 'sill', 'head']);

export const LENGTH_UNITS = ['mm', 'cm', 'm', 'in', 'ft'] as const;

export function humanize(token: string): string {
  const s = token.replace(/_/g, ' ').trim();
  return s ? s.charAt(0).toUpperCase() + s.slice(1) : s;
}

export function isValidBox(box: readonly number[] | null | undefined): box is Box {
  return (
    !!box &&
    box.length === 4 &&
    box.every((v) => Number.isFinite(v)) &&
    box[2]! > box[0]! &&
    box[3]! > box[1]!
  );
}

/** Citations as viewer highlights. Invalid boxes are dropped, repeats merged; ordinals follow the result order. */
export function citesToMatches(cites: readonly Cite[]): TextMatch[] {
  const seen = new Set<string>();
  const out: TextMatch[] = [];
  for (const c of cites) {
    if (!c || !Number.isInteger(c.page) || c.page < 1 || !isValidBox(c.box)) continue;
    const key = `${c.page}:${c.box.join(',')}`;
    if (seen.has(key)) continue;
    seen.add(key);
    out.push({
      page: c.page,
      index: out.length,
      box: { minX: c.box[0], minY: c.box[1], maxX: c.box[2], maxY: c.box[3] },
      snippet: c.text ?? '',
    });
  }
  return out;
}

/** Highlights of every value of a row, header cells excluded. */
export function rowCites(row: ScheduleRow): Cite[] {
  return [...row.values].sort((a, b) => a.column - b.column).map((v) => v.cite);
}

/** Lookup of a row's cell by column index. */
export function cellOf(row: ScheduleRow, column: number) {
  return row.values.find((v) => v.column === column);
}

export function rowMark(_schedule: Schedule, row: ScheduleRow): string {
  return row.values.find((v) => v.role === 'mark')?.text.trim() ?? '';
}

/** The comparison key the backend uses for plan tags: case and separators do not matter. */
export function markKey(mark: string): string {
  return mark.toUpperCase().replace(/[^\p{L}\p{N}]+/gu, '');
}

export function tagFor(tags: Record<string, MarkCount>, mark: string): MarkCount | undefined {
  const k = markKey(mark);
  if (!k) return undefined;
  for (const [name, v] of Object.entries(tags)) if (markKey(name) === k) return v;
  return undefined;
}

export function tagCites(tag: MarkCount | undefined): Cite[] {
  if (!tag) return [];
  return tag.hits.map((h) => ({ page: h.page, box: h.box, text: h.text }));
}

const KIND_ORDER = ['plan', 'section', 'elevation', 'detail', 'schedule', 'title'];

export function sheetLabel(s: SheetNode): string {
  const n = s.number?.value;
  const t = s.title?.value;
  if (n && t) return `${n} · ${t}`;
  return n ?? t ?? `#${s.page}`;
}

export function filterSheets(sheets: readonly SheetNode[], query: string, kind: string | null): SheetNode[] {
  const q = query.trim().toLowerCase();
  return sheets.filter((s) => {
    if (kind && s.kind !== kind) return false;
    if (!q) return true;
    return `${s.number?.value ?? ''} ${s.title?.value ?? ''} ${s.kind} ${s.page}`.toLowerCase().includes(q);
  });
}

export function sheetKinds(sheets: readonly SheetNode[]): string[] {
  const present = new Set(sheets.map((s) => s.kind));
  const known = KIND_ORDER.filter((k) => present.has(k));
  const rest = [...present].filter((k) => !KIND_ORDER.includes(k)).sort();
  return [...known, ...rest];
}

export function linksFrom(links: readonly SheetLink[], page: number): SheetLink[] {
  return links.filter((l) => l.page === page);
}

/** Sheets that point at `page`, one entry per referring sheet. */
export function linksTo(links: readonly SheetLink[], page: number): SheetLink[] {
  const seen = new Set<number>();
  const out: SheetLink[] = [];
  for (const l of links) {
    if (l.target_page !== page || seen.has(l.page)) continue;
    seen.add(l.page);
    out.push(l);
  }
  return out;
}

export function linkLabel(l: SheetLink): string {
  return l.detail ? `${l.detail}/${l.target_sheet}` : l.target_sheet;
}

export type Tone = 'high' | 'medium' | 'low';

export function confidenceTone(c: number): Tone {
  if (c >= 0.85) return 'high';
  if (c >= 0.6) return 'medium';
  return 'low';
}

export function isActionable(p: Proposal): boolean {
  return p.type === 'boq_position' || p.type === 'condition';
}

export function groupProposals(proposals: readonly Proposal[]): { kind: string; items: Proposal[] }[] {
  const order = ['door', 'window', 'hardware', 'finish', 'room'];
  const by = new Map<string, Proposal[]>();
  for (const p of proposals) {
    const list = by.get(p.source_kind) ?? [];
    list.push(p);
    by.set(p.source_kind, list);
  }
  const kinds = [...by.keys()].sort((a, b) => {
    const ia = order.indexOf(a);
    const ib = order.indexOf(b);
    return (ia < 0 ? 99 : ia) - (ib < 0 ? 99 : ib) || a.localeCompare(b);
  });
  return kinds.map((kind) => ({ kind, items: by.get(kind)! }));
}

/** Parse a typed quantity. Accepts a decimal comma; rejects negatives, NaN, absurd sizes. */
export function parseQuantity(raw: string): number | null {
  const s = raw.trim().replace(/\s/g, '').replace(',', '.');
  if (!/^\d+(\.\d+)?$/.test(s)) return null;
  const n = Number(s);
  return Number.isFinite(n) && n <= 1e9 ? n : null;
}

/** The quantity that will be sent for a proposal: the person's edit, else the proposal's own. */
export function effectiveQuantity(p: Proposal, edits: Record<string, string>): number | null {
  const e = edits[p.id];
  if (e !== undefined && e.trim() !== '') return parseQuantity(e);
  return p.quantity;
}

export function canApply(p: Proposal, applied: Record<string, string>, edits: Record<string, string>): boolean {
  return isActionable(p) && !(p.id in applied) && effectiveQuantity(p, edits) !== null;
}

/** Payload for the apply route. Only the quantity a person typed is sent; the server keeps the rest. */
export function buildApplyBody(
  boqId: string,
  parentId: string | null,
  selected: readonly string[],
  proposals: readonly Proposal[],
  applied: Record<string, string>,
  edits: Record<string, string>,
): ApplyBody {
  const byId = new Map(proposals.map((p) => [p.id, p]));
  const items: ApplyBody['items'] = [];
  for (const id of selected) {
    const p = byId.get(id);
    if (!p || !canApply(p, applied, edits)) continue;
    const typed = edits[id];
    const item: ApplyBody['items'][number] = { proposal_id: id };
    if (typed !== undefined && typed.trim() !== '') item.quantity = parseQuantity(typed)!;
    items.push(item);
  }
  return { boq_id: boqId, parent_id: parentId, items };
}

/** Mapping edit: setting a role that another column holds moves it, so a role is never held twice. */
export function withColumnRole(
  schedule: Schedule,
  current: Record<string, string> | undefined,
  column: number,
  role: string,
): Record<string, string> {
  const next: Record<string, string> = { ...(current ?? {}) };
  if (role) {
    for (const c of schedule.columns) {
      if (c.index !== column && c.role === role && (next[String(c.index)] ?? c.role) === role) {
        next[String(c.index)] = '';
      }
    }
  }
  next[String(column)] = role;
  return next;
}

/** Columns the reader is unsure about: no role, or a role it scored low. */
export function uncertainColumns(schedule: Schedule): number[] {
  return schedule.columns.filter((c) => c.source !== 'override' && (c.role === null || c.confidence < 0.6)).map((c) => c.index);
}

export function scheduleLabel(s: Schedule): string {
  return s.title?.trim() || humanize(s.kind);
}
