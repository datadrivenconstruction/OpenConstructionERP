// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** Two people saving one estimate line: which version a save is based on, and what a refused save shows. */
import { ApiError } from '@/shared/lib/api';
import { fmtList } from '@/shared/lib/formatters';
import { normalizePosition, type Position, type UpdatePositionData } from './api';

/** The stored line when the server refused a save because someone else changed it, else null. */
export function conflictingPosition(err: unknown): Position | null {
  if (!(err instanceof ApiError) || err.status !== 409) return null;
  const detail = (err.body as { detail?: { code?: string; current?: Position } } | null)?.detail;
  return detail?.code === 'version_conflict' && detail.current?.id ? normalizePosition(detail.current) : null;
}

/**
 * Sends the saves of one line in turn, each on the version the previous one
 * produced. Without it a quick second edit would carry the version from before
 * the first one and the user would be told that somebody else changed the line.
 */
export class PositionSaves {
  private readonly tail = new Map<string, Promise<unknown>>();
  private readonly mine = new Map<string, Map<number, number>>();

  run(
    id: string,
    seen: number | undefined,
    send: (version: number | undefined) => Promise<Position>,
  ): Promise<Position> {
    const turn = (this.tail.get(id) ?? Promise.resolve()).then(async () => {
      const own = this.mine.get(id) ?? new Map<number, number>();
      let version = seen;
      while (version !== undefined && own.has(version)) version = own.get(version);
      const saved = await send(version);
      if (version !== undefined && saved.version !== undefined && saved.version > version) {
        this.mine.set(id, own.set(version, saved.version));
      }
      return saved;
    });
    this.tail.set(id, turn.catch(() => undefined));
    return turn;
  }
}

export interface PositionConflict {
  id: string;
  /** What the user was saving. */
  data: UpdatePositionData;
  /** The line as the user saw it before the edit. */
  seen: Position | undefined;
  stored: Position;
}

/** A second refused edit of the same line joins the first, so the user decides once. */
export function addConflict(list: PositionConflict[], next: PositionConflict): PositionConflict[] {
  const open = list.find((c) => c.id === next.id);
  if (!open) return [...list, next];
  const merged = { ...next, seen: open.seen, data: { ...open.data, ...next.data } };
  return list.map((c) => (c.id === next.id ? merged : c));
}

/** One line of the comparison. `field` is a column, or the name of a custom column when `custom`. */
export interface ConflictRow {
  field: string;
  custom?: boolean;
  mine: string;
  stored: string;
}

const COLUMNS = [
  'ordinal',
  'description',
  'classification',
  'unit',
  'net_quantity',
  'quantity_factor',
  'quantity',
  'unit_rate',
] as const;

function text(value: unknown): string {
  if (value === null || value === undefined) return '';
  if (typeof value === 'object') {
    const parts = Object.values(value as Record<string, unknown>).filter(
      (v) => typeof v === 'string' || typeof v === 'number',
    );
    return fmtList(parts.map(String));
  }
  return String(value);
}

function resources(meta: Record<string, unknown> | undefined): string {
  const list = Array.isArray(meta?.resources) ? (meta.resources as Record<string, unknown>[]) : [];
  return list
    .map((r) => `${text(r?.name) || text(r?.code)}: ${text(r?.quantity)} ${text(r?.unit)} × ${text(r?.unit_rate)}`)
    .join('\n');
}

function customFields(meta: Record<string, unknown> | undefined): Record<string, unknown> {
  const raw = meta?.custom_fields;
  return raw && typeof raw === 'object' && !Array.isArray(raw) ? (raw as Record<string, unknown>) : {};
}

/** Everything that would read differently after "keep mine", plus everything the other person changed. */
export function conflictRows({ data, seen, stored }: PositionConflict): ConflictRow[] {
  const rows: ConflictRow[] = [];
  const add = (field: string, mine: string, theirs: string, before: string, custom?: boolean) => {
    if (mine !== theirs || theirs !== before) rows.push({ field, mine, stored: theirs, ...(custom && { custom }) });
  };
  for (const field of COLUMNS) {
    const theirs = text(stored[field]);
    add(field, field in data ? text(data[field]) : theirs, theirs, seen ? text(seen[field]) : theirs);
  }
  const mineMeta = data.metadata ?? stored.metadata;
  const seenMeta = seen?.metadata ?? stored.metadata;
  const longText = (meta: Record<string, unknown> | undefined) => text(meta?.gaeb_long_text);
  add('long_text', data.long_text ?? longText(mineMeta), longText(stored.metadata), longText(seenMeta));
  add('resources', resources(mineMeta), resources(stored.metadata), resources(seenMeta));
  const [mine, theirs, before] = [mineMeta, stored.metadata, seenMeta].map(customFields) as [
    Record<string, unknown>,
    Record<string, unknown>,
    Record<string, unknown>,
  ];
  for (const name of new Set([...Object.keys(mine), ...Object.keys(theirs), ...Object.keys(before)])) {
    add(name, text(mine[name]), text(theirs[name]), text(before[name]), true);
  }
  return rows;
}
