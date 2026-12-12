// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** Pure helpers for the room-by-room logic review (grouping, ordering, reviewed marks). */
import type { LogicFinding, LogicRoom, ReviewedRoom } from './api';

/** Stable room key: rooms sharing a name stay distinct; older servers send the label only. */
export const roomKey = (r: { room: string; room_id?: string }): string => r.room_id || r.room;

/** Mark of a room: stored under the room id, or under the label by marks made before ids existed. */
export function reviewMarkOf(marks: readonly ReviewedRoom[], room: LogicRoom): ReviewedRoom | undefined {
  return marks.find((m) => m.room === roomKey(room)) ?? marks.find((m) => m.room === room.room);
}

/** Ids of the rooms that carry a review mark. */
export function reviewedRoomIds(rooms: readonly LogicRoom[], marks: readonly ReviewedRoom[]): Set<string> {
  return new Set(rooms.filter((r) => reviewMarkOf(marks, r)).map(roomKey));
}

/** Findings of one room (by room id), conflicts first, then by how early the work starts and how many elements it touches. */
export function findingsOfRoom(findings: readonly LogicFinding[], room: string): LogicFinding[] {
  return findings
    .filter((f) => roomKey(f) === room)
    .sort(
      (a, b) =>
        Number(a.kind === 'missing_logic') - Number(b.kind === 'missing_logic') ||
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
  const start = current == null ? -1 : rooms.findIndex((r) => roomKey(r) === current);
  for (let step = 1; step <= rooms.length; step++) {
    const r = rooms[(start + step + rooms.length) % rooms.length]!;
    if (!reviewed.has(roomKey(r)) && r.conflicts + r.missing > 0) return roomKey(r);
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
