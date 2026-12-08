// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** Pure helpers for the room-by-room logic review (grouping, ordering, reviewed marks). */
import type { LogicFinding, LogicRoom } from './api';

/** Findings of one room, conflicts first, then by how early the work starts and how many elements it touches. */
export function findingsOfRoom(findings: readonly LogicFinding[], room: string): LogicFinding[] {
  return findings
    .filter((f) => f.room === room)
    .sort(
      (a, b) =>
        Number(a.kind !== 'sequence_conflict') - Number(b.kind !== 'sequence_conflict') ||
        b.days_early - a.days_early ||
        b.element_pairs - a.element_pairs ||
        a.key.localeCompare(b.key),
    );
}

/** Next room with open findings after `current`, wrapping around; null when every room is reviewed. */
export function nextOpenRoom(
  rooms: readonly LogicRoom[],
  reviewed: ReadonlySet<string>,
  current: string | null,
): string | null {
  if (rooms.length === 0) return null;
  const start = current == null ? -1 : rooms.findIndex((r) => r.room === current);
  for (let step = 1; step <= rooms.length; step++) {
    const r = rooms[(start + step + rooms.length) % rooms.length]!;
    if (!reviewed.has(r.room) && r.conflicts + r.missing > 0) return r.room;
  }
  return null;
}

/** Date to show in 3D for a finding: the day the dependent work starts, when the conflict is visible. */
export function focusTimeMs(f: LogicFinding): number | null {
  const iso = f.successor_start ?? f.predecessor_finish;
  if (!iso) return null;
  const ms = Date.parse(iso.slice(0, 10));
  return Number.isFinite(ms) ? ms : null;
}

/** Element ids of a finding's example pairs, hosts first, without duplicates. */
export function findingElementIds(f: LogicFinding): string[] {
  const out = new Set<string>();
  for (const [host] of f.examples) out.add(host);
  for (const [, other] of f.examples) out.add(other);
  return [...out];
}

const STORAGE_PREFIX = 'oe.logicReview.reviewed.';

export function loadReviewed(scheduleId: string, modelId: string): Set<string> {
  try {
    const raw = localStorage.getItem(`${STORAGE_PREFIX}${scheduleId}.${modelId}`);
    const parsed: unknown = raw ? JSON.parse(raw) : [];
    return new Set(Array.isArray(parsed) ? parsed.filter((x): x is string => typeof x === 'string') : []);
  } catch {
    return new Set();
  }
}

export function saveReviewed(scheduleId: string, modelId: string, rooms: ReadonlySet<string>): void {
  try {
    localStorage.setItem(`${STORAGE_PREFIX}${scheduleId}.${modelId}`, JSON.stringify([...rooms]));
  } catch {
    /* private mode or full storage: marks stay for this session only */
  }
}
